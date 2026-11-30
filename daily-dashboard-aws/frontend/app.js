(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const PANELS = ["gmail", "stocks", "signals", "bda", "jobs"];
  let latest = {};
  let holdingsDoc = { items: [] };
  let jobFilter = "all";

  // Build DOM safely: everything from mail, web pages and Claude is set as text, never as HTML.
  function el(tag, attrs, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const k of kids.flat()) if (k != null && k !== false) n.append(k instanceof Node ? k : document.createTextNode(String(k)));
    return n;
  }
  const isNum = (v) => v != null && !isNaN(v);
  const fmt = (v, d = 2) => (isNum(v) ? Number(v).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—");
  const signed = (v, d = 2, suffix = "") => (isNum(v) ? (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v), d) + suffix : "—");
  const tone = (v) => (!isNum(v) || v === 0 ? "" : v > 0 ? "up" : "down");
  const money = (v, cur, d = 0) => {
    if (!isNum(v)) return "—";
    try { return new Intl.NumberFormat("en-IN", { style: "currency", currency: cur || "INR", maximumFractionDigits: d, minimumFractionDigits: d }).format(v); }
    catch (e) { return fmt(v, d); }
  };
  const signedMoney = (v, cur) => (isNum(v) ? (v > 0 ? "+" : v < 0 ? "−" : "") + money(Math.abs(v), cur) : "—");
  const shortMoney = (v, cur) => {
    if (!isNum(v)) return "—";
    if ((cur || "INR") === "INR" && Math.abs(v) >= 1e5) return "₹" + (v / 1e5).toFixed(2) + "L";
    return money(v, cur);
  };
  const time = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" }) : "");
  const when = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "never");
  const safeLink = (url, prefixes) => (typeof url === "string" && prefixes.some((p) => url.startsWith(p)) ? url : null);
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k) || "null"); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* storage off */ } },
  };

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => (t.hidden = true), 6000);
  }

  async function api(path, options = {}) {
    const token = await Auth.accessToken();
    if (!token) { showSignedOut(); throw new Error("signed out"); }
    const resp = await fetch("/api" + path, {
      ...options,
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + token, ...(options.headers || {}) },
    });
    if (resp.status === 401) { showSignedOut(); throw new Error("signed out"); }
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(body.error || "Request failed (" + resp.status + ")");
    return body;
  }

  // ---------- shared bits ----------
  function statusBox(info, emptyText) {
    if (!info || !info.status) return el("p", { class: "status" }, emptyText || "Nothing yet. Press refresh to fill this panel.");
    if (info.status === "running") return el("p", { class: "status" }, "Refreshing… usually under a minute.");
    if (info.status === "error") return el("p", { class: "status error" }, "Last refresh failed: " + (info.error || "unknown error") + (info.summary || info.quotes ? " Showing the previous result." : ""));
    return null;
  }
  function setMeta(panel, info) {
    const m = $(`#${panel} [data-meta]`);
    if (m) m.textContent = info && info.updated_at ? time(info.updated_at) : "";
  }
  function setSpinning(panel, running) {
    $$(`[data-refresh="${panel}"]`).forEach((b) => { b.disabled = running; b.classList.toggle("spinning", running); });
  }
  function moreButton(list, total, label) {
    if (total <= 3) return null;
    const b = el("button", { type: "button", class: "more" }, `Show ${total - 3} more ${label}`);
    b.addEventListener("click", () => { list.classList.add("expanded"); b.remove(); });
    return b;
  }

  // ---------- Gmail ----------
  function renderGmail(info) {
    setMeta("gmail", info);
    const body = $("#gmail [data-body]");
    body.replaceChildren();
    const st = statusBox(info);
    if (st) body.append(st);
    const s = info && info.summary;
    if (!s) return;
    body.append(el("p", { class: "headline" }, s.headline || ""));
    body.append(el("div", { class: "counts" },
      [[info.count, "emails"], [info.important_count, "important"], [info.action_count, "to act on"], [info.phishing_count, "possible phishing"]]
        .filter(([n], i) => i < 3 || n > 0)
        .map(([n, l], i) => el("div", {}, el("div", { class: "n" + (i === 3 ? " down" : "") }, n ?? 0), el("div", { class: "l" }, l)))));

    const important = s.important || [];
    if (important.length) {
      const list = el("ul", { class: "list collapsible" }, important.map((i) =>
        el("li", { class: "item" + (i.tag === "phishing" ? " alert" : "") },
          el("span", { class: "tag " + (i.tag || "other") }, i.tag_label || i.tag || "Note"),
          el("div", { class: "stack" }, el("div", { class: "t" }, i.subject || ""), el("div", { class: "s" }, [i.from, i.why].filter(Boolean).join(" · "))))));
      body.append(el("h3", {}, "Important"), list, moreButton(list, important.length, "emails"));
    }
    const actions = s.action_items || [];
    if (actions.length) {
      const day = (info.updated_at || "").slice(0, 10);
      const done = store.get("dd.done." + day) || {};
      body.append(el("h3", {}, "Action items"), el("div", { class: "checks" }, actions.map((a) => {
        const box = el("input", { type: "checkbox", checked: !!done[a] });
        box.addEventListener("change", () => { done[a] = box.checked; store.set("dd.done." + day, done); });
        return el("label", {}, box, el("span", {}, a));
      })));
    }
    if ((s.categories || []).length) body.append(el("div", { class: "chips" }, s.categories.map((c) => el("span", { class: "chip" }, `${c.name} · ${c.count}`))));
    if (s.can_ignore) body.append(el("p", { class: "muted small" }, "Safe to skip: " + s.can_ignore));
  }

  // ---------- Signals ----------
  function renderSignals(info) {
    setMeta("signals", info);
    const body = $("#signals [data-body]");
    body.replaceChildren();
    const st = statusBox(info, "Upload your holdings, then refresh to get signals.");
    if (st) body.append(st);
    const s = info && info.summary;
    if (!s) return;
    if (s.intro) body.append(el("p", { class: "muted" }, s.intro));
    body.append(el("ul", { class: "list" }, (s.items || []).map((it) => {
      const action = String(it.action || "HOLD").toUpperCase();
      return el("li", { class: "item", style: "flex-direction: column; gap: 6px" },
        el("div", { class: "sig-head" },
          el("span", { class: "tag big " + action }, action),
          el("strong", {}, (it.symbols || []).map((x) => x.replace(/\.(NS|BO)$/, "")).join(", ")),
          it.confidence && action !== "HOLD" ? el("span", { class: "conf" }, "Confidence: " + it.confidence) : null),
        el("p", { style: "font-size: 14px" }, it.reason || ""));
    })));
  }

  // ---------- Stocks ----------
  function spark(values) {
    const NS = "http://www.w3.org/2000/svg", w = 84, h = 24;
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("width", w); svg.setAttribute("height", h); svg.setAttribute("aria-hidden", "true");
    if (!values || values.length < 2) return svg;
    const min = Math.min(...values), max = Math.max(...values), r = max - min || 1;
    const pl = document.createElementNS(NS, "polyline");
    pl.setAttribute("points", values.map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(h - 2 - ((v - min) / r) * (h - 4)).toFixed(1)}`).join(" "));
    pl.setAttribute("fill", "none"); pl.setAttribute("stroke-width", "1.6");
    pl.setAttribute("stroke", values[values.length - 1] >= values[0] ? "var(--up)" : "var(--down)");
    svg.append(pl);
    return svg;
  }
  const shortSym = (s) => String(s || "").replace(/\.(NS|BO)$/, "");

  function totalsByCurrency(quotes) {
    const t = {};
    quotes.forEach((q) => {
      if (!isNum(q.value)) return;
      const c = q.currency || "INR";
      t[c] = t[c] || { value: 0, invested: 0, pl: 0, day: 0 };
      t[c].value += q.value;
      if (isNum(q.invested)) t[c].invested += q.invested;
      if (isNum(q.pl)) t[c].pl += q.pl;
      if (isNum(q.day_change)) t[c].day += q.day_change;
    });
    return t;
  }

  function renderStocks(info) {
    setMeta("stocks", info);
    const quotes = (info && info.quotes) || [];
    const bySym = Object.fromEntries(quotes.map((q) => [q.symbol, q]));
    const maxPct = (latest.signals && latest.signals.max_position_pct) || 20;
    $("#lastUpload").textContent = holdingsDoc.source ? `Last: ${holdingsDoc.source} · ${holdingsDoc.items.length} stocks · ${when(holdingsDoc.uploaded_at)}` : "No spreadsheet uploaded yet";

    const totals = totalsByCurrency(quotes);
    $("#kpis").replaceChildren(...Object.entries(totals).flatMap(([c, t]) => {
      const plPct = t.invested ? (t.pl / t.invested) * 100 : null;
      const dayPct = t.value - t.day ? (t.day / (t.value - t.day)) * 100 : null;
      const label = Object.keys(totals).length > 1 ? ` (${c})` : "";
      return [
        el("div", { class: "kpi" }, el("div", { class: "l" }, "Portfolio value" + label), el("div", { class: "n" }, money(t.value, c))),
        el("div", { class: "kpi" }, el("div", { class: "l" }, "Invested" + label), el("div", { class: "n" }, money(t.invested, c))),
        el("div", { class: "kpi" }, el("div", { class: "l" }, "Total P/L" + label), el("div", { class: "n " + tone(t.pl) }, signedMoney(t.pl, c)), el("div", { class: "d " + tone(t.pl) }, signed(plPct, 1, "%"))),
        el("div", { class: "kpi" }, el("div", { class: "l" }, "Today" + label), el("div", { class: "n " + tone(t.day) }, signedMoney(t.day, c)), el("div", { class: "d " + tone(t.day) }, signed(dayPct, 2, "%"))),
      ];
    }));

    const body = $("#stocks [data-body]");
    body.replaceChildren();
    const st = holdingsDoc.items.length ? statusBox(info, "Press refresh to get prices.") : el("p", { class: "status" }, "Upload a spreadsheet of your holdings to start.");
    if (st) body.append(st);

    const items = holdingsDoc.items.slice().sort((a, b) => ((bySym[b.symbol] || {}).value || 0) - ((bySym[a.symbol] || {}).value || 0));
    const weightCell = (q) => isNum(q.weight_pct) ? el("span", { class: q.weight_pct > maxPct ? "warn-text" : "" }, q.weight_pct.toFixed(1) + "%") : "—";

    $("#quoteRows").replaceChildren(...items.map((h) => {
      const q = bySym[h.symbol];
      const name = el("td", {}, el("div", { class: "sym" }, shortSym(h.symbol)), el("div", { class: "nm" }, (q && q.name) || ""));
      if (!q) return el("tr", {}, name, el("td", { colspan: "8", class: "muted" }, "Waiting for prices"));
      if (q.error) return el("tr", {}, name, el("td", { colspan: "8", class: "down" }, "Couldn't load: " + q.error));
      return el("tr", {}, name,
        el("td", {}, fmt(h.shares, h.shares % 1 ? 2 : 0)),
        el("td", {}, fmt(h.avg_cost)),
        el("td", {}, fmt(q.price)),
        el("td", { class: tone(q.change_pct) }, signed(q.change_pct, 1, "%")),
        el("td", {}, spark(q.history)),
        el("td", {}, fmt(q.value, 0)),
        el("td", { class: tone(q.pl) }, isNum(q.pl) ? `${signed(q.pl, 0)} (${signed(q.pl_pct, 1, "%")})` : "—"),
        el("td", {}, weightCell(q)));
    }));

    $("#quoteList").replaceChildren(...items.map((h) => {
      const q = bySym[h.symbol] || {};
      return el("li", {},
        el("div", { style: "flex: 1; min-width: 0" },
          el("div", {}, el("strong", {}, shortSym(h.symbol)), " ", el("span", { class: "small" }, weightCell(q))),
          el("div", { class: "muted small" }, `${fmt(h.shares, h.shares % 1 ? 2 : 0)} × ${fmt(q.price)} · `, el("span", { class: tone(q.change_pct) }, signed(q.change_pct, 1, "%")))),
        el("div", { class: "r" },
          el("div", { style: "font-weight: 600" }, q.error ? "—" : money(q.value, q.currency)),
          el("div", { class: "small " + tone(q.pl), style: "font-weight: 600" }, isNum(q.pl) ? `${signed(q.pl, 0)} (${signed(q.pl_pct, 1, "%")})` : "")));
    }));
  }

  // ---------- BDA ----------
  function renderBda(info) {
    setMeta("bda", info);
    $("#bdaNew").hidden = !(info && info.is_new);
    const body = $("#bda [data-body]");
    body.replaceChildren();
    const st = statusBox(info);
    if (st) body.append(st);
    const s = info && info.summary;
    if (!s) return;
    if (s.headline) body.append(el("p", { class: "muted" }, s.headline));
    const a = s.auction;
    if (a) {
      body.append(el("div", { class: "banner" },
        el("strong", {}, (info.is_new ? "New: " : "") + (a.title || "Upcoming e-auction")),
        el("div", { style: "font-size: 14px" },
          a.registration_closes ? ["Register by ", el("strong", {}, a.registration_closes)] : null,
          a.bidding ? [" · Bidding ", el("strong", {}, a.bidding)] : null,
          a.emd ? [" · EMD: ", a.emd] : null),
        a.notes ? el("div", { class: "muted", style: "font-size: 13px" }, a.notes) : null));
    }
    const layouts = s.layouts || [];
    if (layouts.length) {
      body.append(el("div", { class: "tablewrap" }, el("table", { class: "left" },
        el("thead", {}, el("tr", {}, el("th", {}, "Layout"), el("th", { class: "num" }, "Sites"), el("th", {}, "Sizes"), el("th", { class: "num" }, "Reserve / sq ft"))),
        el("tbody", {}, layouts.map((l) => el("tr", {},
          el("td", { style: "font-weight: 600; white-space: normal" }, l.layout || ""),
          el("td", { class: "num" }, l.sites ?? "—"),
          el("td", { style: "white-space: normal" }, l.sizes || "—"),
          el("td", { class: "num" }, l.reserve_per_sqft || "—")))))));
    }
    if ((info.fetch_errors || []).length) body.append(el("p", { class: "muted small" }, `Couldn't open ${info.fetch_errors.length} of the BDA pages this time.`));
  }

  // ---------- Jobs ----------
  function renderJobs(info) {
    setMeta("jobs", info);
    const jobs = (info && info.jobs) || [];
    const filters = [
      ["all", "All", () => true],
      ["strong", "Strong match", (j) => (j.match_pct || 0) >= 80],
      ["remote", "Remote", (j) => /remote/i.test(`${j.work_mode} ${j.location}`)],
    ];
    $("#jobFilters").replaceChildren(...filters.map(([key, label, fn]) => {
      const b = el("button", { type: "button", "aria-pressed": String(jobFilter === key) }, `${label} · ${jobs.filter(fn).length}`);
      b.addEventListener("click", () => { jobFilter = key; renderJobs(latest.jobs); });
      return b;
    }));
    const body = $("#jobs [data-body]");
    body.replaceChildren();
    const st = statusBox(info, "Refresh to read your LinkedIn job-alert emails.");
    if (st) body.append(st);
    if (info && info.status === "ok" && !info.alert_count) {
      body.append(el("p", { class: "status" }, "No LinkedIn job alerts in Gmail in the last 2 days. In LinkedIn, set your job alerts to email this Gmail address."));
    }
    const shown = jobs.filter(filters.find((f) => f[0] === jobFilter)[2]);
    if (!shown.length) return;
    const colors = ["", "background: var(--green-bg); color: var(--up)", "background: var(--warn-bg); color: var(--warn)"];
    const list = el("ul", { class: "list collapsible" }, shown.map((j, i) => {
      const url = safeLink(j.url, ["https://www.linkedin.com/"]);
      const initials = String(j.company || "?").split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
      const inner = [
        el("span", { class: "logo", style: colors[i % 3] }, initials),
        el("span", { class: "stack", style: "gap: 2px" },
          el("span", { class: "t" }, j.title || ""),
          el("span", { class: "s" }, [j.company, j.location, j.work_mode].filter(Boolean).join(" · ")),
          el("span", { class: "match " + ((j.match_pct || 0) >= 80 ? "up" : "muted") }, [isNum(j.match_pct) ? j.match_pct + "% match" : null, j.posted].filter(Boolean).join(" · ")),
          j.reason ? el("span", { style: "font-size: 13px" }, j.reason) : null),
      ];
      return el("li", {}, url
        ? el("a", { class: "item", href: url, target: "_blank", rel: "noopener", style: "color: inherit; text-decoration: none" }, inner)
        : el("div", { class: "item" }, inner));
    }));
    body.append(list, moreButton(list, shown.length, "jobs"));
  }

  // ---------- header + glance ----------
  function renderHeader() {
    const claims = Auth.claims();
    const name = claims.given_name || claims.name || "";
    const h = new Date().getHours();
    const part = h < 12 ? "morning" : h < 17 ? "afternoon" : "evening";
    $("#greeting").textContent = `Good ${part}${name ? ", " + name : ""}`;
    const stamps = PANELS.map((p) => (latest[p] || {}).updated_at).filter(Boolean).sort();
    const today = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });
    $("#subline").textContent = today + (stamps.length ? ` · Claude last updated at ${time(stamps[stamps.length - 1])}` : "");
    $("#signOut").textContent = (name || claims.email || "?").slice(0, 1).toUpperCase();

    const totals = Object.entries(totalsByCurrency((latest.stocks || {}).quotes || []));
    const [cur, t] = totals[0] || ["INR", null];
    const dayPct = t && t.value - t.day ? (t.day / (t.value - t.day)) * 100 : null;
    $("#glance").replaceChildren(
      el("a", { href: "#gmail" }, el("div", { class: "n" }, (latest.gmail || {}).action_count ?? "—"), el("div", { class: "l" }, "mail to-dos")),
      el("a", { href: "#stocks" }, el("div", { class: "n" }, t ? shortMoney(t.value, cur) : "—"), el("div", { class: "l " + tone(dayPct) }, t ? signed(dayPct, 2, "% today") : "portfolio")),
      el("a", { href: "#bda" }, el("div", { class: "n" + ((latest.bda || {}).is_new ? " up" : "") }, (latest.bda || {}).is_new ? 1 : 0), el("div", { class: "l" }, "new BDA auction")));
  }

  // ---------- data flow ----------
  let pollTimer = null;
  async function load() {
    try {
      [latest, holdingsDoc] = await Promise.all([api("/summaries"), api("/holdings")]);
      renderGmail(latest.gmail);
      renderSignals(latest.signals);
      renderStocks(latest.stocks);
      renderBda(latest.bda);
      renderJobs(latest.jobs);
      renderHeader();
      let anyRunning = false;
      for (const p of PANELS) {
        const running = (latest[p] || {}).status === "running";
        anyRunning = anyRunning || running;
        setSpinning(p, running);
      }
      $("#refreshAll").disabled = anyRunning;
      $("#refreshAll").classList.toggle("spinning", anyRunning);
      clearTimeout(pollTimer);
      pollTimer = setTimeout(load, anyRunning ? 4000 : 5 * 60 * 1000);
    } catch (e) {
      if (e.message !== "signed out") toast(e.message);
    }
  }

  async function refresh(panels) {
    try {
      const r = await api("/refresh", { method: "POST", body: JSON.stringify({ panels }) });
      const skipped = Object.entries(r.skipped || {});
      if (skipped.length) toast(skipped.map(([p, why]) => `${p}: ${why}`).join(" · "));
      (r.started || []).forEach((p) => setSpinning(p, true));
      setTimeout(load, 800);
    } catch (e) {
      if (e.message !== "signed out") toast(e.message);
    }
  }

  async function upload(file) {
    const msg = $("#uploadMsg");
    msg.hidden = true;
    if (!file) return;
    if (!/\.(xlsx|csv)$/i.test(file.name)) { msg.textContent = "Upload a .xlsx or .csv file."; msg.hidden = false; return; }
    if (file.size > 2 * 1024 * 1024) { msg.textContent = "That file is larger than 2 MB."; msg.hidden = false; return; }
    const content = await new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(String(r.result).split(",")[1] || "");
      r.onerror = () => reject(new Error("Couldn't read the file"));
      r.readAsDataURL(file);
    });
    try {
      const res = await api("/holdings/upload", { method: "POST", body: JSON.stringify({ filename: file.name, content_base64: content }) });
      toast(`Loaded ${res.items.length} stocks from ${res.source}` + (res.skipped_rows.length ? `; skipped ${res.skipped_rows.length} row(s)` : "") + ". Getting prices…");
      load();
    } catch (e) {
      if (e.message !== "signed out") { msg.textContent = e.message; msg.hidden = false; }
    }
  }

  // ---------- screens ----------
  function showSignedOut() {
    $("#app").hidden = true;
    $("#signedInActions").hidden = true;
    $("#jump").hidden = true;
    $("#glance").hidden = true;
    $("#signedOut").hidden = false;
  }
  function showApp() {
    $("#signedOut").hidden = true;
    for (const id of ["#app", "#signedInActions", "#jump", "#glance"]) $(id).hidden = false;
    load();
  }

  async function start() {
    const config = await (await fetch("/config.json", { cache: "no-store" })).json();
    $("#signIn").addEventListener("click", () => Auth.signIn());
    $("#signOut").addEventListener("click", () => Auth.signOut());
    $("#refreshAll").addEventListener("click", () => refresh("all"));
    $$("[data-refresh]").forEach((b) => b.addEventListener("click", () => refresh([b.dataset.refresh])));
    $("#fileInput").addEventListener("change", (e) => { upload(e.target.files[0]); e.target.value = ""; });
    const drop = $("#drop");
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); upload(e.dataTransfer.files[0]); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("#app").hidden) load(); });
    try {
      (await Auth.init(config)) ? showApp() : showSignedOut();
    } catch (e) {
      toast(e.message);
      showSignedOut();
    }
  }

  start();
})();
