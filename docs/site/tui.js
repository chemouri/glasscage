/* Glasscage landing page: interactive CLI simulator + modal Web Control Panel preview.
   Uses createElement/textContent only: zero eval, zero network calls, strict CSP safe.
   State stays synced between the terminal and ./panel-demo/index.html via localStorage + postMessage. */
(function () {
  "use strict";

  var STORAGE_KEY = "glasscage-demo-state-v1";
  var PANEL_HREF = "./panel-demo/index.html";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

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
        sentinel: true
      },
      logs: [
        { kind: "good", text: "[gcage] Container running (glasscage-dev, loopback 127.0.0.1 only)" },
        { kind: "good", text: "[glassgate] Active in ENFORCE mode · DNS lockdown ON" },
        { kind: "out", text: "[display] TigerVNC :99 + noVNC gateway ready (token: gcage display url)" }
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

  var demoState = loadState();
  var openWindow = null;

  function saveState(reason) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(demoState)); } catch (e) { /* ignore */ }
    if (openWindow && openWindow.frame && openWindow.frame.contentWindow) {
      try {
        openWindow.frame.contentWindow.postMessage(
          { type: "glasscage-demo-state", state: demoState, reason: reason || "cli" },
          window.location.origin || "*"
        );
      } catch (e) { /* ignore */ }
    }
    updateHeaderStatus();
  }

  function pushDemoLog(kind, text) {
    demoState.logs.push({ kind: kind, text: text });
    if (demoState.logs.length > 18) demoState.logs.shift();
  }

  /* ---- Modal browser window (opens simulated Control Panel in place) ---- */
  function attachGrip(grip, getSize, apply) {
    var start = null;
    grip.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      start = { x: ev.clientX, y: ev.clientY, size: getSize() };
      grip.setPointerCapture(ev.pointerId);
      ev.preventDefault();
    });
    grip.addEventListener("pointermove", function (ev) {
      if (!start) return;
      apply(start.size.w + (ev.clientX - start.x), start.size.h + (ev.clientY - start.y));
    });
    function stop(ev) {
      if (!start) return;
      start = null;
      if (grip.hasPointerCapture && grip.hasPointerCapture(ev.pointerId)) grip.releasePointerCapture(ev.pointerId);
    }
    grip.addEventListener("pointerup", stop);
    grip.addEventListener("pointercancel", stop);
  }

  function closePanelModal() {
    if (!openWindow) return;
    var w = openWindow;
    openWindow = null;
    document.removeEventListener("keydown", w.onKey, true);
    w.overlay.remove();
    document.body.classList.remove("has-window");
    if (w.opener && typeof w.opener.focus === "function") w.opener.focus();
  }

  function openPanelModal(opener) {
    closePanelModal();
    saveState("open-panel");

    var overlay = el("div", "win-overlay");
    var modal = el("div", "win win-browser");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-label", "Glasscage Control Panel Preview");

    var bar = el("div", "win-bar");
    var id = el("div", "win-id");
    id.appendChild(el("span", "win-dot"));
    id.appendChild(el("span", "win-title", "Glasscage Control Panel"));
    id.appendChild(el("span", "win-address", "https://127.0.0.1:49312/  (simulated preview)"));
    bar.appendChild(id);

    var tools = el("div", "win-tools");
    var openTab = el("a", "win-btn", "Open in new tab");
    openTab.href = PANEL_HREF;
    openTab.target = "_blank";
    openTab.rel = "noopener";
    tools.appendChild(openTab);

    var close = el("button", "win-btn win-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "Close Control Panel preview");
    close.addEventListener("click", closePanelModal);
    tools.appendChild(close);
    bar.appendChild(tools);
    modal.appendChild(bar);

    var body = el("div", "win-body");
    var frame = document.createElement("iframe");
    frame.className = "win-frame";
    frame.src = PANEL_HREF;
    frame.title = "Glasscage Control Panel interactive preview";
    body.appendChild(frame);
    modal.appendChild(body);

    var grip = el("button", "win-grip");
    grip.type = "button";
    grip.setAttribute("aria-label", "Resize Control Panel window");
    modal.appendChild(grip);

    overlay.appendChild(modal);
    overlay.addEventListener("click", function (ev) { if (ev.target === overlay) closePanelModal(); });

    function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
    attachGrip(
      grip,
      function () { var r = modal.getBoundingClientRect(); return { w: r.width, h: r.height }; },
      function (w, h) {
        modal.style.width = clamp(w, 360, window.innerWidth - 28) + "px";
        modal.style.height = clamp(h, 300, window.innerHeight - 28) + "px";
      }
    );

    function onKey(ev) {
      if (ev.key === "Escape") { ev.preventDefault(); closePanelModal(); }
    }
    document.addEventListener("keydown", onKey, true);
    document.body.appendChild(overlay);
    document.body.classList.add("has-window");
    openWindow = { overlay: overlay, frame: frame, onKey: onKey, opener: opener || null };
    close.focus();
  }

  /* Wire any trigger buttons/links on the page */
  Array.prototype.forEach.call(document.querySelectorAll("[data-open-panel]"), function (trigger) {
    trigger.addEventListener("click", function (ev) {
      if (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
      ev.preventDefault();
      openPanelModal(trigger);
    });
  });

  /* ---- Scripted CLI Terminal ---- */
  var win = document.getElementById("term-window");
  var logEl = document.getElementById("term-log");
  var input = document.getElementById("term-cmd");
  var sendBtn = document.getElementById("term-run");
  var clearBtn = document.getElementById("term-clear");
  var acList = document.getElementById("term-ac");
  var statusEl = document.getElementById("term-status");
  var dotEl = document.getElementById("term-dot");
  if (!win || !logEl || !input) return;

  function updateHeaderStatus() {
    if (statusEl) {
      statusEl.textContent = demoState.running
        ? "running · " + demoState.profile + " · egress " + demoState.egressMode.toUpperCase()
        : "stopped · volumes preserved";
      statusEl.classList.toggle("is-off", !demoState.running);
    }
    if (dotEl) dotEl.classList.toggle("is-off", !demoState.running);
  }

  window.addEventListener("message", function (ev) {
    if (ev.data && ev.data.type === "glasscage-demo-state" && ev.data.state) {
      demoState = Object.assign(defaultState(), ev.data.state);
      updateHeaderStatus();
      appendRow("note", "[panel -> terminal] synced state: container " + (demoState.running ? "running" : "stopped") + ", profile=" + demoState.profile + ", egress=" + demoState.egressMode);
      logEl.scrollTop = logEl.scrollHeight;
    }
  });

  var COMMANDS = [
    { cmd: "gcage up", desc: "Start the isolated container and probe free loopback ports" },
    { cmd: "gcage panel", desc: "Launch the interactive Web Control Panel preview" },
    { cmd: "gcage display url", desc: "Print the local TigerVNC / noVNC desktop URL" },
    { cmd: "gcage egress status", desc: "Check outbound policy mode and per-process rules" },
    { cmd: "gcage egress test telemetry.example.net openwork", desc: "Test whether a process can reach a host" },
    { cmd: "gcage inspect --stats", desc: "Show decrypted upload and download totals by host" },
    { cmd: "gcage profile lean", desc: "Switch to the minimal fast-build toolset" },
    { cmd: "gcage profile default", desc: "Switch back to the default CLI + desktop toolset" },
    { cmd: "gcage backup-secrets", desc: "Snapshot credentials into git-ignored host secrets/" },
    { cmd: "gcage down", desc: "Flush backups and stop the container cleanly" },
    { cmd: "help", desc: "List available demo commands" },
    { cmd: "clear", desc: "Clear the terminal" }
  ];

  var history = [];
  var histIdx = -1;
  var acIdx = -1;
  var acMatches = [];

  function appendRow(kind, text) {
    if (kind === "pre") {
      var wrap = el("div", "term-row term-pre");
      wrap.appendChild(el("pre", "", text));
      logEl.appendChild(wrap);
      return;
    }
    var row = el("div", "term-row term-" + kind);
    if (kind === "cmd") {
      row.appendChild(el("span", "term-ps1", "$"));
      row.appendChild(el("span", "", text));
    } else {
      row.appendChild(el("span", "", text));
    }
    logEl.appendChild(row);
  }

  function appendPanelButton() {
    var row = el("div", "term-row");
    var btn = el("button", "term-action-btn", "Open Web Control Panel Preview");
    btn.type = "button";
    btn.addEventListener("click", function () { openPanelModal(btn); });
    row.appendChild(btn);
    logEl.appendChild(row);
  }

  function runCommand(raw) {
    var cleaned = (raw || "").trim();
    if (!cleaned) return;
    var cmd = cleaned.replace(/^glasscage\b/, "gcage");
    history.push(cleaned);
    histIdx = history.length;
    hideAC();

    if (cmd === "clear") {
      logEl.textContent = "";
      return;
    }
    appendRow("cmd", cleaned);

    if (cmd === "help") {
      appendRow("pre", COMMANDS.map(function (c) { return c.cmd.padEnd(50, " ") + c.desc; }).join("\n"));
    } else if (cmd === "gcage" || cmd === "gcage panel" || cmd === "gcage panel --tls") {
      appendRow("pre",
        "  Glasscage Control Panel  [glasscage]\n" +
        "  ──────────────────────────────────────────────────────────\n" +
        "  Open URL   : https://127.0.0.1:49312/open?token=9f3a...e7c1\n" +
        "  Security   : TLS 1.3 · X25519MLKEM768 · 100% offline assets\n" +
        "  Status     : container " + (demoState.running ? "running" : "stopped") + " · profile " + demoState.profile
      );
      appendPanelButton();
      openPanelModal(input);
    } else if (cmd === "gcage up") {
      demoState.running = true;
      demoState.desktopRunning = true;
      demoState.sentinelRunning = demoState.tools.sentinel;
      pushDemoLog("good", "[gcage] Container started via terminal demo (127.0.0.1 only)");
      saveState("up");
      appendRow("out", "[gcage] Probing loopback ports: 8317 free, 7900 free, 8090 free");
      appendRow("good", "[gcage] Container running (profile: " + demoState.profile + ", egress: " + demoState.egressMode.toUpperCase() + ")");
      appendRow("out", "[display] Virtual desktop ready - tokenized link via gcage display url");
      appendPanelButton();
    } else if (cmd === "gcage down") {
      demoState.running = false;
      demoState.desktopRunning = false;
      demoState.sentinelRunning = false;
      pushDemoLog("warn", "[gcage] Flushed backups and stopped container via terminal demo");
      saveState("down");
      appendRow("out", "[gcage] Flushing credential backups before stop...");
      appendRow("warn", "[gcage] Container stopped cleanly. Named volumes and secrets/ preserved.");
    } else if (cmd === "gcage display url") {
      if (!demoState.running) {
        appendRow("warn", "Container is stopped. Run 'gcage up' first.");
      } else {
        appendRow("good", "Virtual desktop (TigerVNC + noVNC gateway, token auth): :7900");
        appendRow("note", "Dynamic window resize and clipboard sync are enabled. GUI apps share display :99.");
      }
    } else if (cmd === "gcage egress status") {
      appendRow("good", "Egress Inspector · mode=" + demoState.egressMode.toUpperCase() + " · DNS lockdown=ON");
      appendRow("pre",
        "PROCESS        ALLOWED HOSTS          BLOCKED            MODE\n" +
        "claude         api.anthropic.com      unlisted hosts     " + demoState.egressMode.toUpperCase() + "\n" +
        "cursor         *.cursor.sh            unlisted hosts     " + demoState.egressMode.toUpperCase() + "\n" +
        "openwork       provider APIs, github  telemetry domains  " + demoState.egressMode.toUpperCase()
      );
    } else if (cmd.indexOf("gcage egress test ") === 0) {
      var parts = cmd.split(/\s+/);
      var host = parts[3] || "telemetry.example.net";
      var proc = parts[4] || "openwork";
      var allowed = (host === "api.anthropic.com" || host === "api.github.com");
      if (allowed) {
        appendRow("good", "ALLOWED  " + proc + " -> " + host + " (matched allowlist in shared/egress.yaml)");
      } else if (demoState.egressMode === "audit") {
        appendRow("warn", "AUDIT-ALLOW  " + proc + " -> " + host + " (logged for review)");
      } else {
        appendRow("crit", "BLOCKED  " + proc + " -> " + host + " (stopped before leaving container; payload saved)");
      }
    } else if (cmd === "gcage inspect --stats") {
      appendRow("pre",
        "HOST                           FLOWS   UPLOAD      DOWNLOAD    VERDICT\n" +
        "api.anthropic.com              38      162 KiB     1.84 MiB    ALLOWED\n" +
        "api.github.com                 14      19 KiB      294 KiB     ALLOWED\n" +
        "registry.npmjs.org             6       5 KiB       3.40 MiB    ALLOWED\n" +
        "telemetry.example.net          3       0 B         0 B         BLOCKED"
      );
      appendRow("note", "Run 'gcage inspect' on your host to stream decrypted packets straight into Wireshark.");
    } else if (cmd === "gcage profile lean" || cmd === "gcage profile default") {
      var p = cmd.split(/\s+/)[2];
      demoState.profile = p;
      if (p === "lean") {
        Object.keys(demoState.tools).forEach(function (k) { demoState.tools[k] = (k === "claude" || k === "gateway" || k === "sentinel"); });
      } else {
        Object.keys(demoState.tools).forEach(function (k) { demoState.tools[k] = true; });
      }
      pushDemoLog("good", "[gcage] Profile switched to '" + p + "' via terminal demo");
      saveState("profile:" + p);
      appendRow("good", "[gcage] tools.env updated to '" + p + "' preset. Open the Control Panel preview to see it live.");
    } else if (cmd === "gcage backup-secrets") {
      pushDemoLog("good", "[secrets] Refreshed host secrets/ (chmod 600, git-ignored)");
      saveState("backup");
      appendRow("out", "[*] Staging credential folders atomically (pruning removed tokens)...");
      appendRow("good", "[+] Done. Host secrets/ updated with chmod 600.");
    } else {
      appendRow("warn", "This demo shell runs sample Glasscage commands. Type 'help' or click any command chip below.");
    }

    Array.prototype.forEach.call(document.querySelectorAll(".scenario-chip"), function (chip) {
      chip.classList.toggle("is-active", chip.getAttribute("data-cmd") === cmd);
    });
    logEl.scrollTop = logEl.scrollHeight;
  }

  function hideAC() {
    if (!acList) return;
    acList.hidden = true;
    acList.textContent = "";
    acMatches = [];
    acIdx = -1;
    input.setAttribute("aria-expanded", "false");
  }

  function renderAC(q) {
    if (!acList) return;
    var needle = (q || "").trim().toLowerCase();
    acMatches = COMMANDS.filter(function (c) {
      return !needle || c.cmd.toLowerCase().indexOf(needle) !== -1 || c.desc.toLowerCase().indexOf(needle) !== -1;
    });
    if (!acMatches.length) { hideAC(); return; }
    acList.textContent = "";
    acIdx = 0;
    acMatches.forEach(function (item, idx) {
      var li = el("li", "term-ac-item" + (idx === 0 ? " is-active" : ""));
      li.setAttribute("role", "option");
      li.appendChild(el("span", "term-ac-cmd", item.cmd));
      li.appendChild(el("span", "term-ac-desc", item.desc));
      li.addEventListener("mousedown", function (ev) {
        ev.preventDefault();
        input.value = "";
        runCommand(item.cmd);
      });
      acList.appendChild(li);
    });
    acList.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function moveAC(delta) {
    if (!acMatches.length || acList.hidden) return;
    acIdx = (acIdx + delta + acMatches.length) % acMatches.length;
    Array.prototype.forEach.call(acList.children, function (li, i) {
      li.classList.toggle("is-active", i === acIdx);
    });
  }

  input.addEventListener("input", function () {
    if (input.value.trim().length > 0) renderAC(input.value);
    else hideAC();
  });

  input.addEventListener("keydown", function (ev) {
    if (ev.key === "Tab") {
      ev.preventDefault();
      if (acList.hidden) { renderAC(input.value); return; }
      if (acMatches[acIdx]) { input.value = acMatches[acIdx].cmd; hideAC(); }
      return;
    }
    if (ev.key === "Escape") { hideAC(); return; }
    if (ev.key === "Enter") {
      ev.preventDefault();
      if (!acList.hidden && acMatches[acIdx] && input.value.trim() !== acMatches[acIdx].cmd) {
        input.value = acMatches[acIdx].cmd;
      }
      var val = input.value;
      input.value = "";
      runCommand(val);
      return;
    }
    if (ev.key === "ArrowUp") {
      if (!acList.hidden) { ev.preventDefault(); moveAC(-1); return; }
      if (histIdx > 0) { ev.preventDefault(); histIdx -= 1; input.value = history[histIdx]; }
      return;
    }
    if (ev.key === "ArrowDown") {
      if (!acList.hidden) { ev.preventDefault(); moveAC(1); return; }
      if (histIdx < history.length - 1) { ev.preventDefault(); histIdx += 1; input.value = history[histIdx]; }
      else { histIdx = history.length; input.value = ""; }
      return;
    }
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "l") {
      ev.preventDefault();
      logEl.textContent = "";
    }
  });

  if (sendBtn) {
    sendBtn.addEventListener("click", function () {
      var val = input.value;
      input.value = "";
      runCommand(val || "help");
      input.focus();
    });
  }
  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      logEl.textContent = "";
      input.focus();
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll(".scenario-chip[data-cmd]"), function (chip) {
    chip.addEventListener("click", function () {
      var c = chip.getAttribute("data-cmd");
      if (c) runCommand(c);
    });
  });

  updateHeaderStatus();
  appendRow("cmd", "gcage up");
  appendRow("out", "[gcage] Probing loopback ports: 8317 free, 7900 free, 8090 free");
  appendRow("good", "[gcage] Container running · virtual desktop :7900 · network inspector :8090");
  appendRow("note", "Try any command below, or type 'gcage panel' to open the interactive Web Control Panel.");
  appendPanelButton();
})();
