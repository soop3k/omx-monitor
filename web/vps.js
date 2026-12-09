"use strict";

const VPS = (() => {
  const view = { data: null, busy: false, pending: new Set(), sort: "rss", collapsed: new Set() };

  function size(bytes) {
    if (!Number.isFinite(bytes)) return "—";
    if (bytes >= 1024 ** 3) return (bytes / 1024 ** 3).toFixed(2) + " GB";
    return (bytes / 1024 ** 2).toFixed(0) + " MB";
  }

  function percent(value, total) {
    return total > 0 ? Math.round(value / total * 100) : null;
  }

  function meter(label, value, note, usage) {
    const card = metric(label, value, note);
    if (Number.isFinite(usage)) {
      const bar = node("progress", usage >= 95 ? "critical" : usage >= 85 ? "warn" : "");
      bar.max = 100;
      bar.value = Math.min(100, Math.max(0, usage));
      bar.setAttribute("aria-label", label);
      card.append(bar);
    }
    return card;
  }

  function table(headers, rows) {
    const wrapper = node("div", "resource-table-wrap");
    const result = node("table", "resource-table");
    const head = node("thead");
    const header = node("tr");
    for (const label of headers) header.append(node("th", "", label));
    head.append(header);
    const body = node("tbody");
    for (const row of rows) {
      const tr = node("tr");
      for (const value of row) {
        const td = node("td");
        if (value instanceof Node) td.append(value);
        else td.textContent = value ?? "—";
        tr.append(td);
      }
      body.append(tr);
    }
    result.append(head, body);
    wrapper.append(result);
    return wrapper;
  }

  function actions(label, key, payload, allowed, groupAction = false, groupKey = null) {
    const group = node("div", "resource-actions");
    if (!allowed) {
      group.append(node("small", "", "Chroniony / brak uprawnień"));
      return group;
    }
    for (const force of [false, true]) {
      const caption = force ? "Kill" : "Stop";
      const control = button(groupAction ? caption + " grupę" : caption, () => act(label, key, payload, force));
      control.disabled = view.pending.has(key) || (groupKey !== null && view.pending.has(groupKey)) ||
        (groupAction && payload.ids.some(id => view.pending.has("docker:" + id)));
      if (force) control.className = "danger-button";
      group.append(control);
    }
    return group;
  }

  async function act(label, key, payload, force) {
    if (view.pending.has(key)) return;
    if (!window.confirm((force ? "Wymusić zakończenie: " : "Zatrzymać: ") + label + "? Niezapisana praca może zostać utracona.")) return;
    view.pending.add(key);
    render();
    $("vps-action-status").textContent = "Wykonuję operację: " + label;
    try {
      const response = await fetch("/api/vps/action", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({...payload, force}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || response.status);
      $("vps-action-status").textContent = (result.ok === false ? "Częściowy wynik: " : "") + result.message + " " + label;
    } catch (error) {
      $("vps-action-status").textContent = "Błąd: " + error.message;
    } finally {
      view.pending.delete(key);
      render();
      refresh();
    }
  }

  function historyChart(samples) {
    const svgNS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(svgNS, "svg");
    svg.setAttribute("viewBox", "0 0 640 120");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Historia wykorzystania RAM i CPU");
    function element(tag, attributes) {
      const child = document.createElementNS(svgNS, tag);
      for (const [key, value] of Object.entries(attributes)) child.setAttribute(key, value);
      svg.append(child);
      return child;
    }
    for (const value of [0, 25, 50, 75, 100]) {
      const y = 110 - value;
      element("line", {x1: 30, y1: y, x2: 630, y2: y, class: "chart-grid"});
      const label = element("text", {x: 0, y: y + 3, class: "chart-axis"});
      label.textContent = value + "%";
    }
    for (const key of ["memory", "cpu"]) {
      let segment = [];
      const draw = () => {
        if (segment.length > 1) element("polyline", {points: segment.join(" "), class: "chart-" + key});
        segment = [];
      };
      samples.forEach((sample, index) => {
        if (!Number.isFinite(sample[key])) { draw(); return; }
        segment.push((30 + 600 * index / Math.max(1, samples.length - 1)) + "," + (110 - sample[key]));
      });
      draw();
    }
    return svg;
  }

  function processLabel(row) {
    const label = node("div");
    label.append(node("strong", "", row.name));
    if (row.cwd) label.append(node("p", "muted process-path", row.cwd));
    return label;
  }

  function renderDocker(docker) {
    const groups = DockerGroups.group(docker.rows);
    $("vps-docker-info").textContent = docker.error || docker.count + " kontenerów · " + groups.filter(group => group.project).length + " projektów Compose";
    const sections = groups.map(group => {
      const key = group.project;
      const section = node("details", "docker-group");
      section.open = !view.collapsed.has(key);
      const heading = node("summary", "docker-group-heading");
      const title = node("div");
      title.append(node("strong", "", key || "Poza Docker Compose"), node("small", "", group.rows.length + " kontenerów"));
      const totals = node("div", "docker-group-totals");
      const coverage = metric => metric.known < group.rows.length ? " (" + metric.known + "/" + group.rows.length + ")" : "";
      totals.append(
        node("strong", "", "RAM " + size(group.memory.value) + coverage(group.memory)),
        node("small", "", "CPU " + (group.cpu.value == null ? "—" : group.cpu.value.toFixed(1) + "%") + coverage(group.cpu))
      );
      heading.append(title, totals);
      section.append(heading);
      const projectKey = "project:" + key;
      if (key) {
        const controls = node("div", "docker-group-controls");
        controls.append(actions(
          key + " (" + group.rows.length + " kontenerów)",
          projectKey,
          {kind: "docker_project", project: key, ids: group.rows.map(row => row.id)},
          group.rows.every(row => row.can_stop), true
        ));
        // Keep group controls available even when the container list is collapsed.
        heading.append(controls);
        controls.addEventListener("click", event => event.stopPropagation());
      }
      if (section.open) {
        section.append(table(["Kontener", "Status", "RAM", "CPU", "PID count", "Akcje"], group.rows.map(row => {
          const label = node("div");
          label.append(node("strong", "", row.name), node("p", "muted", row.image || ""));
          return [label, row.status, row.memory, row.cpu, row.pids,
            actions(row.name, "docker:" + row.id, {kind: "container", id: row.id}, row.can_stop, false, key ? projectKey : null)];
        })));
      }
      heading.addEventListener("click", event => {
        event.preventDefault();
        if (view.collapsed.has(key)) view.collapsed.delete(key);
        else view.collapsed.add(key);
        render();
      });
      return section;
    });
    $("vps-containers").replaceChildren(...sections);
    if (!sections.length) $("vps-containers").append(empty(docker.error || "Brak uruchomionych kontenerów."));
  }

  function render() {
    const data = view.data;
    if (!data?.memory) return;
    const memory = data.memory;
    const disk = data.disk;
    const ramPercent = percent(memory.used, memory.total);
    const swapPercent = percent(memory.swap_used, memory.swap_total);
    const docker = data.docker;
    $("vps-metrics").replaceChildren(
      meter("RAM", size(memory.used) + " / " + size(memory.total), size(memory.available) + " dostępne", ramPercent),
      meter("CPU", data.cpu == null ? "—" : data.cpu + "%", data.cores + " vCPU · load " + data.load.map(n => n.toFixed(2)).join(" / "), data.cpu),
      meter("Swap", size(memory.swap_used) + " / " + size(memory.swap_total), memory.swap_total ? "Zajętość swapu" : "Brak swapu", swapPercent),
      meter("Dysk /", size(disk.used) + " / " + size(disk.total), size(disk.free) + " wolne", percent(disk.used, disk.total)),
      meter("Kontenery Docker", docker.count ?? "—", docker.available ? "Uruchomione" : "Brak danych"),
      meter("OOM kills od startu", data.oom_kills ?? "—", "Uptime: " + duration(data.uptime))
    );
    const warnings = [];
    if (ramPercent >= 90) warnings.push("Wysokie wykorzystanie RAM: " + ramPercent + "%. Sprawdź najcięższe procesy i kontenery.");
    if (memory.swap_total === 0) warnings.push("Brak swapu. Przy braku RAM kernel może zakończyć procesy.");
    if (swapPercent >= 90) warnings.push("Swap jest prawie pełny.");
    if (percent(disk.used, disk.total) >= 90) warnings.push("Mało wolnego miejsca na dysku.");
    if (data.oom_kills > 0) warnings.push("Kernel odnotował OOM kills od uruchomienia systemu. To nie dowodzi przyczyny ostatniej awarii.");
    $("vps-warnings").replaceChildren(...warnings.map(value => node("div", "notice", value)));
    $("vps-chart").replaceChildren(historyChart(data.history || []));
    $("vps-sample").textContent = "Ostatni pomiar: " + formatDate(data.time) + " · historia od startu monitora, do 30 min";
    const query = $("process-search").value.toLowerCase();
    const rows = data.processes.filter(row => (row.name + " " + row.pid + " " + (row.cwd || "")).toLowerCase().includes(query));
    rows.sort((a, b) => (b[view.sort] ?? -1) - (a[view.sort] ?? -1));
    $("vps-processes").replaceChildren(table(["PID", "Proces", "UID", "RAM RSS", "% RAM", "CPU", "Akcje"], rows.map(row => [
      row.pid, processLabel(row), row.uid, size(row.rss), (percent(row.rss, memory.total) ?? "—") + "%",
      row.cpu == null ? "—" : row.cpu + "%",
      actions(row.name + " (PID " + row.pid + ")", "pid:" + row.pid, {kind: "process", pid: row.pid, start: row.start}, row.can_stop)
    ])));
    renderDocker(docker);
  }

  async function refresh() {
    if (view.busy) return;
    view.busy = true;
    try {
      view.data = await getJSON("/api/vps");
      render();
      if (state.tab !== "vps") return;
      $("connection").textContent = "● " + new Date().toLocaleTimeString("pl-PL");
      $("connection").classList.remove("error");
    } catch (error) {
      if (state.tab !== "vps") return;
      $("connection").textContent = "VPS offline: " + error.message;
      $("connection").classList.add("error");
    } finally {
      view.busy = false;
    }
  }

  $("process-search").oninput = render;
  $("process-sort").onchange = event => { view.sort = event.target.value; render(); };
  return { refresh };
})();
