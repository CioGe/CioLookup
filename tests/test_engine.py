"""核心引擎单元测试：python3 -m pytest tests -q 或 python3 tests/test_engine.py"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import engine
from core.table import Table, normalize_key


def build():
    src = Table(
        ["姓名", "VIN", "城市", "金额"],
        [
            ["张三", "V001", "北京", 100],
            ["李四", "V002", "上海", 200],
            ["王五", "V003", "广州", 300],
            ["赵六", "V009", "深圳", 400],
        ],
        name="source",
    )
    ref = Table(
        ["VIN", "姓名", "保修期", "经销商"],
        [
            ["V002", "李四", "3年", "A店"],
            ["V003", "王五", "5年", "B店"],
            ["V007", "孙七", "2年", "C店"],
            ["V008", "周八", "1年", "D店"],
        ],
        name="reference",
    )
    return src, ref


def test_compare_basic():
    src, ref = build()
    st = engine.compare(src, ref, "VIN")
    assert st["common"] == 2, st
    assert st["src_only"] == 2, st
    assert st["ref_only"] == 2, st
    assert st["relation"] == "partial", st
    assert st["src_rows"] == 4 and st["ref_rows"] == 4


def test_relation_types():
    src, ref = build()
    # 完全相同
    same = Table(["VIN"], [["V001"], ["V002"]])
    s2 = Table(["VIN"], [["V001"], ["V002"]])
    assert engine.compare(s2, same, "VIN")["relation"] == "equal"
    # 上表包含下表（下表所有 key 都在上表里）
    sup = Table(["VIN"], [["V009"], ["V001"]])
    assert engine.compare(src, sup, "VIN")["relation"] == "src_superset"
    # 下表包含上表
    assert engine.compare(sup, src, "VIN")["relation"] == "src_subset"
    # 无交集
    dis = Table(["VIN"], [["X1"], ["X2"]])
    assert engine.compare(dis, ref, "VIN")["relation"] == "disjoint"


def test_mark():
    src, ref = build()
    res = engine.op_mark(src, ref, "VIN", "状态")
    assert res["column_added"] == "状态"
    assert res["counts"] == {"src_only": 2, "ref_only": 0, "common": 2}, res
    assert src.n_rows == 4
    assert src.headers[-1] == "状态"


def test_mark_append():
    src, ref = build()
    res = engine.op_mark(src, ref, "VIN", "状态", append_ref_only=True)
    assert res["appended"] == 2, res
    assert src.n_rows == 6
    assert res["counts"] == {"src_only": 2, "ref_only": 2, "common": 2}, res
    # 状态 2 的行只填 VIN 列
    row = src.rows[-1]
    assert row[src.index_of("VIN")] in ("V007", "V008")
    assert row[src.index_of("城市")] == ""


def test_keep_src_only():
    src, ref = build()
    res = engine.op_keep_src_only(src, ref, "VIN")
    assert res["removed"] == 2
    assert src.n_rows == 2
    assert {r[1] for r in src.rows} == {"V001", "V009"}


def test_keep_common():
    src, ref = build()
    res = engine.op_keep_common(src, ref, "VIN")
    assert res["removed"] == 2, res
    assert res["before"] == 4 and res["after"] == 2
    assert {r[1] for r in src.rows} == {"V002", "V003"}


def test_keep_common_empty_key_untouched():
    """链接列为空的行不属于独有项，保留不动。"""
    src = Table(["VIN", "X"], [["A", "1"], ["", "2"], ["B", "3"]])
    ref = Table(["VIN", "Y"], [["A", "x"]])
    res = engine.op_keep_common(src, ref, "VIN")
    assert res["removed"] == 1, res
    assert [r[0] for r in src.rows] == ["A", ""]


def test_append_ref_only():
    src, ref = build()
    res = engine.op_append_ref_only(src, ref, "VIN")
    assert res["appended"] == 2
    assert src.n_rows == 6
    new_rows = src.rows[-2:]
    assert all(r[1] in ("V007", "V008") for r in new_rows)
    assert all(r[2] == "" and r[3] == "" for r in new_rows)


def test_merge_columns():
    src, ref = build()
    res = engine.op_merge_columns(src, ref, "VIN", ["保修期", "经销商"])
    assert res["merged"] == ["保修期", "经销商"]
    assert res["filled"] == 2
    idx = src.index_of("保修期")
    assert src.rows[1][idx] == "3年"
    assert src.rows[2][src.index_of("经销商")] == "B店"
    assert src.rows[0][idx] == ""  # 无匹配留空


def test_normalize():
    assert normalize_key("  V001 ") == "V001"
    assert normalize_key("abc", ignore_case=True) == "abc"
    assert normalize_key("ABC", ignore_case=True) == "abc"
    assert normalize_key(1.0) == "1"
    assert normalize_key(None) == ""


def test_split():
    src, _ = build()
    groups = engine.split_rows_by_column(src, "城市")
    assert len(groups) == 4
    groups2 = engine.split_rows_by_column(
        Table(["k", "v"], [["a", 1], ["a", 2], ["b", 3]]), "k"
    )
    assert dict(groups2)["a"] == [["a", 1], ["a", 2]]


def test_merge_duplicate_keys():
    src = Table(["VIN", "X"], [["A", ""]])
    ref = Table(["VIN", "保修期"], [["A", "first"], ["A", "second"]])
    res = engine.op_merge_columns(src, ref, "VIN", ["保修期"])
    assert res["duplicate_rows"] == 1, res
    assert src.rows[0][src.index_of("保修期")] == "first"


def test_split_empty_label_not_colliding():
    t = Table(["k"], [[""], ["__EMPTY__"]])
    groups = engine.split_rows_by_column(t, "k")
    assert len(groups) == 2, groups
    assert dict(groups)[""] == [[""]]


def test_merge_update_same_headers_fill_empty():
    """同名列更新：默认仅填充源表空白单元格。"""
    src = Table(["VIN", "城市", "备注"], [
        ["A", "", "keep1"],
        ["B", "旧值", "keep2"],
        ["C", "", "keep3"],   # 参考表无 C，不动
    ])
    ref = Table(["VIN", "城市", "新列"], [
        ["A", "北京", "x"],
        ["B", "上海", "y"],
    ])
    res = engine.op_merge_columns(src, ref, "VIN", ["新列"], update_columns=["城市"])
    assert res["merged"] == ["新列"], res
    assert res["updated_cols"] == ["城市"], res
    # A 空白被填充
    assert src.rows[0][src.index_of("城市")] == "北京"
    # B 已有值保留（fill 模式）
    assert src.rows[1][src.index_of("城市")] == "旧值"
    assert res["cells_filled"] == 1
    assert res["cells_overwritten"] == 0
    assert res["updated_rows"] == 1
    # 追加列照常工作
    assert src.rows[0][src.index_of("新列")] == "x"


def test_merge_update_overwrite():
    """同名列更新：overwrite 模式覆盖已有值；快照可供撤销。"""
    src = Table(["VIN", "城市"], [["A", "旧值"]])
    ref = Table(["VIN", "城市"], [["A", "北京"]])
    res = engine.op_merge_columns(src, ref, "VIN", [], update_columns=["城市"], overwrite=True)
    assert src.rows[0][src.index_of("城市")] == "北京"
    assert res["cells_overwritten"] == 1
    assert res["cells_filled"] == 0
    snap = dict(res["snapshot"])
    assert snap["城市"] == ["旧值"]


def test_merge_update_reference_empty_keeps_source():
    """参考表对应值为空时不应清掉源表数据。"""
    src = Table(["VIN", "城市"], [["A", "旧值"], ["B", ""]])
    ref = Table(["VIN", "城市"], [["A", ""], ["B", "北京"]])
    res = engine.op_merge_columns(src, ref, "VIN", [], update_columns=["城市"])
    assert src.rows[0][src.index_of("城市")] == "旧值"
    assert src.rows[1][src.index_of("城市")] == "北京"


# --------------------------------------------------------------------------
# 排序 / 去重
# --------------------------------------------------------------------------
def test_sort_rows_asc_desc():
    src, _ = build()
    res = engine.sort_rows(src, "VIN")
    assert res["dir"] == "asc"
    assert [r[1] for r in src.rows] == ["V001", "V002", "V003", "V009"]
    engine.sort_rows(src, "VIN", desc=True)
    assert [r[1] for r in src.rows] == ["V009", "V003", "V002", "V001"]


def test_sort_rows_numbers_and_blanks():
    """数字按数值排、空值恒排最后（含降序）。"""
    src = Table(["VIN", "金额"], [["A", 100], ["B", ""], ["C", 9], ["D", 20]])
    engine.sort_rows(src, "金额")
    assert [r[1] for r in src.rows] == [9, 20, 100, ""]
    engine.sort_rows(src, "金额", desc=True)
    assert [r[1] for r in src.rows] == [100, 20, 9, ""]


def test_sort_rows_is_stable_and_natural():
    """同值保持原有先后；文本里的数字按自然序（SKU-2 < SKU-10）。"""
    src = Table(["k", "tag"], [["SKU-10", "a"], ["SKU-2", "b"], ["SKU-2", "c"]])
    engine.sort_rows(src, "k")
    assert [r[0] for r in src.rows] == ["SKU-2", "SKU-2", "SKU-10"]
    assert [r[1] for r in src.rows][:2] == ["b", "c"]


def test_sort_rows_unknown_column():
    src, _ = build()
    try:
        engine.sort_rows(src, "不存在")
    except KeyError:
        return
    raise AssertionError("should raise KeyError")


def test_dedupe_keeps_first_of_current_order():
    src = Table(
        ["VIN", "备注"],
        [["V2", "后"], ["V1", "甲"], ["V1", "甲"], ["V1", "甲改"], ["V2", "后"]],
    )
    res = engine.op_dedupe(src, "VIN")
    assert res["removed"] == 3, res
    assert res["exact"] == 2, res       # V1 完全重复 1 + V2 完全重复 1
    assert res["diff"] == 1, res        # V1 内容不同 1
    assert [r[1] for r in src.rows] == ["后", "甲"]
    assert [p for p, _ in res["removed_rows"]] == [2, 3, 4]


def test_dedupe_respects_sort_order():
    """先按备注排序再去重，保留的是排序后最靠上的那行。"""
    src = Table(
        ["VIN", "备注"],
        [["V1", "Z"], ["V1", "A"]],
    )
    engine.sort_rows(src, "备注")           # A 在前
    res = engine.op_dedupe(src, "VIN")
    assert res["removed"] == 1
    assert src.rows == [["V1", "A"]]


def test_dedupe_ignores_blank_keys():
    src = Table(["VIN", "备注"], [["", "a"], ["", "b"], ["V1", "c"]])
    res = engine.op_dedupe(src, "VIN")
    assert res["removed"] == 0
    assert res["blank_kept"] == 2
    assert src.n_rows == 3


def test_dedupe_respects_ignore_case():
    src = Table(["VIN"], [["abc"], ["ABC"]])
    assert engine.op_dedupe(src, "VIN")["removed"] == 0
    src2 = Table(["VIN"], [["abc"], ["ABC"]])
    assert engine.op_dedupe(src2, "VIN", ignore_case=True)["removed"] == 1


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
