/* ══════════════════════════════════════════════════════════════
   CioLookup · 前端主逻辑
   ══════════════════════════════════════════════════════════════ */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* 服务端每次启动注入的一次性令牌，用于阻止其他网页跨站调用本地 API。 */
const TOKEN = document.querySelector('meta[name="cio-token"]')?.content || "";

function apiFetch(path, opts = {}) {
  return fetch(path, {
    ...opts,
    headers: { ...(opts.headers || {}), "X-CIO-Token": TOKEN },
  });
}

async function apiGet(path) {
  const res = await apiFetch(path);
  let data;
  try {
    data = await res.json();
  } catch (e) {
    throw new Error("bad response");
  }
  if (!data.ok) throw new Error(data.error || "error");
  return data;
}

const PAGE = 200;
const ROW_H = 30;
const IDX_W = 48;

const S = {
  lang: localStorage.getItem("ciolookup.lang") || "zh",
  state: null,
  grid: { source: null, reference: null },
  files: { source: null, reference: null },
  sheets: { source: [], reference: [] },
  colRole: "source",
  colSel: { source: new Set(), reference: new Set() },
  colDirty: false,
  logs: [],
  busy: false,
};
window.APP_LANG = S.lang;

/* ─────────────── 基础工具 ─────────────── */
async function api(path, body) {
  const res = await apiFetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let data;
  try {
    data = await res.json();
  } catch (e) {
    throw new Error("bad response");
  }
  if (!data.ok) throw new Error(data.error || "error");
  return data;
}

const t = (k, p) => tr(k, p);
const num = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString());

function toast(msg, type) {
  const el = document.createElement("div");
  el.className = "toast" + (type ? " " + type : "");
  el.textContent = msg;
  $("#toast-wrap").appendChild(el);
  const life = type === "warn" ? 8000 : 2400; // 警告文字较长，停留更久
  setTimeout(() => {
    el.style.transition = "opacity .25s";
    el.style.opacity = "0";
    setTimeout(() => el.remove(), 260);
  }, life);
}

function setBusy(on, text) {
  S.busy = on;
  $("#loading").classList.toggle("hidden", !on);
  $("#loading-text").textContent = text || t("status.busy");
  $("#run-state").classList.toggle("busy", on);
  $("#run-state").lastElementChild.textContent = on ? t("status.busy") : t("status.idle");
}

function statusMsg(msg, detail) {
  $("#status-msg").textContent = msg;
  $("#status-detail").textContent = detail || "";
}

function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

/* ─────────────── 弹窗 ─────────────── */
let modalFinish = null;
let modalPrevFocus = null;

function modalFocusables() {
  return $$(
    'button, input, select, textarea, [href], [tabindex]:not([tabindex="-1"])',
    $("#modal")
  ).filter((el) => !el.disabled && el.offsetParent !== null);
}

function trapModalFocus(e) {
  const items = modalFocusables();
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
}

function closeModal() {
  if (modalFinish) modalFinish(null);
}

function openModal({ title, body, footer }) {
  return new Promise((resolve) => {
    $("#modal-title").textContent = title;
    $("#modal-body").innerHTML = body;
    const foot = $("#modal-foot");
    foot.innerHTML = "";
    const mask = $("#modal-mask");
    modalPrevFocus = document.activeElement;
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      modalFinish = null;
      mask.classList.add("hidden");
      if (modalPrevFocus && typeof modalPrevFocus.focus === "function") {
        modalPrevFocus.focus();
      }
      resolve(val);
    };
    modalFinish = finish;
    (footer || []).forEach((btn) => {
      const b = document.createElement("button");
      b.className = btn.primary ? "primary-btn" : "tool-btn";
      b.textContent = btn.label;
      b.onclick = () => {
        if (btn.onClick && btn.onClick() === false) return;
        finish(btn.value === undefined ? true : btn.value);
      };
      foot.appendChild(b);
    });
    mask.classList.remove("hidden");
    $("#modal-x").onclick = () => finish(null);
    mask.onclick = (e) => {
      if (e.target === mask) finish(null);
    };
    const first = $("#modal-body input[type=text], #modal-body input[type=checkbox]");
    setTimeout(() => (first || $("#modal-x")).focus(), 60);
  });
}

/* ─────────────── 虚拟滚动表格 ─────────────── */
class Grid {
  constructor(root, role) {
    this.root = root;
    this.role = role;
    this.headers = [];
    this.total = 0;
    this.widths = [];
    this.cache = new Map();
    this.pending = new Set();
    this.keyCol = "";
    this.sort = null; // {column, dir} —— 表头排序指示
    this.raf = null;
    this.sample = [];

    this.root.tabIndex = 0;
    this.root.setAttribute("role", "region");
    this.root.setAttribute("aria-label", role === "source" ? t("card.source") : t("card.reference"));
    this.root.addEventListener("scroll", () => this.onScroll(), { passive: true });
    this.root.addEventListener("click", (e) => {
      const cell = e.target.closest(".grid-head .hcell[data-i]");
      if (!cell) return;
      const col = this.headers[Number(cell.dataset.i)];
      if (col !== undefined) onSortClick(this.role, col);
    });
    this.root.addEventListener("mouseover", (e) => {
      const c = e.target.closest(".cell[data-full]");
      if (c) c.title = c.dataset.full;
    });
    window.addEventListener("resize", () => this.schedule());
    this.renderEmpty(t("grid.emptySource"));
  }

  renderEmpty(text, hint) {
    this.body = null;
    this.root.innerHTML = `<div class="grid-empty"><b>${text}</b>${hint ? "<span>" + hint + "</span>" : ""}</div>`;
  }

  bind(meta, keyCol) {
    this.keyCol = keyCol || "";
    if (!meta) {
      this.headers = [];
      this.total = 0;
      this.sample = [];
      this.widths = [];
      this.cache.clear();
      return this.renderEmpty(
        this.role === "source" ? t("grid.emptySource") : t("grid.emptyRef"),
        t("grid.emptyHint")
      );
    }
    const total = meta.view_rows === undefined ? meta.rows : meta.view_rows;
    const sig = meta.headers.join("\u0001");
    const changed = sig !== this.headers.join("\u0001") || total !== this.total;
    if (changed) this.sample = [];
    this.headers = meta.headers.slice();
    this.total = total;
    this.cache.clear();
    this.pending.clear();
    if (changed || !this.widths.length) this.widths = this.estimateWidths();
    if (!total) {
      return this.renderEmpty(t("grid.noMatch"), t("grid.emptyHint"));
    }
    this.build();
    this.ensure();
    this.schedule();
  }

  estimateWidths() {
    const w = (s, base) => {
      let px = 0;
      for (const ch of String(s ?? "")) px += /[\u4e00-\u9fff\uff00-\uffef]/.test(ch) ? 12.2 : 6.7;
      return px + base;
    };
    return this.headers.map((h, i) => {
      let max = w(h, 34);
      for (const r of this.sample.slice(0, 60)) max = Math.max(max, w(r[i], 22));
      return Math.min(300, Math.max(88, Math.round(max)));
    });
  }

  build() {
    // 末列用 1fr 吃掉剩余空间，避免宽屏下右侧出现大片空白
    const tpl = `${IDX_W}px ${this.widths.map((x) => x + "px").join(" ")} 1fr`;
    const totalW = IDX_W + this.widths.reduce((a, b) => a + b, 0);
    const head = this.headers
      .map((h, i) => {
        const isKey = h === this.keyCol;
        const dir = this.sort && this.sort.column === h ? this.sort.dir : "";
        const arrow = dir ? `<span class="sarrow">${dir === "desc" ? "▼" : "▲"}</span>` : "";
        return `<div class="hcell${isKey ? " key" : ""}${dir ? " sorted" : ""}" data-i="${i}" title="${escapeAttr(
          h
        )} · ${escapeAttr(t("tip.sort"))}">${isKey ? '<span class="pin">◉</span>' : ""}<span class="hname">${escapeHtml(
          h
        )}</span>${arrow}</div>`;
      })
      .join("");
    this.root.innerHTML = `
      <div class="grid-inner" style="min-width:${totalW}px">
        <div class="grid-head" style="grid-template-columns:${tpl}">
          <div class="hcell idxhead">#</div>${head}<div class="hcell ghost"></div>
        </div>
        <div class="grid-body" style="height:${this.total * ROW_H}px"></div>
      </div>`;
    this.cols = tpl;
    this.body = this.root.querySelector(".grid-body");
  }

  onScroll() {
    this.ensure();
    this.schedule();
  }

  schedule() {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = null;
      this.paint();
    });
  }

  visibleRange() {
    const top = this.root.scrollTop;
    const h = this.root.clientHeight || 300;
    return [Math.max(0, Math.floor(top / ROW_H) - 4), Math.ceil((top + h) / ROW_H) + 4];
  }

  ensure() {
    if (!this.total) return;
    const [a, b] = this.visibleRange();
    const p1 = Math.floor(a / PAGE);
    const p2 = Math.min(Math.floor((b - 1) / PAGE), Math.floor((this.total - 1) / PAGE));
    for (let p = p1; p <= p2; p++) {
      if (this.cache.has(p) || this.pending.has(p)) continue;
      this.pending.add(p);
      api("/api/preview", {
        role: this.role,
        offset: p * PAGE,
        limit: PAGE,
      })
        .then((d) => {
          this.cache.set(p, d.preview);
          if (p === 0 && !this.sample.length) {
            this.sample = d.preview.rows;
            this.widths = this.estimateWidths();
            this.build();
          }
          this.schedule();
        })
        .catch(() => {})
        .finally(() => this.pending.delete(p));
    }
  }

  rowData(i) {
    const p = Math.floor(i / PAGE);
    const pg = this.cache.get(p);
    if (!pg) return null;
    const local = i - p * PAGE;
    return { row: pg.rows[local], status: pg.status ? pg.status[local] : null };
  }

  paint() {
    if (!this.body) return;
    const [a, b] = this.visibleRange();
    const end = Math.min(b, this.total);
    let html = "";
    for (let i = a; i < end; i++) {
      const d = this.rowData(i);
      const cells = [];
      if (!d) {
        cells.push(`<div class="cell idx dim">${i + 1}</div>`);
        for (let c = 0; c < this.headers.length; c++)
          cells.push(`<div class="cell dim">…</div>`);
      } else {
        cells.push(`<div class="cell idx dim">${i + 1}</div>`);
        d.row.forEach((v, c) => {
          const isKey = this.headers[c] === this.keyCol;
          const isNum = typeof v === "number";
          const txt = v === null || v === undefined ? "" : String(v);
          cells.push(
            `<div class="cell${isNum ? " num" : ""}${isKey ? " key" : ""}" data-full="${escapeAttr(
              txt
            )}">${escapeHtml(txt)}</div>`
          );
        });
      }
      html += `<div class="grid-row ${this.statusClass(d)}" style="top:${
        i * ROW_H
      }px;grid-template-columns:${this.cols}">${cells.join("")}<div class="cell ghost"></div></div>`;
    }
    this.body.innerHTML = html;
  }

  statusClass(d) {
    if (!d || !d.status) return "";
    if (d.status === 3) return "st-common";
    if (d.status === 1) return this.role === "source" ? "st-srconly" : "st-refonly";
    return "";
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}
function escapeAttr(s) {
  return escapeHtml(s).replace(/\n/g, " ");
}

/* ─────────────── 状态同步 ─────────────── */
function applyState(state, opts = {}) {
  S.state = state;
  const srcMeta = state.source;
  const refMeta = state.reference;

  // 文件槽
  renderSlot("source", srcMeta);
  renderSlot("reference", refMeta);

  // 链接列
  const sel = $("#lookup-select");
  const common = state.common_columns || [];
  sel.innerHTML = "";
  if (!srcMeta || !refMeta) {
    sel.innerHTML = `<option value="">${t("lookup.placeholder")}</option>`;
    sel.disabled = true;
    setHint("lookup.hint", false);
  } else if (!common.length) {
    sel.innerHTML = `<option value="">—</option>`;
    sel.disabled = true;
    setHint("lookup.noCommon", true);
  } else {
    common.forEach((c) => {
      const o = document.createElement("option");
      o.value = c;
      o.textContent = c;
      sel.appendChild(o);
    });
    sel.disabled = false;
    sel.value = state.column || common[0];
    setHint("lookup.hint", false);
  }

  // 列筛选
  if (!S.colDirty) {
    syncColList();
  }

  // 表格
  const sorts = state.sort || {};
  if (opts.rebuild !== false) {
    S.grid.source.keyCol = state.column;
    S.grid.reference.keyCol = state.column;
    S.grid.source.sort = sorts.source || null;
    S.grid.reference.sort = sorts.reference || null;
    S.grid.source.bind(srcMeta, state.column);
    S.grid.reference.bind(refMeta, state.column);
  }

  // 指标
  renderMetrics("source", srcMeta);
  renderMetrics("reference", refMeta);
  renderDupState(state, srcMeta);

  // 按钮可用性
  const both = !!(srcMeta && refMeta);
  const hasCol = !!state.column;
  $("#btn-compare").disabled = !(both && hasCol);
  $("#btn-mark").disabled = !(both && hasCol);
  $("#btn-keep").disabled = !(both && hasCol);
  $("#btn-keep-common").disabled = !(both && hasCol);
  $("#btn-append").disabled = !(both && hasCol);
  $("#btn-merge").disabled = !(both && hasCol);
  $("#btn-export").disabled = !srcMeta;
  $("#btn-dup").disabled = !(srcMeta && hasCol);
  $("#btn-dedupe").disabled = !(srcMeta && hasCol && srcMeta.rows > 1);
  $("#btn-undo").disabled = !state.can_undo;

  // 日志
  S.logs = state.logs || [];
  renderLogs();
}

function setHint(key, isErr) {
  const el = $("#lookup-hint");
  el.textContent = t(key);
  el.classList.toggle("err", !!isErr);
}

function renderSlot(role, meta) {
  const slot = $(`#slot-${role}`);
  const drop = $(".drop", slot);
  const info = $(".fileinfo", slot);
  const clearBtn = $(".slot-clear", slot);
  if (!meta) {
    slot.classList.remove("loaded");
    drop.classList.remove("hidden");
    info.classList.add("hidden");
    if (clearBtn) clearBtn.disabled = true;
    S.files[role] = null;
    return;
  }
  slot.classList.add("loaded");
  drop.classList.add("hidden");
  info.classList.remove("hidden");
  if (clearBtn) clearBtn.disabled = false;
  $(".fname", info).textContent = meta.origin || meta.name || "—";
  $(".fileinfo-meta", info).textContent = `${num(meta.rows)} × ${num(meta.cols)}${
    meta.sheet ? " · " + meta.sheet : ""
  }`;
  const sel = $(".sheet-select", info);
  const sheets = S.sheets[role] || [];
  if (sheets.length > 1) {
    sel.classList.remove("hidden");
    sel.innerHTML = sheets
      .map((s) => `<option${s === meta.sheet ? " selected" : ""}>${escapeHtml(s)}</option>`)
      .join("");
  } else {
    sel.classList.add("hidden");
  }
}

function renderMetrics(role, meta) {
  const box = $(`#metrics-${role}`);
  const vals = box.querySelectorAll("b");
  vals[0].textContent = meta ? num(meta.rows) : "–";
  vals[1].textContent = meta ? num(meta.cols) : "–";
}

/* 「重复项」按钮的开关态与计数 */
function renderDupState(state, srcMeta) {
  const on = !!(srcMeta && state.dup_only);
  const btn = $("#btn-dup");
  btn.classList.toggle("on", on);
  btn.setAttribute("aria-pressed", on ? "true" : "false");
  const cnt = $("#dup-cnt");
  cnt.classList.toggle("hidden", !on);
  if (on) cnt.textContent = num(srcMeta.view_rows);
  const rowsMetric = $(`#metrics-source .metric b`);
  if (rowsMetric) {
    rowsMetric.textContent = on ? `${num(srcMeta.view_rows)}/${num(srcMeta.rows)}` : srcMeta ? num(srcMeta.rows) : "–";
  }
}

/* ─────────────── 列筛选 ─────────────── */
function syncColList() {
  const meta = S.state && S.state[S.colRole];
  const list = $("#col-list");
  const applyBtn = $("#btn-apply-cols");
  if (!meta) {
    list.innerHTML = `<p class="empty">${t("column.empty")}</p>`;
    applyBtn.disabled = true;
    return;
  }
  if (!S.colSel[S.colRole].size || S.colSel[S.colRole + "sig"] !== meta.headers.join("\u0001")) {
    S.colSel[S.colRole] = new Set(meta.headers);
    S.colSel[S.colRole + "sig"] = meta.headers.join("\u0001");
  }
  const selected = S.colSel[S.colRole];
  list.innerHTML = meta.headers
    .map((h) => {
      const locked = S.colRole === "source" && h === S.state.column;
      return `<label class="col-item${locked ? " locked" : ""}">
        <input type="checkbox" data-col="${escapeAttr(h)}" ${selected.has(h) ? "checked" : ""} ${
        locked ? "disabled checked" : ""
      }>
        <span title="${escapeAttr(h)}">${escapeHtml(h)}</span></label>`;
    })
    .join("");
  $$("input[type=checkbox]", list).forEach((cb) => {
    cb.onchange = () => {
      const h = cb.dataset.col;
      if (cb.checked) S.colSel[S.colRole].add(h);
      else S.colSel[S.colRole].delete(h);
      S.colDirty = true;
      applyBtn.disabled = S.colSel[S.colRole].size === 0;
    };
  });
  applyBtn.disabled = selected.size === 0;
}

/* ─────────────── 日志面板 ─────────────── */
const TONE_VAR = {
  common: "var(--common)",
  src_only: "var(--src)",
  ref_only: "var(--ref)",
  info: "var(--accent)",
};

function primaryTone(log) {
  const buckets = log.keyBuckets || {};
  if ("src_only" in buckets) return "src_only";
  if ("ref_only" in buckets) return "ref_only";
  if ("common" in buckets) return "common";
  return log.tone || "info";
}

function renderLogs() {
  const strip = $("#log-strip");
  $("#log-count").textContent = S.logs.length;
  if (!S.logs.length) {
    strip.innerHTML = `<div class="log-empty" id="log-empty">
      <svg viewBox="0 0 24 24" class="ico big"><path d="M4 6h16M4 12h10M4 18h13"/></svg>
      <p>${t("ins.empty")}</p></div>`;
    return;
  }
  strip.innerHTML = S.logs
    .slice()
    .reverse()
    .map((log) => logItemHtml(log))
    .join("");
  $$(".log-item", strip).forEach((el) => {
    el.onclick = () => openDrawer(Number(el.dataset.id));
  });
}

function logItemHtml(log) {
  const tone = primaryTone(log);
  const c = TONE_VAR[tone] || TONE_VAR.info;
  const title = t("log." + log.op) !== "log." + log.op ? t("log." + log.op) : log.op;
  const time = new Date(log.ts * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  const buckets = log.keyBuckets || {};
  const tags = Object.keys(buckets)
    .map((k) => `<span class="tag ${k}"><b>${num(buckets[k])}</b>${t("tone." + k)}</span>`)
    .join("");
  const metaBits = [];
  if (log.column) metaBits.push(`<span class="log-key">${escapeHtml(log.column)}</span>`);
  const detailText = logSummary(log);
  return `<div class="log-item" data-id="${log.id}" style="--c:${c}">
    <div class="log-top"><span class="log-title">${escapeHtml(title)}</span><span class="log-time">${time}</span></div>
    <div class="log-meta">${metaBits.join("")}${detailText ? "<span>" + detailText + "</span>" : ""}</div>
    ${tags ? `<div class="log-tags">${tags}</div>` : ""}
  </div>`;
}

function logSummary(log) {
  const r = log.result || log.detail || {};
  const s = log.stats;
  if (log.op === "compare" && s)
    return `${num(s.common)} / ${num(s.src_only)} / ${num(s.ref_only)}`;
  if (log.op === "load") return `${num(r.rows)} × ${num(r.cols)}`;
  if (log.op === "mark")
    return r.appended ? `+${num(r.appended)} ${t("metric.rows")}` : "";
  if (log.op === "keep_src_only") return `−${num(r.removed)}`;
  if (log.op === "keep_common") return `−${num(r.removed)}`;
  if (log.op === "dedupe") return `−${num(r.removed)}`;
  if (log.op === "append_ref_only") return `+${num(r.appended)}`;
  if (log.op === "merge_columns") {
    const a = (r.merged || []).length;
    const u = (r.updated_cols || []).length;
    if (a && u) return `+${a} −${u} ${t("metric.cols")}`;
    if (a) return `+${a} ${t("metric.cols")}`;
    if (u) return `⟳${u} ${t("metric.cols")}`;
    return "";
  }
  if (log.op === "export_full") return `${num(r.rows)} × ${num(r.cols)} · ${r.format}`;
  if (log.op === "export_split") return `${num(r.files)} files`;
  return "";
}

async function openDrawer(id) {
  const log = S.logs.find((l) => l.id === id);
  if (!log) return;
  const drawer = $("#drawer");
  const body = $("#drawer-body");
  $("#drawer-title").textContent = t("drawer.title", { op: t("log." + log.op) });
  const buckets = log.keyBuckets || {};
  const tones = Object.keys(buckets);
  if (!tones.length) {
    $("#drawer-sub").textContent = "";
    body.innerHTML = `<p class="nar-placeholder">${t("drawer.empty")}</p>`;
    drawer.classList.remove("hidden");
    $("#drawer-mask").classList.remove("hidden");
    return;
  }
  let tone = tones.includes(primaryTone(log)) ? primaryTone(log) : tones[0];
  let offset = 0;
  let total = buckets[tone] || 0;
  let seq = 0;

  const chips = tones
    .map(
      (k) =>
        `<button class="tool-btn" data-tone="${k}" style="height:26px;font-size:11px;${
          k === tone ? "border-color:" + (TONE_VAR[k] || "var(--accent)") : ""
        }">${t("tone." + k)} · ${num(buckets[k])}</button>`
    )
    .join("");
  body.innerHTML = `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">${chips}</div><div id="key-list"></div>`;
  $("#drawer-sub").textContent = t("drawer.count", { n: num(total) });
  drawer.classList.remove("hidden");
  $("#drawer-mask").classList.remove("hidden");

  const load = async (reset) => {
    const my = ++seq;
    const list = $("#key-list");
    if (reset) {
      offset = 0;
      list.innerHTML = `<p class="nar-placeholder">…</p>`;
      const oldMore = $("#key-more");
      if (oldMore) oldMore.remove();
    }
    try {
      const d = await apiGet(
        `/api/log/items?id=${id}&tone=${encodeURIComponent(tone)}&offset=${offset}&limit=500`
      );
      if (my !== seq) return;
      total = d.total;
      if (reset) list.innerHTML = "";
      if (!d.items.length) {
        if (!offset) list.innerHTML = `<p class="nar-placeholder">${t("drawer.empty")}</p>`;
      } else {
        list.insertAdjacentHTML(
          "beforeend",
          d.items
            .map(
              (v, i) =>
                `<div class="key-row" style="--c:${TONE_VAR[tone] || "var(--line-2)"}">
                  <span class="stripe"></span>
                  <span class="idx">${offset + i + 1}</span>
                  <span class="val">${escapeHtml(v)}</span>
                </div>`
            )
            .join("")
        );
        offset += d.items.length;
      }
      $("#drawer-sub").textContent = t("drawer.count", { n: num(total) });
      let more = $("#key-more");
      if (offset < total) {
        if (!more) {
          more = document.createElement("button");
          more.id = "key-more";
          more.className = "log-more";
          more.onclick = () => load(false);
          list.after(more);
        }
        more.disabled = false;
        more.textContent = t("drawer.more", { n: num(total - offset) });
      } else if (more) {
        more.remove();
      }
    } catch (e) {
      if (my !== seq) return;
      list.innerHTML = `<p class="nar-placeholder">${escapeHtml(e.message)}</p>`;
    }
  };

  $$("[data-tone]", body).forEach((b) => {
    b.onclick = () => {
      $$("[data-tone]", body).forEach((x) => (x.style.borderColor = ""));
      b.style.borderColor = TONE_VAR[b.dataset.tone] || "var(--accent)";
      tone = b.dataset.tone;
      load(true);
    };
  });
  load(true);
}

function closeDrawer() {
  $("#drawer").classList.add("hidden");
  $("#drawer-mask").classList.add("hidden");
}

/* ─────────────── 叙事解读 ─────────────── */
function renderNarration(html) {
  $("#nar-body").innerHTML = html;
}

function renderCompareNarration(stats) {
  const rel = t("nar.relation." + stats.relation);
  const verdictColor =
    stats.relation === "disjoint" ? "var(--common)" : "var(--accent)";
  const bits = [
    `<span class="verdict" style="background:${verdictColor}1f;color:${verdictColor}">${rel}</span>`,
    `<p>${t("nar.compareLead", {
      col: `<code>${escapeHtml(stats.column)}</code>`,
      src: num(stats.src_rows),
      ref: num(stats.ref_rows),
    })}</p>`,
    `<ul>
      <li>${t("nar.common", { n: num(stats.common) })}</li>
      <li>${t("nar.srcOnly", { n: num(stats.src_only) })}</li>
      <li>${t("nar.refOnly", { n: num(stats.ref_only) })}</li>
    </ul>`,
    `<p>${t("nar.coverage", { c1: stats.coverage_src, c2: stats.coverage_ref })}</p>`,
  ];
  if (stats.dup_src || stats.dup_ref)
    bits.push(`<p>${t("nar.dup", { d1: num(stats.dup_src), d2: num(stats.dup_ref) })}</p>`);
  if (stats.empty_src || stats.empty_ref)
    bits.push(`<p>${t("nar.empty", { e1: num(stats.empty_src), e2: num(stats.empty_ref) })}</p>`);

  bits.push(`<div class="nar-divider"></div>`);
  bits.push(`<p><b>${t("nar.advice")}</b></p>`);
  const advice = [];
  if (stats.src_only > 0) advice.push(t("nar.adviceKeep"));
  if (stats.ref_only > 0) advice.push(t("nar.adviceMerge"));
  advice.push(t("nar.adviceMark"));
  bits.push(`<ul>${advice.map((a) => `<li>${a}</li>`).join("")}</ul>`);
  renderNarration(bits.join(""));
}

/* ─────────────── 文件加载 ─────────────── */
function fileToArrayBuffer(file) {
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(fr.result);
    fr.onerror = () => reject(new Error("read error"));
    fr.readAsArrayBuffer(file);
  });
}

async function loadFile(role, file, sheet) {
  if (!file) return;
  const okExt = /\.(xlsx|xlsm|xls|csv|tsv|txt)$/i.test(file.name);
  if (!okExt) return toast(t("toast.badFile"), "err");
  S.files[role] = { file, name: file.name };
  setBusy(true, t("status.busy"));
  try {
    const buf = await fileToArrayBuffer(file);
    const qs = new URLSearchParams({ role, filename: file.name });
    if (sheet) qs.set("sheet", sheet);
    const res = await apiFetch("/api/load?" + qs.toString(), { method: "POST", body: buf });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error);
    S.sheets[role] = data.sheets || [];
    S.colDirty = false;
    applyState(data.state);
    const meta = data.state[role];
    toast(t("toast.loaded", { name: meta.name, rows: num(meta.rows), cols: num(meta.cols) }), "ok");
    (data.warnings || []).forEach((w) => {
      const key = Array.isArray(w) ? w[0] : w;
      const n = Array.isArray(w) ? w[1] : 0;
      toast(t(key, { n: num(n) }), "warn");
    });
    updateNarrationIdle();
    statusMsg(t("status.ready"), `${num(meta.rows)} × ${num(meta.cols)}`);
  } catch (e) {
    toast(t("toast.loadFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

function updateNarrationIdle() {
  const st = S.state;
  if (!st) return;
  if (st.source && st.reference) {
    renderNarration(
      `<p>${t("nar.ready", { src: num(st.source.rows), ref: num(st.reference.rows) })}</p>`
    );
  } else {
    renderNarration(`<p class="nar-placeholder">${t("ins.placeholder")}</p>`);
  }
}

/* ─────────────── 操作 ─────────────── */
async function runCompare() {
  if (!S.state || !S.state.column) return toast(t("toast.needCol"), "err");
  setBusy(true, t("status.busy"));
  try {
    const d = await api("/api/compare", {
      column: S.state.column,
      ignore_case: $("#opt-ignore-case").checked,
      trim: $("#opt-trim").checked,
    });
    applyState(d.state, { rebuild: false });
    S.grid.source.bind(d.state.source, d.state.column);
    S.grid.reference.bind(d.state.reference, d.state.column);
    renderCompareNarration(d.stats);
    statusMsg(t("toast.compareDone"), t("nar.relation." + d.stats.relation));
    toast(t("toast.compareDone"), "ok");
  } catch (e) {
    toast(t("toast.opFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

/* ─────────────── 表头排序 ─────────────── */
async function onSortClick(role, col) {
  if (S.busy || !col) return;
  const cur = (S.state && S.state.sort && S.state.sort[role]) || null;
  const dir = cur && cur.column === col && cur.dir === "asc" ? "desc" : "asc";
  setBusy(true, t("status.busy"));
  try {
    const d = await api("/api/sort", { role, column: col, dir });
    applyState(d.state);
    const g = S.grid[role];
    if (g && g.root) g.root.scrollTop = 0;
    statusMsg(t("toast.sorted"), `${col} ${t("sort." + dir)}`);
  } catch (e) {
    toast(t("toast.opFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

/* ─────────────── 重复项视图 ─────────────── */
async function toggleDup() {
  if (S.busy) return;
  const on = !(S.state && S.state.dup_only);
  setBusy(true, t("status.busy"));
  try {
    const d = await api("/api/dup-filter", { dup_only: on });
    applyState(d.state);
    const g = S.grid.source;
    if (g && g.root) g.root.scrollTop = 0;
    if (on && !d.dup_rows) {
      toast(t("toast.dupNone"), "warn");
      updateNarrationIdle();
      return;
    }
    if (d.dup_only) {
      renderNarration(
        `<p>${t("nar.dupView", {
          n: num(d.dup_rows),
          k: num(d.dup_keys),
          total: num(S.state.source.rows),
        })}</p><p class="hint">${t("nar.dupViewHint")}</p>`
      );
    } else {
      updateNarrationIdle();
    }
  } catch (e) {
    toast(t("toast.opFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

async function runOp(action, params) {
  setBusy(true, t("status.busy"));
  try {
    const d = await api("/api/op", { action, params });
    applyState(d.state);
    narrateOp(d, params);
    if (action === "dedupe") {
      const r = d.result || {};
      toast(t("toast.dedupe", { e: num(r.exact), f: num(r.diff) }), "ok");
    } else {
      toast(t("toast.opDone"), "ok");
    }
    statusMsg(t("toast.opDone"), t("log." + action));
    return d;
  } catch (e) {
    toast(t("toast.opFail", { msg: e.message }), "err");
    return null;
  } finally {
    setBusy(false);
  }
}

function narrateOp(d, params) {
  const r = d.result || {};
  const parts = [];
  if (d.action === "mark") {
    parts.push(
      `<p>${t("nar.markDone", {
        col: escapeHtml(r.column_added),
        a: num(r.counts.src_only),
        b: num(r.counts.ref_only),
        c: num(r.counts.common),
      })}</p>`
    );
    if (!params || !params.append_ref_only) parts.push(`<p>${t("nar.markNoAppend")}</p>`);
  } else if (d.action === "keep_src_only") {
    parts.push(`<p>${t("nar.keepDone", { n: num(r.removed), m: num(r.after) })}</p>`);
  } else if (d.action === "keep_common") {
    parts.push(`<p>${t("nar.keepCommonDone", { n: num(r.removed), m: num(r.after) })}</p>`);
  } else if (d.action === "dedupe") {
    if (r.removed) {
      parts.push(
        `<p>${t("nar.dedupeDone", {
          n: num(r.removed),
          e: num(r.exact),
          f: num(r.diff),
          m: num(r.after),
        })}</p>`
      );
    } else {
      parts.push(`<p>${t("nar.dedupeNone")}</p>`);
    }
    if (r.blank_kept) parts.push(`<p class="hint">${t("nar.dedupeBlank", { n: num(r.blank_kept) })}</p>`);
  } else if (d.action === "append_ref_only") {
    parts.push(`<p>${t("nar.appendDone", { n: num(r.appended), m: num(r.after) })}</p>`);
  } else if (d.action === "merge_columns") {
    if ((r.merged || []).length)
      parts.push(
        `<p>${t("nar.mergeDone", {
          cols: r.merged.map((c) => `<code>${escapeHtml(c)}</code>`).join(" "),
          n: num(r.filled),
          s: num(r.skipped),
        })}</p>`
      );
    if ((r.updated_cols || []).length)
      parts.push(
        `<p>${t("nar.mergeUpdate", {
          cols: r.updated_cols.map((c) => `<code>${escapeHtml(c)}</code>`).join(" "),
          rows: num(r.updated_rows),
          f: num(r.cells_filled),
          o: num(r.cells_overwritten),
        })}</p>`
      );
    if (r.duplicate_rows)
      parts.push(`<p>${t("nar.mergeDup", { n: num(r.duplicate_rows) })}</p>`);
  }
  if (d.state.last_stats) {
    parts.push(`<div class="nar-divider"></div>`);
    const s = d.state.last_stats;
    parts.push(
      `<p><b>${t("nar.verdict")}</b> · ${t("nar.relation." + s.relation)} — ${t("nar.common", {
        n: num(s.common),
      })}，${t("nar.srcOnly", { n: num(s.src_only) })}，${t("nar.refOnly", {
        n: num(s.ref_only),
      })}</p>`
    );
  }
  renderNarration(parts.join(""));
}

/* ─────────────── 各操作弹窗 ─────────────── */
async function modalMark() {
  const def = "Lookup Status";
  let header = def;
  let append = false;
  const html = `
    <div class="field"><label>${t("modal.mark.header")}</label>
      <input type="text" id="mark-header" value="${def}"></div>
    <label class="check"><input type="checkbox" id="mark-append">
      <span><span>${t("modal.mark.append")}</span><em>${t("modal.mark.appendSub")}</em></span></label>`;
  const ok = await openModal({
    title: t("modal.mark.title"),
    body: html,
    footer: [
      { label: t("btn.cancel"), value: false },
      {
        label: t("btn.run"),
        primary: true,
        value: true,
        onClick: () => {
          header = ($("#mark-header").value || def).trim();
          append = $("#mark-append").checked;
          if (!header) return false;
          return true;
        },
      },
    ],
  });
  if (!ok) return;
  await runOp("mark", { header, append_ref_only: append });
}

async function modalKeep() {
  const s = S.state.last_stats;
  if (!s) await runCompare();
  const st = S.state.last_stats;
  const n = st ? st.src_only_rows : 0;
  if (!n) return toast(t("modal.keep.body", { n: 0 }), "err");
  const html = `<p>${t("modal.keep.body", { n: num(n) })}</p>
    <p class="hint">${t("modal.keep.warn", {
      a: num(st.src_rows),
      b: num(st.src_rows - st.src_common_rows),
    })}</p>`;
  const ok = await openModal({
    title: t("modal.keep.title"),
    body: html,
    footer: [
      { label: t("btn.cancel"), value: false },
      { label: t("btn.run"), primary: true, value: true },
    ],
  });
  if (ok) await runOp("keep_src_only", {});
}

async function modalKeepCommon() {
  const s = S.state.last_stats;
  if (!s) await runCompare();
  const st = S.state.last_stats;
  const n = st ? st.src_only_rows : 0;
  if (!n) return toast(t("modal.keepCommon.none", { n: 0 }), "err");
  const html = `<p>${t("modal.keepCommon.body", { n: num(n) })}</p>
    <p class="hint">${t("modal.keep.warn", {
      a: num(st.src_rows),
      b: num(st.src_rows - st.src_only_rows),
    })}</p>`;
  const ok = await openModal({
    title: t("modal.keepCommon.title"),
    body: html,
    footer: [
      { label: t("btn.cancel"), value: false },
      { label: t("btn.run"), primary: true, value: true },
    ],
  });
  if (ok) await runOp("keep_common", {});
}

async function modalDedupe() {
  const st = S.state;
  const meta = st && st.source;
  if (!meta) return;
  const sort = st.sort && st.sort.source;
  const order = sort
    ? t("modal.dedupe.bySort", {
        col: `<code>${escapeHtml(sort.column)}</code>`,
        dir: t("sort." + sort.dir),
      })
    : t("modal.dedupe.byNatural");
  const html = `<p>${t("modal.dedupe.body", { col: `<code>${escapeHtml(st.column)}</code>` })}</p>
    <p class="hint">${order}</p>
    <p class="hint">${t("modal.dedupe.warn")}</p>`;
  const ok = await openModal({
    title: t("modal.dedupe.title"),
    body: html,
    footer: [
      { label: t("btn.cancel"), value: false },
      { label: t("btn.run"), primary: true, value: true },
    ],
  });
  if (ok) await runOp("dedupe", {});
}

async function modalAppend() {
  if (!S.state.last_stats) await runCompare();
  const st = S.state.last_stats;
  const n = st ? st.ref_only : 0;
  if (!n) return toast(t("modal.append.none"), "err");
  const html = `<p>${t("modal.append.body", {
    n: num(n),
    col: escapeHtml(S.state.column),
  })}</p>`;
  const ok = await openModal({
    title: t("modal.append.title"),
    body: html,
    footer: [
      { label: t("btn.cancel"), value: false },
      { label: t("btn.run"), primary: true, value: true },
    ],
  });
  if (ok) await runOp("append_ref_only", {});
}

async function modalMerge() {
  const ref = S.state.reference;
  const src = S.state.source;
  if (!ref) return;
  const cols = ref.headers.filter((h) => h !== S.state.column);
  if (!cols.length) return toast(t("drawer.empty"), "err");
  const srcHeaders = new Set((src && src.headers) || []);
  const sameCols = cols.filter((c) => srcHeaders.has(c));

  const itemHtml = (c, kind, checked) => {
    // kind: "new" 追加新列 | "update" 更新源表同名列
    const badge =
      kind === "update" ? `<em class="pick-upd">${t("modal.merge.upd")}</em>` : "";
    return `<label class="pick-item" data-kind="${kind}"><input type="checkbox" value="${escapeAttr(
      c
    )}"${checked ? " checked" : ""}><span>${escapeHtml(c)}</span>${badge}</label>`;
  };

  const renderList = (mergeSame) => {
    const items = cols
      .map((c) => {
        const dup = srcHeaders.has(c);
        if (dup && !mergeSame) {
          return `<label class="pick-item" data-kind="dup"><input type="checkbox" value="${escapeAttr(
            c
          )}" disabled><span>${escapeHtml(c)}</span><em class="pick-dup">${t(
            "modal.merge.dup"
          )}</em></label>`;
        }
        // 勾选"合并一致列"时同名列默认选中；新列始终默认选中
        return itemHtml(c, dup ? "update" : "new", true);
      })
      .join("");
    return `<div class="pick-list">${items}</div>`;
  };

  const body = `
    <p class="hint" style="margin-bottom:10px">${t("modal.merge.body", {
      col: escapeHtml(S.state.column),
    })}</p>
    <label class="check" id="merge-same-row" style="margin-bottom:8px">
      <input type="checkbox" id="merge-same" ${
        sameCols.length ? "checked" : "disabled"
      }><span><span>${t("modal.merge.same")}</span><em>${
        sameCols.length
          ? t("modal.merge.sameSub", { n: sameCols.length })
          : t("modal.merge.noSame")
      }</em></span></label>
    <div class="field${sameCols.length ? "" : " hidden"}" id="f-overwrite" style="margin-bottom:10px">
      <div class="radio-row">
        <div class="radio-card on" data-ov="0"><b>${t("modal.merge.fillEmpty")}</b><span>${t(
          "modal.merge.fillEmptySub"
        )}</span></div>
        <div class="radio-card" data-ov="1"><b>${t("modal.merge.overwrite")}</b><span>${t(
          "modal.merge.overwriteSub"
        )}</span></div>
      </div></div>
    <div class="field"><label>${t("modal.merge.pick")}</label>
      <div style="display:flex;gap:8px;margin-bottom:6px">
        <button class="link-btn" id="pick-all">${t("modal.merge.all")}</button>
        <button class="link-btn" id="pick-none">${t("modal.merge.none")}</button>
      </div>
      <div id="merge-list">${renderList(!!sameCols.length)}</div></div>`;

  let overwrite = false;
  setTimeout(() => {
    const syncList = () => {
      const on = $("#merge-same").checked;
      $("#f-overwrite").classList.toggle("hidden", !on);
      $("#merge-list").innerHTML = renderList(on);
      bindPickBtns();
    };
    const bindPickBtns = () => {
      $("#pick-all").onclick = () =>
        $$("#merge-list input:not(:disabled)").forEach((i) => (i.checked = true));
      $("#pick-none").onclick = () =>
        $$("#merge-list input:not(:disabled)").forEach((i) => (i.checked = false));
    };
    $("#merge-same").onchange = syncList;
    $$("#f-overwrite .radio-card").forEach((card) => {
      card.onclick = () => {
        $$("#f-overwrite .radio-card").forEach((c) => c.classList.remove("on"));
        card.classList.add("on");
        overwrite = card.dataset.ov === "1";
      };
    });
    bindPickBtns();
  }, 30);

  const ok = await openModal({
    title: t("modal.merge.title"),
    body,
    footer: [
      { label: t("btn.cancel"), value: false },
      { label: t("btn.run"), primary: true, value: true },
    ],
  });
  if (!ok) return;
  const srcHeadersFinal = srcHeaders;
  const mergeSameOn = $("#merge-same") ? $("#merge-same").checked : false;
  const picked = $$("#merge-list input:checked").map((i) => i.value);
  if (!picked.length) return;
  const appendCols = picked.filter((c) => !srcHeadersFinal.has(c));
  const updateCols = mergeSameOn ? picked.filter((c) => srcHeadersFinal.has(c)) : [];
  if (!appendCols.length && !updateCols.length) return;
  await runOp("merge_columns", {
    columns: appendCols,
    update_columns: updateCols,
    overwrite,
  });
}

async function modalExport() {
  const src = S.state.source;
  if (!src) return;
  const cols = src.headers;
  let mode = "full";
  const payload = { mode: "full", format: "csv", column: "", prefix: "" };

  const body = `
    <div class="field"><label>${t("modal.export.mode")}</label>
      <div class="radio-row">
        <div class="radio-card on" data-mode="full"><b>${t("modal.export.full")}</b><span>${t(
    "modal.export.fullSub"
  )}</span></div>
        <div class="radio-card" data-mode="split"><b>${t("modal.export.split")}</b><span>${t(
    "modal.export.splitSub"
  )}</span></div>
      </div></div>
    <div class="field"><label>${t("modal.export.format")}</label>
      <select id="exp-format"><option value="csv">CSV (.csv)</option><option value="xlsx">Excel (.xlsx)</option></select></div>
    <div class="field hidden" id="f-splitcol"><label>${t("modal.export.splitCol")}</label>
      <select id="exp-col">${cols
        .map((c) => `<option value="${escapeAttr(c)}">${escapeHtml(c)}</option>`)
        .join("")}</select>
      <div class="sub" id="exp-groups"></div></div>
    <div class="field hidden" id="f-prefix"><label>${t("modal.export.prefix")}</label>
      <input type="text" id="exp-prefix" value=""><div class="sub">${t(
        "modal.export.prefixSub"
      )}</div></div>`;

  const refreshGroups = async () => {
    const el = $("#exp-groups");
    if (!el || mode !== "split") return;
    const col = $("#exp-col").value;
    el.textContent = "…";
    try {
      const r = await api("/api/column-values", { column: col });
      el.textContent = t("modal.export.groups", { n: r.count });
    } catch (e) {
      el.textContent = "";
    }
  };

  setTimeout(() => {
    $$(".radio-card").forEach((card) => {
      card.onclick = () => {
        $$(".radio-card").forEach((c) => c.classList.remove("on"));
        card.classList.add("on");
        mode = card.dataset.mode;
        $("#f-splitcol").classList.toggle("hidden", mode !== "split");
        $("#f-prefix").classList.toggle("hidden", mode !== "split");
        refreshGroups();
      };
    });
    $("#exp-col").onchange = refreshGroups;
  }, 30);

  const ok = await openModal({
    title: t("modal.export.title"),
    body,
    footer: [
      { label: t("btn.cancel"), value: false },
      {
        label: t("btn.export"),
        primary: true,
        value: true,
        onClick: () => {
          payload.mode = mode;
          payload.format = $("#exp-format").value;
          payload.column = mode === "split" ? $("#exp-col").value : "";
          payload.prefix = mode === "split" ? $("#exp-prefix").value : "";
          if (mode === "split" && !payload.column) {
            toast(t("modal.export.noCol"), "err");
            return false;
          }
          return true;
        },
      },
    ],
  });
  if (!ok) return;
  await doExport(payload);
}

async function doExport(payload) {
  setBusy(true, t("status.busy"));
  try {
    const res = await apiFetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      const j = await res.json().catch(() => ({ error: "export failed" }));
      throw new Error(j.error);
    }
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const name = m ? decodeURIComponent(m[1]) : "CioLookup_export.zip";
    download(blob, name);
    toast(t("toast.exported", { name }), "ok");
    const st = await (await apiFetch("/api/state")).json();
    if (st.ok) applyState(st.state);
    if (payload.mode === "split") {
      renderNarration(
        `<p>${t("nar.exportSplit", {
          col: escapeHtml(payload.column),
          n: "—",
          fmt: payload.format.toUpperCase(),
        })}</p>`
      );
    } else {
      renderNarration(
        `<p>${t("nar.exportFull", {
          rows: num(S.state.source.rows),
          cols: num(S.state.source.cols),
          fmt: payload.format.toUpperCase(),
        })}</p>`
      );
    }
  } catch (e) {
    toast(t("toast.opFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

/* ─────────────── 主题 ─────────────── */
function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function applyTheme(theme, persist = true) {
  document.documentElement.dataset.theme = theme;
  if (persist) {
    try {
      localStorage.setItem("ciolookup.theme", theme);
    } catch (e) {
      /* 隐私模式下忽略 */
    }
  }
  const btn = $("#btn-theme");
  if (btn) {
    const label = theme === "dark" ? t("theme.toLight") : t("theme.toDark");
    btn.title = label;
    btn.setAttribute("aria-label", label);
  }
}

/* ─────────────── 事件绑定 ─────────────── */
function bindEvents() {
  // 主题
  $("#btn-theme").onclick = () => {
    applyTheme(currentTheme() === "dark" ? "light" : "dark");
  };

  // 语言
  $$("#lang-seg button").forEach((b) => {
    b.onclick = () => {
      S.lang = b.dataset.lang;
      window.APP_LANG = S.lang;
      localStorage.setItem("ciolookup.lang", S.lang);
      applyI18n();
    };
  });

  // 文件槽
  ["source", "reference"].forEach((role) => {
    const slot = $(`#slot-${role}`);
    const input = $(".file-input", slot);
    const drop = $(".drop", slot);
    drop.onclick = () => input.click();
    drop.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        input.click();
      }
    };
    input.onchange = () => {
      if (input.files[0]) loadFile(role, input.files[0]);
      input.value = "";
    };
    $(".slot-clear", slot).onclick = (e) => {
      e.stopPropagation();
      unload(role);
    };
    const fdel = $(".fdel", slot);
    fdel.onclick = () => unload(role);
    fdel.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        unload(role);
      }
    };
    $(".sheet-select", slot).onchange = (e) => {
      const f = S.files[role];
      if (f && f.file) loadFile(role, f.file, e.target.value);
    };
    // 拖拽
    slot.addEventListener("dragover", (e) => {
      e.preventDefault();
      slot.classList.add("dragover");
    });
    slot.addEventListener("dragleave", () => slot.classList.remove("dragover"));
    slot.addEventListener("drop", (e) => {
      e.preventDefault();
      slot.classList.remove("dragover");
      const f = e.dataTransfer.files[0];
      if (f) loadFile(role, f);
    });
  });

  // 需要在 loadFile 中记录原始 File 以便切换 sheet 时重载
  // （已在 loadFile 内部处理，无需额外覆盖）

  // 链接列
  $("#lookup-select").onchange = async (e) => {
    try {
      const d = await api("/api/lookup", { column: e.target.value });
      applyState(d.state, { rebuild: false });
      S.grid.source.bind(d.state.source, d.state.column);
      S.grid.reference.bind(d.state.reference, d.state.column);
      updateNarrationIdle();
    } catch (err) {
      toast(err.message, "err");
    }
  };
  const onLookupOptionChange = () => {
    if (!S.state || !S.state.column) return;
    // 重新比对：既同步归一化开关，也刷新表格状态色与右侧解读。
    runCompare();
  };
  $("#opt-ignore-case").onchange = onLookupOptionChange;
  $("#opt-trim").onchange = onLookupOptionChange;

  // 列筛选
  $$("#col-seg button").forEach((b) => {
    b.onclick = () => {
      $$("#col-seg button").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      S.colRole = b.dataset.role;
      syncColList();
    };
  });
  $$(".col-actions .link-btn").forEach((b) => {
    b.onclick = () => {
      const meta = S.state && S.state[S.colRole];
      if (!meta) return;
      const set = S.colSel[S.colRole];
      if (b.dataset.col === "all") meta.headers.forEach((h) => set.add(h));
      if (b.dataset.col === "none") {
        set.clear();
        if (S.colRole === "source" && S.state.column) set.add(S.state.column);
      }
      if (b.dataset.col === "invert") {
        meta.headers.forEach((h) => (set.has(h) ? set.delete(h) : set.add(h)));
        if (S.colRole === "source" && S.state.column) set.add(S.state.column);
      }
      S.colDirty = true;
      syncColList();
    };
  });
  $("#btn-apply-cols").onclick = async () => {
    const keep = Array.from(S.colSel[S.colRole]);
    if (!keep.length) return;
    setBusy(true, t("status.busy"));
    try {
      const d = await api("/api/columns", { role: S.colRole, columns: keep });
      S.colDirty = false;
      applyState(d.state);
      updateNarrationIdle();
      toast(t("toast.colsApplied"), "ok");
    } catch (e) {
      toast(t("toast.opFail", { msg: e.message }), "err");
    } finally {
      setBusy(false);
    }
  };

  // 工具按钮
  $("#btn-compare").onclick = runCompare;
  $("#btn-mark").onclick = modalMark;
  $("#btn-keep").onclick = modalKeep;
  $("#btn-keep-common").onclick = modalKeepCommon;
  $("#btn-append").onclick = modalAppend;
  $("#btn-merge").onclick = modalMerge;
  $("#btn-export").onclick = modalExport;
  $("#btn-dup").onclick = toggleDup;
  $("#btn-dedupe").onclick = modalDedupe;

  $("#btn-undo").onclick = async () => {
    try {
      const d = await api("/api/undo", {});
      if (!d.undone) return toast(t("toast.noUndo"), "err");
      applyState(d.state);
      renderNarration(`<p>${t("nar.undo", { op: t("log." + d.undone) })}</p>`);
      toast(t("toast.undone"), "ok");
    } catch (e) {
      toast(t("toast.opFail", { msg: e.message }), "err");
    }
  };

  $("#btn-reset").onclick = async () => {
    const ok = await openModal({
      title: t("modal.reset.title"),
      body: `<p>${t("modal.reset.body")}</p>`,
      footer: [
        { label: t("btn.cancel"), value: false },
        { label: t("btn.reset"), primary: true, value: true },
      ],
    });
    if (!ok) return;
    try {
      const d = await api("/api/reset", {});
      applyState(d.state);
      toast(t("toast.reset"), "ok");
      updateNarrationIdle();
    } catch (e) {
      toast(t("toast.opFail", { msg: e.message }), "err");
    }
  };

  $("#drawer-x").onclick = closeDrawer;
  $("#drawer-mask").onclick = closeDrawer;
  $("#btn-demo").onclick = loadDemo;

  $("#btn-quit").onclick = async () => {
    const ok = await openModal({
      title: t("quit.title"),
      body: `<p>${t("quit.body")}</p>`,
      footer: [
        { label: t("btn.cancel"), value: false },
        { label: t("quit.confirm"), primary: true, value: true },
      ],
    });
    if (!ok) return;
    try {
      await apiFetch("/api/quit", { method: "POST", body: "{}" });
    } catch (e) {
      /* 服务已退出 */
    }
    document.body.innerHTML = `<div class="bye">
      <img src="assets/logo-176.png" alt="">
      <h1>CioLookup</h1>
      <p>${t("quit.done")}</p></div>`;
  };
  document.addEventListener("keydown", (e) => {
    const modalOpen = !$("#modal-mask").classList.contains("hidden");
    if (e.key === "Escape") {
      if (modalOpen) closeModal();
      closeDrawer();
    } else if (e.key === "Tab" && modalOpen) {
      trapModalFocus(e);
    }
  });
}

async function unload(role) {
  try {
    const d = await api("/api/unload", { role });
    S.sheets[role] = [];
    applyState(d.state);
    updateNarrationIdle();
  } catch (e) {
    toast(e.message, "err");
  }
}

async function fetchSample(base) {
  // 示例数据也跟随界面语言：英文界面优先取 *_en.csv，不存在时回退默认文件
  const names = S.lang === "en" ? [`${base}_en.csv`, `${base}.csv`] : [`${base}.csv`];
  for (const name of names) {
    const res = await fetch("/samples/" + name);
    if (res.ok) return { name, blob: await res.blob() };
  }
  throw new Error(`${base}.csv`);
}

async function loadDemo() {
  setBusy(true, t("status.busy"));
  try {
    const pairs = [
      ["source", "source_list"],
      ["reference", "reference_list"],
    ];
    for (const [role, base] of pairs) {
      const { name, blob } = await fetchSample(base);
      const file = new File([blob], name, { type: "text/csv" });
      await loadFile(role, file);
    }
    await runCompare();
  } catch (e) {
    toast(t("toast.loadFail", { msg: e.message }), "err");
  } finally {
    setBusy(false);
  }
}

/* ─────────────── 国际化应用 ─────────────── */
function applyI18n() {
  document.documentElement.lang = S.lang === "zh" ? "zh-CN" : "en";
  $$("[data-i18n]").forEach((el) => {
    const key = el.dataset.i18n;
    const val = t(key);
    if (val !== key) el.textContent = val;
  });
  $$("[data-i18n-title]").forEach((el) => {
    const val = t(el.dataset.i18nTitle);
    if (val !== el.dataset.i18nTitle) el.title = val;
  });
  $$("[data-i18n-aria]").forEach((el) => {
    const val = t(el.dataset.i18nAria);
    if (val !== el.dataset.i18nAria) el.setAttribute("aria-label", val);
  });
  $$("#lang-seg button").forEach((b) => b.classList.toggle("active", b.dataset.lang === S.lang));
  const gs = $("#grid-source");
  const gr = $("#grid-reference");
  if (gs) gs.setAttribute("aria-label", t("card.source"));
  if (gr) gr.setAttribute("aria-label", t("card.reference"));
  applyTheme(currentTheme(), false);
  // 动态部分
  if (S.state) {
    applyState(S.state, { rebuild: false });
    S.grid.source.bind(S.state.source, S.state.column);
    S.grid.reference.bind(S.state.reference, S.state.column);
    if (S.state.last_stats) renderCompareNarration(S.state.last_stats);
    else updateNarrationIdle();
  } else {
    renderLogs();
  }
  statusMsg(t("status.ready"), "");
}

/* ─────────────── 启动 ─────────────── */
async function boot() {
  S.grid.source = new Grid($("#grid-source"), "source");
  S.grid.reference = new Grid($("#grid-reference"), "reference");
  applyTheme(currentTheme(), false);
  bindEvents();
  applyI18n();
  try {
    const d = await (await apiFetch("/api/state")).json();
    if (d.ok) {
      applyState(d.state);
      $("#app-version").textContent = "v" + (d.state.version || "–");
    }
  } catch (e) {
    /* 首次无状态 */
  }
  // 刷新页面 / 新开标签页时，若会话里已有比对结果，应恢复比对解读；
  // 否则会退回"请点击比对差异"，与右侧明细区已显示的结果自相矛盾。
  if (S.state?.last_stats) renderCompareNarration(S.state.last_stats);
  else updateNarrationIdle();
}

document.addEventListener("DOMContentLoaded", boot);
