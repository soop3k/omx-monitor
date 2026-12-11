"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const activity = require("../web/agent-activity.js");
const docker = require("../web/docker-groups.js");

test("working agents first, then most recently active", () => {
  const agent = (id, status, times) => ({
    id, name: id, display_status: status, last: Math.max(...times, 0),
    progress: {activity: {timeline: times.map(time => ({time}))}},
  });
  const list = [agent("waiting", "waiting", [99, 98, 97]), agent("slow", "working", [90]),
    agent("fast", "working", [99, 95]), agent("done", "done", [100])];
  assert.deepEqual(activity.sorted(list, 100).map(row => row.id), ["fast", "slow", "waiting", "done"]);
});

test("short agent summary includes file and waiting state", () => {
  const agent = {display_status: "working", progress: {activity: {current: [{kind: "edit", files: ["src/main.py"]}]}}};
  assert.equal(activity.summary(agent), "Implementacja lub modyfikacja rozwiązania.");
  assert.equal(activity.summary({...agent, display_status: "waiting"}), "Oczekuje na wynik subagentów");
  assert.equal(activity.active({...agent, display_status: "stale"}), false);
  assert.match(activity.summary({...agent, display_status: "stale"}), /Brak aktualnej aktywności/);
  assert.ok(activity.compact("x".repeat(300), 150).length <= 150);
});

test("group and sort Compose containers by measured memory", () => {
  const rows = [
    {name: "a", project: "one", memory: "512MiB / 4GiB", cpu: "10%"},
    {name: "b", project: "one", memory: "1GiB / 4GiB", cpu: "20%"},
    {name: "c", project: "two", memory: "256MiB / 4GiB", cpu: "5%"},
    {name: "d", memory: null, cpu: null},
    {name: "e", project: "one", memory: null, cpu: null},
  ];
  const groups = docker.group(rows);
  assert.deepEqual(groups.map(group => group.project), ["one", "two", null]);
  assert.equal(groups[0].memory.value, 1536 * 1024 ** 2);
  assert.equal(groups[0].memory.known, 2);
  assert.equal(groups[0].cpu.value, 30);
  assert.deepEqual(groups[0].rows.map(row => row.name), ["b", "a", "e"]);
  assert.equal(groups[2].memory.value, null);
  assert.equal(docker.memoryBytes("1.5GB / 8GB"), 1500000000);
});

test("goal and meaningful activity remain visible despite opaque exec", () => {
  const agent = {
    display_status: "working", delegated_task: "Review integration tests",
    progress: {
      updates: [{time: 20, text: "Checking API contract before running integration tests"}],
      activity: {
        current: [{kind: "command", time: 21, command: ""}],
        last: {kind: "command", time: 21, command: ""},
        timeline: [{kind: "command", time: 21, command: ""}],
      },
    },
  };
  assert.equal(activity.goal(agent), "Review integration tests");
  assert.equal(activity.summary(agent), "Checking API contract before running integration tests");
  assert.equal(activity.summary({display_status: "working", progress: {activity: {current: [{kind: "command"}]}}}), "Oczekuje na aktualizację opisu pracy.");
});

test("implementation owner instructions become a concise goal", () => {
  assert.equal(activity.goal({task: "You are the implementation owner for OpenSpec mvp-1a-first-market-import task 3.1 only. Work directly in /home/soop3k/work/tr-ai-ding."}), "Implementacja: OpenSpec mvp-1a-first-market-import task 3.1");
  assert.equal(activity.actionSummary({kind: "cleanup", label: "Usuwa pliki lub katalogi", files: ["/tmp/test-output"], command: "rm -rf /tmp/test-output"}), "Usuwa pliki lub katalogi: test-output");
});

test("task descriptions and plan steps override technical polling", () => {
  const agent = {
    display_status: "working",
    task_description: "Import historical market data",
    progress: {
      plan: [{step: "Verify import retry behavior", status: "in_progress"}],
      activity: {current: [{kind: "poll", command: ""}]}
    }
  };
  assert.equal(activity.goal(agent), "Import historical market data");
  assert.equal(activity.summary(agent), "Verify import retry behavior");
  assert.equal(activity.goal({task: "<skill> injected content"}), "Brak rzeczywistego celu w logu.");
  assert.equal(activity.summary({display_status: "working", summary: "const r = await tools.write_stdin({session_id: 1});"}), "Oczekuje na aktualizację opisu pracy.");
});

test("roster groups agents by observed status without dropping finished threads", () => {
  const agent = (id, status, start) => ({id, name: id, display_status: status, start});
  const rows = [
    agent("working-b", "working", 20), agent("working-a", "running", 10),
    agent("waiting", "waiting", 5), agent("idle", "idle", 8),
    agent("done", "completed", 2), agent("stale", "stale", 1),
  ];
  const groups = activity.groups(rows);
  assert.deepEqual(groups.working.map(row => row.id), ["working-a", "working-b"]);
  assert.deepEqual(groups.waiting.map(row => row.id), ["waiting", "idle"]);
  assert.deepEqual(groups.other.map(row => row.id), ["stale", "done"]);
});

test("live pane shows working and recently spawned agents, not old or waiting threads", () => {
  const agent = (id, status, start) => ({id, display_status: status, start});
  const rows = [
    agent("active", "working", 100), agent("new", "unknown", 290),
    agent("old", "unknown", 100), agent("waiting", "waiting", 295),
    agent("done", "completed", 299), agent("no-start", "unknown", null),
  ];
  assert.deepEqual(activity.liveAgents(rows, 300).map(row => row.id), ["new", "active"]);
  assert.deepEqual(activity.liveAgents(rows, 500).map(row => row.id), ["active"]);
});

test("AI goal and current summary retain the complete generated text", () => {
  const goal = "Implementacja modułu importu danych. ".repeat(8).trim();
  const current = "Weryfikuje obsługę ponawiania zapytań i integrację API. ".repeat(8).trim();
  const agent = {display_status: "working", brief: {goal, current}};
  assert.equal(activity.goal(agent), goal);
  assert.equal(activity.summary(agent), current);
});

test("live pane honors backend current-session evidence", () => {
  const agents = [
    {id: "old", display_status: "working", start: 10, live_view: false},
    {id: "current", display_status: "working", start: 20, live_view: true},
  ];
  assert.deepEqual(activity.liveAgents(agents, 100).map(row => row.id), ["current"]);
});

test("file ranking prioritizes recorded edits and patch size", () => {
  const edits = [
    {path: "small.py", operation: "update", added: 2, removed: 1},
    {path: "large.py", operation: "add", added: 30, removed: 0},
    {path: "uncertain.py", operation: "possible", added: 100},
    {path: "failed.py", operation: "update", added: 200, outcome: "error"},
  ];
  assert.deepEqual(activity.rankedEdits(edits).map(row => row.path), ["large.py", "small.py", "uncertain.py", "failed.py"]);
});

test("subagent notification and opaque command never become goal or progress", () => {
  const notification = '<subagent_notification>{"agent_path":"child","status":{"completed":"Stopped. I made edits."}}</subagent_notification>';
  const agent = {
    display_status: "working", delegated_task: "Complete task history API", task: notification,
    progress: {
      updates: [{time: 10, text: "Weryfikuje filtry historii zadań."}, {time: 12, text: notification}],
      activity: {last: {kind: "command", command: "opaque", time: 13}},
    },
  };
  assert.equal(activity.goal(agent), "Complete task history API");
  assert.equal(activity.summary(agent), "Weryfikuje filtry historii zadań.");
  assert.equal(activity.goal({task: notification}), "Nie zapisano celu w logu.");
  assert.equal(activity.goal({task: '<subagent_notification>truncated'}), "Nie zapisano celu w logu.");
});
