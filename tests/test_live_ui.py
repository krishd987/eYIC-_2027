import sys, asyncio
sys.path.insert(0, "/home/claude/test")
import flet as ft
import main as M


class E:
    def __init__(s, c=None): s.control = c


class FakePage:
    def __init__(s):
        s.dialogs = []; s.controls = []; s.tasks = []; s.appbar = None; s.navigation_bar = None
    def show_dialog(s, d): s.dialogs.append(d)
    def pop_dialog(s): pass
    def update(s, *a): pass
    def add(s, *c): s.controls.extend(c)
    def run_task(s, f, *a): s.tasks.append(f)


def find(c, pred, out=None, seen=None):
    out = out if out is not None else []
    seen = seen if seen is not None else set()
    if c is None or id(c) in seen:
        return out
    seen.add(id(c))
    if pred(c):
        out.append(c)
    if isinstance(c, ft.BaseControl):
        for k in ("content", "controls", "title", "actions", "destinations", "items"):
            v = getattr(c, k, None)
            if isinstance(v, list):
                [find(x, pred, out, seen) for x in v]
            elif isinstance(v, ft.BaseControl):
                find(v, pred, out, seen)
    return out


page = FakePage()
asyncio.run(M.main(page))
root = page.controls[0]


def clickables():
    return find(root, lambda c: isinstance(c, ft.Container) and c.on_click is not None)


rows = [c for c in clickables() if find(c, lambda x: isinstance(x, ft.Text) and x.value == "Administrator")]
rows[0].on_click(None)
page.navigation_bar.selected_index = 2  # Settings
page.navigation_bar.on_change(E(page.navigation_bar))

texts = [t.value for t in find(root, lambda c: isinstance(c, ft.Text))]
assert "Live ESP (MQTT)" in texts, "card title missing"
print("card present. nearby texts:", [t for t in texts if "Live" in str(t) or "MQTT" in str(t) or "broker" in str(t).lower()][:8])

sw = find(root, lambda c: isinstance(c, ft.Switch))
print("switches on Settings tab:", len(sw))
live_switch = [s for s in sw if getattr(s, "tooltip", None) == "Live ESP data"][0]
live_switch.value = True
live_switch.on_change(E(live_switch))

# re-render settings to see updated card text
page.navigation_bar.on_change(E(page.navigation_bar))
texts2 = [t.value for t in find(root, lambda c: isinstance(c, ft.Text))]
status_lines = [t for t in texts2 if isinstance(t, str) and
                ("Connecting" in t or "Connected" in t or "Live:" in t or "Waiting for a node" in t)]
print("status line after turning live mode on:", status_lines)
assert status_lines, "no live-status line found after toggling on"

live_switch2 = [s for s in find(root, lambda c: isinstance(c, ft.Switch))
               if getattr(s, "tooltip", None) == "Live ESP data"][0]
live_switch2.value = False
live_switch2.on_change(E(live_switch2))
page.navigation_bar.on_change(E(page.navigation_bar))
texts3 = [t.value for t in find(root, lambda c: isinstance(c, ft.Text))]
assert any("Live ESP mode is off" in str(t) for t in texts3), "card did not go back to off state"
print("NO EXCEPTIONS - PASS")
