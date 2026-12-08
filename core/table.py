"""数据表模型：统一的表结构 + 值规范化工具。

设计原则：
- 全内存 list[list]，不做 pandas 依赖，减少打包体积、提升启动速度。
- 表头去重，保证可通过名字唯一定位列。
- 值保留原始 Python 类型（int/float/str/datetime），导出时保真；
  比较时通过 to_text() 归一化。
"""

from __future__ import annotations

import copy
from datetime import date, datetime, time
from typing import Any, Iterable


def to_text(value: Any) -> str:
    """把任意单元格值转成用于比较/展示的文本。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:  # NaN
            return ""
        if value.is_integer():
            return str(int(value))
        return repr(value)
    if isinstance(value, (datetime, date, time)):
        if isinstance(value, datetime):
            if value.hour == 0 and value.minute == 0 and value.second == 0:
                return value.strftime("%Y-%m-%d")
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, date):
            return value.isoformat()
        return value.strftime("%H:%M:%S")
    return str(value)


def json_safe(value: Any) -> Any:
    """把单元格值转成 JSON 可序列化的值（保留数字类型，便于前端右对齐）。"""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return ""
        return value
    return to_text(value)


def normalize_key(value: Any, ignore_case: bool = False, trim: bool = True) -> str:
    """Lookup-List 归一化：去空白 + 可选忽略大小写。"""
    text = to_text(value)
    if trim:
        text = text.strip()
    if ignore_case:
        text = text.casefold()
    return text


def _dedupe_headers(raw: Iterable[Any]) -> list[str]:
    """表头去重：空表头生成占位名，重名追加 _2/_3...

    用 taken 记录"已被占用的名字"，用 used 记录每个基名已派生的序号。
    两者分开，才能同时满足：
      - 同名三次 -> A, A_2, A_3
      - 源文件本身就有 A / A_2 两列时，第三列不会撞名，继续用 A_3
    """
    headers: list[str] = []
    taken: set[str] = set()
    used: dict[str, int] = {}
    for idx, item in enumerate(raw):
        base = to_text(item).strip()
        if not base:
            base = f"Column {idx + 1}"
        name = base
        if name in taken:
            n = used.get(base, 1)
            while True:
                n += 1
                name = f"{base}_{n}"
                if name not in taken:
                    break
            used[base] = n
        taken.add(name)
        headers.append(name)
    return headers


class Table:
    """一张数据表：表头 + 行。"""

    __slots__ = (
        "headers", "rows", "name", "origin", "sheet", "truncated",
        "encoding", "replacement_chars",
    )

    def __init__(
        self,
        headers: list[str],
        rows: list[list[Any]],
        name: str = "",
        origin: str = "",
        sheet: str = "",
    ):
        self.headers = headers
        self.rows = rows
        self.name = name
        self.origin = origin
        self.sheet = sheet
        self.truncated = False
        self.encoding = ""          # CSV 文本解码所用编码（xlsx/xls 为空）
        self.replacement_chars = 0  # 解码结果中 U+FFFD 的数量，非 0 说明文件可能已损坏

    # ---- 基本信息 -------------------------------------------------
    @property
    def n_rows(self) -> int:
        return len(self.rows)

    @property
    def n_cols(self) -> int:
        return len(self.headers)

    def index_of(self, header: str) -> int:
        try:
            return self.headers.index(header)
        except ValueError as exc:
            raise KeyError(header) from exc

    def has(self, header: str) -> bool:
        return header in self.headers

    # ---- 变换 -----------------------------------------------------
    def copy(self) -> "Table":
        return Table(
            list(self.headers),
            [list(r) for r in self.rows],
            self.name,
            self.origin,
            self.sheet,
        )

    def select_columns(self, keep: list[str]) -> "Table":
        keep_set = set(keep)
        idxs = [i for i, h in enumerate(self.headers) if h in keep_set]
        headers = [self.headers[i] for i in idxs]
        rows = [[r[i] if i < len(r) else "" for i in idxs] for r in self.rows]
        return Table(headers, rows, self.name, self.origin, self.sheet)

    def unique_header(self, base: str) -> str:
        """生成不与现有表头冲突的名字。"""
        if base not in self.headers:
            return base
        i = 2
        while f"{base} ({i})" in self.headers:
            i += 1
        return f"{base} ({i})"

    def add_column(self, header: str, values: list[Any]) -> str:
        name = self.unique_header(header)
        self.headers.append(name)
        n = len(self.rows)
        for i in range(n):
            self.rows[i].append(values[i] if i < len(values) else "")
        return name

    def drop_column(self, header: str) -> None:
        idx = self.index_of(header)
        del self.headers[idx]
        for r in self.rows:
            if idx < len(r):
                del r[idx]

    # ---- 序列化 ---------------------------------------------------
    def meta(self) -> dict:
        return {
            "name": self.name,
            "origin": self.origin,
            "sheet": self.sheet,
            "rows": self.n_rows,
            "cols": self.n_cols,
            "headers": list(self.headers),
            "truncated": self.truncated,
        }

    def preview(self, offset: int, limit: int, status: list[int] | None = None) -> dict:
        start = max(0, offset)
        end = min(self.n_rows, start + limit)
        rows = []
        for i in range(start, end):
            row = self.rows[i]
            rows.append([json_safe(v) for v in row])
        return {
            "offset": start,
            "limit": limit,
            "total": self.n_rows,
            "headers": list(self.headers),
            "rows": rows,
            "status": status[start:end] if status else None,
        }

    def preview_index(
        self,
        order: list[int],
        offset: int,
        limit: int,
        status: list[int] | None = None,
    ) -> dict:
        """按给定的行号顺序分页（重复项视图用），total 为视图总行数。"""
        start = max(0, offset)
        page = order[start : start + limit]
        return {
            "offset": start,
            "limit": limit,
            "total": len(order),
            "headers": list(self.headers),
            "rows": [[json_safe(v) for v in self.rows[i]] for i in page],
            "status": [status[i] for i in page] if status else None,
        }
