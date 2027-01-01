/* Glasscage Control Panel SPA - 100% offline, zero external dependencies.
 * Non-blocking stale-while-revalidate state + SSE job streaming.
 */
(() => {
  'use strict';

  const CSRF = (document.querySelector('meta[name="devc-csrf"]')?.getAttribute('content') || '').trim();

  // ---- Crisp inline monochrome SVG icons (offline, zero CDNs) ----
  const ICONS = {
    overview: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/></svg>',
    services: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="6" rx="1.5"/><rect x="2" y="14" width="20" height="6" rx="1.5"/><circle cx="6" cy="7" r="1"/><circle cx="6" cy="17" r="1"/></svg>',
    vitals: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    tools: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>',
    network: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
    wizards: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>',
    integrations: '<svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>',
    lock: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
    external: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
    refresh: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
    sun: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/><line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/><line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/></svg>',
    moon: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    copy: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    menu: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="18" x2="21" y2="18"/></svg>',
    activity: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/></svg>',
  };

  const NAV_ITEMS = [
    { id: 'overview', label: 'Overview', sub: 'Sandbox status, quick launchpad & container lifecycle', section: 'Control', key: '1' },
    { id: 'services', label: 'Services & Desktop', sub: 'Virtual desktop, GUI apps, AI gateways, Sentinel & VPN', section: 'Control', key: '2' },
    { id: 'vitals', label: 'Vitals & Processes', sub: 'Live CPU, memory, disk mounts & container processes', section: 'Control', key: '3' },
    { id: 'tools', label: 'Tools & Profiles', sub: 'Image presets and .devcontainer/tools.env switchboard', section: 'Configure', key: '4' },
    { id: 'network', label: 'Network & Storage', sub: 'Egress policy, RiseupVPN, port bridges & linked folders', section: 'Configure', key: '5' },
    { id: 'wizards', label: 'Safe Wizards', sub: 'Copy-paste terminal playbooks for privileged & interactive flows', section: 'Guides', key: '6' },
    { id: 'integrations', label: 'Integrations', sub: 'Skill-grounded prompt templates for new apps, IDEs & gateways', section: 'Guides', key: '7' },
  ];

  // Not a catalog category: a menu entry for a command that is already
  // installed, so it is offered next to the catalog profiles but skips the
  // install checklist.
  const LAUNCHER_PROFILE = {
    id: 'launcher',
    label: 'Openbox menu entry only (no install)',
    module: 'skills/tool-integration/references/use-case-desktop-gui.md',
  };

  const PROMPT_BLUEPRINTS = [
    {
      id: 'integrate-tool',
      title: 'Integrate a Tool',
      desc: 'CLI agent, AI gateway, desktop app, security launcher or an Openbox menu entry, through one guided skill.',
      skill: 'skills/tool-integration/SKILL.md',
      fields: [
        // `when` lists the profile ids a field applies to ('' = auto-detect);
        // `rerender` swaps the visible fields when the profile changes.
        { id: 'profile', group: 'What you are adding', label: 'Integration profile', kind: 'select', source: 'profiles', none: 'Auto — detect from the facts below', rerender: true, default: '' },
        { id: 'toolId', group: 'What you are adding', when: ['', 'agents', 'gateways', 'desktop', 'security'], label: 'Tool slug (kebab-case)', placeholder: 'my-gateway', default: 'my-tool' },
        { id: 'repo', group: 'What you are adding', when: ['', 'agents', 'gateways', 'desktop', 'security'], wide: true, label: 'Upstream repo, package or release URL', placeholder: 'https://github.com/org/my-tool/releases', default: 'https://github.com/org/my-tool' },
        { id: 'port', group: 'Network', when: ['', 'agents', 'gateways', 'security'], label: 'Loopback port (if it serves one)', placeholder: 'blank = probe a free port', default: '' },
        { id: 'displayName', group: 'Desktop app', when: ['desktop'], label: 'Display name', placeholder: 'Cursor IDE', default: 'My IDE' },
        { id: 'cdpPort', group: 'Desktop app', when: ['desktop'], label: 'CDP loopback port', placeholder: '9337', default: '9337' },
        { id: 'protocol', group: 'Desktop app', when: ['desktop'], label: 'OAuth URI scheme (optional)', placeholder: 'myide', default: '' },
        { id: 'menuLabel', group: 'Menu entry', when: [LAUNCHER_PROFILE.id], label: 'Menu item label', placeholder: 'Lazygit (Terminal)', default: 'Claude Code (Terminal)' },
        { id: 'menuFile', group: 'Menu entry', when: [LAUNCHER_PROFILE.id], label: 'XML snippet filename', placeholder: 'cli-tools.xml', default: 'custom-tools.xml' },
        { id: 'menuCmd', group: 'Menu entry', when: [LAUNCHER_PROFILE.id], wide: true, mono: true, label: 'Command to run in the terminal', placeholder: 'cd /scratchpad/claude && claude', default: 'cd /scratchpad/claude && claude' },
      ],
      // The skill owns the steps; the prompt only hands over the profile and the
      // facts typed here, so it cannot drift from the checklist.
      build: (f) => {
        if (f.profile?.id === LAUNCHER_PROFILE.id) {
          return `Add a lightweight Openbox desktop menu launcher following \`${LAUNCHER_PROFILE.module}\` and \`docs/references/desktop-apps.md\`.

- Create \`scripts/desktop-apps/openbox-menu.d/${f.menuFile}\`.
- Add an \`<item label="${f.menuLabel}">\` that opens \`xfce4-terminal\` (or \`xterm\`) executing: \`${f.menuCmd}\`.
- Quote every hex color argument (e.g. \`-bg "#1e2430"\`) so GLib \`g_shell_parse_argv()\` never treats \`#\` as a comment, and escape \`&\` as \`&amp;\`.
- Apply immediately without rebuild by running \`gcage display start\` and verify the menu with \`gcage display screenshot\`.`;
        }
        const facts = [
          `- Slug: \`${f.toolId}\` (switch \`INSTALL_${String(f.toolId).toUpperCase().replace(/[^A-Z0-9]+/g, '_')}\`)`,
          `- Upstream: ${f.repo}`,
        ];
        if (f.profile?.id === 'desktop') {
          facts.push(`- Display name: ${f.displayName}`, `- CDP loopback port: ${f.cdpPort}`);
          facts.push(f.protocol ? `- OAuth URI scheme: \`${f.protocol}://\`` : '- OAuth URI scheme: none given; find out whether login needs one');
        } else {
          facts.push(f.port
            ? `- Loopback port: ${f.port}, published only as \`127.0.0.1:${f.port}:${f.port}\``
            : '- Loopback port: none given; if it serves one, probe a free port at start (never hardcode a default) and print it from `status`');
        }
        const profileLine = f.profile
          ? `Profile: ${f.profile.label}, picked in the panel. Read \`${f.profile.module}\` first and confirm in one line that it fits; ask me instead of guessing if it does not.`
          : 'Profile: not picked. Detect it from the facts below (skill steps 1–2), state it, and ask me when two fit.';
        return `Integrate \`${f.toolId}\` into this sandbox with \`skills/tool-integration/SKILL.md\`.

${profileLine}

Facts from the panel:
${facts.join('\n')}

Follow the skill end to end: research before writing, then every step of \`skills/tool-integration/references/base-checklist.md\` including its Verify section. Report any check you could not run instead of marking it done.`;
      },
    },
    {
      id: 'egress-audit',
      title: 'Inspect & Whitelist Tool Egress',
      desc: 'Capture decrypted TLS flows with Glasstap and lock down egress.yaml.',
      skill: 'skills/sentinel-network-monitor/SKILL.md',
      fields: [
        { id: 'toolProc', group: 'Target', label: 'Process / tool name', placeholder: 'openwork', default: 'openwork' },
        { id: 'testCmd', group: 'Target', wide: true, mono: true, label: 'Command or action to exercise', placeholder: 'gcage openwork start', default: 'gcage openwork start' },
      ],
      build: (f) => `Audit and harden outbound network egress for \`${f.toolProc}\` using \`skills/sentinel-network-monitor/SKILL.md\`.

Steps:
1. Verify Glasstap is active (\`sentinel status\` and \`sentinel doctor --json\`).
2. Exercise \`${f.testCmd}\` while observing outbound domains and paths.
3. Check \`/shared/logs/egress-violations.log\` and Sentinel flows to separate required API endpoints from telemetry/analytics domains.
4. Update \`.devcontainer/sentinel/egress.yaml\` with a minimal fail-closed \`allowed_domains\` and \`blocked_domains\` rule for \`${f.toolProc}\`.
5. Validate every expected allow/block decision with \`gcage egress test <domain> ${f.toolProc}\`.`,
    },
    {
      id: 'host-webapp',
      title: 'Connect Agent / Playwright to Host Web App',
      desc: 'Safely reach a dev server on the host machine via host.docker.internal.',
      skill: 'skills/host-webapp-access/SKILL.md',
      fields: [
        { id: 'hostPort', group: 'Target', label: 'Host app port', placeholder: '5173', default: '5173' },
        { id: 'goal', group: 'Target', kind: 'textarea', rows: 2, label: 'Task to perform', placeholder: 'Run Playwright smoke test & visual QA', default: 'Inspect UI, run Playwright checks, and capture screenshots' },
      ],
      build: (f) => `Follow \`skills/host-webapp-access/SKILL.md\` to reach the web app running on my host machine at port ${f.hostPort}.

- Always target \`http://host.docker.internal:${f.hostPort}\` (NEVER \`localhost:${f.hostPort}\`).
- First probe reachability with \`curl -sS -m 5 -o /dev/null -w '%{http_code}\\n' http://host.docker.internal:${f.hostPort}/\`. If it returns \`000\`, pause and ask me to run \`./scripts/gcage host-port add ${f.hostPort}\` on my host.
- Never suggest \`--network=host\` or binding to \`0.0.0.0\`.
- Once reachable, ${f.goal}.`,
    },
  ];

  // The free-form task rides on every blueprint: the fields pick the fixture,
  // the task carries what the owner actually wants (edge cases, constraints).
  // The profile is resolved from the live catalog, so the build() functions get
  // the label and reference module instead of hardcoding a category list.
  function profileOptions() {
    return [...(state.data.integrations?.profiles || []), LAUNCHER_PROFILE];
  }

  function profileFor(id) {
    if (!id) return null;
    return profileOptions().find((p) => p.id === id) || null;
  }

  function fieldApplies(f, vals) {
    return !f.when || f.when.includes(vals.profile || '');
  }

  function buildPrompt(bp, vals) {
    const base = bp.build({ ...vals, profile: profileFor(vals.profile) });
    const task = String(vals.task || '').trim();
    return task ? `${base}\n\nAdditional info:\n${task}` : base;
  }

  // Selecting a blueprint field rewrites the preview in place: no full re-render,
  // so the textarea keeps focus and the caret stays where the user left it.
  function syncBlueprintField(el) {
    const bp = PROMPT_BLUEPRINTS.find((b) => b.id === state.blueprintId);
    if (!bp) return;
    state.blueprintValues[bp.id][el.dataset.bpField] = el.value;
    const field = bp.fields.find((f) => f.id === el.dataset.bpField);
    if (field?.rerender) { renderContent(); return; }
    const pre = document.getElementById('prompt-preview');
    if (pre) pre.textContent = buildPrompt(bp, state.blueprintValues[bp.id]);
  }

  // ---- Application State ----
  const state = {
    view: (location.hash.replace(/^#/, '') || 'overview'),
    theme: localStorage.getItem('devc_cp_theme') || 'dark',
    scale: localStorage.getItem('devc_cp_scale') || 'm',
    mobileNavOpen: false,
    sseConnected: false,
    vitalsPaused: false,
    procFilter: '',
    procSort: 'cpu_pct', // cpu_pct | rss_kb | pid
    toolCategory: 'all',
    toolProfile: 'all',
    profileSearch: '',
    previewProfile: null,
    toolSearch: '',
    egressTestResult: null,
    egressTestBusy: false,
    egressTestDomain: '',
    egressTestProc: 'claude',
    selectedVpnLoc: '',
    forwardContainerPort: '',
    forwardHostPort: '',
    blueprintId: 'integrate-tool',
    blueprintValues: {},
    busyKeys: new Set(),
    data: {
      overview: null,
      vitals: null,
      services: null,
      tools: null,
      network: null,
      integrations: null,
    },
    loading: new Set(),
    history: { cpu: [], mem: [] },
    jobs: [],
    jobLogs: {}, // jobId -> string[]
    activeJobId: null,
    drawerOpen: false,
    sidebarCollapsed: localStorage.getItem('gcage_sidebar_collapsed') === '1',
    modal: null, // null | { kind: 'confirm' | 'security', ... }
    toasts: [],
  };

  if (!NAV_ITEMS.some((n) => n.id === state.view)) state.view = 'overview';
  // Seed default blueprint values
  for (const bp of PROMPT_BLUEPRINTS) {
    state.blueprintValues[bp.id] = {};
    for (const f of bp.fields) state.blueprintValues[bp.id][f.id] = f.default;
    state.blueprintValues[bp.id].task = '';
  }

  document.documentElement.setAttribute('data-theme', state.theme);
  document.documentElement.setAttribute('data-scale', state.scale);

  // ---- Helpers ----
  function esc(s) {
    return String(s ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtBytes(n) {
    if (!n || n <= 0) return '0 B';
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
    let idx = 0;
    let v = Number(n);
    while (v >= 1024 && idx < units.length - 1) { v /= 1024; idx += 1; }
    return `${v.toFixed(v >= 100 ? 0 : v >= 10 ? 1 : 2)} ${units[idx]}`;
  }

  function meterClass(pct) {
    if (pct >= 85) return 'crit';
    if (pct >= 65) return 'warn';
    return '';
  }

  function toast(msg, kind = 'info') {
    const id = Math.random().toString(36).slice(2);
    state.toasts.push({ id, msg, kind });
    renderToasts();
    setTimeout(() => {
      state.toasts = state.toasts.filter((t) => t.id !== id);
      renderToasts();
    }, 4000);
  }

  async function copyText(text, btnEl) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      if (btnEl) {
        const orig = btnEl.innerHTML;
        btnEl.textContent = 'Copied!';
        setTimeout(() => { btnEl.innerHTML = orig; }, 1400);
      } else {
        toast('Copied to clipboard', 'good');
      }
    } catch {
      toast('Could not access clipboard', 'warn');
    }
  }

  async function apiGet(path) {
    const res = await fetch(path, { credentials: 'same-origin', cache: 'no-store' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function apiPost(path, payload = {}) {
    const res = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-Devc-CSRF': CSRF,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  // ---- Data Fetchers (Non-blocking stale-while-revalidate) ----
  // Each slice keeps a request counter: a slow poll issued before a job
  // finished must not land after the post-job refresh and overwrite it.
  const sliceSeq = {};

  async function loadSlice(name, { silent = false } = {}) {
    if (!silent && !state.data[name]) state.loading.add(name);
    const seq = (sliceSeq[name] = (sliceSeq[name] || 0) + 1);
    try {
      const d = await apiGet(`/api/${name}`);
      if (seq !== sliceSeq[name]) return;
      state.data[name] = d;
      if (name === 'overview' && Array.isArray(d.active_jobs)) {
        mergeJobs(d.active_jobs);
      }
      if (name === 'vitals' && d.stats) {
        state.history.cpu.push(Number(d.stats.cpu_pct) || 0);
        state.history.mem.push(Number(d.stats.mem_pct) || 0);
        if (state.history.cpu.length > 30) state.history.cpu.shift();
        if (state.history.mem.length > 30) state.history.mem.shift();
      }
      if (name === 'network' && d.vpn && !state.selectedVpnLoc) {
        state.selectedVpnLoc = d.vpn.location || 'Amsterdam';
      }
    } catch (err) {
      if (!silent) toast(`Failed to load ${name}: ${err.message}`, 'crit');
    } finally {
      state.loading.delete(name);
      render();
    }
  }

  async function loadViewData(view, { force = false } = {}) {
    const needed = {
      overview: ['overview', 'vitals'],
      services: ['services', 'overview'],
      vitals: ['vitals', 'overview'],
      tools: ['tools', 'overview'],
      network: ['network', 'overview'],
      wizards: ['overview', 'services'],
      integrations: ['integrations', 'overview'],
    }[view] || ['overview'];
    await Promise.all(needed.map((k) => loadSlice(k, { silent: !force && Boolean(state.data[k]) })));
  }

  function mergeJobs(list) {
    const byId = new Map(state.jobs.map((j) => [j.id, j]));
    for (const j of list) byId.set(j.id, j);
    state.jobs = Array.from(byId.values()).sort((a, b) => (b.started_at || 0) - (a.started_at || 0)).slice(0, 30);
    if (!state.activeJobId && state.jobs.length) state.activeJobId = state.jobs[0].id;
  }

  async function openJob(jobId) {
    state.activeJobId = jobId;
    state.drawerOpen = true;
    renderDrawer();
    try {
      const full = await apiGet(`/api/jobs/${encodeURIComponent(jobId)}`);
      state.jobLogs[jobId] = full.logs || [];
      mergeJobs([full]);
      renderDrawer();
    } catch {
      /* ignore */
    }
  }

  // A job changes sandbox state: refresh the open view now, and once more a
  // moment later for daemons that report ready only after their command
  // returns. Bursts of events (several jobs ending) collapse into one pass.
  let refreshTimers = [];
  function refreshAfterChange() {
    refreshTimers.forEach(clearTimeout);
    refreshTimers = [150, 3000].map((ms) => setTimeout(() => loadViewData(state.view, { force: true }), ms));
  }

  // Events sent while the stream was down are lost, so a reconnect re-reads
  // the job list and the open view instead of trusting what is on screen.
  async function resyncAfterReconnect() {
    try {
      const { jobs } = await apiGet('/api/jobs');
      if (Array.isArray(jobs)) mergeJobs(jobs);
    } catch { /* the view refresh below still runs */ }
    renderSidebar();
    renderDrawer();
    refreshAfterChange();
  }

  // ---- SSE Live Stream ----
  function connectSSE() {
    const es = new EventSource('/api/events');
    let everConnected = false;
    es.addEventListener('connected', () => {
      state.sseConnected = true;
      renderLiveDot();
      if (everConnected) resyncAfterReconnect();
      everConnected = true;
    });
    es.addEventListener('job_update', (ev) => {
      try {
        const j = JSON.parse(ev.data);
        mergeJobs([j]);
        if (j.status === 'succeeded') toast(`Completed: ${j.label}`, 'good');
        if (j.status === 'failed') toast(`Failed: ${j.label} (exit ${j.exit_code})`, 'crit');
        renderSidebar();
        renderDrawer();
      } catch { /* ignore */ }
    });
    es.addEventListener('job_log', (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (!state.jobLogs[msg.id]) state.jobLogs[msg.id] = [];
        state.jobLogs[msg.id].push(msg.line);
        if (state.jobLogs[msg.id].length > 600) state.jobLogs[msg.id].shift();
        if (state.drawerOpen && state.activeJobId === msg.id) appendDrawerLogLine(msg.line);
      } catch { /* ignore */ }
    });
    es.addEventListener('state_changed', refreshAfterChange);
    es.onerror = () => {
      state.sseConnected = false;
      renderLiveDot();
    };
  }

  // ---- Actions ----
  async function runBusy(key, fn) {
    if (state.busyKeys.has(key)) return;
    state.busyKeys.add(key);
    render();
    try {
      await fn();
    } catch (err) {
      toast(err.message || 'Action failed', 'crit');
    } finally {
      state.busyKeys.delete(key);
      render();
    }
  }

  async function triggerService(service, action) {
    await runBusy(`svc:${service}:${action}`, async () => {
      const res = await apiPost('/api/services/control', { service, action });
      if (res.job) {
        mergeJobs([res.job]);
        state.activeJobId = res.job.id;
        state.jobLogs[res.job.id] = [];
        state.drawerOpen = true;
        toast(`Running: ${res.job.label}`, 'info');
      }
    });
  }

  async function triggerLifecycle(action, confirm = false) {
    await runBusy(`life:${action}`, async () => {
      const res = await apiPost('/api/lifecycle', { action, confirm });
      if (res.job) {
        mergeJobs([res.job]);
        state.activeJobId = res.job.id;
        state.jobLogs[res.job.id] = [];
        state.drawerOpen = true;
        toast(`Started: ${res.job.label}`, 'info');
      }
    });
  }

  async function triggerVpn(action, location = '') {
    await runBusy(`vpn:${action}`, async () => {
      const res = await apiPost('/api/vpn/control', { action, location });
      if (res.job) {
        mergeJobs([res.job]);
        state.activeJobId = res.job.id;
        state.jobLogs[res.job.id] = [];
        state.drawerOpen = true;
        toast(`Running: ${res.job.label}`, 'info');
      }
    });
  }

  async function openSecRouterWithToken() {
    await runBusy('secrouter:open', async () => {
      const res = await apiPost('/api/security-router/open-url', {});
      if (res.url) {
        window.open(res.url, '_blank', 'noopener,noreferrer');
        toast('Opened Security Router Glasstap UI', 'good');
      }
    });
  }

  async function triggerSecurityTool(tool, action, confirm = false) {
    await runBusy(`sec:${tool}:${action}`, async () => {
      const res = await apiPost('/api/security-tools/control', { tool, action, confirm });
      if (res.job) {
        mergeJobs([res.job]);
        state.activeJobId = res.job.id;
        state.jobLogs[res.job.id] = [];
        state.drawerOpen = true;
        toast(`Running: ${res.job.label}`, 'info');
      }
      await loadSlice('services', { silent: true });
    });
  }

  async function openSentinelWithToken() {
    await runBusy('sentinel:open', async () => {
      const res = await apiPost('/api/sentinel/open-url', {});
      if (res.url) {
        window.open(res.url, '_blank', 'noopener,noreferrer');
        toast('Opened Glasstap Web UI', 'good');
      }
    });
  }

  async function openDesktopWithToken() {
    await runBusy('desktop:open', async () => {
      const res = await apiPost('/api/desktop/open-url', {});
      if (res.url) {
        window.open(res.url, '_blank', 'noopener,noreferrer');
        toast('Opened Virtual Desktop (tokenized link)', 'good');
      }
    });
  }

  // ---- Inline SVG Sparkline ----
  function renderSparkline(values, colorVar = 'var(--accent)') {
    const pts = values.length ? values : [0];
    const max = Math.max(10, ...pts);
    const w = 240, h = 48;
    const coords = pts.map((v, i) => {
      const x = pts.length === 1 ? w : (i / (pts.length - 1)) * w;
      const y = h - Math.max(2, (v / max) * (h - 6)) - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    const poly = coords.join(' ');
    const area = `0,${h} ${poly} ${w},${h}`;
    return `<div class="sparkline-wrap"><svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
      <polygon points="${area}" fill="${colorVar}" fill-opacity="0.14"/>
      <polyline points="${poly}" fill="none" stroke="${colorVar}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
    </svg></div>`;
  }

  // ---- View Renderers ----
  function renderShimmerCards(count = 4) {
    return `<div class="kpi-grid">${Array.from({ length: count }, () => '<div class="card shimmer-card" style="height:100px"></div>').join('')}</div>
      <div class="card shimmer-card" style="height:200px"></div>`;
  }

  function renderOverview() {
    const ov = state.data.overview;
    if (!ov) return renderShimmerCards(4);
    const c = ov.container || {};
    const vt = state.data.vitals;
    const st = vt?.stats || null;
    const rootDisk = (vt?.disks || []).find((d) => d.mount === '/') || (vt?.disks || [])[0];
    const running = Boolean(c.running);

    const driftBanner = (ov.drift_tools || []).length > 0
      ? `<div class="notice notice-warn">
          <div><strong>${ov.drift_tools.length} tool switch${ov.drift_tools.length > 1 ? 'es' : ''} pending rebuild:</strong>
            <span class="mono">${ov.drift_tools.map((d) => `${d.id}=${d.configured ? 'on' : 'off'}`).join(', ')}</span>
          </div>
          <div class="row-actions">
            <button class="btn btn-sm" data-nav="tools">Review Switches</button>
            <button class="btn btn-sm btn-warn" data-confirm-life="rebuild">Rebuild Now</button>
          </div>
        </div>`
      : '';

    const kpis = `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label"><span>CPU Usage</span><span class="mono">${st ? `${st.pids} pids` : '—'}</span></div>
          ${st ? `<div class="kpi-val">${st.cpu_pct.toFixed(1)}%</div>${renderSparkline(state.history.cpu, 'var(--accent)')}` : (running ? '<div class="shimmer-line" style="height:28px;width:90px;margin:6px 0"></div><div class="shimmer-line" style="height:42px;width:100%"></div>' : '<div class="kpi-val muted">—</div><div class="kpi-sub">Container stopped</div>')}
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Memory</span><span class="mono">${st ? `${st.mem_pct.toFixed(1)}%` : '—'}</span></div>
          ${st ? `<div class="kpi-val">${esc(st.mem_used_str)}</div><div class="kpi-sub">of ${esc(st.mem_limit_str)}</div><div class="meter"><div class="meter-fill ${meterClass(st.mem_pct)}" style="width:${Math.min(100, st.mem_pct)}%"></div></div>` : (running ? '<div class="shimmer-line" style="height:28px;width:110px;margin:6px 0"></div><div class="shimmer-line" style="height:10px;width:100%"></div>' : '<div class="kpi-val muted">—</div><div class="kpi-sub">Container stopped</div>')}
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Services Active</span><span class="mono">${esc(ov.profile)}</span></div>
          <div class="kpi-val">${ov.running_services_count}<span class="muted" style="font-size:0.95rem"> / ${ov.total_services_count}</span></div>
          <div class="kpi-sub">${ov.tools_enabled_count}/${ov.tools_total_count} image tools on · ${ov.links_count} links</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Egress &amp; VPN</span><span class="badge ${ov.egress.mode === 'enforce' ? 'badge-good' : 'badge-warn'}">${esc(ov.egress.mode)}</span></div>
          <div class="kpi-val" style="font-size:1.15rem;margin-top:0.15rem">${ov.vpn.connected ? `VPN · ${esc(ov.vpn.location)}` : 'Direct Egress'}</div>
          <div class="kpi-sub">${rootDisk ? `Disk ${rootDisk.pct}% (${fmtBytes(rootDisk.free_bytes)} free)` : `${ov.egress.violations_count} policy violations`}</div>
        </div>
      </div>`;

    const links = (ov.quick_links || []).map((q) => {
      const busyKey = `${q.id}:open`;
      const openBtn = q.needs_auth_url
        ? `<button class="btn btn-sm ${q.up ? 'btn-primary' : ''}" data-open-url="${esc(q.id)}" ${state.busyKeys.has(busyKey) ? 'disabled' : ''}>${state.busyKeys.has(busyKey) ? '<span class="spinner"></span>' : ''}Open ${ICONS.external}</button>`
        : `<a class="btn btn-sm ${q.up ? 'btn-primary' : ''}" href="${esc(q.url)}" target="_blank" rel="noopener noreferrer">Open ${ICONS.external}</a>`;
      return `<div class="launch-tile">
        <div class="launch-info">
          <div class="launch-title"><span class="dot ${q.up ? 'dot-good' : ''}"></span>${esc(q.label)}</div>
          <div class="launch-sub">${esc(q.sub)}</div>
        </div>
        ${openBtn}
      </div>`;
    }).join('');

    return `
      <section class="hero-bar">
        <div class="hero-meta">
          <div class="hero-title-row">
            <span class="dot ${running ? 'dot-good' : 'dot-warn'}"></span>
            <span class="hero-name">${esc(c.name || ov.workspace_name)}</span>
            <span class="badge ${running ? 'badge-good' : 'badge-warn'}">${running ? 'Running' : esc(c.state || 'Stopped')}</span>
            ${c.short_id ? `<span class="badge mono">${esc(c.short_id)}</span>` : ''}
            ${ov.claude_pin ? `<span class="badge badge-info mono">claude@${esc(ov.claude_pin)}</span>` : ''}
          </div>
          <div class="subtle">${esc(c.status_text || 'Not running')} · ${c.mounts_count || 0} mounts · ${ov.app_ports_count || 0} loopback ports</div>
        </div>
        <div class="hero-actions">
          ${running
            ? `<button class="btn btn-sm" data-life="doctor" ${state.busyKeys.has('life:doctor') ? 'disabled' : ''}>Run Doctor</button>
               <button class="btn btn-sm" data-life="sync_skills" ${state.busyKeys.has('life:sync_skills') ? 'disabled' : ''}>Sync Skills</button>
               <button class="btn btn-sm" data-life="backup_secrets" ${state.busyKeys.has('life:backup_secrets') ? 'disabled' : ''}>Backup Secrets</button>
               <button class="btn btn-sm" data-life="upgrade" ${state.busyKeys.has('life:upgrade') ? 'disabled' : ''}>Upgrade CLIs</button>
               <button class="btn btn-sm btn-warn" data-confirm-life="rebuild">Rebuild</button>
               <button class="btn btn-sm btn-crit" data-confirm-life="down">Stop</button>`
            : `<button class="btn btn-sm" data-life="doctor" ${state.busyKeys.has('life:doctor') ? 'disabled' : ''}>Run Doctor</button>
               <button class="btn btn-sm btn-good" data-life="up" ${state.busyKeys.has('life:up') ? 'disabled' : ''}>Start Container</button>
               <button class="btn btn-sm btn-warn" data-confirm-life="rebuild">Rebuild</button>`}
        </div>
      </section>
      ${driftBanner}
      ${kpis}
      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Deep-Link Launchpad</h2>
          <span class="subtle">All endpoints bind strictly to 127.0.0.1 loopback</span>
        </div>
        <div class="launch-grid">${links}</div>
      </section>
    `;
  }

  function svcActionButtons(svcId, isRunning, extraHtml = '') {
    const busyStart = state.busyKeys.has(`svc:${svcId}:start`);
    const busyRestart = state.busyKeys.has(`svc:${svcId}:restart`);
    const busyStop = state.busyKeys.has(`svc:${svcId}:stop`);
    return `<div class="row-actions">
      ${extraHtml}
      ${isRunning
        ? `<button class="btn btn-sm" data-svc="${esc(svcId)}" data-act="restart" ${busyRestart ? 'disabled' : ''}>${busyRestart ? '<span class="spinner"></span>' : ''}Restart</button>
           <button class="btn btn-sm btn-crit" data-svc="${esc(svcId)}" data-act="stop" ${busyStop ? 'disabled' : ''}>${busyStop ? '<span class="spinner"></span>' : ''}Stop</button>`
        : `<button class="btn btn-sm btn-good" data-svc="${esc(svcId)}" data-act="start" ${busyStart ? 'disabled' : ''}>${busyStart ? '<span class="spinner"></span>' : ''}Start</button>`}
    </div>`;
  }

  function renderServices() {
    const sv = state.data.services;
    if (!sv) return renderShimmerCards(2);
    if (!sv.container_running) {
      return `<div class="notice notice-warn"><div>Container is not running. Start the devcontainer to manage live services.</div><button class="btn btn-sm btn-good" data-life="up">Start Container</button></div>`;
    }
    const disp = sv.display || {};
    const sent = sv.sentinel || {};
    const vpn = sv.vpn || {};

    const desktopRows = (sv.desktop_apps || []).map((a) => `
      <div class="row-item">
        <div class="row-main">
          <span class="dot ${a.running ? 'dot-good' : ''}"></span>
          <div class="row-text">
            <div class="row-title">${esc(a.display_name)}
              <span class="badge ${a.rebuild_needed ? 'badge-warn' : (a.running ? 'badge-good' : '')}">${!a.enabled_in_tools ? 'Disabled' : (a.rebuild_needed ? 'Not installed · Rebuild needed' : (a.running ? 'Running' : 'Stopped'))}</span>
              <span class="badge mono">${esc(a.version ? 'v' + a.version : 'Version unknown')}</span>
              ${a.update_available ? `<span class="update-dot" tabindex="0" title="New upstream release: ${esc(a.upstream?.latest)}. Pinned apps require a reviewed version update." aria-label="Update available"></span>` : ''}
              ${a.cdp_port ? `<span class="badge mono ${a.cdp_ready ? 'badge-accent' : ''}">CDP :${a.cdp_port}</span>` : ''}
              ${a.protocol ? `<span class="badge mono">${esc(a.protocol)}://</span>` : ''}
            </div>
            <div class="row-desc mono">${esc(a.scratch_dir)}${a.pid ? ` · pid ${a.pid}` : ''}</div>
          </div>
        </div>
        ${!a.enabled_in_tools ? '<button class="btn btn-sm" data-nav="tools">Enable in Tools</button>' : (a.rebuild_needed ? '<button class="btn btn-sm btn-warn" data-confirm-life="rebuild">Rebuild</button>' : svcActionButtons(`desktop:${a.id}`, a.running, `<button class="btn btn-sm" data-open-url="desktop">View on :99</button>${a.update_supported && a.update_available ? `<button class="btn btn-sm" data-update-tool="${esc(a.id)}" data-pinned="${a.update_pinned}">${a.update_pinned ? 'Review update' : 'Update'}</button>` : ''}`))}
      </div>`).join('');

    const gwRows = (sv.gateways || []).map((g) => `
      <div class="row-item">
        <div class="row-main">
          <span class="dot ${g.running ? 'dot-good' : ''}"></span>
          <div class="row-text">
            <div class="row-title">${esc(g.label)}
              <span class="badge ${g.running ? 'badge-good' : ''}">${g.running ? 'Listening' : 'Stopped'}</span>
              <span class="badge mono">:${g.port}</span>
            </div>
            <div class="row-desc mono">${esc(g.url)}</div>
          </div>
        </div>
        ${g.controllable
          ? svcActionButtons(g.id, g.running, `<a class="btn btn-sm btn-primary" href="${esc(g.url)}" target="_blank" rel="noopener noreferrer">Open ${ICONS.external}</a>`)
          : `<div class="row-actions"><a class="btn btn-sm" href="${esc(g.url)}" target="_blank" rel="noopener noreferrer">Open ${ICONS.external}</a><button class="btn btn-sm btn-ghost" data-nav="wizards">Start via CLI</button></div>`}
      </div>`).join('');

    const agentBadges = (sv.agents || []).map((ag) => `
      <div class="launch-tile">
        <div class="launch-info">
          <div class="launch-title"><span class="dot ${ag.installed ? 'dot-good' : ''}"></span>${esc(ag.label)}</div>
          <div class="launch-sub">${esc(ag.desc)}</div>
        </div>
        <span class="badge ${ag.installed ? 'badge-good' : (ag.enabled_in_tools ? 'badge-warn' : '')}">${ag.installed ? 'Installed' : (ag.enabled_in_tools ? 'Pending rebuild' : 'Disabled')}</span>
      </div>`).join('');

    const secRt = sv.security_runtime || { router: null, tools: [] };
    const secRouter = secRt.router;
    const secTools = secRt.tools || [];
    const secCard = secRouter ? `
      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Security Sandbox Router &amp; Isolated Tools</h2>
          <span class="subtle mono">${esc(secRouter.network)} (${esc(secRouter.router_ip)}) · fail-closed</span>
        </div>
        <div class="row-list">
          <div class="row-item">
            <div class="row-main">
              <span class="dot ${secRouter.healthy && secRouter.firewall_active ? 'dot-good' : 'dot-warn'}"></span>
              <div class="row-text">
                <div class="row-title">Security Egress Router (Glasstap)
                  <span class="badge ${secRouter.healthy ? 'badge-good' : 'badge-warn'}">${secRouter.healthy ? 'Running' : (secRouter.running ? 'Starting' : 'Stopped')}</span>
                  <span class="badge ${secRouter.firewall_active ? 'badge-accent' : 'badge-warn'}">${secRouter.firewall_active ? 'Firewall Active' : 'Firewall Off'}</span>
                  <span class="badge mono">:${secRouter.ui_port}</span>
                </div>
                <div class="row-desc">Isolates Strix/Decepticon workers on --internal bridge · ${secRouter.recent_flows || 0} recent flows</div>
              </div>
            </div>
            <div class="row-actions">
              ${secRouter.healthy ? `<button class="btn btn-sm btn-primary" data-open-sec-router>Open Glasstap ${ICONS.external}</button>` : ''}
              ${secRouter.running
                ? `<button class="btn btn-sm" data-sec-tool="router" data-sec-act="restart">Restart</button><button class="btn btn-sm btn-crit" data-sec-tool="router" data-sec-act="stop">Stop</button>`
                : `<button class="btn btn-sm btn-good" data-sec-tool="router" data-sec-act="start">Start Router</button>`}
            </div>
          </div>
          ${secTools.map((st) => {
            const warnings = Array.isArray(st.warnings) ? st.warnings : [];
            const isRunning = st.status === 'Running';
            const healthyReady = isRunning && warnings.length === 0 && st.network_isolated && secRouter.healthy && secRouter.firewall_active;
            const dotClass = healthyReady ? 'dot-good' : (isRunning ? 'dot-warn' : '');
            const badgeClass = healthyReady ? 'badge-good' : (warnings.length || st.status === 'Not created' ? 'badge-warn' : '');
            const badgeText = healthyReady ? 'Ready' : (warnings.length ? 'Needs repair' : esc(st.status));
            const desc = warnings.length
              ? `<span style="color:var(--warn)">${warnings.map((w) => esc(w)).join(' · ')}</span>`
              : `Dedicated Docker CLI container · workers route strictly through ${esc(secRouter.name)}`;
            const canOpenUi = st.ui_url && st.ui_healthy !== false && /^http:\/\/(127\.0\.0\.1|localhost):\d+\//.test(st.ui_url);
            return `
          <div class="row-item">
            <div class="row-main">
              <span class="dot ${dotClass}"></span>
              <div class="row-text">
                <div class="row-title">${esc(st.id)}
                  <span class="badge mono">v${esc(st.version)}</span>
                  <span class="badge ${badgeClass}">${badgeText}</span>
                </div>
                <div class="row-desc">${desc}</div>
              </div>
            </div>
            <div class="row-actions">
              ${canOpenUi ? `<a class="btn btn-sm btn-primary" href="${esc(st.ui_url)}" target="_blank" rel="noopener noreferrer">Open dashboard ${ICONS.external}</a>` : ''}
              ${isRunning && warnings.length ? `<button class="btn btn-sm btn-good" data-sec-tool="${esc(st.id)}" data-sec-act="start">Repair</button>` : ''}
              ${st.status === 'Not created'
                ? `<button class="btn btn-sm btn-primary" data-sec-tool="${esc(st.id)}" data-sec-act="provision" data-sec-confirm="true">Provision</button>`
                : (isRunning
                  ? `<button class="btn btn-sm btn-crit" data-sec-tool="${esc(st.id)}" data-sec-act="stop">Stop</button>`
                  : `<button class="btn btn-sm btn-good" data-sec-tool="${esc(st.id)}" data-sec-act="start">Start</button>`)}
            </div>
          </div>`;
          }).join('')}
        </div>
      </section>` : '';

    return `
      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Virtual Desktop &amp; GUI Apps</h2>
          <div class="row-actions">
            <button class="btn btn-sm btn-primary" data-open-url="desktop">Open Desktop ${ICONS.external}</button>
          </div>
        </div>
        <div class="row-list">
          <div class="row-item">
            <div class="row-main">
              <span class="dot ${disp.running ? 'dot-good' : 'dot-warn'}"></span>
              <div class="row-text">
                <div class="row-title">Virtual Display :99
                  <span class="badge ${disp.running ? 'badge-good' : 'badge-warn'}">${disp.running ? 'Active' : 'Stopped'}</span>
                  <span class="badge mono">${esc(disp.backend || 'tigervnc')} · ${esc(disp.resolution || '1920x1080')}</span>
                </div>
                <div class="row-desc">Token-protected noVNC gateway (:7900), single resize owner, UTF-8 clipboard bridge &amp; tint2 dock</div>
              </div>
            </div>
            ${svcActionButtons('display', disp.running)}
          </div>
          ${desktopRows}
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">AI Gateways</h2>
          <span class="subtle">Loopback-published API &amp; dashboard endpoints</span>
        </div>
        <div class="row-list">${gwRows}</div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Security &amp; Egress Services</h2>
          <button class="btn btn-sm btn-ghost" data-nav="network">Policy &amp; VPN Settings →</button>
        </div>
        <div class="row-list">
          <div class="row-item">
            <div class="row-main">
              <span class="dot ${sent.running ? 'dot-good' : 'dot-warn'}"></span>
              <div class="row-text">
                <div class="row-title">Glasstap
                  <span class="badge ${sent.running ? 'badge-good' : 'badge-warn'}">${sent.running ? 'Running' : 'Stopped'}</span>
                  <span class="badge ${sent.mode === 'enforce' ? 'badge-accent' : 'badge-warn'}">${esc((sent.mode || 'enforce').toUpperCase())}</span>
                  <span class="badge mono">:8090</span>
                </div>
                <div class="row-desc">Pure-Rust L7 TLS proxy, policy guard &amp; PCAP recorder · ${sent.violations_count || 0} logged violations</div>
              </div>
            </div>
            ${svcActionButtons('sentinel', sent.running, `<button class="btn btn-sm btn-primary" data-open-sentinel>Open Sentinel ${ICONS.external}</button>`)}
          </div>
          <div class="row-item">
            <div class="row-main">
              <span class="dot ${vpn.connected ? 'dot-good' : ''}"></span>
              <div class="row-text">
                <div class="row-title">RiseupVPN Tunnel
                  <span class="badge ${vpn.connected ? 'badge-good' : ''}">${vpn.connected ? `Connected · ${esc(vpn.location)}` : 'Disconnected'}</span>
                  ${vpn.killswitch
                    ? '<span class="badge badge-warn">Killswitch ACTIVE</span>'
                    : (vpn.killswitch_pref ? '<span class="badge">Killswitch on connect</span>' : '')}
                </div>
                <div class="row-desc">Community LEAP OpenVPN tunnel (coexists with Sentinel via UDP exemption)</div>
              </div>
            </div>
            <div class="row-actions">
              ${vpn.connected
                ? `<button class="btn btn-sm btn-crit" data-vpn="down" ${state.busyKeys.has('vpn:down') ? 'disabled' : ''}>Disconnect</button>`
                : `<button class="btn btn-sm btn-good" data-vpn="up" ${state.busyKeys.has('vpn:up') ? 'disabled' : ''}>Connect</button>`}
              <button class="btn btn-sm" data-nav="network">Switch Location</button>
            </div>
          </div>
        </div>
      </section>

      ${secCard}

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Agent CLIs in Sandbox</h2>
          <button class="btn btn-sm btn-ghost" data-nav="tools">Manage Tools →</button>
        </div>
        <div class="launch-grid">${agentBadges}</div>
      </section>
    `;
  }

  function renderVitals() {
    const vt = state.data.vitals;
    if (!vt) return renderShimmerCards(4);
    if (!vt.running) {
      return `<div class="notice notice-warn"><div>Container is not running. Start it to inspect live CPU, RAM, disk, and process telemetry.</div><button class="btn btn-sm btn-good" data-life="up">Start Container</button></div>`;
    }
    const st = vt.stats || { cpu_pct: 0, mem_pct: 0, mem_used_str: '—', mem_limit_str: '—', net_io: '—', block_io: '—', pids: 0 };
    const disks = (vt.disks || []).filter((d) => !d.shared_fs || d.mount === '/' || d.mount === '/workspace');
    let procs = (vt.processes || []).slice();
    if (state.procFilter.trim()) {
      const q = state.procFilter.trim().toLowerCase();
      procs = procs.filter((p) => (p.comm || '').toLowerCase().includes(q) || (p.args || '').toLowerCase().includes(q) || String(p.pid).includes(q));
    }
    procs.sort((a, b) => (b[state.procSort] || 0) - (a[state.procSort] || 0));

    return `
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label"><span>CPU</span><span class="mono">${state.vitalsPaused ? 'paused' : 'live'}</span></div>
          <div class="kpi-val">${st.cpu_pct.toFixed(2)}%</div>
          ${renderSparkline(state.history.cpu, 'var(--accent)')}
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Memory</span><span class="mono">${st.mem_pct.toFixed(1)}%</span></div>
          <div class="kpi-val">${esc(st.mem_used_str)}</div>
          <div class="kpi-sub">Limit ${esc(st.mem_limit_str)}</div>
          ${renderSparkline(state.history.mem, 'var(--info)')}
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Network I/O</span><span class="mono">RX / TX</span></div>
          <div class="kpi-val" style="font-size:1.1rem;margin-top:0.2rem">${esc(st.net_io)}</div>
          <div class="kpi-sub">Since container start</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>Block I/O &amp; PIDs</span><span class="mono">${st.pids} procs</span></div>
          <div class="kpi-val" style="font-size:1.1rem;margin-top:0.2rem">${esc(st.block_io)}</div>
          <div class="kpi-sub">Container cgroup totals</div>
        </div>
      </div>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Disk &amp; Volume Usage</h2>
          <button class="btn btn-sm" data-toggle-pause>${state.vitalsPaused ? 'Resume Polling' : 'Pause Polling'}</button>
        </div>
        <div class="row-list">
          ${disks.map((d) => `
            <div class="row-item">
              <div class="row-main" style="flex-direction:column;align-items:stretch;gap:0.3rem">
                <div style="display:flex;justify-content:space-between;gap:0.6rem;font-size:0.86rem">
                  <span class="mono" style="font-weight:600">${esc(d.mount)}</span>
                  <span class="mono muted">${fmtBytes(d.used_bytes)} / ${fmtBytes(d.total_bytes)} (${d.pct}%) · ${fmtBytes(d.free_bytes)} free</span>
                </div>
                <div class="meter"><div class="meter-fill ${meterClass(d.pct)}" style="width:${Math.min(100, d.pct)}%"></div></div>
              </div>
            </div>`).join('')}
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Top Container Processes <span class="badge mono">${procs.length}</span></h2>
          <div class="row-actions">
            <input type="search" id="proc-filter" placeholder="Filter process or PID..." value="${esc(state.procFilter)}" style="width:210px" />
            <div class="seg">
              <button class="seg-btn ${state.procSort === 'cpu_pct' ? 'active' : ''}" data-proc-sort="cpu_pct">CPU</button>
              <button class="seg-btn ${state.procSort === 'rss_kb' ? 'active' : ''}" data-proc-sort="rss_kb">RAM</button>
              <button class="seg-btn ${state.procSort === 'pid' ? 'active' : ''}" data-proc-sort="pid">PID</button>
            </div>
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>PID</th><th>Process</th><th>User</th><th>CPU %</th><th>RAM</th><th>Uptime</th><th>Command</th></tr></thead>
            <tbody>
              ${procs.map((p) => `
                <tr>
                  <td class="mono">${p.pid}</td>
                  <td class="mono" style="font-weight:600">${esc(p.comm)}</td>
                  <td class="muted">${esc(p.user)}</td>
                  <td class="mono">${p.cpu_pct.toFixed(1)}%</td>
                  <td class="mono">${fmtBytes((p.rss_kb || 0) * 1024)}</td>
                  <td class="mono muted">${esc(p.elapsed)}</td>
                  <td><div class="proc-args" title="${esc(p.args)}">${esc(p.args)}</div></td>
                </tr>`).join('') || '<tr><td colspan="7" class="muted">No matching processes</td></tr>'}
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  function renderTools() {
    const td = state.data.tools;
    if (!td) return renderShimmerCards(4);
    const cats = ['all', 'agents', 'gateways', 'desktop', 'security'];
    let list = td.tools || [];
    if (state.toolProfile !== 'all') list = list.filter((t) => (t.profiles || []).includes(state.toolProfile));
    if (state.toolCategory !== 'all') list = list.filter((t) => t.category === state.toolCategory);
    if (state.toolSearch.trim()) {
      const q = state.toolSearch.trim().toLowerCase();
      list = list.filter((t) => t.id.includes(q) || t.label.toLowerCase().includes(q) || t.desc.toLowerCase().includes(q));
    }

    return `
      <div class="notice"><div><strong>Running gcage ${esc(td.running_version?.version || 'unknown')}</strong> · build ${esc(td.running_version?.commit || 'unknown')} / ${esc(td.running_version?.build_id || 'unknown')}
        ${td.gcage_update?.update_available ? `<span class="update-dot" tabindex="0" title="Update available: gcage ${esc(td.gcage_update.latest)}. Run gcage update to update the CLI." aria-label="gcage update available"></span>` : ''}
        <div class="subtle">Checks public release registries only when requested. Results are cached for 15 minutes.</div></div>
        <button class="btn btn-sm" id="check-updates" ${state.busyKeys.has('updates') ? 'disabled' : ''}>${state.busyKeys.has('updates') ? 'Checking…' : 'Check for updates'}</button></div>
      ${td.pending_rebuild_count > 0 ? `
        <div class="notice notice-warn">
          <div><strong>${td.pending_rebuild_count} tool switch${td.pending_rebuild_count > 1 ? 'es' : ''} differ from the running container image.</strong> Secrets &amp; volumes are preserved on rebuild.</div>
          <button class="btn btn-sm btn-warn" data-confirm-life="rebuild">Rebuild Container</button>
        </div>` : ''}

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Image Profiles <span class="badge badge-accent mono">${esc(td.active_profile)}</span></h2>
          <input id="profile-search" type="search" aria-label="Search profiles" placeholder="Search profiles…" value="${esc(state.profileSearch)}" />
          <span class="subtle">Click to preview. Apply only when ready.</span>
        </div>
        <div class="preset-grid">
          ${(td.presets || []).filter(p => (p.label + ' ' + p.summary).toLowerCase().includes(state.profileSearch.toLowerCase())).map((p) => `
            <button class="preset-card ${p.active ? 'active' : ''}" data-preview-profile="${esc(p.id)}" ${state.busyKeys.has(`profile:${p.id}`) ? 'disabled' : ''}>
              <div class="preset-top">
                <span class="preset-name">${esc(p.label)}</span>
                <span class="badge mono">${p.enabled_count} tools</span>
              </div>
              <div class="preset-summary">${esc(p.summary)}</div>
            </button>`).join('')}
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Tool Switchboard <span class="subtle mono">.devcontainer/tools.env</span></h2>
          <div class="row-actions">
            <select id="tool-profile" aria-label="Filter tools by profile"><option value="all">All profiles</option>${(td.presets || []).map(p => `<option value="${esc(p.id)}" ${state.toolProfile === p.id ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select>
            <input type="search" id="tool-search" placeholder="Search tools..." value="${esc(state.toolSearch)}" style="width:180px" />
            <div class="seg">
              ${cats.map((c) => `<button class="seg-btn ${state.toolCategory === c ? 'active' : ''}" data-tool-cat="${c}">${c[0].toUpperCase() + c.slice(1)}</button>`).join('')}
            </div>
          </div>
        </div>
        <div class="row-list">
          ${list.map((t) => `
            <div class="row-item">
              <div class="row-main">
                <div class="row-text">
                  <div class="row-title">${esc(t.label)}
                    <span class="badge mono">${esc(t.version ? 'v' + t.version : (t.installed === false ? 'Not installed' : 'Version unknown'))}</span>
                    ${t.managed_version ? `<span class="badge mono" title="Maintainer-provisioned image version, not the installed version">Image pin ${esc(t.managed_version)}</span><span class="subtle">Maintainer managed${t.installed === false ? ' · Rebuild needed' : ''}</span>` : ''}
                    ${t.update_available ? `<span class="update-dot" tabindex="0" title="Update available: ${esc(t.label)} ${esc(t.upstream.latest)} (installed ${esc(t.version)}). Use gcage upgrade for supported tools. Pinned apps require a reviewed version-pin update before rebuilding." aria-label="${esc(t.label)} update available"></span>` : ''}
                    ${t.upstream?.status === 'checked' && t.upstream?.latest ? `<span class="subtle" title="Latest published release">Latest ${esc(t.upstream.latest)}</span>` : ''}
                    ${t.upstream?.status === 'not supported' ? '<span class="subtle" title="No reviewed upstream release checker is configured for this tool">Update check not supported</span>' : ''}
                    ${t.upstream?.status === 'unavailable' ? '<span class="subtle" title="The release service could not be reached; installed version is unchanged">Check unavailable</span>' : ''}
                    <span class="badge mono">${esc(t.key)}</span>
                    ${t.port ? `<span class="badge mono">:${t.port}</span>` : ''}
                    ${t.drift ? '<span class="badge badge-warn">Rebuild needed</span>' : (t.installed === true ? '<span class="badge badge-good">Installed</span>' : '')}
                  </div>
                  <div class="row-desc">${esc(t.desc)}</div>
                  <details class="row-desc"><summary>In ${(t.profiles || []).length} profiles</summary>${(t.profiles || []).map(id => `<button class="btn btn-sm btn-ghost" data-filter-profile="${esc(id)}">${esc((td.presets || []).find(p => p.id === id)?.label || id)}</button>`).join('')}</details>
                </div>
              </div>
              ${t.update_supported && t.update_available && t.configured && t.installed === true ? `<button class="btn btn-sm" data-update-tool="${esc(t.id)}" data-pinned="${t.update_pinned}">${t.update_pinned ? 'Review update' : 'Update'}</button>` : ''}
              ${t.update_available && t.update_blocked ? `<span class="subtle">${esc(t.update_blocked)}</span>` : ''}
              <button class="switch ${t.configured ? 'on' : ''}" role="switch" aria-checked="${t.configured}" aria-label="Toggle ${esc(t.label)}" data-toggle-tool="${esc(t.id)}" data-next="${!t.configured}" ${state.busyKeys.has(`tool:${t.id}`) ? 'disabled' : ''}></button>
            </div>`).join('')}
        </div>
      </section>
    `;
  }

  function renderNetwork() {
    const nw = state.data.network;
    if (!nw) return renderShimmerCards(2);
    const eg = nw.egress || { mode: 'enforce', services: [], violations_count: 0, recent_violations: [] };
    const vpn = nw.vpn || { connected: false, location: 'Amsterdam', locations: [] };
    const selLoc = state.selectedVpnLoc || vpn.location || 'Amsterdam';

    return `
      <div class="split-2">
        <section class="card">
          <div class="card-head">
            <h2 class="card-title">Egress Policy Guard</h2>
            <div class="seg">
              <button class="seg-btn ${eg.mode === 'enforce' ? 'active-good' : ''}" data-egress-mode="enforce" ${state.busyKeys.has('egress:mode') ? 'disabled' : ''}>Enforce</button>
              <button class="seg-btn ${eg.mode === 'audit' ? 'active-warn' : ''}" data-egress-mode="audit" ${state.busyKeys.has('egress:mode') ? 'disabled' : ''}>Audit</button>
            </div>
          </div>
          <p class="subtle" style="margin:0 0 0.75rem">Policy: <span class="mono">${esc(eg.policy_path || 'shared/egress.yaml')}</span> · ${(eg.services || []).length} service rules · ${eg.violations_count} violation(s)</p>
          <form id="egress-test-form" style="display:flex;gap:0.45rem;flex-wrap:wrap;margin-bottom:0.7rem">
            <input type="text" id="egress-domain" placeholder="domain.example.com" value="${esc(state.egressTestDomain)}" style="flex:1;min-width:160px" required />
            <input type="text" id="egress-proc" placeholder="process" value="${esc(state.egressTestProc)}" style="width:130px" />
            <button type="submit" class="btn btn-primary" ${state.egressTestBusy ? 'disabled' : ''}>${state.egressTestBusy ? '<span class="spinner"></span>' : ''}Test</button>
          </form>
          ${state.egressTestResult ? `<div class="notice ${state.egressTestResult.verdict === 'allowed' ? '' : 'notice-warn'}" style="margin-bottom:0.65rem;padding:0.55rem 0.75rem"><div class="mono" style="font-size:0.78rem;white-space:pre-wrap">${esc(state.egressTestResult.output)}</div></div>` : ''}
          ${(eg.recent_violations || []).length > 0 ? `
            <details style="margin-top:0.5rem">
              <summary class="subtle" style="cursor:pointer">Recent violations (${eg.recent_violations.length})</summary>
              <pre class="prompt-pre" style="margin-top:0.5rem;max-height:170px">${esc(eg.recent_violations.join('\n'))}</pre>
            </details>` : '<div class="subtle">No egress violations recorded.</div>'}
        </section>

        <section class="card">
          <div class="card-head">
            <h2 class="card-title">RiseupVPN Tunnel</h2>
            <span class="badge ${vpn.connected ? 'badge-good' : ''}">${vpn.connected ? `Connected · ${esc(vpn.location)}` : 'Disconnected'}</span>
          </div>
          <div style="display:flex;gap:0.5rem;flex-wrap:wrap;margin-bottom:0.85rem">
            <select id="vpn-loc" style="flex:1;min-width:150px">
              ${(vpn.locations || ['Amsterdam', 'Miami', 'Montreal', 'New York City', 'Paris', 'Seattle']).map((loc) => `<option value="${esc(loc)}" ${loc === selLoc ? 'selected' : ''}>${esc(loc)}</option>`).join('')}
            </select>
            <button class="btn btn-primary" data-vpn-switch ${state.busyKeys.has('vpn:switch') ? 'disabled' : ''}>Switch</button>
            ${vpn.connected
              ? `<button class="btn btn-crit" data-vpn="down" ${state.busyKeys.has('vpn:down') ? 'disabled' : ''}>Down</button>`
              : `<button class="btn btn-good" data-vpn="up" ${state.busyKeys.has('vpn:up') ? 'disabled' : ''}>Up</button>`}
          </div>
          <div class="row-list">
            <div class="row-item">
              <div class="row-text">
                <div class="row-title">Killswitch ${vpn.killswitch
                  ? '<span class="badge badge-warn">Active</span>'
                  : (vpn.killswitch_pref ? '<span class="badge">Re-arms on connect</span>' : '')}</div>
                <div class="row-desc">${vpn.killswitch
                  ? 'Active in kernel — blocking non-tunnel outbound traffic'
                  : (vpn.killswitch_pref
                      ? 'Saved ON — disarmed while disconnected, will re-arm on next connect'
                      : 'Block non-tunnel outbound traffic if VPN drops')}</div>
              </div>
              <button class="switch ${(vpn.killswitch || vpn.killswitch_pref) ? 'on' : ''}" data-vpn="${(vpn.killswitch || vpn.killswitch_pref) ? 'killswitch_off' : 'killswitch_on'}"></button>
            </div>
            <div class="row-item">
              <div class="row-text"><div class="row-title">Autostart on Boot</div><div class="row-desc">Connect RiseupVPN automatically on container start</div></div>
              <button class="switch ${vpn.autostart ? 'on' : ''}" data-vpn="${vpn.autostart ? 'autostart_off' : 'autostart_on'}"></button>
            </div>
          </div>
        </section>
      </div>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Port Bridges <span class="subtle">(Container → Host 127.0.0.1)</span></h2>
          <form id="forward-add-form" style="display:flex;gap:0.4rem;flex-wrap:wrap">
            <input type="number" id="fwd-cport" placeholder="Container port" min="1024" max="65535" value="${esc(state.forwardContainerPort)}" style="width:138px" required />
            <input type="number" id="fwd-hport" placeholder="Host port (opt)" min="1024" max="65535" value="${esc(state.forwardHostPort)}" style="width:138px" />
            <button type="submit" class="btn btn-sm btn-primary" ${state.busyKeys.has('fwd:add') ? 'disabled' : ''}>Forward Port</button>
          </form>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>Service / Relay</th><th>Host Loopback</th><th>Container Port</th><th>Type</th><th>Status</th><th></th></tr></thead>
            <tbody>
              ${(nw.app_ports || []).map((p) => `
                <tr>
                  <td style="font-weight:600">${esc(p.label)}</td>
                  <td class="mono">127.0.0.1:${p.host_port}</td>
                  <td class="mono">:${p.container_port}</td>
                  <td><span class="badge">appPort (native)</span></td>
                  <td><span class="badge ${p.listening ? 'badge-good' : ''}">${p.listening ? 'Listening' : 'Idle'}</span></td>
                  <td></td>
                </tr>`).join('')}
              ${(nw.forwards || []).map((f) => `
                <tr>
                  <td style="font-weight:600">Dynamic Relay</td>
                  <td class="mono">127.0.0.1:${f.host_port}</td>
                  <td class="mono">:${f.container_port}</td>
                  <td><span class="badge badge-info">socat relay</span></td>
                  <td><span class="badge ${f.stale ? 'badge-warn' : 'badge-good'}">${f.stale ? 'Stale' : 'Active'}</span></td>
                  <td style="text-align:right">
                    <button class="btn btn-sm" data-fwd-act="persist" data-cport="${f.container_port}" data-hport="${f.host_port}">Persist</button>
                    <button class="btn btn-sm btn-crit" data-fwd-act="remove" data-cport="${f.container_port}">Remove</button>
                  </td>
                </tr>`).join('')}
            </tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Linked Host Folders <span class="subtle mono">links/registry.json</span></h2>
          <span class="subtle">Changes sync to devcontainer.json and apply on next rebuild</span>
        </div>
        <div class="row-list">
          ${(nw.links || []).map((l) => `
            <div class="row-item">
              <div class="row-main">
                <span class="dot ${l.enabled ? (l.host_exists ? 'dot-good' : 'dot-warn') : ''}"></span>
                <div class="row-text">
                  <div class="row-title mono">${esc(l.container_path)}
                    <span class="badge ${l.ro ? 'badge-info' : 'badge-accent'}">${l.ro ? 'read-only' : 'read-write'}</span>
                    ${!l.host_exists ? '<span class="badge badge-warn">Host path missing</span>' : ''}
                  </div>
                  <div class="row-desc mono">${esc(l.host_path)}</div>
                </div>
              </div>
              <div class="row-actions">
                <button class="btn btn-sm" data-link-name="${esc(l.name)}" data-link-act="${l.ro ? 'rw' : 'ro'}">Switch to ${l.ro ? 'RW' : 'RO'}</button>
                <button class="btn btn-sm ${l.enabled ? '' : 'btn-good'}" data-link-name="${esc(l.name)}" data-link-act="${l.enabled ? 'disable' : 'enable'}">${l.enabled ? 'Disable' : 'Enable'}</button>
              </div>
            </div>`).join('') || '<div class="subtle">No linked folders configured. Add one from terminal via <code class="mono">gcage link add &lt;path&gt;</code>.</div>'}
        </div>
      </section>
    `;
  }

  function cmdRow(label, cmd, stepNum) {
    return `<div class="step-item">
      <div class="step-label"><span class="step-num">${stepNum}</span><span>${esc(label)}</span></div>
      <div class="cmd-box"><code>${esc(cmd)}</code><button class="btn btn-sm" data-copy="${esc(cmd)}">${ICONS.copy} Copy</button></div>
    </div>`;
  }

  function renderWizards() {
    const ov = state.data.overview;
    const sv = state.data.services;
    const sentUp = Boolean(sv?.sentinel?.running);
    const dispUp = Boolean(sv?.display?.running);
    const autoOn = Boolean(ov?.autostart?.enabled);

    return `
      <div class="notice notice-info">
        <div><strong>Zero-Attack-Surface Design:</strong> Interactive shells, GUI Wireshark, OAuth/device logins, host UFW rules, and destructive resets stay out of the web backend. Copy and run these exact terminal commands when needed.</div>
      </div>

      <div class="wizard-grid">
        <section class="wizard-card">
          <div class="card-head" style="margin:0">
            <h2 class="card-title">Traffic Inspection &amp; Wireshark</h2>
            <span class="badge ${sentUp ? 'badge-good' : 'badge-warn'}">${sentUp ? 'Sentinel Active' : 'Sentinel Stopped'}</span>
          </div>
          <p class="subtle" style="margin:0">Inspects live decrypted container HTTPS/HTTP2/gRPC traffic via Glasstap API &amp; L7 PCAP recorder.</p>
          <div class="step-list">
            ${cmdRow('Live decrypted Wireshark GUI (or terminal fallback)', 'gcage inspect', 1)}
            ${cmdRow('Per-endpoint decrypted traffic summary / stats', 'gcage inspect --stats', 2)}
            ${cmdRow('Live decrypted L7 flow stream in terminal', 'gcage inspect --stdout', 3)}
            ${cmdRow('Record decrypted L7 PCAP snapshot (15s)', 'gcage inspect --record 15', 4)}
            ${cmdRow('Stream live Glasstap flows in terminal', 'gcage sentinel stream all', 5)}
          </div>
        </section>

        <section class="wizard-card">
          <div class="card-head" style="margin:0">
            <h2 class="card-title">Desktop &amp; Agent Sign-Ins</h2>
            <span class="badge ${dispUp ? 'badge-good' : 'badge-warn'}">${dispUp ? 'Desktop :99 Up' : 'Desktop Stopped'}</span>
          </div>
          <p class="subtle" style="margin:0">Authenticate desktop IDEs on noVNC or headless CLI agents via device codes.</p>
          <div class="step-list">
            ${cmdRow('OpenWork desktop login / provider setup', 'gcage openwork login', 1)}
            ${cmdRow('Trae IDE personal account sign-in (:99)', 'gcage trae-ide login', 2)}
            ${cmdRow('Headless CLI device-code logins', 'gcage kiro login   # or: gcage cursor login | gcage vibe login', 3)}
            ${cmdRow('Start Kimi Code Web UI (:58628)', 'gcage exec -- kimi web --host 0.0.0.0 --port 58627 --no-open --allowed-host 127.0.0.1:58628 --allowed-host localhost:58628', 4)}
          </div>
        </section>

        <section class="wizard-card">
          <div class="card-head" style="margin:0">
            <h2 class="card-title">Expose Host Web App (UFW)</h2>
            <span class="badge">Host sudo</span>
          </div>
          <p class="subtle" style="margin:0">Safely punch ONE host loopback port through UFW for the container bridge.</p>
          <div class="step-list">
            ${cmdRow('Expose a single host port (e.g. Vite :5173)', 'gcage host-port add 5173', 1)}
            ${cmdRow('Or open the standard dev set (3000, 5173, 8000, 8080...)', 'gcage host-port defaults', 2)}
            ${cmdRow('Close all exposed host ports when done', 'gcage host-port clean', 3)}
          </div>
        </section>

        <section class="wizard-card">
          <div class="card-head" style="margin:0">
            <h2 class="card-title">Shell, Secrets &amp; Host Ops</h2>
            <span class="badge ${autoOn ? 'badge-good' : ''}">${autoOn ? 'Autostart ON' : 'Autostart OFF'}</span>
          </div>
          <p class="subtle" style="margin:0">Interactive container shell, version pinning, secret restore &amp; full teardown.</p>
          <div class="step-list">
            ${cmdRow('Open interactive zsh shell inside container', 'gcage shell', 1)}
            ${cmdRow('Preview / restore backed-up secrets', 'gcage restore-secrets --dry-run', 2)}
            ${cmdRow('Enable login autostart (systemd user unit)', 'gcage autostart install', 3)}
            ${cmdRow('Pin or unpin Claude Code version', 'gcage pin-claude status', 4)}
            ${cmdRow('Full destructive cleanup (container + volumes + image)', 'gcage destroy', 5)}
          </div>
        </section>
      </div>
    `;
  }

  // Blueprint fields: text by default, a live-catalog select for the profile,
  // a textarea only where free prose is genuinely needed.
  function renderField(f, vals) {
    const id = `bp-f-${esc(f.id)}`;
    const value = vals[f.id] ?? f.default;
    if (f.kind === 'select') {
      const options = f.source === 'profiles' ? profileOptions() : [];
      return `<select id="${id}" data-bp-field="${esc(f.id)}">
                <option value="">${esc(f.none || 'auto')}</option>
                ${options.map((o) => `<option value="${esc(o.id)}"${value === o.id ? ' selected' : ''}>${esc(o.label.charAt(0).toUpperCase() + o.label.slice(1))}</option>`).join('')}
              </select>`;
    }
    if (f.kind === 'textarea') {
      return `<textarea rows="${esc(f.rows || 2)}" id="${id}" data-bp-field="${esc(f.id)}" placeholder="${esc(f.placeholder)}">${esc(value)}</textarea>`;
    }
    const cls = f.mono ? ' class="input--mono" spellcheck="false"' : '';
    return `<input type="text" id="${id}"${cls} data-bp-field="${esc(f.id)}" placeholder="${esc(f.placeholder)}" value="${esc(value)}" />`;
  }

  // Fields declare a `group`; groups keep declaration order so each blueprint
  // reads top-down (what it is → where it comes from → how it runs).
  function groupFields(fields) {
    const groups = new Map();
    for (const f of fields) {
      const name = f.group || 'Details';
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(f);
    }
    return [...groups];
  }

  function renderIntegrations() {
    const ig = state.data.integrations;
    const bp = PROMPT_BLUEPRINTS.find((b) => b.id === state.blueprintId) || PROMPT_BLUEPRINTS[0];
    const vals = state.blueprintValues[bp.id] || {};
    const promptText = buildPrompt(bp, vals);

    return `
      <div class="prompt-layout">
        <div class="blueprint-list">
          ${PROMPT_BLUEPRINTS.map((b) => `
            <button class="blueprint-btn ${b.id === bp.id ? 'active' : ''}" data-select-bp="${esc(b.id)}">
              <span class="blueprint-title">${esc(b.title)}</span>
              <span class="blueprint-desc">${esc(b.desc)}</span>
              <span class="mono subtle" style="font-size:0.72rem">${esc(b.skill)}</span>
            </button>`).join('')}
        </div>

        <section class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">${esc(bp.title)}</h2>
              <div class="subtle">Fill optional details below, then copy &amp; paste into Claude Code, OpenWork, or Trae.</div>
            </div>
            <button class="btn btn-primary" id="copy-prompt-btn">${ICONS.copy} Copy Prompt</button>
          </div>
          <div class="form-groups">
            ${groupFields(bp.fields.filter((f) => fieldApplies(f, vals))).map(([name, fields]) => `
              <fieldset class="field-group">
                <legend>${esc(name)}</legend>
                <div class="form-grid">
                  ${fields.map((f) => `
                    <div class="field${f.wide || f.kind === 'textarea' ? ' field--wide' : ''}">
                      <label for="bp-f-${esc(f.id)}">${esc(f.label)}</label>
                      ${renderField(f, vals)}
                    </div>`).join('')}
                </div>
              </fieldset>`).join('')}
            <fieldset class="field-group">
              <legend>Notes</legend>
              <div class="field field--wide">
                <label for="bp-f-task">Additional info (optional)</label>
                <textarea rows="2" id="bp-f-task" data-bp-field="task" placeholder="Edge cases, constraints, target version…">${esc(vals.task ?? '')}</textarea>
              </div>
            </fieldset>
          </div>
          <pre class="prompt-pre" id="prompt-preview">${esc(promptText)}</pre>
        </section>
      </div>

      <section class="card">
        <div class="card-head">
          <h2 class="card-title">Repository Skills Synced to Agents</h2>
          <button class="btn btn-sm" data-life="sync_skills" ${state.busyKeys.has('life:sync_skills') ? 'disabled' : ''}>Sync Skills Now</button>
        </div>
        <div class="launch-grid">
          ${(ig?.skills || []).map((s) => `
            <div class="launch-tile">
              <div class="launch-info">
                <div class="launch-title">${esc(s.name)}</div>
                <div class="launch-sub">${esc(s.path)}</div>
              </div>
              <button class="btn btn-sm" data-copy="Read ${esc(s.path)} and apply it to my next request.">${ICONS.copy} Ref</button>
            </div>`).join('') || '<div class="shimmer-line" style="height:56px"></div>'}
        </div>
      </section>
    `;
  }

  // ---- Persistent Chrome (Sidebar, Topbar, Drawer, Modals) ----
  function toggleSidebar() {
    state.sidebarCollapsed = !state.sidebarCollapsed;
    localStorage.setItem('gcage_sidebar_collapsed', state.sidebarCollapsed ? '1' : '0');
    renderSidebar();
    document.getElementById('sidebar-collapse-btn')?.focus();
  }

  function renderSidebar() {
    const sb = document.getElementById('sidebar');
    if (!sb) return;
    const ov = state.data.overview;
    const c = ov?.container || {};
    const running = Boolean(c.running);
    const driftCount = (ov?.drift_tools || []).length;
    const runningJobs = state.jobs.filter((j) => j.status === 'running').length;
    const sec = ov?.security || {};

    let lastSection = '';
    const navHtml = NAV_ITEMS.map((item) => {
      const secHdr = item.section !== lastSection ? `<div class="sb-section-label">${esc(item.section)}</div>` : '';
      lastSection = item.section;
      let badge = '';
      if (item.id === 'tools' && driftCount > 0) badge = `<span class="nav-badge warn">${driftCount}</span>`;
      else if (item.id === 'services' && ov) badge = `<span class="nav-badge">${ov.running_services_count}</span>`;
      return `${secHdr}<button class="nav-item ${state.view === item.id ? 'active' : ''}" data-nav="${item.id}" title="${esc(item.label)}" aria-label="${esc(item.label)}">
        <span class="nav-left">${ICONS[item.id]}<span>${esc(item.label)}</span></span>
        ${badge}
      </button>`;
    }).join('');

    document.getElementById('app').classList.toggle('sb-collapsed', state.sidebarCollapsed);
    sb.className = `sidebar${state.mobileNavOpen ? ' open' : ''}`;
    const brandName = ov?.brand?.name || 'Glasscage';
    if (ov?.brand?.name) document.title = `${ov.brand.name} Control Panel`;
    sb.innerHTML = `
      <div class="sb-head">
        <button class="btn btn-sm sidebar-collapse" id="sidebar-collapse-btn" aria-expanded="${!state.sidebarCollapsed}" aria-controls="sidebar" title="${state.sidebarCollapsed ? 'Expand' : 'Collapse'} navigation ([)">${state.sidebarCollapsed ? '»' : '«'}<span class="collapse-label"> Collapse navigation</span></button>
        <div class="brand">
          <span class="brand-mark"><svg class="brand-logo" viewBox="0 0 64 64" width="22" height="22" aria-hidden="true" focusable="false"><path d="M48 14.5 A22 22 0 1 0 48 49.5" fill="none" stroke="currentColor" stroke-width="6.5" stroke-linecap="round" /><path class="brand-logo-gate" d="M54 20 V44 M32 32 H54" fill="none" stroke-width="6.5" stroke-linecap="round" /><circle class="brand-logo-dot" cx="32" cy="32" r="5.5" /></svg></span>
          <div class="brand-text">
            <span class="brand-title">${esc(brandName)}</span>
            <span class="brand-sub">${esc(ov?.workspace_name || 'sandbox')}</span>
            <span class="brand-sub" title="${esc(ov?.running_version?.source || '')}">gcage ${esc(ov?.running_version?.version || 'unknown')} · ${esc(ov?.running_version?.commit || 'unknown')} / ${esc(ov?.running_version?.build_id || 'unknown')}</span>
          </div>
        </div>
        <div class="sb-container-pill">
          <span class="sb-container-left">
            <span class="dot ${running ? 'dot-good' : 'dot-warn'}"></span>
            <span class="sb-container-name">${esc(c.name || (running ? 'running' : 'stopped'))}</span>
          </span>
          <span class="mono subtle">${esc(c.short_id ? c.short_id.slice(0, 7) : '—')}</span>
        </div>
      </div>
      <nav class="sb-nav" aria-label="Primary">${navHtml}</nav>
      <div class="sb-foot">
        <button class="btn btn-sm" id="toggle-drawer-btn" title="Activity Log" aria-label="Activity Log" style="width:100%;justify-content:space-between">
          <span style="display:inline-flex;align-items:center;gap:0.45rem">${runningJobs ? '<span class="spinner"></span>' : ICONS.activity} Activity Log</span>
          <span class="nav-badge">${state.jobs.length}</span>
        </button>
        <button class="sec-chip" id="open-sec-modal" title="Security details" aria-label="Security details">
          <span style="display:inline-flex;align-items:center;gap:0.4rem">${ICONS.lock} ${sec.tls_enabled ? 'Local access · Encrypted' : 'Local access only'}</span>
          <span class="mono">127.0.0.1</span>
        </button>
      </div>
    `;
  }

  function renderLiveDot() {
    const el = document.getElementById('live-ind');
    if (!el) return;
    el.innerHTML = `<span class="dot ${state.sseConnected ? 'dot-good' : 'dot-warn'}" style="width:6px;height:6px;box-shadow:none"></span>${state.sseConnected ? 'Live' : 'Reconnecting'}`;
  }

  function renderTopbar() {
    const tb = document.getElementById('topbar');
    if (!tb) return;
    const cur = NAV_ITEMS.find((n) => n.id === state.view) || NAV_ITEMS[0];
    tb.innerHTML = `
      <div class="topbar-left">
        <button class="btn btn-icon mobile-menu-btn" id="mobile-menu-btn" aria-label="Toggle menu">${ICONS.menu}</button>
        <div class="view-heading">
          <h1 class="view-title">${esc(cur.label)}</h1>
          <div class="view-sub">${esc(cur.sub)}</div>
        </div>
      </div>
      <div class="topbar-right">
        <span class="live-indicator" id="live-ind"></span>
        <button class="btn btn-sm" id="refresh-btn" title="Refresh (r)">${ICONS.refresh} Refresh</button>
        <div class="scale-group" role="group" aria-label="Text size">
          ${['s', 'm', 'l', 'xl'].map((sc) => `<button class="scale-btn ${state.scale === sc ? 'active' : ''}" data-scale="${sc}">${sc.toUpperCase()}</button>`).join('')}
        </div>
        <button class="btn btn-icon" id="shortcuts-btn" title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">?</button>
        <button class="btn btn-icon" id="theme-btn" title="Toggle theme">${state.theme === 'dark' ? ICONS.sun : ICONS.moon}</button>
      </div>
    `;
    renderLiveDot();
  }

  function renderDrawer() {
    const dr = document.getElementById('drawer');
    if (!dr) return;
    if (!state.drawerOpen) {
      dr.className = 'drawer hidden';
      return;
    }
    dr.className = 'drawer';
    const active = state.jobs.find((j) => j.id === state.activeJobId) || state.jobs[0] || null;
    const logs = active ? (state.jobLogs[active.id] || []) : [];
    dr.innerHTML = `
      <div class="drawer-head">
        <strong style="font-size:0.88rem;display:flex;align-items:center;gap:0.45rem">${ICONS.activity} Background Jobs &amp; Live Logs</strong>
        <button class="btn btn-sm btn-ghost" id="close-drawer-btn">Close</button>
      </div>
      <div class="drawer-body">
        <div class="job-list">
          ${state.jobs.map((j) => {
            const isSucceeded = j.status === 'succeeded';
            const isRunning = j.status === 'running';
            const isFailed = j.status === 'failed';
            const dotClass = isSucceeded ? 'dot-good' : (isFailed ? 'dot-crit' : '');
            return `
            <button class="job-item ${active && j.id === active.id ? 'active' : ''}" data-select-job="${esc(j.id)}">
              <span style="font-size:0.8rem;font-weight:600;display:flex;align-items:center;gap:0.35rem">
                ${isRunning ? '<span class="spinner"></span>' : `<span class="dot ${dotClass}" style="width:7px;height:7px;box-shadow:none"></span>`}
                <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(j.label)}</span>
              </span>
              <span class="mono subtle" style="font-size:0.7rem">${esc(j.status)}${j.exit_code !== null && j.exit_code !== undefined ? ` · exit ${j.exit_code}` : ''}</span>
            </button>`;
          }).join('') || '<div class="subtle" style="padding:0.6rem">No jobs run in this session yet.</div>'}
        </div>
        <div class="job-log-pane" id="job-log-pane">${esc(logs.join('\n') || (active ? 'Waiting for output...' : 'Select a job to inspect live output.'))}</div>
      </div>
    `;
    const lp = document.getElementById('job-log-pane');
    if (lp) {
      requestAnimationFrame(() => {
        lp.scrollTop = lp.scrollHeight;
      });
    }
  }

  function appendDrawerLogLine(line) {
    const lp = document.getElementById('job-log-pane');
    if (!lp) return;
    const isAtBottom = lp.scrollHeight - lp.scrollTop - lp.clientHeight < 25;
    if (lp.textContent === 'Waiting for output...') lp.textContent = '';
    lp.textContent += (lp.textContent ? '\n' : '') + line;
    if (isAtBottom) {
      lp.scrollTop = lp.scrollHeight;
    }
  }

  function renderModal() {
    const mb = document.getElementById('modal-backdrop');
    if (!mb) return;
    if (!state.modal) {
      mb.className = 'modal-backdrop hidden';
      mb.innerHTML = '';
      return;
    }
    mb.className = 'modal-backdrop';
    if (state.modal.kind === 'confirm') {
      const isRebuild = state.modal.action === 'rebuild';
      mb.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
        <h3 class="modal-title">${isRebuild ? 'Rebuild Devcontainer?' : 'Stop Devcontainer?'}</h3>
        <p class="muted" style="margin:0;font-size:0.88rem">${isRebuild
          ? 'Builds the image while current services keep running, then snapshots named volumes and switches containers. Failed startup rolls back. A brief cutover interruption is expected; bind-mounted files are not rewound. Progress streams in the Activity Drawer.'
          : 'This stops the running sandbox container cleanly (named volumes and secrets stay intact).'}</p>
        <div class="modal-actions">
          <button class="btn" id="modal-cancel">Cancel</button>
          <button class="btn ${isRebuild ? 'btn-warn' : 'btn-crit'}" id="modal-confirm">${isRebuild ? 'Confirm Rebuild' : 'Confirm Stop'}</button>
        </div>
      </div>`;
    } else if (state.modal.kind === 'profile') {
      const p = (state.data.tools?.presets || []).find(p => p.id === state.modal.profile);
      if (!p) return;
      const label = id => state.data.tools.tools.find(t => t.id === id)?.label || id;
      mb.innerHTML = `<div class="modal" role="dialog" aria-modal="true"><h3 class="modal-title">Preview ${esc(p.label)}</h3><p>${esc(p.summary)}</p><p>Viewing does not change your configuration. Apply changes tool switches; rebuild to install them. Local overrides remain in effect.</p><details open><summary>Included (${p.tools.length})</summary><p>${p.tools.map(id => esc(label(id))).join(' · ')}</p></details><details><summary>Excluded (${p.excluded_tools.length})</summary><p>${p.excluded_tools.map(id => esc(label(id))).join(' · ')}</p></details><div class="modal-actions"><button class="btn" id="modal-cancel">Close</button><button class="btn btn-primary" data-apply-profile="${esc(p.id)}">Apply ${esc(p.label)}</button></div></div>`;
    } else if (state.modal.kind === 'update') {
      mb.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
        <h3 class="modal-title">${state.modal.pinned ? 'Review newer release' : 'Update tool'}: ${esc(state.modal.tool)}</h3>
        <p>${state.modal.pinned ? 'This app uses a reviewed version pin. Updating requires a reviewed pin/checksum change, followed by a rebuild. Reinstalling the current pin would not install the newer upstream release.' : 'Run this tool’s supported update command. The tool may restart and active work may be interrupted.'}</p>
        <p>Progress appears in the Activity Log. This updates the live container; rebuilds use the configured image versions. No automatic rollback is provided for in-place updates.</p>
        <div class="modal-actions"><button class="btn" id="modal-cancel">Cancel</button>${state.modal.pinned ? '' : '<button class="btn btn-primary" id="modal-update-confirm">Update</button>'}</div></div>`;
    } else if (state.modal.kind === 'security') {
      const sec = state.data.overview?.security || {};
      mb.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
        <h3 class="modal-title" style="display:flex;align-items:center;gap:0.5rem">${ICONS.lock} How this panel is protected</h3>
        <p>This panel is available only on this computer. Your session is checked before you can change settings.</p>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">Who can connect</span><span class="kv-v">This computer only (${esc(sec.bind_address || '127.0.0.1')})</span></div>
          <div class="kv-row"><span class="kv-k">Connection</span><span class="kv-v">${sec.tls_enabled ? 'Encrypted (HTTPS)' : 'Local HTTP — not encrypted'}</span></div>
          <div class="kv-row"><span class="kv-k">Sign-in protection</span><span class="kv-v">Private session tokens; browser scripts cannot read the session cookie</span></div>
          <div class="kv-row"><span class="kv-k">Unwanted changes</span><span class="kv-v">Requests from other websites are rejected</span></div>
          <div class="kv-row"><span class="kv-k">External page resources</span><span class="kv-v">None — the interface uses local files</span></div>
          <div class="kv-row"><span class="kv-k">Commands the panel can run</span><span class="kv-v">Only approved actions, not arbitrary shell commands</span></div>
        </div>
        <details><summary>Technical details</summary><div class="kv-list">
          <div class="kv-row"><span class="kv-k">Transport</span><span class="kv-v">${esc(sec.transport || 'Loopback HTTP')}</span></div>
          <div class="kv-row"><span class="kv-k">Session tokens</span><span class="kv-v">${esc(sec.session_crypto || '256-bit random tokens + HMAC-SHA3-256')}</span></div>
          <div class="kv-row"><span class="kv-k">Request protection</span><span class="kv-v">${esc(sec.csrf_crypto || 'Same-origin checks and CSRF tokens')}</span></div>
          <div class="kv-row"><span class="kv-k">Cookie settings</span><span class="kv-v">${esc(sec.cookie_flags || 'HttpOnly; SameSite=Strict')}</span></div>
          <div class="kv-row"><span class="kv-k">Supported key exchange</span><span class="kv-v">${esc(sec.pq_preferred_kem || 'Unavailable')}</span></div>
        </div></details>
        ${!sec.tls_enabled && sec.pq_kem_available ? `<div class="cmd-box"><code>${esc(state.data.overview?.brand?.cli || 'gcage')} panel --tls</code><button class="btn btn-sm" data-copy="${esc(state.data.overview?.brand?.cli || 'gcage')} panel --tls">${ICONS.copy} Copy HTTPS command</button></div>` : ''}
        <div class="modal-actions"><button class="btn btn-primary" id="modal-cancel">Done</button></div>
      </div>`;
    } else if (state.modal.kind === 'shortcuts') {
      const navRows = NAV_ITEMS.map((n) => `<div class="kv-row"><span class="kv-k"><kbd class="kbd">${esc(n.key)}</kbd></span><span class="kv-v">${esc(n.label)}</span></div>`).join('');
      mb.innerHTML = `<div class="modal" role="dialog" aria-modal="true" aria-labelledby="shortcuts-modal-title">
        <h3 class="modal-title" id="shortcuts-modal-title">Keyboard Shortcuts</h3>
        <p>Press <kbd class="kbd">?</kbd> anywhere outside a text field to toggle this cheatsheet.</p>
        <div class="kv-list">
          ${navRows}
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">r</kbd></span><span class="kv-v">Refresh current view</span></div>
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">j</kbd></span><span class="kv-v">Toggle Activity Log drawer</span></div>
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">d</kbd></span><span class="kv-v">Run Doctor diagnostics</span></div>
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">[</kbd></span><span class="kv-v">Collapse or expand sidebar</span></div>
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">?</kbd></span><span class="kv-v">Toggle keyboard shortcuts modal</span></div>
          <div class="kv-row"><span class="kv-k"><kbd class="kbd">Esc</kbd></span><span class="kv-v">Close open modal or drawer</span></div>
        </div>
        <div class="modal-actions"><button class="btn btn-primary" id="modal-cancel">Close</button></div>
      </div>`;
    }
  }

  function renderToasts() {
    const ts = document.getElementById('toast-stack');
    if (!ts) return;
    ts.innerHTML = state.toasts.map((t) => `<div class="toast toast-${esc(t.kind)}">${esc(t.msg)}</div>`).join('');
  }

  function renderContent() {
    const el = document.getElementById('content');
    if (!el) return;
    const activeEl = document.activeElement;
    const focusId = activeEl && activeEl.id ? activeEl.id : null;
    const selStart = activeEl && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;

    const map = {
      overview: renderOverview,
      services: renderServices,
      vitals: renderVitals,
      tools: renderTools,
      network: renderNetwork,
      wizards: renderWizards,
      integrations: renderIntegrations,
    };
    el.innerHTML = (map[state.view] || renderOverview)();

    if (focusId) {
      const restored = document.getElementById(focusId);
      if (restored && typeof restored.focus === 'function') {
        restored.focus({ preventScroll: true });
        if (selStart !== null && typeof restored.setSelectionRange === 'function') {
          try { restored.setSelectionRange(selStart, selStart); } catch { /* ignore */ }
        }
      }
    }
  }

  function render() {
    renderSidebar();
    renderTopbar();
    renderContent();
    renderDrawer();
    renderModal();
  }

  function setView(view) {
    if (!NAV_ITEMS.some((n) => n.id === view)) return;
    state.view = view;
    state.mobileNavOpen = false;
    if (location.hash !== `#${view}`) history.replaceState(null, '', `#${view}`);
    render();
    loadViewData(view);
  }

  // ---- Mount Shell & Global Event Delegation ----
  function mount() {
    const root = document.getElementById('app');
    root.innerHTML = `
      <aside id="sidebar" class="sidebar" aria-label="Navigation"></aside>
      <main class="workspace">
        <header id="topbar" class="topbar"></header>
        <div id="content" class="content"></div>
      </main>
      <div id="drawer" class="drawer hidden"></div>
      <div id="modal-backdrop" class="modal-backdrop hidden"></div>
      <div id="toast-stack" class="toast-stack" aria-live="polite"></div>
    `;

    root.addEventListener('click', (ev) => {
      if (ev.target && ev.target.id === 'modal-backdrop' && state.modal) {
        state.modal = null;
        renderModal();
        return;
      }
      const target = ev.target.closest('button, a');
      if (!target) return;

      if (target.dataset.updateTool) { state.modal = { kind: 'update', tool: target.dataset.updateTool, pinned: target.dataset.pinned === 'true' }; renderModal(); return; }
      if (target.id === 'modal-update-confirm' && state.modal?.kind === 'update') {
        const tool = state.modal.tool; state.modal = null; renderModal();
        runBusy(`update:${tool}`, async () => {
          const res = await apiPost('/api/tools/update', { tool, confirm: true });
          if (res.job) { mergeJobs([res.job]); state.activeJobId = res.job.id; state.jobLogs[res.job.id] = []; state.drawerOpen = true; renderDrawer(); }
        }); return;
      }
      if (target.id === 'sidebar-collapse-btn') { toggleSidebar(); return; }
      if (target.dataset.nav) { setView(target.dataset.nav); return; }
      if (target.id === 'mobile-menu-btn') { state.mobileNavOpen = !state.mobileNavOpen; renderSidebar(); return; }
      if (target.id === 'theme-btn') {
        state.theme = state.theme === 'dark' ? 'light' : 'dark';
        localStorage.setItem('devc_cp_theme', state.theme);
        document.documentElement.setAttribute('data-theme', state.theme);
        renderTopbar();
        return;
      }
      if (target.dataset.scale) {
        state.scale = target.dataset.scale;
        localStorage.setItem('devc_cp_scale', state.scale);
        document.documentElement.setAttribute('data-scale', state.scale);
        renderTopbar();
        return;
      }
      if (target.id === 'refresh-btn') {
        apiPost('/api/refresh', {}).finally(() => loadViewData(state.view, { force: true }));
        toast('Refreshing live state...', 'info');
        return;
      }
      if (target.id === 'toggle-drawer-btn') {
        state.drawerOpen = !state.drawerOpen;
        if (state.drawerOpen && state.activeJobId && !state.jobLogs[state.activeJobId]) openJob(state.activeJobId);
        else renderDrawer();
        return;
      }
      if (target.id === 'close-drawer-btn') { state.drawerOpen = false; renderDrawer(); return; }
      if (target.dataset.selectJob) { openJob(target.dataset.selectJob); return; }
      if (target.id === 'open-sec-modal') { state.modal = { kind: 'security' }; renderModal(); return; }
      if (target.id === 'shortcuts-btn') {
        state.modal = state.modal?.kind === 'shortcuts' ? null : { kind: 'shortcuts' };
        renderModal();
        return;
      }
      if (target.id === 'modal-cancel') { state.modal = null; renderModal(); return; }
      if (target.id === 'modal-confirm' && state.modal?.kind === 'confirm') {
        const act = state.modal.action;
        state.modal = null;
        renderModal();
        triggerLifecycle(act, true);
        return;
      }
      if (target.dataset.confirmLife) {
        state.modal = { kind: 'confirm', action: target.dataset.confirmLife };
        renderModal();
        return;
      }
      if (target.dataset.life) { triggerLifecycle(target.dataset.life, false); return; }
      if (target.hasAttribute('data-open-sec-router')) { openSecRouterWithToken(); return; }
      if (target.dataset.secTool && target.dataset.secAct) {
        triggerSecurityTool(target.dataset.secTool, target.dataset.secAct, target.dataset.secConfirm === 'true');
        return;
      }
      if (target.hasAttribute('data-open-sentinel')) { openSentinelWithToken(); return; }
      if (target.dataset.openUrl) {
        if (target.dataset.openUrl === 'desktop') openDesktopWithToken();
        else openSentinelWithToken();
        return;
      }
      if (target.dataset.svc && target.dataset.act) { triggerService(target.dataset.svc, target.dataset.act); return; }
      if (target.dataset.vpn) { triggerVpn(target.dataset.vpn); return; }
      if (target.hasAttribute('data-vpn-switch')) {
        const sel = document.getElementById('vpn-loc');
        const loc = sel ? sel.value : state.selectedVpnLoc;
        state.selectedVpnLoc = loc;
        triggerVpn('switch', loc);
        return;
      }
      if (target.dataset.egressMode) {
        const mode = target.dataset.egressMode;
        runBusy('egress:mode', async () => {
          await apiPost('/api/egress/mode', { mode });
          toast(`Egress policy switched to ${mode.toUpperCase()}`, 'good');
          await loadSlice('network', { silent: true });
          await loadSlice('overview', { silent: true });
        });
        return;
      }
      if (target.id === 'check-updates') {
        runBusy('updates', async () => {
          state.data.tools = await apiGet('/api/tools/updates');
          renderContent();
          toast('Update check finished. Hover over a green dot for the available version.', 'good');
        });
        return;
      }
      if (target.dataset.previewProfile) { state.modal = { kind: 'profile', profile: target.dataset.previewProfile }; renderModal(); return; }
      if (target.dataset.filterProfile) { state.toolProfile = target.dataset.filterProfile; renderContent(); return; }
      if (target.dataset.applyProfile) {
        const preset = target.dataset.applyProfile;
        runBusy(`profile:${preset}`, async () => {
          await apiPost('/api/profile/apply', { preset, confirm: true });
          state.modal = null; renderModal();
          toast(`Applied '${preset}' profile to tools.env`, 'good');
          await loadSlice('tools', { silent: true });
          await loadSlice('overview', { silent: true });
        });
        return;
      }
      if (target.dataset.toggleTool) {
        const tool = target.dataset.toggleTool;
        const enabled = target.dataset.next === 'true';
        runBusy(`tool:${tool}`, async () => {
          await apiPost('/api/tools/set', { tool, enabled });
          toast(`${tool} ${enabled ? 'enabled' : 'disabled'} in tools.env`, 'good');
          await loadSlice('tools', { silent: true });
          await loadSlice('overview', { silent: true });
        });
        return;
      }
      if (target.dataset.toolCat) { state.toolCategory = target.dataset.toolCat; renderContent(); return; }
      if (target.dataset.procSort) { state.procSort = target.dataset.procSort; renderContent(); return; }
      if (target.hasAttribute('data-toggle-pause')) { state.vitalsPaused = !state.vitalsPaused; renderContent(); return; }
      if (target.dataset.linkName && target.dataset.linkAct) {
        const name = target.dataset.linkName;
        const action = target.dataset.linkAct;
        runBusy(`link:${name}`, async () => {
          await apiPost('/api/links/update', { name, action });
          toast(`Link '${name}' updated (${action})`, 'good');
          await loadSlice('network', { silent: true });
        });
        return;
      }
      if (target.dataset.fwdAct) {
        const action = target.dataset.fwdAct;
        const cp = Number(target.dataset.cport);
        const hp = target.dataset.hport ? Number(target.dataset.hport) : undefined;
        runBusy(`fwd:${action}:${cp}`, async () => {
          await apiPost('/api/forward/control', { action, container_port: cp, host_port: hp });
          toast(`Port forward ${action} :${cp}`, 'good');
          await loadSlice('network', { silent: true });
        });
        return;
      }
      if (target.dataset.copy) { copyText(target.dataset.copy, target); return; }
      if (target.dataset.selectBp) { state.blueprintId = target.dataset.selectBp; renderContent(); return; }
      if (target.id === 'copy-prompt-btn') {
        const pre = document.getElementById('prompt-preview');
        if (pre) copyText(pre.textContent, target);
        return;
      }
    });

    root.addEventListener('input', (ev) => {
      const el = ev.target;
      if (el.id === 'proc-filter') { state.procFilter = el.value; renderContent(); }
      else if (el.id === 'profile-search') { state.profileSearch = el.value; renderContent(); }
      else if (el.id === 'tool-profile') { state.toolProfile = el.value; renderContent(); }
      else if (el.id === 'tool-search') { state.toolSearch = el.value; renderContent(); }
      else if (el.id === 'egress-domain') { state.egressTestDomain = el.value; }
      else if (el.id === 'egress-proc') { state.egressTestProc = el.value; }
      else if (el.id === 'fwd-cport') { state.forwardContainerPort = el.value; }
      else if (el.id === 'fwd-hport') { state.forwardHostPort = el.value; }
      else if (el.dataset && el.dataset.bpField) syncBlueprintField(el);
    });

    root.addEventListener('change', (ev) => {
      if (ev.target.id === 'vpn-loc') state.selectedVpnLoc = ev.target.value;
      else if (ev.target.dataset && ev.target.dataset.bpField) syncBlueprintField(ev.target);
    });

    root.addEventListener('submit', (ev) => {
      if (ev.target.id === 'egress-test-form') {
        ev.preventDefault();
        const domain = state.egressTestDomain.trim();
        const process = state.egressTestProc.trim() || 'claude';
        if (!domain) return;
        state.egressTestBusy = true;
        renderContent();
        apiPost('/api/egress/test', { domain, process })
          .then((res) => { state.egressTestResult = res; })
          .catch((err) => { toast(err.message, 'crit'); })
          .finally(() => { state.egressTestBusy = false; renderContent(); });
      } else if (ev.target.id === 'forward-add-form') {
        ev.preventDefault();
        const cp = Number(state.forwardContainerPort);
        const hp = state.forwardHostPort ? Number(state.forwardHostPort) : undefined;
        if (!cp) return;
        runBusy('fwd:add', async () => {
          await apiPost('/api/forward/control', { action: 'add', container_port: cp, host_port: hp });
          state.forwardContainerPort = '';
          state.forwardHostPort = '';
          toast(`Forwarded container :${cp} to host loopback`, 'good');
          await loadSlice('network', { silent: true });
        });
      }
    });

    // Keyboard shortcuts for fast navigation
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        if (state.modal) { state.modal = null; renderModal(); }
        else if (state.drawerOpen) { state.drawerOpen = false; renderDrawer(); }
        return;
      }
      if (ev.target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(ev.target.tagName) || ev.target.isContentEditable)) return;
      if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
      if (ev.key === '?') {
        ev.preventDefault();
        state.modal = state.modal?.kind === 'shortcuts' ? null : { kind: 'shortcuts' };
        renderModal();
        return;
      }
      if (ev.key === '[') { ev.preventDefault(); toggleSidebar(); return; }
      const byKey = NAV_ITEMS.find((n) => n.key === ev.key);
      if (byKey) { setView(byKey.id); return; }
      if (ev.key === 'r') { loadViewData(state.view, { force: true }); return; }
      if (ev.key === 'j') { state.drawerOpen = !state.drawerOpen; renderDrawer(); return; }
      if (ev.key === 'd') { triggerLifecycle('doctor', false); return; }
    });

    render();
    connectSSE();
    loadViewData(state.view, { force: true });

    // Gentle live vitals polling while visible
    setInterval(() => {
      if (document.hidden || state.vitalsPaused) return;
      if (state.view === 'vitals' || state.view === 'overview') {
        loadSlice('vitals', { silent: true });
      }
    }, 5000);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
