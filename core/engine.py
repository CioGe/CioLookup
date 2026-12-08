"""比对与操作引擎。

核心概念：
- 工作表 Working list = 主表（会被就地修改）
- 参考表 Reference list = 对照表（只读）
- Lookup-List 列 = 两表同名的 ID 列，是连接键
- 行状态 STATUS：1 = 仅源表有，2 = 仅参考表有，3 = 共有
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from .table import Table, normalize_key, to_text

STATUS_SRC_ONLY = 1
STATUS_REF_ONLY = 2
STATUS_COMMON = 3


def key_list(table: Table, column: str, ignore_case: bool, trim: bool = True) -> list[str]:
    idx = table.index_of(column)
    return [normalize_key(r[idx] if idx < len(r) else "", ignore_case, trim) for r in table.rows]


def compare(
    source: Table,
    reference: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> dict:
    """计算两表在 link 列上的关系与差异统计。"""
    src_keys = key_list(source, column, ignore_case, trim)
    ref_keys = key_list(reference, column, ignore_case, trim)

    src_set = {k for k in src_keys if k != ""}
    ref_set = {k for k in ref_keys if k != ""}

    common = src_set & ref_set
    src_only = src_set - ref_set
    ref_only = ref_set - src_set

    # 行级：源表每一行属于哪一类
    empty_src = sum(1 for k in src_keys if k == "")
    src_common_rows = sum(1 for k in src_keys if k and k in common)
    src_only_rows = sum(1 for k in src_keys if k and k in src_only)

    # 重复键检测（同一 ID 出现多次）
    dup_src = len(src_keys) - len(src_set) - empty_src
    dup_ref = len(ref_keys) - len(ref_set) - sum(1 for k in ref_keys if k == "")

    if not common:
        relation = "disjoint"
    elif not src_only and not ref_only:
        relation = "equal"
    elif not ref_only:
        relation = "src_superset"
    elif not src_only:
        relation = "src_subset"
    else:
        relation = "partial"

    return {
        "column": column,
        "src_rows": source.n_rows,
        "ref_rows": reference.n_rows,
        "src_keys": len(src_set),
        "ref_keys": len(ref_set),
        "common": len(common),
        "src_only": len(src_only),
        "ref_only": len(ref_only),
        "src_common_rows": src_common_rows,
        "src_only_rows": src_only_rows,
        "empty_src": empty_src,
        "empty_ref": sum(1 for k in ref_keys if k == ""),
        "dup_src": max(0, dup_src),
        "dup_ref": max(0, dup_ref),
        "relation": relation,
        "coverage_src": round(len(common) / len(src_set) * 100, 1) if src_set else 0.0,
        "coverage_ref": round(len(common) / len(ref_set) * 100, 1) if ref_set else 0.0,
    }


def status_list(
    source: Table,
    reference: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> list[int]:
    """源表每行的状态：1 仅源表 / 3 共有。"""
    ref_set = {k for k in key_list(reference, column, ignore_case, trim) if k}
    out: list[int] = []
    for k in key_list(source, column, ignore_case, trim):
        if not k:
            out.append(0)
        elif k in ref_set:
            out.append(STATUS_COMMON)
        else:
            out.append(STATUS_SRC_ONLY)
    return out


# --------------------------------------------------------------------------
# 操作 1：添加差异标记列
# --------------------------------------------------------------------------
def op_mark(
    source: Table,
    reference: Table,
    column: str,
    header: str,
    ignore_case: bool = False,
    trim: bool = True,
    append_ref_only: bool = False,
) -> dict:
    """在源表末尾加一列差异状态；可选追加参考表独有行（状态 2）。"""
    ref_keys = key_list(reference, column, ignore_case, trim)
    ref_set = {k for k in ref_keys if k}
    src_keys = key_list(source, column, ignore_case, trim)

    statuses: list[int] = []
    for k in src_keys:
        if not k:
            statuses.append(0)
        elif k in ref_set:
            statuses.append(STATUS_COMMON)
        else:
            statuses.append(STATUS_SRC_ONLY)

    col = source.add_column(header, statuses)

    appended = 0
    if append_ref_only:
        src_set = {k for k in src_keys if k}
        # 参考表独有的键（保持参考表原顺序），同键只取首次出现行
        seen: set[str] = set()
        idx = reference.index_of(column)
        new_rows: list[list[Any]] = []
        for i, k in enumerate(ref_keys):
            if not k or k in src_set or k in seen:
                continue
            seen.add(k)
            row = [""] * source.n_cols
            row[source.index_of(column)] = reference.rows[i][idx]
            row[-1] = STATUS_REF_ONLY
            new_rows.append(row)
        for r in new_rows:
            source.rows.append(r)
        appended = len(new_rows)

    counts = {1: 0, 2: 0, 3: 0}
    idx2 = source.index_of(col)
    for r in source.rows:
        v = r[idx2] if idx2 < len(r) else ""
        if v in (1, 2, 3):
            counts[int(v)] += 1

    return {
        "column_added": col,
        "append_ref_only": append_ref_only,
        "appended": appended,
        "counts": {"src_only": counts[1], "ref_only": counts[2], "common": counts[3]},
    }


# --------------------------------------------------------------------------
# 操作 2：去除共有项，只留源表独有
# --------------------------------------------------------------------------
def op_keep_src_only(
    source: Table,
    reference: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> dict:
    ref_set = {k for k in key_list(reference, column, ignore_case, trim) if k}
    keys = key_list(source, column, ignore_case, trim)
    keep_rows = []
    removed = 0
    for i, k in enumerate(keys):
        if k and k in ref_set:
            removed += 1
            continue
        keep_rows.append(source.rows[i])
    before = source.n_rows
    source.rows = keep_rows
    return {
        "removed": removed,
        "before": before,
        "after": source.n_rows,
    }


# --------------------------------------------------------------------------
# 操作 2b：保留共有项，删除源表独有行（删共有行的对偶操作）
# --------------------------------------------------------------------------
def op_keep_common(
    source: Table,
    reference: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> dict:
    ref_set = {k for k in key_list(reference, column, ignore_case, trim) if k}
    keys = key_list(source, column, ignore_case, trim)
    keep_rows = []
    removed = 0
    for i, k in enumerate(keys):
        if k and k not in ref_set:
            removed += 1
            continue
        keep_rows.append(source.rows[i])
    before = source.n_rows
    source.rows = keep_rows
    return {
        "removed": removed,
        "before": before,
        "after": source.n_rows,
    }


# --------------------------------------------------------------------------
# 操作 3：把参考表独有的 items 补到源表（只填 link 列，其余留空）
# --------------------------------------------------------------------------
def op_append_ref_only(
    source: Table,
    reference: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> dict:
    src_set = {k for k in key_list(source, column, ignore_case, trim) if k}
    ref_keys = key_list(reference, column, ignore_case, trim)
    ref_idx = reference.index_of(column)
    src_idx = source.index_of(column)

    seen: set[str] = set()
    new_rows = []
    for i, k in enumerate(ref_keys):
        if not k or k in src_set or k in seen:
            continue
        seen.add(k)
        row = [""] * source.n_cols
        row[src_idx] = reference.rows[i][ref_idx]
        new_rows.append(row)

    source.rows.extend(new_rows)
    return {"appended": len(new_rows), "after": source.n_rows}


# --------------------------------------------------------------------------
# 操作 4：把参考表选定列合并到源表末尾（按 link 对齐）
# --------------------------------------------------------------------------
def op_merge_columns(
    source: Table,
    reference: Table,
    column: str,
    ref_columns: list[str],
    ignore_case: bool = False,
    trim: bool = True,
    update_columns: list[str] | None = None,
    overwrite: bool = False,
) -> dict:
    """按链接列对齐合并参考表。

    ref_columns:      追加为源表新列
    update_columns:   源表已有同名列，用参考表值更新其内容（不追加新列）
    overwrite:        True 时覆盖源表已有值；False 仅填充空白单元格
    """
    update_columns = [c for c in (update_columns or []) if c != column]
    if not ref_columns and not update_columns:
        return {
            "merged": [],
            "filled": 0,
            "skipped": 0,
            "duplicate_rows": 0,
            "updated_cols": [],
            "updated_rows": 0,
            "cells_filled": 0,
            "cells_overwritten": 0,
        }

    ref_key_idx = reference.index_of(column)
    ref_idx_map = {c: reference.index_of(c) for c in list(ref_columns) + update_columns if c != column}

    # 参考表按 key 建索引（首行优先）；重复键计数后返回给前端提示。
    lookup: dict[str, list[Any]] = {}
    duplicate_rows = 0
    for i, k in enumerate(key_list(reference, column, ignore_case, trim)):
        if not k:
            continue
        if k in lookup:
            duplicate_rows += 1
            continue
        lookup[k] = reference.rows[i]

    src_key_idx = source.index_of(column)

    # 追加的新列：位置连续，预先算好避免逐行 index_of
    src_cols = [c for c in ref_columns if c != column]
    added: list[str] = []
    for c in src_cols:
        added.append(source.add_column(c, [""] * source.n_rows))
    base = len(source.headers) - len(added)
    targets = [(base + i, ref_idx_map[c]) for i, c in enumerate(src_cols)]

    # 更新的已有列：记录旧值快照供撤销恢复
    upd_targets: list[tuple[int, int]] = []
    snapshot: list[tuple[str, list[Any]]] = []
    for c in update_columns:
        if not source.has(c):
            continue
        idx = source.index_of(c)
        upd_targets.append((idx, ref_idx_map[c]))
        snapshot.append(
            (c, [(row[idx] if idx < len(row) else "") for row in source.rows])
        )

    filled = 0
    skipped = 0
    updated_rows = 0
    cells_filled = 0
    cells_overwritten = 0
    for row in source.rows:
        k = normalize_key(row[src_key_idx] if src_key_idx < len(row) else "", ignore_case, trim)
        ref_row = lookup.get(k)
        if ref_row is None:
            skipped += 1
            continue
        hit = False
        row_updated = False
        for pos, ridx in targets:
            val = ref_row[ridx] if ridx < len(ref_row) else ""
            row[pos] = val
            if str(val).strip() != "":
                hit = True
        for idx, ridx in upd_targets:
            val = ref_row[ridx] if ridx < len(ref_row) else ""
            if str(val).strip() == "":
                continue  # 参考值为空不视为有效更新
            cur = row[idx] if idx < len(row) else ""
            cur_empty = str(cur).strip() == ""
            if overwrite or cur_empty:
                if idx < len(row):
                    row[idx] = val
                row_updated = True
                if cur_empty:
                    cells_filled += 1
                else:
                    cells_overwritten += 1
        if hit:
            filled += 1
        if row_updated:
            updated_rows += 1

    return {
        "merged": added,
        "filled": filled,
        "skipped": skipped,
        "duplicate_rows": duplicate_rows,
        "updated_cols": [name for name, _ in snapshot],
        "updated_rows": updated_rows,
        "cells_filled": cells_filled,
        "cells_overwritten": cells_overwritten,
        "snapshot": snapshot,
    }


# --------------------------------------------------------------------------
# 导出：按列切分
# --------------------------------------------------------------------------
def count_groups_by_column(table: Table, column: str) -> dict[str, int]:
    """只统计每个取值的行数，不构建分组列表（供导出弹窗预览用）。"""
    idx = table.index_of(column)
    counts: dict[str, int] = {}
    for row in table.rows:
        raw = row[idx] if idx < len(row) else ""
        label = str(raw).strip()
        counts[label] = counts.get(label, 0) + 1
    return counts


def split_rows_by_column(table: Table, column: str) -> list[tuple[str, list[list]]]:
    """按列取值分组，保持首次出现顺序；空值分组使用空字符串作标签。"""
    idx = table.index_of(column)
    groups: dict[str, list[list]] = {}
    for row in table.rows:
        raw = row[idx] if idx < len(row) else ""
        label = str(raw).strip()
        groups.setdefault(label, []).append(row)
    return list(groups.items())


# --------------------------------------------------------------------------
# 智能推断默认链接列
# --------------------------------------------------------------------------
import re as _re

_ID_HINT = _re.compile(
    r"(id$|^id|编号|序号|编码|代码|号$|号\b|码$|vin|sn$|sku|uuid|guid|key|no\.?$|编号)",
    _re.IGNORECASE,
)


def guess_key_column(
    source: Table,
    reference: Table,
    candidates: list[str],
    ignore_case: bool = False,
    trim: bool = True,
) -> str:
    """在两表同名列中挑一个最像「链接列」的：优先 ID 类命名 + 高唯一率 + 高重合。"""
    if not candidates:
        return ""
    if len(candidates) == 1:
        return candidates[0]

    best, best_score = candidates[0], float("-inf")
    for col in candidates:
        try:
            src_keys = [k for k in key_list(source, col, ignore_case, trim) if k]
            ref_keys = [k for k in key_list(reference, col, ignore_case, trim) if k]
        except KeyError:
            continue
        if not src_keys or not ref_keys:
            continue

        src_set, ref_set = set(src_keys), set(ref_keys)
        uniq = (len(src_set) / len(src_keys) + len(ref_set) / len(ref_keys)) / 2
        overlap = len(src_set & ref_set) / max(1, len(src_set | ref_set))
        score = uniq * 2 + overlap * 2
        if _ID_HINT.search(col):
            score += 3
        if score > best_score:
            best, best_score = col, score
    return best


# --------------------------------------------------------------------------
# 排序：表头点击（原地重排，让分页 / 导出 / 去重看到同一顺序）
# --------------------------------------------------------------------------
_DIGITS = _re.compile(r"(\d+)")


def _natural(text: str) -> tuple:
    """自然序：SKU-2 排在 SKU-10 之前。"""
    parts = []
    for piece in _DIGITS.split(text):
        if not piece:
            continue
        if piece.isdigit():
            parts.append((0, int(piece), ""))
        else:
            parts.append((1, 0, piece.casefold()))
    return tuple(parts)


def _date_num(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).timestamp()
    return value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6


def sort_key(value: Any) -> tuple:
    """排序键：数字 < 日期 < 文本 < 空。空值不参与反向排序，永远排最后。"""
    if value is None:
        return (3, 0.0, ())
    if isinstance(value, bool):
        return (0, float(value), ())
    if isinstance(value, (int, float)):
        if value != value:  # NaN
            return (3, 0.0, ())
        return (0, float(value), ())
    if isinstance(value, (datetime, date, time)):
        return (1, _date_num(value), ())
    text = str(value).strip()
    if not text:
        return (3, 0.0, ())
    return (2, 0.0, _natural(text))


def sort_rows(table: Table, column: str, desc: bool = False) -> dict:
    """按列原地重排，空值恒排最后。排序稳定，同值时保留原有先后。"""
    idx = table.index_of(column)
    filled: list[tuple[tuple, list]] = []
    blanks: list[list] = []
    for row in table.rows:
        key = sort_key(row[idx] if idx < len(row) else "")
        if key[0] == 3:
            blanks.append(row)
        else:
            filled.append((key, row))
    filled.sort(key=lambda pair: pair[0], reverse=desc)
    total = len(table.rows)
    table.rows = [row for _, row in filled] + blanks
    return {
        "column": column,
        "dir": "desc" if desc else "asc",
        "rows": total,
        "blank": len(blanks),
    }


# --------------------------------------------------------------------------
# 操作 5：按链接列去重（保留当前顺序里的首行）
# --------------------------------------------------------------------------
def _same_row(a: list, b: list) -> bool:
    n = max(len(a), len(b))
    for i in range(n):
        left = to_text(a[i]) if i < len(a) else ""
        right = to_text(b[i]) if i < len(b) else ""
        if left != right:
            return False
    return True


def op_dedupe(
    source: Table,
    column: str,
    ignore_case: bool = False,
    trim: bool = True,
) -> dict:
    """去重（取最前）：每个链接键保留最先出现的行，删除其后的重复行。

    删除分两类计数，便于用户判断是「纯冗余」还是「有信息冲突」：
    - exact：整行内容与保留行完全一致
    - diff ：链接键相同，但其余列内容不同
    链接列为空的行不参与去重，保持原样。
    """
    keys = key_list(source, column, ignore_case, trim)
    first: dict[str, int] = {}
    keep: list[list] = []
    removed: list[tuple[int, list]] = []
    removed_keys: list[str] = []
    exact = 0
    diff = 0
    blank_kept = 0

    for i, k in enumerate(keys):
        row = source.rows[i]
        if not k:
            keep.append(row)
            blank_kept += 1
            continue
        head = first.get(k)
        if head is None:
            first[k] = i
            keep.append(row)
            continue
        removed.append((i, row))
        removed_keys.append(k)
        if _same_row(row, source.rows[head]):
            exact += 1
        else:
            diff += 1

    before = source.n_rows
    source.rows = keep
    return {
        "removed": len(removed),
        "exact": exact,
        "diff": diff,
        "blank_kept": blank_kept,
        "before": before,
        "after": source.n_rows,
        "removed_rows": removed,
        "removed_keys": removed_keys,
    }
