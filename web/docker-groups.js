"use strict";

// Docker stats use both decimal and binary units. Unknown readings stay unknown.
const DockerGroups = (() => {
  const UNITS = {B: 1, kB: 1000, KB: 1000, MB: 1000 ** 2, GB: 1000 ** 3, TB: 1000 ** 4,
    KiB: 1024, MiB: 1024 ** 2, GiB: 1024 ** 3, TiB: 1024 ** 4};

  function memoryBytes(value) {
    const used = String(value ?? "").split("/")[0].trim();
    const match = /^(\d+(?:\.\d+)?)\s*([A-Za-z]+)$/.exec(used);
    return match && Object.hasOwn(UNITS, match[2]) ? Number(match[1]) * UNITS[match[2]] : null;
  }

  function cpuPercent(value) {
    const match = /^(\d+(?:\.\d+)?)%$/.exec(String(value ?? "").trim());
    return match ? Number(match[1]) : null;
  }

  function total(rows, read) {
    const values = rows.map(read).filter(Number.isFinite);
    return {value: values.length ? values.reduce((sum, value) => sum + value, 0) : null, known: values.length};
  }

  function group(rows) {
    const projects = new Map();
    for (const row of rows) {
      const project = row.project || null;
      if (!projects.has(project)) projects.set(project, []);
      projects.get(project).push(row);
    }
    return [...projects].map(([project, containers]) => ({
      project,
      rows: containers.slice().sort((a, b) => (memoryBytes(b.memory) ?? -1) - (memoryBytes(a.memory) ?? -1) || a.name.localeCompare(b.name)),
      memory: total(containers, row => memoryBytes(row.memory)),
      cpu: total(containers, row => cpuPercent(row.cpu)),
    })).sort((a, b) => (b.memory.value ?? -1) - (a.memory.value ?? -1) ||
      (a.project || "").localeCompare(b.project || ""));
  }

  return {memoryBytes, group};
})();

if (typeof module !== "undefined") module.exports = DockerGroups;
