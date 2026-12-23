// Reads public, read-only endpoints of the FastAPI service and draws the page. No libraries.
"use strict";

const { apiBaseUrl, dashboardUrl, githubUrl } = window.APP_CONFIG;
const $ = (id) => document.getElementById(id);
const PATIENCE_MS = 120_000; // a sleeping free service on Render needs about a minute

// Text always goes through textContent, so nothing from the API can become markup.
function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function shape(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function money(value, symbol) {
  const units = symbol === "₹" ? [[1e7, "\u00a0Cr", 2], [1e5, "\u00a0L", 1]] : [[1e6, "M", 2], [1e4, "K", 1]];
  for (const [limit, suffix, digits] of units) {
    if (value >= limit) return symbol + (value / (suffix === "K" ? 1e3 : limit)).toFixed(digits) + suffix;
  }
  return symbol + Math.round(value).toLocaleString("en-IN");
}

const monthName = (month, options) => new Date(`${month}-01T00:00:00`).toLocaleDateString("en-GB", options);

async function get(path) {
  const deadline = Date.now() + PATIENCE_MS;
  for (;;) {
    try {
      const response = await fetch(apiBaseUrl + path, { signal: AbortSignal.timeout(90_000) });
      if (response.ok) return await response.json();
      if (response.status < 500) throw Object.assign(new Error(`HTTP ${response.status}`), { final: true });
    } catch (error) {
      if (error.final || Date.now() > deadline) throw error;
    }
    if (Date.now() > deadline) throw new Error("The API did not answer in time");
    await new Promise((resolve) => setTimeout(resolve, 5000));
  }
}

function drawLinks() {
  const links = [
    ["Dashboard", dashboardUrl],
    ["API docs", apiBaseUrl && `${apiBaseUrl}/docs`],
    ["Source code", githubUrl],
  ];
  for (const [label, href] of links) {
    if (!href) continue;
    const link = element("a", label);
    link.href = href;
    $("links").append(link);
  }
}

function drawRun({ latest_run: run, statistics }) {
  const words = { success: "✓ Healthy", partial: "▲ Partly loaded", failed: "✕ Failed", running: "Running now" };
  $("run-status").textContent = words[run.status];
  $("run-status").className = `pill ${run.status}`;
  const when = new Date(run.finished_at ?? run.started_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
  $("run-text").textContent =
    `Last run ${when}: ${run.records_extracted.toLocaleString("en-IN")} records read, ` +
    `${run.records_loaded.toLocaleString("en-IN")} loaded, ${run.records_failed.toLocaleString("en-IN")} rejected. ` +
    `${statistics.total_runs} runs so far.`;
}

function drawTiles({ kpis, currency_symbol: symbol }) {
  const count = (value) => value.toLocaleString("en-IN");
  const tiles = [
    ["Revenue", money(kpis.total_revenue.value, symbol), kpis.total_revenue],
    ["Orders", count(kpis.total_orders.value), kpis.total_orders],
    ["Customers who bought", count(kpis.total_customers.value), kpis.total_customers],
    ["Average order value", money(kpis.average_order_value.value, symbol), kpis.average_order_value],
  ];
  $("tiles").replaceChildren(
    ...tiles.map(([label, value, kpi]) => {
      const tile = element("div", "", "tile");
      const change = kpi.change_pct === null ? "Last 12 months"
        : `${kpi.change_pct >= 0 ? "▲" : "▼"} ${Math.abs(kpi.change_pct)}% on the year before`;
      tile.append(element("div", label, "label"), element("div", value, "value"), element("div", change, "change"));
      return tile;
    }),
  );
}

function niceStep(highest) {
  const raw = highest / 5;
  const power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((m) => m * power).find((step) => step >= raw);
}

function drawChart(months, symbol) {
  // Drawn at the real width, so the labels keep their size on a phone.
  const width = Math.max($("chart").clientWidth, 280), height = 300, left = 58, bottom = 40, top = 14;
  const step = niceStep(Math.max(...months.map((m) => m.revenue), 1));
  const highest = Math.ceil(Math.max(...months.map((m) => m.revenue), 1) / step) * step;
  const y = (value) => top + (height - top - bottom) * (1 - value / highest);
  const slot = (width - left) / months.length;
  const bar = Math.min(24, slot * 0.6);
  const labelEvery = slot < 34 ? 3 : 1;
  let labelledYear = "";
  const svg = shape("svg", { viewBox: `0 0 ${width} ${height}`, role: "group", "aria-label": "Revenue per month" });
  for (let tick = 0; tick <= highest + 1; tick += step) {
    svg.append(shape("line", { x1: left, x2: width, y1: y(tick), y2: y(tick), stroke: tick ? "#ece6da" : "#cfc6b4" }));
    svg.append(shape("text", { x: left - 8, y: y(tick) + 4, "text-anchor": "end" }, money(tick, symbol).replace(/\.0+(?=\D|$)/, "")));
  }
  const tip = element("div", "", "tip");
  tip.hidden = true;
  months.forEach((month, index) => {
    const centre = left + slot * (index + 0.5);
    const barTop = y(month.revenue), base = y(0), r = Math.min(4, (base - barTop) / 2);
    const details = `${monthName(month.month, { month: "long", year: "numeric" })}\n${money(month.revenue, symbol)} from ${month.orders.toLocaleString("en-IN")} orders` +
      (month.is_complete ? "" : "\nMonth not complete");
    const group = shape("g", { tabindex: 0, role: "img", "aria-label": details.replaceAll("\n", ", ") });
    group.append(
      shape("rect", { class: "slot", x: left + slot * index, y: top, width: slot, height: height - top - bottom, rx: 4 }),
      shape("path", {
        class: "column", fill: month.is_complete ? "#357f4b" : "#cfc8b8",
        d: `M${centre - bar / 2},${base} V${barTop + r} q0,-${r} ${r},-${r} H${centre + bar / 2 - r} q${r},0 ${r},${r} V${base} Z`,
      }),
    );
    const show = () => {
      tip.textContent = details;
      tip.hidden = false;
      tip.style.left = `${Math.min(Math.max((centre / width) * 100, 18), 82)}%`;
      tip.style.top = `${Math.max((barTop / height) * 100, 24)}%`;
    };
    const hide = () => { tip.hidden = true; };
    for (const name of ["pointerenter", "focus"]) group.addEventListener(name, show);
    for (const name of ["pointerleave", "blur"]) group.addEventListener(name, hide);
    svg.append(group);
    if (index % labelEvery) return;
    svg.append(shape("text", { x: centre, y: height - 20, "text-anchor": "middle" }, monthName(month.month, { month: "short" }).slice(0, 3)));
    const year = month.month.slice(0, 4);
    if (year !== labelledYear) svg.append(shape("text", { x: centre, y: height - 5, "text-anchor": "middle" }, year));
    labelledYear = year;
  });
  $("chart").replaceChildren(svg, tip);
  $("chart-note").textContent = months.some((m) => !m.is_complete) ? "Last 12 months. Pale bars are incomplete months." : "Last 12 months.";

  const row = (cells, tag) => { const tr = element("tr"); tr.append(...cells.map((cell) => element(tag, cell))); return tr; };
  $("chart-table").replaceChildren(
    row(["Month", "Revenue", "Orders", "Growth"], "th"),
    ...months.map((m) => row([
      monthName(m.month, { month: "short", year: "numeric" }), money(m.revenue, symbol), m.orders.toLocaleString("en-IN"),
      m.growth_pct === null ? "–" : `${m.growth_pct > 0 ? "+" : ""}${m.growth_pct}%`,
    ], "td")),
  );
}

function drawRegions(regions, symbol) {
  const highest = Math.max(...regions.map((r) => r.revenue), 1);
  $("regions").replaceChildren(
    ...regions.flatMap((region) => {
      const track = element("div", "", "track");
      const size = `${(region.revenue / highest) * 58}%`;
      const svg = shape("svg", { width: size, "aria-hidden": "true" });
      svg.append(shape("rect", { width: "100%", height: 20, rx: 4 }));
      track.append(svg, element("span", `${money(region.revenue, symbol)} (${Math.round(region.revenue_share_pct)}%)`));
      return [element("span", region.region), track];
    }),
  );
}

function say(text, retry = false) {
  $("message").textContent = text;
  if (retry) {
    const button = element("button", "Try again");
    button.addEventListener("click", load);
    $("message").append(button);
  }
}

async function load() {
  if (!apiBaseUrl) return say("This page is not connected yet. Set API_BASE_URL in the Vercel project and redeploy.");
  say("Loading the latest figures…");
  const slow = setTimeout(() => say("The API is waking up. On its free plan it sleeps when nobody visits, so this can take about a minute."), 4000);
  try {
    const status = await get("/api/v1/pipeline/status");
    const everything = await get("/api/v1/analytics/summary");
    if (!status.latest_run || !everything.data_to) return say("The API is running, but no data has been loaded yet.", true);

    // The 12 months that end with the newest order.
    const end = new Date(`${everything.data_to}T00:00:00Z`);
    const start = new Date(Date.UTC(end.getUTCFullYear() - 1, end.getUTCMonth(), end.getUTCDate() + 1)).toISOString().slice(0, 10);
    const period = `?start_date=${start}&end_date=${everything.data_to}`;
    const [summary, months, regions] = await Promise.all([
      get(`/api/v1/analytics/summary${period}`),
      get(`/api/v1/analytics/monthly-revenue${period}`),
      get(`/api/v1/analytics/regions${period}`),
    ]);
    drawRun(status);
    drawTiles(summary);
    drawRegions(regions, summary.currency_symbol);
    $("findings").replaceChildren(...summary.findings.map((finding) => element("li", finding)));
    $("message").hidden = true;
    $("content").hidden = false;
    drawChart(months, summary.currency_symbol); // needs the final width, so it comes after the page is visible
    let drawnWidth = $("chart").clientWidth;
    new ResizeObserver(() => {
      if ($("chart").clientWidth === drawnWidth) return;
      drawnWidth = $("chart").clientWidth;
      drawChart(months, summary.currency_symbol);
    }).observe($("chart"));
  } catch (error) {
    console.error(error);
    say("The figures could not be loaded. The API may be offline or may not allow this address yet (CORS_ORIGINS).", true);
  } finally {
    clearTimeout(slow);
  }
}

drawLinks();
load();
