# CioLookup

**A lookup-driven table reconciliation workbench.**
Two tables, one shared key column — compare, edit, merge, dedupe and split-export them, entirely offline.

[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](#3-install-and-run)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-xlrd%20%2B%20pywebview-brightgreen)](#3-install-and-run)
[![Offline](https://img.shields.io/badge/network-none-critical)](#10-privacy-and-security-model)
[![Tests](https://img.shields.io/badge/tests-100%20passing-success)](#14-tests)

![CioLookup — English interface, v1.0.6](docs/preview-v1.0.6-en.png)

---

## Table of contents

1. [What this software is for](#1-what-this-software-is-for)
2. [The editing model](#2-the-editing-model)
3. [Install and run](#3-install-and-run)
4. [Core concepts](#4-core-concepts)
5. [Step-by-step walkthrough](#5-step-by-step-walkthrough)
6. [Operation reference](#6-operation-reference)
7. [Sorting, filtering and duplicates](#7-sorting-filtering-and-duplicates)
8. [Exporting](#8-exporting)
9. [Undo and clear history](#9-undo-and-clear-history)
10. [Privacy and security model](#10-privacy-and-security-model)
11. [Supported files and limits](#11-supported-files-and-limits)
12. [Command-line options](#12-command-line-options)
13. [Build from source](#13-build-from-source)
14. [Tests](#14-tests)
15. [Project layout](#15-project-layout)
16. [Known limitations](#16-known-limitations)
17. [License](#17-license)

---

## 1. What this software is for

CioLookup is an **editing and reconciliation tool for two related spreadsheets**. It is built for the
recurring office job of taking a *working list* you own and a *reference list* someone else gave you,
and producing one clean, correct, exportable table.

Concretely, it is the right tool when your task looks like one of these:

| Job | Working list | Reference list | What you need |
|---|---|---|---|
| Price / specification update | Your product or parts list | Supplier's new catalogue | Pull the new prices in; keep only what you still sell |
| Inventory or asset reconciliation | Your stock count | Warehouse system export | Find what is missing on either side |
| Warranty / service coverage check | Vehicles, machines, contracts | Warranty or contract register | Mark which rows are covered |
| CRM / contact list cleanup | Your customer export | Subscription or consent list | Find non-matching records; drop duplicates |
| Differences between two revisions | This month's master file | Last month's master file | Isolate added, removed and unchanged rows |
| Mailing / delivery list preparation | Order lines | Address master | Fill in missing entries, then split into files per region |

**What it is not.** CioLookup is not a general spreadsheet editor and does not try to be one:

- it does **not** evaluate formulas — XLSX formulas are read as their last saved value;
- it does **not** do multi-user collaboration, macros, pivots or charts;
- it works on **two** tables at a time, joined by **one** key column;
- it keeps everything in **RAM** — data is never written anywhere except when you export.

The editing it *does* is the editing that table reconciliation actually requires: delete rows, append
rows, merge columns across tables, relabel rows, deduplicate, sort, drop columns, and export the result.

---

## 2. The editing model

Everything happens on the **working list** (the left table). The reference list is read-only and acts
as the source of truth you look things up against. A session is one loop:

```
load two tables  →  pick the shared key column  →  compare
      ↓                                              ↓
   export  ←  edit the working list  ←  decide what to do with the differences
```

Each edit is expressed as an **operation**, never as manual cell typing:

| Operation | Edits the working list by |
|---|---|
| **Compare** | (read-only) classifies every row as common / working-only / reference-only |
| **Add status column** | appending a column of `1` / `2` / `3` so the classification survives export |
| **Drop common** | deleting rows that also exist in the reference list |
| **Keep common** | deleting rows that exist *only* in the working list |
| **Fill missing** | appending one row per reference-only key |
| **Merge columns** | appending reference columns aligned by key (a `VLOOKUP`, with overwrite control) |
| **Duplicates** (重复项) | (view only) showing just the rows whose lookup value repeats |
| **Dedupe (keep top)** (去重（取最前）) | deleting repeated lookup values, keeping only the topmost row — **even when those rows differ in every other column** |
| **Column filter** | dropping columns, so they leave both the view and the export |
| **Sort** | physically reordering rows |

Every one of these is undoable (see [§9](#9-undo-and-clear-history)). Nothing is ever silently
rewritten: each operation reports exactly how many rows or cells it touched, and logs a stable list of
the affected keys that you can inspect row by row.

### UI labels in both interface languages

The interface ships in Chinese and English; the language toggle is in the top bar. Operation buttons are
in the toolbar above the grids, except the last two, which sit in the header of the **Working list** card.

| English UI | 中文界面 | English UI | 中文界面 |
|---|---|---|---|
| Compare | 比对差异 | Duplicates | 重复项 |
| Add status column | 加差异标记列 | Dedupe (keep top) | 去重（取最前） |
| Drop common | 删共有行 | Columns → Apply column filter | 列筛选 → 应用列筛选 |
| Keep common | 保留共有行 | Undo | 撤销 |
| Fill missing | 补全缺失项 | Clear history | 清空记录 |
| Merge columns | 合并参考列 | Sources | 数据源 |
| Export | 导出 | Lookup column | 链接列 |
| Working list | 工作表 | Reference list | 参考表 |

The three row states are labelled **Common** (共有), **Working only** (仅工作表) and **Reference only**
(仅参考表).

---

## 3. Install and run

### Option A — prebuilt single file (recommended)

Download the release for your platform and double-click it. No Python installation is required.

| Platform | File | Notes |
|---|---|---|
| Windows | `CioLookup.exe` | Opens a native window (WebView2). Falls back to your browser if WebView2 is missing. |
| macOS / Linux | `CioLookup` | `chmod +x CioLookup` once, then run it. |

### Option B — portable folder (no Python needed, no packaging)

```bat
build\make_portable_windows.bat
```

Produces `dist\CioLookup-Portable\` with an embedded Python runtime. Zip the folder, send it to a
colleague, they unzip and double-click `启动 CioLookup.bat`. Convenient for locked-down corporate
networks where you cannot install anything.

### Option C — run from source

Requires **Python 3.9 or newer**.

```bash
python -m pip install -r requirements.txt
python app.py
```

`requirements.txt` is deliberately tiny:

```
xlrd>=2.0,<3        # only needed for legacy .xls files
pywebview>=5,<7     # native window; falls back to the browser when absent
```

XLSX and CSV support need **no third-party packages at all** — the XLSX reader and writer are
implemented on the standard library (`zipfile` + `xml.etree.ElementTree`) on purpose. That is why
neither `openpyxl`, `pandas` nor `numpy` appears anywhere in the runtime path.

The console prints the local URL and a warning that data never leaves the machine:

```
  CioLookup v1.0.6
  ---------------------------------------------
  Local:  http://127.0.0.1:53441/
  Data stays on this machine. Press Ctrl+C to quit.
```

---

## 4. Core concepts

### The lookup column (the key)

The two tables must share at least one **column with an exactly identical header**. Only such columns
can be chosen as the *lookup column*, and the dropdown lists nothing else. This is a hard rule, not a
convenience: comparing two tables on columns that merely *look* similar is how reconciliation goes
quietly wrong.

Two normalization switches are available for the comparison itself:

- **Ignore case** — `abc123` matches `ABC123`
- **Trim whitespace** — `" V001 "` matches `"V001"`

CioLookup guesses the lookup column for you when you load the second table, using header hints (ID,
code, SKU, VIN, 编号 …), value uniqueness, and overlap ratio. Always confirm the guess in the
**Lookup column** dropdown before you rely on the result.

### The three row states

After **Compare**, every row gets exactly one state:

| State | Legend | Meaning in the working list | Meaning in the reference list |
|---|---|---|---|
| `1` | **Working only** (green) | key not present in the reference list | — |
| `2` | **Reference only** (blue) | — | key not present in the working list |
| `3` | **Common** (yellow) | key present in both lists | key present in both lists |

**Add status column** writes those `1 / 2 / 3` numbers into a real column of the working list, so the
classification still makes sense after the file leaves CioLookup.

---

## 5. Step-by-step walkthrough

The interface has three zones: the **Sources** rail on the left (files, lookup column, column filter),
the two grids in the middle, and the **Inspector** on the right (operation log plus a plain-language
readout).

### Step 1 — Load the two tables

Drag a file onto the **Working list** card, or click it to pick one. Repeat for the **Reference list**
card. Alternatively click **Load sample data** to try the bundled 1,200 × 980 row example — it follows the
interface language, so the English UI loads the English sample (`samples/*_en.csv`).

- Supported formats: `.xlsx`, `.xls`, `.csv`, `.tsv`
- If a workbook has more than one sheet, a **Sheet** dropdown appears on the card; switching it reloads
  that sheet under the same role
- The card shows `rows × columns` once loaded, and a `×` button unloads the file

### Step 2 — Confirm the lookup column

Open **Lookup column** in the left rail. Only headers present in *both* tables are listed. If the list
is empty, the two files have no identically named column — see
[§16](#16-known-limitations) for what to do.

Set **Ignore case** / **Trim whitespace** here if your keys differ only cosmetically.

### Step 3 — Compare

Click **Compare**. The grids are now colour-coded by state, and the **Inspector** shows:

- a verdict — *identical*, *working list fully contains the reference*, *reference fully contains the
  working list*, *partial overlap*, or *disjoint*;
- counts for common / working-only / reference-only, in keys and in rows;
- coverage percentages in both directions;
- warnings for duplicate keys and blank keys;
- a **Readout** section that names the next action in plain language, e.g.
  *"Use “Drop common” to keep only items exclusive to the working list."*

Click any entry in the Inspector log to open a drawer listing the affected keys (paginated, 500 at a
time).

### Step 4 — Choose what to do with the difference

There is no single "reconcile" button, because the correct answer depends on your goal:

| If you want… | Run | Then the working list contains |
|---|---|---|
| only the rows that exist in your file alone | **Drop common** | working-only rows |
| only the rows that both files agree on | **Keep common** | common rows |
| a complete list including reference-only entries | **Fill missing** | everything, one row per reference-only key appended |
| the reference's data pulled into your rows | **Merge columns** | your rows, plus aligned reference columns |
| a visible audit trail in the file | **Add status column** | your rows, plus a `1/2/3` column |

Each of these opens a confirmation dialog stating exactly what will change, and how many rows are
affected. Undo is available afterwards.

### Step 5 — Optionally edit further

Both duplicate controls live in the header of the **Working list** card, next to the row/column counts.

- **Duplicates** (重复项) — filters the view down to the rows whose **lookup value** appears more than once.
  The button shows the count. It is a view only: no data changes, and a second click restores all rows.
- **Dedupe (keep top)** (去重（取最前）) — removes repeated **lookup values**, keeping a single row per value:
  the one that is **topmost in the table as it currently stands**. Two points matter:
  - repeated values are removed **even when the other columns differ** — the rows are matched on the
    lookup column alone, not row by row;
  - "topmost" means topmost *after your current sorting and filtering*, so sort first if you want a
    particular row to survive (e.g. sort by date descending to keep the newest record per key).

  Rows with an **empty lookup value are never touched**. The result is reported as two separate numbers —
  how many removed rows were *fully identical*, and how many had *the same key but different content* —
  and the whole operation is undoable.
- **Sort** — click a column header; click again to reverse. See [§7](#7-sorting-filtering-and-duplicates).
- **Columns** — uncheck columns you do not want; they disappear from the view and from every export.

### Step 6 — Export

Click **Export** and choose either the whole table or a split by a column's values. Both are available
as CSV and XLSX. See [§8](#8-exporting).

---

## 6. Operation reference

All buttons are in the toolbar above the grids. Column-level actions live in the left rail.

| Button | Dialog options | Result | Undoable |
|---|---|---|---|
| **Compare** | ignore case, trim | classifies rows; writes nothing | n/a |
| **Add status column** | column header name; whether to also append reference-only rows first | appends a `1/2/3` column | yes |
| **Drop common** | shows how many rows will be deleted | deletes rows whose key exists in the reference list | yes |
| **Keep common** | shows how many rows will be deleted | deletes rows whose key exists only in the working list | yes |
| **Fill missing** | shows how many rows will be appended | appends one row per reference-only key; **only the key column is filled**, other columns stay empty | yes |
| **Merge columns** | which reference columns to add; optionally "merge same-named headers"; *fill blanks only* vs *overwrite existing* | appends new columns aligned by key, and/or updates same-named columns in place | yes, including the overwritten cell values |
| **Duplicates** (重复项) | — | filters the view to rows whose **lookup value** repeats; a second click restores the full list | n/a (view only) |
| **Dedupe (keep top)** (去重（取最前）) | states whether the current order is a sort or the original file order | removes repeated lookup values, keeping the topmost row in the current order — **also when the rows differ in every other column**; reports *fully identical* vs *same key, different content* separately; blank lookup values are left untouched | yes |
| **Export** | full table or split by column; CSV or XLSX | downloads one file or a zip | n/a |
| **Columns → Apply column filter** | checkboxes per column | removes unchecked columns from the model and all exports | via **Clear history** only |

Notes that matter in practice:

- **Fill missing vs Merge columns.** Fill missing adds *rows*, key only. Merge columns adds *fields* to
  existing rows. To get "everything from both tables in one sheet", run **Merge columns** first, then
  **Fill missing**.
- **Merge columns with same-named headers.** If both tables have a `姓名` column, merge would normally
  append a second one. Enable *merge same-named headers* to update the existing column instead, and
  choose whether to fill only blank cells or to overwrite. The old values are stored in the undo record
  and restored exactly.
- **Duplicate keys in the reference list** are reported. Merge takes the **first** matching reference
  row for each key; if your reference list has duplicates, dedupe it first.

---

## 7. Sorting, filtering and duplicates

**Sort** — click any column header in either grid. Clicking the same header again reverses the
direction; clicking a different header starts ascending on that column. Values order as follows, in
this fixed priority:

1. numbers numerically, dates chronologically,
2. text in natural order — `SKU-2` sorts before `SKU-10`, not after it,
3. **blank values always last**, in both directions,
4. ties keep their previous relative order (stable sort).

Sorting is a **real reorder** of the data, not a display filter: dedupe, duplicate detection, export and
pagination all follow the new order. The current sort is shown next to the grid title.

**Column filter** — the **Columns** panel lists both tables with *All / None / Invert* shortcuts.
Unchecked columns are dropped from the model, so they also leave the export. Re-check them and apply
again to bring them back (reloading the file restores everything).

### Duplicates and dedupe

Both work on the **lookup column only**. Rows are matched by their lookup value; the remaining columns are
irrelevant to the match.

**Duplicates** (重复项) — one click filters the working list to the rows whose lookup value appears more
than once, and the button shows how many rows that is. Blank lookup values are excluded from this count
on purpose: two empty values are not a duplicate pair. The view is read-only; clicking again restores
every row.

**Dedupe (keep top)** (去重（取最前）) — deletes the repeats, keeping exactly one row per lookup value: the
one that is topmost in the table **as it currently stands**. So the rule is *"keep the first row I can see,
counted from the top"*, which means the sort you applied decides who survives.

A worked example — same four rows, two different outcomes:

| VIN | 备注 | 日期 |
|---|---|---|
| V1 | A | 2024-01-05 |
| V1 | B | 2024-06-01 |
| V2 | C | 2024-03-01 |
| V2 | D | 2024-02-01 |

| You do | You get | Why |
|---|---|---|
| Dedupe directly | `V1 / A` and `V2 / C` | original file order; the first V1 and the first V2 win |
| Sort by 日期 descending, then dedupe | `V1 / B` and `V2 / C` | after sorting, the newest V1 (`B`) is on top, so `B` wins |

Note what happened to `V1 / A` versus `V1 / B`: the two rows have the **same VIN but different content**,
and one of them still gets deleted. That is the point of the operation — it removes repeated *lookup
values*, not "rows that look the same". The result dialog reports the two cases separately:

```
Removed 2 duplicates: 0 fully identical, 2 with the same key but different content.
```

Rules that always hold:

- **blank lookup values are never removed** — they are reported as skipped instead;
- the operation is **undoable**, with the deleted rows reinserted at their original positions;
- it always processes the **whole working list**, even when the **Duplicates** view is on — the view is a
  window, not a selection, so it never limits what dedupe touches; the view switches itself off afterwards;
- pagination, exports and subsequent operations all follow the remaining rows.

---

## 8. Exporting

Click **Export**:

| Mode | What you get |
|---|---|
| **Full table** | the current working list, exactly as filtered, sorted and edited |
| **Split by column** | one file per distinct value of the chosen column, packaged in a single `.zip` |

- Formats: **CSV** (UTF-8 with BOM, so Excel opens Chinese text correctly) or **XLSX**
- Split file names default to the column value; values that are illegal in filenames are sanitized, and
  collisions get a numeric suffix — nothing is ever overwritten
- Blank values in the split column go to their own file, not silently dropped
- Exports always reflect the current state: column filter applied, sort order preserved, edits included

---

## 9. Undo and clear history

**Undo** reverses the last operation, up to **8 levels deep**. It restores structure, not just
appearance:

| Operation undone | What is restored |
|---|---|
| Merge columns | appended columns removed, and every overwritten cell written back to its old value |
| Drop common / Keep common / Dedupe | deleted rows reinserted at their original positions |
| Fill missing / Add status column | appended rows and columns truncated |
| Sort | not undoable — re-sort to reverse it |

**Clear history** empties the undo stack, the operation log and the readout. It explicitly **does not
touch the table data** — the dialog says so. Use it when you want a clean session log before handing
the machine over, or when you want to commit the current state and stop worrying about accidental
undo.

---

## 10. Privacy and security model

- **No outbound network access.** CioLookup makes no HTTP requests of its own, sends no telemetry, and
  evaluates nothing remotely. There is no LLM call anywhere: the plain-language readout is generated
  from the actual numbers by deterministic templates, so it can never invent a figure.
- **Data lives in RAM.** Files are parsed into memory; nothing is written to disk except when you
  export. Exports are written to a temporary directory and streamed to the browser, and the temporary
  directory is deleted immediately afterwards.
- **The local server is authenticated.** A random one-time token is generated per launch, injected into
  the page, and required on every API call. Requests without it, or with a foreign `Origin` header, are
  rejected with `403`. This stops other pages in your browser from poking at a running instance.
- **Binds to `127.0.0.1` by default.** Nothing is reachable from the network unless you explicitly pass
  `--host 0.0.0.0`, which you should not do on an untrusted network.
- **Static file serving is path-traversal safe**, and uploads require the token before any body is read.

---

## 11. Supported files and limits

| Aspect | Support |
|---|---|
| `.csv`, `.tsv` | delimiters auto-detected; encodings UTF-8, UTF-8-BOM, UTF-16 (BOM), GB18030/GBK, Big5 |
| `.xlsx`, `.xlsm` | first (or chosen) sheet; shared strings, inline strings, booleans, errors, dates |
| `.xls` | requires `xlrd` (optional dependency, bundled in the packaged builds) |
| Encoding damage | decoded leniently and reported, rather than silently mangled |
| Maximum rows | 2,000,000 per table (a safety cap; the card flags a truncated load) |
| Formulas | read as the **last saved value**; never evaluated |
| Merged cells | only the top-left cell holds the value; the covered cells read as blank (merges are not expanded) |

`.xls` files need `xlrd`. If you run from source without it, loading a `.xls` returns
`xlrd missing: legacy .xls not supported` — either `pip install -r requirements.txt` or re-save the file
as `.xlsx`.

---

## 12. Command-line options

```
python app.py [--port PORT] [--host HOST] [--window | --browser] [--no-browser]
```

| Option | Effect |
|---|---|
| `--port N` | listen on a fixed port. The default is `0` — the OS picks a free port, which avoids "port already in use" after a restart |
| `--host HOST` | bind address, default `127.0.0.1` |
| `--window` | force the native pywebview window |
| `--browser` | force the system browser |
| `--no-browser` | start the server without opening anything (useful for testing, or with `--port` for a fixed URL) |

---

## 13. Build from source

Build dependencies are in `requirements-build.txt` (PyInstaller, plus numpy and Pillow which are only
needed to regenerate the icon).

| Platform | Command | Output |
|---|---|---|
| Windows | `build\build_windows.bat` | `dist\CioLookup.exe` (~15–20 MB) |
| macOS / Linux | `bash build/build_unix.sh` | `dist/CioLookup` |

Or call PyInstaller directly:

```bash
python -m PyInstaller --noconfirm --clean build/CioLookup.spec
```

The spec builds a **single file**, bundles `index.html`, `web/`, `assets/` and `samples/`, hides the
console window, and explicitly excludes `openpyxl`, `numpy`, `pandas`, `matplotlib`, `scipy` and `PIL`
from the runtime bundle. Those exclusions are deliberate: pulling `numpy` in through `openpyxl` used to
crash loading with `SystemError: unknown slot ID` on machines with a mismatched C-extension ABI. The
pure-standard-library XLSX implementation removed that failure mode entirely.

`tools/make_logo.py` regenerates the icon set and skips gracefully when `numpy`/`Pillow` are missing, so
building never fails because of the icon step.

---

## 14. Tests

```bash
python tests/test_engine.py       # 24  comparison, operations, sorting, dedupe, merge
python tests/test_loader.py       # 10  encoding detection, duplicate/blank headers
python tests/test_xlsx_io.py      # 11  pure-stdlib XLSX read/write round-trips

# start a server in a second terminal, then run the end-to-end suite against it
python app.py --port 8734 --no-browser
python tests/test_api.py http://127.0.0.1:8734   # 55  HTTP surface, including auth
```

100 checks in total. The API suite exercises the real HTTP surface: token enforcement, cross-origin
rejection, merge + undo restoring overwritten cells, dedupe keeping the topmost row, CSV/XLSX export and
read-back, and disambiguation of duplicate column names.

---

## 15. Project layout

```
CioLookup/
├─ app.py                  # HTTP server, session state, REST API
├─ index.html              # single-page shell
├─ core/
│  ├─ engine.py            # comparison + every table operation
│  ├─ table.py             # table model, value normalisation, column-name disambiguation
│  ├─ loader.py            # CSV/TSV/XLSX/XLS reading, encoding detection, writing
│  └─ xlsx_io.py           # XLSX reader/writer on the standard library only
├─ web/
│  ├─ app.js               # UI logic, virtual-scrolling grid
│  ├─ i18n.js              # Chinese and English strings
│  └─ style.css            # dark and light themes
├─ assets/                 # icons
├─ build/                  # PyInstaller spec + build scripts
├─ samples/                # sample working/reference lists (Chinese + English)
├─ tests/                  # the four suites above
└─ docs/                   # screenshots
```

---

## 16. Known limitations

- **No shared header, no lookup column.** If the dropdown is empty, the two files have no column whose
  header matches exactly. Check for trailing spaces and full-width vs half-width characters, rename the
  header in the source file, or use the column filter to inspect what each side actually has.
- **One key column at a time.** Composite keys (e.g. `region + article no.`) are not supported; the
  workaround is to add a helper column in the source file that concatenates the parts.
- **Two tables, first sheet.** There is no notion of a multi-table job, and only one sheet per side.
- **Duplicate column *names* are disambiguated on load.** This is unrelated to the dedupe feature: if a
  file physically contains two columns both named `备注`, they are loaded as `备注` and `备注_2`, purely
  so that both remain addressable by name (otherwise a column filter or a merge would silently act on the
  wrong one). No **rows** are ever touched by this, and `去重` only ever looks at the lookup column's values.
- **Blank keys are excluded from comparison and from dedupe**, and are always reported in the readout so
  they cannot be missed.
- **Sorting is not undoable and the original order is not retained.** Sorting really reorders the rows;
  reload the file if you need the file's own order back.
- **Formulas are never evaluated**, only their cached values are read.
- **The `.xls` path is the only optional dependency**; everything else runs on a bare Python install.

---

## 17. License

Released under the **MIT License** — see [LICENSE](LICENSE). Third-party components and their licenses
are listed in [NOTICE](NOTICE).
