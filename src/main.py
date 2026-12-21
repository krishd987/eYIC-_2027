"""TIRTHA - Intelligent Water Monitoring System (Flet front end).

Household, Water Department Engineer and Administrator roles. When ESP32 nodes
are not connected every reading shows 0 and "Data Unavailable". A clearly
labelled sample-data mode, driven by the formula simulator in sim.py, can be
switched on for testing and demonstrations.
"""

from __future__ import annotations

import asyncio
import os
import random
from pathlib import Path
from typing import List, Optional

import flet as ft

import live
import sim
import ui_components as U
from tirtha_core import (
    SAFETY_DISCLAIMER,
    NotificationRecord,
    SensorReading,
    TirthaStore,
    UserAccount,
    evaluate_node_status,
    evaluate_parameter_status,
)
from ui_components import (
    FONT, P, R_FIELD, S4, S8, S12, S16, S24, SZ_BODY, SZ_CAP, SZ_HERO, SZ_TITLE,
    anim, body_text, bar_chart_card, button, caption, card, choice_chip, empty_state,
    ic, icon_button, icon_tile_option, info_row, mini_metric, pipeline_topology_card,
    section, sensor_tile, stat_strip, status_pill, status_style, subtle_row, text_field,
    title_text, txt,
)

sim.install(TirthaStore, SensorReading, NotificationRecord)
live.install(TirthaStore, SensorReading, NotificationRecord)

APP_VERSION = "1.1.0"

ROLE_LABELS = {"household": "Household", "engineer": "Water engineer", "admin": "Administrator"}

# (key, label, icon)
TABS = {
    "household": [("overview", "Overview", "droplet"), ("supply", "Supply", "chart-line"),
                  ("complaints", "Reports", "message-square-warning")],
    "engineer": [("network", "Network", "network"), ("analysis", "Analysis", "activity"),
                 ("incidents", "Incidents", "bell")],
    "admin": [("nodes", "Nodes", "radio-tower"), ("users", "Users", "users"),
              ("config", "Settings", "sliders-horizontal")],
}

COMPLAINT_TYPES = [
    ("Cloudy water", "cloud-fog"), ("Unusual smell", "wind"), ("Unusual taste", "glass-water"),
    ("Discoloured", "palette"), ("Low pressure", "droplet-off"), ("Leakage", "droplets"),
    ("Other", "ellipsis"),
]

STAGES = [("Inspecting", "Under Inspection"), ("Repairing", "Repair in Progress"), ("Verified", "Verified")]

SCENARIO_ROWS = [[("typical", "Typical day"), ("rain", "Heavy rain"), ("leak", "Pipe leak")],
                 [("contamination", "Contamination"), ("pressure", "Low pressure")],
                 [("fault", "Sensor fault"), ("drift", "Slow drift")],
                 [("multi", "Multi-event"), ("random", "Surprise me")]]


def _export_dir() -> Path:
    base = os.environ.get("FLET_APP_STORAGE_DATA")
    if base:
        return Path(base) / "exports"
    return Path.home() / "TIRTHA" / "exports"


def _theme(p: dict) -> ft.Theme:
    return ft.Theme(
        color_scheme_seed=p["accent"], use_material3=True, font_family=FONT,
        color_scheme=ft.ColorScheme(
            primary=p["accent"], on_primary=p["on_accent"], surface=p["surface"],
            on_surface=p["ink"], on_surface_variant=p["muted"], outline=p["line"],
            secondary_container=p["accent_tint"], on_secondary_container=p["ink"]),
        scaffold_bgcolor=p["bg"], divider_color=p["line"],
    )


class Fields:
    """Text inputs. Rebuilt on theme change; values carry over."""

    def __init__(self, store: TirthaStore, old: Optional["Fields"] = None):
        t = store.thresholds
        self.user = text_field("Username", prefix=ic("user", 20, "muted"))
        self.password = text_field("Password", prefix=ic("lock", 20, "muted"), password=True,
                                   can_reveal_password=True)
        self.error = txt("", SZ_CAP, bold=True, tone="bad", visible=False)
        self.desc = text_field("What did you notice?", hint_text="e.g. Cloudy water at the kitchen tap since morning",
                               multiline=True, min_lines=3, max_lines=6)
        self.other = text_field("Describe the problem type", visible=False)
        self.photo = text_field("Photo file name (optional)", hint_text="e.g. tap_water.jpg",
                                prefix=ic("image", 20, "muted"))
        self.cause = text_field("Suspected cause")
        self.notes = text_field("Inspection notes", multiline=True, min_lines=2, max_lines=4)
        self.repair = text_field("Repair details", multiline=True, min_lines=2, max_lines=4)
        self.node_id = text_field("Node ID", hint_text="e.g. TIRTHA_N007")
        self.node_name = text_field("Location name", hint_text="e.g. South Booster Valve")
        self.node_zone = text_field("Zone ID", value="ZONE_A")
        self.ph_min = text_field("pH min", value=str(t.ph_min), keyboard_type=ft.KeyboardType.NUMBER, expand=True)
        self.ph_max = text_field("pH max", value=str(t.ph_max), keyboard_type=ft.KeyboardType.NUMBER, expand=True)
        self.turb = text_field("Turbidity warning (NTU)", value=str(t.turbidity_warn_max),
                               keyboard_type=ft.KeyboardType.NUMBER)
        self.seed = text_field("Random seed", value=str(random.randint(1000, 99999)),
                               keyboard_type=ft.KeyboardType.NUMBER, expand=True)
        self.live_broker = text_field("MQTT broker", value=store.mqtt_broker,
                                      hint_text="host:port, e.g. broker.hivemq.com:1883")
        if old is not None:
            for k in ("user", "desc", "other", "photo", "cause", "notes", "repair", "node_id",
                      "node_name", "node_zone", "ph_min", "ph_max", "turb", "seed", "live_broker"):
                getattr(self, k).value = getattr(old, k).value
            self.other.visible = old.other.visible


async def main(page: ft.Page):
    page.title = "TIRTHA - Water Monitoring"
    page.padding = 0
    if os.environ.get("TIRTHA_PREVIEW"):  # desktop/web preview only; the APK uses FontManifest
        page.fonts = {"Inter": "fonts/Inter-Regular.ttf", "JetBrains Mono": "fonts/JetBrainsMono-Regular.ttf"}
    page.theme = _theme(U.LIGHT)
    page.dark_theme = _theme(U.DARK)
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = P.bg
    anim.attach(page)

    store = TirthaStore(export_dir=_export_dir())
    share = ft.Share()
    F = Fields(store)

    state = {"user": None, "tab": "overview", "window": "Hourly", "selected_node": None,
             "complaint": "Cloudy water", "scenario": None, "dark": False, "first": True}
    live = {"tiles": [], "hero": None, "metrics": None, "charts": []}

    stage = ft.Column(spacing=S16, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    action_bar = ft.Container(visible=False, offset=ft.Offset(0, 0),
                              animate_offset=ft.Animation(320, U.SPRING))

    # ------------------------------------------------------------------
    # Feedback
    # ------------------------------------------------------------------
    def notify(msg: str, error: bool = False, share_path: Optional[Path] = None, rerender: bool = True) -> None:
        action = on_action = None
        if share_path is not None:
            action = "Share"

            async def _share(e):
                try:
                    await share.share_files([ft.ShareFile.from_path(str(share_path))], subject=share_path.name)
                except Exception as ex:  # device specific
                    notify(f"Couldn't open the share sheet: {ex}", error=True)

            on_action = _share
        fg = "#FFFFFF" if P.name == "light" else "#2E3440"
        page.show_dialog(ft.SnackBar(
            content=txt(msg, SZ_BODY, tone=P.on_topbar if P.name == "light" else "#2E3440"),
            bgcolor=P.bad if error else P.topbar if P.name == "light" else P.accent,
            behavior=ft.SnackBarBehavior.FLOATING, action=action, on_action=on_action,
            duration=ft.Duration(seconds=6 if share_path else 4), show_close_icon=share_path is None,
        ))
        if rerender:
            render(False)

    def celebrate(title: str, message: str) -> None:
        """Peak-end moment: a badge that pops in, then dismisses itself."""
        mark = "#FFFFFF" if P.name == "light" else "#2E3440"
        badge = ft.Container(
            content=ic("check", 40, mark), width=80, height=80, border_radius=40, bgcolor=P.good,
            alignment=ft.Alignment(0, 0), scale=0.2 if anim.enabled else 1, rotate=-0.6 if anim.enabled else 0,
            animate_scale=ft.Animation(anim.ms(750), U.BOUNCY),
            animate_rotation=ft.Animation(anim.ms(500), U.SPRING),
        )
        dlg = ft.AlertDialog(
            modal=False, bgcolor=P.surface, shape=ft.RoundedRectangleBorder(radius=24),
            content=ft.Container(
                width=260, padding=S8,
                content=ft.Column([badge, title_text(title), txt(message, SZ_BODY, tone="muted",
                                  text_align=ft.TextAlign.CENTER)],
                                  spacing=S12, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER)),
        )
        page.show_dialog(dlg)
        render(False)

        async def _pop():
            await asyncio.sleep(0.06)
            badge.scale, badge.rotate = 1, 0
            try:
                page.update(badge)
            except Exception:
                pass
            await asyncio.sleep(1.5)
            try:
                page.pop_dialog()
            except Exception:
                pass

        page.run_task(_pop)

    def export_report(user: UserAccount) -> None:
        try:
            path = store.export_report_csv(user)
        except OSError as ex:
            notify(f"Couldn't save the report: {ex.strerror or ex}", error=True)
            return
        notify(f"Report saved as {path.name}", share_path=path)

    # ------------------------------------------------------------------
    # Login
    # ------------------------------------------------------------------
    def attempt_login(e=None) -> None:
        account = store.authenticate((F.user.value or "").strip(), F.password.value or "")
        if account is None:
            F.error.value = "That username and password don't match an active account."
            F.error.visible = True
            page.update()
            return
        F.error.value, F.error.visible, F.password.value = "", False, ""
        state["user"] = account
        if account.role == "household":
            state["tab"] = "overview"
        elif account.role == "engineer":
            state["tab"] = "network"
            vis = store.get_visible_nodes(account)
            state["selected_node"] = vis[0].node_id if vis else None
        else:
            state["tab"] = "nodes"
        render(True)

    def quick_fill(username: str, password: str) -> None:
        F.user.value, F.password.value = username, password
        attempt_login()

    F.password.on_submit = attempt_login
    F.user.on_submit = lambda e: F.password.focus()

    def demo_account_row(icon: str, role: str, username: str, password: str, detail: str) -> ft.Control:
        return subtle_row(
            ft.Row([U.icon_tile(icon, "accent"),
                    ft.Column([txt(role, SZ_BODY, bold=True, tone="ink"), caption(detail)], spacing=0, expand=True),
                    ic("chevron-right", 20, "muted")],
                   spacing=S12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            on_click=lambda e: quick_fill(username, password))

    def build_login_view() -> List[ft.Control]:
        hero = ft.Container(
            padding=S24, bgcolor=P.topbar, border_radius=U.R_CARD,
            content=ft.Column([
                ft.Container(content=ic("droplet", 32, "#88C0D0"), width=56, height=56, border_radius=16,
                             bgcolor="#3B4252", alignment=ft.Alignment(0, 0)),
                txt("TIRTHA", SZ_HERO, bold=True, tone="#ECEFF4"),
                txt("Water quality and pipeline monitoring for households, engineers and administrators.",
                    SZ_BODY, tone="#B7C1D1"),
            ], spacing=S12))
        mode = ("Sample data is on: readings are simulated for demonstration." if store.demo_mode else
                "Sensor nodes are offline, so readings show 0 until a node connects. "
                "You can turn on sample data after signing in.")
        sign_in = section("Sign in", [F.user, F.password, F.error], icon="log-in")
        demo = section("Demo accounts", [
            demo_account_row("house", "Household", "household1", "tirtha123", "Tap water quality, supply and reports"),
            demo_account_row("hard-hat", "Water engineer", "engineer1", "eng123", "Network, leak analysis, incidents"),
            demo_account_row("shield-check", "Administrator", "admin", "admin123", "Nodes, users, thresholds, simulation"),
            ft.Row([ic("info", 16, "muted"), caption(mode, expand=True)], spacing=S8,
                   vertical_alignment=ft.CrossAxisAlignment.START),
        ], subtitle="Tap one to sign in", spacing=S8)
        return [hero, sign_in, demo, caption(f"Version {APP_VERSION}", text_align=ft.TextAlign.CENTER)]

    # ------------------------------------------------------------------
    # Chrome
    # ------------------------------------------------------------------
    def on_demo_toggle(e) -> None:
        if bool(e.control.value):
            store.enable_demo_mode(None, int(F.seed.value) if (F.seed.value or "").isdigit() else None)
            notify("Sample data on. Readings are simulated.")
        else:
            store.apply_disconnected_state()
            notify("Sample data off. All sensor readings reset to 0.")

    def on_logout(e=None) -> None:
        state["user"] = None
        render(True)

    def set_dark(dark: bool) -> None:
        nonlocal F
        state["dark"] = dark
        U.set_palette(dark)
        page.theme_mode = ft.ThemeMode.DARK if dark else ft.ThemeMode.LIGHT
        page.bgcolor = P.bg
        F = Fields(store, F)
        F.password.on_submit = attempt_login
        F.user.on_submit = lambda e: F.password.focus()
        render(True)

    def set_reduce(on: bool) -> None:
        anim.enabled = not on
        anim.cancel_all()
        U.reset_pool()
        render(False)

    def menu_item(icon: str, label: str, on_click) -> ft.PopupMenuItem:
        return ft.PopupMenuItem(
            content=ft.Row([ic(icon, 20, "ink"), txt(label, SZ_BODY, tone="ink")], spacing=S12),
            on_click=on_click)

    def build_appbar(user: UserAccount) -> ft.AppBar:
        menu = ft.PopupMenuButton(
            content=ft.Container(content=ic("ellipsis-vertical", 24, P.on_topbar), width=48, height=48,
                                 alignment=ft.Alignment(0, 0)),
            bgcolor=P.surface, tooltip="Display and account",
            items=[
                menu_item("sun" if state["dark"] else "moon",
                          "Light theme" if state["dark"] else "Dark theme", lambda e: set_dark(not state["dark"])),
                menu_item("zap", "Reduce motion: " + ("off" if anim.enabled else "on"),
                          lambda e: set_reduce(anim.enabled)),
                menu_item("log-out", "Sign out", on_logout),
            ])
        return ft.AppBar(
            bgcolor=P.topbar, toolbar_height=64, title_spacing=S16, elevation_on_scroll=0,
            title=ft.Row([
                ic("droplet", 24, "#88C0D0"),
                ft.Column([txt("TIRTHA", SZ_TITLE, bold=True, tone=P.on_topbar),
                           txt(f"{user.display_name}, {ROLE_LABELS.get(user.role, user.role)}", SZ_CAP,
                               tone=P.on_topbar_muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                          spacing=0, tight=True)], spacing=S12),
            actions=[menu, ft.Container(width=S4)])

    def build_data_mode_strip() -> ft.Control:
        on = store.demo_mode
        fg = "accent" if on else "warn"
        return ft.Container(
            padding=ft.Padding.only(left=S16, right=S8, top=S8, bottom=S8), border_radius=R_FIELD,
            bgcolor=P.accent_tint if on else P.warn_t, border=ft.Border.all(1, P.line),
            content=ft.Row([
                ic("flask-conical" if on else "wifi-off", 20, fg),
                ft.Column([txt("Sample data" if on else "Sensors offline", SZ_BODY, bold=True, tone="ink"),
                           caption("Simulated readings for demonstration" if on else
                                   "Readings show 0 until a node connects", tone="body")],
                          spacing=0, expand=True),
                ft.Switch(value=on, active_color=P.accent, on_change=on_demo_toggle, tooltip="Show sample data"),
            ], spacing=S12, vertical_alignment=ft.CrossAxisAlignment.CENTER))

    def on_nav_change(e) -> None:
        user = state["user"]
        if user is None:
            return
        tabs = TABS.get(user.role, [])
        idx = int(e.control.selected_index)
        if 0 <= idx < len(tabs):
            old = [t[0] for t in tabs].index(state["tab"]) if state["tab"] in [t[0] for t in tabs] else idx
            state["tab"] = tabs[idx][0]
            render(True, direction=(idx > old) - (idx < old))

    def build_navbar(user: UserAccount) -> ft.NavigationBar:
        tabs = TABS.get(user.role, [])
        keys = [t[0] for t in tabs]
        sel = keys.index(state["tab"]) if state["tab"] in keys else 0
        return ft.NavigationBar(
            selected_index=sel, bgcolor=P.surface, indicator_color=P.accent_tint, shadow_color=P.shadow,
            elevation=0 if P.name == "dark" else 6, on_change=on_nav_change,
            destinations=[ft.NavigationBarDestination(icon=ic(icon, 24, "muted"),
                                                      selected_icon=ic(icon, 24, "accent"), label=label)
                          for _, label, icon in tabs])

    def heading(text: str, sub: Optional[str] = None, size: int = SZ_HERO) -> ft.Control:
        items: List[ft.Control] = [txt(text, size, bold=True, tone="ink")]
        if sub:
            items.append(caption(sub))
        return ft.Column(items, spacing=S4)

    def pinned(label: str, icon: str, on_click, kind: str = "primary") -> ft.Control:
        action_bar.content = ft.Container(
            content=ft.Row([button(label, on_click, icon, kind, expand=True)]),
            padding=ft.Padding.symmetric(horizontal=S16, vertical=S12), bgcolor=P.bg,
            border=ft.Border(top=ft.BorderSide(1, P.line)))
        if not action_bar.visible and anim.enabled:
            action_bar.offset = ft.Offset(0, 1)
            state["bar_in"] = True
        action_bar.visible = True
        return action_bar

    # ------------------------------------------------------------------
    # Household
    # ------------------------------------------------------------------
    def set_window(win: str) -> None:
        state["window"] = win
        render(True)

    def pick_complaint(label: str) -> None:
        state["complaint"] = label
        F.other.visible = label == "Other"
        render(False)

    def send_complaint(user: UserAccount) -> None:
        if not (F.desc.value or "").strip():
            F.desc.error_text = "Describe what you noticed before sending."
            page.update()
            return
        category = state["complaint"]
        if category == "Other":
            category = (F.other.value or "").strip() or "Other"
        F.desc.error_text = None
        comp = store.submit_complaint(user, category, F.desc.value or "", F.photo.value or "")
        if comp is None:
            notify("The complaint couldn't be sent. Check the description and try again.", error=True)
            return
        F.desc.value = F.photo.value = F.other.value = ""
        celebrate("Complaint sent", f"{comp.complaint_id} is with your zone engineer.")

    def build_household(user: UserAccount, tick: bool) -> List[ft.Control]:
        hh = store.get_household_for_user(user)
        nodes = store.get_visible_nodes(user)
        node = nodes[0] if nodes else None
        if hh is None or node is None:
            return [empty_state("cloud-off", "No monitoring node is assigned to your household yet.")]
        r = node.reading_or_zero()
        connected = node.connected
        th = store.thresholds
        node_status = evaluate_node_status(node, th)
        tab = state["tab"]

        if tab == "overview":
            supplying = connected and r.flow_rate > 0.5
            last = node.last_seen.strftime("%d %b %Y, %H:%M") if node.last_seen else "No data received yet"
            fg, tint = status_style(node_status)
            headline = {"Normal": "Water readings look normal", "Attention Required": "Some readings need attention",
                        "Warning": "Some readings need attention", "Abnormal Reading": "Abnormal readings detected",
                        "Critical": "Abnormal readings detected"}.get(node_status, "No live data from your sensor")
            hero = U.pooled("hero", lambda: _Hero())
            hero.set(node_status, headline, supplying, last)
            specs = [
                ("ph", "flask-conical", "pH", store.units["ph"], 2, r.ph, r.ph / 14.0),
                ("turbidity", "waves", "Turbidity", store.units["turbidity"], 2, r.turbidity, r.turbidity / 10.0),
                ("temperature", "thermometer", "Temperature", store.units["temperature"], 1, r.temperature,
                 r.temperature / 50.0),
                ("flow_rate", "gauge", "Flow rate", store.units["flow_rate"], 1, r.flow_rate, r.flow_rate / 25.0),
            ]
            tiles = []
            for key, icon, label, unit, dec, val, prog in specs:
                t = sensor_tile(key, icon, label, unit, dec)
                st = evaluate_parameter_status(key, val, connected, th)
                t.set(val, st, prog if connected else 0.0, connected, animate=tick)
                tiles.append(t)
            live["tiles"] = [t.value_text for t in tiles] + [t.bar_fill for t in tiles]
            live["hero"] = hero
            return [
                heading(hh.name, hh.address, SZ_TITLE),
                hero.control,
                ft.Row([tiles[0].control, tiles[1].control], spacing=S12),
                ft.Row([tiles[2].control, tiles[3].control], spacing=S12),
                card(ft.Column([info_row("Household ID", hh.household_id, True),
                                info_row("Sensor node", node.node_id, True)], spacing=S8), padding=S16),
                ft.Container(
                    padding=S16, border_radius=U.R_ROW, bgcolor=P.subtle,
                    content=ft.Row([ic("info", 20, "muted"), caption(SAFETY_DISCLAIMER, tone="body", expand=True)],
                                   spacing=S12, vertical_alignment=ft.CrossAxisAlignment.START)),
            ]

        if tab == "supply":
            wins = ft.Row([choice_chip("win", w, state["window"] == w, lambda e, win=w: set_window(win))
                           for w in ("Hourly", "Daily", "Weekly", "Monthly")], spacing=S8)
            series = store.get_history_series(node.node_id, state["window"])
            chart = bar_chart_card(f"Turbidity, {state['window'].lower()}",
                                   f"Measured in {store.units['turbidity']}. Lower is clearer.", series,
                                   grow_in=not tick)
            live["charts"] = [chart]
            est = round(r.flow_rate * 45.0, 1) if connected else 0.0
            notifs = [n for n in store.notifications
                      if n.target_role in ("all", "household") and n.household_id in (None, hh.household_id)]
            rows = [subtle_row(ft.Column([txt(n.title, SZ_BODY, bold=True, tone="ink"),
                                          caption(n.message, tone="body")], spacing=S4), accent=P.accent)
                    for n in notifs[:5]]
            return [
                heading("Supply", f"Sensor node {node.node_id}"), wins, chart.control,
                stat_strip("Water supply today", [
                    ("Status", "Online" if connected else "Offline", "good" if connected else "idle"),
                    ("Supply time", "4h 15m" if connected else "0 min", "ink"),
                    ("Est. usage", f"{est:.0f} L", "accent")]),
                section("Notices", rows or [empty_state("bell-off", "No notices for your area.")],
                        subtitle="From your water department", icon="megaphone", spacing=S8),
            ]

        # reports
        mine = [c for c in store.complaints if c.household_id == hh.household_id]
        rows = []
        for c in mine:
            pill = c.status if c.status in ("Normal", "Warning") else "Attention Required"
            rows.append(subtle_row(ft.Column([
                ft.Row([txt(c.category, SZ_BODY, bold=True, tone="ink", expand=True), status_pill(pill)],
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                txt(c.description, SZ_BODY, tone="body"),
                caption(f"{c.complaint_id}   Status: {c.status}")], spacing=S4)))
        tiles = [icon_tile_option("type", lbl, icon, state["complaint"] == lbl, lambda e, l=lbl: pick_complaint(l))
                 for lbl, icon in COMPLAINT_TYPES]
        grid = ft.Row(tiles, spacing=S8, run_spacing=S8, wrap=True)
        pinned("Send complaint", "send", lambda e: send_complaint(user))
        return [
            heading("Reports", "Tell your zone engineer about a water problem"),
            section("What's wrong?", [grid, F.other, F.desc, F.photo], subtitle="Pick the closest type",
                    icon="message-square-warning"),
            section("Your complaints", rows or [empty_state("inbox", "You haven't sent any complaints.")],
                    subtitle=f"{len(rows)} sent" if rows else None, icon="history", spacing=S8),
            section("Water quality report", [
                caption("A CSV file with your node's latest readings and the safety note. "
                        "You can share it after it's saved."),
                button("Download CSV report", lambda e: export_report(user), "download", "outline")],
                    icon="file-text"),
        ]

    # ------------------------------------------------------------------
    # Engineer
    # ------------------------------------------------------------------
    def toggle_node(node_id: str, connected: bool, actor: str) -> None:
        store.set_node_connected(node_id, connected, actor)
        notify(f"Node {node_id} is now {'online' if connected else 'offline, readings reset to 0'}.")

    def ack_alert(user: UserAccount, alert_id: str) -> None:
        store.acknowledge_alert(user, alert_id)
        notify(f"Alert {alert_id} acknowledged.")

    def advance_incident(user: UserAccount, incident_id: str, status: str) -> None:
        store.update_incident(user, incident_id, status, F.cause.value or "", F.notes.value or "",
                              F.repair.value or "")
        if status == "Verified":
            celebrate("Repair verified", f"Incident {incident_id} is closed.")
        else:
            notify(f"Incident {incident_id} moved to {status}.")

    def select_node(nid: str) -> None:
        state["selected_node"] = nid
        render(False)

    def build_engineer(user: UserAccount, tick: bool) -> List[ft.Control]:
        nodes = store.get_visible_nodes(user)
        conns = store.get_visible_connections(user)
        findings = store.get_differential_findings(user)
        alerts = store.get_visible_alerts(user)
        incidents = store.get_visible_incidents(user)
        statuses = [evaluate_node_status(n, store.thresholds) for n in nodes]
        online = sum(1 for n in nodes if n.connected)
        normal = sum(1 for s in statuses if s == "Normal")
        warn = sum(1 for s in statuses if s in ("Warning", "Attention Required"))
        crit = sum(1 for s in statuses if s in ("Critical", "Abnormal Reading"))
        active = sum(1 for i in incidents if i.status not in ("Resolved", "Verified"))
        tab = state["tab"]
        out: List[ft.Control] = []

        if tab == "network":
            out.append(heading("Network", "Live status of the nodes in your zone"))
            out.append(stat_strip("Nodes", [("Total", str(len(nodes)), "ink"), ("Online", str(online), "good"),
                                            ("Offline", str(len(nodes) - online), "idle"),
                                            ("Critical", str(crit), "bad")]))
            sel = store.nodes.get(state["selected_node"] or "")
            if sel:
                sr = sel.reading_or_zero()
                neighbors = [f"{c.from_node_id[-4:]} to {c.to_node_id[-4:]}" for c in conns
                             if sel.node_id in (c.from_node_id, c.to_node_id)]
                ms = []
                for key, lbl, dec, val in (("m_ph", "pH", 2, sr.ph), ("m_ntu", "NTU", 2, sr.turbidity),
                                           ("m_c", "deg C", 1, sr.temperature), ("m_f", "L/min", 1, sr.flow_rate)):
                    m = mini_metric(key, lbl, dec)
                    m.set(val if sel.connected else 0.0, animate=tick)
                    ms.append(m)
                live["metrics"] = [m.value_text for m in ms]
                out.append(section(
                    sel.name,
                    [ft.Row([m.control for m in ms], spacing=S8),
                     info_row("Location", f"{sel.latitude:.4f}, {sel.longitude:.4f}", True),
                     info_row("Sensor health", str(sel.sensor_health)),
                     info_row("Calibration due", str(sel.calibration_due)),
                     info_row("Connected pipes", ", ".join(neighbors) or "None"),
                     button("Disconnect node" if sel.connected else "Bring node online",
                            lambda e, nid=sel.node_id, nxt=not sel.connected: toggle_node(nid, nxt, user.username),
                            "power", "danger" if sel.connected else "primary")],
                    subtitle=f"{sel.node_id}, zone {sel.zone_id}", icon="radio-tower",
                    trailing=status_pill(evaluate_node_status(sel, store.thresholds))))
            out.append(pipeline_topology_card(nodes, conns, findings, store.thresholds,
                                              state["selected_node"], select_node))
            return out

        if tab == "analysis":
            out.append(heading("Analysis", "Compares upstream and downstream readings on each pipe"))
            out.append(stat_strip("Node status", [("Normal", str(normal), "good"), ("Warning", str(warn), "warn"),
                                                  ("Critical", str(crit), "bad"),
                                                  ("Findings", str(len(findings)), "ink")]))
            if not findings:
                if online == 0:
                    out.append(empty_state("wifi-off", "All nodes are offline, so there's nothing to compare.",
                                           "Turn on sample data", lambda e: _enable_sample()))
                else:
                    out.append(empty_state("circle-check", "No unusual changes between upstream and downstream nodes."))
                return out
            for seg in findings:
                out.append(section(
                    f"{seg.upstream_node_id[-4:]} to {seg.downstream_node_id[-4:]}",
                    [info_row("Pipeline", seg.pipeline_name), info_row("Confidence", str(seg.confidence)),
                     info_row("Parameters", ", ".join(seg.affected_parameters)),
                     body_text(seg.reasoning),
                     subtle_row(ft.Row([ic("wrench", 20, "accent"),
                                        txt(seg.recommended_action, SZ_BODY, tone="ink", expand=True)],
                                       spacing=S8, vertical_alignment=ft.CrossAxisAlignment.START),
                                accent=P.accent)],
                    subtitle="Suspected problem segment", icon="triangle-alert",
                    trailing=status_pill(seg.severity), border_color=status_style(seg.severity)[0]))
            return out

        out.append(heading("Incidents", "Alerts and repairs in your zone"))
        out.append(stat_strip("Workload", [("Alerts", str(len(alerts)), "ink"),
                                           ("Pending", str(sum(1 for a in alerts if not a.acknowledged)), "warn"),
                                           ("Open", str(active), "accent"),
                                           ("Closed", str(len(incidents) - active), "good")]))
        arows = []
        for a in alerts[:6]:
            done = ft.Row([ic("check", 16, "good"), txt("Acknowledged", SZ_CAP, bold=True, tone="good")],
                          spacing=S4, tight=True)
            arows.append(subtle_row(ft.Column([
                ft.Row([txt(a.target_label, SZ_BODY, bold=True, tone="ink", expand=True), status_pill(a.severity)],
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                txt(f"{a.parameter}: {a.observed_value} (expected {a.baseline_or_threshold})", SZ_BODY, tone="body"),
                caption(a.recommended_action),
                ft.Row([caption(f"{a.alert_id}, {a.confidence} confidence", expand=True),
                        done if a.acknowledged else ft.TextButton(
                            content=txt("Acknowledge", SZ_BODY, bold=True, tone="accent"), height=44,
                            on_click=lambda e, aid=a.alert_id: ack_alert(user, aid))],
                       vertical_alignment=ft.CrossAxisAlignment.CENTER)], spacing=S4),
                accent=status_style(a.severity)[0]))
        out.append(section("Alerts", arows or [empty_state("bell-off", "No alerts in your zone.")],
                           subtitle="Newest first" if arows else None, icon="bell", spacing=S8))
        irows = []
        for inc in incidents[:4]:
            steps = ft.Row([choice_chip(f"inc{inc.incident_id}", lbl, inc.status == full,
                                        lambda e, iid=inc.incident_id, s=full: advance_incident(user, iid, s))
                            for lbl, full in STAGES], spacing=S8)
            irows.append(subtle_row(ft.Column([
                ft.Row([txt(inc.title, SZ_BODY, bold=True, tone="ink", expand=True), status_pill(inc.severity)],
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                caption(f"{inc.incident_id} at {inc.node_or_segment}   Now: {inc.status}"),
                info_row("Before", inc.before_summary or "Not recorded"),
                info_row("After", inc.after_summary or "Waiting for repair check"),
                steps], spacing=S8)))
        out.append(section(
            "Incident workflow",
            [caption("Fill in what you found, then tap the stage the incident has reached."),
             F.cause, F.notes, F.repair, *(irows or [empty_state("clipboard-list", "No open incidents in your zone.")])],
            icon="hard-hat"))
        return out

    # ------------------------------------------------------------------
    # Admin
    # ------------------------------------------------------------------
    def _enable_sample() -> None:
        if store.live_mode:
            store.disable_live_mode()
        store.enable_demo_mode()
        notify("Sample data on. Readings are simulated.")

    def toggle_user(admin: UserAccount, name: str) -> None:
        if store.admin_toggle_user(admin, name):
            notify(f"Updated account status for {name}.")
        else:
            notify("You can't disable the account you're signed in with.", error=True)

    def read_seed() -> Optional[int]:
        raw = (F.seed.value or "").strip()
        if raw.isdigit() and int(raw) > 0:
            return int(raw)
        notify("Enter a whole number for the seed, for example 4821.", error=True)
        return None

    def apply_scenario(key: str, live_start: bool = False) -> None:
        seed = read_seed()
        if seed is None:
            return
        state["scenario"] = key
        if not store.demo_mode:
            if store.live_mode:
                store.disable_live_mode()
            store.enable_demo_mode(key, seed)
            if live_start:
                store.sim_configure(key, seed, live=True)
        else:
            store.sim_configure(key, seed, live=live_start)
        label = sim.SCENARIOS.get(key, key)
        detail = store.sim_status().get("detail") or "everyday blips only"
        notify(f"{label}, seed {seed}: {detail}" if not live_start
               else f"{label} started now: {detail}. Watch the Analysis tab.")

    def new_seed() -> None:
        F.seed.value = str(random.randint(1000, 99999))
        page.update(F.seed)

    def build_sim_card() -> ft.Control:
        stt = store.sim_status()
        current = state["scenario"] or stt["scenario"]
        rows = [ft.Row([choice_chip("sim", lbl, current == key and store.demo_mode,
                                    lambda e, k=key: apply_scenario(k)) for key, lbl in row], spacing=S8)
                for row in SCENARIO_ROWS]
        if store.demo_mode:
            detail = stt.get("detail") or "Typical day, everyday blips only"
            status = f"Seed {stt['seed']}: {detail}"
        else:
            status = "Sample data is off. Pick a scenario to start it."
        return section("Simulation", [
            caption("Readings follow daily demand, pipe flow and event formulas. The same seed gives the same data."),
            *rows,
            ft.Row([F.seed, icon_button("dices", lambda e: new_seed(), "accent", "New seed")], spacing=S8,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            button("Start event now", lambda e: apply_scenario(current if current not in ("typical", None) else "random", True),
                   "play", "tonal"),
            subtle_row(txt(status, SZ_CAP, bold=True, tone="ink", mono=True)),
        ], subtitle="Random inputs for sample data", icon="sparkles")

    def toggle_live(on: bool) -> None:
        if on:
            broker = (F.live_broker.value or store.mqtt_broker).strip()
            store.enable_live_mode(broker=broker or None)
            notify(f"Live ESP mode on. Listening on {store.mqtt_broker} for registered nodes.")
        else:
            store.disable_live_mode()
            notify("Live ESP mode off.")
        state["tab"] = state.get("tab")
        render(False)

    def build_live_card() -> ft.Control:
        lst = store.live_status()
        if store.live_mode:
            age = lst["last_message_age_s"]
            if lst["nodes_reporting"]:
                names = ", ".join(n[-4:] for n in lst["nodes_reporting"])
                age_txt = f"{age:.0f}s ago" if age is not None else "just now"
                status = f"Live: {names} reporting, last message {age_txt}"
            elif not lst["socket_connected"]:
                status = f"Connecting to {lst['broker']}" + (f" ({lst['last_error']})" if lst["last_error"] else "...")
            else:
                status = f"Connected to {lst['broker']}. Waiting for a node to publish."
        else:
            status = "Live ESP mode is off. Flip it on once your ESP32 is publishing."
        return section("Live ESP (MQTT)", [
            caption("An ESP32 publishes JSON readings to this broker on "
                    f"{store.mqtt_topic_prefix}. No account needed for the public broker."),
            F.live_broker,
            ft.Row([
                ft.Switch(value=store.live_mode, active_color=P.accent, tooltip="Live ESP data",
                          on_change=lambda e: toggle_live(bool(e.control.value))),
                txt("Live ESP data", SZ_BODY, bold=True, tone="ink")],
                vertical_alignment=ft.CrossAxisAlignment.CENTER, spacing=S8),
            subtle_row(txt(status, SZ_CAP, bold=True, tone="ink", mono=True)),
        ], subtitle="Real sensor data over MQTT, instead of sample data", icon="radio-tower")

    def save_thresholds(user: UserAccount) -> None:
        try:
            lo, hi, tb = float(F.ph_min.value or 6.5), float(F.ph_max.value or 8.5), float(F.turb.value or 5.0)
        except ValueError:
            notify("Enter numbers only, for example 6.5.", error=True)
            return
        if not (0.0 <= lo < hi <= 14.0):
            notify("pH limits must be between 0 and 14, with the minimum below the maximum.", error=True)
            return
        if tb <= 0:
            notify("The turbidity limit must be greater than 0 NTU.", error=True)
            return
        if store.admin_update_thresholds(user, lo, hi, tb):
            notify("Alert thresholds saved.")
        else:
            notify("Only administrators can change thresholds.", error=True)

    def register_node(user: UserAccount) -> None:
        ok, msg = store.admin_register_node(
            user, (F.node_id.value or "").strip(), (F.node_name.value or "").strip(),
            (F.node_zone.value or "").strip() or "ZONE_A", "junction")
        if ok:
            F.node_id.value = F.node_name.value = ""
        notify(msg, error=not ok)

    def build_admin(user: UserAccount, tick: bool) -> List[ft.Control]:
        tab = state["tab"]
        if tab == "nodes":
            rows = []
            for n in store.nodes.values():
                rz = n.reading_or_zero()
                rows.append(subtle_row(ft.Row([
                    ft.Column([txt(n.name, SZ_BODY, bold=True, tone="ink", max_lines=1,
                                   overflow=ft.TextOverflow.ELLIPSIS),
                               caption(f"{n.node_id}, {n.zone_id}"),
                               txt(f"pH {rz.ph:.1f}  {rz.turbidity:.1f} NTU  {rz.flow_rate:.1f} L/min", SZ_CAP,
                                   tone="muted", mono=True)], spacing=S4, expand=True),
                    ft.Switch(value=n.connected, active_color=P.accent, tooltip="Node online",
                              on_change=lambda e, nid=n.node_id: toggle_node(nid, bool(e.control.value), user.username))],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    accent=P.good if n.connected else P.idle))
            online = sum(1 for n in store.nodes.values() if n.connected)
            pinned_ = None
            return [
                heading("Nodes", "Sensor connections"),
                section("Connections", rows or [empty_state("radio-tower", "No nodes registered yet.")],
                        subtitle=f"{online} of {len(store.nodes)} online", icon="radio-tower", spacing=S8),
                section("Add an ESP32 node", [
                    F.node_id, F.node_name, F.node_zone,
                    subtle_row(ft.Column([caption("MQTT topic"),
                                          txt(store.mqtt_topic_prefix, SZ_BODY, tone="ink", mono=True, selectable=True),
                                          caption("Broker"),
                                          txt(store.mqtt_broker, SZ_BODY, tone="ink", mono=True, selectable=True)],
                                         spacing=S4)),
                    button("Add node", lambda e: register_node(user), "circle-plus", "tonal")],
                        icon="circle-plus"),
            ]

        if tab == "users":
            urows = []
            for u in store.users.values():
                zones = ", ".join(u.assigned_zone_ids) or u.household_id or "All"
                urows.append(subtle_row(ft.Row([
                    ft.Column([txt(u.display_name, SZ_BODY, bold=True, tone="ink"),
                               caption(f"@{u.username}, {ROLE_LABELS.get(u.role, u.role)}"),
                               caption(f"Access: {zones}")], spacing=S4, expand=True),
                    ft.Column([ft.Switch(value=bool(u.active), active_color=P.accent,
                                         on_change=lambda e, name=u.username: toggle_user(user, name)),
                               caption("Active" if u.active else "Disabled",
                                       tone="good" if u.active else "muted")],
                              spacing=0, horizontal_alignment=ft.CrossAxisAlignment.CENTER)],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER)))
            zrows = [subtle_row(ft.Column([txt(f"{z.name} ({z.zone_id})", SZ_BODY, bold=True, tone="ink"),
                                           caption(z.description)], spacing=S4)) for z in store.zones.values()]
            prows = [ft.Row([ic("route", 20, "accent"), txt(c.pipeline_name, SZ_BODY, tone="ink", expand=True),
                             caption(f"{c.from_node_id[-4:]} to {c.to_node_id[-4:]}, {c.length_m:.0f} m")], spacing=S8)
                     for c in store.connections]
            return [
                heading("Users", "Accounts, zones and pipelines"),
                section("Accounts", urows, subtitle=f"{len(urows)} users", icon="users", spacing=S8),
                section("Zones", zrows or [empty_state("map", "No zones configured.")], icon="map", spacing=S8),
                section("Pipelines", prows or [empty_state("route", "No pipelines configured.")], icon="route",
                        spacing=S12),
            ]

        log = [ft.Container(
            padding=ft.Padding.symmetric(vertical=S8), border=ft.Border(bottom=ft.BorderSide(1, P.line)),
            content=ft.Column([
                ft.Row([txt(a.action.replace("_", " ").capitalize(), SZ_BODY, bold=True, tone="ink", expand=True),
                        caption(a.timestamp.strftime("%H:%M:%S"))]),
                caption(f"{a.actor} ({a.role}): {a.details}")], spacing=S4)) for a in store.audit_logs[:12]]
        pinned("Save thresholds", "save", lambda e: save_thresholds(user))
        return [
            heading("Settings", "Alerts, simulation and logs"),
            build_live_card(),
            build_sim_card(),
            section("Alert thresholds", [ft.Row([F.ph_min, F.ph_max], spacing=S12), F.turb],
                    subtitle="Readings outside these limits raise alerts", icon="sliders-horizontal"),
            section("System report", [caption("CSV of every node's latest readings."),
                                      button("Download system CSV", lambda e: export_report(user), "download",
                                             "outline")], icon="file-text"),
            section("Activity log", log or [empty_state("clipboard-list", "No activity yet.")],
                    subtitle="Latest 12 actions", icon="history", spacing=0),
        ]

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------
    def compose(tick: bool) -> List[ft.Control]:
        user = state["user"]
        action_bar.visible = False
        live.update(tiles=[], hero=None, metrics=None, charts=[])
        if user is None:
            page.appbar = None
            page.navigation_bar = None
            ctrls = build_login_view()
            pinned("Sign in", "log-in", attempt_login)
            return ctrls
        page.appbar = build_appbar(user)
        page.navigation_bar = build_navbar(user)
        ctrls: List[ft.Control] = [build_data_mode_strip()]
        if user.role == "household":
            ctrls += build_household(user, tick)
        elif user.role == "engineer":
            ctrls += build_engineer(user, tick)
        else:
            ctrls += build_admin(user, tick)
        ctrls.append(ft.Container(height=S8))
        return ctrls

    def render(switch: bool = False, tick: bool = False, direction: int = 0) -> None:
        """switch=True plays the screen entrance: each block slides in from the
        side you navigated towards and settles with a staggered, decelerating
        curve (M3 emphasized), ~250-330 ms in total. Ticks update in place."""
        page.bgcolor = P.bg
        entering = switch and anim.enabled and not tick
        anim.entering = entering
        ctrls = compose(tick)
        anim.entering = False
        if entering:
            dx, dy = 0.12 * direction, (0.0 if direction else 0.06)
            start = 1 if state["user"] is not None else 0  # the data strip stays put
            for i, c in enumerate(ctrls[start:]):
                d = min(330, 200 + 35 * i)
                c.opacity, c.offset = 0, ft.Offset(dx, dy)
                c.animate_opacity = ft.Animation(int(d * 0.7), ft.AnimationCurve.EASE_OUT)
                c.animate_offset = ft.Animation(d, U.EMPH)
        stage.controls = ctrls
        page.update()
        if entering or state.pop("bar_in", False):
            def show():
                for c in ctrls:
                    c.opacity, c.offset = 1, ft.Offset(0, 0)
                action_bar.offset = ft.Offset(0, 0)
                anim.update(*ctrls, action_bar)
            anim.later(0.03, show)
        if live["charts"] and not tick:
            charts = list(live["charts"])
            anim.later(0.12, lambda: [c.grow() for c in charts])

    async def demo_loop():
        while True:
            await asyncio.sleep(4 if store.demo_mode else 2)
            if state["user"] is None or state["user"].role == "x":
                continue
            if store.demo_mode:
                store.step_demo_tick()
                render(False, tick=True)
            elif store.live_mode:
                store.live_tick()
                render(False, tick=True)

    page.add(ft.SafeArea(expand=True, content=ft.Column([
        ft.Column([ft.Container(padding=ft.Padding.only(left=S16, right=S16, top=S16, bottom=S16),
                                content=stage)], expand=True, scroll=ft.ScrollMode.AUTO),
        action_bar], spacing=0, expand=True)))
    render(True)
    page.run_task(demo_loop)


class _Hero:
    """Status banner that cross-fades its colour as the status changes."""

    def __init__(self) -> None:
        self.icon_box = ft.Container(width=24, height=24)
        self.status = txt("", SZ_BODY, bold=True, tone="ink")
        self.headline = txt("", SZ_TITLE, bold=True, tone="ink")
        self.supply_icon = ft.Container(width=20, height=20)
        self.supply = txt("", SZ_BODY, bold=True, tone="ink")
        self.last = caption("", tone="ink")
        self.control = ft.Container(
            padding=20, border_radius=U.R_CARD, animate=anim.animation(U.LONG),
            content=ft.Column([
                ft.Row([self.icon_box, self.status], spacing=S8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.headline,
                ft.Row([self.supply_icon, self.supply], spacing=S8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.last], spacing=S8))

    def set(self, status: str, headline: str, supplying: bool, last: str) -> None:
        fg, tint = status_style(status)
        kind = U.status_kind(status)
        if self.status.value and self.status.value != status:
            anim.later(0.0, lambda: anim.pulse(self.control, 1.03))
        icon = "circle-check" if kind == "good" else "circle-alert" if kind in ("warn", "bad") else "cloud-off"
        self.control.bgcolor = tint
        self.control.border = ft.Border.all(1, fg)
        self.icon_box.content = ic(icon, 24, fg)
        self.status.value, self.status.color = status, fg
        self.headline.value, self.headline.color = headline, P.ink
        self.supply_icon.content = ic("waves" if supplying else "droplet-off", 20, "ink")
        self.supply.value = "Water supply is on" if supplying else "No supply right now"
        self.supply.color = P.ink
        self.last.value, self.last.color = f"Last update: {last}", P.body


if __name__ == "__main__":
    ft.run(main)
