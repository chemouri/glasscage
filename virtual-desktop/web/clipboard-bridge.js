/*
 * Bidirectional host <-> container clipboard bridge for noVNC.
 *
 * Works across Linux, macOS, and Windows in Firefox, Chromium/Chrome, and
 * Safari without requiring the user to open noVNC's sidebar clipboard panel:
 *
 * 1. Host -> Container (Paste):
 *    - In Firefox, navigator.clipboard.readText() is blocked for normal web
 *      pages, and noVNC's canvas keydown handler calls e.preventDefault() on
 *      every keystroke (which suppresses the browser's native `paste` event).
 *    - When the user presses Ctrl+V, Cmd+V, or Shift+Insert while the VNC
 *      canvas is active, we intercept the keydown in the capture phase,
 *      temporarily focus a hidden 1x1 <textarea>, and let the browser dispatch
 *      its native `paste` event (which works in Firefox, Chrome, and Safari
 *      with zero permission prompts).
 *    - Inside the `paste` handler we send the clipboard text to x11vnc via
 *      UI.rfb.clipboardPasteFrom(text), restore focus to the VNC canvas, and
 *      then forward the paste keystroke (Ctrl+V or Shift+Insert) to X11 once
 *      x11vnc has updated the X11 CLIPBOARD selection.
 *    - For Chromium browsers that also allow async navigator.clipboard.readText(),
 *      we additionally sync on window focus / pointerenter so middle-click and
 *      in-app "Paste" context menu clicks also see the latest host clipboard.
 *
 * 2. Container -> Host (Copy):
 *    - When x11vnc sends ServerCutText ('clipboard' event on UI.rfb), we attempt
 *      both navigator.clipboard.writeText(text) and document.execCommand('copy')
 *      via the hidden <textarea>.
 *    - If the WebSocket message arrives outside a trusted DOM gesture (causing
 *      the browser to defer clipboard write), we queue `pendingRemoteWrite` and
 *      flush it on the very next keyup / pointerup / keydown / pointerdown —
 *      which fires ~50ms later when the user releases Ctrl+C or the mouse button.
 *
 * Loaded as an ES module from /usr/share/novnc/vnc.html right after app/ui.js.
 */
import UI from './ui.js';

(() => {
  'use strict';

  const XK_Control_L = 0xffe3;
  const XK_Shift_L = 0xffe1;
  const XK_Alt_L = 0xffe9;
  const XK_v = 0x0076;
  const XK_Insert = 0xff63;

  const hasClipboardApi =
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === 'function';

  let lastSentToRemote = null;
  let lastReceivedFromRemote = null;
  let pendingRemoteWrite = null;
  let pendingPasteShortcut = null;
  let pendingPasteTimer = null;
  let hookedRfb = null;

  // Create a hidden offscreen textarea that receives native browser `paste`
  // events on Ctrl+V / Cmd+V / Shift+Insert and executes `execCommand('copy')`
  // fallbacks for Firefox & Safari.
  const bridge = document.createElement('textarea');
  bridge.id = 'devc_clipboard_bridge';
  bridge.setAttribute('aria-hidden', 'true');
  bridge.setAttribute('tabindex', '-1');
  bridge.autocomplete = 'off';
  bridge.autocorrect = 'off';
  bridge.autocapitalize = 'off';
  bridge.spellcheck = false;
  Object.assign(bridge.style, {
    position: 'fixed',
    top: '0px',
    left: '-9999px',
    width: '1px',
    height: '1px',
    opacity: '0',
    padding: '0',
    border: 'none',
    outline: 'none',
     resize: 'none',
    overflow: 'hidden',
    pointerEvents: 'none',
    zIndex: '-1',
  });

  function ensureBridgeMounted() {
    if (!bridge.isConnected && document.body) {
      document.body.appendChild(bridge);
    }
  }
  if (document.body) {
    ensureBridgeMounted();
  } else {
    window.addEventListener('DOMContentLoaded', ensureBridgeMounted, { once: true });
  }

  function canSendToRemote() {
    return Boolean(UI && UI.connected && UI.rfb && !UI.rfb.viewOnly);
  }

  function isUiInputElement(el) {
    if (!el || el === bridge) {
      return false;
    }
    const tag = (el.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
      return el.id !== 'noVNC_keyboardinput';
    }
    return Boolean(el.isContentEditable);
  }

  function restoreCanvasFocus() {
    if (UI && UI.rfb && typeof UI.rfb.focus === 'function') {
      try {
        UI.rfb.focus();
      } catch (_) {}
    }
  }

  function sendTextToRemote(text, force = false) {
    if (typeof text !== 'string' || !canSendToRemote()) {
      return;
    }
    if (!force && text === lastSentToRemote) {
      return;
    }
    lastSentToRemote = text;
    const box = document.getElementById('noVNC_clipboard_text');
    if (box && box.value !== text) {
      box.value = text;
    }
    try {
      UI.rfb.clipboardPasteFrom(text);
    } catch (_) {
      // Ignore transient disconnect races.
    }
  }

  function execCommandCopy(text) {
    ensureBridgeMounted();
    if (!bridge.isConnected) {
      return false;
    }
    const active = document.activeElement;
    if (isUiInputElement(active)) {
      return false;
    }
    let ok = false;
    try {
      bridge.value = text;
      bridge.focus({ preventScroll: true });
      bridge.select();
      bridge.setSelectionRange(0, text.length);
      ok = Boolean(document.execCommand && document.execCommand('copy'));
    } catch (_) {
      ok = false;
    } finally {
      bridge.value = '';
      restoreCanvasFocus();
    }
    return ok;
  }

  async function writeTextToHost(text, fromUserGesture = false) {
    if (typeof text !== 'string' || text.length === 0) {
      return false;
    }
    if (!document.hasFocus()) {
      pendingRemoteWrite = text;
      return false;
    }
    let copied = false;
    if (fromUserGesture) {
      copied = execCommandCopy(text);
    }
    if (hasClipboardApi) {
      try {
        await navigator.clipboard.writeText(text);
        copied = true;
      } catch (_) {
        if (!copied && !fromUserGesture) {
          copied = execCommandCopy(text);
        }
      }
    } else if (!copied) {
      copied = execCommandCopy(text);
    }

    if (copied) {
      pendingRemoteWrite = null;
      lastSentToRemote = text;
      return true;
    }
    pendingRemoteWrite = text;
    return false;
  }

  async function syncHostToRemote() {
    if (!hasClipboardApi || typeof navigator.clipboard.readText !== 'function') {
      return;
    }
    if (!canSendToRemote() || !document.hasFocus()) {
      return;
    }
    try {
      const text = await navigator.clipboard.readText();
      if (typeof text === 'string' && text.length > 0 && text !== lastSentToRemote) {
        sendTextToRemote(text, true);
      }
    } catch (_) {
      // Expected in Firefox (where readText() is restricted); native `paste`
      // interception via `bridge` handles Ctrl+V / Cmd+V / Shift+Insert.
    }
  }

  async function flushPendingRemoteWrite(fromUserGesture = false) {
    if (pendingRemoteWrite !== null && document.hasFocus()) {
      const text = pendingRemoteWrite;
      pendingRemoteWrite = null;
      return writeTextToHost(text, fromUserGesture);
    }
    return false;
  }

  async function flushThenSyncHost(fromUserGesture = false) {
    const flushed = await flushPendingRemoteWrite(fromUserGesture);
    if (!flushed && pendingRemoteWrite === null) {
      await syncHostToRemote();
    }
  }

  // Synthesize the paste keystroke (Ctrl+V or Shift+Insert) to the remote X11
  // server after x11vnc has received ClientCutText.
  function forwardPasteKeystroke(shortcut) {
    if (!canSendToRemote()) {
      return;
    }
    const rfb = UI.rfb;
    const keyDownList = (rfb._keyboard && rfb._keyboard._keyDownList) || {};

    try {
      if (shortcut && shortcut.shiftInsert) {
        const shiftHeld = Boolean(keyDownList.ShiftLeft || keyDownList.ShiftRight);
        if (!shiftHeld) {
          rfb.sendKey(XK_Shift_L, 'ShiftLeft', true);
        }
        rfb.sendKey(XK_Insert, 'Insert', true);
        rfb.sendKey(XK_Insert, 'Insert', false);
        if (!shiftHeld) {
          rfb.sendKey(XK_Shift_L, 'ShiftLeft', false);
        }
      } else {
        // On macOS, MetaLeft/MetaRight is translated by noVNC's keyboard.js into
        // XK_Alt_L (0xffe9). Release it temporarily so Linux X11 receives Ctrl+V
        // rather than Ctrl+Alt+V.
        const metaAsAltCode =
          keyDownList.MetaLeft === XK_Alt_L
            ? 'MetaLeft'
            : keyDownList.MetaRight === XK_Alt_L
              ? 'MetaRight'
              : null;
        if (metaAsAltCode) {
          rfb.sendKey(XK_Alt_L, metaAsAltCode, false);
        }

        const ctrlHeld = Boolean(keyDownList.ControlLeft || keyDownList.ControlRight);
        if (!ctrlHeld) {
          rfb.sendKey(XK_Control_L, 'ControlLeft', true);
        }
        rfb.sendKey(XK_v, 'KeyV', true);
        rfb.sendKey(XK_v, 'KeyV', false);
        if (!ctrlHeld) {
          rfb.sendKey(XK_Control_L, 'ControlLeft', false);
        }
      }
    } catch (_) {
      // Ignore disconnect races.
    }
  }

  function completePendingPaste(text) {
    if (pendingPasteTimer !== null) {
      clearTimeout(pendingPasteTimer);
      pendingPasteTimer = null;
    }
    const shortcut = pendingPasteShortcut;
    pendingPasteShortcut = null;
    bridge.value = '';
    restoreCanvasFocus();

    if (typeof text === 'string' && text.length > 0) {
      sendTextToRemote(text, true);
    }
    if (shortcut) {
      // Give x11vnc + autocutsel ~45ms to update X11 CLIPBOARD/PRIMARY before
      // the paste key event lands in the target X11 window.
      window.setTimeout(() => {
        forwardPasteKeystroke(shortcut);
      }, 45);
    }
  }

  function attachRfbListener() {
    if (!UI || !UI.rfb || UI.rfb === hookedRfb) {
      return;
    }
    hookedRfb = UI.rfb;
    hookedRfb.addEventListener('clipboard', (e) => {
      const text = e && e.detail ? e.detail.text : '';
      if (typeof text !== 'string' || text.length === 0) {
        return;
      }
      lastReceivedFromRemote = text;
      lastSentToRemote = text;
      writeTextToHost(text, false);
    });
    hookedRfb.addEventListener('connect', () => {
      syncHostToRemote();
    });
  }

  if (UI && typeof UI.clipboardReceive === 'function') {
    const origReceive = UI.clipboardReceive.bind(UI);
    UI.clipboardReceive = function wrappedClipboardReceive(e) {
      origReceive(e);
      const text = e && e.detail ? e.detail.text : '';
      if (typeof text === 'string' && text.length > 0) {
        lastReceivedFromRemote = text;
        lastSentToRemote = text;
        writeTextToHost(text, false);
      }
    };
  }

  window.setInterval(attachRfbListener, 500);
  attachRfbListener();

  // 1. Focus / visibility / pointer triggers
  window.addEventListener('focus', () => {
    flushThenSyncHost(false);
  });

  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) {
      flushThenSyncHost(false);
    }
  });

  const container = document.getElementById('noVNC_container');
  if (container) {
    container.addEventListener('pointerenter', () => {
      if (pendingRemoteWrite === null) {
        syncHostToRemote();
      }
    });
    container.addEventListener('pointerdown', () => {
      flushThenSyncHost(true);
    });
    container.addEventListener('pointerup', () => {
      flushPendingRemoteWrite(true);
    });
  }

  // 2. Capture-phase keydown interception for Ctrl+V / Cmd+V / Shift+Insert
  window.addEventListener(
    'keydown',
    (e) => {
      if (!canSendToRemote() || isUiInputElement(e.target)) {
        return;
      }
      const key = (e.key || '').toLowerCase();
      const isCtrlOrCmdV =
        (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && key === 'v';
      const isShiftInsert =
        e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === 'Insert';

      if (isCtrlOrCmdV || isShiftInsert) {
        ensureBridgeMounted();
        // Stop noVNC's canvas keydown handler from calling e.preventDefault()
        // and from sending XK_v before the clipboard text arrives, while leaving
        // the browser's default action enabled so it fires a native `paste`
        // event on `bridge`.
        e.stopImmediatePropagation();
        pendingPasteShortcut = { shiftInsert: isShiftInsert };
        if (pendingPasteTimer !== null) {
          clearTimeout(pendingPasteTimer);
        }
        bridge.value = '';
        bridge.focus({ preventScroll: true });
        bridge.select();

        // Fallback if the browser does not fire `paste` within 75ms (e.g.
        // empty clipboard or non-text clipboard item): try async readText()
        // and still forward the keystroke.
        pendingPasteTimer = window.setTimeout(async () => {
          pendingPasteTimer = null;
          let fallbackText = bridge.value || '';
          if (!fallbackText && hasClipboardApi && typeof navigator.clipboard.readText === 'function') {
            try {
              fallbackText = (await navigator.clipboard.readText()) || '';
            } catch (_) {}
          }
          completePendingPaste(fallbackText);
        }, 75);
        return;
      }

      flushPendingRemoteWrite(true);
    },
    true
  );

  // Flush any queued remote->host copy on keyup (fires ~50ms after Ctrl+C when
  // ServerCutText has already arrived from x11vnc).
  window.addEventListener(
    'keyup',
    () => {
      flushPendingRemoteWrite(true);
    },
    true
  );

  // 3. Native browser `paste` event handler (fires on `bridge` or `window` in
  // Firefox, Chrome, and Safari with zero permission prompts).
  window.addEventListener(
    'paste',
    (e) => {
      if (isUiInputElement(e.target)) {
        return;
      }
      const text = e.clipboardData ? e.clipboardData.getData('text/plain') : '';
      e.preventDefault();
      e.stopPropagation();
      completePendingPaste(text);
    },
    true
  );
})();
