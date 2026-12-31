#!/usr/bin/python3
"""Cross-toolkit AT-SPI2 accessibility bridge for Glasscage Virtual Desktop.

Works with GTK, Qt, Firefox/Camoufox, LibreOffice, and accessibility-enabled
Electron apps without requiring Chromium CDP. Runs under system Python
(`/usr/bin/python3`) where `python3-gi` + `gir1.2-atspi-2.0` live.
"""
from __future__ import annotations

import json
import sys

try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
except Exception as exc:  # pragma: no cover - runtime probe when GI absent
    print(json.dumps({"ok": False, "error": f"AT-SPI2 GI unavailable: {exc}"}))
    sys.exit(2)


def _node_rect(acc: Atspi.Accessible) -> dict[str, int] | None:
    try:
        comp = acc.get_component_iface()
        if not comp:
            return None
        r = comp.get_extents(Atspi.CoordType.SCREEN)
        return {"x": int(r.x), "y": int(r.y), "width": int(r.width), "height": int(r.height)}
    except Exception:
        return None


def _node_actions(acc: Atspi.Accessible) -> list[str]:
    out: list[str] = []
    try:
        act = acc.get_action_iface()
        if not act:
            return out
        n = act.get_n_actions()
        for i in range(n):
            nm = act.get_action_name(i)
            if nm:
                out.append(nm)
    except Exception:
        pass
    return out


def _node_states(acc: Atspi.Accessible) -> list[str]:
    out: list[str] = []
    try:
        st = acc.get_state_set()
        if not st:
            return out
        for check, label in (
            (Atspi.StateType.FOCUSED, "focused"),
            (Atspi.StateType.FOCUSABLE, "focusable"),
            (Atspi.StateType.EDITABLE, "editable"),
            (Atspi.StateType.VISIBLE, "visible"),
            (Atspi.StateType.SHOWING, "showing"),
            (Atspi.StateType.SENSITIVE, "sensitive"),
            (Atspi.StateType.CHECKED, "checked"),
        ):
            if st.contains(check):
                out.append(label)
    except Exception:
        pass
    return out


def _node_text(acc: Atspi.Accessible) -> str | None:
    try:
        ti = acc.get_text_iface()
        if not ti:
            return None
        cnt = ti.get_character_count()
        if cnt <= 0:
            return ""
        return ti.get_text(0, min(cnt, 512))
    except Exception:
        return None


def _walk_tree(
    acc: Atspi.Accessible,
    path: list[int],
    depth: int,
    max_depth: int,
    role_filter: str,
    name_filter: str,
    out: list[dict],
    max_nodes: int,
) -> None:
    if len(out) >= max_nodes or depth > max_depth or acc is None:
        return
    try:
        role = acc.get_role_name() or ""
        name = acc.get_name() or ""
    except Exception:
        return
    match = True
    if role_filter and role_filter not in role.lower():
        match = False
    if name_filter and name_filter not in name.lower():
        match = False
    if match:
        entry: dict = {
            "path": "/".join(str(x) for x in path),
            "role": role,
            "name": name,
        }
        rect = _node_rect(acc)
        if rect:
            entry["rect"] = rect
        states = _node_states(acc)
        if states:
            entry["states"] = states
        actions = _node_actions(acc)
        if actions:
            entry["actions"] = actions
        txt = _node_text(acc)
        if txt:
            entry["text"] = txt
        out.append(entry)
    if depth >= max_depth or len(out) >= max_nodes:
        return
    try:
        n = acc.get_child_count()
    except Exception:
        return
    for i in range(n):
        if len(out) >= max_nodes:
            break
        try:
            child = acc.get_child_at_index(i)
        except Exception:
            continue
        _walk_tree(child, [*path, i], depth + 1, max_depth, role_filter, name_filter, out, max_nodes)


def _find_node(app_name: str, path_str: str | None, role_filter: str, name_filter: str) -> Atspi.Accessible | None:
    desk = Atspi.get_desktop(0)
    if path_str:
        parts = [int(p) for p in path_str.split("/") if p.isdigit()]
        if parts:
            cur: Atspi.Accessible | None = desk
            for idx in parts:
                if cur is None or idx >= cur.get_child_count():
                    return None
                cur = cur.get_child_at_index(idx)
            return cur
    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        if not app:
            continue
        aname = (app.get_name() or "").lower()
        if app_name and app_name.lower() not in aname:
            continue
        found: list[tuple[Atspi.Accessible, list[int]]] = []

        def search(node: Atspi.Accessible, depth: int, _found: list[tuple[Atspi.Accessible, list[int]]] = found) -> None:
            if _found or depth > 12 or node is None:
                return
            r = (node.get_role_name() or "").lower()
            n = (node.get_name() or "").lower()
            if (not role_filter or role_filter in r) and (not name_filter or name_filter in n):
                _found.append((node, []))
                return
            try:
                cnt = node.get_child_count()
            except Exception:
                return
            for j in range(cnt):
                search(node.get_child_at_index(j), depth + 1)

        search(app, 0)
        if found:
            return found[0][0]
    return None


def main(argv: list[str]) -> int:
    req = json.loads(sys.stdin.read() or "{}")
    cmd = req.get("cmd") or "tree"
    app_filter = str(req.get("app") or "").strip().lower()
    role_filter = str(req.get("role") or "").strip().lower()
    name_filter = str(req.get("name") or "").strip().lower()

    if cmd == "tree":
        max_depth = max(1, min(20, int(req.get("max_depth", 6))))
        max_nodes = max(1, min(500, int(req.get("max_nodes", 120))))
        desk = Atspi.get_desktop(0)
        apps_out = []
        for i in range(desk.get_child_count()):
            app = desk.get_child_at_index(i)
            if not app:
                continue
            aname = app.get_name() or ""
            if app_filter and app_filter not in aname.lower():
                continue
            nodes: list[dict] = []
            _walk_tree(app, [i], 0, max_depth, role_filter, name_filter, nodes, max_nodes)
            apps_out.append({"index": i, "name": aname, "nodes": nodes})
        print(json.dumps({"ok": True, "apps": apps_out}))
        return 0

    if cmd == "action":
        action_name = str(req.get("action") or "click").strip().lower()
        node = _find_node(app_filter, req.get("path"), role_filter, name_filter)
        if node is None:
            print(json.dumps({"ok": False, "error": "matching accessible node not found"}))
            return 1
        act = node.get_action_iface()
        if act:
            for i in range(act.get_n_actions()):
                nm = (act.get_action_name(i) or "").lower()
                if nm == action_name or (action_name == "click" and nm in ("click", "press", "activate", "jump")):
                    ok = bool(act.do_action(i))
                    print(json.dumps({"ok": ok, "invoked": nm, "node": node.get_name(), "rect": _node_rect(node)}))
                    return 0 if ok else 1
        if action_name == "focus":
            comp = node.get_component_iface()
            ok = bool(comp and comp.grab_focus())
            print(json.dumps({"ok": ok, "invoked": "grab_focus", "node": node.get_name(), "rect": _node_rect(node)}))
            return 0 if ok else 1
        print(json.dumps({"ok": False, "error": f"action {action_name!r} unsupported on node", "available": _node_actions(node), "rect": _node_rect(node)}))
        return 1

    if cmd == "set_text":
        text = str(req.get("text") or "")
        node = _find_node(app_filter, req.get("path"), role_filter, name_filter)
        if node is None:
            print(json.dumps({"ok": False, "error": "matching editable node not found"}))
            return 1
        ed = node.get_editable_text_iface()
        if not ed:
            print(json.dumps({"ok": False, "error": "node does not implement EditableText", "rect": _node_rect(node)}))
            return 1
        comp = node.get_component_iface()
        if comp:
            comp.grab_focus()
        ok = bool(ed.set_text_contents(text))
        print(json.dumps({"ok": ok, "node": node.get_name(), "chars": len(text)}))
        return 0 if ok else 1

    print(json.dumps({"ok": False, "error": f"unknown command {cmd!r}"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
