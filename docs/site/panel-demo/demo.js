/* Interactive simulated Glasscage Control Panel.
   Runs 100% locally in the browser with zero network requests.
   Shares simulated container state with the parent landing-page terminal via localStorage + postMessage. */
(function () {
  "use strict";

  var STORAGE_KEY = "glasscage-demo-state-v1";

  function defaultState() {
    return {
      running: true,
      profile: "default",
      egressMode: "enforce",
      desktopRunning: true,
      sentinelRunning: true,
      gatewayPort: 8317,
      tools: {
        claude: true,
        cursor: true,
        openwork: true,
        kimi: true,
        grok: true,
        trae: true,
        gateway: true,
        rea: false,
        sentinel: true
      },
      logs: [
        { kind: "good", text: "[gcage] Container running (glasscage-dev, local access only)" },
        { kind: "good", text: "[glassgate] Outbound firewall active in ENFORCE mode" },
        { kind: "out", text: "[display] Browser desktop ready (gcage display url)" }
      ]
    };
  }

  function loadState() {
    try {
      var raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        var parsed = JSON.parse(raw);
        var base = defaultState();
        return Object.assign(base, parsed, { tools: Object.assign(base.tools, parsed.tools || {}) });
      }
    } catch (e) { /* storage unavailable */ }
    return defaultState();
  }

  var state = loadState();
  var activeView = "overview";
  var testHost = "telemetry.example.net";
  var testProc = "openwork";
  var testResult = null;

  function saveState(reason) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) { /* ignore */ }
    if (window.parent && window.parent !== window) {
      try {
        window.parent.postMessage({ type: "glasscage-demo-state", state: state, reason: reason || "panel" }, window.location.origin || "*");
      } catch (e) { /* ignore */ }
    }
  }

  function pushLog(kind, text) {
    state.logs.push({ kind: kind, text: text });
    if (state.logs.length > 18) state.logs.shift();
  }

  function syncTheme() {
    var saved = null;
    try { saved = localStorage.getItem("glasscage-theme"); } catch (e) { /* ignore */ }
    if (saved === "light" || saved === "dark") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  }
  syncTheme();

  window.addEventListener("message", function (ev) {
    if (!ev.data) return;
    if (ev.data.type === "glasscage-theme" && (ev.data.theme === "dark" || ev.data.theme === "light")) {
      document.documentElement.setAttribute("data-theme", ev.data.theme);
    }
    if (ev.data.type === "glasscage-demo-state" && ev.data.state) {
      state = Object.assign(defaultState(), ev.data.state);
      render();
    }
  });

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  }

  var TOOL_META = [
    { id: "claude", label: "Claude Code", desc: "Terminal coding agent in /scratchpad/claude" },
    { id: "cursor", label: "Cursor CLI", desc: "Terminal agent in /scratchpad/cursor" },
    { id: "openwork", label: "OpenWork Desktop", desc: "GUI workspace on the browser desktop" },
    { id: "trae", label: "Trae IDE", desc: "Desktop IDE on the browser desktop" },
    { id: "kimi", label: "Kimi Code", desc: "Terminal agent + optional web UI" },
    { id: "grok", label: "Grok CLI", desc: "Terminal agent in /scratchpad/grok" },
    { id: "gateway", label: "Local API Gateway", desc: "Local OpenAI/Anthropic model bridge" },
    { id: "rea", label: "REA", desc: "Reverse-engineering MCP/CLI + Hopper & pwntools (profile: security)" },
    { id: "sentinel", label: "Egress Inspector", desc: "Outbound HTTPS inspection and allowlist" }
  ];

  var NAV = [
    { id: "overview", label: "Overview" },
    { id: "desktop", label: "Virtual Desktop" },
    { id: "egress", label: "Network & Egress" },
    { id: "tools", label: "Tools & Profiles" }
  ];

  function enabledCount() {
    return Object.keys(state.tools).filter(function (k) { return state.tools[k]; }).length;
  }

  function applyProfile(p) {
    state.profile = p;
    if (p === "lean") {
      Object.keys(state.tools).forEach(function (k) { state.tools[k] = (k === "claude" || k === "gateway" || k === "sentinel"); });
      pushLog("good", "[gcage] Applied 'lean' profile (minimal image, fast rebuild)");
    } else if (p === "coder") {
      Object.keys(state.tools).forEach(function (k) { state.tools[k] = true; });
      pushLog("good", "[gcage] Applied 'coder' profile (CLI agents + desktop IDEs)");
    } else if (p === "security") {
      Object.keys(state.tools).forEach(function (k) { state.tools[k] = (k === "claude" || k === "gateway" || k === "rea" || k === "sentinel"); });
      pushLog("good", "[gcage] Applied 'security' profile (egress guard + REA + isolated security tools)");
    } else if (p === "full") {
      Object.keys(state.tools).forEach(function (k) { state.tools[k] = true; });
      pushLog("good", "[gcage] Applied 'full' profile (all CLI and desktop tools enabled)");
    } else {
      Object.keys(state.tools).forEach(function (k) { state.tools[k] = true; });
      state.tools.trae = false;
      state.tools.rea = false;
      pushLog("good", "[gcage] Applied 'default' profile");
    }
    saveState("profile:" + p);
    render();
  }

  function toggleContainer() {
    state.running = !state.running;
    if (state.running) {
      state.desktopRunning = true;
      state.sentinelRunning = state.tools.sentinel;
      pushLog("good", "[gcage] Container started (local ports assigned automatically)");
    } else {
      state.desktopRunning = false;
      state.sentinelRunning = false;
      pushLog("warn", "[gcage] Flushed credential backups and stopped container cleanly");
    }
    saveState(state.running ? "up" : "down");
    render();
  }

  function runEgressTest() {
    var h = (testHost || "").trim().toLowerCase();
    var p = (testProc || "claude").trim().toLowerCase();
    if (!h) return;
    var allowedMap = {
      claude: ["api.anthropic.com", "api.github.com", "registry.npmjs.org"],
      cursor: ["api2.cursor.sh", "api.github.com"],
      openwork: ["api.anthropic.com", "api.openai.com", "api.github.com"]
    };
    var list = allowedMap[p] || ["api.github.com"];
    var ok = list.some(function (d) { return h === d || h.endsWith("." + d); });
    if (state.egressMode === "audit" && !ok) {
      testResult = { allow: true, text: "AUDIT-ALLOW  " + p + " -> " + h + " (unlisted host logged to /shared/logs/egress-violations.log)" };
      pushLog("warn", "[egress] audit-allow " + p + " -> " + h);
    } else if (ok) {
      testResult = { allow: true, text: "ALLOWED  " + p + " -> " + h + " (matched allowlist in shared/egress.yaml)" };
      pushLog("good", "[egress] allowed " + p + " -> " + h);
    } else {
      testResult = { allow: false, text: "BLOCKED  " + p + " -> " + h + " (fail-closed policy; pre-drop request saved for review)" };
      pushLog("crit", "[egress] blocked " + p + " -> " + h);
    }
    saveState("egress-test");
    render();
  }

  function renderSidebar() {
    var sb = el("aside", "sidebar");
    var brand = el("div", "brand");
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "brand-logo");
    svg.setAttribute("viewBox", "0 0 64 64");
    svg.setAttribute("width", "28");
    svg.setAttribute("height", "28");
    svg.setAttribute("aria-hidden", "true");
    var ring = document.createElementNS(ns, "path");
    ring.setAttribute("d", "M48 14.5 A22 22 0 1 0 48 49.5");
    ring.setAttribute("fill", "none");
    ring.setAttribute("stroke", "currentColor");
    ring.setAttribute("stroke-width", "6.5");
    ring.setAttribute("stroke-linecap", "round");
    var gate = document.createElementNS(ns, "path");
    gate.setAttribute("d", "M54 20 V44 M32 32 H54");
    gate.setAttribute("fill", "none");
    gate.setAttribute("stroke", "var(--accent)");
    gate.setAttribute("stroke-width", "6.5");
    gate.setAttribute("stroke-linecap", "round");
    var dot = document.createElementNS(ns, "circle");
    dot.setAttribute("cx", "32");
    dot.setAttribute("cy", "32");
    dot.setAttribute("r", "5.5");
    dot.setAttribute("fill", "var(--accent)");
    svg.appendChild(ring);
    svg.appendChild(gate);
    svg.appendChild(dot);
    brand.appendChild(svg);
    var bt = el("div");
    bt.appendChild(el("span", "brand-name", "Glasscage"));
    bt.appendChild(el("span", "brand-sub", "interactive preview"));
    brand.appendChild(bt);
    sb.appendChild(brand);

    var pill = el("div", "status-pill");
    var left = el("span", "status-left");
    left.appendChild(el("span", "dot " + (state.running ? "dot-up" : "dot-down")));
    left.appendChild(el("span", "", state.running ? "glasscage-dev" : "stopped"));
    pill.appendChild(left);
    pill.appendChild(el("span", "mono subtle", state.running ? "up" : "off"));
    sb.appendChild(pill);

    var nav = el("nav", "nav");
    NAV.forEach(function (item) {
      var b = el("button", "nav-btn" + (activeView === item.id ? " is-active" : ""));
      b.type = "button";
      b.appendChild(el("span", "", item.label));
      if (item.id === "tools") b.appendChild(el("span", "nav-count", enabledCount() + "/" + TOOL_META.length));
      b.addEventListener("click", function () { activeView = item.id; render(); });
      nav.appendChild(b);
    });
    sb.appendChild(nav);

    var foot = el("div", "sb-foot");
    var sec = el("div", "sec-badge");
    sec.appendChild(el("span", "", "Local only"));
    sec.appendChild(el("span", "", "Offline UI"));
    foot.appendChild(sec);
    foot.appendChild(el("p", "demo-note", "Demo Control Panel. Changes here stay in sync with the terminal demo on the page."));
    sb.appendChild(foot);
    return sb;
  }

  function renderOverview(container) {
    var kpis = el("div", "kpi-grid");
    var cpuVal = state.running ? (state.desktopRunning ? "14.2%" : "3.8%") : "0.0%";
    var memPct = state.running ? (state.profile === "lean" ? 18 : 34) : 0;
    var items = [
      { label: "Container", val: state.running ? "Running" : "Stopped", sub: "Ubuntu 26.04 · local only" },
      { label: "CPU", val: cpuVal, sub: state.running ? "42 active processes" : "Idle" },
      { label: "Memory", val: state.running ? (state.profile === "lean" ? "0.9 GiB" : "1.8 GiB") : "0 B", sub: "of 8.0 GiB limit", pct: memPct },
      { label: "Egress Policy", val: state.egressMode.toUpperCase(), sub: state.sentinelRunning ? "TLS inspection active" : "Inspector stopped" }
    ];
    items.forEach(function (k) {
      var c = el("div", "kpi");
      c.appendChild(el("div", "kpi-label", k.label));
      c.appendChild(el("div", "kpi-val", k.val));
      c.appendChild(el("div", "kpi-sub", k.sub));
      if (k.pct !== undefined) {
        var m = el("div", "meter");
        var f = el("div", "meter-fill");
        f.style.width = k.pct + "%";
        m.appendChild(f);
        c.appendChild(m);
      }
      kpis.appendChild(c);
    });
    container.appendChild(kpis);

    var svcCard = el("section", "card");
    var head = el("div", "card-head");
    head.appendChild(el("h2", "card-title", "Local Services"));
    head.appendChild(el("span", "subtle", "Private to this machine · ports auto-assigned"));
    svcCard.appendChild(head);

    var rows = el("div", "rows");
    var services = [
      { name: "Browser Desktop", addr: "gcage display url", up: state.running && state.desktopRunning, onToggle: function () { state.desktopRunning = !state.desktopRunning; pushLog("out", "[display] Browser desktop " + (state.desktopRunning ? "started" : "stopped")); saveState("display"); render(); } },
      { name: "Egress Inspector UI", addr: "gcage sentinel url", up: state.running && state.sentinelRunning, onToggle: function () { state.sentinelRunning = !state.sentinelRunning; pushLog("out", "[glassgate] Inspector " + (state.sentinelRunning ? "started" : "stopped")); saveState("sentinel"); render(); } },
      { name: "Local API Gateway", addr: "gcage cliproxy url", up: state.running && state.tools.gateway, onToggle: function () { state.tools.gateway = !state.tools.gateway; pushLog("out", "[gateway] Local bridge " + (state.tools.gateway ? "enabled" : "disabled")); saveState("gateway"); render(); } }
    ];
    services.forEach(function (s) {
      var r = el("div", "row");
      var info = el("div", "row-info");
      var t = el("div", "row-title");
      t.appendChild(el("span", "dot " + (s.up ? "dot-up" : "dot-down")));
      t.appendChild(el("span", "", s.name));
      t.appendChild(el("span", "badge " + (s.up ? "badge-good" : ""), s.up ? "listening" : "stopped"));
      info.appendChild(t);
      info.appendChild(el("div", "row-desc mono", s.addr));
      r.appendChild(info);
      var act = el("div", "row-actions");
      var btn = el("button", "btn", s.up ? "Stop" : "Start");
      btn.type = "button";
      btn.disabled = !state.running;
      btn.addEventListener("click", s.onToggle);
      act.appendChild(btn);
      r.appendChild(act);
      rows.appendChild(r);
    });
    svcCard.appendChild(rows);
    container.appendChild(svcCard);
  }

  function renderDesktop(container) {
    var card = el("section", "card");
    var head = el("div", "card-head");
    head.appendChild(el("h2", "card-title", "Built-in Browser Desktop"));
    var shotBtn = el("button", "btn btn-primary", "Simulate Screenshot");
    shotBtn.type = "button";
    shotBtn.disabled = !(state.running && state.desktopRunning);
    shotBtn.addEventListener("click", function () {
      pushLog("good", "[display] Saved /scratchpad/common/desktop-capture.png (1920x1080)");
      saveState("screenshot");
      render();
    });
    head.appendChild(shotBtn);
    card.appendChild(head);

    var mock = el("div", "desktop-mock");
    var bar = el("div", "desktop-bar");
    bar.appendChild(el("span", "", state.running && state.desktopRunning ? "Browser Desktop · Dynamic Resize" : "Display stopped"));
    bar.appendChild(el("span", "", "Clipboard Sync: ON"));
    mock.appendChild(bar);

    var scr = el("div", "desktop-screen");
    var w1 = el("div", "desk-win");
    w1.appendChild(el("div", "desk-win-title", "Desktop IDE / Browser"));
    w1.appendChild(el("div", "", state.running && state.desktopRunning ? "GUI apps run isolated inside the container with browser automation support." : "Start the container and desktop to launch GUI apps."));
    var w2 = el("div", "desk-win");
    w2.appendChild(el("div", "desk-win-title", "Terminal (/scratchpad)"));
    w2.appendChild(el("div", "", "$ gcage display click 420 280"));
    w2.appendChild(el("div", "", "$ gcage desktop list -> openwork, trae-ide"));
    scr.appendChild(w1);
    scr.appendChild(w2);
    mock.appendChild(scr);
    card.appendChild(mock);
    container.appendChild(card);
  }

  function renderEgress(container) {
    var card = el("section", "card");
    var head = el("div", "card-head");
    head.appendChild(el("h2", "card-title", "Per-Process Egress Policy (shared/egress.yaml)"));
    var acts = el("div", "row-actions");
    ["enforce", "audit"].forEach(function (mode) {
      var b = el("button", "btn " + (state.egressMode === mode ? (mode === "enforce" ? "btn-primary" : "btn-warn") : ""), mode.toUpperCase());
      b.type = "button";
      b.addEventListener("click", function () {
        state.egressMode = mode;
        pushLog("good", "[egress] Switched policy mode to " + mode.toUpperCase());
        saveState("egress:" + mode);
        render();
      });
      acts.appendChild(b);
    });
    head.appendChild(acts);
    card.appendChild(head);

    var form = el("form", "egress-form");
    var hostIn = document.createElement("input");
    hostIn.type = "text";
    hostIn.value = testHost;
    hostIn.placeholder = "Hostname to test (e.g. api.anthropic.com)";
    hostIn.setAttribute("aria-label", "Hostname to test");
    hostIn.addEventListener("input", function () { testHost = hostIn.value; });

    var procSel = document.createElement("select");
    procSel.setAttribute("aria-label", "Process");
    ["claude", "cursor", "openwork"].forEach(function (p) {
      var opt = document.createElement("option");
      opt.value = p;
      opt.textContent = p;
      if (p === testProc) opt.selected = true;
      procSel.appendChild(opt);
    });
    procSel.addEventListener("change", function () { testProc = procSel.value; });

    var go = el("button", "btn btn-primary", "Test Rule");
    go.type = "submit";
    form.appendChild(hostIn);
    form.appendChild(procSel);
    form.appendChild(go);
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      runEgressTest();
    });
    card.appendChild(form);

    if (testResult) {
      card.appendChild(el("div", "test-out " + (testResult.allow ? "is-allow" : "is-block"), testResult.text));
    } else {
      card.appendChild(el("div", "subtle", "Try testing api.anthropic.com (allowed) vs. telemetry.example.net (blocked in ENFORCE mode)."));
    }
    container.appendChild(card);
  }

  function renderTools(container) {
    var pCard = el("section", "card");
    pCard.appendChild(el("h2", "card-title", "Workspace Profiles"));
    var grid = el("div", "presets");
    [
      { id: "lean", name: "Lean", desc: "Fast ~2 min build: core CLI, gateway, and egress inspector." },
      { id: "default", name: "Default", desc: "Daily CLI tools, desktop workspace, and full network visibility." },
      { id: "coder", name: "Coder", desc: "Coding CLIs plus desktop IDEs on the virtual display." },
      { id: "security", name: "Security", desc: "Lean base plus isolated security-tool router and pentest agents." },
      { id: "full", name: "Full", desc: "Every optional CLI, desktop IDE, and security module turned on." }
    ].forEach(function (p) {
      var b = el("button", "preset" + (state.profile === p.id ? " is-active" : ""));
      b.type = "button";
      b.appendChild(el("span", "preset-name", p.name));
      b.appendChild(el("span", "preset-desc", p.desc));
      b.addEventListener("click", function () { applyProfile(p.id); });
      grid.appendChild(b);
    });
    pCard.appendChild(grid);
    container.appendChild(pCard);

    var tCard = el("section", "card");
    tCard.appendChild(el("h2", "card-title", "Tool Switchboard (.devcontainer/tools.env)"));
    var rows = el("div", "rows");
    TOOL_META.forEach(function (t) {
      var r = el("div", "row");
      var info = el("div", "row-info");
      info.appendChild(el("div", "row-title", t.label));
      info.appendChild(el("div", "row-desc", t.desc));
      r.appendChild(info);
      var sw = el("button", "switch" + (state.tools[t.id] ? " is-on" : ""));
      sw.type = "button";
      sw.setAttribute("role", "switch");
      sw.setAttribute("aria-checked", state.tools[t.id] ? "true" : "false");
      sw.setAttribute("aria-label", "Toggle " + t.label);
      sw.addEventListener("click", function () {
        state.tools[t.id] = !state.tools[t.id];
        state.profile = "custom";
        pushLog("out", "[tools] " + t.label + " set to " + (state.tools[t.id] ? "ON" : "OFF") + " (applies on next rebuild)");
        saveState("tool:" + t.id);
        render();
      });
      r.appendChild(sw);
      rows.appendChild(r);
    });
    tCard.appendChild(rows);
    container.appendChild(tCard);
  }

  function renderLogCard(container) {
    var card = el("section", "card");
    var head = el("div", "card-head");
    head.appendChild(el("h2", "card-title", "Activity Log"));
    head.appendChild(el("span", "subtle", "Synced with terminal demo"));
    card.appendChild(head);
    var box = el("div", "log-box");
    state.logs.forEach(function (entry) {
      box.appendChild(el("div", "log-line is-" + (entry.kind || "out"), entry.text));
    });
    card.appendChild(box);
    container.appendChild(card);
    box.scrollTop = box.scrollHeight;
  }

  function render() {
    var root = document.getElementById("app");
    if (!root) return;
    root.textContent = "";
    root.appendChild(renderSidebar());

    var main = el("main", "main");
    var tb = el("header", "topbar");
    var titleWrap = el("div");
    var curNav = NAV.filter(function (n) { return n.id === activeView; })[0] || NAV[0];
    titleWrap.appendChild(el("h1", "", curNav.label));
    titleWrap.appendChild(el("div", "topbar-sub", "Profile: " + state.profile + " · Egress: " + state.egressMode.toUpperCase()));
    tb.appendChild(titleWrap);

    var actions = el("div", "topbar-actions");
    var toggleBtn = el("button", "btn " + (state.running ? "btn-crit" : "btn-primary"), state.running ? "Stop Container" : "Start Container");
    toggleBtn.type = "button";
    toggleBtn.addEventListener("click", toggleContainer);
    actions.appendChild(toggleBtn);

    var backupBtn = el("button", "btn", "Backup Secrets");
    backupBtn.type = "button";
    backupBtn.disabled = !state.running;
    backupBtn.addEventListener("click", function () {
      pushLog("good", "[secrets] Atomically refreshed host secrets/ (chmod 600, git-ignored)");
      saveState("backup");
      render();
    });
    actions.appendChild(backupBtn);

    var themeBtn = el("button", "btn", document.documentElement.getAttribute("data-theme") === "dark" ? "Light" : "Dark");
    themeBtn.type = "button";
    themeBtn.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      render();
    });
    actions.appendChild(themeBtn);
    tb.appendChild(actions);
    main.appendChild(tb);

    var content = el("div", "content");
    if (activeView === "overview") renderOverview(content);
    else if (activeView === "desktop") renderDesktop(content);
    else if (activeView === "egress") renderEgress(content);
    else renderTools(content);
    renderLogCard(content);
    main.appendChild(content);
    root.appendChild(main);
  }

  render();
})();
