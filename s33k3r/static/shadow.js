// Private dashboard only. This module has no alert or trade handlers.
(() => {
  const lab = $("shadowLab");
  if (!lab) return;
  const note = text => '<p class="note">' + esc(text) + '</p>';
  const title = text => '<h3>' + esc(text) + '</h3>';
  const net = v => v == null ? "–" : sc(v);
  function table(columns, rows){
    if (!rows.length) return note("No settled observations yet.");
    return '<div class="tbl"><table><thead><tr>' + columns.map(x => "<th>" + esc(x) + "</th>").join("") +
      "</tr></thead><tbody>" + rows.map(row => "<tr>" + row.map(x => "<td>" + esc(x) + "</td>").join("") +
      "</tr>").join("") + "</tbody></table></div>";
  }
  function card(coin, status, v){
    let html = '<div class="sh-box"><strong>' + esc(coin) + ' · ' + esc(status) + '</strong>';
    if (!v) return html + note(status === "Offline" ? "No fresh snapshot from this coin’s bot." : "Waiting for an active strategy call.") + "</div>";
    const reasons = v.reasons.join(" · ") || (v.recorded ? "Already logged this round" : "All paper checks cleared");
    const points = Object.entries(v.points).map(([k,n]) => "<span>" + esc(k.replace(" /"," " + n + "/")) + "</span>").join("");
    return html + '<div class="sh-score">' + esc(v.grade) + " · " + v.score + '/100</div>' +
      '<div class="sh-label">' + esc(v.name) + " · " + esc(v.side) + " · " + esc(v.regime) +
      "<br>Ask " + cents(v.price) + " · Estimated edge " + sc(v.edge) + '</div><div class="sh-points">' + points +
      '</div><p class="note sh-warn">' + esc(reasons) + "</p></div>";
  }
  function render(d){
    $("shadowScan").innerHTML = title("Monitored coins") +
      '<div class="sh-grid">' + d.scan.map(r => card(r.coin, r.status, r.best)).join("") + "</div>" +
      note("Best active candidate per running coin. A skip shows the original rejected snapshot. Paper entries require 85 points, at least 6¢ net edge, sufficient depth and all filters.");
    const latest = d.recent[0];
    const recent = d.recent.map(r => {
      const v = r.first, p = r.pick;
      return [r.ticker, v.name, v.side, v.grade + " · " + v.score, cents(v.price),
        p ? cents(p.price) + " (+" + Math.round(p.ts-v.ts) + "s)" : r.closed ? "Skipped" : v.decision,
        net(r.baseline), net(r.paper), v.reasons.join(" · ") || "Cleared"];
    });
    const board = d.board.map(r => [r.name + " · " + r.version, r.base.n, r.paper.n, net(r.base.net),
      r.paper.n ? net(r.paper.net) : "–", net(r.delta), pct(r.paper.win), net(r.paper.avg),
      r.paper.n ? cents(r.paper.dd) : "–", r.avoided, r.missed]);
    const body = title("Strategy leaderboard") +
      table(["Strategy · rules","Calls","Entered","Baseline","Shadow","Change","Won","Avg net","Max drawdown","Losses avoided","Wins missed"],board) +
      note("Current coin only. Ranked by total simulated net after fees, then smaller drawdown and higher win rate. One contract per call. A skipped trade contributes zero. Rule versions are separate.") +
      title("Latest first call") + (latest ? card(latest.ticker, latest.first.decision, latest.first) :
        note("Recording starts with the next new call. Old calls are excluded because their original inputs are unavailable.")) +
      title("Entry history") + table(["Round","Strategy","Side","First grade","First ask","Shadow ask","Baseline","Shadow","First checks"], recent) +
      title("First calls by grade") + table(["Grade","Settled","Won","Avg net","Total net"],
        d.grades.map(r => [r.grade,r.n,pct(r.win),net(r.avg),r.n ? net(r.net) : "–"])) +
      note("S ≥ 95 · A+ ≥ 90 · A ≥ 85 · B+ ≥ 80 · B ≥ 75 · C ≥ 65 · D below 65. Counts include rejected calls.") +
      title("Strategy by market condition") + table(["Strategy · rules · condition","Calls","Won","Avg net","Drawdown"],
        d.regimes.map(r => [r.label,r.n,pct(r.win),net(r.avg),cents(r.dd)])) +
      title("Why calls stayed out") + table(["First check","Losses avoided","Wins missed","Skipped net"],
        d.filters.map(r => [r.reason,r.avoided,r.missed,net(r.net)])) +
      note("Reasons overlap. These are outcomes of skipped calls, not isolated effects of each filter.") +
      title("Rolling review") + (d.reviews.map(note).join("") ||
        note("No suggested tests yet. Regime reviews require 30 calls and consistent results in both halves.")) +
      note("At 60+ calls, the lab tests score thresholds on older calls and checks the selected threshold on newer ones. Each group needs at least 10 calls per split. This rolling check is exploratory. Rules and model weights never change automatically.");
    if (body !== render.last){ $("shadowBody").innerHTML = body; render.last = body; }
  }
  let busy = false;
  async function refresh(){
    if (busy || !lab.open || location.hash !== "#results" || document.hidden) return;
    busy = true;
    try {
      const r = await fetch("/api/shadow", {cache:"no-store", signal:AbortSignal.timeout(4500)});
      if (!r.ok) throw Error();
      render(await r.json());
      $("shadowStatus").textContent = "Updated " + new Date().toLocaleTimeString();
    } catch {
      $("shadowScan").replaceChildren();
      $("shadowStatus").textContent = "Scanner unavailable. Any history below is from the last refresh.";
    } finally { busy = false; }
  }
  $("openShadow").onclick = () => { lab.open = true; setTimeout(refresh, 100); };
  lab.addEventListener("toggle", refresh);
  window.addEventListener("hashchange", refresh);
  document.addEventListener("visibilitychange", refresh);
  setInterval(refresh, 5000);
})();
