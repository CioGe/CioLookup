"""CSV 编码探测测试：python3 tests/test_loader.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.loader import _decode_labeled, load_csv

TEXT = "车架号,姓名,城市\nV001,张三,北京\n"


def _load(raw: bytes):
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as fh:
        fh.write(raw)
        tmp = fh.name
    try:
        return load_csv(tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)


def test_utf8():
    t = _load(TEXT.encode("utf-8"))
    assert t.encoding == "utf-8", t.encoding
    assert t.headers == ["车架号", "姓名", "城市"]
    assert t.rows[0] == ["V001", "张三", "北京"]
    assert t.replacement_chars == 0


def test_utf8_bom():
    t = _load(TEXT.encode("utf-8-sig"))
    assert t.encoding == "utf-8-sig", t.encoding
    assert t.headers[0] == "车架号"


def test_gbk():
    t = _load(TEXT.encode("gbk"))
    assert t.encoding == "gb18030", t.encoding
    assert t.rows[0] == ["V001", "张三", "北京"]


def test_utf16_bom():
    t = _load(TEXT.encode("utf-16"))
    assert t.encoding == "utf-16", t.encoding
    assert t.headers == ["车架号", "姓名", "城市"]
    assert t.rows[0] == ["V001", "张三", "北京"]


def test_big5_traditional():
    raw = "車架號,姓名\nV001,張三\n".encode("big5")
    t = _load(raw)
    assert t.encoding == "big5", t.encoding
    assert t.rows[0][1] == "張三"


def test_damaged_bytes_flagged():
    """损坏字节按 UTF-8 宽松解码保留中文主体，并计入 U+FFFD。"""
    raw = TEXT.encode("utf-8") + b"\x80\x81"
    text, label = _decode_labeled(raw)
    assert label == "utf-8(replace)", label
    assert text.startswith("车架号")
    assert text.count("\ufffd") == 2


def test_decode_compat():
    assert _decode_labeled(TEXT.encode("gbk"))[0] == TEXT
    assert _decode_labeled(TEXT.encode("utf-16"))[0] == TEXT


def test_duplicate_headers_get_suffix():
    """重名表头必须自动改名，否则第二列无法按名字寻址，列筛选会静默多带一列。"""
    t = _load("A,A,B\n1,2,3\n".encode("utf-8"))
    assert t.headers == ["A", "A_2", "B"], t.headers
    assert t.n_cols == 3
    assert len(set(t.headers)) == 3


def test_duplicate_headers_skip_existing_suffix():
    """源文件本身就有 A / A_2 时，第三个 A 不能撞名。"""
    t = _load("A,A_2,A\n1,2,3\n".encode("utf-8"))
    assert t.headers == ["A", "A_2", "A_3"], t.headers


def test_empty_headers_placeholders_unique():
    t = _load("姓名,,,,\n张三,1,2,3,4\n".encode("utf-8"))
    assert t.headers == ["姓名", "Column 2", "Column 3", "Column 4", "Column 5"], t.headers
    assert len(set(t.headers)) == 5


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
