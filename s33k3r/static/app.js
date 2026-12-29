// s33k3r glass terminal. Plain JS, reads the bot's own API. Every number on screen comes from the bot.
"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const get = async url => { const r = await fetch(url); if (!r.ok) throw new Error(r.status); return r.json(); };
const TZ = -new Date().getTimezoneOffset() * 60;                     // chart shows local time
const NAMES = {btc: "Bitcoin", eth: "Ethereum", sol: "Solana", xrp: "XRP", doge: "Dogecoin", bnb: "BNB", hype: "Hyperliquid"};

// ---------------------------------------------------------------- grade-A alerts
let alertsOn = localStorage.getItem("s33k3r_alerts") === "1";
let lastTakeTicker = null;
function beep(){
  try { const a = new (window.AudioContext || window.webkitAudioContext)(), o = a.createOscillator(), g = a.createGain();
    o.connect(g); g.connect(a.destination); o.type = "sine"; o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, a.currentTime); g.gain.exponentialRampToValueAtTime(0.3, a.currentTime + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + 0.5); o.start(); o.stop(a.currentTime + 0.55);
  } catch (e) { /* audio unavailable */ }
}
function notify(title, body){
  if (window.Notification && Notification.permission === "granted"){ try { new Notification(title, {body}); } catch (e) {} }
}
function paintAlertBtn(){ const b = $("alertBtn"); if (!b) return;
  b.textContent = alertsOn ? "Alerts are on" : "Alert me on grade A"; b.setAttribute("aria-pressed", String(alertsOn)); b.classList.toggle("on", alertsOn); }
document.addEventListener("click", e => {
  if (e.target && e.target.id === "alertBtn"){
    alertsOn = !alertsOn; localStorage.setItem("s33k3r_alerts", alertsOn ? "1" : "0");
    if (alertsOn){ if (window.Notification && Notification.permission === "default") Notification.requestPermission(); beep(); }
    paintAlertBtn();
  }
});

// ---------------------------------------------------------------- formatting
let PDP = 2;                                                         // decimals for this coin's price
const priceDp = p => p >= 1000 ? 2 : p >= 10 ? 3 : 5;
const usd = v => v == null ? "–" : "$" + v.toLocaleString("en-US", {minimumFractionDigits: PDP, maximumFractionDigits: PDP});
const dollars = v => v == null ? "–" : "$" + v.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2});
const cents = v => v == null ? "–" : Math.round(v * 100) + "¢";
// Number rules (one format everywhere):
//   per-contract results & edges  sc()    → +4.9¢ / −2.8¢   (always signed, 1 decimal)
//   totals                         money() → +$1.03 / −48¢   (signed; dollars once it's $1 or more)
//   prices                         cents() → 52¢             (never signed)
//   odds                           pct()   → 54%
//   plain signed numbers           sgn()   → +8.16 / −0.12   (sign, no arrow; arrows mean direction only)
//   times                          clock() for rounds, ago() for logs and data age
const sc = (v, d = 1) => v == null ? "–" : (v >= 0 ? "+" : "−") + Math.abs(v * 100).toFixed(d) + "¢";
const money = v => v == null ? "–" : Math.abs(v) >= 1 ? (v >= 0 ? "+" : "−") + "$" + Math.abs(v).toFixed(2) : (v >= 0 ? "+" : "−") + Math.abs(v * 100).toFixed(0) + "¢";
const sgn = (v, d = 2) => v == null ? "–" : (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(d);
const ago = ts => { if (ts == null) return "–"; const s = Math.max(0, Date.now() / 1000 - ts);
  return s < 60 ? Math.round(s) + "s ago" : s < 3600 ? Math.round(s / 60) + "m ago" : s < 86400 ? Math.round(s / 3600) + "h ago" : Math.round(s / 86400) + "d ago"; };
const age = s => s == null ? "–" : s < 60 ? Math.round(s) + "s" : s < 3600 ? Math.round(s / 60) + "m" : Math.round(s / 3600) + "h";
const pct = v => v == null ? "–" : Math.round(v * 100) + "%";
const cls = v => v == null ? "" : v >= 0 ? "up" : "down";
const clock = ts => new Date(ts * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"});
const clockS = ts => new Date(ts * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit", second: "2-digit"});
// numbers that move: only the digits that changed roll, tinted by direction for a moment
const rolled = {};
function rollText(id, text, val){
  const e = $(id), was = rolled[id]; if (!e) return;
  if (was && was.text === text) return;
  rolled[id] = {text, val};
  if (!was || val == null || was.val == null || was.text.length !== text.length){ e.textContent = text; return; }
  e.innerHTML = `<span class="sr">${esc(text)}</span><span class="roll ${val >= was.val ? "rise" : "fall"}" aria-hidden="true">${[...text].map((ch, i) => `<span${ch !== was.text[i] ? ' class="chg"' : ""}>${esc(ch)}</span>`).join("")}</span>`;
}
const setText = (id, t, c) => { const e = $(id); if (!e) return; e.textContent = t; if (c !== undefined) e.className = c; };

// ---------------------------------------------------------------- pages
const PAGES = ["live", "markets", "charts", "practice", "portfolio", "strategies", "proof", "backtests"];
let pageNow = null;
function moveNav(){                         // slide the highlight under the current page's name
  const a = document.querySelector("nav a.on"), i = document.querySelector(".navind"); if (!a || !i) return;
  i.style.transform = `translate(${a.offsetLeft}px,${a.offsetTop}px)`; i.style.width = a.offsetWidth + "px"; i.style.height = a.offsetHeight + "px";
}
window.addEventListener("resize", moveNav);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(moveNav);
// Owl sweep: a violet line uncovers the new page while the owl's eyes light up. Visual only: the page is
// usable at once. Skipped on first load, for people who ask for less motion, and while a grade-A call is
// live, when nothing should sit between you and the entry price.
function sweep(){
  const el = $("sweep"), m = document.querySelector("main");
  if (!el || (S && S.headline && S.headline.take) || matchMedia("(prefers-reduced-motion:reduce)").matches) return;
  const pg = document.querySelector(".page.on"), r = pg.getBoundingClientRect(), t = el.firstElementChild;
  t.style.left = r.left + "px"; t.style.width = r.width + "px"; t.style.top = document.querySelector("header").offsetHeight + "px";
  el.classList.remove("go"); m.classList.remove("wipe"); void el.offsetWidth;
  el.classList.add("go"); m.classList.add("wipe");
  clearTimeout(sweep.t); sweep.t = setTimeout(() => { el.classList.remove("go"); m.classList.remove("wipe"); }, 1050);
}
function route(){
  const p = PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : "live";
  document.querySelectorAll(".page").forEach(s => s.classList.toggle("on", s.dataset.page === p));
  document.querySelectorAll("nav a").forEach(a => { const on = a.dataset.nav === p; a.classList.toggle("on", on); on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"); });
  moveNav();
  if (pageNow && pageNow !== p) { window.scrollTo(0, 0); sweep(); }
  pageNow = p;
  document.body.classList.add("enter"); clearTimeout(route.t); route.t = setTimeout(() => document.body.classList.remove("enter"), 1600);   // bars grow once when a page opens
  if (window.deskRoute) deskRoute(p);
  if (p === "portfolio") loadMonth();
  if (p === "strategies") loadStrategies();
  if (p === "backtests") loadBacktests();
  if (p === "proof") loadProof();
  if (p === "live" && chart) setTimeout(fitChart, 0);
}
window.addEventListener("hashchange", route);

// ---------------------------------------------------------------- plain English
// Engine notes are written for debugging. This turns them into short sentences for the dashboard,
// and pulls setup problems out into one banner instead of repeating them in every panel.
const SIDE = {YES: "UP", NO: "DOWN"};
function human(n){
  if (!n) return "";
  let s = String(n);
  if (/no trained blend yet/.test(s)) return "The model needs training first. See the note at the top.";
  if (/^not proven yet/.test(s)) return "Watch only until it's proven live.";
  s = s.replace(/^(YES|NO) ([+−-]?[\d.]+¢) skipped: /, (_, side, e) => `${SIDE[side]} has ${e} edge but `);
  s = s.replace(/price (\d+)¢ outside (\d+)–(\d+)¢/, "the price ($1¢) is outside its $2–$3¢ range")
       .replace(/spread (\d+)¢ too wide/, "the spread ($1¢) is too wide")
       .replace(/start price is our estimate, needs ([+\d]+)¢/, "the start price is only an estimate (needs $1¢ edge)")
       .replace(/^outside its time window.*$/, "It's outside the minutes this strategy trades in.")
       .replace(/^no side has enough edge$/, "Neither side has enough edge after fees.")
       .replace(/^missing or old data$/, "Prices are missing or stale.")
       .replace(/^moved ([+−-][\d.]+%), needs ≥ ([\d.]+%)$/, "Price moved $1; needs at least $2.");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
function setupIssues(){
  const out = [];
  if ((S.strategies || []).some(x => (x.notes || []).some(n => /no trained blend yet/.test(n))))
    out.push({id: "blend", title: "Train the model", text: "Early blend needs a trained model before it can make calls.", cmd: "s33k blend"});
  const ix = (S.index || {}).status || "";
  if (/needs your Kalshi key/.test(ix))
    out.push({id: "key", title: "Connect your Kalshi key", text: "Prices then come from the BRTI index Kalshi settles on.", link: "#portfolio"});
  return out;
}
function renderSetup(){
  const el = $("setupBar"); if (!el) return;
  let hid = {}; try { hid = JSON.parse(sessionStorage.getItem("s33k3r_setup_hide") || "{}"); } catch (e) {}
  const items = setupIssues().filter(x => !hid[x.id]);
  el.hidden = !items.length;
  if (!items.length) return;
  const sig = items.map(x => x.id).join(",");
  if (el.dataset.sig === sig) return;
  el.dataset.sig = sig;
  el.innerHTML = items.map(x => `<span class="setup-item"><b>${esc(x.title)}</b> <span class="dim">${esc(x.text)}</span>
      ${x.cmd ? `<code>${esc(x.cmd)}</code>` : ""}${x.link ? `<a href="${x.link}">Show me how</a>` : ""}</span>`).join("")
    + `<span class="grow"></span><button type="button" class="setup-x" aria-label="Hide this note for now">Hide</button>`;
  el.querySelector(".setup-x").onclick = () => { items.forEach(x => hid[x.id] = 1);
    try { sessionStorage.setItem("s33k3r_setup_hide", JSON.stringify(hid)); } catch (e) {} el.hidden = true; };
}

// ================================================================= LIVE
let S = null, clockBase = null, calls = null, lastOk = 0;
async function pollState(){
  try { S = await get("/api/state"); } catch (e) { setDot("stBot", "bad"); checkStale(); return; }
  lastOk = Date.now() / 1000;
  if (S.tick && S.tick.btc) PDP = priceDp(S.tick.btc);
  clockBase = S.market ? {close: S.market.close_ts, open: S.market.open_ts, at: Date.now() / 1000, now: S.now} : null;
  renderHeader(); renderLive(); renderSetup(); renderMoments(); if (window.deskState) deskState();
  if (document.body.classList.contains("loading")){ document.body.classList.remove("loading"); hideSplash(); }
}
function setDot(id, kind){ $(id).className = "dot " + (kind || ""); }
function renderHeader(){
  setText("coin", NAMES[S.coin] || S.coin); setText("coinNow", NAMES[S.coin] || S.coin);
  setDot("stKalshi", S.kalshi_age == null ? "bad" : S.kalshi_age < 15 ? "ok" : "warn");
  setDot("stBot", S.price_age == null ? "bad" : S.price_age < 10 ? "ok" : "warn");
  const ix = S.index || {};
  setDot("stIndex", ix.status === "live" ? "ok" : ix.status === "off" ? "" : "warn");
  setText("stIndexTxt", (ix.id || "Index") + (ix.status === "live" ? "" : ix.status === "off" ? " off" : " needs a key"));
  setText("stKalshiAge", age(S.kalshi_age), "age " + (S.kalshi_age == null || S.kalshi_age >= 30 ? "bad" : S.kalshi_age >= 15 ? "warn" : ""));
  setText("stPriceAge", age(S.price_age), "age " + (S.price_age == null || S.price_age >= 15 ? "bad" : S.price_age >= 10 ? "warn" : ""));
  checkStale();
}
// A trading screen must never quietly show old numbers: dim everything and say why.
function checkStale(){
  const now = Date.now() / 1000, gone = lastOk && now - lastOk > 10;
  let msg = "";
  if (!lastOk && S === null) msg = "";
  else if (gone) msg = `Can't reach the bot. Last update ${age(now - lastOk)} ago. To check it, run: s33k status`;
  else if (S && S.price_age != null && S.price_age > 15) msg = `Prices are old. Last exchange price ${age(S.price_age)} ago. Numbers below may be out of date.`;
  else if (S && S.kalshi_age != null && S.kalshi_age > 30) msg = `Kalshi's prices are old. Last quote ${age(S.kalshi_age)} ago. Odds and edges may be out of date.`;
  document.body.classList.toggle("stale", !!msg);
  const el = $("staleBar"); if (!el) return;
  el.hidden = !msg; if (msg && el.textContent !== msg) el.textContent = msg;
}

function bestCall(){
  // the call to show: a strategy saying UP/DOWN beats one waiting; proven strategies before watch-only ones
  const on = (S.strategies || []).filter(s => s.active);
  const isWatch = s => (s.notes || []).some(n => n.startsWith("not proven"));
  const firing = on.filter(s => s.signal === "YES" || s.signal === "NO");
  const pick = firing.find(s => !isWatch(s)) || firing[0];
  if (pick) return {s: pick, watch: isWatch(pick)};
  return {s: on.find(s => s.id === S.primary) || on[0], watch: false, none: true};
}

// Has the grade-A edge gone quiet? Read from the backtest's month-by-month table, so the page never oversells it.
function fade(){
  const ms = (((BLEND || {}).strategy_check || {}).by_month || []), n = a => a.reduce((t, m) => t + ((m.grade_a || {}).n || 0), 0);
  if (ms.length < 6) return null;
  const total = n(ms), recent = n(ms.slice(-3));
  return {total, recent, quiet: total >= 50 && recent < total * .08};
}
const flipWord = f => f > .4 ? "high" : f > .2 ? "medium" : "low";
function renderLive(){
  const t = S.tick || {}, m = S.market;
  const coin = NAMES[S.coin] || S.coin;
  setText("chartTitle", coin + " price");
  if (!m || t.strike == null){
    setText("callTitle", "Waiting for a round"); setText("callWhy", m ? "Kalshi hasn't posted this round's target yet." : "The bot is starting up, or Kalshi has no open round right now.");
    return;
  }
  setText("trOpen", clock(m.open_ts)); setText("trClose", clock(m.close_ts));
  setText("tgEst", S.strike_source === "kalshi" ? "" : S.strike_source === "cf index avg" ? "from the BRTI index" : "our estimate for now");
  setText("tgTarget", usd(t.strike));
  if ($("chartEmpty") && t.btc != null) $("chartEmpty").hidden = true;
  rollText("tgNow", usd(t.btc), t.btc);
  const dist = t.btc != null ? t.btc - t.strike : null;
  setText("tgDist", dist == null ? "–" : (dist >= 0 ? "▲ " : "▼ ") + usd(Math.abs(dist)) + (dist >= 0 ? " above" : " below"), "sub " + cls(dist));
  const tm = (t.ind || {}).typical_move;
  if (tm && dist != null){
    setText("railLo", "−" + usdAxis(tm)); setText("railHi", "+" + usdAxis(tm));
    $("railMe").style.left = Math.max(3, Math.min(97, 50 + dist / (2 * tm) * 100)) + "%";
    const r = Math.abs(dist) / tm, side = dist >= 0 ? "UP" : "DOWN";
    setText("railText", (r < .3 ? `Not safe. ${side} is barely ahead, so it's close to a coin flip.` : r < 1 ? `${side} is ahead, but a normal move could still flip it.` : `${side} has a strong lead.`)
      + ` The bar shows a normal move for the time left.`);
  }
  // the call: the Early blend "headline" drives it. Only grade-A early calls light the stage up.
  const H = S.headline, sig = H && H.signal, firing = sig === "YES" || sig === "NO", take = !!(H && H.take), word = sig === "YES" ? "UP" : "DOWN";
  let title, why = "", grade = H ? H.grade : null;
  const f = fade(), C = S.call && S.call.side ? S.call : null;
  if (take){
    title = `Grade A: ${word}`;
    why = f && f.quiet ? `Watch only. These made +5¢ a contract over the full-year test, but only ${f.recent} of ${f.total} came in the last 3 months.`
      : "Watch only until it's proven live. These made about +5¢ a contract in the full-year test.";
  } else if (C){                                                     // the call stays up until the round ends
    title = `${C.grade === "A" ? "Grade A" : "Called"}: ${C.side === "YES" ? "UP" : "DOWN"}`; grade = C.grade;
    why = C.grade === "A" ? "This round's call. Watch only until it's proven live." : "This round's call. It isn't grade A, so the bot is only watching it.";
  } else if (H && firing){
    title = `Leaning ${word}`; why = `${grade ? "Grade " + grade + ", so the" : "The"} bot is only watching this one. It acts on grade A.`;
  } else if (H && sig === "STALE"){ title = "Prices are old"; why = "No fresh prices right now, so there's no call."; }
  else if (H){
    const n = clockBase ? clockBase.close - (clockBase.now + (Date.now() / 1000 - clockBase.at)) : 0, w = DL && DL.window;
    const missed = w && n < w[0];
    title = missed ? "No call this round" : "Waiting for grade A";
    why = missed ? "The bot only enters early in a round, and nothing was good enough. Next chance is the next round."
      : w && n > w[1] ? `The bot starts looking at ${clock(clockBase.close - w[1])}, once the round settles in.`
      : human((H.notes || [])[0]) || "The bot is checking prices. It only enters in the violet minutes below.";
    if (/no trained blend/.test((H.notes || [])[0] || "")) why = human(H.notes[0]);
  } else {
    const {s, watch, none} = bestCall(), sg = s && s.signal; grade = s && s.grade;
    if (!s) { title = "No strategy is on"; why = "Turn one on in Strategies."; }
    else if (sg === "STALE") { title = "Prices are old"; why = "The bot can't see fresh prices, so it won't make a call."; }
    else if (none) { title = sg === "WAIT" ? "Waiting" : "Stay out this round"; why = human((s.notes || [])[0]) || reasonFor(s, t); }
    else { title = (sg === "YES" ? "UP" : "DOWN") + " looks good";
      why = `${s.name}: edge ${sc(sg === "YES" ? s.edge_yes : s.edge_no)} after fees.` + (watch ? " Not proven yet, so watch only." : ""); }
  }
  setText("callTitle", title); setText("callWhy", why);
  $("callCard").classList.toggle("take", take);
  const cg = $("callGrade");
  cg.hidden = !grade; if (grade){ cg.textContent = grade; cg.className = "grade " + grade.toLowerCase(); }
  $("callCard").classList.toggle("called", !!C || take);
  $("callBox").hidden = !C || take; $("callVerdict").hidden = !C;
  if (C){
    const w = C.side === "YES" ? "UP" : "DOWN", now = cents(C.now_ask);
    setText("cbAt", clock(C.opened_ts)); setText("cbPrice", cents(C.price)); setText("cbPays", C.pays.toFixed(2) + "x"); setText("cbChance", pct(C.chance));
    rollText("cbNow", cents(C.now_ask), C.now_ask);
    setText("callVerdict", ({none: `Nobody is selling ${w} right now.`, late: `Too late to buy. ${w} costs ${now} now, and it only made sense at ${cents(C.max_price)} or less.`,
      open: `${w} costs ${now} now. The call still holds at ${cents(C.max_price)} or less.`,
      passed: `The moment to buy has passed. ${w} costs ${now} now` + (C.chance == null ? "." : `, and the bot gives it a ${pct(C.chance)} chance.`)})[C.status], "cv" + (C.status === "open" ? "" : " late"));
  }
  $("takeBox").hidden = !take;
  if (take){
    setText("tbMax", cents(H.max_price)); setText("tbLimit", cents(H.maker_price)); setText("tbAsk", cents(H.taker_price));
    setText("tbLimitEdge", H.maker_edge == null ? "" : sc(H.maker_edge) + " edge, may not fill"); setText("tbAskEdge", H.edge == null ? "" : sc(H.edge) + " edge");
  }
  const mt = $("makerTip");
  mt.hidden = !( !take && !C && firing && H.maker_price != null );
  if (!mt.hidden) mt.textContent = `A limit order at ${cents(H.maker_price)} has ${sc(H.maker_edge)} edge. Buying now at ${cents(H.taker_price)} has ${sc(H.edge)}. A limit order may not fill.`;
  if (take && m.ticker !== lastTakeTicker){ lastTakeTicker = m.ticker;      // alert once per round
    if (alertsOn){ beep(); notify(`s33k3r: grade-A call, ${word}`, `Limit about ${cents(H.maker_price != null ? H.maker_price : H.taker_price)}. Watch only until proven.`); } }
  // costs vs worth
  const o = t.p_fair;
  setText("upAsk", cents(t.yes_ask)); setText("dnAsk", cents(t.no_ask));
  setText("upP", cents(o)); setText("dnP", o == null ? "–" : cents(1 - o));
  setText("upEdge", sc(t.edge_yes), "num " + cls(t.edge_yes)); setText("dnEdge", sc(t.edge_no), "num " + cls(t.edge_no));
  const flip = o == null ? null : Math.min(o, 1 - o);
  $("callFlip").hidden = flip == null;
  if (flip != null) setText("callFlipN", `${pct(flip)}, ${flipWord(flip)}`, flip > .4 ? "warn" : "");
  // signals
  const tr = S.trends || {};
  $("dTrend").innerHTML = ["1m", "3m", "5m", "15m"].map(k => { const v = tr[k];
    return `<span class="${v === "up" ? "up" : v === "down" ? "down" : "dim"}">${k} ${v === "up" ? "▲" : v === "down" ? "▼" : v === "flat" ? "flat" : "–"}</span>`; }).join("");
  const ind = t.ind || {};
  setText("dRsi", ind.rsi == null ? "–" : ind.rsi.toFixed(1) + (ind.rsi >= 70 ? ", high" : ind.rsi <= 30 ? ", low" : ", neutral"));
  setText("dMacd", sgn(S.macd_hist), cls(S.macd_hist));
  const vv = ind.vs_vwap != null && t.btc ? ind.vs_vwap / t.btc : null;
  setText("dVwap", vv == null ? "–" : sgn(vv * 100, 3) + "%", cls(vv));
  const b = S.book;
  if (b && b.yes && b.no){
    const dy = b.yes.reduce((a, r) => a + r[1], 0), dn = b.no.reduce((a, r) => a + r[1], 0), share = dy / Math.max(dy + dn, 1);
    setText("dBook", share > .6 ? `▲ ${Math.round(share * 100)}% UP` : share < .4 ? `▼ ${Math.round((1 - share) * 100)}% DOWN` : "Balanced", share > .6 ? "up" : share < .4 ? "down" : "");
  } else setText("dBook", "–", "");
  const fl = S.flow;
  if (fl && fl.yes_share != null) setText("dFlow", `${Math.round(fl.yes_share * 100)}% UP of ${fl.trades}`, fl.yes_share > .58 ? "up" : fl.yes_share < .42 ? "down" : "");
  else setText("dFlow", fl ? `${fl.trades || 0}` : "–");
  setText("dSrc", t.price_source === "cf index" ? `Price from ${S.index.id || "the index"}, which Kalshi settles on.` : `Price is the middle of ${Object.keys(t.btc_sources || {}).length} exchanges.`);
  setText("dRec", `Saved for testing: ${(S.flow_rows || 0).toLocaleString()} trade records, ${(S.book_rows || 0).toLocaleString()} order books.`);
  // strategies right now
  const all = S.strategies || [], offNames = all.filter(x => !x.active).map(x => x.name);
  setText("sCount", offNames.length ? "Turned off: " + offNames.join(", ") : "");
  const rec = Object.fromEntries(((calls && calls.strategies) || []).map(x => [x.id, x]));
  $("sGrid").innerHTML = all.filter(x => x.active).map(x => {
    const fire = x.signal === "YES" || x.signal === "NO", st = stateOf(x), r = rec[x.id] || {};
    const note = human((x.notes || []).filter(n => !n.startsWith("not proven"))[0])
      || (fire ? `Edge ${sc(x.signal === "YES" ? x.edge_yes : x.edge_no)} after fees.` : human(reasonFor(x, {}).replace(x.name + ": ", "")));
    return `<tr><th scope="row">${esc(x.name)} ${x.id === "early_blend" ? '<span class="tag main">main signal</span>' : ""}</th>
      <td class="${st[0]}">${st[1]} ${fire && x.grade ? gradeTag(x.grade) : ""}</td><td class="why">${esc(note)}</td>
      <td class="num">${recordText(r)}</td></tr>`;
  }).join("") || '<tr><td colspan="4" class="dim">Nothing is on, so the bot makes no calls.</td></tr>';
}
const gradeTag = g => `<span class="grade xs ${g.toLowerCase()}">${g}</span>`;
const recordText = r => r.calls ? `${r.right} of ${r.calls} right, <span class="${cls(r.per_contract)}">${sc(r.per_contract)}</span>` : '<span class="dim3">No calls yet</span>';
const stateOf = L => L.signal === "YES" ? ["up", "▲ UP"] : L.signal === "NO" ? ["down", "▼ DOWN"] : L.signal === "WAIT" ? ["dim", "Waiting"] : L.signal === "STALE" ? ["warn", "Old prices"] : L.signal ? ["dim", "No trade"] : ["dim3", "–"];

function reasonFor(s, t){
  // fill in when a strategy says "no trade" without a note: compare the best edge with what it needs
  if (s.signal === "WAIT") return `${s.name}: not in its time window this round.`;
  const best = Math.max(s.edge_yes ?? -9, s.edge_no ?? -9), need = s.id === S.primary ? (S.settings || {}).min_edge : null;
  if (best > -9 && need != null) return `${s.name}: best edge ${sc(best)} after fees, needs ${Math.round(need * 100)}¢.`;
  if (best > -9) return `${s.name}: best edge ${sc(best)} after fees, not enough for its rules.`;
  return `${s.name}: no side has enough edge after fees.`;
}

// the round as 15 one-minute blocks; the violet ones are the only minutes the bot may enter
function buildTrack(open, close){
  const w = (DL && DL.window) || null, key = open + "/" + (w || ""), el = $("blocks"); if (el.dataset.key === key) return;
  el.dataset.key = key; const span = (close - open) / 15;
  el.innerHTML = Array.from({length: 15}, (_, i) => { const mid = close - open - (i + .5) * span; return `<i class="${w && mid >= w[0] && mid <= w[1] ? "in" : ""}"></i>`; }).join("");
  if (w){ const e = $("trEntry"); e.textContent = `Bot can enter ${clock(close - w[1])} to ${clock(close - w[0])}`; e.style.setProperty("--x", 100 * (1 - w[1] / (close - open)) + "%"); }
}
const mmss = s => Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
function tickClock(){
  if (!clockBase) return;
  const now = clockBase.now + (Date.now() / 1000 - clockBase.at);
  const left = Math.max(0, clockBase.close - now), span = Math.max(60, clockBase.close - clockBase.open);
  buildTrack(clockBase.open, clockBase.close);
  setText("ringTime", mmss(left), left < 120 ? "warn" : "");
  const done = (span - left) / span * 15;
  [...$("blocks").children].forEach((b, i) => b.style.setProperty("--f", Math.max(0, Math.min(1, done - i)).toFixed(3)));
  $("track").style.setProperty("--late", Math.round(100 * Math.max(0, Math.min(1, (120 - left) / 60))) + "%");   // grey turns amber over the last 2 minutes
  $("track").setAttribute("aria-label", `${Math.ceil(left / 60)} minutes left in this round`);
  const H = S && S.headline;
  if (H && H.take && H.window_end_ts){ const wl = Math.max(0, H.window_end_ts - now); setText("tbWin", wl > 0 ? mmss(wl) : "closed", wl < 30 ? "warn" : ""); }
}

async function pollCalls(){
  try { calls = await get("/api/calls"); } catch (e) { return; }
  const d = calls.today || {}, none = '<span class="dim3">None yet</span>';
  const put = (id, h) => { $(id).innerHTML = h; };
  put("cdResult", d.calls ? `<span class="${cls(d.total_per_contract)}">${money(d.total_per_contract)}</span>` : none);
  put("cdRight", d.calls ? `${d.right} of ${d.calls}` : none); put("cdPrice", d.avg_price == null ? none : cents(d.avg_price)); put("cdAll", recordText(calls));
  const bg = calls.by_grade || {};
  put("cdGrades", ["A", "B", "C"].filter(g => (bg[g] || {}).calls).map(g => `<div class="kv"><span>${gradeTag(g)}&ensp;all time</span><span>${recordText(bg[g])}</span></div>`).join(""));
  const w = (calls.watch || {}).all || {};
  setText("wNote", w.calls ? `Grade A live so far: ${w.right} of ${w.calls} right, ${sc(w.per_contract)} each.` : "No grade-A call has settled live yet.");
}

// ---------------------------------------------------------------- chart
// Two stacked panes on ONE time grid: price against the target, and the chance of UP underneath.
// Colours: green/red = above/below the target, white = the target, violet = the bot, lavender-grey = levels.
const CC = {up: "#46D79F", down: "#FF8290", bot: "#A78EFF", target: "#F1EDFB", level: "#C9C0E2", text: "#BDB4D8", dim: "#9A90BB", ground: "#181229"};
const MONO = "Archivo, system-ui, sans-serif";
let chart = null, oddsC = null, tf = "15m", lastRound = null, CD = null;      // CD = what is drawn right now
let gridS, ogridS, anchorS, targetS, candleS, kalshiS, botS, roundS = [];
const layers = {levels: true, range: true, odds: true};
try { Object.assign(layers, JSON.parse(localStorage.getItem("s33k3r_layers") || "{}")); } catch (e) {}
const usdAxis = v => v == null ? "–" : PDP === 2 ? "$" + Math.round(v).toLocaleString("en-US") : usd(v);
const distUsd = v => v == null ? "–" : (v >= 0 ? "+" : "−") + usdAxis(Math.abs(v));

// custom drawing: level zones, likely range, round columns, entry window
const overlay = {
  attached(p){ this.ask = p.requestUpdate; }, detached(){ this.ask = null; }, updateAllViews(){},
  paneViews(){ return [
    {zOrder: () => "bottom", renderer: () => ({draw: t => t.useMediaCoordinateSpace(({context: c, mediaSize: z}) => CD && drawUnder(c, z))})},
    {zOrder: () => "top", renderer: () => ({draw: t => t.useMediaCoordinateSpace(({context: c, mediaSize: z}) => CD && drawOver(c, z))})}]; },
};
const xAt = t => { const g = Math.round((t - CD.from) / CD.step), x = chart.timeScale().logicalToCoordinate(g); return x; };
const yAt = v => anchorS.priceToCoordinate(v);
function drawUnder(c, z){
  c.save();
  for (const r of CD.rounds){                                       // round columns
    const a = xAt(r.open), b = xAt(r.close); if (a == null || b == null) continue;
    if (r.result) { c.fillStyle = r.result === "yes" ? "rgba(70,215,159,.028)" : "rgba(255,130,144,.028)"; c.fillRect(a, 0, b - a, z.height); }
    if (CD.view !== "15m"){ c.strokeStyle = "rgba(154,144,187,.12)"; c.lineWidth = 1; c.beginPath(); c.moveTo(Math.round(a) + .5, 0); c.lineTo(Math.round(a) + .5, z.height); c.stroke(); }
    const y = r.result ? yAt(r.strike) : null;                      // each settled round keeps its own target
    if (y != null){ c.strokeStyle = "rgba(244,242,255,.4)"; c.lineWidth = 1; c.beginPath(); c.moveTo(a, y); c.lineTo(b, y); c.stroke(); }
  }
  if (layers.range && CD.cone.length > 1){                          // where price is likely to be until the close
    const pts = CD.cone.map(p => [xAt(p.t), yAt(p.u), yAt(p.l)]).filter(p => p.every(v => v != null));
    if (pts.length > 1){
      c.beginPath(); pts.forEach((p, i) => i ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]));
      pts.slice().reverse().forEach(p => c.lineTo(p[0], p[2])); c.closePath();
      c.fillStyle = "rgba(167,142,255,.085)"; c.fill();
      c.strokeStyle = "rgba(167,142,255,.38)"; c.lineWidth = 1; c.setLineDash([2, 4]);
      for (const k of [1, 2]){ c.beginPath(); pts.forEach((p, i) => i ? c.lineTo(p[0], p[k]) : c.moveTo(p[0], p[k])); c.stroke(); }
      c.setLineDash([]);
    }
  }
  if (layers.levels) for (const l of CD.levels){                    // level zones: as thick as the turns were spread
    const y1 = yAt(l.high), y2 = yAt(l.low), y = yAt(l.price); if (y == null || y < 0 || y > z.height) continue;
    const real = l.kind === "level", h = Math.max(3, y2 - y1), strong = Math.min(1, l.touches / 5);
    if (real){ c.fillStyle = `rgba(180,176,220,${(.05 + .07 * strong).toFixed(3)})`; c.fillRect(0, y - h / 2, z.width, h); }
    c.strokeStyle = `rgba(180,176,220,${real ? .45 + .35 * strong : .3})`; c.lineWidth = 1; c.setLineDash(real ? [6, 4] : [1, 4]);
    c.beginPath(); c.moveTo(0, Math.round(y) + .5); c.lineTo(z.width, Math.round(y) + .5); c.stroke(); c.setLineDash([]);
  }
  c.restore();
}
function drawOver(c, z){
  c.save(); c.textBaseline = "middle";
  const cur = CD.rounds[CD.rounds.length - 1], tags = layers.levels ? CD.levels.map(l => ({y: yAt(l.price), t: `${l.name}  ${usdAxis(l.price)}`})) : [];
  if (cur && !cur.result && cur.strike != null) tags.push({y: yAt(cur.strike), t: "Target", main: true});
  c.font = "600 12px " + MONO; c.textAlign = "right"; let floor = -99;      // name tags on the right, nudged apart if they'd overlap
  for (const g of tags.filter(g => g.y != null && g.y > 0 && g.y < z.height).sort((p, q) => p.y - q.y)){
    const w = c.measureText(g.t).width + 12, y = Math.round(Math.max(floor + 19, g.y)); floor = y;
    c.fillStyle = g.main ? CC.target : "#231B3B"; c.strokeStyle = g.main ? CC.target : "rgba(180,176,220,.35)"; c.lineWidth = 1;
    c.beginPath(); c.roundRect(z.width - w - 6.5, y - 8.5, w, 17, 4); c.fill(); c.stroke();
    c.fillStyle = g.main ? CC.ground : CC.level; c.fillText(g.t, z.width - 12.5, y + .5);
  }
  if (CD.view !== "15m"){                                           // how each round ended, and whether the bot was right
    c.font = "600 12px " + MONO; c.textAlign = "center";
    for (const r of CD.rounds){
      if (!r.result) continue;
      const a = xAt(r.open), b = xAt(r.close); if (a == null || b == null || b - a < 14) continue;
      const up = r.result === "yes", wide = b - a > 90, mark = r.right == null ? "" : r.right ? " ✓" : " ✗";
      c.fillStyle = up ? CC.up : CC.down; c.fillText((up ? "▲" : "▼") + (wide ? (up ? " UP" : " DOWN") : "") + mark, (a + b) / 2, 11);
    }
  }
  if (CD.view === "15m" && CD.entry){                               // when the headline strategy is allowed to enter
    const a = xAt(CD.entry[0]), b = xAt(CD.entry[1]);
    if (a != null && b != null){
      c.fillStyle = "rgba(167,142,255,.75)"; c.fillRect(a, z.height - 3, b - a, 3);
      c.font = "500 12px " + MONO; c.textAlign = "left"; c.fillStyle = CC.bot; c.fillText("Bot can enter", a, z.height - 13);
    }
  }
  c.restore();
}

function makeChart(){
  const hm = t => new Date(t * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit", timeZone: "UTC"});   // times are already shifted to local
  const base = {
    localization: {timeFormatter: hm},
    autoSize: true,
    layout: {background: {color: "transparent"}, textColor: CC.text, fontSize: 12, fontFamily: MONO, attributionLogo: false},
    grid: {vertLines: {visible: false}, horzLines: {color: "rgba(154,144,187,.05)"}},
    rightPriceScale: {borderVisible: false, minimumWidth: 78},
    timeScale: {borderColor: "rgba(154,144,187,.12)", timeVisible: true, secondsVisible: false, tickMarkFormatter: t => (t / 60) % ({"15m": 5, "1H": 10, "4H": 30})[tf] ? "" : hm(t), fixLeftEdge: true, fixRightEdge: true, minBarSpacing: .1},
    crosshair: {mode: 0, vertLine: {color: "rgba(154,144,187,.4)", style: 3, labelBackgroundColor: "#30274F"}, horzLine: {color: "rgba(154,144,187,.4)", style: 3, labelBackgroundColor: "#30274F"}},
  };
  chart = LightweightCharts.createChart($("chart"), {...base, rightPriceScale: {...base.rightPriceScale, scaleMargins: {top: .1, bottom: .1}}});
  oddsC = LightweightCharts.createChart($("oddsChart"), {...base, rightPriceScale: {...base.rightPriceScale, scaleMargins: {top: .1, bottom: .1}}});
  const quiet = {priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false};
  gridS = chart.addLineSeries({...quiet, color: "transparent"}); ogridS = oddsC.addLineSeries({...quiet, color: "transparent"});
  candleS = chart.addCandlestickSeries({...quiet, upColor: CC.up, downColor: CC.down, borderVisible: false, wickUpColor: CC.up, wickDownColor: CC.down});
  for (let i = 0; i < 6; i++) roundS.push(chart.addBaselineSeries({...quiet, lineWidth: 2, crosshairMarkerRadius: 4,
    topLineColor: CC.up, topFillColor1: "rgba(70,215,159,.20)", topFillColor2: "rgba(70,215,159,.02)",
    bottomLineColor: CC.down, bottomFillColor1: "rgba(255,130,144,.02)", bottomFillColor2: "rgba(255,130,144,.20)"}));
  targetS = chart.addLineSeries({...quiet, color: CC.target, lineWidth: 1, lastValueVisible: true});
  // invisible copy of the price: carries the overlay + markers, and decides how much to zoom out
  anchorS = chart.addLineSeries({...quiet, color: "transparent", autoscaleInfoProvider: () => CD && CD.fit ? {priceRange: {minValue: CD.fit[0], maxValue: CD.fit[1]}} : null});
  anchorS.attachPrimitive(overlay);
  const pctF = {type: "custom", minMove: .01, formatter: v => Math.round(v * 100) + "%"};
  const full = () => ({priceRange: {minValue: 0, maxValue: 1}});
  kalshiS = oddsC.addLineSeries({...quiet, color: "#D5CEEA", lineWidth: 2, lineType: 1, lastValueVisible: true, priceFormat: pctF, autoscaleInfoProvider: full});
  botS = oddsC.addLineSeries({...quiet, color: CC.bot, lineWidth: 2, lastValueVisible: true, priceFormat: pctF, autoscaleInfoProvider: full});
  ogridS.applyOptions({priceFormat: pctF});
  kalshiS.createPriceLine({price: .5, color: "rgba(154,144,187,.35)", lineWidth: 1, lineStyle: 2, axisLabelVisible: false});
  // keep both panes on the same time and share the crosshair
  let busy = false;
  const link = (a, b) => a.timeScale().subscribeVisibleLogicalRangeChange(r => { if (busy || !r) return; busy = true; b.timeScale().setVisibleLogicalRange(r); busy = false; });
  link(chart, oddsC); link(oddsC, chart);
  const hover = (from, to, ser, val) => from.subscribeCrosshairMove(p => {
    if (!p.sourceEvent) return;
    const t = p.time; readout(t);
    const v = t == null || !CD ? null : val(t);
    if (v == null) to.clearCrosshairPosition(); else to.setCrosshairPosition(v, t, ser);
  });
  hover(chart, oddsC, kalshiS, t => (known(CD.odds, t) || {}).mid);
  hover(oddsC, chart, anchorS, t => known(CD.px, t));
  $("chart").addEventListener("mouseleave", () => { oddsC.clearCrosshairPosition(); readout(null); });
  $("oddsChart").addEventListener("mouseleave", () => { chart.clearCrosshairPosition(); readout(null); });
  applyLayers();
}
function fitChart(){ if (chart && CD) chart.timeScale().setVisibleLogicalRange({from: 0, to: CD.n - 1}); }
function applyLayers(){
  document.querySelectorAll("[data-layer]").forEach(b => b.setAttribute("aria-pressed", String(!!layers[b.dataset.layer])));
  $("oddsPane").hidden = !layers.odds; $("ladder").hidden = $("levelNote").hidden = $("levelNote2").hidden = !layers.levels;
  if (!chart) return;
  chart.timeScale().applyOptions({visible: !layers.odds});          // the lower pane carries the time axis when it's open
  if (CD){ fitScale(); anchorS.applyOptions({}); if (overlay.ask) overlay.ask(); chart.priceScale("right").applyOptions({autoScale: true}); }
}
document.querySelectorAll("[data-layer]").forEach(b => b.addEventListener("click", () => {
  layers[b.dataset.layer] = !layers[b.dataset.layer];
  try { localStorage.setItem("s33k3r_layers", JSON.stringify(layers)); } catch (e) {}
  applyLayers(); setTimeout(fitChart, 0);
}));
document.querySelectorAll("[data-tf]").forEach(b => b.addEventListener("click", () => {
  tf = b.dataset.tf; lastRound = null;
  document.querySelectorAll("[data-tf]").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
  pollChart();
}));
// zoom: always the price and targets; then the likely range and any level close enough not to squash the line
function fitScale(){
  let lo = CD.lo, hi = CD.hi;
  if (layers.range) for (const p of CD.cone){ lo = Math.min(lo, p.l); hi = Math.max(hi, p.u); }
  const room = (hi - lo) * .35;
  if (layers.levels) for (const l of CD.levels) if (l.price > lo - room && l.price < hi + room){ CD.fitL.add(l.name); }
  if (layers.levels) for (const l of CD.levels) if (CD.fitL.has(l.name)){ lo = Math.min(lo, l.low); hi = Math.max(hi, l.high); }
  CD.fit = [lo, hi];
}
// last value at or before a time, looking back a minute at most (4H: one candle)
function known(map, t){ for (let k = t; k >= t - Math.max(60, CD.step); k -= CD.step) if (map.has(k)) return map.get(k); return undefined; }
// the numbers under the cursor, or the latest ones
function readout(t){
  const el = $("readout"); if (!el || !CD) return;
  const live = t == null || t > CD.lastT, at = live ? CD.lastT : t;
  const v = known(CD.px, at), o = known(CD.odds, at) || {}, r = CD.rounds.find(x => at - TZ >= x.open && at - TZ < x.close) || CD.rounds[CD.rounds.length - 1];
  const d = r && r.strike != null && v != null ? v - r.strike : null;
  const key = (k, name, v) => `<span class="ro-odds"><i class="${k}"></i>${name}${live ? "" : " " + pct(v)}</span>`;   // live values already sit on the chart's edge
  el.innerHTML = (live ? "" : `<span>${clockS(at - TZ)}</span><b>${usd(v)}</b>` + (d == null ? "" : `<span class="${cls(d)}">${distUsd(d)} vs target</span>`))
    + (layers.odds ? key("k", "Kalshi", o.mid) + key("b", "s33k3r", o.p) : "");
}
function renderLadder(d){
  const el = $("ladder"), spot = d.spot;
  if (!d.levels.length || spot == null){ el.innerHTML = '<span class="dim3 small">Support and resistance show up once the bot has enough price history.</span>'; return; }
  el.innerHTML = d.levels.slice().sort((a, b) => a.price - b.price).map(l => `<div class="lv${l.testing ? " hot" : ""}" title="${l.kind === "level" ? `Turned around here ${l.touches} times, last ${ago(l.last_ts)}` : "The edge of the recent range. Price hasn't come back to test it."}">
      <span>${l.side === "resistance" ? "Resistance" : "Support"} ${l.name}</span><b>${usdAxis(l.price)}</b>
      <em>${l.testing ? "Being tested now" : `${usdAxis(Math.abs(l.price - spot))} ${l.price >= spot ? "above" : "below"}`}${l.kind === "level" ? `, held ${l.touches} times` : ""}</em></div>`).join("");
}
async function pollChart(){
  if (!chart) makeChart();
  const want = tf;
  let d; try { d = await get("/api/chart?view=" + want); } catch (e) { return; }
  if (want !== tf || !d.bars) return;
  const {from, step, period: per, close_ts: close} = d, n = Math.round((close - from) / step) + 1, snap = t => from + Math.floor((t - from) / step) * step;
  const pf = {type: "custom", minMove: PDP === 2 ? 1 : Math.pow(10, -PDP), formatter: usdAxis};
  for (const s of [anchorS, targetS, candleS, gridS, ...roundS]) s.applyOptions({priceFormat: pf});
  const grid = Array.from({length: n}, (_, i) => ({time: from + i * step + TZ}));
  // price per grid step: the live line where we have it, candle closes to fill what came before the bot started
  const px = new Map(), candles = want === "4H";
  if (!candles) for (const p of d.price) if (p.time >= from) px.set(snap(p.time), p.value);
  for (const b of d.bars){
    if (b.time < from) continue;
    if (candles) { px.set(b.time, b.close + d.basis); continue; }
    let has = false; for (let t = b.time; t < b.time + per; t += step) if (px.has(t)) { has = true; break; }
    if (!has && b.time + per <= d.now) px.set(b.time + per - step, b.close + d.basis);
  }
  const line = [...px].sort((a, b) => a[0] - b[0]).map(([t, v]) => ({time: t + TZ, value: v}));
  if (!line.length) return;
  // rounds, each with its own target
  const mine = (d.calls || []).filter(c => c.strategy === d.headline);
  const rounds = (d.results || []).filter(r => r.strike && r.close_ts > from && r.close_ts <= (d.open_ts || close)).map(r => {
    const c = mine.find(x => x.close_ts === r.close_ts);
    return {open: r.open_ts || r.close_ts - 900, close: r.close_ts, strike: r.strike, result: r.result, right: c ? (c.side === "YES") === (r.result === "yes") : null}; });
  if (d.open_ts) rounds.push({open: d.open_ts, close, strike: d.strike, result: null, right: null});
  const win = typeof DL !== "undefined" && DL && DL.window, cn = d.cone || {t: []};
  const cone = d.open_ts ? [{t: Math.min(d.now, close), u: d.spot, l: d.spot}, ...cn.t.map((t, i) => ({t, u: cn.u68[i], l: cn.l68[i]})).filter(p => p.t > d.now)].filter(p => p.u != null) : [];
  const vals = line.map(p => p.value).concat(rounds.map(r => r.strike).filter(v => v != null));
  if (candles) d.bars.forEach(b => { if (b.time >= from) vals.push(b.low + d.basis, b.high + d.basis); });
  CD = {view: want, from, step, n, rounds, cone, levels: d.levels, fitL: new Set(), px: new Map(line.map(p => [p.time, p.value])),
        odds: new Map((d.odds || []).map(o => [o.time + TZ, o])), lastT: line[line.length - 1].time, lo: Math.min(...vals), hi: Math.max(...vals),
        entry: win && d.open_ts ? [Math.max(d.open_ts, close - win[1]), close - win[0]] : null};
  fitScale();
  gridS.setData(grid); ogridS.setData(grid.map(g => ({...g, value: .5}))); anchorS.setData(line);
  candleS.setData(candles ? d.bars.filter(b => b.time >= from).map(b => ({time: b.time + TZ, open: b.open + d.basis, high: b.high + d.basis, low: b.low + d.basis, close: b.close + d.basis})) : []);
  const cur = rounds[rounds.length - 1], drawn = candles ? [] : rounds.filter(r => r.strike != null).slice(-roundS.length);
  roundS.forEach((s, i) => {
    const r = drawn[i];
    s.applyOptions({baseValue: {type: "price", price: r ? r.strike : 0}, lastValueVisible: !!r && r === cur, lastPriceAnimation: r && r === cur && !matchMedia("(prefers-reduced-motion:reduce)").matches ? 1 : 0, crosshairMarkerVisible: !!r});
    const at = r ? line.filter(p => p.time - TZ <= r.open).slice(-1).map(p => p.time) : [];
    s.setData(r ? line.filter(p => (p.time - TZ >= r.open || (p.time === at[0] && r.open - (p.time - TZ) <= 120)) && p.time - TZ <= r.close) : []);
  });
  // no target known for a stretch (e.g. bot just installed): still show the price, in neutral grey
  const covered = drawn.length ? Math.min(...drawn.map(r => r.open)) : Infinity;
  gridS.applyOptions({color: "#8482AB", lineWidth: 1});
  if (!candles) gridS.setData(grid.map(g => { const v = g.time - TZ <= covered ? CD.px.get(g.time) : null; return v == null ? g : {...g, value: v}; }));
  const known = cur && cur.strike != null && !cur.result;
  targetS.applyOptions({color: known ? CC.target : "transparent", lastValueVisible: !!known});
  targetS.setData(grid.filter(g => known ? g.time - TZ >= cur.open : true).map(g => ({...g, value: known ? cur.strike : d.spot || line[line.length - 1].value})));
  // odds: break the line between rounds instead of drawing a fake jump
  const oddsLine = f => { const pts = (d.odds || []).filter(o => o[f] != null && o.time >= from && o.time <= close);
    return pts.map((o, i) => ({time: o.time + TZ, value: o[f], ...(pts[i + 1] && pts[i + 1].ticker !== o.ticker ? {color: "transparent"} : {})})); };
  const k = oddsLine("mid"), b2 = oddsLine("p");
  kalshiS.setData(k); botS.setData(b2);
  $("oddsEmpty").hidden = k.length > 1;
  // the bot's own calls: the headline strategy labelled, the others as small dots
  const marks = [];
  for (const c of d.calls || []){
    if (c.opened_ts < from || c.opened_ts > close) continue;
    let t = snap(c.opened_ts) + TZ; if (!CD.px.has(t)) t = line.reduce((a, p) => Math.abs(p.time - t) < Math.abs(a - t) ? p.time : a, line[0].time);
    const up = c.side === "YES", h = c.strategy === d.headline;
    marks.push(h ? {time: t, position: up ? "belowBar" : "aboveBar", color: CC.bot, shape: up ? "arrowUp" : "arrowDown", size: candles ? .7 : 1, text: candles ? "" : `${up ? "UP" : "DOWN"} ${cents(c.price)}`}
                 : {time: t, position: "inBar", color: CC.dim, shape: "circle", size: .5});
  }
  anchorS.setMarkers(marks.sort((a, b) => a.time - b.time));
  readout(null); renderLadder(d);
  setText("levelNote", `Levels are prices where Bitcoin turned around at least twice in the last ${Math.round(d.lookback_hours)} hours.`.replace("Bitcoin", (S && NAMES[S.coin]) || "the price"));
  const key = want + ":" + close;
  if (key !== lastRound){ fitChart(); lastRound = key; setTimeout(fitChart, 60); }
}

// ---------------------------------------------------------------- line plot with labels and a hover readout
// o: {x: count of slots, y: [lo, hi], line: [values], band: [[lo, hi] | null], refs: [{v, text, color, dash}], fmt, tip(i), empty}
function plot(id, o){
  const el = $(id); if (!el) return;
  const W = Math.max(200, el.clientWidth), H = el.clientHeight || 150, [lo, hi] = o.y;
  const X = i => o.x > 1 ? i / (o.x - 1) * W : 0, Y = v => H - 4 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo || 1) * (H - 8), P = a => a.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join("");
  const n = o.line.length, last = n ? o.line[n - 1] : null, band = (o.band || []).map((b, i) => b && [X(i), Y(b[1]), Y(b[0])]).filter(Boolean);
  let svg = band.length > 1 ? `<path d="${P(band.map(b => [b[0], b[1]]))}${P(band.slice().reverse().map(b => [b[0], b[2]])).replace("M", "L")}Z" fill="rgba(167,142,255,.17)"/>` : "";
  svg += o.refs.map(r => `<line x1="0" x2="${W}" y1="${Y(r.v)}" y2="${Y(r.v)}" stroke="${r.color}" ${r.dash ? 'stroke-dasharray="5 5"' : ""}/>`).join("");
  if (n > 1) svg += `<path d="${P(o.line.map((v, i) => [X(i), Y(v)]))}" fill="none" stroke="#A78EFF" stroke-width="2" stroke-linejoin="round"/><circle cx="${X(n - 1)}" cy="${Y(last)}" r="4.5" fill="#A78EFF" stroke="#0F0B1C" stroke-width="2"/>`;
  const labs = o.refs.map(r => ({y: Y(r.v), t: r.text})).concat(n > 1 ? [{y: Y(last), t: o.fmt(last), now: 1}] : []).sort((a, b) => a.y - b.y);
  const mid = labs.findIndex(q => q.now), at = Math.max(0, mid);      // labels sit at the right edge; the live one keeps its place and pushes the others apart
  for (let i = at + 1; i < labs.length; i++) labs[i].y = Math.max(labs[i].y, labs[i - 1].y + 16);
  for (let i = at - 1; i >= 0; i--) labs[i].y = Math.min(labs[i].y, labs[i + 1].y - 16);
  const lab = labs.map(q => `<span class="y${q.now ? " now" : ""}" style="top:${q.y}px">${q.t}</span>`).join("");
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true">${svg}</svg>${lab}` + (n < 2 && o.empty ? `<div class="msg">${o.empty}</div>` : "");
  el.onpointermove = n > 1 ? e => {
    const i = Math.max(0, Math.min(n - 1, Math.round((e.clientX - el.getBoundingClientRect().left) / W * (o.x - 1))));
    el.querySelectorAll(".cur,.tip").forEach(q => q.remove());
    el.insertAdjacentHTML("beforeend", `<i class="cur" style="left:${X(i)}px"></i><span class="tip" style="${X(i) > W / 2 ? `right:${W - X(i) + 8}px` : `left:${X(i) + 8}px`}">${esc(o.tip(i))}</span>`);
  } : null;
  el.onpointerleave = () => el.querySelectorAll(".cur,.tip").forEach(q => q.remove());
}

// ================================================================= PORTFOLIO
let monthOff = 0, monthRows = [], selDay = null;
$("mPrev").onclick = () => { monthOff -= 1; selDay = null; loadMonth(); };
$("mNext").onclick = () => { if (monthOff < 0){ monthOff += 1; selDay = null; loadMonth(); } };
function monthBounds(){
  const n = new Date(), a = new Date(n.getFullYear(), n.getMonth() + monthOff, 1), b = new Date(n.getFullYear(), n.getMonth() + monthOff + 1, 1);
  return {a, b};
}
async function loadMonth(){
  const {a, b} = monthBounds();
  setText("mName", a.toLocaleDateString([], {month: "long", year: "numeric"}));
  $("mNext").disabled = monthOff >= 0;
  const pf = (S && S.portfolio) || {};
  const connected = pf.connected;
  $("pfConnect").style.display = connected ? "none" : "";
  document.querySelector("[data-page=portfolio]").classList.toggle("off", !connected);
  setText("pfErr", pf.error ? "The key in .env didn't load: " + pf.error : "");
  setText("pfTotal", pf.total == null ? "–" : dollars(pf.total));
  setText("pfCash", pf.cash == null ? "" : `${dollars(pf.cash)} cash, ${dollars(pf.value || 0)} in positions`);
  renderPositions(pf);
  if (!connected){ monthRows = []; renderMonth(a, b); return; }
  try { const r = await get(`/api/portfolio/settlements?start=${a.getTime() / 1000}&end=${b.getTime() / 1000}`); monthRows = r.rows || []; }
  catch (e) { monthRows = []; }
  renderMonth(a, b);
}
function renderPositions(pf){
  const ps = pf.positions || [];
  $("posList").innerHTML = ps.length ? ps.map(p => `<div class="kv"><span>${esc(p.ticker)}</span><span class="${p.side === "YES" ? "up" : "down"}">${p.contracts} ${p.side === "YES" ? "UP" : "DOWN"}</span></div>`).join("")
    : `<div class="empty">${pf.connected ? "No open positions." : "Connect your Kalshi account to see positions."}</div>`;
}
function dayKey(d){ return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate(); }
function renderMonth(a, b){
  const byDay = {};
  for (const r of monthRows){ const k = dayKey(new Date(r.ts * 1000)); (byDay[k] = byDay[k] || []).push(r); }
  const days = Math.round((b - a) / 86400000), today = new Date(), todayK = dayKey(today);
  const tot = Object.values(byDay).map(rs => rs.reduce((s, r) => s + r.pnl, 0));
  const maxAbs = Math.max(1, ...tot.map(Math.abs));
  const first = (a.getDay() + 6) % 7, cells = [];
  for (let i = 0; i < first; i++) cells.push(null);
  for (let d = 1; d <= days; d++) cells.push(new Date(a.getFullYear(), a.getMonth(), d));
  while (cells.length % 7) cells.push(null);
  let html = `<div class="calrow names"><span>Mon</span><span>Tue</span><span>Wed</span><span>Thu</span><span>Fri</span><span>Sat</span><span>Sun</span><span>Week</span></div>`;
  for (let r = 0; r < cells.length / 7; r++){
    let ws = 0, wn = 0;
    html += `<div class="calrow">`;
    for (const d of cells.slice(r * 7, r * 7 + 7)){
      if (!d){ html += `<button type="button" class="day blank" disabled aria-hidden="true" tabindex="-1"></button>`; continue; }
      const k = dayKey(d), rs = byDay[k] || [], future = d > today && k !== todayK;
      const pnl = rs.reduce((s, x) => s + x.pnl, 0), has = rs.length > 0;
      if (has){ ws += pnl; wn += rs.length; }
      const alpha = has ? (0.07 + 0.30 * Math.abs(pnl) / maxAbs).toFixed(3) : 0;
      const bg = has ? `background:${pnl >= 0 ? `rgba(70,215,159,${alpha})` : `rgba(255,130,144,${alpha})`}` : "";
      const label = d.toLocaleDateString([], {month: "long", day: "numeric"}) + (has ? `, ${money(pnl)}` : ", no trades");
      html += `<button type="button" class="day${has ? " traded" : ""}${future ? " future" : ""}${k === todayK ? " today" : ""}${k === selDay ? " sel" : ""}" style="${bg}" data-day="${k}" ${has ? "" : "disabled"} aria-label="${esc(label)}"><span class="n">${d.getDate()}</span>
        ${has ? `<span class="p ${cls(pnl)}">${money(pnl)}</span><small>${rs.length} ${rs.length === 1 ? "round" : "rounds"}</small>` : ""}</button>`;
    }
    html += `<div class="week">${wn ? `<b class="${cls(ws)}">${money(ws)}</b><small class="dim3">${wn} rounds</small>` : ""}</div></div>`;
  }
  document.querySelector("[data-page=portfolio]").classList.toggle("quiet", !monthRows.length);     // nothing traded: skip the empty figures
  $("cal").innerHTML = html;
  $("cal").querySelectorAll("[data-day]").forEach(el => el.addEventListener("click", () => { selDay = el.dataset.day; renderMonth(a, b); }));
  // month summary
  const entries = Object.entries(byDay).map(([k, rs]) => [k, rs.reduce((s, r) => s + r.pnl, 0), rs]);
  const total = entries.reduce((s, e) => s + e[1], 0);
  setText("pfMonth", entries.length ? money(total) : "–", entries.length ? cls(total) : "");
  setText("pfWinDays", entries.length ? `${entries.filter(e => e[1] > 0).length} of ${entries.length}` : "–");
  const sorted = [...entries].sort((x, y) => y[1] - x[1]);
  const nice = k => { const [y, mo, dd] = k.split("-").map(Number); return new Date(y, mo - 1, dd).toLocaleDateString([], {month: "short", day: "numeric"}); };
  setText("pfBest", sorted.length ? money(sorted[0][1]) : "–", sorted.length ? cls(sorted[0][1]) : ""); setText("pfBestD", sorted.length ? nice(sorted[0][0]) : "");
  setText("pfWorst", sorted.length ? money(sorted[sorted.length - 1][1]) : "–", sorted.length ? cls(sorted[sorted.length - 1][1]) : ""); setText("pfWorstD", sorted.length ? nice(sorted[sorted.length - 1][0]) : "");
  setText("pfTrades", monthRows.length || (S && S.portfolio && S.portfolio.connected ? "0" : "–"));
  setText("pfFees", monthRows.length ? "$" + monthRows.reduce((s, r) => s + r.fees, 0).toFixed(2) + " in fees" : "");
  // day details
  if (!selDay && entries.length){ selDay = entries.sort((x, y) => y[2][0].ts - x[2][0].ts)[0][0]; return renderMonth(a, b); }   // open on the latest day traded
  const sel = selDay && byDay[selDay];
  setText("dayTitle", selDay ? nice(selDay) + (selDay === todayK ? ", today" : "") : "Pick a day");
  const sp = sel ? sel.reduce((s, r) => s + r.pnl, 0) : null;
  setText("dayPnl", sel ? money(sp) : "", "bigday " + (sel ? cls(sp) : ""));
  setText("daySub", sel ? `${sel.length} rounds, $${sel.reduce((s, r) => s + r.fees, 0).toFixed(2)} in fees` : "");
  $("dayList").innerHTML = sel ? [...sel].sort((x, y) => x.ts - y.ts).map(r => `<div class="trade"><span class="dim">${clock(r.ts)}</span>
      <span>${r.side ? (r.side === "YES" ? "UP" : "DOWN") : "Both sides"}${r.contracts ? ", " + r.contracts + " contracts" : ""}<small>Cost ${dollars(r.cost)}, paid ${dollars(r.revenue)}. ${r.result === "yes" ? "UP" : r.result === "no" ? "DOWN" : esc(r.result || "")} won.</small></span>
      <span class="${cls(r.pnl)}">${money(r.pnl)}</span></div>`).join("")
    : `<p class="empty">${S && S.portfolio && S.portfolio.connected ? "No trades this month." : "Connect your Kalshi account to fill the calendar."}</p>`;
  // running total
  let run = 0; const pts = [];
  for (let d = 1; d <= days; d++){
    const dt = new Date(a.getFullYear(), a.getMonth(), d); if (dt > today) break;
    run += (byDay[dayKey(dt)] || []).reduce((s, r) => s + r.pnl, 0); pts.push(run);
  }
  const lo = Math.min(0, ...pts), hi = Math.max(1, ...pts), pad = (hi - lo) * .08;
  plot("runPlot", {x: days, y: [lo - pad, hi + pad], line: monthRows.length ? pts : [], fmt: money, refs: [{v: 0, text: "$0", color: "#4A3F70"}],
    tip: i => `${nice(dayKey(new Date(a.getFullYear(), a.getMonth(), i + 1)))}: ${money(pts[i])}`, empty: "No trades this month."});
  $("runPlot").setAttribute("aria-label", "Running profit this month, now " + money(run));
}

// ================================================================= STRATEGIES
let REPORT = null, BLEND = null;
async function loadReports(){
  if (!REPORT) try { REPORT = await get("/api/report"); } catch (e) { REPORT = {missing: true}; }
  if (!BLEND) try { BLEND = await get("/api/blend"); } catch (e) { BLEND = {missing: true}; }
}
function ruleChips(r){
  const out = [];
  if (r.model === "blend") out.push("trained blend" + (r.watch_unproven ? ", watch only" : ""));
  if (r.entry && r.entry !== "edge") out.push({leader: "buys the leader", fade: "fades the leader", streak: `last ${r.streak_n} rounds agree`, joovier: "Joovier setup", icc: "ICC setup"}[r.entry] || r.entry);
  const t2 = v => v < 60 ? `${Math.round(v)} sec` : `${Math.round(v / 60)} min`;
  out.push(`${t2(r.min_secs_left)} to ${t2(r.max_secs_left)} left`);
  if (!r.entry || r.entry === "edge") out.push(`edge ${Math.round(r.min_edge * 100)}¢+`);
  out.push(`${Math.round(r.min_price * 100)}¢ to ${Math.round(r.max_price * 100)}¢`);
  if (r.min_move) out.push(`moved ${(r.min_move * 100).toFixed(2)}%+`);
  if (r.confirm_minutes) out.push(`last ${r.confirm_minutes} min agree`);
  if (r.trend_filter) out.push("trend agrees");
  return out;
}
function btFor(id){
  if (BLEND && BLEND.strategy_check && BLEND.strategy_check.id === id) return {...BLEND.strategy_check, src: "blend test"};
  const s = REPORT && (REPORT.strategies || []).find(x => x.id === id);
  return s && !s.blend ? {...s, src: "report card"} : null;
}
function btVerdict(b){
  if (!b || !b.n) return ["Not tested yet", "dim"];
  if (b.ci_low != null && b.ci_low > 0 && b.by_month && (fade() || {}).quiet) return ["Made money, then faded", "warn"];
  if (b.ci_low != null && b.ci_low > 0) return ["Makes money", "up"];
  if (b.ci_high != null && b.ci_high < 0) return ["Loses money", "down"];
  return ["Too close to call", "warn"];
}
// average and 95% range drawn on one shared scale, so strategies can be compared by eye
const RNG = [-.07, .09], rx = v => (100 * (Math.max(RNG[0], Math.min(RNG[1], v)) - RNG[0]) / (RNG[1] - RNG[0])).toFixed(1) + "%";
const rangeMark = b => !b || !b.n || b.ci_low == null ? '<span class="dim3">Not run yet</span>'
  : `<span class="rng ${b.ci_low > 0 ? "up" : b.ci_high < 0 ? "down" : "flat"}" role="img" aria-label="${sc(b.avg_pnl)}, range ${sc(b.ci_low)} to ${sc(b.ci_high)}" style="--z:${rx(0)};--a:${rx(b.ci_low)};--b:${rx(b.ci_high)};--m:${rx(b.avg_pnl)}"><i></i><b></b></span>`;
const rangeAxis = [-.05, 0, .05].map(v => `<span style="left:${rx(v)}">${v ? sgn(v * 100, 0) + "¢" : "0¢"}</span>`).join("");
async function loadStrategies(){
  let st;
  try { st = await get("/api/strategies"); } catch (e) { return; }
  await loadReports();
  try { calls = await get("/api/calls"); } catch (e) {}
  const rec = Object.fromEntries(((calls && calls.strategies) || []).map(x => [x.id, x]));
  const live = Object.fromEntries(((S && S.strategies) || []).map(x => [x.id, x]));
  const on = st.strategies.filter(s => s.active), off = st.strategies.filter(s => !s.active);
  const open = new Set([...document.querySelectorAll("#stRows details[open]")].map(d => d.dataset.id));
  $("stAxis").innerHTML = rangeAxis;
  const row = s => {
    const r = rec[s.id] || {}, b = btFor(s.id), v = btVerdict(b), L = s.active ? live[s.id] || {} : {}, x = stateOf(L), chips = ruleChips(s.rules);
    return `<tr class="${s.active ? "" : "off"}"><td><button type="button" class="switch${s.active ? " on" : ""}" data-flip="${esc(s.id)}" role="switch" aria-checked="${s.active}" aria-label="${esc(s.name)}"><i></i></button></td>
      <th scope="row">${esc(s.name)} ${s.id === "early_blend" ? '<span class="tag main">main signal</span>' : ""}<div class="desc">${esc(s.desc || "")}</div>
        <details data-id="${esc(s.id)}" ${open.has(s.id) ? "open" : ""}><summary>Show its ${chips.length} rules</summary><div class="rules">${chips.map(c => `<span class="tag">${esc(c)}</span>`).join("")}</div></details></th>
      <td class="${x[0]}">${s.active ? x[1] : "Off"} ${L.grade && (L.signal === "YES" || L.signal === "NO") ? gradeTag(L.grade) : ""}</td>
      <td>${r.calls ? `<span class="big ${cls(r.per_contract)}">${sc(r.per_contract)}</span><em>${r.right} of ${r.calls} right</em>` : '<span class="dim3">No calls yet</span>'}</td>
      <td>${rangeMark(b)}${b && b.n ? `<em>${sc(b.avg_pnl)}, from ${sc(b.ci_low)} to ${sc(b.ci_high)}. ${b.n.toLocaleString()} calls.</em>` : ""}</td>
      <td class="verdict ${v[1]}">${v[0]}</td></tr>`;
  };
  $("stRows").innerHTML = `<tr class="group"><td colspan="6">On</td></tr>` + (on.map(row).join("") || '<tr><td colspan="6" class="dim">Nothing is on, so the bot makes no calls.</td></tr>')
    + (off.length ? `<tr class="group"><td colspan="6">Off</td></tr>` + off.map(row).join("") : "");
  document.querySelectorAll("[data-flip]").forEach(btn => btn.addEventListener("click", async () => {
    const id = btn.dataset.flip, active = btn.getAttribute("aria-checked") !== "true";
    btn.disabled = true;
    await fetch("/api/strategies/" + encodeURIComponent(id), {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({active})});
    loadStrategies(); pollState();
  }));
  try {
    const sc2 = await get("/api/scans?limit=200");
    const onIds = new Set(on.map(s => s.id));
    sc2.scans = (sc2.scans || []).filter(x => onIds.has(x.strategy));
    const runs = [];                                              // group the same answer from the same strategy
    // one row per decision: a strategy that keeps saying no stays one row, with its most common reason
    for (const x of sc2.scans){ const kind = String(x.reason || "").replace(/[-+−]?[\d.]+/g, "#"), g = runs.find(r => r.strategy === x.strategy && r.live); if (g && g.signal === x.signal){ g.n++; const y = g.why.get(kind); if (y) y.n++; else g.why.set(kind, {n: 1, text: x.reason}); continue; } if (g) g.live = false; runs.push({...x, n: 1, live: true, why: new Map([[kind, {n: 1, text: x.reason}]])}); }
    sc2.blocks_today = (sc2.blocks_today || []).filter(x => onIds.has(x.strategy));
    const names = Object.fromEntries(st.strategies.map(s => [s.id, s.name]));
    $("scanRows").innerHTML = runs.slice(0, 10).map(x => { const t = stateOf(x), why = [...x.why.values()].sort((a, b) => b.n - a.n), more = why.length - 1; return `<tr><td class="dim" title="${clockS(x.ts)}">${ago(x.ts)}</td><th scope="row">${esc(names[x.strategy] || x.strategy)}</th>
      <td class="${t[0]}">${t[1]}</td><td class="why" title="${esc(why.map(w => human(w.text || "")).join("\n"))}">${esc(human(why[0].text || "").replace(/([^.])$/, "$1."))}${x.n > 1 ? ` <span class="dim3">${x.n} checks in a row${more ? `, ${more} other ${more > 1 ? "reasons" : "reason"}` : ""}</span>` : ""}</td></tr>`; }).join("") || `<tr><td colspan="4" class="dim">Nothing logged yet.</td></tr>`;
    $("blockBars").innerHTML = sc2.blocks_today.slice(0, 6).map(b => `<div class="blocks-row"><div><span>${esc(names[b.strategy] || b.strategy)}: ${esc(b.reason)}</span><span class="dim">${Math.round(b.share * 100)}%</span></div><u><i style="width:${Math.round(b.share * 100)}%"></i></u></div>`).join("")
      + (sc2.blocks_today.length ? '<p class="note">Share of that strategy\'s blocked checks.</p>' : '<p class="empty">Nothing has been blocked yet today.</p>');
  } catch (e) {}
}

// ================================================================= BACKTESTS
async function loadBacktests(){
  REPORT = BLEND = null; await loadReports();
  const R = REPORT;
  const none = !R || !!R.missing; $("btNone").hidden = !none; $("btFull").hidden = none;
  if (none){ setText("btHead", "How each strategy would have done on past rounds."); return; }
  const day = ts => new Date(ts * 1000).toLocaleDateString([], {month: "short", day: "numeric", year: "numeric"});
  setText("btHead", `${(NAMES[(S && S.coin)] || "Bitcoin")}: ${R.windows.toLocaleString()} real rounds, ${day(R.first)} to ${day(R.last)}. Updated ${day(R.generated)}.`);
  $("btVerdict").innerHTML = (R.verdict || []).map(v => `<div>${esc(v)}</div>`).join("");
  const sb = BLEND && BLEND.strategy_check;
  const own = (R.trades || {}).by_grade, theirs = sb && sb.by_grade;
  const gradeRows = (bg, name) => bg ? `<tr class="group"><td colspan="6">${name}</td></tr>` + ["A", "B", "C"].map(g => { const b = bg[g] || {}, v = b.n ? btVerdict(bg === theirs && g === "A" ? {...b, by_month: sb.by_month} : b) : ["No calls", "dim3"];
    return `<tr><th scope="row">${gradeTag(g)}</th><td class="num">${(b.n || 0).toLocaleString()}</td><td class="num">${b.n ? pct(b.win_rate) : "–"}</td><td class="num ${cls(b.avg_pnl)}">${sc(b.avg_pnl)}</td>
      <td class="num dim">${b.ci_low == null ? "–" : sc(b.ci_low) + " to " + sc(b.ci_high)}</td><td class="verdict ${v[1]}">${v[0]}</td></tr>`; }).join("") : "";
  $("btGrades").innerHTML = (gradeRows(theirs, sb ? esc(sb.name) + ", the main signal" : "") + gradeRows(own, "Math edge")) || '<tr><td colspan="6" class="dim">Grades show up after the next report.</td></tr>';
  const rows = (R.strategies || []).filter(s => !s.blend);
  if (sb && !rows.some(r => r.id === sb.id)) rows.push({...sb, fromBlend: true});
  rows.sort((a, b) => (b.avg_pnl ?? -9) - (a.avg_pnl ?? -9));
  $("btAxis").innerHTML = rangeAxis;
  $("btStrats").innerHTML = rows.map(s => { const v = btVerdict(s); return `<tr><th scope="row">${esc(s.name)}</th>
      <td class="num">${(s.n || 0).toLocaleString()}</td><td class="num">${pct(s.win_rate)}</td><td class="num ${cls(s.avg_pnl)}">${sc(s.avg_pnl)}</td>
      <td>${rangeMark(s)}</td><td class="num dim">${s.ci_low == null ? "–" : sc(s.ci_low) + " to " + sc(s.ci_high)}</td><td class="verdict ${v[1]}">${v[0]}</td></tr>`; }).join("");
  $("btAcc").innerHTML = (R.checkpoints || []).map(c => { const ours = c.ours_h2h ?? c.ours, win = ours < c.kalshi;
    return `<tr><td>${c.left >= 120 ? c.left / 60 + " min" : c.left + " sec"}</td><td class="num">${ours.toFixed(4)}</td><td class="num">${c.kalshi.toFixed(4)}</td><td class="${win ? "bot" : "dim"}">${win ? "s33k3r" : "Kalshi"}</td></tr>`; }).join("");
  const B = BLEND;
  $("monthSec").hidden = true;
  if (!B || B.missing){ setText("blHead", ""); $("blBody").textContent = "Not trained yet. Run python -m s33k3r.blend --strategy early_blend, then reload."; return; }
  const g = B.gate || {}, t = (B.trades || {}).all || {};
  setText("blHead", `${(B.windows || 0).toLocaleString()} unseen rounds, ${g.passed ? "passed its test" : "did not pass its test"}`);
  let h = `<p>It guessed better than Kalshi at ${g.beats_kalshi_at} of ${g.checkpoints} moments. All ${(t.n || 0).toLocaleString()} of its calls averaged <span class="${cls(t.avg_pnl)}">${sc(t.avg_pnl)}</span>, range ${sc(t.ci_low)} to ${sc(t.ci_high)}.</p>`;
  if (sb) h += `<p>${esc(sb.name)} made ${(sb.n || 0).toLocaleString()} of them and averaged <span class="${cls(sb.avg_pnl)}">${sc(sb.avg_pnl)}</span>, range ${sc(sb.ci_low)} to ${sc(sb.ci_high)}.</p>`;
  $("blBody").innerHTML = h;
  const ms = (sb && sb.by_month) || [], f = fade();
  if (ms.length){
    const top = Math.max(1, ...ms.map(m => (m.grade_a || {}).n || 0));
    $("monthSec").hidden = false;
    setText("monthTitle", f && f.quiet ? `Grade-A calls have almost stopped: ${f.recent} of ${f.total} came in the last 3 months` : "Grade-A calls each month");
    $("btMonths").innerHTML = ms.map((m, i) => { const a = m.grade_a || {}, n = a.n || 0, [y, mo] = m.month.split("-").map(Number);
      return `<div class="mcol"><div class="mbar"><b>${n}</b><i style="height:${(n / top * 122).toFixed(0)}px"></i></div><span class="m">${new Date(y, mo - 1, 15).toLocaleDateString([], {month: "short"})}${!i || mo === 1 ? " " + y : ""}</span><span class="c ${n ? cls(a.avg_pnl) : "dim3"}">${n ? sc(a.avg_pnl) : "–"}</span></div>`; }).join("");
  }
}

// ================================================================= TradingView (live market, exchange price)
let tvWidget = null;
function initTradingView(){
  if (tvWidget || !window.TradingView || !document.getElementById("tvchart")) return;
  try {
    tvWidget = new TradingView.widget({
      container_id: "tvchart", autosize: true, symbol: "COINBASE:BTCUSD", interval: "1",
      timezone: "America/Chicago", theme: "dark", style: "1", locale: "en",
      hide_side_toolbar: false, allow_symbol_change: true, backgroundColor: "rgba(0,0,0,0)"
    });
  } catch (e) { /* offline or blocked: leave the pane empty, the bot chart still works */ }
}

// chart source tabs: the bot's BRTI chart or the exchange (TradingView), one panel
document.querySelectorAll("[data-src]").forEach(b => b.addEventListener("click", () => {
  const tv = b.dataset.src === "tv", cd = b.dataset.src === "candles", other = tv || cd;
  $("candlePane").hidden = !cd; document.querySelector(".chartbar").hidden = cd;
  document.querySelectorAll("[data-src]").forEach(x => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
  $("botPane").hidden = other; $("botLegend").hidden = other; $("tfSeg").hidden = $("layerSeg").hidden = other;
  $("tvchart").hidden = !tv; $("tvLegend").hidden = !tv;
  if (tv) initTradingView(); else if (cd) liveCandles(); else setTimeout(fitChart, 0);
}));
function hideSplash(){
  const sp = $("splash"); if (!sp || sp.classList.contains("out")) return;
  sp.classList.add("out"); setTimeout(() => sp.remove(), 450);
}
(function splashOnce(){                    // the full logo, once per browser session, never blocking for long
  const sp = $("splash"); if (!sp) return;
  let seen = false; try { seen = sessionStorage.getItem("s33k3r_splash") === "1"; sessionStorage.setItem("s33k3r_splash", "1"); } catch (e) {}
  if (seen) { sp.remove(); return; }
  sp.classList.add("on"); setTimeout(hideSplash, 2200);
})();

// ================================================================= start
route();
paintAlertBtn();
pollState().then(() => { pollChart(); if (location.hash === "#portfolio") loadMonth(); });
pollCalls();
// ================================================================= MOMENTS
let mmTop = null, mmAll = false, mmSig = "";
const MM_ICON = {up: "▲", down: "▼", bot: "◆"};
function renderMoments(){
  const el = $("moments"), all = (S && S.moments) || []; if (!el || !all.length) return;
  const rows = mmAll ? all : all.slice(0, 6), sig = rows.map(r => r.id).join() + mmAll;
  if (sig !== mmSig){
    mmSig = sig;
    el.innerHTML = rows.map(r => `<li class="${mmTop != null && r.id > mmTop ? "new" : ""}${r.kind === "take" ? " take" : ""}">
      <i class="${r.dir === "up" || r.dir === "down" ? r.dir : r.dir === "bot" ? "acc" : "dim3"}" aria-hidden="true">${MM_ICON[r.dir] || "•"}</i>
      <span>${esc(r.text)}</span><time data-ts="${r.ts}" title="${clockS(r.ts)}"></time></li>`).join("");
    mmTop = all[0].id;
    $("mmMore").hidden = all.length <= 6; setText("mmMore", mmAll ? "Show less" : "Show more");
  }
  el.querySelectorAll("time").forEach(t => { const v = ago(+t.dataset.ts); if (t.textContent !== v) t.textContent = v; });
}
$("mmMore").onclick = () => { mmAll = !mmAll; renderMoments(); };

// ================================================================= DECISION LOG
let DL = null, dlFilter = "all", dlAll = false;
async function loadDecisions(){
  try { DL = await get("/api/decisions?n=40"); } catch (e) { return; }
  renderDecisions();
}
let lastSettled = null, freshRound = null;
function stamp(r){                                                  // a round just ended: stamp the winner, then it drops into the strip
  const up = r.result === "yes", took = r.pnl != null;
  $("stamp").innerHTML = `<div class="stamp ${up ? "up" : "down"}">${up ? "▲ UP" : "▼ DOWN"} won<small>${took ? `Bot said ${r.side === "YES" ? "UP" : "DOWN"}: ${sc(r.pnl)}` : "The bot stayed out"}</small></div>`;
  clearTimeout(stamp.t); stamp.t = setTimeout(() => { $("stamp").innerHTML = ""; freshRound = null; }, 3600);
}
function renderRounds(){
  const el = $("roundStrip"); if (!el || !DL) return;
  const done = (DL.rows || []).filter(r => r.result).slice(0, 8).reverse(), top = done[done.length - 1];
  if (top && lastSettled && top.ticker !== lastSettled && !(S && S.headline && S.headline.take)){ freshRound = top.ticker; stamp(top); }
  if (top) lastSettled = top.ticker;
  el.innerHTML = '<span class="rlbl">Last 8</span>' + (done.map(r => {
    const up = r.result === "yes", took = r.decision === "take" || r.decision === "watch";
    const tip = `${clock(r.open_ts)}: ${up ? "UP" : "DOWN"} won.` + (took ? ` The bot said ${r.side === "YES" ? "UP" : "DOWN"}, ${sc(r.pnl)}.` : " The bot stayed out.");
    return `<span class="rchip ${up ? "up" : "down"}${took ? " took" : ""}${r.ticker === freshRound ? " new" : ""}" title="${esc(tip)}">${up ? "▲" : "▼"}${took && r.pnl != null ? (r.pnl > 0 ? "✓" : "✗") : ""}</span>`;
  }).join("") || '<span>Results show here as rounds end.</span>')
    + (done.some(r => r.decision === "take" || r.decision === "watch") ? '<span class="rlegend"><span class="rchip took mini"></span> the bot had a call</span>' : "");
}
function renderDecisions(){
  if (!DL) return;
  renderRounds();
  const c = DL.counts || {}, rows = (DL.rows || []).filter(r => dlFilter === "all" ? true : dlFilter === "calls" ? (r.decision === "take" || r.decision === "watch") : r.decision === "skip");
  const taken = (DL.rows || []).filter(r => r.decision === "take" && r.pnl != null), tp = taken.reduce((a, r) => a + r.pnl, 0);
  $("dlSum").innerHTML = `<span><b>${c.rounds || 0}</b> rounds</span><span><b>${c.take || 0}</b> grade-A calls</span><span><b>${c.watch || 0}</b> watched</span><span><b>${c.skip || 0}</b> skipped</span>`
    + (taken.length ? `<span>Grade-A calls averaged <b class="${cls(tp)}">${sc(tp / taken.length)}</b> a contract</span>` : "");
  $("dlMore").hidden = rows.length <= 10; setText("dlMore", dlAll ? "Show fewer" : `Show all ${rows.length} rounds`);
  const DEC = {take: ["take", "Called it"], watch: ["watch", "Watched"], skip: ["skip", "Skipped"], pending: ["pending", "Happening now"]}, no = '<span class="dim3">–</span>';
  $("dlRows").innerHTML = (dlAll ? rows : rows.slice(0, 10)).map(r => {
    const d = DEC[r.decision] || ["skip", r.decision];
    const side = r.side ? `<span class="${r.side === "YES" ? "up" : "down"}">${r.side === "YES" ? "▲ UP" : "▼ DOWN"}</span> at ${cents(r.price)}` : no;
    const oth = (r.others || []).length ? ` <span class="dim3">${esc(r.others.map(o => `${o.strategy.replace(/_/g, " ")} said ${o.side === "YES" ? "UP" : "DOWN"}`).join(", "))}.</span>` : "";
    return `<tr class="dl-${d[0]}"><td>${clock(r.open_ts)}</td><td class="num dim">${usd(r.strike)}</td><td class="dec ${d[0]}">${d[1]}</td><td>${side}</td>
      <td>${r.grade ? `${gradeTag(r.grade)} <span class="${cls(r.edge)}">${sc(r.edge)}</span>` : no}</td><td class="why">${esc(human(r.reason || "").replace(/([^.])$/, oth ? "$1." : "$1"))}${oth}</td>
      <td>${r.result ? `<span class="${r.result === "yes" ? "up" : "down"}">${r.result === "yes" ? "▲ UP" : "▼ DOWN"}</span>` : '<span class="dim3">Open</span>'}</td><td class="num">${r.pnl != null ? `<span class="${cls(r.pnl)}">${sc(r.pnl)}</span>` : no}</td></tr>`;
  }).join("") || `<tr><td colspan="8" class="dim">${dlFilter === "calls" ? "No calls yet. The bot waits for grade A." : "Each round gets a row once the bot has watched it."}</td></tr>`;
}
$("dlMore").onclick = () => { dlAll = !dlAll; renderDecisions(); };
document.querySelectorAll("[data-dl]").forEach(b => b.addEventListener("click", () => {
  dlFilter = b.dataset.dl;
  document.querySelectorAll("[data-dl]").forEach(x => x.setAttribute("aria-pressed", x === b ? "true" : "false"));
  renderDecisions();
}));

// ================================================================= PROOF
async function loadProof(){
  let d; try { d = await get("/api/proof"); } catch (e) { setText("prText", "Couldn't load the proof record."); return; }
  const v = d.verdict || {};
  document.querySelector("[data-page=proof]").classList.toggle("quiet", !d.n);
  const TITLE = {collecting: d.n ? "Still collecting" : "No proof yet", go_small: "Good enough to go small", proven: "Proven live", stop: "Stop. It isn't working live", shelved: "Shelved: too few calls"};
  setText("prStage", TITLE[v.stage] || v.label || "–", v.stage || ""); setText("prText", d.n || v.stage === "shelved" ? v.text || "" : "No grade-A call has settled live yet. When one does, its result, the running average and the chart show up here, wins and losses alike.");
  setText("prN", String(d.n || 0)); setText("prWin", d.n ? `${d.wins}, or ${Math.round(100 * d.wins / d.n)}%` : "–");
  setText("prAvg", sc(d.avg), cls(d.avg)); setText("prRange", d.lo == null ? "–" : `${sc(d.lo)} to ${sc(d.hi)}`);
  const L = d.lines || {}, goal = L.look_n || 200, mk = d.mark || {};
  setText("prMark", sc(mk.avg), cls(mk.avg)); setText("prBank", "$" + (d.bank == null ? 1 : d.bank).toFixed(2));
  $("prBar").style.width = Math.min(100, 100 * (d.n || 0) / goal) + "%";
  $("prTick").style.left = 100 * (L.early_stop_n || 30) / goal + "%";
  setText("prProg", `${Math.min(d.n || 0, goal)} of ${goal} rounds to the one look`);
  setText("prNeed", d.pace == null ? "" : `Recent pace: about ${Math.round(d.pace)} in 8 weeks`);
  // running average chart
  const all = d.series || [], skip = all.length > 8 ? 4 : 0, pts = all.slice(skip), vis = pts.slice(Math.min(10, Math.max(0, pts.length - 2)));   // the first few calls are noise: don't let them set the scale
  const ext = vis.flatMap(p => [p.avg, p.lo, p.hi]).filter(v => v != null);
  plot("prPlot", {x: pts.length, y: [Math.max(-.35, Math.min(-.06, ...ext) - .02), Math.min(.35, Math.max(.1, ...ext) + .02)], line: pts.map(p => p.avg), band: pts.map(p => p.lo == null ? null : [p.lo, p.hi]), fmt: v => sc(v),
    refs: [{v: L.backtest || .05, text: "Test +5¢", color: "#46D79F", dash: 1}, {v: 0, text: "0¢", color: "#9A90BB"}],
    tip: i => `After ${i + 1 + skip} rounds: ${sc(pts[i].avg)}` + (pts[i].lo == null ? "" : `, range ${sc(pts[i].lo)} to ${sc(pts[i].hi)}`), empty: "The line starts once two grade-A calls settle."});
  await loadReports(); const f = fade();
  $("fadeBox").hidden = !(f && f.quiet);
  if (f) setText("fadeText", `Only ${f.recent} of the ${f.total} grade-A calls in the full-year test came in the last 3 months. At that pace this won't reach ${goal} rounds any time soon.`);
  // latest calls
  $("prRows").innerHTML = (d.recent || []).map(r => `<tr>
    <td>${esc(new Date(r.opened_ts * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}))}</td>
    <td>${esc((r.coin || "").toUpperCase())}</td><td class="${r.side === "YES" ? "up" : "down"}">${r.side === "YES" ? "▲ UP" : "▼ DOWN"}</td>
    <td class="num">${Math.round(r.price * 100)}¢</td><td class="num">${r.secs_left == null ? "–" : Math.round(r.secs_left / 60) + " min"}</td>
    <td class="num">${r.ask_size == null ? "–" : Math.round(r.ask_size)}</td><td class="num ${cls(r.mark)}">${sc(r.mark)}</td><td class="num ${cls(r.pnl)}">${sc(r.pnl)}</td></tr>`).join("")
    || '<tr><td colspan="8" class="dim">Settled grade-A calls will be listed here.</td></tr>';
  // coins
  $("prCoins").innerHTML = (d.coins || []).map(c => `<div class="kv"><span>${esc(c.name)}
      <span class="tag ${c.counts ? "yes" : "off"}">${c.counts ? "counts" : "not counted yet"}</span>
      ${c.running ? "" : '<span class="tag watch">not running</span>'}</span>
      <span>${c.n ? `${c.n} calls, <span class="${cls(c.avg)}">${sc(c.avg)}</span>` : "0 calls"}</span></div>
      ${!c.counts && c.backtest ? `<div class="note" style="margin:-2px 0 4px">${esc(c.backtest.why)}</div>` : ""}
      ${c.older_rules ? `<div class="note" style="margin:-2px 0 4px">${c.older_rules} calls from older rules not counted</div>` : ""}`).join("");
  const fl = d.fills || {};
  setText("prFillK", fl.known ? `${fl.known} of ${d.calls}` : "None yet"); setText("prFillA", fl.avg_size == null ? "–" : Math.round(fl.avg_size) + " contracts");
  setText("prFillT", fl.known ? `${fl.thin} of ${fl.known}` : "–", fl.known && fl.thin / fl.known > .25 ? "warn" : "");
}

loadReports();
setInterval(pollState, 1000);
setInterval(() => { if (!location.hash || location.hash === "#live") loadDecisions(); }, 15000);
loadDecisions();
setInterval(tickClock, 250);
setInterval(pollChart, 5000);
setInterval(pollCalls, 5000);
setInterval(() => { if (location.hash === "#strategies") loadStrategies(); }, 15000);
setInterval(() => { if (location.hash === "#portfolio") loadMonth(); }, 60000);
setInterval(() => { if (location.hash === "#proof") loadProof(); }, 30000);
