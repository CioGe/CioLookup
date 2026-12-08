"""文件读写层：CSV / TSV / TXT / XLSX / XLSM / XLS。

xlsx/xlsm 走自研的纯标准库读写（见 xlsx_io.py），不再依赖 openpyxl——
openpyxl 导入时会连带 import numpy，numpy 的 C 扩展一旦与解释器 ABI 不匹配
（打包环境常见），会抛 SystemError 直接打挂 xlsx 加载。
csv 走标准库 csv；xls 走可选 xlrd。
"""

from __future__ import annotations

import csv
import io
import os
import re
import zipfile
from pathlib import Path
from typing import Any

from . import xlsx_io
from .table import Table, _dedupe_headers, to_text

SUPPORTED_EXTS = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls"}
EXCEL_EXTS = {".xlsx", ".xlsm"}
MAX_ROWS = 2_000_000  # 安全上限，防止误加载超大文件卡死


class LoadError(Exception):
    pass


# --------------------------------------------------------------------------
# 编码 / 分隔符探测
# --------------------------------------------------------------------------
# 常用汉字与标点：用于在 GB18030 / Big5 都能“合法解码”时判断哪种结果更像正常中文。
_COMMON_HANZI = set(
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工"
    "也能下过子说产种面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小"
    "物现实加量都两体制机当使点从业本去把性好应开它合还因由其些然前外天政四日那社义事平形"
    "相全表间样与关各重新线内数正心反你明看原又么利比或但质气第向道命此变条只没结解问意建"
    "月公无系军很情者最立代想已通并提直题程展五果料象员位入常文总次品式活设及管特件长求老"
    "头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做必战先回"
    "则任取据处理世车技且信马终号团该"
)
_COMMON_PUNCT = set("，。！？；：、“”‘’（）《》【】—…·")


def _decode_score(text: str) -> float:
    if not text:
        return 0.0
    good = sum(1 for ch in text if ch in _COMMON_HANZI or ch.isascii() or ch in _COMMON_PUNCT)
    return good / len(text)


def _decode_labeled(raw: bytes) -> tuple[str, str]:
    """解码并返回 (文本, 编码标签)，标签用于界面诊断提示。"""
    # UTF-16 带 BOM：Excel「Unicode 文本」导出的常见格式
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8"):
        try:
            text = raw.decode(enc)
            # utf-8-sig 对无 BOM 文件同样成功，标签按真实 BOM 判断
            return text, "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
        except UnicodeDecodeError:
            continue
    # GB18030 与 Big5 都能解码的字节序列不少：选“常用字符占比”更高的结果。
    best: tuple[float, str, str] | None = None  # (score, text, label)
    for enc, label in (("gb18030", "gb18030"), ("big5", "big5")):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _decode_score(text)
        if best is None or score > best[0]:
            best = (score, text, label)
    if best is not None:
        return best[1], best[2]
    # 所有严格解码都失败：文件已损坏。按 UTF-8 宽松解码保留中文主体，
    # 坏字节替换为 U+FFFD（界面给出警告）；只有结果离谱才退回 Latin-1。
    text = raw.decode("utf-8", errors="replace")
    if _decode_score(text) >= 0.3:
        return text, "utf-8(replace)"
    return raw.decode("latin-1"), "latin-1"


def _decode(raw: bytes) -> str:
    return _decode_labeled(raw)[0]


def _sniff_delimiter(sample: str, ext: str) -> str:
    if ext == ".tsv":
        return "\t"
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        return dialect.delimiter
    except Exception:
        # 回退：按首行各候选分隔符出现次数取最大
        first = sample.splitlines()[0] if sample.splitlines() else ""
        best, best_n = ",", 0
        for ch in (",", ";", "\t", "|"):
            n = first.count(ch)
            if n > best_n:
                best, best_n = ch, n
        return best


def _clean_rows(rows: list[list[Any]]) -> list[list[Any]]:
    """裁掉尾部全空行 / 全空列，避免 Excel 幽灵范围。"""
    while rows and all(to_text(c).strip() == "" for c in rows[-1]):
        rows.pop()
    if not rows:
        return rows
    width = max(len(r) for r in rows)
    keep = [False] * width
    for r in rows[:2000]:  # 采样判断空列
        for i, c in enumerate(r):
            if i < width and to_text(c).strip() != "":
                keep[i] = True
    if all(keep):
        return rows
    out = []
    for r in rows:
        out.append([r[i] if i < len(r) else "" for i in range(width) if keep[i]])
    return out


# --------------------------------------------------------------------------
# CSV
# --------------------------------------------------------------------------
def load_csv(path: str | Path, delimiter: str | None = None) -> Table:
    path = Path(path)
    raw = path.read_bytes()
    text, encoding = _decode_labeled(raw)
    if not text.strip():
        raise LoadError("empty file")
    delim = delimiter or _sniff_delimiter(text[:8192], path.suffix.lower())
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows: list[list[Any]] = []
    for i, row in enumerate(reader):
        if i >= MAX_ROWS:
            break
        # 与 XLSX 保持一致：保留原始空白，比较时由 normalize_key / trim 开关处理。
        rows.append(list(row))
    if not rows:
        raise LoadError("empty file")
    rows = _clean_rows(rows)
    headers_raw, body = rows[0], rows[1:]
    width = len(headers_raw)
    body = [r + [""] * (width - len(r)) if len(r) < width else r[:width] for r in body]
    table = Table(_dedupe_headers(headers_raw), body, name=path.stem, origin=path.name)
    table.encoding = encoding
    table.replacement_chars = text.count("\ufffd")
    table.truncated = len(body) >= MAX_ROWS
    return table


# --------------------------------------------------------------------------
# XLSX
# --------------------------------------------------------------------------
def sheet_names(path: str | Path) -> list[str]:
    path = Path(path)
    if path.suffix.lower() not in EXCEL_EXTS:
        return []
    return xlsx_io.sheet_names(path)


def load_xlsx(path: str | Path, sheet: str | None = None) -> Table:
    path = Path(path)
    try:
        header_raw, body, title = xlsx_io.read_sheet(path, sheet)
    except LoadError:
        raise
    except (zipfile.BadZipFile, ValueError, KeyError, OSError) as exc:
        raise LoadError(f"cannot read xlsx: {exc}") from exc

    rows = _clean_rows([list(header_raw)] + [list(r) for r in body])
    if not rows:
        raise LoadError("empty sheet")
    headers_raw, body_rows = rows[0], rows[1:]
    width = len(headers_raw)
    body_rows = [
        r + [""] * (width - len(r)) if len(r) < width else r[:width] for r in body_rows
    ]
    table = Table(
        _dedupe_headers(headers_raw), body_rows, name=path.stem, origin=path.name, sheet=title or ""
    )
    table.truncated = len(body_rows) >= MAX_ROWS
    return table


# --------------------------------------------------------------------------
# XLS (legacy)
# --------------------------------------------------------------------------
def load_xls(path: str | Path, sheet: str | None = None) -> Table:
    path = Path(path)
    try:
        import xlrd
    except ImportError as exc:
        raise LoadError("xlrd missing: legacy .xls not supported") from exc

    book = xlrd.open_workbook(str(path))
    sh = book.sheet_by_name(sheet) if sheet and sheet in book.sheet_names() else book.sheet_by_index(0)
    rows: list[list[Any]] = []
    for r in range(sh.nrows):
        row = []
        for c in range(sh.ncols):
            cell = sh.cell(r, c)
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                except Exception:
                    row.append(cell.value)
            elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                row.append(bool(cell.value))
            elif cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                row.append("")
            else:
                row.append(cell.value)
        rows.append(row)

    rows = _clean_rows(rows)
    if not rows:
        raise LoadError("empty sheet")
    headers_raw, body = rows[0], rows[1:]
    width = len(headers_raw)
    body = [r + [""] * (width - len(r)) if len(r) < width else r[:width] for r in body]
    table = Table(_dedupe_headers(headers_raw), body, name=path.stem, origin=path.name, sheet=sh.name)
    return table


# --------------------------------------------------------------------------
# 统一入口
# --------------------------------------------------------------------------
def load_table(path: str | Path, sheet: str | None = None) -> Table:
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise LoadError(f"unsupported extension: {ext}")
    if ext in EXCEL_EXTS:
        return load_xlsx(path, sheet)
    if ext == ".xls":
        return load_xls(path, sheet)
    return load_csv(path)


def load_from_bytes(filename: str, data: bytes, sheet: str | None = None) -> Table:
    """从上传的字节流加载。"""
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTS:
        raise LoadError(f"unsupported extension: {ext}")
    if ext in (".csv", ".tsv", ".txt"):
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as fh:
            fh.write(data)
            tmp = fh.name
        try:
            t = load_csv(tmp)
            t.origin = Path(filename).name
            t.name = Path(filename).stem
            return t
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    else:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as fh:
            fh.write(data)
            tmp = fh.name
        try:
            t = load_table(tmp, sheet)
            t.origin = Path(filename).name
            t.name = Path(filename).stem
            return t
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass


# --------------------------------------------------------------------------
# 写出
# --------------------------------------------------------------------------
INVALID_FS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_filename(name: str, fallback: str = "sheet", maxlen: int = 80) -> str:
    name = INVALID_FS.sub("_", str(name or "")).strip().strip(".")
    name = re.sub(r"\s+", " ", name)
    if not name:
        return fallback
    return name[:maxlen]


def write_csv(path: str | Path, headers: list, rows: list[list], delimiter: str = ",") -> str:
    path = Path(path)
    # utf-8-sig 保证 Excel 打开中文不乱码
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=delimiter, quoting=csv.QUOTE_MINIMAL)
        writer.writerow([to_text(h) for h in headers])
        for row in rows:
            writer.writerow([to_text(v) for v in row])
    return str(path)


def write_xlsx(path: str | Path, headers: list, rows: list[list]) -> str:
    """委托纯标准库实现（xlsx_io），保持与旧 openpyxl 版本一致的单元格语义。"""
    return xlsx_io.write_xlsx(path, headers, rows)


def zip_dir(dirpath: str | Path, zippath: str | Path) -> str:
    dirpath = Path(dirpath)
    with zipfile.ZipFile(zippath, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(dirpath.iterdir()):
            if f.is_file():
                zf.write(f, arcname=f.name)
    return str(zippath)
