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
    const label = action.kind === "inspect" && action.label === "Sprawdza kontenery Docker" ? action.label : labels[action.kind] || action.label || "Operacja";
    const command = compact(action.command, 75);
    const detail = ["test", "command", "inspect", "possible_edit"].includes(action.kind)
      ? [subject, command && !command.includes(subject || "\\0") ? command : ""].filter(Boolean).join(" · ")
      : subject;
    const outcome = action.outcome === "error" ? " · błąd" : "";
    return compact(label + (detail ? ": " + detail : "") + outcome, 150);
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
    if (currentStatus === "blocked") return compact(agent.progress?.last_error || "Zadanie zablokowane", 150);
    if (active(agent) && current.length) {
      const action = current[current.length - 1];
      const short = actionSummary(action);
      if (action.kind === "command" && !action.command && !action.files?.length) {
        const context = compact(agent.summary || agent.delegated_task || agent.task, 95);
        return context ? short + " · " + context : short + " (brak argumentów w logu)";
      }
      return short;
    }
    if (active(agent) && recent) {
      // Prefer a newer agent message to a completed tool call.
      const lastMessage = agent.progress?.updates?.at(-1);
      if (lastMessage && timestamp(lastMessage.time) > timestamp(recent.time)) {
        return compact(lastMessage.text, 150);
      }
      return "Ostatnio: " + actionSummary(recent, true);
    }
    return compact(agent.summary || (recent && actionSummary(recent, true)) ||
      agent.delegated_task || agent.task || "Brak zarejestrowanej aktywności", 150);
  }

  return { active, status, compact, recentActions, sorted, actionSummary, summary, timestamp };
})();

if (typeof module !== "undefined") module.exports = AgentActivity;
