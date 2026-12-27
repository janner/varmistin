/* Varmistin UI: evidence-first run view. No build step, no dependencies. */
"use strict";

const view = document.getElementById("view");
const state = { token: localStorage.getItem("varmistin_token") || "", runs: [] };

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[c]));

const when = (epoch) => (epoch ? new Date(epoch * 1000).toLocaleString("fi-FI") : "—");
const duration = (run) => (run.started_at && run.finished_at
  ? `${Math.round(run.finished_at - run.started_at)} s` : "—");
const money = (eur) => (eur === null || eur === undefined ? "—" : `${Number(eur).toFixed(4)} €`);
const ext = (path) => (String(path).split(".").pop() || "").toLowerCase();

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const response = await fetch(path, { ...options, headers });
  if (response.status === 401) {
    throw new ApiError(401, "Token puuttuu tai on väärä. Syötä token yläpalkkiin.");
  }
  if (!response.ok) {
    throw new ApiError(response.status, (await response.text()).slice(0, 300));
  }
  return response;
}

const getJson = async (path) => (await api(path)).json();

async function blobUrl(runId, path) {
  const response = await api(`/api/runs/${encodeURIComponent(runId)}/evidence/${path}`);
  return URL.createObjectURL(await response.blob());
}

async function download(runId, path) {
  const url = await blobUrl(runId, path);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = path.split("/").pop();
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function badge(outcome) {
  return `<span class="badge outcome-${esc(outcome)}">${esc(outcome || "kesken")}</span>`;
}

function errorBox(error) {
  view.innerHTML = `<div class="panel stack"><p class="error">${esc(error.message)}</p>
    <p class="small muted">${esc(error.status || "")}</p></div>`;
}

function tokenForm() {
  const form = document.getElementById("token-form");
  const input = document.getElementById("token");
  input.value = state.token;
  form.onsubmit = (event) => {
    event.preventDefault();
    state.token = input.value.trim();
    if (state.token) localStorage.setItem("varmistin_token", state.token);
    else localStorage.removeItem("varmistin_token");
    route();
  };
}

function nav(name) {
  document.querySelectorAll("[data-nav]").forEach((link) => {
    link.classList.toggle("active", link.dataset.nav === name);
  });
}

/* --- Runs --------------------------------------------------------------- */

async function renderRuns() {
  nav("runs");
  view.innerHTML = '<p class="muted">Ladataan…</p>';
  try {
    state.runs = (await getJson("/api/runs")).runs;
  } catch (error) { return errorBox(error); }
  const repos = [...new Set(state.runs.map((run) => run.repo).filter(Boolean))].sort();
  const outcomes = [...new Set(state.runs.map((run) => run.outcome).filter(Boolean))].sort();

  view.innerHTML = `
    <div class="spread"><h1>Ajot</h1>
      <div class="row">
        <select id="f-repo"><option value="">kaikki repot</option>
          ${repos.map((repo) => `<option>${esc(repo)}</option>`).join("")}</select>
        <select id="f-outcome"><option value="">kaikki tulokset</option>
          ${outcomes.map((outcome) => `<option>${esc(outcome)}</option>`).join("")}</select>
        <button id="refresh">Päivitä</button>
      </div>
    </div>
    <div class="panel" style="margin-top:12px">
      <table>
        <thead><tr><th>Aika</th><th>Repo</th><th>Revisio</th><th>Tulos</th>
          <th>Kesto</th><th>Kustannus</th></tr></thead>
        <tbody id="rows"></tbody>
      </table>
      <p id="empty" class="empty" hidden>Ei ajoja.</p>
    </div>`;

  const paint = () => {
    const repo = document.getElementById("f-repo").value;
    const outcome = document.getElementById("f-outcome").value;
    const rows = state.runs.filter((run) =>
      (!repo || run.repo === repo) && (!outcome || run.outcome === outcome));
    document.getElementById("rows").innerHTML = rows.map((run) => `
      <tr>
        <td class="num"><a href="#/run/${esc(run.id)}">${esc(when(run.created_at))}</a></td>
        <td>${esc(run.repo)}</td>
        <td class="num small">${esc((run.revision_sha || "").slice(0, 8) || "—")}</td>
        <td>${badge(run.outcome)}${run.phase && !run.outcome
          ? ` <span class="small muted">${esc(run.phase)}</span>` : ""}</td>
        <td class="num">${duration(run)}</td>
        <td class="num">${money(run.cost_eur)}</td>
      </tr>`).join("");
    document.getElementById("empty").hidden = rows.length > 0;
  };
  document.getElementById("f-repo").onchange = paint;
  document.getElementById("f-outcome").onchange = paint;
  document.getElementById("refresh").onclick = () => renderRuns();
  paint();
}

/* --- Run detail --------------------------------------------------------- */

const isMedia = (path) => ["png", "jpg", "jpeg", "webm"].includes(ext(path));

function criteriaTable(scenario, doc) {
  const expected = new Map((doc?.expected || []).map((item) => [item.id, item]));
  return `<table>
    <thead><tr><th>Kriteeri</th><th>Tulos</th><th>Expected</th><th>Observed</th>
      <th>Todiste</th></tr></thead>
    <tbody>${(scenario.criteria || []).map((criterion) => {
      const want = expected.get(criterion.id) || {};
      const ears = want.ears ? `<div class="small muted">${esc(want.ears)}</div>` : "";
      const expectedText = want.check?.expected
        ?? (want.check?.matcher === "be_visible" ? "näkyvissä" : want.check?.kind ?? "");
      const observed = criterion.observed ?? criterion.error ?? "";
      return `<tr>
        <td><strong>${esc(criterion.id)}</strong>${ears}</td>
        <td>${badge(criterion.outcome)}</td>
        <td>${esc(expectedText)}</td>
        <td>${criterion.outcome === "passed" ? '<span class="muted">—</span>'
          : `<span class="${criterion.outcome === "bugs" ? "error" : "muted"}">${esc(observed)}</span>`}</td>
        <td>${(criterion.evidence || []).map((path) => {
          const name = esc(path.split("/").pop());
          return `<button class="small" data-evidence="${esc(path)}" data-kind="${esc(ext(path))}">${name}</button>`;
        }).join(" ")}</td>
      </tr>`;
    }).join("")}</tbody></table>`;
}

function scenarioBlock(scenario, doc) {
  // fix-prompt.md is written only for bugs/failed scenarios (reporter._NEEDS_FIX).
  const failing = ["bugs", "failed"].includes(scenario.outcome);
  const handoffable = failing || ["blocked", "blockers"].includes(scenario.outcome);
  return `<section class="panel scenario" data-scenario="${esc(scenario.id)}">
    <div class="scenario-head">
      <h3 style="margin:0">${esc(doc?.title || scenario.id)}</h3>
      ${badge(scenario.outcome)}
      <span class="small muted">${esc(scenario.id)}${scenario.flaky ? " · flaky" : ""}
        ${scenario.proposed ? " · ehdotus" : ""}</span>
      <span class="row" style="margin-left:auto">
        ${scenario.proposed ? `<button class="small" data-approve="${esc(scenario.id)}">Hyväksy kirjastoon</button>` : ""}
        ${failing ? `<button class="small" data-fixprompt="${esc(scenario.id)}">Näytä fix-prompt</button>` : ""}
        ${handoffable ? `<button class="small" data-kanban="${esc(scenario.id)}">Luo kanban-kortti</button>` : ""}
      </span>
    </div>
    ${criteriaTable(scenario, doc)}
    <div class="media" data-media="${esc(scenario.id)}"></div>
    <div data-http="${esc(scenario.id)}"></div>
    <details class="small" style="margin-top:8px"><summary>Askeleet</summary>
      <pre>${esc(JSON.stringify(doc?.steps || [], null, 1))}</pre></details>
  </section>`;
}

async function fillMedia(runId, scenarioId, evidence) {
  const box = document.querySelector(`[data-media="${CSS.escape(scenarioId)}"]`);
  if (!box) return;
  const pieces = [];
  for (const row of evidence) {
    const name = row.path.split("/").pop();
    if (row.kind === "screenshot") {
      pieces.push(`<figure><img alt="kuvakaappaus ${esc(name)}" data-img="${esc(row.path)}">
        <figcaption class="small muted">${esc(name)}</figcaption></figure>`);
    } else if (row.kind === "video") {
      pieces.push(`<figure><video controls preload="metadata" data-video="${esc(row.path)}"></video>
        <figcaption class="small muted">${esc(name)}</figcaption></figure>`);
    } else if (!row.criterion_id && row.kind !== "http") {
      // Scenario-level files the page cannot show inline (trace.zip, steps.log).
      pieces.push(`<button class="small" data-evidence="${esc(row.path)}">${esc(name)}</button>`);
    }
  }
  box.innerHTML = pieces.join("");
  for (const img of box.querySelectorAll("[data-img]")) {
    blobUrl(runId, img.dataset.img).then((url) => { img.src = url; }).catch(() => {});
  }
  for (const video of box.querySelectorAll("[data-video]")) {
    blobUrl(runId, video.dataset.video).then((url) => { video.src = url; }).catch(() => {});
  }
}

async function fillHttp(runId, scenarioId, evidence) {
  const box = document.querySelector(`[data-http="${CSS.escape(scenarioId)}"]`);
  if (!box) return;
  const rows = evidence.filter((row) => row.kind === "http").slice(0, 40);
  const data = await Promise.all(rows.map(async (row) => {
    try {
      const response = await api(`/api/runs/${encodeURIComponent(runId)}/evidence/${row.path}`);
      return await response.json();
    } catch { return null; }
  }));
  const present = data.filter(Boolean);
  if (!present.length) return;
  box.innerHTML = `<details style="margin-top:8px"><summary class="small">
      HTTP-loki (${present.length}${evidence.filter((row) => row.kind === "http").length > 40 ? "+" : ""})</summary>
    <table><thead><tr><th>Metodi</th><th>Polku</th><th>Status</th><th>Kesto</th></tr></thead>
    <tbody>${present.map((row) => `<tr>
      <td class="num">${esc(row.request?.method)}</td>
      <td class="small">${esc(row.request?.url)}</td>
      <td class="num ${String(row.response?.status || "").startsWith("5") ? "error" : ""}">
        ${esc(row.response?.status)}</td>
      <td class="num">${row.response?.duration_ms === null || row.response?.duration_ms === undefined
        ? "—" : `${esc(row.response.duration_ms)} ms`}</td></tr>`).join("")}</tbody></table></details>`;
}

async function renderRun(runId) {
  nav("runs");
  view.innerHTML = '<p class="muted">Ladataan…</p>';
  try {
    const detail = await getJson(`/api/runs/${encodeURIComponent(runId)}`);
    const run = detail.run;
    const evidence = detail.manifest?.evidence || [];
    // result.json carries the criteria; the ledger rows are the fallback for unfinishe runs.
    const scenarios = (detail.result?.scenarios || []).length ? detail.result.scenarios
      : (detail.scenarios || []).map((row) => ({ id: row.scenario_id, outcome: row.outcome,
          flaky: Boolean(row.flaky), proposed: false, criteria: [] }));
    const docs = {};
    await Promise.all(scenarios.map(async (scenario) => {
      try { docs[scenario.id] = await getJson(
        `/api/runs/${encodeURIComponent(runId)}/scenarios/${encodeURIComponent(scenario.id)}`); }
      catch { docs[scenario.id] = null; }
    }));

    view.innerHTML = `
      <div class="spread" style="margin-bottom:8px">
        <div><a href="#/" class="small">← Ajot</a>
          <h1 style="margin-top:4px">${esc(run.repo)} <span class="small muted">${esc(run.id)}</span></h1>
          <p class="small muted">revisio ${esc((run.revision_sha || "").slice(0, 12) || "—")}
            · trigger ${esc(run.trigger)} · ${esc(when(run.created_at))}
            · kesto ${duration(run)} · kustannus ${money(run.cost_eur)}</p></div>
        <div class="row">
          <button id="refresh">Päivitä</button>
          ${!run.outcome ? '<button id="stop" class="primary">Stop run</button>' : ""}
        </div>
      </div>
      <div class="panel verdict verdict-${esc(run.outcome)}">
        ${badge(run.outcome || run.phase)}
        <span>${scenarios.length} skenaariota</span>
        ${detail.manifest?.blocked ? `<span class="error">blocked: ${esc(detail.manifest.blocked.reason)}</span>` : ""}
        <span class="small muted">${esc(run.env_fingerprint || "")}</span>
      </div>
      <div id="scenarios"></div>`;

    const host = document.getElementById("scenarios");
    host.innerHTML = scenarios.map((scenario) =>
      scenarioBlock(scenario, docs[scenario.id])).join("")
      || '<p class="empty">Tässä ajossa ei ole skenaarioita.</p>';

    for (const scenario of scenarios) {
      const own = evidence.filter((row) => row.scenario_id === scenario.id);
      fillMedia(run.id, scenario.id, own);
      fillHttp(run.id, scenario.id, own);
    }

    view.querySelectorAll("[data-evidence]").forEach((button) => {
      button.onclick = async () => {
        const path = button.dataset.evidence;
        if (isMedia(path)) window.open(await blobUrl(run.id, path), "_blank");
        else download(run.id, path).catch((error) => alert(error.message));
      };
    });

    view.querySelectorAll("[data-fixprompt]").forEach((button) => {
      button.onclick = async () => {
        try {
          const text = await (await api(`/api/runs/${encodeURIComponent(run.id)}/fix-prompt`)).text();
          const dialog = document.createElement("dialog");
          dialog.innerHTML = `<div class="spread"><h3 style="margin:0">fix-prompt.md</h3>
              <button id="copy">Kopioi</button></div><pre>${esc(text)}</pre>
            <button id="close">Sulje</button>`;
          document.body.append(dialog);
          dialog.showModal();
          dialog.querySelector("#close").onclick = () => { dialog.close(); dialog.remove(); };
          dialog.querySelector("#copy").onclick = () =>
            navigator.clipboard.writeText(text).then(() => { dialog.querySelector("#copy").textContent = "Kopioitu"; });
        } catch (error) { alert(error.message); }
      };
    });

    view.querySelectorAll("[data-kanban]").forEach((button) => {
      button.onclick = async () => {
        button.disabled = true;
        try {
          const response = await api(`/api/runs/${encodeURIComponent(run.id)}/handoff`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ scenario: button.dataset.kanban, kanban: true }),
          });
          const out = await response.json();
          button.textContent = `Kortti ${out.ref || ""}`;
        } catch (error) { button.disabled = false; alert(error.message); }
      };
    });

    view.querySelectorAll("[data-approve]").forEach((button) => {
      button.onclick = async () => {
        button.disabled = true;
        try {
          await api(`/api/scenarios/${encodeURIComponent(run.id)}/${encodeURIComponent(button.dataset.approve)}/approve`,
            { method: "POST" });
          button.textContent = "Hyväksytty";
        } catch (error) { button.disabled = false; alert(error.message); }
      };
    });

    const stop = document.getElementById("stop");
    if (stop) stop.onclick = async () => {
      if (!confirm("Pysäytetään ajo (tila superseded)?")) return;
      try {
        await api(`/api/runs/${encodeURIComponent(run.id)}/stop`, { method: "POST" });
        route();
      } catch (error) { alert(error.message); }
    };
    document.getElementById("refresh").onclick = () => route();
  } catch (error) { errorBox(error); }
}

/* --- Scenarios ---------------------------------------------------------- */

async function renderScenarios() {
  nav("scenarios");
  view.innerHTML = '<p class="muted">Ladataan…</p>';
  try {
    if (!state.runs.length) state.runs = (await getJson("/api/runs")).runs;
  } catch (error) { return errorBox(error); }
  const repos = [...new Set(state.runs.map((run) => run.repo).filter(Boolean))].sort();
  view.innerHTML = `
    <div class="spread"><h1>Skenaariot</h1>
      <select id="repo">${repos.map((repo) => `<option>${esc(repo)}</option>`).join("")}</select>
    </div>
    <div id="library" style="margin-top:12px"></div>`;
  const repoSelect = document.getElementById("repo");
  const load = async () => {
    const box = document.getElementById("library");
    box.innerHTML = '<p class="muted">Ladataan…</p>';
    try {
      const library = await getJson(`/api/scenarios?repo=${encodeURIComponent(repoSelect.value)}`);
      box.innerHTML = library.saved.map((item) => `<details class="panel scenario">
          <summary><strong>${esc(item.id)}</strong></summary>
          <pre>${esc(item.yaml)}</pre></details>`).join("")
        || '<p class="empty">Kirjastossa ei ole skenaarioita.</p>';
    } catch (error) {
      box.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    }
  };
  repoSelect.onchange = load;
  if (repos.length) load();
}

/* --- Handoffs ----------------------------------------------------------- */

async function renderHandoffs() {
  nav("handoffs");
  view.innerHTML = '<p class="muted">Ladataan…</p>';
  try {
    const rows = (await getJson("/api/handoffs")).handoffs;
    view.innerHTML = `<h1>Handoffit</h1>
      <div class="panel" style="margin-top:12px">
        <table><thead><tr><th>Aika</th><th>Ajo</th><th>Skenaario</th><th>Kohde</th>
          <th>Viite</th><th>Body sha256</th></tr></thead>
        <tbody>${rows.map((row) => `<tr>
          <td class="num">${esc(when(row.created_at))}</td>
          <td><a href="#/run/${esc(row.run_id)}">${esc(row.run_id)}</a>
            <div class="small muted">${esc(row.repo || "")}</div></td>
          <td>${esc(row.scenario_id)}</td>
          <td>${esc(row.target)}</td>
          <td class="small">${esc(row.ref || "—")}</td>
          <td class="small muted">${esc((row.body_sha || "").slice(0, 20))}…</td>
        </tr>`).join("")}</tbody></table>
        ${rows.length ? "" : '<p class="empty">Ei handoffeja.</p>'}
      </div>`;
  } catch (error) { errorBox(error); }
}

/* --- Router ------------------------------------------------------------- */

function route() {
  const hash = location.hash.replace(/^#/, "") || "/";
  if (hash === "/" || hash === "") return renderRuns();
  if (hash === "/scenarios") return renderScenarios();
  if (hash === "/handoffs") return renderHandoffs();
  const match = hash.match(/^\/run\/([^/]+)$/);
  if (match) return renderRun(decodeURIComponent(match[1]));
  view.innerHTML = '<p class="empty">Ei löytynyt.</p>';
}

tokenForm();
window.addEventListener("hashchange", route);
if (/^\/runs\/[^/]+$/.test(location.pathname)) {
  // The PR comment links /runs/<id>; the router lives on the hash.
  location.replace(`/#/run/${location.pathname.split("/").pop()}`);
} else {
  route();
}
