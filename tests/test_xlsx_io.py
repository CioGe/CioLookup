"""纯标准库 xlsx 读写测试：python3 tests/test_xlsx_io.py

关键回归点：不依赖 openpyxl / numpy，因此 numpy 的 C 扩展损坏也不会影响 xlsx。
"""

import sys
import tempfile
from datetime import date, datetime, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import xlsx_io
from core.loader import LoadError, load_from_bytes, load_xlsx, sheet_names


def _tmp(name="t.xlsx"):
    return Path(tempfile.mkdtemp()) / name


# ---------------------------------------------------------------- 自研读写
def test_roundtrip_types():
    p = _tmp()
    xlsx_io.write_xlsx(
        p,
        ["车架号", "姓名", "数量", "金额", "日期", "布尔"],
        [
            ["V001", "张三", 100, 3.5, datetime(2024, 5, 1), True],
            ["V002", "李四", 0, 0.0, date(2023, 12, 31), False],
            ["V003", "", "", "", "", ""],
        ],
    )
    h, rows, _ = xlsx_io.read_sheet(p)
    assert h == ["车架号", "姓名", "数量", "金额", "日期", "布尔"], h
    assert rows[0][:2] == ["V001", "张三"]
    assert rows[0][2] == 100 and rows[0][3] == 3.5
    assert isinstance(rows[0][2], int), type(rows[0][2])
    assert rows[0][4] == datetime(2024, 5, 1)
    assert rows[0][5] is True and rows[1][5] is False
    assert rows[2] == ["V003", "", "", "", "", ""]


def test_xml_special_chars():
    p = _tmp()
    tricky = 'a<b & c>"d" \'e\''
    xlsx_io.write_xlsx(p, ["x", "y"], [[tricky, "含,逗号"], ["换行\n测试", "制表\t符"]])
    _, rows, _ = xlsx_io.read_sheet(p)
    assert rows[0][0] == tricky, rows[0][0]
    assert rows[0][1] == "含,逗号"
    assert rows[1][0] == "换行\n测试"


def test_illegal_control_chars_stripped():
    p = _tmp()
    xlsx_io.write_xlsx(p, ["x"], [["a\x00b\x07c"]])
    _, rows, _ = xlsx_io.read_sheet(p)
    assert rows[0][0] == "abc", rows[0][0]


def test_large_sheet():
    p = _tmp()
    rows = [[f"V{i:05d}", i, i * 0.5] for i in range(20000)]
    xlsx_io.write_xlsx(p, ["id", "n", "f"], rows)
    h, out, _ = xlsx_io.read_sheet(p)
    assert len(out) == 20000
    assert out[-1] == ["V19999", 19999, 9999.5], out[-1]


# ---------------------------------------------------------------- 真实文件兼容
def test_read_openpyxl_file():
    """用 openpyxl（真实 Excel 生态）生成文件，验证共享字符串 / 样式 / 日期均能读。"""
    try:
        from openpyxl import Workbook
    except Exception as exc:  # pragma: no cover - 沙箱外可能没装
        print(f"    [skip] openpyxl unavailable: {exc}")
        return

    p = _tmp()
    wb = Workbook()
    ws = wb.active
    ws.title = "数据"
    ws.append(["车架号", "姓名", "入库日期", "备注"])
    ws.append(["V001", "张三", datetime(2024, 5, 1), "含,逗号"])
    ws.append(["V002", "李四", None, '引号"测试"'])
    ws2 = wb.create_sheet("第二页")
    ws2.append(["x", "y"])
    ws2.append([1, 2])
    wb.save(p)

    assert sheet_names(p) == ["数据", "第二页"], sheet_names(p)
    t = load_xlsx(p, "数据")
    assert t.headers == ["车架号", "姓名", "入库日期", "备注"]
    assert t.rows[0][0] == "V001" and t.rows[0][3] == "含,逗号"
    assert t.rows[0][2] == datetime(2024, 5, 1)
    assert t.sheet == "数据"

    t2 = load_xlsx(p, "第二页")
    assert t2.headers == ["x", "y"] and t2.rows[0] == [1, 2]


def test_read_rich_text_shared_strings():
    """共享字符串里的富文本（多个 <r><t>）应拼接为完整文本。"""
    try:
        from openpyxl import Workbook
        from openpyxl.cell.rich_text import CellRichText, TextBlock
        from openpyxl.cell.text import InlineFont
    except Exception:  # pragma: no cover
        print("    [skip] rich text API unavailable")
        return

    p = _tmp()
    wb = Workbook()
    ws = wb.active
    ws.append(["x"])
    ws.append([CellRichText([TextBlock(InlineFont(b=True), "加粗"), "普通"])])
    wb.save(p)

    _, rows, _ = xlsx_io.read_sheet(p)
    assert rows[0][0] == "加粗普通", rows[0][0]


def test_sparse_columns():
    """跳列（A1, C1, E1 不连续）应补空。"""
    p = _tmp()
    with __import__("zipfile").ZipFile(p, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="inlineStr"><is><t>a</t></is></c>'
            '<c r="C1" t="inlineStr"><is><t>c</t></is></c>'
            '<c r="E1" t="inlineStr"><is><t>e</t></is></c></row>'
            "</sheetData></worksheet>",
        )
    h, rows, _ = xlsx_io.read_sheet(p)
    assert h == ["a", "", "c", "", "e"], h


def test_boolean_and_error_cells():
    p = _tmp()
    with __import__("zipfile").ZipFile(p, "w") as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
            '<row r="1"><c r="A1" t="b"><v>1</v></c><c r="B1" t="b"><v>0</v></c>'
            '<c r="C1" t="e"><v>#DIV/0!</v></c></row>'
            "</sheetData></worksheet>",
        )
    h, rows, _ = xlsx_io.read_sheet(p)
    assert h == [True, False, "#DIV/0!"], h


# ---------------------------------------------------------------- 容错
def test_broken_zip_raises_load_error():
    p = _tmp("bad.xlsx")
    p.write_bytes(b"not a zip")
    try:
        load_from_bytes("bad.xlsx", p.read_bytes())
    except LoadError:
        return
    raise AssertionError("should raise LoadError")


def test_empty_sheet_raises():
    p = _tmp()
    xlsx_io.write_xlsx(p, [], [])
    try:
        load_from_bytes("x.xlsx", p.read_bytes())
    except LoadError:
        return
    raise AssertionError("empty sheet should raise LoadError")


def test_no_openpyxl_dependency():
    """确保 core 模块不再静态依赖 openpyxl（打包后 numpy 损坏也不影响 xlsx）。"""
    import builtins

    real = builtins.__import__

    def guard(name, *args, **kwargs):
        if name == "openpyxl" or name.startswith("openpyxl."):
            raise AssertionError("openpyxl must not be imported at runtime")
        return real(name, *args, **kwargs)

    p = _tmp()
    xlsx_io.write_xlsx(p, ["a", "b"], [["1", "2"]])
    builtins.__import__ = guard
    try:
        t = load_from_bytes("x.xlsx", p.read_bytes())
        assert t.rows[0] == ["1", "2"]
    finally:
        builtins.__import__ = real


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    ok = 0
    for fn in fns:
        try:
            fn()
            print(f"  PASS  {fn.__name__}")
            ok += 1
        except AssertionError as e:
            print(f"  FAIL  {fn.__name__}: {e}")
        except Exception as e:
            print(f"  ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{ok}/{len(fns)} passed")
    sys.exit(0 if ok == len(fns) else 1)
