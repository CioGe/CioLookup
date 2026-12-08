"""纯标准库 XLSX 读写。

替代 openpyxl：后者导入时会连带 import numpy，而 numpy 的 C 扩展一旦与
解释器 ABI 不匹配（常见于打包环境 / 混装多个 numpy 版本），会抛出
``SystemError: module numpy._core._multiarray_umath uses unknown slot ID``
这类错误，直接把 xlsx 加载打挂。

xlsx 本质是 zip + XML，标准库完全够用：

- 读取：zipfile + xml.etree.iterparse 流式解析，内存占用与行数线性但常数很小
- 写出：手写最小可用 OOXML 包，单元格用 inlineStr（免维护 sharedStrings）

支持：多工作表、共享字符串、富文本、内联字符串、布尔、错误值、公式缓存值、
日期 / 时间（含 1900 闰年 bug 与 1904 工作簿）、稀疏行列。
"""

from __future__ import annotations

import re
import zipfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterator

import xml.etree.ElementTree as ET

MAIN_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"

# 预拼好的完整标签，避免热循环里反复做字符串拼接 / rsplit
_ROW_TAG = MAIN_NS + "row"
_SD_TAG = MAIN_NS + "sheetData"
_C_TAG = MAIN_NS + "c"
_V_TAG = MAIN_NS + "v"
_IS_TAG = MAIN_NS + "is"
_T_TAG = MAIN_NS + "t"
_SI_TAG = MAIN_NS + "si"

# 内置日期 / 时间数字格式
_BUILTIN_DATE_FMTS = {
    14, 15, 16, 17, 18, 19, 20, 21, 22,  # 日期与时间
    27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 50, 51, 52, 53, 54, 55, 56, 57, 58,
    45, 46, 47,  # 时间（mm:ss 等）
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(el: ET.Element, name: str) -> str | None:
    """属性读取快路径：OOXML 里 r/t/s 等属性均不带命名空间。"""
    val = el.attrib.get(name)
    if val is not None:
        return val
    for key, v in el.attrib.items():
        if _local(key) == name:
            return v
    return None


# --------------------------------------------------------------------------
# 包结构：工作表清单 / 样式
# --------------------------------------------------------------------------
def _read_xml(zf: zipfile.ZipFile, name: str) -> ET.Element | None:
    try:
        with zf.open(name) as fh:
            return ET.parse(fh).getroot()
    except (KeyError, ET.ParseError, OSError):
        return None


def _workbook_info(zf: zipfile.ZipFile) -> tuple[list[tuple[str, str]], bool]:
    """返回 ([(工作表名, zip 内路径)], 是否 1904 日期系统)。"""
    root = _read_xml(zf, "xl/workbook.xml")
    if root is None:
        raise ValueError("workbook.xml missing")

    date1904 = False
    pr = root.find(f"{MAIN_NS}workbookPr")
    if pr is not None:
        date1904 = _attr(pr, "date1904") in ("1", "true", "TRUE")

    # rId -> target
    rel_targets: dict[str, str] = {}
    rels = _read_xml(zf, "xl/_rels/workbook.xml.rels")
    if rels is not None:
        for rel in rels:
            rid = _attr(rel, "Id")
            target = _attr(rel, "Target") or ""
            if not rid or not target:
                continue
            if target.startswith("/"):
                target = target.lstrip("/")
            elif not target.startswith("xl/"):
                target = "xl/" + target
            rel_targets[rid] = target.replace("/./", "/")

    sheets: list[tuple[str, str]] = []
    container = root.find(f"{MAIN_NS}sheets")
    if container is not None:
        for sheet in container:
            name = _attr(sheet, "name") or f"Sheet{len(sheets) + 1}"
            rid = _attr(sheet, "id")
            path = rel_targets.get(rid or "", "")
            if not path:
                path = f"xl/worksheets/sheet{len(sheets) + 1}.xml"
            sheets.append((name, path))
    return sheets, date1904


def sheet_names(path: str | Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as zf:
            return [name for name, _ in _workbook_info(zf)[0]]
    except Exception:
        return []


def _read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    """共享字符串：<si> 下所有 <t> 拼接（兼容富文本多 run）。"""
    out: list[str] = []
    try:
        with zf.open("xl/sharedStrings.xml") as fh:
            for _, el in ET.iterparse(fh, events=("end",)):
                if el.tag != _SI_TAG:
                    continue
                parts = []
                for node in el.iter():
                    if node.tag == _T_TAG and node.text:
                        parts.append(node.text)
                out.append("".join(parts))
                el.clear()
    except (KeyError, ET.ParseError, OSError):
        pass
    return out


def _read_date_styles(zf: zipfile.ZipFile) -> set[int]:
    """返回 ``cellXfs`` 中属于日期 / 时间格式的样式下标集合。"""
    root = _read_xml(zf, "xl/styles.xml")
    if root is None:
        return set()

    custom: dict[int, str] = {}
    numfmts = root.find(f"{MAIN_NS}numFmts")
    if numfmts is not None:
        for nf in numfmts:
            fid = _attr(nf, "numFmtId")
            code = _attr(nf, "formatCode") or ""
            if fid and fid.isdigit():
                custom[int(fid)] = code

    date_styles: set[int] = set()
    cellxfs = root.find(f"{MAIN_NS}cellXfs")
    if cellxfs is None:
        return date_styles
    for idx, xf in enumerate(cellxfs):
        fid = _attr(xf, "numFmtId")
        if not fid or not fid.isdigit():
            continue
        fid_i = int(fid)
        if fid_i in _BUILTIN_DATE_FMTS or _is_date_code(custom.get(fid_i, "")):
            date_styles.add(idx)
    return date_styles


_QUOTED = re.compile(r'"[^"]*"')
_BRACKET = re.compile(r"\[[^\]]*\]")
_ESCAPED = re.compile(r"\\.")


def _is_date_code(code: str) -> bool:
    """判断自定义格式串是否日期 / 时间（去掉引号文字、颜色段、转义后再看占位符）。"""
    if not code:
        return False
    s = _ESCAPED.sub("", _BRACKET.sub("", _QUOTED.sub("", code)))
    s = s.lower()
    return bool(re.search(r"[ymdhs]", s))


# --------------------------------------------------------------------------
# 单元格取值
# --------------------------------------------------------------------------
def _serial_to_dt(value: float, date1904: bool) -> datetime | time:
    if date1904:
        epoch = datetime(1904, 1, 1)
        days = value
    else:
        epoch = datetime(1899, 12, 30)
        days = value + 1 if 0 < value < 60 else value  # 1900 闰年 bug（Excel 虚构 2/29）
    try:
        if days < 1:  # 纯时间
            total = round(days * 86400)
            return time(total // 3600 % 24, total // 60 % 60, total % 60)
        return epoch + timedelta(days=days)
    except (OverflowError, ValueError):
        return time(0)


def _col_index(ref: str) -> int:
    """'AB12' -> 27（0 基）。"""
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + (ord(ch) - 64)
        elif "a" <= ch <= "z":
            n = n * 26 + (ord(ch) - 96)
        else:
            break
    return n - 1 if n else 0


def _cell_value(cell: ET.Element, sst: list[str], date_styles: set[int], date1904: bool) -> Any:
    at = cell.attrib
    ctype = at.get("t") or "n"
    style = at.get("s")

    raw_v: str | None = None
    inline: str | None = None
    if ctype == "inlineStr":
        is_el = cell.find(_IS_TAG)
        if is_el is not None:
            inline = "".join(n.text for n in is_el.iter() if n.tag == _T_TAG and n.text)
    else:
        v_el = cell.find(_V_TAG)
        if v_el is not None:
            raw_v = v_el.text
        elif ctype in ("n", "s", "b", "e", "str"):
            # 少数文件把 <v> 写成第一个子节点之外的顺序，退回全量扫描
            for child in cell:
                if child.tag == _V_TAG:
                    raw_v = child.text
                    break

    if ctype == "s":
        try:
            return sst[int(raw_v or "")]
        except (ValueError, IndexError):
            return ""
    if ctype == "inlineStr":
        return inline or ""
    if ctype == "str":  # 公式的字符串结果
        return raw_v or ""
    if ctype == "b":
        return raw_v == "1"
    if ctype == "e":  # #DIV/0! 之类
        return raw_v or ""
    if ctype == "d":  # ISO 日期（严格 OOXML）
        try:
            return datetime.fromisoformat((raw_v or "").replace("Z", "+00:00"))
        except ValueError:
            return raw_v or ""
    if raw_v is None or raw_v == "":
        return ""

    try:
        num = float(raw_v)
    except ValueError:
        return raw_v

    if style is not None and style.isdigit() and int(style) in date_styles:
        return _serial_to_dt(num, date1904)
    if num.is_integer() and abs(num) < 1e15:
        return int(num)
    return num


def _iter_rows(
    zf: zipfile.ZipFile, path: str, sst: list[str], date_styles: set[int], date1904: bool
) -> Iterator[list[Any]]:
    """流式逐行产出单元格列表。

    内存控制：每 1000 行清空一次 sheetData 的已完成子树。yield 恢复后调用方
    已把行数据转成独立 list，因此清空不会影响已产出的内容。
    """
    with zf.open(path) as fh:
        sheetdata: ET.Element | None = None
        seen = 0
        for event, el in ET.iterparse(fh, events=("start", "end")):
            if event == "start":
                if sheetdata is None and el.tag == _SD_TAG:
                    sheetdata = el
                continue
            if el.tag != _ROW_TAG:
                continue

            cells: list[Any] = []
            next_col = 0
            for c in el:
                if c.tag != _C_TAG:
                    continue
                ref = c.attrib.get("r")
                idx = _col_index(ref) if ref else next_col
                if idx < 0:
                    idx = next_col
                if idx > next_col:
                    cells.extend([""] * (idx - next_col))
                cells.append(_cell_value(c, sst, date_styles, date1904))
                next_col = idx + 1

            seen += 1
            yield cells
            if sheetdata is not None and seen % 1000 == 0:
                sheetdata.clear()


# --------------------------------------------------------------------------
# 读取入口
# --------------------------------------------------------------------------
def read_sheet(
    path: str | Path, sheet: str | None = None
) -> tuple[list[Any], list[list[Any]], str]:
    """读取工作表，返回 (原始表头行, 数据行, 工作表名)。"""
    with zipfile.ZipFile(path) as zf:
        sheets, date1904 = _workbook_info(zf)
        if not sheets:
            raise ValueError("no worksheet in workbook")
        if sheet:
            match = next(((n, p) for n, p in sheets if n == sheet), None)
            target = match or sheets[0]
        else:
            target = sheets[0]
        name, sheet_path = target
        sst = _read_shared_strings(zf)
        date_styles = _read_date_styles(zf)
        rows = list(_iter_rows(zf, sheet_path, sst, date_styles, date1904))
    if not rows:
        return [], [], name
    # 矩形化：Excel 会省略空尾列，这里按最大宽度补齐，调用方拿到的表是规整的
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return rows[0], rows[1:], name


# --------------------------------------------------------------------------
# 写出（最小可用 OOXML）
# --------------------------------------------------------------------------
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _esc(text: str) -> str:
    text = _ILLEGAL_XML.sub("", str(text))
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _col_letters(idx: int) -> str:
    out = ""
    n = idx + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _to_serial(value: datetime | date | time, date1904: bool) -> float:
    if isinstance(value, time):
        return (value.hour * 3600 + value.minute * 60 + value.second) / 86400
    if isinstance(value, datetime):
        delta = value - (datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30))
        serial = delta.days + (delta.seconds + delta.microseconds / 1e6) / 86400
        if not date1904 and 0 < serial < 61:
            serial -= 1
        return serial
    delta = value - (date(1904, 1, 1) if date1904 else date(1899, 12, 30))
    serial = float(delta.days)
    if not date1904 and 0 < serial < 61:
        serial -= 1
    return serial


_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\
<Default Extension="xml" ContentType="application/xml"/>\
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>\
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>\
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>\
</Types>"""

_ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>\
</Relationships>"""

_WORKBOOK = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" \
xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\
<sheets><sheet name="{name}" sheetId="1" r:id="rId1"/></sheets></workbook>"""

_WB_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>\
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>\
</Relationships>"""

_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">\
<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>\
<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>\
<borders count="1"><border/></borders>\
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>\
<cellXfs count="2">\
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>\
<xf numFmtId="14" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>\
</cellXfs>\
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>\
</styleSheet>"""

_SHEET_HEAD = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
)
_SHEET_FOOT = "</sheetData></worksheet>"


def _cell_xml(row_idx: int, col_idx: int, value: Any, date1904: bool) -> str:
    ref = f"{_col_letters(col_idx)}{row_idx}"
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return ""
        return f'<c r="{ref}"><v>{value!r}</v></c>'
    if isinstance(value, (datetime, date, time)):
        return f'<c r="{ref}" s="1"><v>{_to_serial(value, date1904)!r}</v></c>'
    text = _esc(value)
    if not text:
        return ""
    return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def write_xlsx(path: str | Path, headers: list, rows: list[list], sheet_title: str = "CioLookup") -> str:
    """写单工作表 xlsx。整行流式写入，避免在内存里拼一个巨大的字符串。"""
    path = Path(path)
    title = _esc(sheet_title or "CioLookup") or "CioLookup"

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES)
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("xl/workbook.xml", _WORKBOOK.format(name=title))
        zf.writestr("xl/_rels/workbook.xml.rels", _WB_RELS)
        zf.writestr("xl/styles.xml", _STYLES)

        with zf.open("xl/worksheets/sheet1.xml", "w") as raw:
            raw.write(_SHEET_HEAD.encode("utf-8"))
            buf: list[str] = []
            row_idx = 1
            buf.append(f'<row r="{row_idx}">')
            for i, h in enumerate(headers):
                buf.append(_cell_xml(row_idx, i, h, False))
            buf.append("</row>")
            for data_row in rows:
                row_idx += 1
                buf.append(f'<row r="{row_idx}">')
                for i, v in enumerate(data_row):
                    buf.append(_cell_xml(row_idx, i, v, False))
                buf.append("</row>")
                if len(buf) >= 2000:  # 分批落盘，控制内存
                    raw.write("".join(buf).encode("utf-8"))
                    buf.clear()
            if buf:
                raw.write("".join(buf).encode("utf-8"))
            raw.write(_SHEET_FOOT.encode("utf-8"))
    return str(path)
