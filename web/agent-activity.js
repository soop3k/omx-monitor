"use strict";

// Pure helpers shared by the ranked list and the live agent panels.
const AgentActivity = (() => {
  const WORKING = new Set(["working", "running", "busy", "draining"]);
  const WAITING = new Set(["waiting", "idle", "blocked"]);

  function status(agent) {
    return agent.display_status || agent.status || "unknown";
  }

  function active(agent) {
    return WORKING.has(status(agent));
  }

  function timestamp(value) {
    if (typeof value === "number") return value;
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed / 1000 : 0;
  }

  function compact(value, limit = 160) {
    const text = String(value || "").replace(/\s+/g, " ").trim();
    if (text.length <= limit) return text;
    const prefix = text.slice(0, limit - 1);
    const boundary = prefix.lastIndexOf(" ");
    return (boundary > limit / 2 ? prefix.slice(0, boundary) : prefix) + "…";
  }

  function recentActions(agent, now = Date.now() / 1000) {
    return (agent.progress?.activity?.timeline || []).filter(action => {
      const age = now - timestamp(action.time);
      return age >= 0 && age <= 60;
    });
  }

  function rank(agent) {
    if (active(agent)) return 0;
    if (WAITING.has(status(agent))) return 1;
    return 2;
  }

  function sorted(agents, now = Date.now() / 1000) {
    const scores = new Map(agents.map(agent => [agent.id, recentActions(agent, now).length]));
    return [...agents].sort((a, b) =>
      rank(a) - rank(b) ||
      scores.get(b.id) - scores.get(a.id) ||
      timestamp(b.last) - timestamp(a.last) ||
      String(a.name).localeCompare(String(b.name))
    );
  }

  // Keep the roster stable; activity ranking belongs only in the live pane.
  function groups(agents) {
    const result = { working: [], waiting: [], other: [] };
    const ordered = [...agents].sort((a, b) =>
      Number(Boolean(a.parent)) - Number(Boolean(b.parent)) ||
      timestamp(a.start) - timestamp(b.start) ||
      String(a.name).localeCompare(String(b.name)) ||
      String(a.id).localeCompare(String(b.id))
    );
    for (const agent of ordered) {
      const key = active(agent) ? "working" : WAITING.has(status(agent)) ? "waiting" : "other";
      result[key].push(agent);
    }
    return result;
  }

  function liveAgents(agents, now = Date.now() / 1000) {
    // Newly spawned threads are visible even before their own log is present.
    // Unknown historical threads must not be presented as new work.
    return agents.filter(agent => {
      if (typeof agent.live_view === "boolean") return agent.live_view;
      const start = timestamp(agent.start);
      const isNew = start > 0 && now - start >= 0 && now - start <= 120;
      return active(agent) || (status(agent) === "unknown" && isNew);
    }).sort((a, b) =>
      timestamp(b.start) - timestamp(a.start) ||
      String(a.id).localeCompare(String(b.id))
    );
  }

  function rankedEdits(edits) {
    const score = item => [
      Number(item.outcome !== "error"),
      Number(item.operation !== "possible"),
      (item.added || 0) + (item.removed || 0),
    ];
    return [...edits].reverse().sort((a, b) => {
      const left = score(a), right = score(b);
      return right[0] - left[0] || right[1] - left[1] || right[2] - left[2];
    });
  }

  function basename(path) {
    return String(path).split("/").filter(Boolean).pop() || path;
  }

  function actionSummary(action, completed = false) {
    if (!action) return "";
    const files = (action.files || []).map(basename);
    const subject = files.length ? files.slice(0, 3).join(", ") + (files.length > 3 ? " +" + (files.length - 3) : "") : "";
    const labels = {
      edit: completed ? "Edycja" : "Edytuje",
      possible_edit: "Polecenie zapisu",
      inspect: completed ? "Analiza" : "Analizuje",
      test: completed ? "Testy" : "Testuje",
      delegate: completed ? "Delegowanie" : "Deleguje zadanie",
      wait: "Oczekuje na subagentów",
      coordinate: "Koordynuje agentów",
      plan: "Aktualizuje plan",
      command: "Wykonuje polecenie",
    };
    const label = ["cleanup", "docker", "build"].includes(action.kind) || action.label === "Sprawdza kontenery Docker"
      ? action.label : labels[action.kind] || action.label || "Operacja";
    const command = /\btools\.(?:exec_command|shell|exec)\s*\(/.test(action.command || "") ? "" : compact(action.command, 75);
    const detail = ["test", "command", "inspect", "possible_edit"].includes(action.kind)
      ? (subject || command)
      : subject;
    const outcome = action.outcome === "error" ? " · błąd" : "";
    return compact(label + (detail ? ": " + detail : "") + outcome, 150);
  }

  function humanText(value) {
    const raw = String(value || "").trim();
    const clean = raw.replace(/<(skill|skills|environment_context|system-reminder|developer_instructions|subagent_notification)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, "").trim();
    return /^(?:<(?:skill|skills|environment_context|system-reminder|developer_instructions|subagent_notification|permissions instructions)\b|# AGENTS\.md instructions|(?:const|let|var)\s+\w+\s*=)|\btools\.\w+\s*\(/i.test(clean) ? "" : clean;
  }

  function goal(agent) {
    if (humanText(agent.brief?.goal)) return humanText(agent.brief.goal);
    if (humanText(agent.task_description)) return compact(humanText(agent.task_description), 220);
    const raw = humanText(agent.delegated_task) || humanText(agent.task);
    const ownership = /^You are the implementation owner for (.+?) only\./i.exec(raw);
    if (ownership) return compact("Implementacja: " + ownership[1], 200);
    const withoutEnvironment = raw.replace(/\s+(?:Work directly in|You are not alone;|You are not alone\.).*$/is, "");
    return compact(withoutEnvironment, 240) || "Nie zapisano celu w logu.";
  }

  function specific(action) {
    return Boolean(action && phaseSummary(action));
  }

  function latestUpdate(agent) {
    const updates = [...(agent.progress?.updates || [])].reverse();
    const update = updates.find(item => humanText(item.text));
    if (update) return {text: compact(humanText(update.text), 500), time: update.time};
    const fallback = humanText(agent.summary);
    return fallback ? {text: compact(fallback, 400), time: null} : null;
  }

  function phaseSummary(action) {
    const phases = {
      edit: "Implementacja lub modyfikacja rozwiązania.",
      possible_edit: "Wprowadzanie zmian w rozwiązaniu.",
      inspect: "Analiza istniejącej implementacji i jej stanu.",
      test: "Weryfikacja poprawności rozwiązania za pomocą testów.",
      cleanup: "Porządkowanie środowiska roboczego.",
      docker: "Obsługa środowiska uruchomieniowego.",
      build: "Przygotowanie artefaktów do uruchomienia.",
      delegate: "Rozdzielanie pracy pomiędzy agentów.",
      coordinate: "Koordynacja realizacji zadań.",
      plan: "Planowanie kolejnych etapów realizacji.",
      wait: "Oczekiwanie na rezultaty pracy.",
    };
    return phases[action.kind] || "";
  }

  function summary(agent) {
    const activity = agent.progress?.activity;
    const current = activity?.current || [];
    const recent = activity?.last;
    const currentStatus = status(agent);
    if (currentStatus === "stale") return "Brak aktualnej aktywności – ostatni stan niepotwierdzony";
    if (currentStatus === "offline") return "Brak uruchomionego procesu";
    if (currentStatus === "waiting") return "Oczekuje na wynik subagentów";
    if (currentStatus === "idle") return "Oczekuje na kolejne polecenie";
    if (currentStatus === "blocked") return compact(agent.progress?.last_error || "Zadanie zablokowane", 180);

    const update = latestUpdate(agent);
    const pending = current.filter(specific).sort((a, b) => timestamp(b.time) - timestamp(a.time))[0];
    const lastSpecific = [...(activity?.timeline || [])].reverse().find(specific) || (specific(recent) ? recent : null);
    const lastActionTime = Math.max(timestamp(pending?.time), timestamp(lastSpecific?.time));

    if (active(agent)) {
      if (humanText(agent.brief?.current)) return humanText(agent.brief.current);
      const step = agent.progress?.plan?.find(item => item.status === "in_progress" && humanText(item.step));
      if (step) return compact(humanText(step.step), 240);
      if (update && (!lastSpecific || timestamp(update.time) >= lastActionTime)) return update.text;
      if (pending && timestamp(pending.time) >= timestamp(lastSpecific?.time)) return phaseSummary(pending);
      if (lastSpecific) return "Ostatni etap: " + phaseSummary(lastSpecific);
      if (update) return update.text;
      return "Oczekuje na aktualizację opisu pracy.";
    }
    if (["done", "completed"].includes(currentStatus)) return update?.text || humanText(agent.brief?.current) || "Zadanie zakończone.";
    if (["error", "failed", "interrupted"].includes(currentStatus)) return humanText(agent.progress?.last_error) || update?.text || "Praca przerwana.";
    return update?.text || (lastSpecific && "Ostatni etap: " + phaseSummary(lastSpecific)) ||
      "Oczekuje na aktualizację opisu pracy.";
  }

  return { active, status, compact, recentActions, sorted, groups, liveAgents, rankedEdits, actionSummary, summary, goal, timestamp };
})();

if (typeof module !== "undefined") module.exports = AgentActivity;
