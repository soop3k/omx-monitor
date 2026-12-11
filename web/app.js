"use strict";

// State and formatting
const $ = id => document.getElementById(id);
const state = {
  tab: "agents",
  snapshot: { runs: [] }, runId: null, agentId: null,
  paused: false, loading: false, detailLoading: false,
  replying: false, showOtherAgents: false,
  detail: null, detailTab: "overview", tail: true, offset: 0, limit: 100, detailSeq: 0,
};

const STATUS = {
  working: "Pracuje", idle: "Oczekuje", done: "Zakończony",
  completed: "Zakończony", blocked: "Blokada", failed: "Błąd",
  error: "Błąd", interrupted: "Przerwany", offline: "Offline",
  unknown: "Nieznany", stale: "Brak aktywności", draining: "Kończy", waiting: "Czeka na agentów", running: "Pracuje", busy: "Pracuje",
};
const EVENT_LABEL = {
  user: "Użytkownik / polecenie", assistant: "Agent",
  tool_call: "Wywołanie narzędzia", tool_output: "Wynik narzędzia",
  event: "Zdarzenie", tool: "Narzędzie",
};

function node(tag, className = "", value = null) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== null) element.textContent = String(value);
  return element;
}

function button(label, handler) {
  const element = node("button", "", label);
  element.addEventListener("click", handler);
  return element;
}

function formatNumber(value) {
  return typeof value === "number" ? value.toLocaleString("pl-PL") : "—";
}

function formatDate(value) {
  return value ? new Date(typeof value === "number" ? value * 1000 : value).toLocaleString("pl-PL") : "—";
}

function duration(value) {
  if (value == null || !Number.isFinite(value)) return "—";
  const seconds = Math.max(0, Math.floor(value));
  return Math.floor(seconds / 3600) + "h " + Math.floor(seconds % 3600 / 60) + "m " + seconds % 60 + "s";
}

function currentRun() {
  return state.snapshot.runs.find(run => run.id === state.runId);
}

function currentAgent() {
  return currentRun()?.agents.find(agent => agent.id === state.agentId);
}

function matches(query, ...values) {
  return values.join(" ").toLowerCase().includes(query.toLowerCase());
}

function pill(status, source = "") {
  const element = node("span", "pill", STATUS[status] || status);
  if (Object.hasOwn(STATUS, status)) element.classList.add(status);
  element.title = source;
  return element;
}

function empty(message) {
  return node("div", "empty", message);
}

function resetDetails() {
  state.agentId = null;
  state.detailTab = "overview";
  state.detail = null;
  $("filter").value = "messages";
  state.detailLoading = false;
  state.detailSeq++;
  $("reply-message").value = "";
  $("reply-status").textContent = "";
}

function selectRun(runId) {
  state.runId = runId;
  state.showOtherAgents = false;
  resetDetails();
  render();
}

function selectAgent(agentId) {
  resetDetails();
  state.agentId = agentId;
  state.tail = true;
  state.offset = 0;
  $("chat").textContent = "Wczytywanie…";
  render();
}

// Sidebar and session summary
function renderRuns() {
  const visible = state.snapshot.runs.filter(run =>
    run.active &&
    matches($("run-search").value, run.title, run.cwd, run.id)
  );
  if (!visible.some(run => run.id === state.runId)) {
    state.runId = visible[0]?.id || null;
    state.showOtherAgents = false;
    resetDetails();
  }
  $("run-count").textContent = visible.length;
  $("runs").replaceChildren(...visible.map(run => {
    const item = button("", () => selectRun(run.id));
    item.className = "run" + (run.id === state.runId ? " selected" : "");
    const title = node("strong");
    title.append(node("span", "dot" + (run.active ? " active" : "")), run.title);
    item.append(title, node("small", "", run.cwd || run.home),
      node("small", "", run.agents.length + " agentów"));
    return item;
  }));
  if (!visible.length) $("runs").append(empty("Brak aktywnych sesji OMX."));
  $("scan-info").textContent = "";
  $("warnings").replaceChildren(...(state.snapshot.warnings || []).map(
    warning => node("div", "notice", warning)
  ));
}

function metric(label, value, note = "") {
  const card = node("div", "metric");
  card.append(node("small", "", label), node("strong", "", value));
  if (note) card.append(node("small", "", note));
  return card;
}

function renderOverview(run) {
  const overview = $("overview");
  overview.replaceChildren();
  if (!run) {
    overview.append(empty("Uruchom OMX i poczekaj na wykrycie logów."));
    return;
  }
  const heading = node("div", "section-title");
  heading.append(node("h2", "", run.title), node("span", "pill " + (run.active ? "running" : "offline"), run.active ? "Sesja uruchomiona" : "Offline"));
  const usage = run.token_usage || {};
  const measured = usage.coverage?.uncached_tokens || 0;
  const started = run.agents.map(agent => agent.start).filter(Boolean);
  const elapsed = started.length ? duration((run.active ? Date.now() / 1000 : run.last) - Math.min(...started)) : "—";
  const metrics = node("div", "metrics");
  metrics.append(
    metric("Agenci / wątki", run.agents.length),
    metric("Praca / oczekiwanie", run.active ? run.agents.filter(agent => AgentActivity.active(agent)).length + " / " + run.agents.filter(agent => ["waiting", "idle", "blocked"].includes(agent.display_status)).length : "0 / 0", run.agents.filter(agent => agent.display_status === "stale").length + " bez aktualnej aktywności"),
    metric("Tokeny sesji bez cache", formatNumber(usage.uncached_tokens),
      measured + "/" + (usage.thread_count ?? run.agents.length) + " wątków z pomiarem · bez cache"),
    metric("Szac. koszt API sesji", formatCost(run.cost?.total_usd),
      (run.cost?.priced_threads ?? 0) + "/" + (run.cost?.thread_count ?? run.agents.length) + " wątków wycenionych · bez cache"),
    metric("Czas od pierwszego wątku", elapsed)
  );
  overview.append(heading, node("p", "path", run.cwd), node("p", "path", run.id + " · " + run.evidence.join(", ")), metrics);
  const ranked = run.agents.filter(agent => typeof agent.cost?.total_usd === "number" || typeof agent.cost?.recent_usd === "number")
    .sort((a, b) => (b.cost.total_usd ?? -1) - (a.cost.total_usd ?? -1));
  if (ranked.length) {
    const ranking = node("div", "token-session-alert cost-ranking");
    ranking.append(node("strong", "", "Najdrożsi agenci · szacunek API"));
    for (const agent of ranked.slice(0, 5)) {
      const link = button(agent.name + " · " + formatCost(agent.cost.total_usd), () => selectAgent(agent.id));
      link.className = "token-" + agent.cost.level;
      ranking.append(link);
    }
    overview.append(ranking);
  }
  const expensive = run.agents.filter(agent => ["warning", "high", "critical"].includes(agent.cost?.level))
    .sort((a, b) => b.cost.recent_usd - a.cost.recent_usd);
  if (expensive.length) {
    const alert = node("div", "token-session-alert");
    alert.append(node("strong", "", "▲ Wysokie tempo kosztów API · 5 min"));
    for (const agent of expensive.slice(0, 5)) {
      const link = button(agent.name + " · " + (agent.cost.recent_complete ? "" : "≥ ") + formatCost(agent.cost.recent_usd), () => selectAgent(agent.id));
      link.className = "token-" + agent.cost.level;
      alert.append(link);
    }
    overview.append(alert);
  }
  const heavy = run.agents.filter(agent => ["warning", "high"].includes(agent.token_activity?.level) && agent.cost?.level === "unknown")
    .sort((a, b) => b.token_activity.tokens - a.token_activity.tokens);
  if (heavy.length) {
    const alert = node("div", "token-session-alert");
    alert.append(node("strong", "", "▲ Wysokie zużycie tokenów bez cache · ostatnie 5 min"));
    for (const agent of heavy.slice(0, 5)) {
      const link = button(agent.name + " · " + formatNumber(agent.token_activity.tokens), () => selectAgent(agent.id));
      link.className = "token-" + agent.token_activity.level;
      alert.append(link);
    }
    if (heavy.length > 5) alert.append(node("small", "", "+" + (heavy.length - 5) + " agentów"));
    overview.append(alert);
  }
}

// Agent activity: derived from recorded evidence, not generated by another model.
function progressRow(label, value, kind = "") {
  const item = node("div", "progress-row" + (kind ? " " + kind : ""));
  item.append(node("strong", "", label), node("p", "", value));
  return item;
}

const ACTION_OUTCOME = {
  requested: "wywołane · bez wyniku", result_recorded: "wynik zapisany",
  reported_success: "narzędzie zgłosiło sukces", exit_0: "kod wyjścia 0", error: "błąd",
};

function actionLine(action) {
  const parts = [action.label];
  if (action.files?.length) parts.push(action.files.join(", "));
  if (action.command) parts.push(action.command);
  if (action.outcome) parts.push(ACTION_OUTCOME[action.outcome] || action.outcome);
  return parts.join(" · ");
}

function activityPanel(agent, expanded) {
  const activity = agent.progress?.activity;
  if (!activity) return null;
  const panel = node("div", "activity");
  const current = activity.current || [];
  const active = ["working", "running", "busy", "waiting"].includes(agent.display_status);
  const actions = active && current.length ? current : activity.last ? [activity.last] : [];
  for (const action of actions) {
    panel.append(progressRow(active && current.length ? "Aktualna akcja wg logu" : "Ostatnia akcja wg logu",
      actionLine(action), action.outcome === "error" ? "error" : "pending"));
  }
  const files = (activity.files || []).filter(file => ["edit", "possible_edit"].includes(file.kind));
  if (files.length) {
    const fileBox = node("div", "file-box");
    fileBox.append(node("strong", "", "Pliki objęte akcjami edycji"));
    for (const file of files.slice(expanded ? -30 : -5).reverse()) {
      const row = node("div", "file-row");
      row.append(node("code", "", file.path), node("small", "", ACTION_OUTCOME[file.outcome] || file.outcome));
      fileBox.append(row);
    }
    panel.append(fileBox);
  }
  if (expanded && activity.timeline?.length) {
    const list = node("ul", "progress-list");
    for (const action of activity.timeline.slice().reverse()) {
      list.append(node("li", "", formatDate(action.time) + " — " + actionLine(action)));
    }
    panel.append(node("strong", "", "Oś ostatnich działań"), list);
  }
  return panel;
}

function progressPanel(agent, expanded = false) {
  const panel = node("div", "progress");
  const progress = agent.progress;
  panel.append(progressRow("Zadanie", agent.delegated_task || agent.task || "Brak danych"));
  if (agent.delegated_task && agent.task && agent.delegated_task !== agent.task) panel.append(progressRow("Ostatnia instrukcja", agent.task));
  const activity = activityPanel(agent, expanded);
  if (activity) panel.append(activity);
  panel.append(progressRow("Ostatni komunikat agenta", agent.summary || "Brak odpowiedzi"));
  if (!activity && agent.pending?.length) {
    panel.append(progressRow("Wywołania bez zapisanego wyniku", agent.pending.join("\n"), "pending"));
  } else if (!activity && agent.tool) {
    panel.append(progressRow("Ostatnia akcja", agent.tool));
  }
  if (progress?.last_result) panel.append(progressRow("Ostatni wynik narzędzia", progress.last_result));
  if (progress?.last_error) panel.append(progressRow("Ostatni odnotowany błąd (może być historyczny)", progress.last_error, "error"));
  if (progress) {
    panel.append(node("small", "", "Narzędzia: " + progress.tools_started + " wywołań / " + progress.tools_finished + " wyników · tury: " + (agent.turns || 0)));
    if (expanded && progress.updates?.length) {
      panel.append(node("strong", "", "Ostatnie komunikaty"));
      const list = node("ul", "progress-list");
      for (const update of progress.updates) list.append(node("li", "", formatDate(update.time) + " — " + update.text));
      panel.append(list);
    }
  }
  return panel;
}

// Ranked agents and parallel live previews.
function agentHeading(agent) {
  const title = node("div", "agent-identity");
  title.append(node("strong", "", agent.name), node("small", "", agent.role || "Agent"));
  return title;
}

function parentLabel(agent, byId) {
  if (agent.parent) return "Nadrzędny: " + (byId.get(agent.parent)?.name || agent.parent);
  const children = [...byId.values()].filter(item => item.parent === agent.id);
  return children.length ? "Orchestrator · " + children.length + " subagentów" : "";
}

function agentBrief(agent) {
  const panel = node("div", "agent-brief");
  const goal = node("div", "brief-goal");
  goal.append(node("strong", "brief-label", "Cel agenta"), node("p", "", AgentActivity.goal(agent)));
  const current = node("div", "brief-current");
  current.append(node("strong", "brief-label", "Co robi teraz"), node("p", "", AgentActivity.summary(agent)));
  panel.append(goal, current);
  return panel;
}

function skillLabel(agent) {
  const skills = agent.used_skills || [];
  const label = node("div", "skill-label");
  label.append(node("strong", "", "Used Skills:"));
  const names = skills.map(skill => skill.name);
  const value = names.length ? names.slice(0, 3).join(", ") + (names.length > 3 ? " +" + (names.length - 3) : "") : "—";
  const detail = names.length ? names.join(", ") : (agent.path ? "Brak dowodu użycia w logu" : "Brak powiązanego logu");
  const display = node("span", "", value);
  display.title = detail;
  label.title = detail;
  label.append(display);
  return label;
}

function formatCost(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (value > 0 && value < 0.01) return "< $0.01";
  return "$" + value.toFixed(2);
}

function costIndicator(agent, expanded = false) {
  const cost = agent.cost || {};
  const level = ["normal", "warning", "high", "critical"].includes(cost.level) ? cost.level : "unknown";
  const labels = {normal: "Normalne", warning: "Wysokie", high: "Bardzo wysokie", critical: "Krytyczne", unknown: "Niepełny pomiar"};
  const panel = node("div", "token-indicator cost-indicator token-" + level);
  const title = node("span", "token-label", "Est. API: ");
  title.append(node("strong", "", formatCost(cost.total_usd)));
  const recent = formatCost(cost.recent_usd);
  panel.append(title, node("span", "token-window", (cost.recent_complete === false && typeof cost.recent_usd === "number" ? "≥ " : "") + recent + " / 5 min"));
  if (["warning", "high", "critical"].includes(level)) panel.append(node("strong", "token-alert", "▲ " + labels[level]));
  panel.title = "Szacunkowa wartość API bez cache; stawki standardowe dla krótkiego kontekstu. Nie jest to rzeczywista opłata ani kredyty Codex. Progi / 5 min: $0.50 / $1 / $3.";
  if (expanded) panel.append(node("span", "", "Tempo godzinowe: " + formatCost(cost.hourly_usd) + " / h"),
    node("span", "", "Model: " + (cost.model || "nieznany / mieszany")),
    node("small", "token-explanation", "Szacunek według cen API, bez cache. Tempo godzinowe = 12 × zaobserwowany koszt z 5 min, nie prognoza rachunku. Niepełne logi lub nieznany model mogą uniemożliwić wycenę."));
  return panel;
}

function tokenIndicator(agent, expanded = false) {
  const usage = agent.token_activity || {};
  const level = ["normal", "warning", "high"].includes(usage.level) ? usage.level : "unknown";
  const labels = {normal: "Niskie / umiarkowane", warning: "Wysokie", high: "Bardzo wysokie", unknown: "Brak pomiaru tempa"};
  const short = value => typeof value === "number"
    ? new Intl.NumberFormat("pl-PL", {notation: "compact", maximumFractionDigits: 1}).format(value) : "—";
  const panel = node("div", "token-indicator token-" + level);
  const title = node("span", "token-label", "Bez cache: ");
  title.append(node("strong", "", short(agent.uncached_tokens)));
  panel.append(title, node("span", "token-window", "5 min: " + short(usage.tokens)));
  if (level === "warning" || level === "high") panel.append(node("strong", "token-alert", level === "high" ? "▲ Bardzo wysokie" : "▲ Wysokie"));
  panel.title = "Łącznie bez cache: " + formatNumber(agent.uncached_tokens) +
    " · Zarejestrowano w ostatnich 5 min: " + formatNumber(usage.tokens) +
    " · " + labels[level] + ". Progi: 20 tys. / 60 tys. tokenów na 5 min. Wejście bez cache + wyjście; nie jest to kwota rozliczenia.";
  if (expanded) {
    panel.append(node("span", "", "Średnio / min (okno 5 min): " + formatNumber(usage.per_minute)),
      node("small", "token-explanation", "Pomiar na podstawie różnic liczników w oknie 5 min; przy niepełnych logach może zaniżać zużycie. " + labels[level] + "."));
  }
  return panel;
}

function agentRow(agent) {
  const selected = agent.id === state.agentId;
  const row = button("", () => selectAgent(agent.id));
  row.className = "agent-row" + (selected ? " selected" : "");
  row.setAttribute("aria-pressed", String(selected));
  const status = AgentActivity.status(agent);
  const marker = node("span", "agent-dot " + (AgentActivity.active(agent) ? "working" :
    ["waiting", "idle", "blocked"].includes(status) ? "waiting" : "other"));
  marker.setAttribute("aria-hidden", "true");
  const identity = node("div", "agent-row-identity");
  identity.append(node("strong", "", agent.name), node("small", "", agent.role || "Agent"));
  row.append(marker, identity, node("small", "agent-row-status", STATUS[status] || status),
    node("span", "agent-chevron", "›"), skillLabel(agent), tokenIndicator(agent), costIndicator(agent));
  row.title = agent.status_source || STATUS[status] || status;
  return row;
}

function rosterGroup(title, agents, key) {
  const group = node("section", "roster-group");
  const heading = node("div", "roster-group-heading");
  heading.append(node("h3", "", title), node("small", "", String(agents.length)));
  const rows = node("div", "roster-rows");
  for (const agent of agents) rows.append(agentRow(agent));
  if (!agents.length) rows.append(node("small", "roster-empty", "Brak agentów"));
  if (key === "other") {
    const details = node("details", "roster-other");
    details.open = state.showOtherAgents || agents.some(agent => agent.id === state.agentId);
    details.addEventListener("toggle", () => { state.showOtherAgents = details.open; });
    const summary = node("summary");
    summary.append(heading);
    details.append(summary, rows);
    group.append(details);
  } else {
    group.append(heading, rows);
  }
  return group;
}

function editedFilesPanel(agent, expanded = false) {
  const edits = AgentActivity.rankedEdits(agent.progress?.activity?.edits || []);
  if (!edits.length) return null;
  const panel = node("div", "edited-files");
  panel.append(node("strong", "edited-files-heading", "Edytowane pliki · " + edits.length + " · największe zmiany"));
  const operations = {add: "Dodanie", update: "Modyfikacja", delete: "Usunięcie", rename: "Zmiana nazwy", possible: "Możliwa edycja"};
  const outcomes = {requested: "Zlecono", reported_success: "Zapis potwierdzony", exit_0: "Polecenie zakończone", result_recorded: "Wynik zapisany", error: "Błąd"};
  for (const edit of edits.slice(0, expanded ? 30 : 4)) {
    const row = node("div", "edited-file");
    const path = node("code", "", edit.path);
    path.title = edit.path;
    const change = node("div", "edited-file-meta");
    change.append(node("span", "", (operations[edit.operation] || "Edycja") + " · " + (outcomes[edit.outcome] || "Brak wyniku")));
    if (Number.isInteger(edit.added) && Number.isInteger(edit.removed) && (edit.added || edit.removed)) {
      change.append(node("span", "edit-added", "+" + edit.added), node("span", "edit-removed", "−" + edit.removed));
    }
    row.append(path, change);
    const explanation = (agent.brief?.file_summaries || []).find(item =>
      item.path === edit.path && item.time === edit.time && item.operation === edit.operation && item.outcome === edit.outcome);
    if (explanation?.description) row.append(node("p", "edited-file-description", "AI: " + explanation.description));
    else if (edit.symbols?.length) row.append(node("p", "edited-file-description", "Zmiana obejmuje: " + edit.symbols.join(", ")));
    else row.append(node("small", "", "Brak szczegółowego opisu w logu"));
    panel.append(row);
  }
  if (!expanded && edits.length > 4) panel.append(node("small", "", "i " + (edits.length - 4) + " więcej w Details"));
  return panel;
}

function liveCard(agent) {
  const activity = AgentActivity;
  const card = button("", () => selectAgent(agent.id));
  card.className = "live-agent live-compact" + (agent.id === state.agentId ? " selected" : "");
  card.setAttribute("aria-pressed", String(agent.id === state.agentId));
  const heading = node("div", "live-card-heading");
  const newlySpawned = activity.status(agent) === "unknown";
  heading.append(node("strong", "", agent.name), newlySpawned
    ? node("span", "pill", "Nowy") : pill(activity.status(agent), agent.status_source));
  const goal = activity.goal(agent);
  const current = newlySpawned ? "Uruchomienie zapisane — oczekuje na dane z logu." : activity.summary(agent);
  card.append(heading, node("p", "live-compact-goal", goal));
  if (current !== goal) card.append(node("p", "live-compact-current", current));
  card.append(skillLabel(agent), tokenIndicator(agent), costIndicator(agent));
  const edits = editedFilesPanel(agent);
  if (edits) card.append(edits);
  const last = activity.timestamp(agent.last);
  const started = activity.timestamp(agent.start);
  const now = Date.now() / 1000;
  const age = Math.max(0, now - started);
  const elapsed = age < 60 ? Math.floor(age) + " s" : Math.floor(age / 60) + " min";
  const footer = node("div", "live-card-footer");
  footer.append(node("small", "", started ? "Od startu: " + elapsed : "Start nieznany"),
    node("small", "", last ? "Zapis: " + new Date(last * 1000).toLocaleTimeString("pl-PL", {hour: "2-digit", minute: "2-digit", second: "2-digit"}) : "Brak zapisu"),
    node("span", "live-card-link", "Details ›"));
  card.append(footer);
  return card;
}

function renderAgents(run) {
  const agents = run?.agents || [];
  const query = $("agent-search").value;
  const visible = agents.filter(agent =>
    matches(query, agent.name, agent.role, agent.task, agent.summary, agent.delegated_task)
  );
  const groups = AgentActivity.groups(visible);
  const list = $("agents");
  list.replaceChildren(
    rosterGroup("Pracujący", groups.working, "working"),
    rosterGroup("Oczekujący", groups.waiting, "waiting"),
    rosterGroup("Pozostali", groups.other, "other")
  );

  // The live feed is independent of roster search and updates on every poll.
  const live = run?.active ? AgentActivity.liveAgents(agents) : [];
  $("live-count").textContent = live.length;
  $("live-agents").replaceChildren(...live.map(liveCard));
  if (!live.length) $("live-agents").append(empty("Brak agentów wykonujących pracę."));
}

// Details and usage
function limitLabel(value) {
  if (typeof value?.used_percent !== "number") return "—";
  return value.used_percent + "% wykorzystane" + (value.resets_at ? " · reset " + formatDate(value.resets_at) : "");
}

function skillsPanel(agent, expanded) {
  const panel = node("div", "used-skills");
  const skills = agent.used_skills || [];
  panel.append(node("strong", "brief-label", "Used Skills" + (skills.length ? " · " + skills.length : "")));
  if (!skills.length) {
    panel.append(node("small", "", agent.path ? "Brak potwierdzenia w logu" : "Brak powiązanego logu"));
    return panel;
  }
  const chips = node("div", "skill-chips");
  for (const skill of expanded ? skills : skills.slice(0, 3)) {
    const chip = node("span", "skill-chip", skill.name);
    chip.title = (skill.sources || []).map(source => source === "injected" ? "Treść w kontekście" : "Odczyt SKILL.md").join(" / ");
    chips.append(chip);
  }
  if (!expanded && skills.length > 3) chips.append(node("small", "", "+" + (skills.length - 3)));
  panel.append(chips);
  if (expanded) {
    for (const skill of skills) {
      const row = node("div", "skill-evidence");
      row.append(node("strong", "", skill.name),
        node("small", "", (skill.sources || []).map(source => source === "injected" ? "Załadowany do kontekstu" : "Odczyt SKILL.md").join(" · ")),
        node("small", "", "Pierwsze wykrycie: " + formatDate(skill.first)),
        node("small", "", "Ostatnie wykrycie: " + formatDate(skill.last)));
      for (const path of skill.paths || []) row.append(node("small", "path", path));
      panel.append(row);
    }
    panel.append(node("small", "", "Dowody z logu tego agenta, nie katalog dostępnych skilli. Odczyt nie dowodzi wykonania wszystkich instrukcji."));
  }
  return panel;
}

function renderDetailTabs() {
  for (const button of document.querySelectorAll("[data-detail-tab]")) {
    const selected = button.dataset.detailTab === state.detailTab;
    button.setAttribute("aria-pressed", String(selected));
    $("detail-" + button.dataset.detailTab).hidden = !selected;
  }
}

function selectDetailTab(tab) {
  state.detailTab = tab;
  renderDetailTabs();
  if (tab === "logs") {
    renderDetail();
    fetchDetails(true);
  }
}

function detailSummary(agent) {
  const panel = node("div", "detail-summary");
  panel.append(pill(AgentActivity.status(agent), agent.status_source), agentBrief(agent));
  const stats = node("div", "detail-stats");
  const steps = agent.progress?.plan || [];
  stats.append(metric("Tokeny agenta bez cache", formatNumber(agent.uncached_tokens)),
    metric("Used Skills", (agent.used_skills || []).length || "—"));
  if (steps.length) stats.append(metric("Plan", steps.filter(step => step.status === "completed").length + "/" + steps.length));
  panel.append(stats, tokenIndicator(agent, true), costIndicator(agent, true));
  const edits = editedFilesPanel(agent, true);
  if (edits) panel.append(edits);
  if (agent.progress?.last_error) panel.append(progressRow("Ostatni zapisany błąd (może być historyczny)", agent.progress.last_error, "error"));
  return panel;
}

function renderDetailHeader(agent) {
  $("details").hidden = !agent;
  $("workspace").classList.toggle("detail-open", Boolean(agent));
  if (!agent) return;
  $("detail-title").textContent = "Details / " + agent.name;
  $("detail-skill-label").replaceChildren(skillLabel(agent));
  renderDetailTabs();
  $("detail-summary").replaceChildren(detailSummary(agent));
  $("detail-skills").replaceChildren(skillsPanel(agent, true));
  $("detail-progress").replaceChildren(progressPanel(agent, true));
  const reason = agent.reply_reason;
  $("reply-message").disabled = Boolean(reason) || state.replying;
  $("reply-send").disabled = Boolean(reason) || state.replying;
  $("reply-hint").textContent = reason || (agent.reply_via ? "Przez " + agent.reply_via + " — Orchestrator musi przekazać wiadomość subagentowi." : "Bezpośrednio do terminala Codexa. Panel nie może mieć otwartego menu ani szkicu.");
  $("detail-meta").textContent = agent.id + " · " + (agent.model || "model nieznany");
  const tokens = agent.tokens || {};
  const grid = node("div", "detail-stats");
  grid.append(metric("Łącznie bez cache", formatNumber(agent.uncached_tokens)),
    metric("Wejście bez cache", formatNumber(agent.uncached_input_tokens)),
    metric("Wyjście", formatNumber(tokens.output_tokens)),
    metric("Reasoning", formatNumber(tokens.reasoning_output_tokens), "część wyjścia; nie dolicza się ponownie"));
  $("usage").replaceChildren(costIndicator(agent, true), tokenIndicator(agent, true), grid, node("small", "", "Wyłącznie wątek tego agenta. Źródło: " + (agent.usage_source || "brak danych") + " · nie kredyty konta."));
}

function renderDetail() {
  const data = state.detail;
  if (!data) return;
  const filter = $("filter").value;
  const entries = (data.entries || []).filter(entry =>
    filter === "all" ||
    filter === "messages" && ["user", "assistant", "tool"].includes(entry.kind) ||
    filter === "tools" && entry.kind.startsWith("tool_") ||
    filter === entry.kind
  );
  const chat = $("chat");
  const atBottom = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 60;
  const scroll = chat.scrollTop;
  chat.replaceChildren(...entries.map(entry => {
    const item = node("article", "message");
    if (Object.hasOwn(EVENT_LABEL, entry.kind)) item.classList.add(entry.kind);
    const heading = node("div", "section-title");
    heading.append(node("strong", "", EVENT_LABEL[entry.kind] || entry.kind), node("small", "", formatDate(entry.time)));
    item.append(heading, node("pre", "", entry.text));
    return item;
  }));
  if (!entries.length) chat.append(empty(data.message || "Brak wpisów w tym widoku."));
  chat.scrollTop = state.tail && atBottom ? chat.scrollHeight : scroll;
  const offset = data.offset || 0;
  $("page-info").textContent = (data.total ? offset + 1 : 0) + "–" + (offset + (data.entries || []).length) + " / " + (data.total || 0);
  $("older").disabled = offset <= 0;
  $("newer").disabled = data.next == null;
  $("tail").textContent = state.tail ? "● Na żywo" : "Na żywo ↓";
}

function render() {
  renderRuns();
  const run = currentRun();
  renderOverview(run);
  renderAgents(run);
  if (state.agentId && !currentAgent()) resetDetails();
  renderDetailHeader(currentAgent());
}

// HTTP and polling
async function getJSON(url) {
  const response = await fetch(url, { cache: "no-store" });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.status);
  return result;
}

async function fetchDetails(force = false) {
  if (!state.agentId || state.detailLoading && !force) return;
  const agentId = state.agentId;
  const seq = ++state.detailSeq;
  state.detailLoading = true;
  try {
    const query = new URLSearchParams({
      id: agentId, offset: state.offset, limit: state.limit, tail: state.tail ? 1 : 0,
    });
    const data = await getJSON("/api/details?" + query);
    if (seq !== state.detailSeq || agentId !== state.agentId) return;
    if (JSON.stringify(state.detail) !== JSON.stringify(data)) {
      state.detail = data;
      renderDetail();
    }
  } catch (error) {
    if (seq === state.detailSeq) $("chat").textContent = error.message;
  } finally {
    if (seq === state.detailSeq) state.detailLoading = false;
  }
}

async function refresh() {
  if (state.tab === "vps") return VPS.refresh();
  if (state.loading) return;
  state.loading = true;
  try {
    state.snapshot = await getJSON("/api/runs");
    if (state.tab !== "agents") return;
    $("connection").textContent = "● " + new Date().toLocaleTimeString("pl-PL");
    $("connection").classList.remove("error");
    render();
    if (state.agentId && state.tail && state.detailTab === "logs") fetchDetails();
  } catch (error) {
    $("connection").textContent = "Offline: " + error.message;
    $("connection").classList.add("error");
  } finally {
    state.loading = false;
  }
}

$("reply-form").onsubmit = async event => {
  event.preventDefault();
  const agent = currentAgent();
  const message = $("reply-message").value.trim();
  if (!agent || agent.reply_reason || !message || state.replying) return;
  const destination = agent.reply_via ? agent.name + " przez " + agent.reply_via : agent.name;
  if (!window.confirm("Wyślij tę wiadomość do: " + destination + "?")) return;
  state.replying = true;
  renderDetailHeader(agent);
  $("reply-status").textContent = "Wysyłanie…";
  try {
    const response = await fetch("/api/reply", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id: agent.id, message}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.status);
    if (state.agentId === agent.id) {
      $("reply-message").value = "";
      $("reply-status").textContent = data.message;
      state.tail = true;
      fetchDetails(true);
    }
  } catch (error) {
    if (state.agentId === agent.id) $("reply-status").textContent = error.message;
  } finally {
    state.replying = false;
    renderDetailHeader(currentAgent());
    refresh();
  }
};

for (const tab of document.querySelectorAll("[data-detail-tab]")) {
  tab.onclick = () => selectDetailTab(tab.dataset.detailTab);
}
$("close").onclick = () => { resetDetails(); render(); };
$("older").onclick = () => {
  state.tail = false;
  state.offset = Math.max(0, (state.detail?.offset || 0) - state.limit);
  fetchDetails(true);
};
$("newer").onclick = () => {
  state.tail = false;
  state.offset = state.detail?.next || 0;
  fetchDetails(true);
};
$("tail").onclick = () => { state.tail = true; fetchDetails(true); };
$("filter").onchange = renderDetail;
$("run-search").oninput = render;
$("agent-search").oninput = render;
$("refresh").onclick = refresh;
$("pause").onclick = () => {
  state.paused = !state.paused;
  $("pause").textContent = state.paused ? "Wznów" : "Wstrzymaj";
  if (!state.paused) refresh();
};

function selectTab(tab) {
  state.tab = tab;
  $("agents-view").hidden = tab !== "agents";
  $("vps-view").hidden = tab !== "vps";
  $("tab-agents").setAttribute("aria-pressed", String(tab === "agents"));
  $("tab-vps").setAttribute("aria-pressed", String(tab === "vps"));
  refresh();
}
$("tab-agents").onclick = () => selectTab("agents");
$("tab-vps").onclick = () => selectTab("vps");

refresh();
setInterval(() => { if (!state.paused) refresh(); }, 4000);
