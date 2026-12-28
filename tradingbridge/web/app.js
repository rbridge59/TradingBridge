import { h } from "./dom.js";
import { lineChart } from "./chart.js";

const view = document.getElementById("view");
const notice = document.getElementById("notice");
const dialog = document.getElementById("dialog");
const header = document.querySelector("header.top");
const TOKEN = "tradingbridge-token";
let status = null;
let pollTimer = null;

// ---- Talking to the server ------------------------------------------------------------

class ApiError extends Error {
  constructor(message, code) { super(message); this.code = code; }
}

async function api(path, { method = "GET", body } = {}) {
  let response;
  try {
    response = await fetch(`api/v1${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${localStorage.getItem(TOKEN) ?? ""}`,
        ...(body && { "Content-Type": "application/json" }),
      },
      body: body && JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Can't reach the server. Check that it's running.", 0);
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "Check what you entered.";
    throw new ApiError(detail, response.status);
  }
  return data;
}

// ---- Formatting -----------------------------------------------------------------------

const currency = () => status?.currency_symbol ?? "£";
const fixed = (v, digits) =>
  Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
const money = (v, digits = 2) => (v === null ? "–" : `${v < 0 ? "−" : ""}${currency()}${fixed(v, digits)}`);
const percent = (v, digits = 1) => (v === null ? "–" : `${fixed(v * 100, digits)}%`);
const signed = (v, digits = 1) => {
  if (v === null) return "–";
  const zero = Number(Math.abs(v * 100).toFixed(digits)) === 0;
  return `${zero ? "" : v < 0 ? "−" : "+"}${percent(v, digits)}`;
};
const change = (v, text = signed(v)) =>
  h("span", { class: text.startsWith("+") ? "up" : text.startsWith("−") ? "down" : "" }, text);
const signedMoney = (v) => change(v, `${v > 0 ? "+" : ""}${money(v)}`);
const date = (d) => new Date(`${d}T12:00`)
  .toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const count = (v) => v.toLocaleString(undefined, { maximumFractionDigits: 2 });
const place = (rank) => {
  if (rank === null) return "Not ranked";
  const share = (v) => `${Math.max(1, Math.ceil(v * 100))}%`;
  return rank >= 0.5 ? `Top ${share(1 - rank)}` : `Bottom ${share(rank)}`;
};

const facts = (pairs, cls = "facts") =>
  h("dl", { class: cls }, pairs.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))));
const shareLink = (s) => h("a", { href: `#share/${encodeURIComponent(s.symbol)}` }, s.name);
const avoidText = (a) => `Claude says to avoid this share. ${a.summary} Studied ${date(a.studied_on)}.`;
const avoidTag = (s) => s.avoid && h("div", {}, h("span", { class: "tag watch" }, "Claude says avoid"));

function table(columns, rows) {
  return h("div", { class: "panel scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { scope: "col", class: c.cls }, c.head)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, columns.map((c) => h("td", { class: c.cls }, c.cell(r))))))));
}

// ---- Dialogs --------------------------------------------------------------------------

// `check` turns the number typed so far into a warning, or nothing.
function openForm({ title, text, field, action, submit, check }) {
  const error = h("p", { class: "error", role: "alert", hidden: true });
  const button = h("button", { type: "submit" }, action);
  const input = h("input", { id: "amount", type: "number", inputmode: "decimal", required: true, ...field.attrs });
  const warning = h("p", { class: "caution", role: "status", hidden: true });
  const recheck = () => {
    warning.textContent = check?.(Number(input.value)) || "";
    warning.hidden = !warning.textContent;
  };
  input.addEventListener("input", recheck);
  recheck();
  const form = h("form", {},
    h("h2", {}, title), text.map((t) => h("p", { class: "muted" }, t)),
    h("label", { for: "amount" }, field.label), input, warning, error,
    h("div", { class: "row" }, button,
      h("button", { type: "button", class: "second", onclick: () => dialog.close() }, "Cancel")));
  form.querySelector("h2").style.marginTop = 0;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    button.disabled = true;
    try {
      await submit(Number(input.value));
      dialog.close();
      await render();
    } catch (exc) {
      error.textContent = exc.message;
      error.hidden = false;
      button.disabled = false;
    }
  });
  dialog.replaceChildren(form);
  dialog.showModal();
  input.select();
}

// What the person's own limits say about spending this much on a share.
function limitCheck(symbol, { limits, fall, value, committed }) {
  return (amount) => {
    const size = ((committed[symbol] ?? 0) + amount) / value;
    return [
      fall >= limits.max_fall && `Your account has fallen ${percent(fall)} from its highest value, past your limit of ${percent(limits.max_fall, 0)}. Your own rule is to stop buying.`,
      size > limits.max_share && `This would put ${percent(size)} of your account in one share. Your limit is ${percent(limits.max_share, 0)}.`,
    ].filter(Boolean).join(" ");
  };
}

async function buy(share, { amount = 1000, maxPrice = null } = {}) {
  let limits;
  try { limits = limitCheck(share.symbol, await api("/habits")); } catch (exc) { return handle(exc); }
  const check = (value) => [share.avoid && avoidText(share.avoid), limits(value)].filter(Boolean).join(" ");
  const { buy_tax, commission } = status.costs;
  const slippage = share.slippage ?? status.costs.slippage;
  openForm({
    title: `Buy ${share.name}`,
    text: [
      `The order goes through at the opening price on ${date(status.next_trade_date)}, or the next trading day after that.`,
      maxPrice && `It will be skipped if the price opens above ${money(maxPrice)}.`,
      `Costs are taken off as they would be for real: ${percent(buy_tax)} tax, about ${percent(slippage, 2)} for the spread and a ${money(commission)} dealing fee.`,
    ].filter(Boolean),
    field: { label: `Practice money to spend (${currency()})`, attrs: { min: 1, step: "0.01", value: Math.floor(amount) || "" } },
    check,
    action: "Place practice order",
    submit: (value) => api("/orders", {
      method: "POST", body: { side: "buy", symbol: share.symbol, amount: value, max_price: maxPrice },
    }),
  });
}

function sell(holding) {
  openForm({
    title: `Sell ${holding.name}`,
    text: [`The order goes through at the opening price on ${date(status.next_trade_date)}, or the next trading day after that.`],
    field: { label: "Shares to sell", attrs: { min: 0, max: holding.shares_free, step: "any", value: holding.shares_free } },
    action: "Place practice order",
    submit: (value) => api("/orders", { method: "POST", body: { side: "sell", symbol: holding.symbol, shares: value } }),
  });
}

function resetAccount(current) {
  openForm({
    title: "Start again?",
    text: ["This deletes your practice holdings, orders and trade history. The track record of suggestions is kept."],
    field: { label: `Practice money to start with (${currency()})`, attrs: { min: 100, max: 10000000, step: 1, value: current } },
    action: "Delete and start again",
    submit: (value) => api("/portfolio/reset", { method: "POST", body: { starting_cash: value } }),
  });
}

// ---- Pages ----------------------------------------------------------------------------

const sellButton = (holding, cls) => (holding.shares_free > 0
  ? h("button", { type: "button", class: cls, onclick: () => sell(holding) }, "Sell")
  : h("span", { class: "muted" }, "Sale waiting"));

function buyIdea(idea) {
  const act = idea.ordered ? h("span", { class: "muted" }, "Order waiting")
    : idea.held ? h("span", { class: "muted" }, "You hold this")
      : h("button", { type: "button", onclick: () => buy(idea, { amount: idea.suggested_amount, maxPrice: idea.max_price }) }, "Buy");
  return h("article", { class: "panel idea" },
    h("div", {}, h("h3", {}, shareLink(idea)),
      h("div", { class: "muted small" }, `${idea.symbol} · ${idea.sector}`)),
    h("div", { class: "act" }, act),
    idea.avoid && h("p", { class: "caution full" }, avoidText(idea.avoid)),
    idea.study && h("p", { class: "full" }, idea.study.summary),
    facts([
      ["Last close", money(idea.price)],
      ["Buy", `At the next open, up to ${money(idea.max_price)}`],
      ["Sell", `If it closes at or below ${money(idea.stop_price)}, or the app says so`],
      idea.study ? ["Claude's conviction", `${idea.study.conviction} out of 5`]
        : ["Forecast against the average share", `${signed(idea.forecast)} over 3 months`],
    ]),
    h("details", {}, h("summary", {}, "Why this share"),
      idea.study ? studyDetails(idea.study) : h("ul", {}, idea.reasons.map((r) => h("li", {}, r)))));
}

// Reasons, risks and sources from one of Claude's studies. Only web addresses become links.
function studyDetails(study) {
  return [
    h("h4", {}, "For"), h("ul", {}, study.reasons.map((r) => h("li", {}, r))),
    h("h4", {}, "What could go wrong"), h("ul", {}, study.risks.map((r) => h("li", {}, r))),
    h("p", { class: "muted small" }, `Results used: ${study.results_used}. Studied ${date(study.studied_on)}.`),
    study.sources.length > 0 && [h("h4", {}, "Sources"), h("ul", {}, study.sources
      .filter((s) => /^https?:\/\//.test(s.url))
      .map((s) => h("li", {}, h("a", { href: s.url, target: "_blank", rel: "noopener noreferrer" }, s.title))))],
  ];
}

const VIEWS = { buy: "Buy", hold: "Hold", avoid: "Avoid" };

function claudeProgress(c) {
  if (c.error) return c.error;
  const failed = c.failed ? ` ${c.failed} couldn't be judged.` : "";
  if (c.reviewing) return `Claude is studying companies now: ${c.studied} of ${c.shortlisted} done. New ideas appear when it has finished them all.`;
  if (!c.review_date) return "Claude's first review starts once prices are up to date.";
  if (!c.finished) return `Claude has studied ${c.studied} of ${c.shortlisted} companies and will carry on soon.`;
  return `On ${date(c.review_date)} Claude read the results and news of ${c.studied} companies and rated ${c.said_buy} of them a buy.${failed} The next review is due on ${date(c.next_review)}.`;
}

function claudeSection(c) {
  if (!c.enabled && !c.buy.length && !c.running.length) {
    return h("p", { class: "muted small" }, "Claude can also study company results and news and suggest shares. To turn that on, add an API key as the README explains.");
  }
  return [
    h("h2", {}, "Buy: Claude's ideas"),
    c.enabled && h("p", { class: "muted" }, claudeProgress(c)),
    h("p", { class: "muted" }, "Claude can be wrong or misread a report, and this can't be tested on past years, so check the sources and the track record."),
    c.buy.length > 0 ? h("div", { class: "stack" }, c.buy.map(buyIdea))
      : h("p", { class: "panel" }, "Nothing new from Claude today."),
    c.running.length > 0 && [h("h3", { class: "gap" }, "Claude's earlier ideas still running"), runningTable(c.running)],
    c.cost_this_month !== null && h("p", { class: "muted small gap" }, `Claude has cost about $${c.cost_this_month.toFixed(2)} this month. Your Claude Console account has the exact figure.`),
  ];
}

// What the past test says about buying emerging shares, good or bad.
function emergingEvidence(e) {
  if (!e.past) return "There isn't enough history yet to say whether these ideas work.";
  const { strategy, benchmark, average_share: average } = e.past;
  const ahead = strategy.yearly_return > Math.max(benchmark.yearly_return, average.yearly_return);
  return `Tested on past prices since ${date(e.tested_from)}, following these ideas returned ${signed(strategy.yearly_return)} a year after costs, against ${signed(benchmark.yearly_return)} for a ${e.benchmark}. ${ahead
    ? "That is a short test, and in tests like this a few big winners often make all the difference, so don't rely on it with real money."
    : "So they haven't beaten the market. Don't use them with real money."}`;
}

function emergingSection(e) {
  const few = e.growing < 20 && "There aren't enough companies with recent sales figures to rank them yet.";
  return [
    h("h2", {}, "Buy: emerging shares"),
    h("p", { class: "muted" }, `Smaller UK companies whose sales are growing by ${percent(e.growth_needed, 0)} a year or more, with the best price trends. Smaller shares swing more and cost more to trade.`),
    h("p", { class: "muted" }, emergingEvidence(e)),
    e.buy.length > 0 ? h("div", { class: "stack" }, e.buy.map(buyIdea))
      : h("p", { class: "panel" }, few || "No new emerging shares to buy today."),
    h("p", { class: "gap" }, h("a", { href: "#emerging" }, `See all ${e.growing} fast-growing companies`)),
    e.running.length > 0 && [h("h3", { class: "gap" }, "Earlier emerging share ideas still running"), runningTable(e.running)],
  ];
}

const runningTable = (rows) => table([
  { head: "Share", cell: (r) => [shareLink(r), avoidTag(r)] },
  { head: "Since", cls: "left wide", cell: (r) => date(r.entry_date) },
  { head: "Price", cell: (r) => money(r.price) },
  { head: "Return so far", cell: (r) => change(r.return) },
  { head: "Sell at or below", cell: (r) => money(r.stop_price) },
], rows);

function sellIdea(holding) {
  return h("article", { class: "panel idea" },
    h("div", {}, h("h3", {}, shareLink(holding)), h("div", { class: "muted" }, holding.advice_reason)),
    h("div", { class: "act" }, sellButton(holding)),
    facts([
      ["You hold", `${count(holding.shares)} shares`],
      ["Worth", money(holding.value)],
      ["Gain or loss", change(holding.gain_pct)],
    ]));
}

const holdingColumns = [
  { head: "Share", cell: (r) => [shareLink(r), avoidTag(r)] },
  { head: "Shares", cls: "wide", cell: (r) => count(r.shares) },
  { head: "Worth", cell: (r) => [money(r.value), r.price_is_old && h("div", { class: "muted small" }, "Old price")] },
  { head: "Gain or loss", cell: (r) => change(r.gain_pct) },
  { head: "Sell at or below", cell: (r) => money(r.stop_price) },
  { head: "Ranking", cls: "wide", cell: (r) => place(r.rank) },
  { head: "", cell: (r) => sellButton(r, "second") },
];

const warningList = (warnings) => warnings.length > 0
  && h("div", { class: "caution" }, warnings.map((w) => h("p", {}, w)), h("a", { href: "#habits" }, "Your limits and habits"));

async function todayPage() {
  const d = await api("/today");
  const costs = status.costs;
  const roundTrip = costs.buy_tax + 2 * costs.slippage;
  const skill = d.past_hit_rate === null
    ? "There isn't enough price history yet to say how good these forecasts are."
    : `When this method was tested on past prices, ${percent(d.past_hit_rate, 0)} of its top picks beat the average share over the next three months. A coin toss would get 50%.`;
  return [
    h("h1", {}, "What to do today"),
    h("p", { class: "muted" }, `Worked out from closing prices on ${date(d.prices_date)}.`),
    warningList(d.warnings),
    d.sell.length > 0 && [h("h2", {}, "Sell"), h("div", { class: "stack" }, d.sell.map(sellIdea))],
    claudeSection(d.claude),
    h("h2", {}, "Buy: ideas from price trends"),
    h("p", { class: "muted" }, `${skill} Buying and later selling costs about ${percent(roundTrip)} plus two ${money(costs.commission)} fees, so a forecast smaller than that is unlikely to pay for itself.`),
    d.buy.length
      ? h("div", { class: "stack" }, d.buy.map(buyIdea))
      : h("p", { class: "panel" }, "Nothing new to buy today. New ideas appear when an earlier one is sold and another share qualifies."),
    d.emerging && emergingSection(d.emerging),
    d.hold.length > 0 && [h("h2", {}, "Keep"), table(holdingColumns, d.hold)],
    d.running.length > 0 && [
      h("h2", {}, "Earlier price-trend ideas still running"),
      h("p", { class: "muted" }, "These haven't reached their selling point yet. Their prices have moved since they were suggested."),
      runningTable(d.running)],
  ];
}

async function portfolioPage() {
  const p = await api("/portfolio");
  const gain = p.value - p.starting_cash;
  const tracker = p.curve.benchmark.at(-1);
  return [
    h("h1", {}, "Practice portfolio"),
    h("p", { class: "muted" }, `Started with ${money(p.starting_cash)} of practice money on ${date(p.started_on)}.`),
    warningList(p.warnings),
    facts([
      ["Total value", money(p.value)],
      ["Gain or loss", signedMoney(Math.round(gain * 100) / 100)],
      [`Same money in a ${status.benchmark}`, money(tracker)],
      ["Cash", money(p.cash)],
      ["Dividends received", money(p.dividends)],
    ], "figures"),
    h("div", { class: "panel" }, lineChart({
      dates: p.curve.dates, format: (v) => money(v, 0), label: "Value of your practice portfolio over time",
      series: [{ name: "Your portfolio", values: p.curve.account }, { name: status.benchmark, values: p.curve.benchmark }],
    })),
    h("p", { class: "gap" }, h("a", { href: "#habits" }, "Check your trading habits and limits")),
    p.orders.length > 0 && [h("h2", {}, "Waiting to trade"), table([
      { head: "Order", cell: (o) => [o.side === "buy" ? "Buy " : "Sell ", shareLink(o)] },
      { head: "Size", cell: (o) => (o.amount === null ? `${count(o.shares)} shares` : money(o.amount)) },
      { head: "Trades from", cell: (o) => date(o.not_before) },
      { head: "", cell: (o) => h("button", { type: "button", class: "second", onclick: act(() => api(`/orders/${o.id}`, { method: "DELETE" })) }, "Cancel") },
    ], p.orders)],
    h("h2", {}, "Holdings"),
    p.holdings.length ? table(holdingColumns, p.holdings)
      : h("p", { class: "panel" }, "You don't hold any shares yet. ", h("a", { href: "#today" }, "See today's suggestions")),
    p.rejected.length > 0 && [h("h2", {}, "Orders that didn't go through"), table([
      { head: "Order", cell: (o) => [o.side === "buy" ? "Buy " : "Sell ", shareLink(o)] },
      { head: "Why", cls: "left", cell: (o) => o.note },
    ], p.rejected)],
    p.trades.length > 0 && [h("h2", {}, "Trades"), table([
      { head: "Date", cell: (t) => date(t.date) },
      { head: "Trade", cls: "left", cell: (t) => [`${t.side === "buy" ? "Bought" : "Sold"} ${count(t.shares)} `, shareLink(t)] },
      { head: "Price", cls: "wide", cell: (t) => money(t.price) },
      { head: "Costs", cls: "wide", cell: (t) => money(t.costs) },
      { head: "Cash", cell: (t) => `${t.cash > 0 ? "+" : ""}${money(t.cash)}` },
    ], p.trades)],
    h("h2", {}, "Start again"),
    h("p", { class: "muted" }, "Clear the practice portfolio and choose a new starting amount."),
    h("button", { type: "button", class: "second", onclick: () => resetAccount(p.starting_cash) }, "Start again"),
  ];
}

const CHECK_STATUS = { ok: "Fine", watch: "Worth a look", waiting: "Not enough yet" };

function limitsForm({ limits }) {
  const field = (id, label, value) => {
    const input = h("input", { id, type: "number", inputmode: "decimal", min: 1, max: 100, step: "any", required: true, value: Number((value * 100).toFixed(2)) });
    return { input, box: h("div", {}, h("label", { for: id }, label), input) };
  };
  const fall = field("max-fall", "Furthest fall from the highest value (%)", limits.max_fall);
  const share = field("max-share", "Most in one share (% of the account)", limits.max_share);
  const form = h("form", { class: "panel limits" }, fall.box, share.box, h("button", { type: "submit" }, "Save limits"));
  const save = act(() => api("/limits", {
    method: "PUT", body: { max_fall: Number(fall.input.value) / 100, max_share: Number(share.input.value) / 100 },
  }));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save({ target: form.querySelector("button") });
  });
  return form;
}

async function habitsPage() {
  const d = await api("/habits");
  const largest = Math.max(0, ...Object.values(d.committed)) / d.value;
  return [
    h("h1", {}, "Your trading habits"),
    h("p", { class: "muted" }, `Worked out from your ${count(d.purchases)} practice ${d.purchases === 1 ? "purchase" : "purchases"} and ${count(d.sales)} ${d.sales === 1 ? "sale" : "sales"}. Gains and losses here are after costs and leave out dividends.`),
    warningList(d.warnings),
    h("div", { class: "stack gap" }, d.checks.map((c) => h("article", { class: "panel check" },
      h("h2", {}, c.title), h("span", { class: `tag ${c.status}` }, CHECK_STATUS[c.status]), h("p", {}, c.text)))),
    h("h2", {}, "Your limits"),
    h("p", { class: "muted" }, "Decide these while you're calm. The app warns you when you get close or go past one, and before you place an order that would. It doesn't stop the order."),
    facts([
      ["Below its highest value now", percent(d.fall)],
      ["Largest share, held or on order", percent(largest)],
    ], "figures"),
    limitsForm(d),
  ];
}

const HOLDS = { 5: "1 week", 20: "1 month", 60: "3 months" };

function scanTable(rows, empty) {
  if (!rows.length) return h("p", { class: "panel" }, empty);
  return table([
    { head: "Share", cell: (r) => [shareLink(r), r.held && h("div", { class: "muted small" }, "You hold this")] },
    { head: "Opened", cell: (r) => change(r.gap) },
    { head: "Closed", cell: (r) => change(r.move) },
    { head: "Last close", cls: "wide", cell: (r) => money(r.price) },
    { head: "Ranking", cell: (r) => place(r.rank) },
  ], rows);
}

function breakoutVerdict(past) {
  const all = past.filter((r) => !r.market_up_only);
  const ahead = all.filter((r) => r.return > r.average_share && r.beat_average > 0.5).length;
  if (ahead === 0) return "On past prices, buying breakouts did no better than owning the average share, so treat this list as shares to read about and not as shares to buy.";
  if (ahead < all.length) return "On past prices, buying breakouts beat the average share over some lengths of time and not others. That is weak evidence.";
  return "On past prices, buying breakouts beat the average share. That may not repeat, so watch how it does from here.";
}

const pastBreakouts = (rows) => table([
  { head: "Sold after", cell: (r) => [HOLDS[r.days], h("div", { class: "muted small" }, `${count(r.count)} breakouts`)] },
  { head: "Average return", cell: (r) => change(r.return, signed(r.return, 2)) },
  { head: "Average share", cell: (r) => change(r.average_share, signed(r.average_share, 2)) },
  { head: "Beat the average share", cell: (r) => percent(r.beat_average, 0) },
], rows);

function alertsSection({ enabled, error }) {
  if (!enabled) return h("p", { class: "muted" }, "Off. New ideas, selling advice and jumps in shares you hold can be sent to your phone through Telegram. The README explains how to set it up.");
  const done = h("span", { class: "muted", role: "status" });
  const button = h("button", { type: "button", class: "second" }, "Send a test message");
  button.addEventListener("click", async () => {
    button.disabled = true;
    done.textContent = "";
    try {
      await api("/alerts/test", { method: "POST" });
      done.textContent = "Sent. Check Telegram.";
    } catch (exc) {
      if (exc.code === 401) return showLogin();
      done.textContent = exc.message;
    }
    button.disabled = false;
  });
  return [
    h("p", { class: "muted" }, "On. You get a Telegram message when something is new, and nothing on quiet days."),
    error && h("p", { class: "caution" }, `The last alert wasn't sent. ${error}`),
    h("div", { class: "row" }, button, done),
  ];
}

async function scanPage() {
  const d = await api("/scan");
  return [
    h("h1", {}, "Jumps and breakouts"),
    h("p", { class: "muted" }, `Unusual moves on ${date(d.prices_date)}, when the ${status.benchmark} ${d.market_up ? "rose" : "didn't rise"}. These are not suggestions to buy.`),
    h("h2", {}, "Breakouts"),
    h("p", { class: "muted" }, `Opened at least ${percent(d.breakout_gap, 0)} up, closed above the day before's highest price, and were already above their 200-day average.`),
    scanTable(d.breakouts, "No breakouts that day."),
    h("h2", {}, "Jumps at the opening"),
    h("p", { class: "muted" }, `Opened at least ${percent(d.gap_size, 0)} away from the last close, up or down. There is usually news behind a move like that, so look it up. Now and then it is only a fault in the free price data.`),
    scanTable(d.gaps, "No share jumped that much."),
    d.past.length > 0 && [
      h("h2", {}, "Do breakouts keep going?"),
      h("p", {}, breakoutVerdict(d.past)),
      h("p", { class: "muted" }, "Every past breakout, bought at the next day's opening price. Tax and the spread are taken off, but not dealing fees. “Average share” is what all the shares did over the same days, with no costs."),
      pastBreakouts(d.past.filter((r) => !r.market_up_only)),
      h("h3", { class: "gap" }, `Only on days the ${status.benchmark} rose`),
      h("p", { class: "muted" }, "Many traders only buy breakouts when the whole market is rising. This checks whether that helps."),
      pastBreakouts(d.past.filter((r) => r.market_up_only)),
    ],
    h("h2", {}, "Alerts on your phone"),
    alertsSection(d.alerts),
  ];
}

async function emergingPage() {
  const d = await api("/emerging");
  return [
    h("h1", {}, "Emerging shares"),
    h("p", { class: "muted" }, `${d.growing} of ${d.companies} smaller UK companies have grown their yearly sales by ${percent(d.growth_needed, 0)} a year or more, on average over up to ${d.growth_years} years, and grew in the latest one. They are in order of price trend, best first.`),
    h("p", { class: "muted" }, "Not all of these are suggestions to buy. ", h("a", { href: "#today" }, "See the ones that are")),
    h("p", {}, emergingEvidence(d)),
    d.shares.length ? table([
      { head: "Share", cell: (r) => [shareLink(r), h("div", { class: "muted small" }, r.sector)] },
      { head: "Sales growth a year", cell: (r) => [change(r.sales_growth, signed(r.sales_growth, 0)), h("div", { class: "muted small" }, `over ${r.growth_years} ${r.growth_years === 1 ? "year" : "years"}`)] },
      { head: "Latest year", cls: "wide", cell: (r) => change(r.latest_growth, signed(r.latest_growth, 0)) },
      { head: "Last close", cls: "wide", cell: (r) => money(r.price) },
      { head: "Share price, year to last month", cls: "wide", cell: (r) => change(r.year_return, signed(r.year_return, 0)) },
      { head: "Ranking", cell: (r) => place(r.rank) },
    ], d.shares) : h("p", { class: "panel" }, "There are no sales figures yet. They are fetched with the next price update."),
    h("p", { class: "muted small gap" }, "Sales can jump because a company bought another one, not because it is doing better. Property companies and investment trusts are left out, because their figures follow the value of what they own."),
  ];
}

async function sharesPage() {
  const rows = await api("/shares");
  const columns = [
    { head: "Share", cell: (r) => [shareLink(r), h("div", { class: "muted small" }, r.sector)] },
    { head: "Last close", cell: (r) => money(r.price) },
    { head: "Day", cls: "wide", cell: (r) => change(r.day_change) },
    { head: "Year to last month", cls: "wide", cell: (r) => change(r.year_return) },
    { head: "Forecast", cell: (r) => signed(r.forecast) },
    { head: "Ranking", cell: (r) => place(r.rank) },
  ];
  const list = h("div", {}, table(columns, rows));
  const filter = (event) => {
    const text = event.target.value.trim().toLowerCase();
    const found = rows.filter((r) => `${r.name} ${r.symbol} ${r.sector}`.toLowerCase().includes(text));
    list.replaceChildren(found.length ? table(columns, found) : h("p", { class: "panel" }, "No shares match that."));
  };
  return [
    h("h1", {}, "All shares, best forecast first"),
    h("p", { class: "muted" }, "The forecast is how far each share is expected to beat or lag the average share over the next three months."),
    h("p", {}, h("a", { href: "#emerging" }, "See emerging shares"), " · ", h("a", { href: "#scan" }, "See the latest jumps and breakouts")),
    h("div", { class: "search" }, h("label", { for: "find" }, "Find a share"), h("input", { id: "find", type: "search", oninput: filter })),
    list,
  ];
}

async function sharePage(symbol) {
  const d = await api(`/shares/${encodeURIComponent(symbol)}`);
  return [
    h("h1", {}, d.name),
    h("p", { class: "muted" }, `${d.symbol} · ${d.sector}`),
    facts([["Last close", money(d.price)], ["Forecast", `${signed(d.forecast)} over 3 months`], ["Ranking", place(d.rank)]], "figures"),
    h("div", { class: "panel" }, lineChart({
      dates: d.chart.map((c) => c[0]), series: [{ name: "Price", values: d.chart.map((c) => c[1]) }],
      format: (v) => money(v), label: `${d.name} closing price over two years`,
    })),
    d.chart_link && h("p", { class: "gap" }, h("a", { href: d.chart_link, target: "_blank", rel: "noopener noreferrer" }, "See live charts and news on TradingView")),
    d.study && [
      h("h2", {}, "Claude's view"),
      h("div", { class: "panel study" },
        h("p", {}, h("strong", {}, `${VIEWS[d.study.view]}. `), d.study.summary),
        h("p", { class: "muted" }, `Conviction ${d.study.conviction} out of 5.`),
        studyDetails(d.study)),
    ],
    h("h2", {}, "Behind the ranking"),
    h("ul", {}, d.reasons.map((r) => h("li", {}, r))),
    d.price !== null && h("button", { type: "button", onclick: () => buy(d) }, "Buy with practice money"),
  ];
}

function growthChart(test, benchmark) {
  return h("div", { class: "panel" }, lineChart({
    dates: test.dates, format: (v) => signed(v - 1, 0), label: "Growth of the suggestions compared with the market",
    series: [
      { name: "Following every suggestion", values: test.strategy },
      { name: benchmark, values: test.benchmark },
      { name: "A little of every share", values: test.average_share },
    ],
  }));
}

const growthTable = (stats, benchmark) => table([
  { head: "", cell: (r) => r.name },
  { head: "Growth a year", cell: (r) => signed(r.yearly_return) },
  { head: "Total growth", cell: (r) => signed(r.total_return, 0) },
  { head: "Worst fall", cell: (r) => signed(r.worst_fall, 0) },
], [
  { name: "Following every suggestion", ...stats.strategy },
  { name: benchmark, ...stats.benchmark },
  { name: "A little of every share", ...stats.average_share },
]);

function emergingTest({ backtest, forecast, benchmark }) {
  const { stats } = backtest;
  return [
    h("h2", {}, "Emerging share ideas tested on past prices"),
    !stats.strategy ? h("p", {}, "There isn't enough history yet to test these.") : [
      h("p", {}, `After costs, following every suggestion since ${date(backtest.dates[0])} would have returned ${signed(stats.strategy.yearly_return)} a year, against ${signed(stats.benchmark.yearly_return)} for a ${benchmark} and ${signed(stats.average_share.yearly_return)} for a little of every smaller company.`),
      h("p", { class: "caution" }, `Treat this as weak evidence. The price source has only four years of sales figures, so the test is short. ${count(backtest.trades)} trades finished and only ${percent(backtest.beat_benchmark, 0)} of them beat the tracker, so the result rests on a few big winners. It also uses today's list of companies, which leaves out ones that failed or shrank.`),
      growthChart(backtest, benchmark),
      h("br"),
      growthTable(stats, benchmark),
      h("p", { class: "muted small gap" }, `${percent(forecast.hit_rate, 0)} of ${count(forecast.past_picks)} top picks beat the average smaller company over three months. A coin toss would get 50%.`),
    ],
  ];
}

function verdict(stats, forecast) {
  if (!stats.strategy) return "There isn't enough price history yet to test the method.";
  const ahead = stats.strategy.yearly_return - stats.average_share.yearly_return;
  const lead = `After costs, following every suggestion would have returned ${signed(stats.strategy.yearly_return)} a year, against ${signed(stats.average_share.yearly_return)} for simply owning a little of every share.`;
  if (ahead <= 0) return `${lead} On this evidence the suggestions don't beat the market, so don't use them with real money.`;
  if (forecast.hit_rate < 0.53) return `${lead} That lead is weak evidence, because the individual forecasts were right only slightly more often than a coin toss.`;
  return `${lead} That is encouraging, but past results often don't repeat, so watch how the live suggestions do.`;
}

const MARKETS = { rising: "Rising", flat: "Flat", falling: "Falling" };
const PICK_STATUS = { waiting: "New", open: "Running", closing: "Selling", closed: "Sold", missed: "Skipped, opened too high" };

function liveRecord(record, benchmark = status.benchmark) {
  if (!record.picks.length) return h("p", { class: "panel" }, "No suggestions yet.");
  return [
    record.closed < record.closed_needed && h("p", { class: "muted" },
      `Too early to judge: ${record.closed} finished so far, and ${record.closed_needed} is the least worth looking at. Even then, luck plays a large part.`),
    record.judged > 0 && facts([
      ["Suggestions bought", String(record.judged)],
      [`Beat the ${benchmark}`, `${record.beat_benchmark} of ${record.judged}`],
      ["Average return", change(record.average_return)],
      [`${benchmark}, same dates`, change(record.average_benchmark)],
    ], "figures"),
    table([
      { head: "Share", cell: shareLink },
      { head: "Suggested", cls: "left wide", cell: (p) => date(p.suggested_on) },
      { head: "Status", cls: "left", cell: (p) => PICK_STATUS[p.status] },
      { head: "Return", cell: (p) => change(p.return) },
      { head: "Tracker, same dates", cell: (p) => change(p.benchmark_return) },
    ], record.picks),
  ];
}

async function recordPage() {
  const { live, claude, claude_enabled: claudeOn, backtest, forecast, emerging } = await api("/performance");
  const { stats } = backtest;
  return [
    h("h1", {}, "Do the suggestions work?"),
    h("h2", {}, "Live suggestions"),
    h("p", { class: "muted" }, "Every suggestion is recorded on the day it's made and can't be changed afterwards. This is the evidence that matters most."),
    (claudeOn || claude.picks.length > 0) && [h("h3", { class: "gap" }, "Claude's ideas"), liveRecord(claude)],
    h("h3", { class: "gap" }, "Price-trend ideas"),
    liveRecord(live),
    emerging && [h("h3", { class: "gap" }, "Emerging share ideas"), liveRecord(emerging.live, emerging.benchmark)],
    h("h2", {}, "Price-trend ideas tested on past prices"),
    claudeOn && h("p", { class: "muted" }, "Claude's ideas aren't tested this way, because Claude may already know what happened to these companies."),
    h("p", {}, verdict(stats, forecast)),
    stats.strategy && [
      growthChart(backtest, status.benchmark),
      h("br"),
      growthTable(stats, status.benchmark),
      backtest.conditions.length > 0 && [
        h("h2", {}, "In different markets"),
        h("p", { class: "muted" }, `The average month, grouped by what the ${status.benchmark} did. Between −1% and +1% counts as flat.`),
        table([
          { head: "Market", cell: (r) => [MARKETS[r.market], h("div", { class: "muted small" }, `${r.months} ${r.months === 1 ? "month" : "months"}`)] },
          { head: "Every suggestion", cell: (r) => change(r.strategy) },
          { head: status.benchmark, cell: (r) => change(r.benchmark) },
          { head: "Every share", cell: (r) => change(r.average_share) },
        ], backtest.conditions),
      ],
      h("h2", {}, "How to read the test"),
      h("ul", {},
        h("li", {}, `Forecasts only ever used prices from before the day they were made. ${percent(forecast.hit_rate, 0)} of ${count(forecast.past_picks)} top picks beat the average share; a coin toss would get 50%.`),
        h("li", {}, `${count(backtest.trades)} finished trades, ${percent(backtest.profitable, 0)} of them profitable after costs.`),
        h("li", {}, "It uses today's list of companies, so shares that did badly and dropped out of the index are missing. That flatters the suggestions and “a little of every share” alike, so compare those two with each other. The tracker fund has no such advantage.")),
    ],
    emerging && emergingTest(emerging),
  ];
}

// ---- Page switching -------------------------------------------------------------------

const pages = { today: todayPage, portfolio: portfolioPage, habits: habitsPage, shares: sharesPage, scan: scanPage, emerging: emergingPage, share: sharePage, record: recordPage };

function act(fn) {
  return async (event) => {
    event.target.disabled = true;
    try { await fn(); await render(); } catch (exc) { event.target.disabled = false; handle(exc); }
  };
}

function handle(exc) {
  if (exc.code === 401) return showLogin();
  if (exc.code === undefined) console.error(exc);
  const text = exc.code === undefined ? "Something went wrong showing this page." : exc.message;
  notice.append(h("div", {}, text));
}

function showNotices() {
  const lines = [];
  if (status.demo) lines.push("Demo: these prices are made up. Set TB_PROVIDER=yahoo to use real ones.");
  if (status.refreshing) {
    lines.push(["Updating prices ", h("progress", { max: 1, value: status.progress, "aria-label": "Updating prices" })]);
  } else if (status.error) {
    lines.push([status.error, " ", h("button", { type: "button", class: "quiet", onclick: act(() => api("/refresh", { method: "POST" })) }, "Try now")]);
  }
  notice.replaceChildren(...lines.map((l) => h("div", {}, l)));
}

async function loadStatus() {
  const before = status;
  status = await api("/status");
  showNotices();
  clearTimeout(pollTimer);
  const busy = status.refreshing || !status.ready;
  pollTimer = setTimeout(poll, busy ? 3000 : 60000);
  return before && (before.ready !== status.ready || (before.refreshing && !status.refreshing)
    || before.prices_date !== status.prices_date);
}

async function poll() {
  try {
    // Don't redraw underneath someone filling in a form.
    if (await loadStatus() && !dialog.open) await draw();
  } catch (exc) {
    if (exc.code === 401) showLogin();
    else pollTimer = setTimeout(poll, 10000);
  }
}

let drawing = 0;
async function draw() {
  const turn = ++drawing;
  const [name, arg] = location.hash.slice(1).split("/");
  const page = pages[name] ? name : "today";
  for (const link of header.querySelectorAll("nav a")) {
    const on = link.hash === `#${{ share: "shares", scan: "shares", emerging: "shares", habits: "portfolio" }[page] ?? page}`;
    if (on) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
  }
  const content = status.ready
    ? await pages[page](arg && decodeURIComponent(arg))
    : [h("h1", {}, "Getting prices"), h("p", { class: "muted" }, "The first download covers ten years of prices and takes a few minutes. This page will update by itself.")];
  if (turn !== drawing) return;
  header.hidden = false;
  view.replaceChildren(...content.flat(Infinity).filter(Boolean));
}

async function render() {
  try { await loadStatus(); await draw(); } catch (exc) { handle(exc); }
}

function showLogin() {
  clearTimeout(pollTimer);
  localStorage.removeItem(TOKEN);
  if (dialog.open) dialog.close();
  header.hidden = true;
  notice.replaceChildren();
  const error = h("p", { class: "error", role: "alert", hidden: true });
  const input = h("input", { id: "password", type: "password", autocomplete: "current-password", required: true });
  const form = h("form", { class: "login panel" },
    h("div", { class: "brand", "aria-hidden": "true" }, [...header.querySelector(".brand").cloneNode(true).children]),
    h("h1", {}, "TradingBridge"), h("br"),
    h("label", { for: "password" }, "Password"), input, error,
    h("div", { class: "row" }, h("button", { type: "submit" }, "Sign in")));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const { token } = await api("/login", { method: "POST", body: { password: input.value } });
      localStorage.setItem(TOKEN, token);
      await render();
    } catch (exc) {
      error.textContent = exc.message;
      error.hidden = false;
      input.select();
    }
  });
  view.replaceChildren(form);
  input.focus();
}

document.getElementById("sign-out").addEventListener("click", async () => {
  await api("/logout", { method: "POST" }).catch(() => {});
  showLogin();
});
addEventListener("hashchange", async () => {
  if (!localStorage.getItem(TOKEN)) return;
  await render();
  scrollTo(0, 0);
  view.focus({ preventScroll: true });
});

if (localStorage.getItem(TOKEN)) render(); else showLogin();
