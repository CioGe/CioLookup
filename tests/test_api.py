"""端到端 API 测试：模拟前端完整操作链路。"""

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8731"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # 供脚本内直接 import core.*
TOKEN = ""


def auth_headers(extra=None):
    headers = {"X-CIO-Token": TOKEN}
    if extra:
        headers.update(extra)
    return headers


def fetch_token():
    with urllib.request.urlopen(BASE + "/") as r:
        html = r.read().decode("utf-8")
    match = re.search(r'name="cio-token" content="([^"]+)"', html)
    if not match:
        raise RuntimeError("token meta tag not found in index.html")
    return match.group(1)


def post(path, payload=None, headers=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload or {}).encode(),
        headers=auth_headers({"Content-Type": "application/json", **(headers or {})}),
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def upload(role, filename: str, sheet: str | None = None):
    data = (ROOT / "samples" / filename).read_bytes()
    qs = urllib.parse.urlencode({"role": role, "filename": filename, **({"sheet": sheet} if sheet else {})})
    req = urllib.request.Request(
        BASE + "/api/load?" + qs, data=data, method="POST", headers=auth_headers()
    )
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def ok(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    return cond


def main():
    global TOKEN
    TOKEN = fetch_token()
    passed = 0
    total = 0

    def chk(cond, msg):
        nonlocal passed, total
        total += 1
        if ok(cond, msg):
            passed += 1

    # 鉴权：无令牌 / 跨站 Origin 必须被拒绝
    try:
        req = urllib.request.Request(
            BASE + "/api/reset", data=b"{}", headers={"Content-Type": "application/json"}
        )
        urllib.request.urlopen(req)
        chk(False, "reject request without token")
    except urllib.error.HTTPError as exc:
        chk(exc.code == 403, f"reject request without token (HTTP {exc.code})")

    try:
        post("/api/reset", {}, {"Origin": "https://evil.example"})
        chk(False, "reject cross-origin request")
    except urllib.error.HTTPError as exc:
        chk(exc.code == 403, f"reject cross-origin request (HTTP {exc.code})")

    try:
        urllib.request.urlopen(BASE + "/api/state")
        chk(False, "reject API read without token")
    except urllib.error.HTTPError as exc:
        chk(exc.code == 403, f"reject API read without token (HTTP {exc.code})")

    chk(post("/api/reset", {})["ok"], "accept same-origin request with token")

    r = upload("source", "source_list.csv")
    chk(r["ok"] and r["state"]["source"]["rows"] == 1200, "load source csv 1200 rows")

    r = upload("reference", "reference_list.csv")
    chk(r["ok"] and r["state"]["reference"]["rows"] == 980, "load reference csv 980 rows")
    chk(r["state"]["column"] == "车架号", f"auto lookup column = {r['state']['column']}")
    chk(r["state"]["common_columns"] == ["姓名", "车架号"], f"common cols = {r['state']['common_columns']}")

    r = post("/api/compare", {})
    st = r["stats"]
    chk(st["common"] == 900, f"common = {st['common']}")
    chk(st["ref_only"] == 80, f"ref_only = {st['ref_only']}")
    chk(st["src_only"] == 300, f"src_only = {st['src_only']}")
    chk(st["relation"] == "partial", f"relation = {st['relation']}")
    chk(st["coverage_src"] == 75.0, f"coverage_src = {st['coverage_src']}")

    r = post("/api/preview", {"role": "source", "offset": 0, "limit": 50})
    chk(len(r["preview"]["rows"]) == 50 and len(r["preview"]["status"]) == 50, "preview page + status")

    r = post("/api/preview", {"role": "reference", "offset": 0, "limit": 50})
    chk(r["preview"]["status"] is not None, "reference status present")

    # 合并参考列
    r = post("/api/op", {"action": "merge_columns", "params": {"columns": ["保修期", "经销商"]}})
    chk(r["ok"] and r["result"]["filled"] == 900, f"merge filled = {r['result']['filled']}")
    chk("保修期" in r["state"]["source"]["headers"], "merged column appended")

    # 撤销
    r = post("/api/undo", {})
    chk("保修期" not in r["state"]["source"]["headers"], "undo merge")

    # 合并同名列（更新模式）：只追加新列，同名"姓名"不重复追加
    r = post("/api/op", {
        "action": "merge_columns",
        "params": {"columns": ["保修期"], "update_columns": ["姓名"], "overwrite": False},
    })
    chk(r["result"]["merged"] == ["保修期"], f"merge+update merged = {r['result']['merged']}")
    chk(r["result"]["updated_cols"] == ["姓名"], f"updated cols = {r['result']['updated_cols']}")
    chk("姓名" in r["state"]["source"]["headers"] and "姓名_2" not in r["state"]["source"]["headers"],
        "shared column updated in place, not duplicated")
    n_cols_after = r["state"]["source"]["cols"]

    # 撤销应同时移除追加列并还原同名列
    r = post("/api/undo", {})
    chk("保修期" not in r["state"]["source"]["headers"], "undo merge+update -> appended column gone")
    chk(r["state"]["source"]["cols"] == n_cols_after - 1, "undo merge+update -> column count restored")

    # 标记列
    r = post("/api/op", {"action": "mark", "params": {"header": "Lookup Status", "append_ref_only": True}})
    chk(r["ok"] and r["result"]["counts"] == {"src_only": 300, "ref_only": 80, "common": 900},
        f"mark counts = {r['result']['counts']}")
    chk(r["state"]["source"]["rows"] == 1280, f"rows after append = {r['state']['source']['rows']}")

    r = post("/api/undo", {})
    chk(r["state"]["source"]["rows"] == 1200, "undo mark")

    # 保留共有行：删除源表独有行（含撤销还原）
    r = post("/api/op", {"action": "keep_common", "params": {}})
    removed = r["result"]["removed"]
    chk(r["ok"] and removed + r["result"]["after"] == 1200,
        f"keep_common removed {removed} + after {r['result']['after']} = 1200")
    chk(r["state"]["last_stats"]["src_only"] == 0,
        f"no source-only keys left ({r['state']['last_stats']['src_only']})")
    r = post("/api/undo", {})
    chk(r["state"]["source"]["rows"] == 1200, "undo keep_common")

    # 导出整表
    req = urllib.request.Request(
        BASE + "/api/export",
        data=json.dumps({"mode": "full", "format": "csv"}).encode(),
        headers=auth_headers({"Content-Type": "application/json"}),
    )
    with urllib.request.urlopen(req) as resp:
        blob = resp.read()
        cd = resp.headers.get("Content-Disposition", "")
    chk(len(blob) > 1000 and ".csv" in cd, f"export csv {len(blob)} bytes")
    (ROOT / "tests" / "_out_full.csv").write_bytes(blob)

    req = urllib.request.Request(
        BASE + "/api/export",
        data=json.dumps({"mode": "split", "format": "csv", "column": "城市", "prefix": "city_"}).encode(),
        headers=auth_headers({"Content-Type": "application/json"}),
    )
    with urllib.request.urlopen(req) as resp:
        blob = resp.read()
        cd = resp.headers.get("Content-Disposition", "")
    chk(blob[:2] == b"PK" and ".zip" in cd, f"export split zip {len(blob)} bytes")
    (ROOT / "tests" / "_out_split.zip").write_bytes(blob)

    # 导出 xlsx（纯标准库实现，回归 numpy/openpyxl 依赖问题）
    req = urllib.request.Request(
        BASE + "/api/export",
        data=json.dumps({"mode": "full", "format": "xlsx"}).encode(),
        headers=auth_headers({"Content-Type": "application/json"}),
    )
    with urllib.request.urlopen(req) as resp:
        xblob = resp.read()
        xcd = resp.headers.get("Content-Disposition", "")
    chk(xblob[:2] == b"PK" and ".xlsx" in xcd, f"export xlsx {len(xblob)} bytes")
    tmp_xlsx = ROOT / "tests" / "_out_full.xlsx"
    tmp_xlsx.write_bytes(xblob)
    try:
        from core.loader import load_xlsx

        t = load_xlsx(tmp_xlsx)
        chk(t.n_rows == 1200 and t.n_cols == 6,
            f"xlsx readback {t.n_rows} rows x {t.n_cols} cols")
    finally:
        tmp_xlsx.unlink(missing_ok=True)

    # 导出 xlsx 分割包
    req = urllib.request.Request(
        BASE + "/api/export",
        data=json.dumps({"mode": "split", "format": "xlsx", "column": "城市", "prefix": "c_"}).encode(),
        headers=auth_headers({"Content-Type": "application/json"}),
    )
    with urllib.request.urlopen(req) as resp:
        sblob = resp.read()
    import io
    import zipfile

    names = zipfile.ZipFile(io.BytesIO(sblob)).namelist()
    chk(len(names) == 6 and all(n.endswith(".xlsx") for n in names),
        f"split xlsx {len(names)} files")

    # 列值统计
    r = post("/api/column-values", {"column": "城市"})
    chk(r["count"] == 6, f"distinct cities = {r['count']}")

    # 列筛选
    r = post("/api/columns", {"role": "source", "columns": ["姓名", "车架号", "城市"]})
    chk(r["state"]["source"]["cols"] == 3, "column filter -> 3 cols")

    # 清空
    r = post("/api/unload", {"role": "reference"})
    chk(r["state"]["reference"] is None, "unload reference")

    # ── 排序 / 重复项 / 去重 ────────────────────────────────────
    def upload_bytes(role, filename, payload):
        qs = urllib.parse.urlencode({"role": role, "filename": filename})
        req = urllib.request.Request(
            BASE + "/api/load?" + qs, data=payload, method="POST", headers=auth_headers()
        )
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    dup_csv = (
        "VIN,备注\n"
        "V3,C\n"
        "V1,A\n"
        "V1,A\n"
        "V1,A改\n"
        "V2,B\n"
        "V2,B\n"
        ",空1\n"
        ",空2\n"
    ).encode("utf-8")
    upload_bytes("source", "dup.csv", dup_csv)
    upload_bytes("reference", "dup_ref.csv", "VIN\nV1\n".encode("utf-8"))
    post("/api/lookup", {"column": "VIN"})
    with urllib.request.urlopen(
        urllib.request.Request(BASE + "/api/state", headers=auth_headers())
    ) as resp:
        s = json.loads(resp.read())["state"]
    chk(s["source"]["rows"] == 8, f"dup sample loaded {s['source']['rows']} rows")

    # 排序：降序后首行应为 V3
    r = post("/api/sort", {"role": "source", "column": "VIN", "dir": "desc"})
    chk(r["state"]["sort"]["source"] == {"column": "VIN", "dir": "desc"}, "sort state recorded")
    pv = post("/api/preview", {"role": "source", "offset": 0, "limit": 3})["preview"]
    chk([row[0] for row in pv["rows"]] == ["V3", "V2", "V2"], f"desc order {[r[0] for r in pv['rows']]}")

    # 重复项视图：V1 x3 + V2 x2 = 5 行，空键不算重复
    r = post("/api/dup-filter", {"dup_only": True})
    chk(r["dup_only"] is True and r["dup_rows"] == 5, f"dup view {r['dup_rows']} rows / {r['dup_keys']} keys")
    pv = post("/api/preview", {"role": "source", "offset": 0, "limit": 10})["preview"]
    chk(pv["total"] == 5 and [row[0] for row in pv["rows"]] == ["V2", "V2", "V1", "V1", "V1"],
        f"dup view rows {[r[0] for r in pv['rows']]}")
    chk(r["state"]["source"]["view_rows"] == 5, "view_rows exposed in state")

    # 再点一次恢复全部
    r = post("/api/dup-filter", {"dup_only": False})
    chk(r["dup_only"] is False and r["state"]["source"]["view_rows"] == 8, "dup view toggled off")
    pv = post("/api/preview", {"role": "source", "offset": 0, "limit": 10})["preview"]
    chk(pv["total"] == 8, "all rows visible again")

    # 去重（取最前）：当前为 VIN 降序 → V3,V2,V2,V1,V1,V1,空,空
    r = post("/api/op", {"action": "dedupe", "params": {}})
    res = r["result"]
    chk(res["removed"] == 3 and res["exact"] == 2 and res["diff"] == 1,
        f"dedupe removed={res['removed']} exact={res['exact']} diff={res['diff']}")
    chk(res["blank_kept"] == 2 and r["state"]["source"]["rows"] == 5,
        f"dedupe kept {r['state']['source']['rows']} rows incl. 2 blank keys")
    pv = post("/api/preview", {"role": "source", "offset": 0, "limit": 10})["preview"]
    chk([row[0] for row in pv["rows"]] == ["V3", "V2", "V1", "", ""], f"rows after dedupe {[r[0] for r in pv['rows']]}")
    chk(r["state"]["dup_only"] is False, "dup view auto-closed after dedupe")

    # 撤销还原
    u = post("/api/undo", {})
    chk(u["undone"] == "dedupe" and u["state"]["source"]["rows"] == 8, "undo dedupe")

    # 重复项视图下也能去重（先开视图，再执行）
    post("/api/dup-filter", {"dup_only": True})
    r = post("/api/op", {"action": "dedupe", "params": {}})
    chk(r["result"]["removed"] == 3 and r["state"]["source"]["rows"] == 5, "dedupe works from dup view")

    # 排序非法列
    try:
        post("/api/sort", {"role": "source", "column": "不存在", "dir": "asc"})
        chk(False, "sort unknown column rejected")
    except urllib.error.HTTPError as e:
        chk(e.code == 400, f"sort unknown column -> {e.code}")

    # ── 重名表头：自动改名，列筛选不得静默多带一列 ────────────────
    upload_bytes("source", "duphdr.csv", b"A,A,B\n1,2,3\n4,5,6\n")
    with urllib.request.urlopen(
        urllib.request.Request(BASE + "/api/state", headers=auth_headers())
    ) as resp:
        s = json.loads(resp.read())["state"]
    chk(s["source"]["headers"] == ["A", "A_2", "B"], f"dup headers renamed -> {s['source']['headers']}")
    r = post("/api/columns", {"role": "source", "columns": ["A"]})
    chk(r["state"]["source"]["cols"] == 1,
        f"filter to one duplicated column -> {r['state']['source']['cols']} col")
    pv = post("/api/preview", {"role": "source", "offset": 0, "limit": 2})["preview"]
    chk([row for row in pv["rows"]] == [["1"], ["4"]], f"only first A kept {pv['rows']}")

    print(f"\n{passed}/{total} passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
