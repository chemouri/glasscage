/*
 * Floating minimal control pill for noVNC (inspired by GrokBot Computer's
 * "You're in control | Stop" bar).
 *
 * Provides one-click live controls without opening the noVNC sidebar:
 *   - Connection indicator + live desktop resolution readout
 *   - "In control" / "View only" live toggle (safe observation while an AI
 *     agent drives the desktop via CDP or xdotool)
 *   - "Dynamic" (1:1 XRandR remote resize via TigerVNC) vs "Fit" (scale) toggle
 *   - "Take control" for extra windows: the gateway allows exactly one resize
 *     owner, so a second window starts as a viewer and can claim control
 *   - Collapse / expand handle so it never blocks work
 *
 * Loaded as an ES module from /usr/share/novnc/vnc.html right after app/ui.js.
 */
import UI from './ui.js';

(() => {
  'use strict';

  const STORAGE_COLLAPSED = 'devc_vd_overlay_collapsed';
  const SID = new URLSearchParams(window.location.search).get('vd_sid') || '';
  let hookedRfb = null;
  let lastSize = '';
  let role = 'controller';   // viewer | controller, authoritative value is the gateway's
  let canControl = true;     // false when opened via a strictly `--view-only` link
  let csrf = '';
  let lastAppliedRole = null;

  const style = document.createElement('style');
  style.textContent = `
    #devc_vd_pill {
      position: fixed;
      bottom: 42px;
      left: 50%;
      transform: translateX(-50%);
      z-index: 9000;
      display: flex;
      align-items: center;
      gap: 6px;
      padding: 4px 8px;
      border-radius: 999px;
      background: rgba(15, 19, 28, 0.84);
      border: 1px solid rgba(148, 163, 184, 0.22);
      box-shadow: 0 6px 24px rgba(0, 0, 0, 0.45);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      color: #e2e8f0;
      font: 500 12px/1 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      opacity: 0.42;
      transition: opacity 0.18s ease, transform 0.18s ease;
      user-select: none;
    }
    #devc_vd_pill:hover,
    #devc_vd_pill:focus-within {
      opacity: 0.98;
    }
    #devc_vd_pill.collapsed {
      bottom: 4px;
      padding: 3px 10px;
      opacity: 0.30;
    }
    #devc_vd_pill.collapsed:hover {
      opacity: 0.92;
    }
    #devc_vd_pill.collapsed .devc-vd-full {
      display: none;
    }
    #devc_vd_pill:not(.collapsed) .devc-vd-mini {
      display: none;
    }
    #devc_vd_pill .devc-vd-dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: #64748b;
      flex-shrink: 0;
    }
    #devc_vd_pill .devc-vd-dot.ok { background: #22c55e; }
    #devc_vd_pill .devc-vd-dot.viewonly { background: #f59e0b; }
    #devc_vd_pill .devc-vd-dot.off { background: #ef4444; }
    #devc_vd_pill .devc-vd-res {
      color: #94a3b8;
      font-variant-numeric: tabular-nums;
      padding: 0 4px;
    }
    #devc_vd_pill button {
      appearance: none;
      border: 1px solid rgba(148, 163, 184, 0.22);
      background: rgba(30, 41, 59, 0.72);
      color: #e2e8f0;
      font: inherit;
      padding: 4px 9px;
      border-radius: 999px;
      cursor: pointer;
      white-space: nowrap;
      transition: background 0.14s ease, border-color 0.14s ease;
    }
    #devc_vd_pill button:hover {
      background: rgba(51, 65, 85, 0.9);
      border-color: rgba(148, 163, 184, 0.45);
    }
    #devc_vd_pill button.active {
      background: rgba(37, 99, 235, 0.35);
      border-color: rgba(96, 165, 250, 0.55);
      color: #eff6ff;
    }
    #devc_vd_pill button.viewonly {
      background: rgba(217, 119, 6, 0.32);
      border-color: rgba(251, 191, 36, 0.55);
      color: #fef3c7;
    }
    #devc_vd_pill .devc-vd-icon-btn {
      padding: 4px 7px;
      border-color: transparent;
      background: transparent;
      color: #94a3b8;
    }
    #devc_vd_pill .devc-vd-icon-btn:hover {
      color: #f8fafc;
      background: rgba(51, 65, 85, 0.65);
    }
    @media (prefers-reduced-motion: reduce) {
      #devc_vd_pill, #devc_vd_pill button { transition: none; }
    }
  `;

  const pill = document.createElement('div');
  pill.id = 'devc_vd_pill';
  pill.setAttribute('role', 'toolbar');
  pill.setAttribute('aria-label', 'Virtual desktop controls');
  pill.innerHTML = `
    <span class="devc-vd-dot" id="devc_vd_dot"></span>
    <span class="devc-vd-full devc-vd-res" id="devc_vd_res">Connecting...</span>
    <button type="button" class="devc-vd-full" id="devc_vd_ctrl" title="Toggle interactive control vs view-only observation">In control</button>
    <button type="button" class="devc-vd-full" id="devc_vd_take" title="This window is view-only; click to take over input and resize" style="display:none">Take control</button>
    <button type="button" class="devc-vd-full" id="devc_vd_resize" title="Toggle dynamic 1:1 remote resize vs scaled viewport">Dynamic</button>
    <button type="button" class="devc-vd-full devc-vd-icon-btn" id="devc_vd_hide" title="Minimize control bar" aria-label="Minimize control bar">&times;</button>
    <button type="button" class="devc-vd-mini devc-vd-icon-btn" id="devc_vd_show" title="Show virtual desktop controls" aria-label="Show virtual desktop controls">Desktop</button>
  `;

  function mount() {
    if (!document.head || !document.body) return;
    if (!style.isConnected) document.head.appendChild(style);
    if (!pill.isConnected) document.body.appendChild(pill);
    try {
      if (window.localStorage.getItem(STORAGE_COLLAPSED) === '1') {
        pill.classList.add('collapsed');
      }
    } catch (_) {}
  }
  if (document.body) {
    mount();
  } else {
    window.addEventListener('DOMContentLoaded', mount, { once: true });
  }

  function restoreCanvasFocus() {
    if (UI && UI.rfb && typeof UI.rfb.focus === 'function') {
      try { UI.rfb.focus(); } catch (_) {}
    }
  }

  function setViewOnly(value) {
    const checkbox = document.getElementById('noVNC_setting_view_only');
    if (UI && UI.rfb) UI.rfb.viewOnly = value;
    if (checkbox) {
      checkbox.checked = value;
      // noVNC >= 1.5 re-derives rfb.viewOnly inside updateViewOnly(), so the
      // checkbox change event is the only write path that sticks.
      checkbox.dispatchEvent(new Event('change'));
    }
  }

  function setDynamicResize(dynamic) {
    if (!UI || !UI.rfb) return;
    UI.rfb.resizeSession = dynamic;
    UI.rfb.scaleViewport = !dynamic;
    const sel = document.getElementById('noVNC_setting_resize');
    if (sel) sel.value = dynamic ? 'remote' : 'scale';
    if (typeof UI.saveSetting === 'function') {
      try { UI.saveSetting('resize', dynamic ? 'remote' : 'scale'); } catch (_) {}
    }
  }

  // A viewer must never request a desktop resize: two windows negotiating their
  // own sizes is what made the desktop and its apps resize back and forth.
  function applyRole(force) {
    if (!UI || !UI.rfb || !UI.connected) return;
    const changed = force || role !== lastAppliedRole;
    if (role === 'viewer') {
      if (changed || !UI.rfb.viewOnly) setViewOnly(true);
      if (changed || UI.rfb.resizeSession) setDynamicResize(false);
    } else if (changed) {
      setViewOnly(false);
      setDynamicResize(true);
    }
    lastAppliedRole = role;
  }

  async function refreshRole() {
    if (!SID) return;
    try {
      const res = await fetch('/session?vd_sid=' + encodeURIComponent(SID), {
        credentials: 'same-origin',
        cache: 'no-store',
      });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.role) {
        role = data.role;
        if (typeof data.can_control === 'boolean') {
          canControl = data.can_control;
        }
        csrf = data.csrf || csrf;
        applyRole(false);
        updateState();
      }
    } catch (_) {}
  }

  async function takeControl() {
    if (!SID || !csrf) return;
    try {
      const res = await fetch('/control', {
        method: 'POST',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json', 'X-VD-CSRF': csrf },
        body: JSON.stringify({ sid: SID, action: 'take', csrf }),
      });
      if (res.ok) {
        const data = await res.json();
        role = data.role || 'controller';
        applyRole(true);
        updateState();
        restoreCanvasFocus();
      }
    } catch (_) {}
  }

  function updateState() {
    const dot = document.getElementById('devc_vd_dot');
    const resEl = document.getElementById('devc_vd_res');
    const ctrlBtn = document.getElementById('devc_vd_ctrl');
    const resizeBtn = document.getElementById('devc_vd_resize');
    const takeBtn = document.getElementById('devc_vd_take');
    if (!dot || !resEl || !ctrlBtn || !resizeBtn) return;

    const connected = Boolean(UI && UI.connected && UI.rfb);
    dot.classList.remove('ok', 'viewonly', 'off');
    if (!connected) {
      dot.classList.add('off');
      resEl.textContent = 'Disconnected';
      ctrlBtn.disabled = true;
      resizeBtn.disabled = true;
      if (takeBtn) takeBtn.disabled = true;
      return;
    }

    ctrlBtn.disabled = !canControl;
    resizeBtn.disabled = false;
    const viewOnly = Boolean(UI.rfb.viewOnly);
    const isViewer = role === 'viewer';
    dot.classList.add(isViewer || viewOnly ? 'viewonly' : 'ok');
    ctrlBtn.textContent = viewOnly ? 'View only' : 'In control';
    ctrlBtn.classList.toggle('viewonly', viewOnly);
    ctrlBtn.classList.toggle('active', !viewOnly);
    if (takeBtn) {
      takeBtn.style.display = (isViewer && canControl) ? '' : 'none';
      takeBtn.disabled = !canControl;
      takeBtn.classList.toggle('active', isViewer && canControl);
    }

    const dynamic = Boolean(UI.rfb.resizeSession);
    resizeBtn.textContent = dynamic ? 'Dynamic' : 'Fit';
    resizeBtn.classList.toggle('active', dynamic);
    resizeBtn.disabled = isViewer;

    const canvas = document.querySelector('#noVNC_container canvas');
    if (canvas && canvas.width > 0 && canvas.height > 0) {
      const dim = `${canvas.width}×${canvas.height}`;
      if (dim !== lastSize) {
        lastSize = dim;
        resEl.textContent = dim;
      }
    } else {
      resEl.textContent = 'Connected';
    }
  }

  pill.addEventListener('click', (e) => {
    const target = e.target;
    if (!target || !target.id) return;
    if (target.id === 'devc_vd_ctrl' && UI && UI.rfb) {
      setViewOnly(!UI.rfb.viewOnly);
      updateState();
      restoreCanvasFocus();
    } else if (target.id === 'devc_vd_take') {
      takeControl();
    } else if (target.id === 'devc_vd_resize' && UI && UI.rfb) {
      setDynamicResize(!UI.rfb.resizeSession);
      updateState();
      restoreCanvasFocus();
    } else if (target.id === 'devc_vd_hide') {
      pill.classList.add('collapsed');
      try { window.localStorage.setItem(STORAGE_COLLAPSED, '1'); } catch (_) {}
      restoreCanvasFocus();
    } else if (target.id === 'devc_vd_show') {
      pill.classList.remove('collapsed');
      try { window.localStorage.setItem(STORAGE_COLLAPSED, '0'); } catch (_) {}
      restoreCanvasFocus();
    }
  });

  // Trailing debounce on the controller's own resize requests. noVNC already
  // rate-limits to one per 100ms; a 350ms settle means the final window size
  // wins instead of every intermediate one reaching the X server.
  function patchResizeDebounce(rfb) {
    if (!rfb || rfb.__devcResizePatched || typeof rfb._requestRemoteResize !== 'function') return;
    const original = rfb._requestRemoteResize;
    let timer = null;
    rfb._requestRemoteResize = function (...args) {
      if (role !== 'controller') return;
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        timer = null;
        try { original.apply(this, args); } catch (_) {}
      }, 350);
    };
    rfb.__devcResizePatched = true;
  }

  function attachRfb() {
    if (!UI || !UI.rfb || UI.rfb === hookedRfb) return;
    hookedRfb = UI.rfb;
    patchResizeDebounce(hookedRfb);
    hookedRfb.addEventListener('connect', () => {
      updateState();
      refreshRole();
    });
    hookedRfb.addEventListener('disconnect', updateState);
    updateState();
  }

  window.setInterval(() => {
    attachRfb();
    updateState();
  }, 800);
  window.setInterval(refreshRole, 2000);
  attachRfb();
  refreshRole();
  updateState();

  // Fix TigerVNC + noVNC QEMUExtendedKeyEvent NumLock desync:
  // TigerVNC honors raw hardware scancodes using its own remote X11 NumLock
  // state, which desyncs from the host keyboard's NumLock LED (causing numpad
  // digits to act as navigation keys when host NumLock is ON, or vice versa).
  // Intercepting numpad digit/nav keys and sending the host-resolved X11
  // keysym with `code = null` (RFB keyEvent instead of raw scancode) keeps the
  // numpad 100% consistent with your host NumLock state (including `,`/`.` on
  // German/European layouts).
  const NUMPAD_CODES = new Set([
    'Numpad0', 'Numpad1', 'Numpad2', 'Numpad3', 'Numpad4',
    'Numpad5', 'Numpad6', 'Numpad7', 'Numpad8', 'Numpad9',
    'NumpadDecimal',
  ]);
  const NUMPAD_NAV_KEYSYMS = {
    Insert: 0xff63,
    End: 0xff57,
    ArrowDown: 0xff54,
    PageDown: 0xff56,
    ArrowLeft: 0xff51,
    Clear: 0xff58,
    ArrowRight: 0xff53,
    Home: 0xff50,
    ArrowUp: 0xff52,
    PageUp: 0xff55,
    Delete: 0xffff,
  };
  const activeNumpadKeysyms = new Map();

  function isTextInputTarget(el) {
    if (!el || el.id === 'devc_clipboard_bridge' || el.id === 'noVNC_keyboardinput') {
      return false;
    }
    const tag = (el.tagName || '').toUpperCase();
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(el.isContentEditable);
  }

  function resolveNumpadKeysym(e) {
    if (typeof e.key === 'string' && e.key.length === 1) {
      return e.key.charCodeAt(0);
    }
    return NUMPAD_NAV_KEYSYMS[e.key] || null;
  }

  function handleNumpadEvent(e, down) {
    if (!UI || !UI.connected || !UI.rfb || UI.rfb.viewOnly || isTextInputTarget(e.target)) {
      return;
    }
    if (e.code === 'NumLock' || e.key === 'NumLock') {
      // Do not flip remote X11 NumLock out of sync with the host.
      e.preventDefault();
      e.stopImmediatePropagation();
      return;
    }
    if (!NUMPAD_CODES.has(e.code)) {
      return;
    }
    let keysym;
    if (down) {
      keysym = resolveNumpadKeysym(e);
      if (!keysym) return;
      activeNumpadKeysyms.set(e.code, keysym);
    } else {
      keysym = activeNumpadKeysyms.get(e.code) || resolveNumpadKeysym(e);
      activeNumpadKeysyms.delete(e.code);
      if (!keysym) return;
    }
    e.preventDefault();
    e.stopImmediatePropagation();
    try {
      UI.rfb.sendKey(keysym, null, down);
    } catch (_) {}
  }

  window.addEventListener('keydown', (e) => handleNumpadEvent(e, true), true);
  window.addEventListener('keyup', (e) => handleNumpadEvent(e, false), true);
})();
