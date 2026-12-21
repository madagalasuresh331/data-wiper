/* Data Wiper - front end */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const state = {
    config: null,
    hasData: false,
    columns: null,       // {all, numeric, categorical, date}
    dataPage: 1,
    page: "upload",
  };

  // ------------------------------------------------------------------ helpers
  async function api(url, options = {}) {
    const res = await fetch(url, options);
    let body = {};
    try { body = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok && !body.warning && !body.info) {
      throw new Error(body.error || `Request failed (${res.status})`);
    }
    return body;
  }
  const postJSON = (url, data) => api(url, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  });

  function esc(value) {
    return String(value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function fmt(v) {
    if (v === null || v === undefined) return null;
    if (typeof v === "number") {
      if (Number.isInteger(v)) return v.toLocaleString("en-IN");
      return Number(v.toFixed(4)).toLocaleString("en-IN", { maximumFractionDigits: 4 });
    }
    return String(v);
  }

  function alertBox(container, kind, text) {
    container.innerHTML = text ? `<div class="alert ${kind}">${text}</div>` : "";
  }

  function metric(label, value) {
    return `<div class="metric"><div class="metric-label">${esc(label)}</div><div class="metric-value">${esc(fmt(value))}</div></div>`;
  }

  function renderTable(container, payload, { indexFirst = false } = {}) {
    if (!payload || !payload.columns) { container.innerHTML = ""; return; }
    const head = payload.columns.map(c => `<th>${esc(c)}</th>`).join("");
    const body = payload.rows.map(row => "<tr>" + row.map((v, i) => {
      if (indexFirst && i === 0) return `<td class="idx">${esc(v)}</td>`;
      if (v === null || v === undefined) return `<td class="null">None</td>`;
      const cls = typeof v === "number" ? ' class="num"' : "";
      return `<td${cls}>${esc(fmt(v))}</td>`;
    }).join("") + "</tr>").join("");
    container.innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
  }

  function optionList(values, selected) {
    return values.map(v => `<option value="${esc(v)}"${v === selected ? " selected" : ""}>${esc(v)}</option>`).join("");
  }

  // ------------------------------------------------------------------ plotly theme
  const PALETTE = ["#4f9bff", "#22d3ee", "#a78bfa", "#f97316", "#10b981", "#f43f5e", "#eab308", "#ec4899", "#84cc16", "#94a3b8"];

  function themeLayout(extra = {}) {
    const dark = document.documentElement.dataset.theme !== "light";
    const text = dark ? "#eaf1ff" : "#0b1a4d";
    const grid = dark ? "rgba(160,195,255,0.18)" : "#d5e0fb";
    const base = {
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      font: { color: text, family: "Inter, Segoe UI, system-ui, sans-serif", size: 13 },
      title: { font: { size: 17 }, x: 0.01, xanchor: "left" },
      margin: { l: 60, r: 24, t: 56, b: 70 },
      colorway: PALETTE,
      xaxis: { gridcolor: grid, zerolinecolor: grid, automargin: true },
      yaxis: { gridcolor: grid, zerolinecolor: grid, automargin: true },
      legend: { bgcolor: "rgba(0,0,0,0)" },
      hoverlabel: { font: { family: "Inter, Segoe UI, sans-serif" } },
    };
    return deepMerge(base, extra);
  }
  function deepMerge(a, b) {
    const out = { ...a };
    for (const [k, v] of Object.entries(b)) {
      out[k] = v && typeof v === "object" && !Array.isArray(v) && a[k] && typeof a[k] === "object" ? deepMerge(a[k], v) : v;
    }
    return out;
  }
  const PLOT_CONFIG = { responsive: true, displaylogo: false };

  function plot(el, traces, layout) {
    el.hidden = false;
    el._dwLayout = layout;               // remember for theme changes
    Plotly.react(el, traces, themeLayout(layout), PLOT_CONFIG);
  }

  function rethemePlots() {
    $$(".js-plotly-plot").forEach(el => {
      if (el._dwLayout) Plotly.relayout(el, themeLayout(el._dwLayout));
    });
  }

  // ------------------------------------------------------------------ theme toggle
  const themeToggle = $("#themeToggle");
  themeToggle.checked = document.documentElement.dataset.theme !== "light";
  themeToggle.addEventListener("change", () => {
    const theme = themeToggle.checked ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("dw-theme", theme); } catch (e) { /* private mode */ }
    rethemePlots();
  });

  // ------------------------------------------------------------------ navigation
  $$(".nav-item").forEach(btn => btn.addEventListener("click", () => showPage(btn.dataset.page)));

  async function showPage(page) {
    state.page = page;
    $$(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.page === page));
    $$(".page").forEach(p => { p.hidden = true; });
    const needsData = page !== "upload";
    if (needsData && !state.hasData) {
      $("#noData").hidden = false;
      return;
    }
    $("#noData").hidden = true;
    $(`#page-${page}`).hidden = false;
    try {
      if (page === "dataview") await loadDataView();
      if (page === "pivot") await loadPivots();
      if (page === "graphs") await loadGraphs();
      if (page === "report") await loadReport();
      if (page === "ai") await loadAiHistory();
    } catch (err) {
      alertBox($(`#page-${page}`).querySelector(".page-error") || insertError(page), "error", esc(err.message));
    }
  }
  function insertError(page) {
    const div = document.createElement("div");
    div.className = "page-error";
    $(`#page-${page}`).prepend(div);
    return div;
  }

  async function getColumns(force = false) {
    if (!state.columns || force) state.columns = await api("/api/columns");
    return state.columns;
  }

  function setFileChip(name) {
    const chip = $("#fileChip");
    if (!name) { chip.hidden = true; return; }
    chip.hidden = false;
    chip.innerHTML = `<strong>Current dataset</strong>${esc(name)}`;
  }

  // ------------------------------------------------------------------ UPLOAD
  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");
  fileInput.addEventListener("change", () => { if (fileInput.files[0]) uploadFile(fileInput.files[0]); });
  ["dragenter", "dragover"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.add("drag"); }));
  ["dragleave", "drop"].forEach(ev => dropzone.addEventListener(ev, e => { e.preventDefault(); dropzone.classList.remove("drag"); }));
  dropzone.addEventListener("drop", e => { const f = e.dataTransfer.files[0]; if (f) uploadFile(f); });

  async function uploadFile(file) {
    const status = $("#uploadStatus");
    if (!/\.(csv|xlsx)$/i.test(file.name)) {
      alertBox(status, "error", "Only .csv and .xlsx files are supported.");
      return;
    }
    alertBox(status, "info", `<span class="spinner"></span>Uploading and cleaning <b>${esc(file.name)}</b>…`);
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await api("/api/upload", { method: "POST", body: form });
      state.hasData = true;
      state.columns = null;
      state.dataPage = 1;
      setFileChip(res.filename);
      alertBox(status, "success", esc(res.message));
      const m = res.metrics;
      $("#uploadMetrics").innerHTML =
        metric("Rows", m.rows) + metric("Columns", m.columns) +
        metric("Duplicates Before", m.duplicates_before) + metric("Duplicates After", m.duplicates_after);
      renderTable($("#originalPreview"), res.original_preview);
      renderTable($("#cleanedPreview"), res.cleaned_preview);
      $("#uploadResult").hidden = false;
      // reset pages that depend on the dataset
      $("#pivotList").innerHTML = "";
      $("#graphList").innerHTML = "";
      $("#aiResponseBlock").hidden = true;
      $("#aiHistory").innerHTML = '<p class="small-note">No questions yet.</p>';
    } catch (err) {
      alertBox(status, "error", esc(err.message));
    } finally {
      fileInput.value = "";
    }
  }

  // ------------------------------------------------------------------ DATA VIEW
  $$(".tab").forEach(tab => tab.addEventListener("click", () => {
    $$(".tab").forEach(t => t.classList.toggle("active", t === tab));
    $$(".tab-panel").forEach(p => { p.hidden = p.id !== `tab-${tab.dataset.tab}`; });
    if (tab.dataset.tab === "correlation") {
      const el = $("#corrPlot");
      if (el.classList.contains("js-plotly-plot")) Plotly.Plots.resize(el);
    }
  }));

  async function loadDataPage(page) {
    const res = await api(`/api/data?page=${page}&size=50`);
    state.dataPage = res.page;
    renderTable($("#cleanedTable"), res.table);
    $("#pageInfo").textContent = `Page ${res.page} of ${res.pages} · ${res.total.toLocaleString("en-IN")} rows`;
    $("#prevPage").disabled = res.page <= 1;
    $("#nextPage").disabled = res.page >= res.pages;
  }
  $("#prevPage").addEventListener("click", () => loadDataPage(state.dataPage - 1));
  $("#nextPage").addEventListener("click", () => loadDataPage(state.dataPage + 1));

  const ROLE_CLASS = { "ID": "role-id", "Dimension": "role-dim", "Measure": "role-measure", "Measure (few values)": "role-measure",
                       "Date": "role-date", "Free text": "role-text", "High-cardinality text": "role-text" };

  function renderStructure(st) {
    const s = st.summary;
    $("#structMetrics").innerHTML = metric("Rows", s.rows) + metric("Columns", s.columns) +
      metric("Measures", s.measures.length) + metric("Dimensions", s.dimensions.length);
    const list = arr => arr.length ? arr.map(c => `<span class="pill">${esc(c)}</span>`).join("") : '<span class="small-note">none</span>';
    $("#structSummary").innerHTML = `
      <div class="struct-grid">
        <div><div class="struct-k">What one row is</div><div class="struct-v">${esc(s.grain)}</div></div>
        <div><div class="struct-k">Date range</div><div class="struct-v">${esc(s.date_range || "No date column")}</div></div>
        <div><div class="struct-k">IDs</div><div>${list(s.ids)}</div></div>
        <div><div class="struct-k">Dimensions (group by these)</div><div>${list(s.dimensions)}</div></div>
        <div><div class="struct-k">Measures (add up / average these)</div><div>${list(s.measures)}</div></div>
        <div><div class="struct-k">Dates</div><div>${list(s.dates)}</div></div>
      </div>
      <p class="small-note">Before cleaning: ${fmt(s.rows_original)} rows × ${fmt(s.columns_original)} columns · In memory: ${fmt(s.memory_kb)} KB</p>`;
    const head = ["Column", "Type", "Role", "Unique", "Nulls before", "Nulls after", "Range / top value", "Examples", "Type change"];
    const body = st.columns.map(c => `<tr>
      <td><strong>${esc(c.column)}</strong></td><td>${esc(c.type)}</td>
      <td><span class="role ${ROLE_CLASS[c.role] || ""}">${esc(c.role)}</span></td>
      <td class="num">${fmt(c.unique)}</td><td class="num">${c.nulls_before === null ? "" : fmt(c.nulls_before)}</td>
      <td class="num">${fmt(c.nulls_after)}</td><td>${esc(c.range || "")}</td><td>${esc(c.examples || "")}</td>
      <td>${c.original_dtype !== c.cleaned_dtype ? esc(`${c.original_dtype} → ${c.cleaned_dtype}`) : '<span class="small-note">—</span>'}</td></tr>`).join("");
    $("#structTable").innerHTML = `<table><thead><tr>${head.map(h => `<th>${h}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
    const lg = st.cleaning;
    const items = [`Duplicate rows removed: <strong>${fmt(lg.duplicate_rows_removed)}</strong> (${fmt(lg.rows_before)} → ${fmt(lg.rows_after)} rows)`];
    items.push(lg.columns_dropped_all_empty.length ? `Empty columns dropped: <strong>${lg.columns_dropped_all_empty.map(esc).join(", ")}</strong>` : "No columns were dropped");
    const tc = Object.entries(lg.type_changes);
    items.push(tc.length ? `Type conversions: ${tc.map(([k, v]) => `<strong>${esc(k)}</strong> (${esc(v)})`).join(", ")}` : "No type conversions");
    const nf = Object.entries(lg.nulls_filled);
    items.push(nf.length ? `Missing values filled: ${nf.map(([k, v]) => `<strong>${esc(k)}</strong> ${fmt(v)}`).join(", ")}` : "No missing values to fill");
    $("#structCleaning").innerHTML = `<ul class="report-list">${items.map(i => `<li>${i}</li>`).join("")}</ul>`;
  }

  async function loadDataView() {
    const [ov, st] = await Promise.all([api("/api/overview"), api("/api/structure"), loadDataPage(state.dataPage)]);
    renderStructure(st);
    $("#infoText").textContent = ov.info;
    const t = ov.types;
    const box = (title, cols) => `<div class="type-box"><h4>${title} (${cols.length})</h4>${cols.length ? cols.map(c => `<span class="pill">${esc(c)}</span>`).join("") : '<span class="small-note">none</span>'}</div>`;
    $("#typeGrid").innerHTML = box("Numeric Columns", t.numeric) + box("Categorical Columns", t.categorical) + box("Date Columns", t.date);

    if (ov.describe_numeric) renderTable($("#describeNum"), ov.describe_numeric, { indexFirst: true });
    else $("#describeNum").innerHTML = '<div class="alert info">No numeric columns.</div>';
    $("#describeCatBlock").hidden = !ov.describe_categorical;
    if (ov.describe_categorical) renderTable($("#describeCat"), ov.describe_categorical, { indexFirst: true });

    if (ov.correlation) {
      $("#corrBlock").hidden = false; $("#corrInfo").hidden = true;
      renderTable($("#corrTable"), ov.correlation.table, { indexFirst: true });
      const c = ov.correlation;
      plot($("#corrPlot"), [{
        type: "heatmap", z: c.matrix, x: c.labels, y: c.labels, zmin: -1, zmax: 1,
        colorscale: "RdBu", reversescale: true, text: c.matrix.map(r => r.map(v => v === null ? "" : v.toFixed(2))),
        texttemplate: "%{text}", hovertemplate: "%{y} × %{x}: %{z:.3f}<extra></extra>",
      }], { title: { text: "Correlation Heatmap" }, yaxis: { autorange: "reversed" }, height: 460 });
    } else {
      $("#corrBlock").hidden = true; $("#corrInfo").hidden = false;
    }
    renderTable($("#nullsBefore"), ov.nulls_before);
    renderTable($("#nullsAfter"), ov.nulls_after);
    $("#dupMetrics").innerHTML = metric("Duplicates Before", ov.duplicates_before) + metric("Duplicates After", ov.duplicates_after);
  }

  // ------------------------------------------------------------------ PIVOT CHARTS
  $("#pivotCount").addEventListener("change", () => loadPivots());

  async function loadPivots() {
    const cols = await getColumns();
    const warn = $("#pivotWarn");
    const rowsOpts = cols.categorical.concat(cols.date);
    if (!cols.numeric.length) { warn.hidden = false; warn.textContent = "No numeric columns found for pivot charts."; $("#pivotList").innerHTML = ""; return; }
    if (!rowsOpts.length) { warn.hidden = false; warn.textContent = "No categorical/date columns found for pivot charts."; $("#pivotList").innerHTML = ""; return; }
    warn.hidden = true;

    const n = clampCount($("#pivotCount"));
    const list = $("#pivotList");
    while (list.children.length > n) list.lastElementChild.remove();
    for (let i = list.children.length; i < n; i++) {
      const block = document.createElement("div");
      block.className = "block";
      block.innerHTML = `
        <h3>Pivot Chart ${i + 1}</h3>
        <div class="grid-3">
          <label class="field">Rows for Pivot ${i + 1}<select data-k="row">${optionList(rowsOpts, cols.suggested_group)}</select></label>
          <label class="field">Values for Pivot ${i + 1}<select data-k="value">${optionList(cols.numeric, cols.suggested_value)}</select></label>
          <label class="field">Aggregation for Pivot ${i + 1}<select data-k="agg">${optionList(["sum", "mean", "count", "max", "min"])}</select></label>
        </div>
        <label class="field narrow">Chart Type for Pivot ${i + 1}<select data-k="chart">${optionList(["Bar", "Line", "Pie"])}</select></label>
        <div class="msg"></div>
        <div class="table-wrap"></div>
        <div class="plot card"></div>`;
      list.appendChild(block);
      $$("select", block).forEach(s => s.addEventListener("change", () => drawPivot(block)));
      drawPivot(block);
    }
  }

  function clampCount(input) {
    let n = parseInt(input.value, 10);
    if (!Number.isFinite(n)) n = 1;
    n = Math.min(5, Math.max(1, n));
    input.value = n;
    return n;
  }

  async function drawPivot(block) {
    const get = k => $(`select[data-k="${k}"]`, block).value;
    const msg = $(".msg", block);
    try {
      const res = await postJSON("/api/pivot", { row: get("row"), value: get("value"), agg: get("agg") });
      msg.innerHTML = "";
      renderTable($(".table-wrap", block), res.table);
      const chart = get("chart");
      const el = $(".plot", block);
      if (chart === "Bar") {
        plot(el, [{ type: "bar", x: res.x, y: res.y, text: res.y.map(v => fmt(v)), textposition: "auto", marker: { color: PALETTE[0] } }],
          { title: { text: res.title }, xaxis: { title: { text: get("row") }, type: "category" }, yaxis: { title: { text: get("value") } } });
      } else if (chart === "Line") {
        plot(el, [{ type: "scatter", mode: "lines+markers", x: res.x, y: res.y, line: { color: PALETTE[0], width: 2.5 } }],
          { title: { text: res.title }, xaxis: { title: { text: get("row") } }, yaxis: { title: { text: get("value") } } });
      } else {
        plot(el, [{ type: "pie", labels: res.x, values: res.y, textinfo: "percent", hole: 0 }],
          { title: { text: res.pie_title } });
      }
    } catch (err) {
      alertBox(msg, "error", esc(err.message));
    }
  }

  // ------------------------------------------------------------------ GRAPHS
  $("#graphCount").addEventListener("change", () => loadGraphs());

  async function loadGraphs() {
    const cols = await getColumns();
    const n = clampCount($("#graphCount"));
    const list = $("#graphList");
    while (list.children.length > n) list.lastElementChild.remove();
    for (let i = list.children.length; i < n; i++) {
      const block = document.createElement("div");
      block.className = "block";
      block.innerHTML = `
        <h3>Chart ${i + 1}</h3>
        <label class="field narrow">Select Chart Type ${i + 1}<select data-k="type">${optionList(["Bar", "Line", "Pie", "Scatter", "Histogram", "Box"])}</select></label>
        <div class="grid-2">
          <label class="field">X Column ${i + 1}<select data-k="x">${optionList(cols.all, cols.suggested_group)}</select></label>
          <label class="field">Y Column ${i + 1}<select data-k="y">${optionList(["None"].concat(cols.numeric))}</select></label>
        </div>
        <label class="field narrow">Color Column ${i + 1}<select data-k="color">${optionList(["None"].concat(cols.categorical))}</select></label>
        <div class="msg"></div>
        <div class="plot card" hidden></div>`;
      list.appendChild(block);
      $$("select", block).forEach(s => s.addEventListener("change", () => drawGraph(block)));
      drawGraph(block);
    }
  }

  function groupBy(color, ...arrays) {
    const groups = new Map();
    color.forEach((c, i) => {
      if (!groups.has(c)) groups.set(c, arrays.map(() => []));
      const g = groups.get(c);
      arrays.forEach((arr, j) => g[j].push(arr[i]));
    });
    return groups;
  }

  async function drawGraph(block) {
    const get = k => $(`select[data-k="${k}"]`, block).value;
    const msg = $(".msg", block);
    const el = $(".plot", block);
    const type = get("type"), x = get("x"), y = get("y"), color = get("color");
    try {
      const res = await postJSON("/api/chart", { type, x, y, color });
      if (res.info || res.warning) {
        alertBox(msg, res.info ? "info" : "warning", esc(res.info || res.warning));
        if (el.classList.contains("js-plotly-plot")) Plotly.purge(el);
        el.hidden = true;
        return;
      }
      msg.innerHTML = res.sampled ? `<div class="alert info">Showing a random sample of ${res.rows.toLocaleString("en-IN")} rows.</div>` : "";
      const axes = { xaxis: { title: { text: x } }, yaxis: { title: { text: y === "None" ? "count" : y } } };
      let traces;
      let layout = { title: { text: res.title }, ...axes };

      if (type === "Bar") {
        traces = [{ type: "bar", x: res.x, y: res.y, text: res.y.map(v => fmt(v)), textposition: "auto", marker: { color: PALETTE[0] } }];
        layout.xaxis.type = "category";
      } else if (type === "Line") {
        traces = [{ type: "scatter", mode: "lines+markers", x: res.x, y: res.y, line: { color: PALETTE[0], width: 2.5 } }];
      } else if (type === "Pie") {
        traces = [{ type: "pie", labels: res.x, values: res.y, textinfo: "percent" }];
        layout = { title: { text: res.title } };
      } else if (type === "Scatter") {
        traces = res.color
          ? [...groupBy(res.color, res.x, res.y)].map(([name, [gx, gy]]) => ({ type: "scattergl", mode: "markers", name, x: gx, y: gy, marker: { size: 7, opacity: 0.8 } }))
          : [{ type: "scattergl", mode: "markers", x: res.x, y: res.y, marker: { size: 7, opacity: 0.8, color: PALETTE[0] } }];
      } else if (type === "Histogram") {
        traces = res.color
          ? [...groupBy(res.color, res.x)].map(([name, [gx]]) => ({ type: "histogram", name, x: gx }))
          : [{ type: "histogram", x: res.x, marker: { color: PALETTE[0] } }];
        layout.barmode = "stack";
        layout.yaxis.title.text = "count";
      } else if (type === "Box") {
        traces = res.color
          ? [...groupBy(res.color, res.x, res.y)].map(([name, [gx, gy]]) => ({ type: "box", name, x: gx, y: gy }))
          : [{ type: "box", x: res.x, y: res.y, marker: { color: PALETTE[0] } }];
        if (res.color) layout.boxmode = "group";
      }
      if (res.color) layout.legend = { title: { text: color } };
      plot(el, traces, layout);
    } catch (err) {
      alertBox(msg, "error", esc(err.message));
    }
  }

  // ------------------------------------------------------------------ REPORT
  async function loadReport() {
    const res = await api("/api/report");
    $("#whatHappened").innerHTML = res.what_happened.map(l => `<li>${esc(l)}</li>`).join("");
    $("#futureAction").innerHTML = res.future_action.map(l => `<li>${esc(l)}</li>`).join("");
  }

  // ------------------------------------------------------------------ AI HELPER
  function renderMarkdown(src) {
    // Small, safe markdown renderer: escape first, then add a few formats
    const lines = esc(src).split(/\r?\n/);
    const out = [];
    let list = null;
    const inline = s => s
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
    let table = null;
    const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
    const closeTable = () => {
      if (!table) return;
      const cells = r => r.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map(c => inline(c.trim()));
      const [head, ...rest] = table.filter(r => !/^\s*\|?\s*:?-{2,}/.test(r));
      out.push(`<div class="table-wrap"><table><thead><tr>${cells(head).map(c => `<th>${c}</th>`).join("")}</tr></thead><tbody>` +
        rest.map(r => `<tr>${cells(r).map(c => `<td>${c}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>");
      table = null;
    };
    for (const raw of lines) {
      const line = raw.trimEnd();
      let m;
      if (/^\s*\|.*\|\s*$/.test(line)) { closeList(); (table = table || []).push(line); continue; }
      closeTable();
      if ((m = line.match(/^\s*#{1,6}\s+(.*)$/))) { closeList(); out.push(`<h3>${inline(m[1])}</h3>`); }
      else if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) { if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); }
      else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) { if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); }
      else if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { closeList(); out.push("<hr>"); }
      else if (!line.trim()) { closeList(); }
      else { closeList(); out.push(`<p>${inline(line)}</p>`); }
    }
    closeList(); closeTable();
    return out.join("");
  }

  function renderHistory(history) {
    const box = $("#aiHistory");
    if (!history.length) { box.innerHTML = '<p class="small-note">No questions yet.</p>'; return; }
    box.innerHTML = history.slice().reverse().map(item => `
      <div class="history-item">
        <div class="history-q">Question: ${esc(item.question)}</div>
        <div class="history-meta">${esc(item.provider || "")}</div>
        <div class="md">${renderMarkdown(item.answer)}</div>
      </div>`).join("");
  }

  async function loadAiHistory() {
    const res = await api("/api/ai/history");
    renderHistory(res.history);
  }

  $("#askBtn").addEventListener("click", () => askAi());
  $$(".chip-btn").forEach(b => b.addEventListener("click", () => {
    $("#aiQuestion").value = b.dataset.q;
    askAi(b.textContent.trim());
  }));
  $("#aiQuestion").addEventListener("keydown", e => { if (e.key === "Enter") askAi(); });

  async function loadModels(refresh = false) {
    const provider = $('input[name="provider"]:checked').value;
    const sel = $("#modelSelect"), note = $("#modelNote");
    sel.innerHTML = "<option>Loading…</option>"; sel.disabled = true; note.textContent = "";
    try {
      const res = await api(`/api/models?provider=${encodeURIComponent(provider)}${refresh ? "&refresh=1" : ""}`);
      const saved = (() => { try { return localStorage.getItem(`dw-model-${provider}`); } catch (e) { return null; } })();
      const pick = res.models.includes(saved) ? saved : res.default;
      sel.innerHTML = res.models.map(m => `<option value="${esc(m)}"${m === pick ? " selected" : ""}>${esc(m)}</option>`).join("");
      note.textContent = res.error ? res.error : `${res.models.length} model${res.models.length === 1 ? "" : "s"} available for ${provider}`;
      note.classList.toggle("warn-text", !!res.error);
    } catch (err) {
      note.textContent = err.message;
    } finally { sel.disabled = false; }
  }
  $$('input[name="provider"]').forEach(r => r.addEventListener("change", () => loadModels()));
  $("#refreshModels").addEventListener("click", () => loadModels(true));
  $("#modelSelect").addEventListener("change", e => {
    const provider = $('input[name="provider"]:checked').value;
    try { localStorage.setItem(`dw-model-${provider}`, e.target.value); } catch (er) { /* ignore */ }
  });

  async function askAi(label) {
    const question = $("#aiQuestion").value.trim();
    const status = $("#aiStatus");
    if (!question) { alertBox(status, "warning", "Enter your question"); return; }
    const provider = $('input[name="provider"]:checked').value;
    const btn = $("#askBtn");
    btn.disabled = true;
    $$(".chip-btn").forEach(b => { b.disabled = true; });
    alertBox(status, "info", `<span class="spinner"></span>${esc(provider)} (${esc($("#modelSelect").value)}) is analysing the whole dataset… this can take up to a minute.`);
    try {
      const model = $("#modelSelect").value;
      const res = await postJSON("/api/ai", { question, provider, model });
      if (res.warning) { alertBox(status, "warning", esc(res.warning)); return; }
      status.innerHTML = "";
      $("#aiResponse").innerHTML = renderMarkdown(res.answer);
      $("#aiResponseBlock").hidden = false;
      renderHistory(res.history);
    } catch (err) {
      alertBox(status, "error", esc(err.message));
    } finally {
      btn.disabled = false;
      $$(".chip-btn").forEach(b => { b.disabled = false; });
    }
  }

  // ------------------------------------------------------------------ start
  (async function init() {
    try {
      state.config = await api("/api/config");
      $("#openaiLabel").textContent = `OpenAI (${state.config.openai_model})`;
      $("#anthropicLabel").textContent = `Anthropic (${state.config.anthropic_model})`;
      $("#grokLabel").textContent = "Grok (xAI)";
      $("#openaiLabel").textContent = "OpenAI";
      $("#anthropicLabel").textContent = "Anthropic";
      loadModels();
      state.hasData = state.config.has_data;
      setFileChip(state.config.filename);
    } catch (err) {
      alertBox($("#uploadStatus"), "error", "Could not reach the Data Wiper server.");
    }
  })();
})();
