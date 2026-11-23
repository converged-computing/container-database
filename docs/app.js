/* Container Manifest Database — static dashboard.
   No dependencies; renders SVG charts from docs/data/containers.json. */
(function () {
  "use strict";

  var GH_BASE = "https://github.com/converged-computing/container-database/blob/main/manifests/";
  var FABRIC_NAMES = [[1, "EFA"], [2, "libfabric"], [4, "verbs"]];

  // ---------- theme toggle ----------
  document.getElementById("theme-toggle").addEventListener("click", function () {
    var root = document.documentElement;
    var dark = root.dataset.theme === "dark" ||
      (!root.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem("cdb-theme", root.dataset.theme); } catch (e) {}
    render();
  });

  // ---------- state ----------
  var DATA = null;        // decoded dataset
  var ROWS = [];          // expanded row objects
  var filtered = [];
  var page = 0;
  var PAGE_SIZE = 50;
  var viewModes = {};     // cardId -> "chart" | "table"

  var els = {
    search: document.getElementById("f-search"),
    source: document.getElementById("f-source"),
    accel: document.getElementById("f-accel"),
    mpi: document.getElementById("f-mpi"),
    os: document.getElementById("f-os"),
    clear: document.getElementById("f-clear"),
    count: document.getElementById("f-count"),
    tooltip: document.getElementById("tooltip")
  };

  function fmt(n) {
    if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1) + "M";
    if (n >= 1e4) return (n / 1e3).toFixed(n >= 1e5 ? 0 : 1) + "K";
    return n.toLocaleString("en-US");
  }
  function pct(part, whole) {
    if (!whole) return "";
    var p = (100 * part) / whole;
    return (p >= 10 ? Math.round(p) : p >= 1 ? p.toFixed(1) : p.toFixed(2)) + "%";
  }
  function cssVar(name) {
    return getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(name).trim();
  }

  // ---------- load ----------
  fetch("data/containers.json")
    .then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    })
    .then(init)
    .catch(function (err) {
      document.getElementById("loading").textContent =
        "Failed to load data/containers.json (" + err.message + "). " +
        "Generate it with: python3 scripts/build_site_data.py";
    });

  function init(data) {
    DATA = data;
    ROWS = data.rows.map(function (r) {
      var path = r[0], ref = r[1];
      var seg = path.split("/");
      var ns = seg.length > 1 ? seg[0] + "/" + seg[1] : seg[0];
      var apps = r[7].map(function (i) { return data.apps[i]; });
      return {
        path: path,
        ref: ref,
        ns: ns,
        os: data.os[r[2]],
        nart: r[3],
        accel: data.accel[r[4]],
        mpi: data.mpi[r[5]],
        fabric: r[6],
        appIdx: r[7],
        apps: apps,
        libc: data.libc[r[8]],
        compiler: data.compiler[r[9]],
        key: (ref + " " + apps.join(" ")).toLowerCase()
      };
    });

    document.getElementById("generated").textContent =
      " Last generated " + data.generated + ".";

    renderCoverage(data.coverage);
    populateFilters();
    document.getElementById("loading").hidden = true;
    document.getElementById("main").hidden = false;
    applyFilters();

    var debounce;
    els.search.addEventListener("input", function () {
      clearTimeout(debounce);
      debounce = setTimeout(applyFilters, 150);
    });
    [els.source, els.accel, els.mpi, els.os].forEach(function (el) {
      el.addEventListener("change", applyFilters);
    });
    els.clear.addEventListener("click", function () {
      els.search.value = "";
      [els.source, els.accel, els.mpi, els.os].forEach(function (el) { el.value = ""; });
      applyFilters();
    });
    document.getElementById("t-prev").addEventListener("click", function () {
      if (page > 0) { page--; renderTable(); }
    });
    document.getElementById("t-next").addEventListener("click", function () {
      if ((page + 1) * PAGE_SIZE < filtered.length) { page++; renderTable(); }
    });

    var resizeT;
    window.addEventListener("resize", function () {
      clearTimeout(resizeT);
      resizeT = setTimeout(renderCharts, 150);
    });
  }

  function populateFilters() {
    function fill(el, values) {
      values.forEach(function (v) {
        var o = document.createElement("option");
        o.value = v[0];
        o.textContent = v[1];
        el.appendChild(o);
      });
    }
    var byNs = countBy(ROWS, function (r) { return r.ns; });
    fill(els.source, byNs.map(function (d) { return [d[0], d[0] + " (" + fmt(d[1]) + ")"]; }));
    fill(els.accel, [["cuda", "CUDA"], ["rocm", "ROCm"], ["mixed", "Mixed GPU"], ["any-gpu", "Any GPU"], ["none", "No GPU"]]);
    fill(els.mpi, [["openmpi", "Open MPI"], ["mpich", "MPICH"], ["mixed", "Mixed MPI"], ["any-mpi", "Any MPI"], ["none", "No MPI"]]);
    var byOs = countBy(ROWS, function (r) { return r.os; });
    fill(els.os, byOs.map(function (d) { return [d[0], d[0] + " (" + fmt(d[1]) + ")"]; }));
  }

  // ---------- catalog coverage (whole catalog; not scoped by filters) ----------
  function renderCoverage(cov) {
    if (!cov || !cov.catalog) return;
    var card = document.getElementById("coverage");
    card.hidden = false;
    card.innerHTML = "";

    var head = document.createElement("div");
    head.className = "coverage-head";
    var h = document.createElement("h2");
    h.textContent = "Catalog coverage";
    head.appendChild(h);
    var sub = document.createElement("span");
    sub.className = "muted";
    sub.textContent = fmt(cov.ok) + " of " + fmt(cov.catalog) +
      " catalog references profiled";
    head.appendChild(sub);
    card.appendChild(head);

    var parts = [
      { name: "Profiled", n: cov.ok, bg: "var(--series-1)", ink: "#ffffff" },
      { name: "Skipped", n: cov.skipped, bg: "var(--baseline)", ink: "var(--text-primary)" },
      { name: "Failed", n: cov.failed, bg: "#d03b3b", ink: "#ffffff" },
      { name: "Pending", n: cov.pending, bg: "var(--grid)", ink: "var(--text-primary)" }
    ].filter(function (p) { return p.n > 0; });

    var bar = document.createElement("div");
    bar.className = "seg-bar";
    bar.setAttribute("role", "img");
    bar.setAttribute("aria-label", "Catalog coverage: " + parts.map(function (p) {
      return p.name + " " + p.n.toLocaleString("en-US");
    }).join(", "));
    parts.forEach(function (p) {
      var share = (100 * p.n) / cov.catalog;
      var block = document.createElement("div");
      block.className = "seg-block";
      block.style.flex = String(p.n) + " 0 0";
      block.style.background = p.bg;
      block.tabIndex = 0;
      if (share >= 12) { // label only where it comfortably fits
        var lab = document.createElement("span");
        lab.className = "seg-label";
        lab.style.color = p.ink;
        lab.textContent = pct(p.n, cov.catalog);
        block.appendChild(lab);
      }
      function tip(evt) {
        var rows = [
          { value: p.n.toLocaleString("en-US"), label: p.name.toLowerCase() + " · " + pct(p.n, cov.catalog) + " of catalog" }
        ];
        if (p.name === "Skipped" && cov.skip_reasons) {
          cov.skip_reasons.slice(0, 4).forEach(function (r) {
            rows.push({ value: r[1].toLocaleString("en-US"), label: r[0] });
          });
        }
        showTip(evt, tipContent(rows));
      }
      block.addEventListener("pointermove", tip);
      block.addEventListener("focus", function () {
        var r = block.getBoundingClientRect();
        tip({ clientX: r.left + r.width / 2, clientY: r.bottom });
      });
      block.addEventListener("pointerleave", hideTip);
      block.addEventListener("blur", hideTip);
      bar.appendChild(block);
    });
    card.appendChild(bar);

    var legend = document.createElement("div");
    legend.className = "legend";
    parts.forEach(function (p) {
      var item = document.createElement("span");
      var sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = p.bg;
      item.appendChild(sw);
      item.appendChild(document.createTextNode(p.name + " · " + p.n.toLocaleString("en-US")));
      legend.appendChild(item);
    });
    card.appendChild(legend);
  }

  // ---------- filtering ----------
  function applyFilters() {
    var q = els.search.value.trim().toLowerCase();
    var ns = els.source.value, accel = els.accel.value,
        mpi = els.mpi.value, os = els.os.value;
    filtered = ROWS.filter(function (r) {
      if (ns && r.ns !== ns) return false;
      if (accel) {
        if (accel === "any-gpu") { if (r.accel === "none") return false; }
        else if (r.accel !== accel) return false;
      }
      if (mpi) {
        if (mpi === "any-mpi") { if (r.mpi === "none") return false; }
        else if (r.mpi !== mpi) return false;
      }
      if (os && r.os !== os) return false;
      if (q && r.key.indexOf(q) === -1) return false;
      return true;
    });
    var active = q || ns || accel || mpi || os;
    els.clear.hidden = !active;
    els.count.textContent = active
      ? fmt(filtered.length) + " of " + fmt(ROWS.length) + " images"
      : "";
    page = 0;
    render();
  }

  function render() {
    if (!DATA) return;
    renderKPIs();
    renderCharts();
    renderTable();
  }

  // ---------- aggregation helpers ----------
  function countBy(rows, keyFn) {
    var m = new Map();
    rows.forEach(function (r) {
      var k = keyFn(r);
      m.set(k, (m.get(k) || 0) + 1);
    });
    return Array.from(m.entries()).sort(function (a, b) { return b[1] - a[1]; });
  }

  function topWithOther(items, n) {
    if (items.length <= n + 1) return items;
    var head = items.slice(0, n);
    var rest = items.slice(n).reduce(function (s, d) { return s + d[1]; }, 0);
    head.push(["Other (" + (items.length - n) + ")", rest]);
    return head;
  }

  // ---------- KPIs ----------
  function renderKPIs() {
    var nImages = filtered.length;
    var nArts = 0, gpu = 0, mpi = 0;
    var appSet = new Set();
    filtered.forEach(function (r) {
      nArts += r.nart;
      if (r.accel !== "none") gpu++;
      if (r.mpi !== "none") mpi++;
      r.appIdx.forEach(function (i) { appSet.add(i); });
    });
    document.getElementById("k-images").textContent = fmt(nImages);
    document.getElementById("k-artifacts").textContent = fmt(nArts);
    document.getElementById("k-apps").textContent = fmt(appSet.size);
    document.getElementById("k-gpu").textContent = fmt(gpu);
    document.getElementById("k-gpu-pct").textContent = nImages ? pct(gpu, nImages) + " of images" : "";
    document.getElementById("k-mpi").textContent = fmt(mpi);
    document.getElementById("k-mpi-pct").textContent = nImages ? pct(mpi, nImages) + " of images" : "";
  }

  // ---------- tooltip ----------
  function showTip(evt, html) {
    var t = els.tooltip;
    t.innerHTML = "";
    t.appendChild(html);
    t.hidden = false;
    var pad = 12;
    var w = t.offsetWidth, h = t.offsetHeight;
    var x = evt.clientX + pad, y = evt.clientY + pad;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
    if (y + h > window.innerHeight - 8) y = evt.clientY - h - pad;
    t.style.left = x + "px";
    t.style.top = y + "px";
  }
  function hideTip() { els.tooltip.hidden = true; }
  function tipContent(rows) {
    // rows: [{key(color|null), label, value(strong)}]
    var frag = document.createDocumentFragment();
    rows.forEach(function (r) {
      var div = document.createElement("div");
      if (r.key) {
        var k = document.createElement("span");
        k.className = "tt-key";
        k.style.background = r.key;
        div.appendChild(k);
      }
      var v = document.createElement("span");
      v.className = "tt-value";
      v.textContent = r.value;
      var l = document.createElement("span");
      l.className = "tt-label";
      l.textContent = (r.value ? " " : "") + r.label;
      div.appendChild(v);
      div.appendChild(l);
      frag.appendChild(div);
    });
    return frag;
  }

  // ---------- SVG helpers ----------
  var SVG = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs) {
    var el = document.createElementNS(SVG, tag);
    for (var k in attrs) el.setAttribute(k, attrs[k]);
    return el;
  }
  // horizontal bar: square at baseline (left), 4px rounded data-end (right)
  function barPath(x, y, w, h) {
    var r = Math.min(4, w);
    return "M" + x + "," + y +
      " h" + (w - r) +
      " a" + r + "," + r + " 0 0 1 " + r + "," + r +
      " v" + (h - 2 * r) +
      " a" + r + "," + r + " 0 0 1 " + (-r) + "," + r +
      " h" + (r - w) + " Z";
  }
  // vertical column: square baseline (bottom), rounded top
  function colPath(x, y, w, h) {
    var r = Math.min(4, h, w / 2);
    return "M" + x + "," + (y + h) +
      " v" + (r - h) +
      " a" + r + "," + r + " 0 0 1 " + r + "," + (-r) +
      " h" + (w - 2 * r) +
      " a" + r + "," + r + " 0 0 1 " + r + "," + r +
      " v" + (h - r) + " Z";
  }

  function cardShell(id, title, sub) {
    var card = document.getElementById(id);
    card.innerHTML = "";
    var head = document.createElement("div");
    head.className = "card-head";
    var left = document.createElement("div");
    var h = document.createElement("h2");
    h.textContent = title;
    left.appendChild(h);
    if (sub) {
      var s = document.createElement("div");
      s.className = "sub";
      s.textContent = sub;
      left.appendChild(s);
    }
    head.appendChild(left);
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "view-toggle";
    var mode = viewModes[id] || "chart";
    btn.textContent = mode === "chart" ? "Table" : "Chart";
    btn.setAttribute("aria-label", "Toggle table view");
    head.appendChild(btn);
    card.appendChild(head);
    var body = document.createElement("div");
    card.appendChild(body);
    btn.addEventListener("click", function () {
      viewModes[id] = (viewModes[id] || "chart") === "chart" ? "table" : "chart";
      renderCharts();
    });
    return body;
  }

  function chartTable(body, headers, rows) {
    var table = document.createElement("table");
    table.className = "chart-table";
    var thead = document.createElement("thead");
    var tr = document.createElement("tr");
    headers.forEach(function (htext, i) {
      var th = document.createElement("th");
      th.textContent = htext;
      if (i > 0) th.className = "num";
      tr.appendChild(th);
    });
    thead.appendChild(tr);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    rows.forEach(function (r) {
      var tr2 = document.createElement("tr");
      r.forEach(function (cell, i) {
        var td = document.createElement("td");
        td.textContent = typeof cell === "number" ? cell.toLocaleString("en-US") : cell;
        if (i > 0) td.className = "num";
        tr2.appendChild(td);
      });
      tbody.appendChild(tr2);
    });
    table.appendChild(tbody);
    body.appendChild(table);
  }

  function emptyNote(body, text) {
    var p = document.createElement("p");
    p.className = "muted";
    p.textContent = text;
    body.appendChild(p);
  }

  // Ranked horizontal bars, single hue, value labeled at every tip
  // (every value labeled, so no axis). items: [[label, count]]
  function rankedBars(cardId, title, sub, items, opts) {
    opts = opts || {};
    var body = cardShell(cardId, title, sub);
    if (!items.length) return emptyNote(body, opts.empty || "No images in this slice.");
    if ((viewModes[cardId] || "chart") === "table") {
      return chartTable(body, [opts.dim || "Category", "Images"], items);
    }
    var width = body.clientWidth || body.parentNode.clientWidth - 32;
    var rowH = 26, barH = 18;
    var labelW = Math.min(170, Math.round(width * 0.38));
    var valueW = 52;
    var plotW = Math.max(40, width - labelW - valueW);
    var height = items.length * rowH;
    var max = items[0][1];
    items.forEach(function (d) { if (d[1] > max) max = d[1]; });
    var color = cssVar(opts.color || "--series-1");
    var svg = svgEl("svg", { width: width, height: height, role: "img" });
    svg.setAttribute("aria-label", title);

    items.forEach(function (d, i) {
      var y = i * rowH;
      var w = max ? Math.max(1, (d[1] / max) * plotW) : 1;
      var label = svgEl("text", {
        x: labelW - 8, y: y + rowH / 2 + 4,
        "text-anchor": "end", "font-size": 12.5,
        fill: cssVar("--text-secondary")
      });
      label.textContent = d[0].length > 26 ? d[0].slice(0, 25) + "…" : d[0];
      svg.appendChild(label);

      var bar = svgEl("path", { d: barPath(labelW, y + (rowH - barH) / 2, w, barH), fill: color });
      bar.setAttribute("class", "bar");
      svg.appendChild(bar);

      var val = svgEl("text", {
        x: labelW + w + 6, y: y + rowH / 2 + 4,
        "font-size": 12, fill: cssVar("--text-secondary")
      });
      val.textContent = fmt(d[1]);
      svg.appendChild(val);

      var hit = svgEl("rect", { x: 0, y: y, width: width, height: rowH });
      hit.setAttribute("class", "bar-hit");
      hit.addEventListener("pointermove", function (evt) {
        bar.classList.add("hover");
        showTip(evt, tipContent([
          { value: d[1].toLocaleString("en-US"), label: d[0] },
          { value: "", label: pct(d[1], opts.total || sum(items)) + " of " + (opts.of || "images in slice") }
        ]));
      });
      hit.addEventListener("pointerleave", function () {
        bar.classList.remove("hover");
        hideTip();
      });
      svg.appendChild(hit);
    });
    body.appendChild(svg);
  }

  function sum(items) {
    return items.reduce(function (s, d) { return s + d[1]; }, 0);
  }

  // Stacked horizontal bars (<=3 series) with 2px surface gaps and a legend
  function stackedBars(cardId, title, sub, rows, series) {
    // rows: [[label, [v1, v2, v3]]]; series: [{name, colorVar}]
    var body = cardShell(cardId, title, sub);
    if (!rows.length) return emptyNote(body, "No GPU-linked images in this slice.");
    if ((viewModes[cardId] || "chart") === "table") {
      return chartTable(body, ["Source"].concat(series.map(function (s) { return s.name; })),
        rows.map(function (r) { return [r[0]].concat(r[1]); }));
    }
    var width = body.clientWidth || 320;
    var rowH = 26, barH = 18;
    var labelW = Math.min(170, Math.round(width * 0.38));
    var valueW = 52;
    var plotW = Math.max(40, width - labelW - valueW);
    var max = 0;
    rows.forEach(function (r) {
      var t = r[1].reduce(function (a, b) { return a + b; }, 0);
      if (t > max) max = t;
    });
    var colors = series.map(function (s) { return cssVar(s.colorVar); });
    var surface = cssVar("--surface-1");
    var svg = svgEl("svg", { width: width, height: rows.length * rowH, role: "img" });
    svg.setAttribute("aria-label", title);

    rows.forEach(function (r, i) {
      var y = i * rowH + (rowH - barH) / 2;
      var total = r[1].reduce(function (a, b) { return a + b; }, 0);
      var x = labelW;
      var segs = [];
      var lastIdx = -1;
      r[1].forEach(function (v, si) { if (v > 0) lastIdx = si; });
      r[1].forEach(function (v, si) {
        if (v <= 0) return;
        var w = (v / max) * plotW;
        var isLast = si === lastIdx;
        var seg;
        if (isLast) seg = svgEl("path", { d: barPath(x, y, Math.max(1, w), barH), fill: colors[si] });
        else seg = svgEl("rect", { x: x, y: y, width: Math.max(1, w), height: barH, fill: colors[si] });
        seg.setAttribute("class", "bar");
        svg.appendChild(seg);
        segs.push(seg);
        x += w;
        if (!isLast) { // 2px surface gap between touching segments
          svg.appendChild(svgEl("rect", { x: x - 1, y: y, width: 2, height: barH, fill: surface }));
        }
      });
      var label = svgEl("text", {
        x: labelW - 8, y: i * rowH + rowH / 2 + 4,
        "text-anchor": "end", "font-size": 12.5, fill: cssVar("--text-secondary")
      });
      label.textContent = r[0].length > 26 ? r[0].slice(0, 25) + "…" : r[0];
      svg.appendChild(label);
      var val = svgEl("text", {
        x: x + 6, y: i * rowH + rowH / 2 + 4,
        "font-size": 12, fill: cssVar("--text-secondary")
      });
      val.textContent = fmt(total);
      svg.appendChild(val);

      var hit = svgEl("rect", { x: 0, y: i * rowH, width: width, height: rowH });
      hit.setAttribute("class", "bar-hit");
      hit.addEventListener("pointermove", function (evt) {
        segs.forEach(function (s) { s.classList.add("hover"); });
        var tip = [{ value: total.toLocaleString("en-US"), label: r[0] }];
        series.forEach(function (s, si) {
          if (r[1][si] > 0) tip.push({ key: colors[si], value: String(r[1][si]), label: s.name });
        });
        showTip(evt, tipContent(tip));
      });
      hit.addEventListener("pointerleave", function () {
        segs.forEach(function (s) { s.classList.remove("hover"); });
        hideTip();
      });
      svg.appendChild(hit);
    });
    body.appendChild(svg);

    var legend = document.createElement("div");
    legend.className = "legend";
    series.forEach(function (s, si) {
      var item = document.createElement("span");
      var sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = colors[si];
      item.appendChild(sw);
      item.appendChild(document.createTextNode(s.name));
      legend.appendChild(item);
    });
    body.appendChild(legend);
  }

  // Column histogram: y gridlines + ticks carry values, tooltip per column
  function columns(cardId, title, sub, items) {
    var body = cardShell(cardId, title, sub);
    if (!items.length) return emptyNote(body, "No images in this slice.");
    if ((viewModes[cardId] || "chart") === "table") {
      return chartTable(body, ["Artifacts per image", "Images"], items);
    }
    var width = body.clientWidth || 320;
    var height = 180, axisB = 22, axisL = 44, padT = 8;
    var plotW = width - axisL - 8, plotH = height - axisB - padT;
    var max = 0;
    items.forEach(function (d) { if (d[1] > max) max = d[1]; });
    var svg = svgEl("svg", { width: width, height: height, role: "img" });
    svg.setAttribute("aria-label", title);

    // clean tick steps
    var step = Math.pow(10, Math.floor(Math.log10(max || 1)));
    if (max / step > 5) step *= 2;
    else if (max / step < 2.5) step /= 2;
    var yMax = Math.ceil(max / step) * step || 1;
    for (var v = 0; v <= yMax; v += step) {
      var y = padT + plotH - (v / yMax) * plotH;
      svg.appendChild(svgEl("line", {
        x1: axisL, x2: width - 8, y1: y, y2: y,
        stroke: cssVar("--grid"), "stroke-width": 1
      }));
      var t = svgEl("text", {
        x: axisL - 6, y: y + 4, "text-anchor": "end",
        "font-size": 11, fill: cssVar("--text-muted")
      });
      t.textContent = fmt(v);
      svg.appendChild(t);
    }
    // baseline
    svg.appendChild(svgEl("line", {
      x1: axisL, x2: width - 8, y1: padT + plotH, y2: padT + plotH,
      stroke: cssVar("--baseline"), "stroke-width": 1
    }));

    var slot = plotW / items.length;
    var barW = Math.min(24, Math.max(6, slot - 8));
    var color = cssVar("--series-1");
    var total = sum(items);
    items.forEach(function (d, i) {
      var h = max ? Math.max(1, (d[1] / yMax) * plotH) : 1;
      var x = axisL + i * slot + (slot - barW) / 2;
      var y = padT + plotH - h;
      var bar = svgEl("path", { d: colPath(x, y, barW, h), fill: color });
      bar.setAttribute("class", "bar");
      svg.appendChild(bar);
      var lx = svgEl("text", {
        x: axisL + i * slot + slot / 2, y: height - 6,
        "text-anchor": "middle", "font-size": 11, fill: cssVar("--text-muted")
      });
      lx.textContent = d[0];
      svg.appendChild(lx);
      var hit = svgEl("rect", { x: axisL + i * slot, y: 0, width: slot, height: height });
      hit.setAttribute("class", "bar-hit");
      hit.addEventListener("pointermove", function (evt) {
        bar.classList.add("hover");
        showTip(evt, tipContent([
          { value: d[1].toLocaleString("en-US"), label: "images with " + d[0] + " artifact" + (d[0] === "1" ? "" : "s") },
          { value: "", label: pct(d[1], total) + " of images in slice" }
        ]));
      });
      hit.addEventListener("pointerleave", function () {
        bar.classList.remove("hover");
        hideTip();
      });
      svg.appendChild(hit);
    });
    body.appendChild(svg);
  }

  // ---------- charts ----------
  function renderCharts() {
    if (!DATA) return;
    var n = filtered.length;

    rankedBars("c-source", "Images by source", null,
      countBy(filtered, function (r) { return r.ns; }),
      { dim: "Source", of: "images in slice" });

    // GPU linkage by source, stacked cuda/rocm/mixed
    var gpuRows = filtered.filter(function (r) { return r.accel !== "none"; });
    var byNs = new Map();
    gpuRows.forEach(function (r) {
      if (!byNs.has(r.ns)) byNs.set(r.ns, [0, 0, 0]);
      var v = byNs.get(r.ns);
      if (r.accel === "cuda") v[0]++;
      else if (r.accel === "rocm") v[1]++;
      else v[2]++;
    });
    var stack = Array.from(byNs.entries()).map(function (e) { return [e[0], e[1]]; });
    stack.sort(function (a, b) {
      return (b[1][0] + b[1][1] + b[1][2]) - (a[1][0] + a[1][1] + a[1][2]);
    });
    stackedBars("c-accel", "GPU-linked images by source",
      fmt(gpuRows.length) + " of " + fmt(n) + " images link a GPU runtime",
      stack,
      [{ name: "CUDA", colorVar: "--series-1" },
       { name: "ROCm", colorVar: "--series-2" },
       { name: "Mixed", colorVar: "--series-3" }]);

    var mpiRows = filtered.filter(function (r) { return r.mpi !== "none"; });
    rankedBars("c-mpi", "MPI implementations",
      fmt(mpiRows.length) + " of " + fmt(n) + " images link MPI",
      countBy(mpiRows, function (r) { return r.mpi; }),
      { dim: "MPI", total: mpiRows.length, of: "MPI-linked images",
        empty: "No MPI-linked images in this slice." });

    rankedBars("c-os", "Operating system", null,
      topWithOther(countBy(filtered, function (r) { return r.os; }), 9),
      { dim: "OS", of: "images in slice" });

    rankedBars("c-libc", "libc version", null,
      topWithOther(countBy(filtered, function (r) { return r.libc; }), 9),
      { dim: "libc", of: "images in slice" });

    rankedBars("c-compiler", "Compiler family",
      "from artifact provenance; “mixed” = multiple families in one image",
      countBy(filtered, function (r) { return r.compiler; }),
      { dim: "Compiler", of: "images in slice" });

    // top applications across artifacts
    var appCounts = new Map();
    filtered.forEach(function (r) {
      r.apps.forEach(function (a) {
        appCounts.set(a, (appCounts.get(a) || 0) + 1);
      });
    });
    var appItems = Array.from(appCounts.entries())
      .sort(function (a, b) { return b[1] - a[1]; })
      .slice(0, 15);
    rankedBars("c-apps", "Top applications",
      fmt(appCounts.size) + " distinct applications in slice",
      appItems, { dim: "Application", total: n, of: "images in slice" });

    // artifacts per image histogram: 0..9, 10+
    var hist = new Map();
    filtered.forEach(function (r) {
      var k = r.nart >= 10 ? "10+" : String(r.nart);
      hist.set(k, (hist.get(k) || 0) + 1);
    });
    var order = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10+"];
    var histItems = order
      .filter(function (k) { return hist.has(k); })
      .map(function (k) { return [k, hist.get(k)]; });
    columns("c-arts", "Artifacts per image",
      "application binaries profiled in each image", histItems);
  }

  // ---------- image table ----------
  function renderTable() {
    var tbody = document.querySelector("#image-table tbody");
    tbody.innerHTML = "";
    var start = page * PAGE_SIZE;
    var slice = filtered.slice(start, start + PAGE_SIZE);
    slice.forEach(function (r) {
      var tr = document.createElement("tr");

      var tdRef = document.createElement("td");
      var a = document.createElement("a");
      a.href = GH_BASE + r.path + "/manifest.json";
      a.textContent = r.ref;
      a.title = "Open manifest.json on GitHub";
      tdRef.appendChild(a);
      tr.appendChild(tdRef);

      tr.appendChild(td(r.ns));
      tr.appendChild(td(r.os));
      var tdN = td(String(r.nart));
      tdN.className = "num";
      tr.appendChild(tdN);

      var tdApps = td(r.apps.join(", "));
      tdApps.className = "apps";
      tdApps.title = r.apps.join(", ");
      tr.appendChild(tdApps);

      var tdGpu = document.createElement("td");
      if (r.accel !== "none") {
        var chip = document.createElement("span");
        chip.className = "chip gpu-" + r.accel;
        chip.textContent = r.accel === "cuda" ? "CUDA" : r.accel === "rocm" ? "ROCm" : "mixed";
        tdGpu.appendChild(chip);
      } else tdGpu.textContent = "—";
      tr.appendChild(tdGpu);

      tr.appendChild(td(r.mpi === "none" ? "—" : r.mpi));

      var fab = FABRIC_NAMES
        .filter(function (f) { return r.fabric & f[0]; })
        .map(function (f) { return f[1]; })
        .join(", ");
      tr.appendChild(td(fab || "—"));
      tr.appendChild(td(r.compiler === "unknown" ? "—" : r.compiler));
      tbody.appendChild(tr);
    });

    document.getElementById("t-count").textContent = fmt(filtered.length) + " images";
    var pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
    document.getElementById("t-page").textContent = "Page " + (page + 1) + " of " + fmt(pages);
    document.getElementById("t-prev").disabled = page === 0;
    document.getElementById("t-next").disabled = page + 1 >= pages;
  }

  function td(text) {
    var el = document.createElement("td");
    el.textContent = text;
    return el;
  }
})();
