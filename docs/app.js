const GITHUB_RAW_BASE =
  "https://raw.githubusercontent.com/afkkkennn/AXIOM/research/alpha8-live-validation/tracking/alpha8";
const LOCAL_BASE = "../tracking/alpha8";

const state = {
  view: "overview",
  sourceMode: "auto",
  activeBase: GITHUB_RAW_BASE,
  forecasts: null,
  teamPerf: null,
  propPerf: null,
  injuryReport: null,
  health: null,
  markets: null,
  propsRows: null,
  propsLoading: false,
  filters: {
    gameSearch: "",
    gameModel: "alpha.6-calibrated-live",
    propSearch: "",
    propTeam: "ALL",
    propStat: "Pts",
    propMinProb: 0.5,
    injurySearch: "",
    injuryStatus: "ALL",
    marketFilter: "h2h",
  },
};

const TITLES = {
  overview: "Overview",
  games: "Games",
  props: "Player props",
  injuries: "Injuries",
  performance: "Model health",
};

const DESCRIPTIONS = {
  overview: "A clear snapshot of the latest forecasts and how the model is performing.",
  games: "See each matchup, the projected score, and the model's estimated win chances.",
  props: "Explore player stat-line estimates from the latest slate. These are research forecasts, not picks.",
  injuries: "Check the latest official player statuses and team report coverage.",
  performance: "Review results from completed games and compare forecasts with market benchmarks.",
};

function fmtPct(v, d = 1) {
  return v == null || Number.isNaN(v) ? "—" : `${(Number(v) * 100).toFixed(d)}%`;
}
function fmtNum(v, d = 2) {
  return v == null || Number.isNaN(v) ? "—" : Number(v).toFixed(d);
}
function fmtTime(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? iso
    : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function fetchText(relPath) {
  const candidates =
    state.sourceMode === "local"
      ? [LOCAL_BASE]
      : state.sourceMode === "github"
      ? [GITHUB_RAW_BASE]
      : location.hostname === "localhost" || location.hostname === "127.0.0.1"
      ? [LOCAL_BASE, GITHUB_RAW_BASE]
      : [GITHUB_RAW_BASE];

  let lastErr;
  for (const base of candidates) {
    try {
      const res = await fetch(`${base}/${relPath}`, { cache: "no-cache" });
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
      state.activeBase = base;
      return await res.text();
    } catch (e) {
      lastErr = e;
    }
  }
  throw lastErr;
}

async function fetchJson(relPath) {
  return JSON.parse(await fetchText(relPath));
}

function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  if (lines.length < 2) return [];
  const headers = lines[0].split(",");
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    const cols = lines[i].split(",");
    if (cols.length !== headers.length) continue;
    const obj = {};
    for (let j = 0; j < headers.length; j++) obj[headers[j]] = cols[j];
    rows.push(obj);
  }
  return rows;
}

function setBanner(msg) {
  const el = document.getElementById("error-banner");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
  } else {
    el.classList.remove("hidden");
    el.textContent = msg;
  }
}

async function loadCore() {
  setBanner("");
  document.getElementById("last-updated").textContent = "Refreshing Alpha.8 data...";
  try {
    const [forecasts, teamPerf, propPerf, injuryReport, health, markets] = await Promise.all([
      fetchJson("team_run/forecasts.json").catch(() => null),
      fetchJson("team_performance.json").catch(() => null),
      fetchJson("prop_performance.json").catch(() => null),
      fetchJson("injury_report.json").catch(() => null),
      fetchJson("operational_health.json").catch(() => null),
      fetchJson("market_benchmarks.json").catch(() => null),
    ]);
    state.forecasts = forecasts;
    state.teamPerf = teamPerf;
    state.propPerf = propPerf;
    state.injuryReport = injuryReport;
    state.health = health;
    state.markets = markets;

    const isLocal = state.activeBase === LOCAL_BASE;
    document.getElementById("source-pill").textContent = isLocal ? "Local Workspace" : "GitHub Live (Alpha.8)";
    const ts = forecasts?.generated_at_utc || health?.finished_at;
    document.getElementById("last-updated").textContent = ts
      ? `Data updated ${fmtTime(ts)}`
      : "Tracking data loaded";
    render();
  } catch (err) {
    setBanner(`Failed to load dashboard data: ${err.message}`);
  }
}

async function ensurePropsLoaded() {
  if (state.propsRows || state.propsLoading) return;
  state.propsLoading = true;
  renderProps();
  try {
    const csv = await fetchText("props.csv");
    const all = parseCsv(csv);
    // Keep only the most recent 2 tipoff dates for fast interactive browsing
    const dates = [...new Set(all.map((r) => (r.tipoff_at_utc || "").slice(0, 10)))].sort().slice(-2);
    const keep = new Set(dates);
    state.propsRows = all.filter((r) => keep.has((r.tipoff_at_utc || "").slice(0, 10)));
  } catch (err) {
    setBanner(`Could not load props.csv: ${err.message}`);
    state.propsRows = [];
  } finally {
    state.propsLoading = false;
    renderProps();
  }
}

function statusBadge(status) {
  const s = (status || "").toLowerCase();
  if (["ok", "captured", "completed", "submitted", "available"].includes(s))
    return `<span class="badge badge-ok">${esc(status)}</span>`;
  if (["questionable", "probable", "not_submitted", "partial_failure"].includes(s))
    return `<span class="badge badge-warn">${esc(status)}</span>`;
  if (["out", "doubtful", "unavailable", "failed", "timeout"].includes(s))
    return `<span class="badge badge-err">${esc(status)}</span>`;
  return `<span class="badge badge-muted">${esc(status || "unknown")}</span>`;
}

function renderOverview() {
  const el = document.getElementById("view-overview");
  const fList = state.forecasts?.forecasts || [];
  const uniqueGames = new Set(fList.map((f) => f.game_id)).size;
  const baseline = state.teamPerf?.by_model?.["alpha.6-calibrated-live"];
  const propP = state.propPerf;
  const inj = state.injuryReport;
  const health = state.health;

  el.innerHTML = `
    <div class="grid-kpis">
      <div class="card">
        <div class="kpi-label">Upcoming games</div>
        <div class="kpi-val">${uniqueGames}</div>
        <div class="kpi-sub">In the latest forecast</div>
      </div>
      <div class="card">
        <div class="kpi-label">Settled game accuracy</div>
        <div class="kpi-val">${fmtPct(baseline?.accuracy)}</div>
        <div class="kpi-sub">Alpha.6 · ${baseline?.unique_games ?? 0} completed games · Log loss ${fmtNum(baseline?.log_loss, 3)}</div>
      </div>
      <div class="card">
        <div class="kpi-label">Settled prop accuracy</div>
        <div class="kpi-val">${fmtPct(propP?.accuracy)}</div>
        <div class="kpi-sub">${(propP?.n ?? 0).toLocaleString()} completed stat lines · Brier score ${fmtNum(propP?.brier, 3)}</div>
      </div>
      <div class="card">
        <div class="kpi-label">Data feeds</div>
        <div class="kpi-val" style="font-size:18px;margin:10px 0 6px;">${statusBadge(inj?.status)} ${statusBadge(health?.status)}</div>
        <div class="kpi-sub">${inj?.records?.length ?? 0} player reports · Odds requests left ${esc(health?.odds?.remaining_quota ?? "—")}</div>
      </div>
    </div>

    <p class="dashboard-note">Accuracy is the share of predictions that were right. Probability scores show how close the estimated chances were to outcomes; lower is better. Future games are forecasts, not results.</p>

    <div class="two-col">
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Upcoming games</h2>
            <p class="section-description">Latest score and win-chance estimates.</p>
          </div>
          <button class="btn" type="button" onclick="switchView('games')">All games</button>
        </div>
        ${renderGamesSummaryTable(fList)}
      </div>
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Data refresh</h2>
            <p class="section-description">Status of the latest data update.</p>
          </div>
          <button class="btn" type="button" onclick="switchView('performance')">Details</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Stage</th><th>Status</th><th>Finished</th></tr></thead>
            <tbody>
              ${(health?.stages || [])
                .map((s) => `<tr><td>${esc(s.stage)}</td><td>${statusBadge(s.status)}</td><td>${fmtTime(s.finished_at)}</td></tr>`)
                .join("") || `<tr><td colspan="3">No stage data</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;
}

function renderGamesSummaryTable(fList) {
  const rows = fList.filter((f) => f.model_version === state.filters.gameModel).slice(0, 6);
  if (!rows.length) return `<p class="empty-state">No upcoming games in the latest forecast.</p>`;
  return `
    <div class="table-wrap">
      <table>
        <thead><tr><th>Matchup</th><th>Tipoff</th><th>Home Win</th><th>Margin</th><th>Total</th></tr></thead>
        <tbody>
          ${rows
            .map(
              (g) => `<tr>
                <td><strong>${esc(g.away)} @ ${esc(g.home)}</strong></td>
                <td>${fmtTime(g.tipoff_at_utc)}</td>
                <td>${fmtPct(g.home_probability)}</td>
                <td>${g.projected_margin >= 0 ? "+" : ""}${fmtNum(g.projected_margin, 1)}</td>
                <td>${fmtNum(g.projected_total, 1)}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

function renderGames() {
  const el = document.getElementById("view-games");
  const all = state.forecasts?.forecasts || [];
  const models = [...new Set(all.map((f) => f.model_version))];
  const q = state.filters.gameSearch.trim().toLowerCase();

  const byGame = new Map();
  for (const f of all) {
    if (q && !`${f.home} ${f.away}`.toLowerCase().includes(q)) continue;
    if (!byGame.has(f.game_id)) byGame.set(f.game_id, []);
    byGame.get(f.game_id).push(f);
  }

  const cards = [...byGame.values()]
    .map((group) => {
      const primary = group.find((g) => g.model_version === state.filters.gameModel) || group[0];
      const homePct = Math.round((primary.home_probability || 0.5) * 100);
      const awayPct = 100 - homePct;
      return `
        <div class="game-card">
          <div class="game-head">
            <span>${fmtTime(primary.tipoff_at_utc)}</span>
            <span>Box data: ${esc(primary.latest_box_score_date || "—")}</span>
          </div>
          <div class="matchup-row">
            <span>${esc(primary.away)} @ ${esc(primary.home)}</span>
            <span style="font-size:14px;color:var(--accent)">${fmtNum(primary.away_mean, 1)} – ${fmtNum(primary.home_mean, 1)}</span>
          </div>
          <div class="prob-bar" role="img" aria-label="${esc(primary.away)} ${awayPct}% win chance, ${esc(primary.home)} ${homePct}% win chance">
            <div class="prob-away" style="width:${awayPct}%"></div>
            <div class="prob-home" style="width:${homePct}%"></div>
          </div>
          <div class="prob-labels">
            <span>${esc(primary.away)} ${awayPct}%</span>
            <span>Total ${fmtNum(primary.projected_total, 1)} (${primary.total_p10_p90?.join("–") || "—"})</span>
            <span>${esc(primary.home)} ${homePct}%</span>
          </div>
          <div class="model-rows">
            ${group
              .map(
                (m) => `<div class="model-row">
                  <span style="color:var(--muted)">${esc(m.model_version)}</span>
                  <span>${fmtPct(m.home_probability)} · Margin ${m.projected_margin >= 0 ? "+" : ""}${fmtNum(m.projected_margin, 1)}</span>
                </div>`
              )
              .join("")}
          </div>
        </div>
      `;
    })
    .join("");

  el.innerHTML = `
    <div class="controls">
      <input class="text-input" id="game-search" type="search" aria-label="Search games by team" placeholder="Search a team (e.g. BOS)" value="${esc(state.filters.gameSearch)}">
      <select class="select-input" id="game-model" aria-label="Choose forecast model">
        ${models.map((m) => `<option value="${esc(m)}" ${m === state.filters.gameModel ? "selected" : ""}>${esc(m)}</option>`).join("")}
      </select>
    </div>
    <p class="section-description">Win chances are estimates, not certainties. Choose a model to compare forecasts.</p>
    <div class="games-grid">${cards || `<div class="card">No matching games found.</div>`}</div>
  `;

  document.getElementById("game-search").addEventListener("input", (e) => {
    state.filters.gameSearch = e.target.value;
    renderGames();
  });
  document.getElementById("game-model").addEventListener("change", (e) => {
    state.filters.gameModel = e.target.value;
    renderGames();
  });
}

function renderCalibrationSvg(bins) {
  if (!bins?.length) return `<p class="kpi-sub">No calibration bins available.</p>`;
  const w = 520, h = 230, pad = 34;
  const x = (v) => pad + v * (w - pad * 2);
  const y = (v) => h - pad - v * (h - pad * 2);
  const pts = bins.map((b) => `${x(b.forecast)},${y(b.observed)}`).join(" ");
  const dots = bins
    .map(
      (b) =>
        `<circle cx="${x(b.forecast)}" cy="${y(b.observed)}" r="4.5" fill="var(--accent)"><title>Forecast ${fmtPct(
          b.forecast
        )} vs Observed ${fmtPct(b.observed)} (n=${b.n})</title></circle>`
    )
    .join("");
  return `
    <svg viewBox="0 0 ${w} ${h}" width="100%" role="img" aria-label="Calibration chart: predicted chance compared with actual outcome rate" style="max-width:${w}px">
      <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${pad}" stroke="var(--chart-grid)" stroke-dasharray="4 4" />
      <line x1="${pad}" y1="${h - pad}" x2="${w - pad}" y2="${h - pad}" stroke="var(--chart-grid)" />
      <line x1="${pad}" y1="${pad}" x2="${pad}" y2="${h - pad}" stroke="var(--chart-grid)" />
      <polyline fill="none" stroke="var(--accent)" stroke-width="2" points="${pts}" />
      ${dots}
      <text x="${w / 2}" y="${h - 6}" fill="var(--chart-text)" font-size="11" text-anchor="middle">Predicted chance</text>
      <text x="12" y="${h / 2}" fill="var(--chart-text)" font-size="11" text-anchor="middle" transform="rotate(-90 12 ${h / 2})">Actual rate</text>
    </svg>
  `;
}

function renderProps() {
  const el = document.getElementById("view-props");
  const propPerf = state.propPerf;
  const rows = state.propsRows || [];
  const teams = ["ALL", ...new Set(rows.map((r) => r.team).filter(Boolean)).values()].sort();
  const stats = ["ALL", "Pts", "REB", "AST", "3PM", "PRA"];

  const q = state.filters.propSearch.trim().toLowerCase();
  const filtered = rows
    .filter((r) => {
      if (state.filters.propTeam !== "ALL" && r.team !== state.filters.propTeam) return false;
      if (state.filters.propStat !== "ALL" && r.stat !== state.filters.propStat) return false;
      if (Number(r.probability) < state.filters.propMinProb) return false;
      if (q && !`${r.player_name} ${r.team}`.toLowerCase().includes(q)) return false;
      return true;
    })
    .sort((a, b) => Number(b.probability) - Number(a.probability))
    .slice(0, 120);

  el.innerHTML = `
    <div class="two-col" style="margin-bottom:16px;">
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Prop calibration</h2>
            <p class="section-description">Estimated chances compared with actual results.</p>
          </div>
        </div>
        <div class="chart-box">${renderCalibrationSvg(propPerf?.calibration_bins)}</div>
      </div>
      <div class="card">
        <div class="section-header">
          <div>
            <h2 class="section-title">Completed prop results</h2>
            <p class="section-description">Accuracy is the share of stat lines predicted correctly.</p>
          </div>
        </div>
        <div class="kpi-val">${fmtPct(propPerf?.accuracy)}</div>
        <div class="kpi-sub">Across ${(propPerf?.n ?? 0).toLocaleString()} stat lines in ${propPerf?.unique_games ?? 0} games</div>
        <div class="kpi-sub metric-note">Brier score: ${fmtNum(propPerf?.brier, 4)} · Log loss: ${fmtNum(propPerf?.log_loss, 4)}</div>
        <div class="kpi-sub" style="margin-top:8px;color:var(--amber);">${esc(propPerf?.warning || "")}</div>
      </div>
    </div>

    <div class="card">
      <div class="section-header">
      <div>
        <h2 class="section-title">Latest player props (${state.propsLoading ? "Loading..." : `${filtered.length} shown`})</h2>
        <p class="section-description">Chance of reaching each listed stat line, according to the model.</p>
      </div>
      </div>
      <div class="controls">
      <input class="text-input" id="prop-search" type="search" aria-label="Search player props by player or team" placeholder="Search player" value="${esc(state.filters.propSearch)}">
      <select class="select-input" id="prop-team" aria-label="Filter by team">${teams.map((t) => `<option value="${esc(t)}" ${t === state.filters.propTeam ? "selected" : ""}>Team: ${esc(t)}</option>`).join("")}</select>
      <select class="select-input" id="prop-stat" aria-label="Filter by stat">${stats.map((s) => `<option value="${esc(s)}" ${s === state.filters.propStat ? "selected" : ""}>Stat: ${esc(s)}</option>`).join("")}</select>
      <select class="select-input" id="prop-prob" aria-label="Filter by minimum estimated probability">
        <option value="0" ${state.filters.propMinProb === 0 ? "selected" : ""}>Any chance</option>
        <option value="0.5" ${state.filters.propMinProb === 0.5 ? "selected" : ""}>50% or higher</option>
        <option value="0.7" ${state.filters.propMinProb === 0.7 ? "selected" : ""}>70% or higher</option>
        </select>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Player</th><th>Team</th><th>Stat</th><th>Line</th><th>Chance</th><th>Avg stat</th><th>Expected minutes</th><th>Status</th></tr></thead>
          <tbody>
            ${
              state.propsLoading
                ? `<tr><td colspan="8">Loading props.csv...</td></tr>`
                : filtered
                    .map(
                      (r) => `<tr>
                        <td><strong>${esc(r.player_name)}</strong></td>
                        <td>${esc(r.team)}</td>
                        <td>${esc(r.stat)}</td>
                        <td>${esc(r.threshold)}+</td>
                        <td><strong>${fmtPct(r.probability)}</strong></td>
                        <td>${fmtNum(r.conditional_mean, 1)}</td>
                        <td>${fmtNum(r.expected_minutes, 1)}</td>
                        <td>${statusBadge(r.status)}</td>
                      </tr>`
                    )
                    .join("") || `<tr><td colspan="8">No props match current filters.</td></tr>`
            }
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("prop-search").addEventListener("input", (e) => { state.filters.propSearch = e.target.value; renderProps(); });
  document.getElementById("prop-team").addEventListener("change", (e) => { state.filters.propTeam = e.target.value; renderProps(); });
  document.getElementById("prop-stat").addEventListener("change", (e) => { state.filters.propStat = e.target.value; renderProps(); });
  document.getElementById("prop-prob").addEventListener("change", (e) => { state.filters.propMinProb = Number(e.target.value); renderProps(); });
}

function renderInjuries() {
  const el = document.getElementById("view-injuries");
  const inj = state.injuryReport || {};
  const records = inj.records || [];
  const coverage = inj.coverage || [];
  const q = state.filters.injurySearch.trim().toLowerCase();

  const filtered = records.filter((r) => {
    if (state.filters.injuryStatus !== "ALL" && (r.status || "").toLowerCase() !== state.filters.injuryStatus) return false;
    if (q && !`${r.player} ${r.team} ${r.reason}`.toLowerCase().includes(q)) return false;
    return true;
  });

  el.innerHTML = `
    <div class="card" style="margin-bottom:16px;">
      <div class="section-header">
        <h2 class="section-title">Official NBA Injury Report ${statusBadge(inj.status)}</h2>
        <span class="kpi-sub">${inj.source?.report_at_utc ? `Report: ${fmtTime(inj.source.report_at_utc)}` : esc(inj.reason || "")}</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Team</th><th>Report status</th><th>Players listed</th><th>Names not matched</th><th>Tipoff</th></tr></thead>
          <tbody>
            ${coverage
              .map(
                (c) => `<tr>
                  <td><strong>${esc(c.team)}</strong></td>
                  <td>${statusBadge(c.submission)}</td>
                  <td>${c.listed_players ?? 0}</td>
                  <td>${c.unmatched_players ?? 0}</td>
                  <td>${fmtTime(c.tipoff_at_utc)}</td>
                </tr>`
              )
              .join("") || `<tr><td colspan="5">No coverage rows available.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="section-header"><h2 class="section-title">Player Statuses (${filtered.length})</h2></div>
      <div class="controls">
        <input class="text-input" id="inj-search" type="search" aria-label="Search injuries by player, team, or reason" placeholder="Search player or team" value="${esc(state.filters.injurySearch)}">
        <select class="select-input" id="inj-status" aria-label="Filter by injury status">
          ${["ALL", "out", "doubtful", "questionable", "probable", "available"]
            .map((s) => `<option value="${s}" ${s === state.filters.injuryStatus ? "selected" : ""}>Status: ${s}</option>`)
            .join("")}
        </select>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Player</th><th>Team</th><th>Status</th><th>Reason</th></tr></thead>
          <tbody>
            ${filtered
              .map(
                (r) => `<tr>
                  <td><strong>${esc(r.player)}</strong></td>
                  <td>${esc(r.team)}</td>
                  <td>${statusBadge(r.status)}</td>
                  <td>${esc(r.reason)}</td>
                </tr>`
              )
              .join("") || `<tr><td colspan="4">No injury records available.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("inj-search").addEventListener("input", (e) => { state.filters.injurySearch = e.target.value; renderInjuries(); });
  document.getElementById("inj-status").addEventListener("change", (e) => { state.filters.injuryStatus = e.target.value; renderInjuries(); });
}

function renderPerformance() {
  const el = document.getElementById("view-performance");
  const models = Object.entries(state.teamPerf?.by_model || {});
  const marketEntries = Object.entries(state.markets?.team || {}).filter(([k]) =>
    state.filters.marketFilter === "ALL" ? true : k.endsWith(`:${state.filters.marketFilter}`)
  );

  el.innerHTML = `
    <div class="card" style="margin-bottom:16px;">
      <div class="section-header">
        <div>
          <h2 class="section-title">Results by model</h2>
          <p class="section-description">Completed games only. Higher accuracy is better; lower error scores are better.</p>
        </div>
        <span class="kpi-sub">${esc(state.teamPerf?.paired_adaptive_comparison?.status || "")}</span>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Model</th><th>Games</th><th>Accuracy</th><th>Brier score</th><th>Log loss</th><th>Margin error</th><th>Total error</th></tr></thead>
          <tbody>
            ${models
              .map(
                ([name, m]) => `<tr>
                  <td><strong>${esc(name)}</strong></td>
                  <td>${m.unique_games}</td>
                  <td>${fmtPct(m.accuracy)}</td>
                  <td>${fmtNum(m.brier, 4)}</td>
                  <td>${fmtNum(m.log_loss, 4)}</td>
                  <td>${fmtNum(m.margin_mae, 2)}</td>
                  <td>${fmtNum(m.total_mae, 2)}</td>
                </tr>`
              )
              .join("") || `<tr><td colspan="7">No settled models yet.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="section-header">
        <div>
          <h2 class="section-title">Market comparison</h2>
          <p class="section-description">Compare model and market results on matched games.</p>
        </div>
        <select class="select-input" id="market-filter" aria-label="Choose market type">
          ${["h2h", "spreads", "totals", "ALL"]
            .map((m) => `<option value="${m}" ${m === state.filters.marketFilter ? "selected" : ""}>Market: ${m}</option>`)
            .join("")}
        </select>
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Model · Book · Market</th><th>Matched games</th><th>Model accuracy</th><th>Market accuracy</th><th>Model log loss</th><th>Market log loss</th></tr></thead>
          <tbody>
            ${marketEntries
              .slice(0, 40)
              .map(
                ([k, v]) => `<tr>
                  <td>${esc(k)}</td>
                  <td>${v.matched ?? 0}</td>
                  <td>${fmtPct(v.model_accuracy)}</td>
                  <td>${fmtPct(v.market_accuracy)}</td>
                  <td>${fmtNum(v.model_log_loss ?? v.model_mae, 3)}</td>
                  <td>${fmtNum(v.market_log_loss ?? v.market_line_mae, 3)}</td>
                </tr>`
              )
              .join("") || `<tr><td colspan="6">No market benchmarks available.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;

  document.getElementById("market-filter").addEventListener("change", (e) => {
    state.filters.marketFilter = e.target.value;
    renderPerformance();
  });
}

function render() {
  if (state.view === "overview") renderOverview();
  else if (state.view === "games") renderGames();
  else if (state.view === "props") renderProps();
  else if (state.view === "injuries") renderInjuries();
  else if (state.view === "performance") renderPerformance();
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach((b) => {
    const active = b.dataset.view === view;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  document.querySelectorAll(".view").forEach((v) => {
    const active = v.id === `view-${view}`;
    v.classList.toggle("active", active);
    v.hidden = !active;
  });
  document.getElementById("page-title").textContent = TITLES[view] || view;
  document.getElementById("view-description").textContent = DESCRIPTIONS[view] || "";
  if (view === "props") ensurePropsLoaded();
  render();
}

window.switchView = switchView;

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchView(btn.dataset.view));
});
document.getElementById("refresh-btn").addEventListener("click", loadCore);
document.getElementById("source-select").addEventListener("change", (e) => {
  state.sourceMode = e.target.value;
  state.propsRows = null;
  loadCore();
});

loadCore();
