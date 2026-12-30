// Standalone research controls. Replays never save dashboard rules or replace the live blend.
(() => {
  const form = $("replayForm"), result = $("rpResults"), status = $("rpStatus");
  const colors = ["#ba9eff", "#f4c668", "#55d8c1", "#70bafa", "#ff8a9b"];
  for (const [coin,name] of Object.entries(NAMES)) $("rpCoin").add(new Option(name, coin));
  let revision = 0;
  function clear(){
    revision++;
    result.replaceChildren();
    status.textContent = "";
    const values = new FormData(form);
    $("rpCmd").textContent = "python -m s33k3r.history --coin " + values.get("coin") +
      " --days " + (Number(values.get("days")) + 14);
  }
  form.addEventListener("input", clear);
  form.addEventListener("reset", () => setTimeout(clear, 0));
  form.addEventListener("invalid", () => { form.querySelector("details").open = true; }, true);
  clear();

  function chart(d){
    const series = d.rows.flatMap(r => r.curve.map(p => p[1]));
    if (!series.length) return "";
    const high = Math.max(0, ...series), low = Math.min(0, ...series);
    const y = v => (165 - 150*(v-low)/(high-low || 1)).toFixed(2);
    const x = t => (1000*(t-d.start)/(d.end-d.start)).toFixed(2);
    const lines = d.rows.map((r,i) => {
      if (!r.n) return "";
      let last = 0, points = "0," + y(0);
      for (const [ts,net] of r.curve){
        points += " " + x(ts) + "," + y(last) + " " + x(ts) + "," + y(net);
        last = net;
      }
      return '<polyline fill="none" stroke-width="2" vector-effect="non-scaling-stroke" stroke="' +
        colors[i] + '" points="' + points + ' 1000,' + y(last) + '"/>';
    });
    return '<div class="note">Cumulative simulated net · ' + money(low) + ' to ' + money(high) +
      ' · dashed line at zero</div><svg viewBox="0 0 1000 180" preserveAspectRatio="none" role="img" aria-label="Cumulative net by strategy">' +
      '<path d="M0 ' + y(0) + 'h1000" stroke="currentColor" opacity=".5" stroke-dasharray="6 7"/>' + lines.join("") + '</svg>';
  }
  function render(d, coin){
    const date = n => new Date(n*1000).toISOString().slice(0,16).replace("T"," ");
    const trained = d.folds.filter(f => f.ready).length;
    status.textContent = coin.toUpperCase() + " · " + date(d.start) + " – " + date(d.end) +
      " UTC · " + d.complete + " fully covered rounds out of " + d.rounds + " stored (" + Math.round((d.end-d.start)/900) + " possible slots) · " +
      d.blend_rounds + " rounds with Early Blend inputs · " + trained + "/" + d.folds.length + " trained folds. Training rounds per fold: " + d.folds.map(f => f.training).join(", ") + ".";
    const rows = d.rows.map((r,i) => {
      const name = '<tr><td><span class="rp-key" style="background:' + colors[i] + '"></span>' + esc(r.name) + '</td>';
      if (!r.n) return name + '<td>0</td><td colspan="6">No matching entries</td></tr>';
      const interval = r.low == null ? "–" : sc(r.low) + " to " + sc(r.high);
      return name + '<td>' + r.n + '</td><td>' + pct(r.win) + '</td><td>' + sc(r.estimated) +
        '</td><td>' + sc(r.avg) + '</td><td>' + interval + '</td><td class="' + cls(r.total) +
        '">' + money(r.total) + '</td><td>' + dollars(r.dd) + '</td></tr>';
    });
    const warnings = [];
    if (d.complete < d.rounds || d.rounds < (d.end-d.start)/900)
      warnings.push("Incomplete coverage. Missing observations can change entry timing and results.");
    if (trained < d.folds.length) warnings.push("Early Blend skips folds without enough training history.");
    if (Date.now()/1000 - d.end > 86400 && !$("rpDate").value) warnings.push("Local history ends over 24 hours ago.");
    result.innerHTML = '<p class="note" style="color:var(--amber)">' + esc(warnings.join(" ")) +
      '</p><div class="tbl"><table><thead><tr><th>Preset</th><th>Calls</th><th>Won</th><th>Est. edge</th><th>Net each</th>' +
      '<th>Approx. 95% range</th><th>Total</th><th>Max drawdown</th></tr></thead><tbody>' + rows.join("") +
      '</tbody></table></div>' + chart(d) + '<p class="note">Edge, net each and the range for mean net are per contract. Totals and drawdown use ' +
      d.size + ' contracts per call. The range assumes independent calls and can understate uncertainty. Variants overlap. Do not add their totals.</p>';
  }
  form.onsubmit = async e => {
    e.preventDefault();
    clear();
    const current = revision, params = new URLSearchParams(new FormData(form));
    if ($("rpDate").value) params.set("end", $("rpDate").valueAsNumber / 1000 + 86400);
    $("rpRun").disabled = true;
    status.textContent = "Replaying settled rounds and fitting earlier weeks…";
    try {
      const r = await fetch("/api/replay?" + params, {cache:"no-store"});
      const data = await r.json();
      if (revision !== current) return;
      if (!r.ok) throw Error(typeof data.detail === "string" ? data.detail : "Check the replay settings.");
      render(data, params.get("coin"));
    } catch (err){
      if (revision === current){
        status.textContent = err.message;
        $("replayLab").querySelector("details:last-child").open = true;
      }
    } finally { $("rpRun").disabled = false; }
  };
})();
