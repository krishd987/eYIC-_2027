"""TIRTHA UI kit: Nord palette (light and dark), one type scale, 8-point spacing,
1.15 px Lucide icons, and the small animation engine used by the screens."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import flet as ft

from icons_data import ICONS
from tirtha_core import (
    MonitoringNode,
    PipelineConnection,
    SuspectedSegment,
    ThresholdConfig,
    evaluate_node_status,
)

# ---------------------------------------------------------------------------
# Palette. 60 % neutral (bg, surface), 30 % ink (text, top bar), 10 % accent.
# Status colours are separate and only ever mean status. Every text pair
# is at least 4.5:1.
# ---------------------------------------------------------------------------
LIGHT = dict(
    name="light", bg="#E5E9F0", surface="#F4F6FA", subtle="#E9EDF3", field="#FFFFFF",
    line="#D8DEE9", ink="#2E3440", body="#3B4252", muted="#4C566A",
    accent="#45698F", on_accent="#FFFFFF", accent_tint="#E3EBF3",
    topbar="#2E3440", on_topbar="#ECEFF4", on_topbar_muted="#B7C1D1",
    good="#34703D", good_t="#E8F1E4", warn="#7F5B0C", warn_t="#FBF2D9",
    bad="#9C3A45", bad_t="#F7E3E5", idle="#4C566A", idle_t="#DDE2EB",
    bar_good="#34703D", bar_warn="#A8730F", bar_bad="#9C3A45",
    shadow="#2E3440", shadow_a=0.10, track="#D8DEE9",
)
DARK = dict(
    name="dark", bg="#2E3440", surface="#3B4252", subtle="#434C5E", field="#2E3440",
    line="#4C566A", ink="#ECEFF4", body="#D8DEE9", muted="#B9C3D2",
    accent="#8FC4D4", on_accent="#2E3440", accent_tint="#36505C",
    topbar="#272C36", on_topbar="#ECEFF4", on_topbar_muted="#B9C3D2",
    good="#B4CE9C", good_t="#38463E", warn="#EBCB8B", warn_t="#4E4A3A",
    bad="#F2A3AB", bad_t="#4F3A42", idle="#C0C9D8", idle_t="#4C566A",
    bar_good="#A3BE8C", bar_warn="#EBCB8B", bar_bad="#E2848E",
    shadow="#000000", shadow_a=0.0, track="#4C566A",
)


class Palette:
    def apply(self, values: dict) -> None:
        self.__dict__.update(values)


P = Palette()
P.apply(LIGHT)


def set_palette(dark: bool) -> None:
    P.apply(DARK if dark else LIGHT)
    reset_pool()


# ---------------------------------------------------------------------------
# Type scale: four sizes, two weights, Inter for text, JetBrains Mono for numbers
# ---------------------------------------------------------------------------
SZ_CAP, SZ_BODY, SZ_TITLE, SZ_HERO = 12, 14, 18, 28
FONT, MONO = "Inter", "JetBrains Mono"

# 8-point spacing
S4, S8, S12, S16, S24, S32 = 4, 8, 12, 16, 24, 32
R_CARD, R_ROW, R_FIELD = 24, 16, 16
MIN_TAP = 48


def tone_color(tone: Optional[str]) -> str:
    if tone and tone.startswith("#"):
        return tone
    return getattr(P, tone or "body")


def txt(value, size: int = SZ_BODY, bold: bool = False, tone: str = "body",
        mono: bool = False, **kw) -> ft.Text:
    return ft.Text(
        str(value),
        size=size,
        weight=ft.FontWeight.W_700 if bold else ft.FontWeight.W_400,
        color=tone_color(tone),
        font_family=MONO if mono else FONT,
        **kw,
    )


def title_text(value: str, size: int = SZ_TITLE) -> ft.Text:
    return txt(value, size, bold=True, tone="ink")


def body_text(value: str, **kw) -> ft.Text:
    return txt(value, SZ_BODY, **kw)


def caption(value: str, tone: str = "muted", **kw) -> ft.Text:
    return txt(value, SZ_CAP, tone=tone, **kw)


# ---------------------------------------------------------------------------
# Icons (Lucide, ISC licence) drawn with a 1.15 px stroke
# ---------------------------------------------------------------------------
STROKE = 1.15
_svg_cache: Dict[Tuple[str, str], bytes] = {}


ASSET_DIR = Path(os.environ.get("FLET_ASSETS_DIR") or Path(__file__).resolve().parent / "assets")
ICON_DIR = "icons"
USED_ICONS: set = set()  # (name, colour) pairs, collected for the build step
_file_ok: Dict[str, bool] = {}


def icon_svg(name: str, color: str) -> bytes:
    inner = ICONS.get(name, ICONS["circle-dot"])
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{STROKE}" stroke-linecap="round" '
        f'stroke-linejoin="round">{inner}</svg>'
    ).encode()


def icon_rel(name: str, color: str) -> str:
    return f"{ICON_DIR}/{name}_{color.lstrip('#').lower()}.svg"


def ic(name: str, size: int = 24, tone: str = "ink", **kw) -> ft.Image:
    """Icon from a pre-rendered asset file, so nothing heavy crosses the wire on
    every screen change. Falls back to inline SVG bytes if the file is missing."""
    color = tone_color(tone)
    USED_ICONS.add((name, color))
    rel = icon_rel(name, color)
    ok = _file_ok.get(rel)
    if ok is None:
        ok = not os.environ.get("TIRTHA_ICON_BYTES") and (ASSET_DIR / rel).is_file()
        _file_ok[rel] = ok
    if ok:
        return ft.Image(src=rel, width=size, height=size, gapless_playback=True, **kw)
    key = (name, color)
    data = _svg_cache.get(key)
    if data is None:
        data = _svg_cache[key] = icon_svg(name, color)
    return ft.Image(src=data, width=size, height=size, **kw)


# ---------------------------------------------------------------------------
# Status colours
# ---------------------------------------------------------------------------
_KIND = {
    "Normal": "good", "Verified": "good", "Resolved": "good", "Active": "good", "Online": "good",
    "Attention Required": "warn", "Warning": "warn", "Medium": "warn", "New": "warn",
    "Under Review": "warn",
    "Abnormal Reading": "bad", "Critical": "bad", "High": "bad",
    "Data Unavailable": "idle", "Offline": "idle", "Low": "idle",
}


def status_kind(status: str) -> str:
    return _KIND.get(status, "idle")


def status_style(status: str) -> Tuple[str, str]:
    kind = status_kind(status)
    return getattr(P, kind), getattr(P, kind + "_t")


def bar_color(kind: str) -> str:
    return getattr(P, "bar_" + kind, P.idle)


# ---------------------------------------------------------------------------
# Animation engine
# ---------------------------------------------------------------------------
# Material 3 motion tokens (ms). Expressive = springy overshoot on settle.
SHORT, MEDIUM, LONG = 150, 250, 350
EMPH = ft.AnimationCurve.EASE_OUT_QUINT        # ~ M3 emphasized decelerate
SPRING = ft.AnimationCurve.EASE_OUT_BACK       # expressive settle with overshoot
BOUNCY = ft.AnimationCurve.ELASTIC_OUT


class Animator:
    """Number tweens at ~60 fps plus small helpers for springs and pulses."""

    def __init__(self) -> None:
        self.page = None
        self.enabled = True
        self.entering = False
        self._items: Dict[object, list] = {}
        self._running = False

    def attach(self, page) -> None:
        self.page = page

    def ms(self, value: int) -> int:
        return value if self.enabled else 1

    def animation(self, ms: int = MEDIUM, curve=EMPH):
        return ft.Animation(self.ms(ms), curve)

    def update(self, *controls) -> None:
        if self.page is None:
            return
        try:
            self.page.update(*controls)
        except Exception:
            pass

    def later(self, delay: float, fn: Callable[[], None]) -> None:
        if self.page is None:
            fn()
            return

        async def _run():
            await asyncio.sleep(delay)
            fn()
        self.page.run_task(_run)

    def pulse(self, control: ft.Control, peak: float = 1.06) -> None:
        """Quick grow-and-settle, used when a value or status changes."""
        if not self.enabled or self.page is None:
            return
        control.animate_scale = ft.Animation(110, ft.AnimationCurve.EASE_OUT)
        control.scale = peak
        self.update(control)

        def back():
            control.animate_scale = ft.Animation(380, SPRING)
            control.scale = 1
            self.update(control)
        self.later(0.11, back)

    def tween(self, key, start: Optional[float], end: float, setter: Callable[[float], None],
              controls: Sequence[ft.Control] = (), dur: float = 0.32) -> None:
        if not self.enabled or start is None or abs(end - start) < 1e-9 or self.page is None:
            setter(end)
            return
        self._items[key] = [time.monotonic(), dur, start, end, setter, tuple(controls)]
        if not self._running:
            self._running = True
            self.page.run_task(self._run)

    async def _run(self) -> None:
        try:
            while self._items:
                now = time.monotonic()
                touched: List[ft.Control] = []
                for key, item in list(self._items.items()):
                    t0, dur, a, b, setter, cs = item
                    p = min(1.0, (now - t0) / dur)
                    e = 1 - (1 - p) ** 4
                    setter(a + (b - a) * e)
                    touched.extend(cs)
                    if p >= 1.0:
                        self._items.pop(key, None)
                if touched:
                    self.update(*touched)
                await asyncio.sleep(1 / 60)
        finally:
            self._running = False

    def cancel_all(self) -> None:
        self._items.clear()


def pressable(box: ft.Container, on_click=None, radius=None,
              pressed_radius: Optional[float] = None, depth: float = 0.95) -> ft.GestureDetector:
    """M3 expressive press: the surface squishes (and its corners tighten) while
    held, then springs back past its size on release. The inner Container keeps
    the ripple and the click; the outer detector only tracks down/cancel."""
    rest = radius if callable(radius) else (lambda: radius)
    box.scale = 1
    box.ink = on_click is not None
    if radius is not None:
        box.border_radius = rest()
        box.animate = ft.Animation(anim.ms(SHORT), EMPH)
    held = {"down": False}

    def down(e=None):
        if not anim.enabled or held["down"]:
            return
        held["down"] = True
        box.animate_scale = ft.Animation(90, ft.AnimationCurve.EASE_OUT)
        box.scale = depth
        if pressed_radius is not None:
            box.border_radius = pressed_radius
        anim.update(box)

    def release(e=None):
        if not anim.enabled:
            return
        was = held["down"]
        held["down"] = False
        if not was:  # quick tap: play the whole squish-and-spring
            box.animate_scale = ft.Animation(70, ft.AnimationCurve.EASE_OUT)
            box.scale = depth
            anim.update(box)

        def spring():
            box.animate_scale = ft.Animation(420, SPRING)
            box.scale = 1
            if radius is not None:
                box.border_radius = rest()
            anim.update(box)
        if was:
            spring()
        else:
            anim.later(0.07, spring)

    def click(e=None):
        release()
        if on_click is not None:
            return on_click(e)

    box.on_click = click if on_click is not None else None
    return ft.GestureDetector(
        content=box, expand=box.expand, on_tap_down=down,
        on_tap_cancel=lambda e: (release() if held["down"] else None),
    )


anim = Animator()


# ---------------------------------------------------------------------------
# Persistent controls (keep their identity across screen rebuilds so that
# property changes animate instead of snapping)
# ---------------------------------------------------------------------------
_pool: Dict[str, object] = {}


def reset_pool() -> None:
    _pool.clear()


def pooled(key: str, factory: Callable[[], object]):
    obj = _pool.get(key)
    if obj is None:
        obj = factory()
        _pool[key] = obj
    return obj


# ---------------------------------------------------------------------------
# Surfaces
# ---------------------------------------------------------------------------
def shadow_list():
    if P.shadow_a <= 0:
        return None
    return [ft.BoxShadow(spread_radius=0, blur_radius=24, offset=ft.Offset(0, 8),
                         color=ft.Colors.with_opacity(P.shadow_a, P.shadow))]


def card(content: ft.Control, padding: int = 20, border_color: Optional[str] = None) -> ft.Container:
    return ft.Container(
        content=content,
        padding=padding,
        bgcolor=P.surface,
        border_radius=R_CARD,
        border=ft.Border.all(1, border_color or P.line),
        shadow=shadow_list(),
    )


def icon_tile(name: str, tone: str = "ink", size: int = 40) -> ft.Container:
    return ft.Container(
        content=ic(name, 20, tone),
        width=size, height=size, border_radius=12,
        bgcolor=P.accent_tint if tone == "accent" else P.subtle, alignment=ft.Alignment(0, 0),
    )


def section(
    title: str,
    controls: Sequence[ft.Control],
    subtitle: Optional[str] = None,
    icon: Optional[str] = None,
    trailing: Optional[ft.Control] = None,
    border_color: Optional[str] = None,
    spacing: int = S12,
) -> ft.Container:
    head: List[ft.Control] = []
    if icon:
        head.append(icon_tile(icon))
    titles: List[ft.Control] = [title_text(title)]
    if subtitle:
        titles.append(caption(subtitle))
    head.append(ft.Column(titles, spacing=0, expand=True))
    row: List[ft.Control] = [ft.Row(head, spacing=S12, expand=True,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER)]
    if trailing is not None:
        row.append(trailing)
    return card(
        ft.Column(
            [ft.Row(row, vertical_alignment=ft.CrossAxisAlignment.CENTER), *controls],
            spacing=spacing,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        border_color=border_color,
    )


def subtle_row(content: ft.Control, accent: Optional[str] = None, on_click=None) -> ft.Control:
    box = ft.Container(
        content=content,
        padding=ft.Padding.symmetric(horizontal=S16, vertical=S12),
        bgcolor=P.subtle,
        border_radius=R_ROW,
        border=ft.Border.all(2, accent) if accent else ft.Border.all(1, P.line),
    )
    if on_click is None:
        return box
    return pressable(box, on_click, radius=R_ROW, pressed_radius=24, depth=0.97)


def empty_state(icon: str, message: str, cta: Optional[str] = None, on_cta=None) -> ft.Container:
    items: List[ft.Control] = [
        ic(icon, 32, "muted"),
        txt(message, SZ_BODY, tone="muted", text_align=ft.TextAlign.CENTER),
    ]
    if cta and on_cta:
        items.append(button(cta, on_cta, kind="tonal"))
    return ft.Container(
        content=ft.Column(items, spacing=S12, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=S16, vertical=S24),
        alignment=ft.Alignment(0, 0),
        bgcolor=P.subtle,
        border_radius=R_ROW,
    )


# ---------------------------------------------------------------------------
# Inputs and buttons (all at least 48 px tall)
# ---------------------------------------------------------------------------
def text_field(label: str, **kw) -> ft.TextField:
    opts = dict(
        label=label,
        filled=True,
        fill_color=P.field,
        border_radius=R_FIELD,
        border_color=P.line,
        focused_border_color=P.accent,
        color=P.ink,
        text_size=SZ_BODY,
        label_style=ft.TextStyle(color=P.muted, size=SZ_BODY),
        hint_style=ft.TextStyle(color=P.muted, size=SZ_BODY),
        cursor_color=P.accent,
        content_padding=ft.Padding.symmetric(horizontal=S16, vertical=S12),
    )
    opts.update(kw)
    return ft.TextField(**opts)


def button(text: str, on_click=None, icon: Optional[str] = None, kind: str = "primary",
           expand: bool = False) -> ft.Control:
    dark_on_bad = "#FFFFFF" if P.name == "light" else "#2E3440"
    fg = {"primary": P.on_accent, "danger": dark_on_bad, "tonal": P.accent, "outline": P.ink}[kind]
    bg = {"primary": P.accent, "danger": P.bad, "tonal": P.accent_tint, "outline": None}[kind]
    box = ft.Container(
        content=ft.Row(
            ([ic(icon, 20, fg)] if icon else []) + [txt(text, SZ_BODY, bold=True, tone=fg)],
            spacing=S8, tight=True, alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER),
        height=MIN_TAP + 4, expand=expand, bgcolor=bg,
        border=ft.Border.all(1, P.line) if kind == "outline" else None,
        padding=ft.Padding.symmetric(horizontal=S24), alignment=ft.Alignment(0, 0),
    )
    return pressable(box, on_click, radius=26, pressed_radius=12, depth=0.96)


def icon_button(name: str, on_click, tone: str = "ink", tooltip: Optional[str] = None) -> ft.IconButton:
    return ft.IconButton(icon=ic(name, 24, tone), on_click=on_click, tooltip=tooltip,
                         width=MIN_TAP, height=MIN_TAP)


class Chip:
    """Segmented option. Selected = filled + squarer corners (M3 expressive)."""

    def __init__(self, label: str, icon: Optional[str] = None):
        self.label = label
        self.icon = icon
        self.selected = None
        self.handler = None
        self.text = txt(label, SZ_CAP, bold=True, tone="ink", text_align=ft.TextAlign.CENTER,
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        self.box = ft.Container(
            expand=True, height=44, alignment=ft.Alignment(0, 0),
            padding=ft.Padding.symmetric(horizontal=S12), content=self.text)
        self.control = pressable(self.box, lambda e: self.handler and self.handler(e),
                                 radius=lambda: 12 if self.selected else 22, pressed_radius=10, depth=0.92)

    def _paint(self) -> None:
        self.box.animate = ft.Animation(anim.ms(MEDIUM), EMPH)
        self.box.bgcolor = P.accent if self.selected else P.surface
        self.box.border = ft.Border.all(1, P.accent if self.selected else P.line)
        self.box.border_radius = 12 if self.selected else 22
        self.text.color = P.on_accent if self.selected else P.ink

    def bind(self, selected: bool, on_click) -> ft.Control:
        changed = self.selected is not None and selected != self.selected
        self.selected = selected
        self.handler = on_click
        self._paint()
        if changed and selected:
            anim.later(0.0, lambda: anim.pulse(self.box, 1.05))
        return self.control


def choice_chip(group: str, label: str, selected: bool, on_click) -> ft.Control:
    chip = pooled(f"chip:{group}:{label}", lambda: Chip(label))
    return chip.bind(selected, on_click)  # type: ignore[union-attr]


class IconTile:
    """Tappable option with an icon above its label (complaint types)."""

    def __init__(self, label: str, icon: str):
        self.label, self.icon = label, icon
        self.selected = None
        self.handler = None
        self.text = txt(label, SZ_CAP, bold=True, tone="ink", text_align=ft.TextAlign.CENTER,
                        max_lines=2)
        self.holder = ft.Container(content=ic(icon, 24, "ink"))
        self.box = ft.Container(
            width=100, height=88, alignment=ft.Alignment(0, 0),
            padding=ft.Padding.symmetric(horizontal=S8, vertical=S8),
            content=ft.Column([self.holder, self.text], spacing=S8, tight=True,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              alignment=ft.MainAxisAlignment.CENTER),
        )
        self.control = pressable(self.box, lambda e: self.handler and self.handler(e),
                                 radius=lambda: 28 if self.selected else R_ROW, pressed_radius=32, depth=0.92)

    def _paint(self) -> None:
        tone = P.accent if self.selected else P.ink
        self.box.animate = ft.Animation(anim.ms(MEDIUM), EMPH)
        self.box.bgcolor = P.accent_tint if self.selected else P.subtle
        self.box.border = ft.Border.all(2 if self.selected else 1, P.accent if self.selected else P.line)
        self.box.border_radius = 28 if self.selected else R_ROW
        self.holder.content = ic(self.icon, 24, tone)
        self.text.color = tone

    def bind(self, selected: bool, on_click) -> ft.Control:
        changed = self.selected is not None and selected != self.selected
        self.selected = selected
        self.handler = on_click
        self._paint()
        if changed and selected:
            anim.later(0.0, lambda: anim.pulse(self.holder, 1.25))
        return self.control


def icon_tile_option(group: str, label: str, icon: str, selected: bool, on_click) -> ft.Control:
    tile = pooled(f"tile:{group}:{label}", lambda: IconTile(label, icon))
    return tile.bind(selected, on_click)  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Data display
# ---------------------------------------------------------------------------
def status_pill(label: str) -> ft.Container:
    fg, tint = status_style(label)
    return ft.Container(
        content=ft.Row(
            [ft.Container(width=8, height=8, border_radius=4, bgcolor=fg),
             txt(label, SZ_CAP, bold=True, tone=fg, no_wrap=True)],
            spacing=S8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=S12, vertical=S4),
        border_radius=16, bgcolor=tint,
    )


def stat_strip(title: str, items: Sequence[Tuple[str, str, str]]) -> ft.Container:
    """items = (label, value, tone). Numbers use the monospace face."""
    cells: List[ft.Control] = []
    for i, (label, value, tone) in enumerate(items):
        big = len(value) <= 3
        num = txt(value, SZ_HERO if big else SZ_TITLE, bold=True, tone=tone, mono=True, max_lines=1)
        if anim.entering and value.isdigit() and int(value) > 0:
            num.value = "0"
            anim.later(0.05, lambda n=num, v=int(value): anim.tween(
                ("strip", id(n)), 0, v, lambda x, n=n: setattr(n, "value", str(int(round(x)))), [n], 0.5))
        cells.append(
            ft.Container(
                expand=True,
                padding=ft.Padding.only(left=0 if i == 0 else S12),
                border=None if i == 0 else ft.Border(left=ft.BorderSide(1, P.line)),
                content=ft.Column(
                    [num,
                     caption(label, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                    spacing=S4),
            )
        )
    return card(
        ft.Column([caption(title), ft.Row(cells, spacing=S12)], spacing=S12),
        padding=S16,
    )


def info_row(label: str, value: str, mono: bool = False) -> ft.Control:
    return ft.Row(
        [caption(label, width=112),
         txt(value, SZ_BODY, tone="ink", mono=mono, expand=True)],
        spacing=S8, vertical_alignment=ft.CrossAxisAlignment.START,
    )


class SensorTile:
    """Persistent sensor reading tile; numbers tween to new values."""

    def __init__(self, uid: str, icon: str, label: str, unit: str, decimals: int):
        self.uid, self.icon, self.decimals = uid, icon, decimals
        self.value = None  # current numeric value shown
        self.value_text = txt("0", SZ_HERO, bold=True, tone="ink", mono=True)
        self.unit_text = caption(unit)
        self.icon_holder = ft.Container(width=32, height=32, border_radius=10,
                                        alignment=ft.Alignment(0, 0), animate=anim.animation(MEDIUM))
        self.bar_fill = ft.Container(height=8, border_radius=4, width=0,
                                     animate=anim.animation(LONG, SPRING))
        self.bar_track = ft.Container(height=8, border_radius=4, bgcolor=P.track, content=self.bar_fill,
                                      alignment=ft.Alignment(-1, 0))
        self.status_text = txt("", SZ_CAP, bold=True, tone="idle", max_lines=1,
                               overflow=ft.TextOverflow.ELLIPSIS)
        self.label_text = txt(label, SZ_CAP, tone="muted", expand=True, max_lines=1,
                              overflow=ft.TextOverflow.ELLIPSIS)
        self.control = ft.Container(
            expand=True, padding=S16, bgcolor=P.surface, border_radius=R_CARD,
            border=ft.Border.all(1, P.line), shadow=shadow_list(),
            content=ft.Column(
                [ft.Row([self.icon_holder, self.label_text], spacing=S8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER),
                 ft.Row([self.value_text, self.unit_text], spacing=S4,
                        vertical_alignment=ft.CrossAxisAlignment.BASELINE),
                 self.bar_track, self.status_text],
                spacing=S8),
        )
        self.bar_width = 120.0
        self.control.on_size_change = self._on_size
        self.bar_track.on_size_change = self._on_track_size
        self._progress = 0.0

    def _on_track_size(self, e) -> None:
        try:
            w = float(e.width)
        except Exception:
            return
        if w > 0 and abs(w - self.bar_width) > 0.5:
            self.bar_width = w
            self.bar_fill.width = self._progress * w
            if anim.page is not None:
                try:
                    anim.page.update(self.bar_fill)
                except Exception:
                    pass

    def _on_size(self, e) -> None:
        pass

    def _fmt(self, v: float) -> str:
        return f"{v:.{self.decimals}f}"

    def set(self, value: float, status: str, progress: float, connected: bool, animate: bool) -> None:
        fg, tint = status_style(status)
        if animate and self.status_text.value and self.status_text.value != status:
            anim.later(0.0, lambda: anim.pulse(self.icon_holder, 1.3))
        self.icon_holder.bgcolor = tint
        self.icon_holder.content = ic(self.icon, 20, fg)
        self.status_text.value = status
        self.status_text.color = fg
        self.bar_fill.bgcolor = fg
        self._progress = max(0.0, min(1.0, progress))
        self.bar_fill.width = self._progress * self.bar_width
        self.bar_track.bgcolor = P.track
        self.control.bgcolor = P.surface
        self.control.border = ft.Border.all(1, P.line)
        target = value if connected else 0.0
        old = self.value

        def setter(v: float) -> None:
            self.value_text.value = "0" if not connected and v == 0 else self._fmt(v)

        if animate:
            anim.tween((self.uid, "v"), old, target, setter, controls=[self.value_text], dur=0.32)
        else:
            setter(target)
        self.value = target


def sensor_tile(uid: str, icon: str, label: str, unit: str, decimals: int) -> SensorTile:
    return pooled(f"sensor:{uid}", lambda: SensorTile(uid, icon, label, unit, decimals))  # type: ignore[return-value]


class MiniMetric:
    def __init__(self, uid: str, label: str, decimals: int):
        self.uid, self.decimals, self.value = uid, decimals, None
        self.value_text = txt("0", SZ_TITLE, bold=True, tone="ink", mono=True)
        self.control = ft.Container(
            expand=True, padding=ft.Padding.symmetric(horizontal=S8, vertical=S12),
            border_radius=R_ROW, bgcolor=P.subtle,
            content=ft.Column([self.value_text, caption(label, max_lines=1)], spacing=S4,
                              horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        )

    def set(self, value: float, animate: bool) -> None:
        def setter(v: float) -> None:
            self.value_text.value = f"{v:.{self.decimals}f}"
        if animate:
            anim.tween((self.uid, "m"), self.value, value, setter, controls=[self.value_text], dur=0.32)
        else:
            setter(value)
        self.value = value


def mini_metric(uid: str, label: str, decimals: int) -> MiniMetric:
    return pooled(f"mini:{uid}", lambda: MiniMetric(uid, label, decimals))  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Bar chart with a staggered grow-in
# ---------------------------------------------------------------------------
class BarChart:
    def __init__(self, title: str, subtitle: str, points: List[Tuple[str, float]],
                 grow_in: bool, empty_message: str, empty_cta=None, empty_action=None):
        self.bars: List[Tuple[ft.Container, float]] = []
        if not points:
            self.control = section(
                title, [empty_state("chart-line", empty_message, empty_cta, empty_action)],
                subtitle=subtitle, icon="chart-line")
            return
        values = [v for _, v in points]
        top = max(5.0, max(values) * 1.15)
        step = max(1, -(-len(points) // 6))
        cols: List[ft.Control] = []
        for i, (label, val) in enumerate(points):
            kind = "good" if val <= 1.5 else ("warn" if val <= 5.0 else "bad")
            target = max(6.0, val / top * 112.0)
            bar = ft.Container(
                height=6 if grow_in else target,
                bgcolor=bar_color(kind),
                border_radius=ft.BorderRadius.only(top_left=6, top_right=6),
                tooltip=f"{label}: {val:.2f} NTU",
                animate=ft.Animation(280 + 22 * i, SPRING) if anim.enabled else None,
            )
            self.bars.append((bar, target))
            cols.append(ft.Column(
                [bar, txt(label if i % step == 0 else "", SZ_CAP, tone="muted", no_wrap=True,
                          text_align=ft.TextAlign.CENTER, overflow=ft.TextOverflow.VISIBLE)],
                expand=True, spacing=S4, alignment=ft.MainAxisAlignment.END,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH))

        def stat(label: str, v: float) -> ft.Control:
            return ft.Column([txt(f"{v:.2f}", SZ_BODY, bold=True, tone="ink", mono=True), caption(label)],
                             spacing=0, expand=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER)

        legend = ft.Row([_legend("good", "1.5 or less"), _legend("warn", "up to 5"), _legend("bad", "above 5")],
                        spacing=S16)
        self.control = section(
            title,
            [ft.Container(content=ft.Row(cols, height=140, spacing=S4,
                                         vertical_alignment=ft.CrossAxisAlignment.END),
                          padding=ft.Padding.only(top=S8),
                          border=ft.Border(bottom=ft.BorderSide(1, P.line))),
             legend,
             ft.Row([stat("Lowest", min(values)), stat("Average", sum(values) / len(values)),
                     stat("Highest", max(values))], spacing=S8)],
            subtitle=subtitle, icon="chart-line")

    def grow(self) -> None:
        if not self.bars or anim.page is None:
            return
        for bar, target in self.bars:
            bar.height = target
        try:
            anim.page.update(*[b for b, _ in self.bars])
        except Exception:
            pass


def _legend(kind: str, label: str) -> ft.Control:
    return ft.Row([ft.Container(width=12, height=12, border_radius=4, bgcolor=bar_color(kind)), caption(label)],
                  spacing=S8, tight=True)


def bar_chart_card(title: str, subtitle: str, points: List[Tuple[str, float]], grow_in: bool = True,
                   empty_message: str = "No readings yet. Connect a sensor node or turn on sample data.",
                   empty_cta: Optional[str] = None, empty_action=None) -> BarChart:
    return BarChart(title, subtitle, points, grow_in and anim.enabled, empty_message, empty_cta, empty_action)


# ---------------------------------------------------------------------------
# Pipeline network
# ---------------------------------------------------------------------------
def pipeline_topology_card(
    nodes: List[MonitoringNode],
    connections: List[PipelineConnection],
    suspected: List[SuspectedSegment],
    cfg: ThresholdConfig,
    selected_node_id: Optional[str],
    on_select_node: Callable[[str], None],
) -> ft.Container:
    suspected_pairs = {(s.upstream_node_id, s.downstream_node_id): s for s in suspected}
    node_map = {n.node_id: n for n in nodes}

    node_rows: List[ft.Control] = []
    for node in nodes:
        status = evaluate_node_status(node, cfg)
        fg, _ = status_style(status)
        selected = node.node_id == selected_node_id
        r = node.reading_or_zero()
        node_rows.append(pressable(ft.Container(
            padding=ft.Padding.symmetric(horizontal=S16, vertical=S12),
            bgcolor=P.accent_tint if selected else P.subtle,
            border_radius=R_ROW,
            border=ft.Border.all(2 if selected else 1, P.accent if selected else P.line),
            content=ft.Row(
                [ft.Container(width=12, height=12, border_radius=6, bgcolor=fg),
                 ft.Column(
                     [txt(node.name, SZ_BODY, bold=True, tone="ink", max_lines=1,
                          overflow=ft.TextOverflow.ELLIPSIS),
                      txt(f"{node.node_id[-4:]}  pH {r.ph:.1f}  {r.turbidity:.1f} NTU  {r.flow_rate:.1f} L/min",
                          SZ_CAP, tone="muted", mono=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)],
                     spacing=S4, expand=True),
                 status_pill(status)],
                spacing=S12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ), lambda e, nid=node.node_id: on_select_node(nid), radius=R_ROW, pressed_radius=24, depth=0.97))

    pipe_rows: List[ft.Control] = []
    for conn in connections:
        up, down = node_map.get(conn.from_node_id), node_map.get(conn.to_node_id)
        if not up or not down:
            continue
        seg = suspected_pairs.get((conn.from_node_id, conn.to_node_id))
        accent = P.bad if seg else P.accent
        detail = (f"Suspected, {seg.confidence} confidence" if seg
                  else f"{conn.length_m:.0f} m, {conn.diameter_mm} mm wide")
        pipe_rows.append(subtle_row(
            ft.Column(
                [ft.Row([ic("triangle-alert" if seg else "route", 20, "bad" if seg else "accent"),
                         txt(conn.pipeline_name, SZ_BODY, bold=True, tone="ink", expand=True)], spacing=S8),
                 txt(f"{conn.from_node_id[-4:]} to {conn.to_node_id[-4:]}", SZ_CAP, tone="muted", mono=True),
                 txt(detail, SZ_CAP, bold=bool(seg), tone="bad" if seg else "muted")],
                spacing=S4),
            accent=accent))

    return section(
        "Pipeline network",
        [caption("Pipe segments, upstream to downstream"),
         ft.Column(pipe_rows, spacing=S8) if pipe_rows
         else empty_state("route", "No pipelines are set up in your zone."),
         ft.Container(height=S4),
         caption("Monitoring nodes. Tap one to inspect it."),
         ft.Column(node_rows, spacing=S8) if node_rows
         else empty_state("radio-tower", "No nodes are assigned to your zone.")],
        subtitle=f"{len(nodes)} nodes, {len(pipe_rows)} segments", icon="map",
    )
