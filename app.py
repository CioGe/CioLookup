#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CioLookup —— 本地表格比对工具（免安装 / 离线 / 中英双语）。

启动后自动打开浏览器访问本地服务，所有数据只在本机内存中处理，不上传任何服务器。
"""

from __future__ import annotations

import argparse
import base64
import hmac
import json
import os
import secrets
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from core import __version__, engine
from core.loader import (
    LoadError,
    load_from_bytes,
    safe_filename,
    sheet_names,
    write_csv,
    write_xlsx,
    zip_dir,
)
from core.table import Table
APP_NAME = "CioLookup"
MAX_LOG_KEYS = 5000
UNDO_DEPTH = 8

# 每次启动生成一次性令牌，页面通过 meta 标签获取；用于阻断其他网页对本地 API 的跨站调用。
APP_TOKEN = secrets.token_urlsafe(32)


# --------------------------------------------------------------------------
# 资源路径（兼容 PyInstaller onefile）
# --------------------------------------------------------------------------
def resource_root() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    else:
        base = Path(__file__).resolve().parent
    return base


WEB_DIR = resource_root() / "web"
ASSETS_DIR = resource_root() / "assets"


# --------------------------------------------------------------------------
# 会话状态
# --------------------------------------------------------------------------
class Session:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.source: Table | None = None
        self.reference: Table | None = None
        self.column: str = ""
        self.ignore_case: bool = False
        self.trim: bool = True
        self.undo: list[dict] = []
        self.logs: list[dict] = []
        self._log_id = 0
        self._status: list[int] | None = None
        self._ref_status: list[int] | None = None
        self._group_cache: dict[tuple, dict[str, int]] = {}
        self._dup: list[int] | None = None
        self._dup_keys = 0
        self.sort: dict[str, dict] = {}   # {"source": {"column":..,"dir":..}, ...}
        self.dup_only = False             # 工作表是否只看重复项
        self.last_stats: dict | None = None

    # -- 基础 ------------------------------------------------------
    def invalidate(self) -> None:
        self._status = None
        self._ref_status = None
        self._dup = None
        self._dup_keys = 0
        self._group_cache.clear()

    def dup_indices(self) -> list[int]:
        """工作表里链接列重复的行（按当前物理顺序），供「重复项」视图使用。"""
        if not (self.source and self.column):
            return []
        if self._dup is None:
            keys = engine.key_list(self.source, self.column, self.ignore_case, self.trim)
            counts: dict[str, int] = {}
            for k in keys:
                if k:
                    counts[k] = counts.get(k, 0) + 1
            self._dup = [i for i, k in enumerate(keys) if k and counts[k] > 1]
            self._dup_keys = sum(1 for n in counts.values() if n > 1)
        return self._dup

    def dup_key_count(self) -> int:
        self.dup_indices()
        return self._dup_keys

    def common_columns(self) -> list[str]:
        if not self.source or not self.reference:
            return []
        ref = set(self.reference.headers)
        return [h for h in self.source.headers if h in ref]

    def ensure_column(self) -> str:
        common = self.common_columns()
        if self.column in common:
            return self.column
        if common and self.source and self.reference:
            self.column = engine.guess_key_column(
                self.source, self.reference, common, self.ignore_case, self.trim
            )
        else:
            self.column = common[0] if common else ""
        return self.column

    def status(self) -> list[int] | None:
        if not (self.source and self.reference and self.column):
            return None
        if self._status is None:
            self._status = engine.status_list(
                self.source, self.reference, self.column, self.ignore_case, self.trim
            )
        return self._status

    def ref_status(self) -> list[int] | None:
        """参考表每行状态：1 = 仅参考表有，3 = 共有（相对源表而言）。"""
        if not (self.source and self.reference and self.column):
            return None
        if self._ref_status is None:
            self._ref_status = engine.status_list(
                self.reference, self.source, self.column, self.ignore_case, self.trim
            )
        return self._ref_status

    # -- 日志 ------------------------------------------------------
    def add_log(self, op: str, **payload) -> dict:
        self._log_id += 1
        entry = {"id": self._log_id, "op": op, "ts": time.time(), **payload}
        for k in ("keys",):
            if isinstance(entry.get(k), dict):
                entry[k] = {
                    tone: {"total": len(v), "sample": v[:MAX_LOG_KEYS]}
                    for tone, v in entry[k].items()
                }
        self.logs.append(entry)
        if len(self.logs) > 60:
            self.logs.pop(0)
        return entry

    # -- 撤销 ------------------------------------------------------
    def push_undo(self, record: dict) -> None:
        self.undo.append(record)
        if len(self.undo) > UNDO_DEPTH:
            self.undo.pop(0)

    def do_undo(self) -> dict | None:
        if not self.undo:
            return None
        rec = self.undo.pop()
        t: Table = self.source
        kind = rec["kind"]
        if kind == "columns_appended":
            # 删除新增列 + 截断追加行
            for _ in range(rec["new_cols"]):
                if t.headers:
                    t.drop_column(t.headers[-1])
            del t.rows[rec["rows_before"] :]
            # 同名列更新的旧值恢复
            for name, old_vals in rec.get("cell_restore") or []:
                if not t.has(name):
                    continue
                idx = t.index_of(name)
                for row, v in zip(t.rows, old_vals):
                    if idx < len(row):
                        row[idx] = v
        elif kind == "rows_removed":
            for pos, row in rec["removed"]:
                t.rows.insert(min(pos, len(t.rows)), row)
        elif kind == "rows_appended":
            del t.rows[rec["rows_before"] :]
        self.invalidate()
        return rec

    def reset_soft(self) -> None:
        self.undo.clear()
        self.logs.clear()
        self._status = None
        self._ref_status = None
        self.last_stats = None

    # -- 序列化 ----------------------------------------------------
    def state(self) -> dict:
        common = self.common_columns()
        src_meta = self.source.meta() if self.source else None
        dup_rows = 0
        if src_meta:
            # 只在需要时统计，避免每次状态推送都全表扫一遍
            if self.dup_only:
                dup_rows = len(self.dup_indices())
            src_meta["view_rows"] = dup_rows if self.dup_only else src_meta["rows"]
            src_meta["dup_rows"] = dup_rows
            src_meta["dup_keys"] = self.dup_key_count() if self.dup_only else 0
        return {
            "version": __version__,
            "column": self.ensure_column(),
            "common_columns": common,
            "ignore_case": self.ignore_case,
            "trim": self.trim,
            "sort": self.sort,
            "dup_only": bool(self.dup_only and src_meta),
            "can_compare": bool(self.source and self.reference and self.column),
            "source": src_meta,
            "reference": self.reference.meta() if self.reference else None,
            "logs": [
                {
                    **{k: v for k, v in e.items() if k != "keys"},
                    "keyBuckets": {
                        tone: info["total"] for tone, info in (e.get("keys") or {}).items()
                    },
                }
                for e in self.logs[-30:]
            ],
            "can_undo": bool(self.undo),
            "undo_label": self.undo[-1]["op"] if self.undo else "",
            "last_stats": self.last_stats,
        }


SESSION = Session()


# --------------------------------------------------------------------------
# 导出辅助
# --------------------------------------------------------------------------
def export_full(table: Table, fmt: str, out_dir: Path) -> Path:
    stem = safe_filename(table.name or "CioLookup_export", "CioLookup_export")
    if fmt == "xlsx":
        p = out_dir / f"{stem}.xlsx"
        write_xlsx(p, table.headers, table.rows)
    else:
        p = out_dir / f"{stem}.csv"
        write_csv(p, table.headers, table.rows)
    return p


def export_split(
    table: Table, column: str, fmt: str, prefix: str, out_dir: Path
) -> tuple[Path, int]:
    """按列分割写出文件，返回 (zip 路径, 实际分组数)。

    清洗后的文件名可能碰撞（如 a/b 与 a:b 都变成 a_b），这里追加序号避免静默覆盖。
    """
    groups = engine.split_rows_by_column(table, column)
    sub = out_dir / "split"
    sub.mkdir(parents=True, exist_ok=True)
    used: set[str] = set()
    for label, rows in groups:
        label = label if label else "_empty_"
        base = safe_filename(f"{prefix}{label}", "item")
        name = base
        i = 2
        while name.casefold() in used:
            name = safe_filename(f"{base}_{i}", "item")
            i += 1
        used.add(name.casefold())
        if fmt == "xlsx":
            write_xlsx(sub / f"{name}.xlsx", table.headers, rows)
        else:
            write_csv(sub / f"{name}.csv", table.headers, rows)
    zp = out_dir / f"{safe_filename(prefix or table.name)}_split_{len(groups)}.zip"
    return Path(zip_dir(sub, zp)), len(groups)


# --------------------------------------------------------------------------
# HTTP Handler
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{__version__}"
    protocol_version = "HTTP/1.1"
    _raw: bytes | None = None  # 本次请求的原始 body（每条请求重置）

    # ---- 基础 ---------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # 静默
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_out(self, data: dict, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def err(self, msg: str, code: int = 400) -> None:
        self.json_out({"ok": False, "error": msg}, code)

    def authorized(self) -> bool:
        """校验一次性令牌，并拒绝来自其他站点的跨域写请求。"""
        token = self.headers.get("X-CIO-Token") or ""
        if not hmac.compare_digest(token, APP_TOKEN):
            return False
        origin = self.headers.get("Origin")
        if origin:
            if urlparse(origin).netloc != (self.headers.get("Host") or ""):
                return False
        return True

    def read_json(self) -> dict:
        raw = self._body()
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return {}

    def _body(self) -> bytes:
        """整条请求体只在入口读一次。

        未读完的请求体残留在 keep-alive 连接里，会被下一个请求当成请求行解析，
        表现为 ``501 Unsupported method ('{}POST')`` 这种诡异报错。
        """
        if self._raw is None:
            length = int(self.headers.get("Content-Length") or 0)
            self._raw = self.rfile.read(length) if length else b""
        return self._raw

    # ---- 路由 ---------------------------------------------------
    def do_GET(self) -> None:
        self._raw = None
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            return self.serve_index()
        if path.startswith("/api/") and not self.authorized():
            return self.err("forbidden", 403)
        if path == "/api/state":
            with SESSION.lock:
                return self.json_out({"ok": True, "state": SESSION.state()})
        if path == "/api/log/items":
            qs = parse_qs(parsed.query)
            return self.handle_log_items(qs)
        if path.startswith("/web/") or path.startswith("/assets/") or path.startswith("/samples/"):
            rel = path.lstrip("/")
            ctype = guess_ctype(rel)
            return self.serve_static(rel, ctype)
        if path == "/favicon.ico":
            return self.serve_static("assets/favicon.png", "image/png")
        return self.err("not found", 404)

    def do_POST(self) -> None:
        self._raw = None
        path = urlparse(self.path).path
        if not self.authorized():
            return self.err("forbidden", 403)
        self._body()  # 先读完请求体，保证 keep-alive 连接干净
        routes = {
            "/api/load": self.handle_load,
            "/api/unload": self.handle_unload,
            "/api/lookup": self.handle_lookup,
            "/api/columns": self.handle_columns,
            "/api/compare": self.handle_compare,
            "/api/sort": self.handle_sort,
            "/api/dup-filter": self.handle_dup_filter,
            "/api/op": self.handle_op,
            "/api/preview": self.handle_preview,
            "/api/export": self.handle_export,
            "/api/undo": self.handle_undo,
            "/api/reset": self.handle_reset,
            "/api/sheets": self.handle_sheets,
            "/api/column-values": self.handle_column_values,
            "/api/quit": self.handle_quit,
        }
        fn = routes.get(path)
        if not fn:
            return self.err("not found", 404)
        try:
            fn()
        except LoadError as exc:
            self.err(str(exc))
        except KeyError as exc:
            self.err(f"column not found: {exc}")
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self.err(f"{type(exc).__name__}: {exc}", 500)

    # ---- 静态 ---------------------------------------------------
    def serve_index(self) -> None:
        """把本次启动的 API 令牌注入首页 meta 标签。"""
        p = resource_root() / "index.html"
        try:
            html = p.read_text(encoding="utf-8").replace("__CIO_TOKEN__", APP_TOKEN)
        except OSError:
            return self.err("not found", 404)
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def serve_static(self, rel: str, ctype: str) -> None:
        p = (resource_root() / rel).resolve()
        root = resource_root().resolve()
        if not p.is_relative_to(root) or not p.is_file():
            return self.err("not found", 404)
        self._send(200, p.read_bytes(), ctype)

    # ---- 文件加载 -----------------------------------------------
    def handle_load(self) -> None:
        """支持两种上传：原始字节流（推荐，走 query 参数）或 JSON+base64。"""
        qs = parse_qs(urlparse(self.path).query)
        via_query = bool(qs)
        if via_query:
            role = (qs.get("role") or [""])[0]
            filename = unquote((qs.get("filename") or ["table.csv"])[0])
            sheet = (qs.get("sheet") or [""])[0] or None
            payload = self._body()
            b64 = ""
        else:
            data = self.read_json()
            role = data.get("role")
            filename = data.get("filename") or "table.csv"
            sheet = data.get("sheet") or None
            b64 = data.get("data") or ""
            try:
                payload = base64.b64decode(b64.split(",")[-1])
            except Exception:
                return self.err("bad payload")

        if role not in ("source", "reference"):
            return self.err("bad role")
        if not payload:
            return self.err("empty payload")

        with SESSION.lock:
            table = load_from_bytes(filename, payload, sheet)
            if role == "source":
                SESSION.source = table
            else:
                SESSION.reference = table
            SESSION.ensure_column()
            SESSION.invalidate()
            SESSION.last_stats = None
            SESSION.undo.clear()
            SESSION.sort.pop(role, None)
            if role == "source":
                SESSION.dup_only = False
            SESSION.add_log(
                "load",
                tone="info",
                role=role,
                detail={
                    "name": table.name,
                    "origin": table.origin,
                    "rows": table.n_rows,
                    "cols": table.n_cols,
                },
            )
            warnings = []
            if table.encoding == "latin-1":
                warnings.append("warn.encoding.latin1")
            elif table.encoding == "utf-8(replace)":
                warnings.append("warn.encoding.replace")
            if table.replacement_chars:
                warnings.append(("warn.replacement", table.replacement_chars))
            return self.json_out(
                {
                    "ok": True,
                    "state": SESSION.state(),
                    "sheets": sheet_names_from(filename, payload),
                    "encoding": table.encoding,
                    "warnings": warnings,
                }
            )

    def handle_sheets(self) -> None:
        data = self.read_json()
        try:
            payload = base64.b64decode((data.get("data") or "").split(",")[-1])
        except Exception:
            return self.err("bad payload")
        return self.json_out(
            {"ok": True, "sheets": sheet_names_from(data.get("filename") or "", payload)}
        )

    def handle_unload(self) -> None:
        data = self.read_json()
        role = data.get("role")
        with SESSION.lock:
            if role == "source":
                SESSION.source = None
            elif role == "reference":
                SESSION.reference = None
            SESSION.invalidate()
            SESSION.last_stats = None
            SESSION.undo.clear()
            SESSION.sort.pop(role, None)
            if role == "source":
                SESSION.dup_only = False
            return self.json_out({"ok": True, "state": SESSION.state()})

    # ---- 链接列 / 列筛选 ----------------------------------------
    def handle_lookup(self) -> None:
        data = self.read_json()
        with SESSION.lock:
            col = data.get("column") or ""
            common = SESSION.common_columns()
            if col and col not in common:
                return self.err("lookup column must exist in both tables with identical header")
            SESSION.column = col
            SESSION.ignore_case = bool(data.get("ignore_case", SESSION.ignore_case))
            SESSION.trim = bool(data.get("trim", SESSION.trim))
            SESSION.invalidate()
            SESSION.last_stats = None
            if not col:
                SESSION.dup_only = False
            return self.json_out({"ok": True, "state": SESSION.state()})

    def handle_columns(self) -> None:
        data = self.read_json()
        role = data.get("role")
        keep = data.get("columns") or []
        if role not in ("source", "reference"):
            return self.err("bad role")
        with SESSION.lock:
            table = SESSION.source if role == "source" else SESSION.reference
            if table is None:
                return self.err("table not loaded")
            if not keep:
                return self.err("at least one column must be kept")
            if role == "source" and SESSION.column and SESSION.column not in keep:
                return self.err("lookup column cannot be filtered out")
            new_table = table.select_columns(keep)
            new_table.name = table.name
            if role == "source":
                SESSION.source = new_table
            else:
                SESSION.reference = new_table
            SESSION.ensure_column()
            SESSION.invalidate()
            SESSION.last_stats = None
            SESSION.undo.clear()
            cur_sort = SESSION.sort.get(role)
            if cur_sort and cur_sort["column"] not in keep:
                SESSION.sort.pop(role, None)
            SESSION.add_log(
                "columns",
                tone="info",
                role=role,
                detail={"kept": len(keep), "dropped": table.n_cols - len(keep)},
            )
            return self.json_out({"ok": True, "state": SESSION.state(), "preview": new_table.preview(0, 120)})

    # ---- 比对 ---------------------------------------------------
    def handle_compare(self) -> None:
        data = self.read_json()
        with SESSION.lock:
            if not (SESSION.source and SESSION.reference):
                return self.err("both tables required")
            col = data.get("column") or SESSION.ensure_column()
            if not col:
                return self.err("no common column")
            if col not in SESSION.common_columns():
                return self.err("lookup column must exist in both tables")
            SESSION.column = col
            if "ignore_case" in data:
                SESSION.ignore_case = bool(data["ignore_case"])
            if "trim" in data:
                SESSION.trim = bool(data["trim"])
            SESSION.invalidate()

            stats = engine.compare(
                SESSION.source, SESSION.reference, col, SESSION.ignore_case, SESSION.trim
            )
            SESSION.last_stats = stats

            src_keys = engine.key_list(SESSION.source, col, SESSION.ignore_case, SESSION.trim)
            ref_keys = engine.key_list(SESSION.reference, col, SESSION.ignore_case, SESSION.trim)
            src_set, ref_set = set(k for k in src_keys if k), set(k for k in ref_keys if k)
            common, src_only, ref_only = src_set & ref_set, src_set - ref_set, ref_set - src_set
            SESSION.add_log(
                "compare",
                tone="info",
                column=col,
                stats=stats,
                keys={
                    "common": [k for k in dict.fromkeys(src_keys) if k in common],
                    "src_only": [k for k in dict.fromkeys(src_keys) if k in src_only],
                    "ref_only": [k for k in dict.fromkeys(ref_keys) if k in ref_only],
                },
            )
            return self.json_out({"ok": True, "state": SESSION.state(), "stats": stats})

    # ---- 排序 / 重复项视图 --------------------------------------
    def handle_sort(self) -> None:
        """按列原地排序；空值恒排最后。"""
        data = self.read_json()
        role = data.get("role") or "source"
        column = data.get("column") or ""
        if role not in ("source", "reference"):
            return self.err("bad role")
        desc = (data.get("dir") or "asc") == "desc"
        with SESSION.lock:
            table = SESSION.source if role == "source" else SESSION.reference
            if table is None:
                return self.err("table not loaded")
            if not column or not table.has(column):
                return self.err("column not found")
            res = engine.sort_rows(table, column, desc)
            SESSION.sort[role] = {"column": column, "dir": res["dir"]}
            SESSION.invalidate()
            return self.json_out({"ok": True, "result": res, "state": SESSION.state()})

    def handle_dup_filter(self) -> None:
        """切换工作表「只看重复项」视图。没有重复项时自动关闭并回报 0。"""
        data = self.read_json()
        want = bool(data.get("dup_only"))
        with SESSION.lock:
            if SESSION.source is None:
                return self.err("source table not loaded")
            dup_rows = 0
            if want:
                if not SESSION.column:
                    return self.err("no common column")
                dup_rows = len(SESSION.dup_indices())
                if not dup_rows:
                    want = False
            SESSION.dup_only = want
            return self.json_out(
                {
                    "ok": True,
                    "dup_only": want,
                    "dup_rows": dup_rows,
                    "dup_keys": SESSION.dup_key_count() if want else 0,
                    "state": SESSION.state(),
                }
            )

    # ---- 操作 ---------------------------------------------------
    def handle_op(self) -> None:
        data = self.read_json()
        action = data.get("action")
        params = data.get("params") or {}
        with SESSION.lock:
            src, ref = SESSION.source, SESSION.reference
            if src is None or ref is None:
                return self.err("both tables required")
            col = SESSION.column or SESSION.ensure_column()
            if not col:
                return self.err("no common column")
            ic, tr = SESSION.ignore_case, SESSION.trim
            rows_before = src.n_rows
            cols_before = src.n_cols

            if action == "mark":
                header = params.get("header") or "Lookup Status"
                res = engine.op_mark(
                    src, ref, col, header, ic, tr, bool(params.get("append_ref_only"))
                )
                SESSION.push_undo(
                    {
                        "kind": "columns_appended",
                        "op": action,
                        "new_cols": src.n_cols - cols_before,
                        "rows_before": rows_before,
                    }
                )
                SESSION.add_log("mark", tone="info", column=col, result=res,
                                keys=_mark_keys(src, res["column_added"]))

            elif action == "keep_src_only":
                ref_set = {k for k in engine.key_list(ref, col, ic, tr) if k}
                keys = engine.key_list(src, col, ic, tr)
                removed_idx = [i for i, k in enumerate(keys) if k and k in ref_set]
                removed = [(i, src.rows[i]) for i in removed_idx]
                src_only_keys = [k for i, k in enumerate(keys) if not (k and k in ref_set)]
                res = engine.op_keep_src_only(src, ref, col, ic, tr)
                SESSION.push_undo({"kind": "rows_removed", "op": action, "removed": removed})
                SESSION.add_log("keep_src_only", tone="src_only", column=col, result=res,
                                keys={"src_only": src_only_keys})

            elif action == "keep_common":
                ref_set = {k for k in engine.key_list(ref, col, ic, tr) if k}
                keys = engine.key_list(src, col, ic, tr)
                removed_idx = [i for i, k in enumerate(keys) if k and k not in ref_set]
                removed = [(i, src.rows[i]) for i in removed_idx]
                common_keys = [k for i, k in enumerate(keys) if k and k in ref_set]
                res = engine.op_keep_common(src, ref, col, ic, tr)
                SESSION.push_undo({"kind": "rows_removed", "op": action, "removed": removed})
                SESSION.add_log("keep_common", tone="common", column=col, result=res,
                                keys={"common": common_keys})

            elif action == "dedupe":
                res = engine.op_dedupe(src, col, ic, tr)
                removed = res.pop("removed_rows")
                removed_keys = res.pop("removed_keys")
                SESSION.push_undo({"kind": "rows_removed", "op": action, "removed": removed})
                SESSION.add_log("dedupe", tone="common", column=col, result=res,
                                keys={"common": removed_keys})
                # 去重后已无重复项，视图回到全部，避免停在空列表上
                SESSION.dup_only = False

            elif action == "append_ref_only":
                ref_keys = engine.key_list(ref, col, ic, tr)
                src_set = {k for k in engine.key_list(src, col, ic, tr) if k}
                new_keys = [k for k in dict.fromkeys(ref_keys) if k and k not in src_set]
                res = engine.op_append_ref_only(src, ref, col, ic, tr)
                SESSION.push_undo(
                    {"kind": "rows_appended", "op": action, "rows_before": rows_before}
                )
                SESSION.add_log("append_ref_only", tone="ref_only", column=col, result=res,
                                keys={"ref_only": new_keys})

            elif action == "merge_columns":
                ref_cols = [c for c in (params.get("columns") or []) if ref.has(c)]
                upd_cols = [
                    c
                    for c in (params.get("update_columns") or [])
                    if ref.has(c) and src.has(c) and c != col
                ]
                if not ref_cols and not upd_cols:
                    return self.err("no reference column selected")
                res = engine.op_merge_columns(
                    src, ref, col, ref_cols, ic, tr,
                    update_columns=upd_cols,
                    overwrite=bool(params.get("overwrite")),
                )
                rec = {
                    "kind": "columns_appended",
                    "op": action,
                    "new_cols": src.n_cols - cols_before,
                    "rows_before": rows_before,
                }
                if res.get("snapshot"):
                    # 同名列的原值随撤销一并恢复
                    rec["cell_restore"] = res.pop("snapshot")
                SESSION.push_undo(rec)
                SESSION.add_log(
                    "merge_columns", tone="common", column=col, result=res,
                    extra={"columns": res["merged"], "updated": res["updated_cols"]},
                )
            elif action == "add_column":
                name = params.get("header") or "New Column"
                default = params.get("default", "")
                added = src.add_column(name, [default] * src.n_rows)
                SESSION.push_undo(
                    {
                        "kind": "columns_appended",
                        "op": action,
                        "new_cols": 1,
                        "rows_before": rows_before,
                    }
                )
                res = {"column_added": added}
                SESSION.add_log("add_column", tone="info", column=col, result=res)
            else:
                return self.err("unknown action")

            SESSION.invalidate()
            SESSION.last_stats = engine.compare(src, ref, col, ic, tr)
            return self.json_out(
                {
                    "ok": True,
                    "action": action,
                    "result": res,
                    "state": SESSION.state(),
                    "preview": src.preview(0, 120, SESSION.status()),
                }
            )

    # ---- 预览 ---------------------------------------------------
    def handle_preview(self) -> None:
        data = self.read_json()
        role = data.get("role") or "source"
        try:
            offset = max(0, int(data.get("offset") or 0))
            limit = min(500, max(1, int(data.get("limit") or 200)))
        except (TypeError, ValueError):
            return self.err("bad pagination")
        with SESSION.lock:
            table = SESSION.source if role == "source" else SESSION.reference
            if table is None:
                return self.json_out({"ok": False, "error": "not loaded"})
            if role == "source" and SESSION.dup_only:
                return self.json_out(
                    {
                        "ok": True,
                        "preview": table.preview_index(
                            SESSION.dup_indices(), offset, limit, SESSION.status()
                        ),
                    }
                )
            status = SESSION.status() if role == "source" else SESSION.ref_status()
            return self.json_out(
                {"ok": True, "preview": table.preview(offset, limit, status)}
            )

    # ---- 列取值统计（导出分割用） -------------------------------
    def handle_column_values(self) -> None:
        data = self.read_json()
        col = data.get("column") or ""
        with SESSION.lock:
            src = SESSION.source
            if src is None or not col or not src.has(col):
                return self.err("column not found")
            key = (id(src), src.n_rows, src.n_cols, col)
            counts = SESSION._group_cache.get(key)
            if counts is None:
                counts = engine.count_groups_by_column(src, col)
                SESSION._group_cache[key] = counts
            return self.json_out(
                {
                    "ok": True,
                    "count": len(counts),
                    "sample": [
                        {"label": label, "rows": n}
                        for label, n in list(counts.items())[:8]
                    ],
                }
            )

    # ---- 导出 ---------------------------------------------------
    def handle_export(self) -> None:
        data = self.read_json()
        mode = data.get("mode") or "full"
        fmt = data.get("format") or "csv"
        if fmt not in ("csv", "xlsx"):
            return self.err("unsupported export format")
        with SESSION.lock:
            src = SESSION.source
            if src is None:
                return self.err("source table not loaded")
            # 临时目录随 with 退出自动删除，避免完整数据副本残留在系统 temp。
            with tempfile.TemporaryDirectory(prefix="ciolookup_") as tmpdir:
                tmp = Path(tmpdir)
                if mode == "split":
                    col = data.get("column")
                    if not col or not src.has(col):
                        return self.err("split column not found")
                    prefix = data.get("prefix") or ""
                    path, groups = export_split(src, col, fmt, prefix, tmp)
                    SESSION.add_log(
                        "export_split",
                        tone="info",
                        column=col,
                        result={"files": groups, "rows": src.n_rows, "format": fmt},
                        extra={"split_column": col},
                    )
                else:
                    path = export_full(src, fmt, tmp)
                    SESSION.add_log(
                        "export_full",
                        tone="info",
                        result={"rows": src.n_rows, "cols": src.n_cols, "format": fmt},
                    )
                blob = path.read_bytes()
                ctype = (
                    "application/zip"
                    if path.suffix == ".zip"
                    else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    if path.suffix == ".xlsx"
                    else "text/csv; charset=utf-8"
                )
                fname = path.name
        self._send(
            200,
            blob,
            ctype,
            {"Content-Disposition": f"attachment; filename*=UTF-8''{quote_name(fname)}"},
        )

    # ---- 撤销 / 重置 --------------------------------------------
    def handle_undo(self) -> None:
        with SESSION.lock:
            rec = SESSION.do_undo()
            if rec:
                SESSION.add_log("undo", tone="info", result={"op": rec["op"]})
            return self.json_out(
                {
                    "ok": True,
                    "undone": rec["op"] if rec else None,
                    "state": SESSION.state(),
                    "preview": SESSION.source.preview(0, 120, SESSION.status())
                    if SESSION.source
                    else None,
                }
            )

    def handle_reset(self) -> None:
        with SESSION.lock:
            SESSION.reset_soft()
            return self.json_out({"ok": True, "state": SESSION.state()})

    def handle_quit(self) -> None:
        self.json_out({"ok": True})
        threading.Thread(target=_shutdown, daemon=True).start()

    # ---- 日志条目 -----------------------------------------------
    def handle_log_items(self, qs: dict) -> None:
        try:
            log_id = int((qs.get("id") or ["0"])[0])
        except ValueError:
            return self.err("bad id")
        tone = (qs.get("tone") or ["common"])[0]
        try:
            offset = max(0, int((qs.get("offset") or ["0"])[0]))
            limit = min(500, max(1, int((qs.get("limit") or ["200"])[0])))
        except ValueError:
            return self.err("bad pagination")
        with SESSION.lock:
            entry = next((e for e in SESSION.logs if e["id"] == log_id), None)
            if not entry:
                return self.err("log not found", 404)
            bucket = (entry.get("keys") or {}).get(tone) or {"total": 0, "sample": []}
            sample = bucket["sample"]
            return self.json_out(
                {
                    "ok": True,
                    "total": bucket["total"],
                    "offset": offset,
                    "items": sample[offset : offset + limit],
                }
            )


def _mark_keys(table: Table, col: str, limit: int = 999999) -> dict:
    idx = table.index_of(col)
    key_idx = SESSION.source.index_of(SESSION.column) if SESSION.column else 0
    buckets = {"src_only": [], "ref_only": [], "common": []}
    tone_map = {1: "src_only", 2: "ref_only", 3: "common"}
    for r in table.rows:
        v = r[idx] if idx < len(r) else ""
        if v in tone_map:
            buckets[tone_map[int(v)]].append(str(r[key_idx]) if key_idx < len(r) else "")
    return buckets


def sheet_names_from(filename: str, payload: bytes) -> list[str]:
    ext = Path(filename).suffix.lower()
    if ext not in (".xlsx", ".xlsm", ".xls"):
        return []
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as fh:
        fh.write(payload)
        tmp = fh.name
    try:
        return sheet_names(tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def quote_name(name: str) -> str:
    return quote(name, safe="")


def _shutdown() -> None:
    time.sleep(0.5)
    os._exit(0)


CTYPE_MAP = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
}


def guess_ctype(rel: str) -> str:
    return CTYPE_MAP.get(Path(rel).suffix.lower(), "application/octet-stream")


# --------------------------------------------------------------------------
# 启动
# --------------------------------------------------------------------------
def open_server(host: str, preferred: int) -> ThreadingHTTPServer:
    """绑定 HTTP 服务：优先用指定端口，被占用时回退到系统分配的端口。

    直接构造服务器而不是先探测再绑定——裸 socket 预检会因 TIME_WAIT
    把刚释放的端口误判为占用，而 HTTPServer 自身带 SO_REUSEADDR。
    """
    if preferred:
        try:
            httpd = ThreadingHTTPServer((host, preferred), Handler)
            httpd.daemon_threads = True
            return httpd
        except OSError as exc:
            print(f"[warn] port {preferred} unavailable ({exc}); using a free port", flush=True)
    httpd = ThreadingHTTPServer((host, 0), Handler)
    httpd.daemon_threads = True
    return httpd


def main() -> None:
    parser = argparse.ArgumentParser(description="CioLookup")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--host", default="127.0.0.1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--window", action="store_true", help="原生窗口（pywebview，默认打包版启用）")
    mode.add_argument("--browser", action="store_true", help="用系统浏览器打开")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    httpd = open_server(args.host, args.port)
    port = httpd.server_address[1]
    url = f"http://{args.host}:{port}/"

    banner = f"""
  CioLookup v{__version__}
  ---------------------------------------------
  Local:  {url}
  Data stays on this machine. Press Ctrl+C to quit.
"""
    print(banner, flush=True)

    # 打包版默认原生窗口；pywebview 缺失或启动失败时自动回退浏览器
    window_mode = args.window or (not args.browser and getattr(sys, "frozen", False))
    if window_mode and run_window(httpd, url):
        return  # run_window 内部在窗口关闭后退出进程

    if not args.no_browser and not window_mode:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        httpd.server_close()


def run_window(httpd: ThreadingHTTPServer, url: str) -> bool:
    """尝试用 pywebview 起一个原生窗口。

    成功：阻塞直到窗口关闭，随后整个进程退出。
    失败：打印原因并返回 False，调用方回退到浏览器模式（服务可直接复用）。
    """
    try:
        import webview
    except Exception as e:  # ImportError / 平台依赖缺失
        print(f"[window] pywebview 不可用，改用浏览器模式：{e}", flush=True)
        return False
    try:
        webview.create_window("CioLookup", url, width=1480, height=940, min_size=(1100, 720))
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        webview.start()
        os._exit(0)  # 窗口已关闭：连同后台服务一起退出
    except Exception as e:
        print(f"[window] 原生窗口启动失败，改用浏览器模式：{e}", flush=True)
        return False
    return True


if __name__ == "__main__":
    main()
