"""Realistic water-network data generator for TIRTHA sample mode.

Everything is a pure function of (seed, node, time), so the same seed always
produces the same day, history charts agree with live readings, and nothing
needs to be stored between ticks. The seed decides which pipe or node is hit,
how hard (mild / moderate / severe), and how long ago the problem started.

Formulas (t = local time, h = hour of day 0-24, D = demand):

  Demand        D(h) = 0.30 + 0.85 g(h;7,1.3) + 0.70 g(h;19,1.7) + 0.25 g(h;13,2)
                g(h;m,s) = exp(-d^2 / 2 s^2), d = circular distance on a 24 h clock
  Flow (root)   Q = Q0 * D(h) * exp(0.04 n)         n = smooth noise, ~N(0,1)
  Flow (child)  Q = Q_up * r_seg * exp(0.03 n)       r_seg = share kept after the pipe
  Temperature   T = T0 + 1.0 sin(2 pi (h-16)/24) + 0.3 n + 0.6 (1 - min(1, D))
  pH            pH = pH0 - 0.012 (T - 25.5) + 0.03 sin(2 pi t / 3 h) + 0.06 n
  Turbidity     NTU = NTU0 (1 + 0.25 (D - 0.6)) exp(0.10 n) + spikes + blips
  Spikes        ~1 in 10 node-hours, Exponential(mean 1.1 NTU, cap 3.5), 15 min decay
  Blips         everyday upsets, ~4 % of node-hours: a 20-50 min bump of
                +1.2..3.4 NTU, or a pH dip of 0.4..0.9; ~1 % of node-hours a
                10-25 min sensor drop-out (node offline)
  Along a pipe  v = w v_up + (1 - w) v_local,   w = exp(-length / 1500 m)
  Events        s(t) = I * smoothstep((t - t0) / rise) * [exp(-(t - t0 - rise) / decay)]
                       * [1 - smoothstep((t - t0 - hold) / rise)]  (ends after `hold`)
                I = intensity 0.6..1.5 from the seed
                  rain           at the source: +3.5 NTU, -0.30 pH, -1.2 C (decays)
                  leak           flow after pipe x (1 - 0.50 s), +2.6 NTU, -0.10 pH
                  contamination  after pipe: -0.95 pH, +5.2 NTU, +0.4 C, flow x (1 - 0.20 s)
                  low pressure   source flow x (1 - 0.85 s), +0.5 NTU (sediment)
                  slow drift     one sensor: pH -/+ 1.5 s over 6 h (calibration drift)
                  sensor fault   one node: offline, or fouled (+6 s NTU, erratic)
                  multi-event    2-3 of the above at staggered times
  Sensor noise  pH +/-0.01, turbidity +/-3 %, temperature +/-0.05 C, flow +/-2 %
"""

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

SCENARIOS = {
    "typical": "Typical day",
    "rain": "Heavy rain",
    "leak": "Pipe leak",
    "contamination": "Contamination",
    "fault": "Sensor fault",
    "pressure": "Low pressure",
    "drift": "Slow drift",
    "multi": "Multi-event",
    "random": "Surprise me",
}
EVENT_KINDS = ("rain", "leak", "contamination", "fault", "pressure", "drift")
SURPRISE_KINDS = EVENT_KINDS + ("multi",)

# Targeted events stay in Zone A, the zone the demo engineer looks after.
FAULT_SEGMENTS = ("SEG_12", "SEG_23", "SEG_23", "SEG_34", "SEG_34")
SENSOR_NODES = ("TIRTHA_N002", "TIRTHA_N003", "TIRTHA_N004")

# share of flow that continues through each pipe in normal operation
FLOW_KEPT = {"SEG_12": 0.82, "SEG_23": 0.80, "SEG_34": 0.81, "SEG_25": 0.93, "SEG_56": 0.80}
ROOT_FLOW = 40.0  # L/min at demand D = 1

# per-node baselines (pH, NTU, deg C)
BASE = {
    "TIRTHA_N001": (7.25, 0.70, 25.3),
    "TIRTHA_N002": (7.20, 0.85, 25.5),
    "TIRTHA_N003": (7.18, 0.95, 25.7),
    "TIRTHA_N004": (7.15, 1.05, 25.9),
    "TIRTHA_N005": (7.22, 0.90, 25.6),
    "TIRTHA_N006": (7.18, 1.00, 25.8),
}
DEFAULT_BASE = (7.20, 0.95, 25.6)


# ---------------------------------------------------------------------------
# deterministic noise
# ---------------------------------------------------------------------------
def _u(seed: int, *key) -> float:
    h = hashlib.blake2b(repr((seed,) + key).encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2 ** 64


def _n(seed: int, *key) -> float:
    """Standard normal from two hashed uniforms (Box-Muller)."""
    u1 = max(_u(seed, *key, "a"), 1e-12)
    u2 = _u(seed, *key, "b")
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)


def _smooth_noise(seed: int, key: str, t: float, period: float) -> float:
    """Value noise: random knots every `period` seconds, smoothly blended."""
    k = math.floor(t / period)
    f = t / period - k
    f = f * f * (3 - 2 * f)
    return _n(seed, key, k) * (1 - f) + _n(seed, key, k + 1) * f


def _smoothstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _g(h: float, mu: float, sigma: float) -> float:
    d = abs(h - mu)
    d = min(d, 24 - d)
    return math.exp(-(d * d) / (2 * sigma * sigma))


def demand(h: float) -> float:
    return 0.30 + 0.85 * _g(h, 7.0, 1.3) + 0.70 * _g(h, 19.0, 1.7) + 0.25 * _g(h, 13.0, 2.0)


# ---------------------------------------------------------------------------
@dataclass
class Event:
    kind: str                 # rain | leak | contamination | pressure | drift | fault | blip
    segment: str = ""         # pipe id for leak / contamination
    node: str = ""            # node id for drift / fault
    start: float = 0.0        # epoch seconds
    intensity: float = 1.0
    rise_s: float = 900.0
    decay_s: Optional[float] = None   # exponential recovery after the rise
    hold_s: Optional[float] = None    # hard end: fades out after this long
    sub: str = ""             # fault: "offline" | "fouled"; drift: "down" | "up"

    def strength(self, t: float) -> float:
        if t < self.start:
            return 0.0
        dt = t - self.start
        s = _smoothstep(dt / self.rise_s)
        if self.decay_s and dt > self.rise_s:
            s *= math.exp(-(dt - self.rise_s) / self.decay_s)
        if self.hold_s is not None and dt > self.hold_s:
            s *= 1.0 - _smoothstep((dt - self.hold_s) / self.rise_s)
        return self.intensity * s


def severity_label(i: float) -> str:
    return "mild" if i < 0.85 else ("moderate" if i < 1.15 else "severe")


class Simulator:
    def __init__(self, store, seed: Optional[int] = None):
        self.store = store
        self.seed = seed if seed is not None else random.randrange(1, 1 << 30)
        self.scenario = "typical"
        self.intensity = 1.0
        self.events: List[Event] = []
        self.resolved_kind = "typical"

    @property
    def event(self) -> Optional[Event]:
        return self.events[0] if self.events else None

    # -- configuration ------------------------------------------------------
    def _make(self, kind: str, tag: str, t_now: float, live: bool, delay: float = 0.0) -> Event:
        """One event whose place, strength and age all come from the seed."""
        u = lambda k: _u(self.seed, tag, kind, k)
        I = 0.6 + 0.9 * u("int")                       # 0.6 .. 1.5
        seg = FAULT_SEGMENTS[int(u("seg") * len(FAULT_SEGMENTS))]
        node = SENSOR_NODES[int(u("node") * len(SENSOR_NODES))]
        # how long ago it began (already under way) or when it begins (live)
        if live:
            start, rise = t_now + delay, 45.0
        else:
            start, rise = t_now - (0.6 + 4.4 * u("age")) * 3600.0 - delay, 900.0
        if kind == "rain":
            return Event("rain", start=start, intensity=I, rise_s=rise * (1 if live else 1.5),
                         decay_s=300.0 if live else (2.5 + 3.0 * u("dec")) * 3600.0)
        if kind in ("leak", "contamination"):
            return Event(kind, segment=seg, start=start, intensity=I, rise_s=rise)
        if kind == "pressure":
            if not live:  # began 20 min - 2 h ago and is still on
                start = t_now - (0.33 + 1.67 * u("age")) * 3600.0 - delay
            return Event("pressure", start=start, intensity=0.75 + 0.3 * u("int"), rise_s=rise / 2,
                         hold_s=240.0 if live else (t_now - start) + (0.5 + 2.0 * u("hold")) * 3600.0)
        if kind == "drift":
            sub = "up" if u("dir") < 0.3 else "down"
            return Event("drift", node=node, start=start - (0 if live else 3 * 3600.0),
                         intensity=I, rise_s=150.0 if live else 6 * 3600.0, sub=sub)
        # fault
        sub = "offline" if u("sub") < 0.5 else "fouled"
        return Event("fault", node=node, start=start, intensity=I, rise_s=30.0 if live else 300.0,
                     hold_s=(180.0 if live else None) if sub == "offline" else None, sub=sub)

    def configure(self, scenario: str = "typical", seed: Optional[int] = None,
                  intensity: Optional[float] = None, live: bool = False,
                  now: Optional[datetime] = None) -> None:
        """Choose a scenario. live=True starts the event now on a fast timeline
        (for demonstrations); otherwise it is already under way."""
        if scenario not in SCENARIOS:
            scenario = "typical"
        if seed is not None:
            self.seed = int(seed)
        t_now = (now or datetime.now()).timestamp()
        self.scenario = scenario

        kind = scenario
        if scenario == "random":
            kind = SURPRISE_KINDS[int(_u(self.seed, "kind") * len(SURPRISE_KINDS))]
        self.resolved_kind = kind

        if kind == "typical":
            self.events = []
        elif kind == "multi":
            pool = list(EVENT_KINDS)
            n = 2 + int(_u(self.seed, "multi_n") * 2)
            picks = []
            for k in range(n):
                picks.append(pool.pop(int(_u(self.seed, "multi", k) * len(pool))))
            self.events = [self._make(kd, f"m{k}", t_now, live, delay=k * (90.0 if live else 1800.0))
                           for k, kd in enumerate(picks)]
        else:
            self.events = [self._make(kind, "main", t_now, live)]
        if intensity is not None:
            for ev in self.events:
                ev.intensity = intensity
        self.intensity = max((e.intensity for e in self.events), default=0.0)

    def describe(self) -> str:
        parts = []
        for ev in self.events:
            name = SCENARIOS.get(ev.kind, ev.kind)
            where = self.segment_label(ev) or self.store.nodes.get(ev.node, None)
            where = where if isinstance(where, str) else (where.name if where else "")
            extra = f" ({ev.sub})" if ev.kind == "fault" else ""
            parts.append(f"{name}{extra}{' at ' + where if where else ''}, {severity_label(ev.intensity)}")
        return "; ".join(parts)

    def _event_nodes(self) -> set:
        out = set()
        for ev in self.events:
            if ev.node:
                out.add(ev.node)
            for c in self.store.connections:
                if c.conn_id == ev.segment:
                    out.add(c.to_node_id)
        return out

    # -- everyday upsets (typical day, and underneath every scenario) ----------
    def _blip(self, node: str, t: float) -> Tuple[float, float]:
        """(extra NTU, pH shift) from short everyday upsets."""
        d_ntu = d_ph = 0.0
        hb = math.floor(t / 3600.0)
        for b in (hb - 1, hb):
            if _u(self.seed, node, "blp", b) < 0.04:
                t0 = (b + _u(self.seed, node, "blo", b)) * 3600.0
                dur = (20 + 30 * _u(self.seed, node, "bld", b)) * 60.0
                if t0 <= t <= t0 + dur + 600.0:
                    s = _smoothstep((t - t0) / 300.0) * (1 - _smoothstep((t - t0 - dur) / 600.0))
                    if _u(self.seed, node, "blk", b) < 0.7:
                        d_ntu += (1.2 + 2.2 * _u(self.seed, node, "bla", b)) * s
                    else:
                        d_ph -= (0.4 + 0.5 * _u(self.seed, node, "bla", b)) * s
        return d_ntu, d_ph

    def is_offline(self, node: str, t: float) -> bool:
        """Simulated connectivity loss: everyday drop-outs or an offline fault."""
        for ev in self.events:
            if ev.kind == "fault" and ev.sub == "offline" and ev.node == node and ev.strength(t) > 0.5:
                return True
        if node == "TIRTHA_N001" or node in self._event_nodes():
            return False  # an everyday drop-out never hides the scenario's own problem
        hb = math.floor(t / 3600.0)
        for b in (hb - 1, hb):
            if _u(self.seed, node, "drp", b) < 0.01:
                t0 = (b + _u(self.seed, node, "dro", b)) * 3600.0
                if t0 <= t <= t0 + (10 + 15 * _u(self.seed, node, "drd", b)) * 60.0:
                    return True
        return False

    # -- topology -------------------------------------------------------------
    def _parent(self, node_id: str) -> Optional[Tuple[str, float, str]]:
        for c in self.store.connections:
            if c.to_node_id == node_id:
                return c.from_node_id, float(c.length_m), c.conn_id
        return None

    def segment_label(self, ev: Optional[Event] = None) -> str:
        ev = ev or next((e for e in self.events if e.segment), None)
        if not ev or not ev.segment:
            return ""
        for c in self.store.connections:
            if c.conn_id == ev.segment:
                return f"{c.pipeline_name} ({c.from_node_id} to {c.to_node_id})"
        return ev.segment

    # -- model ----------------------------------------------------------------
    def _spike(self, node: str, t: float) -> float:
        total = 0.0
        hb = math.floor(t / 3600.0)
        for b in (hb - 1, hb):
            if _u(self.seed, node, "spk", b) < 0.10:
                t0 = (b + _u(self.seed, node, "spo", b)) * 3600.0
                if t >= t0:
                    amp = min(3.5, -math.log(max(1e-9, 1 - _u(self.seed, node, "spa", b))) * 1.1)
                    total += amp * math.exp(-(t - t0) / 900.0)
        return total

    def _local(self, node: str, t: float, h: float, D: float, is_root: bool) -> Tuple[float, float, float]:
        ph0, ntu0, t0 = BASE.get(node, DEFAULT_BASE)
        ph0 += 0.12 * _n(self.seed, node, "ph0")
        ntu0 = max(0.35, ntu0 + 0.15 * _n(self.seed, node, "ntu0"))
        t0 += 0.3 * _n(self.seed, node, "t0")
        temp = (t0 + 1.0 * math.sin(2 * math.pi * (h - 16.0) / 24.0)
                + 0.3 * _smooth_noise(self.seed, node + "T", t, 7200.0)
                + 0.6 * (1.0 - min(1.0, D)))
        ph = (ph0 - 0.012 * (temp - 25.5)
              + 0.03 * math.sin(2 * math.pi * t / 10800.0)
              + 0.06 * _smooth_noise(self.seed, node + "P", t, 3600.0))
        ntu = (ntu0 * (1 + 0.25 * (D - 0.6))
               * math.exp(0.10 * _smooth_noise(self.seed, node + "U", t, 1200.0)))
        return ph, ntu, temp

    def values(self, node: str, ts: datetime) -> Tuple[float, float, float, float]:
        """(pH, turbidity NTU, temperature C, flow L/min) without sensor noise."""
        t = ts.timestamp()
        h = ts.hour + ts.minute / 60.0 + ts.second / 3600.0
        D = demand(h)

        chain: List[Tuple[str, Optional[Tuple[str, float, str]]]] = []
        cur: Optional[str] = node
        guard = 0
        while cur is not None and guard < 12:
            p = self._parent(cur)
            chain.append((cur, p))
            cur = p[0] if p else None
            guard += 1

        evs = [(e, e.strength(t)) for e in self.events]
        up: Optional[Tuple[float, float, float, float]] = None
        for nid, parent in reversed(chain):
            ph_l, ntu_l, tmp_l = self._local(nid, t, h, D, parent is None)
            if up is None:
                flow = (ROOT_FLOW * D * math.exp(0.04 * _smooth_noise(self.seed, nid + "Q", t, 900.0)))
                ph, ntu, tmp = ph_l, ntu_l, tmp_l
                for ev, s in evs:
                    if ev.kind == "rain":
                        ntu += 3.5 * s
                        ph -= 0.30 * s
                        tmp -= 1.2 * s
                    elif ev.kind == "pressure":
                        flow *= max(0.03, 1 - 0.85 * s)
                        ntu += 0.5 * s
            else:
                _, length, seg = parent  # type: ignore[misc]
                w = math.exp(-length / 1500.0)
                ph = w * up[0] + (1 - w) * ph_l
                ntu = w * up[1] + (1 - w) * ntu_l
                tmp = w * up[2] + (1 - w) * tmp_l
                kept = FLOW_KEPT.get(seg, 0.85) * math.exp(
                    0.03 * _smooth_noise(self.seed, nid + "R", t, 900.0))
                for ev, s in evs:
                    if seg != ev.segment:
                        continue
                    if ev.kind == "leak":
                        kept *= 1 - 0.50 * s
                        ntu += 2.6 * s
                        ph -= 0.10 * s
                    elif ev.kind == "contamination":
                        kept *= 1 - 0.20 * s
                        ntu += 5.2 * s
                        ph -= 0.95 * s
                        tmp += 0.4 * s
                flow = up[3] * kept
            ntu += self._spike(nid, t)
            up = (ph, ntu, tmp, flow)
        assert up is not None
        ph, ntu, tmp, flow = up
        # effects seen only by this node's own sensor (not carried downstream)
        b_ntu, b_ph = self._blip(node, t)
        ntu += b_ntu
        ph += b_ph
        for ev, s in evs:
            if ev.node != node:
                continue
            if ev.kind == "drift":
                ph += (1.5 if ev.sub == "up" else -1.5) * s
            elif ev.kind == "fault" and ev.sub == "fouled":
                ntu += 6.0 * s * (1 + 0.35 * abs(_smooth_noise(self.seed, node + "F", t, 60.0)))
        return (min(9.8, max(4.8, ph)), max(0.15, ntu), tmp, max(0.0, flow))

    def reading_values(self, node: str, ts: datetime, noisy: bool = True,
                       deterministic_noise: bool = False) -> Tuple[float, float, float, float]:
        ph, ntu, tmp, flow = self.values(node, ts)
        if noisy:
            if deterministic_noise:
                k = int(ts.timestamp())
                g = lambda tag: _n(self.seed, node, "m", tag, k)
            else:
                g = lambda tag: random.gauss(0.0, 1.0)
            ph += 0.01 * g("p")
            ntu *= 1 + 0.03 * g("u")
            tmp += 0.05 * g("t")
            flow *= 1 + 0.02 * g("q")
        return (round(max(5.0, ph), 2), round(max(0.1, ntu), 2),
                round(tmp, 1), round(max(0.0, flow), 1))

    def history_series(self, node: str, window: str, now: Optional[datetime] = None
                       ) -> List[Tuple[str, float]]:
        """Turbidity series for the chart, oldest first."""
        now = now or datetime.now()

        def ntu(ts: datetime) -> float:
            return self.reading_values(node, ts, True, True)[1]

        if window == "Hourly":
            base = now.replace(second=0, microsecond=0)
            base -= timedelta(minutes=base.minute % 5)
            pts = [base - timedelta(minutes=5 * i) for i in range(11, -1, -1)]
            out = [(t.strftime("%H:%M"), ntu(t)) for t in pts]
            out[-1] = (out[-1][0], self.reading_values(node, now, True, True)[1])
            return out
        if window == "Daily":
            base = now.replace(minute=0, second=0, microsecond=0)
            return [((base - timedelta(hours=i)).strftime("%H:00"), ntu(base - timedelta(hours=i)))
                    for i in range(23, -1, -1)]
        if window == "Weekly":
            out = []
            for d in range(6, -1, -1):
                day = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
                samples = [ntu(day + timedelta(hours=4 * k + 2)) for k in range(6)]
                if d == 0:
                    samples = [ntu(day + timedelta(hours=k)) for k in range(0, now.hour + 1, 2)] or [ntu(now)]
                out.append((day.strftime("%a"), round(sum(samples) / len(samples), 2)))
            return out
        out = []
        for wk in range(3, -1, -1):
            samples = []
            for d in range(7):
                day = (now - timedelta(days=wk * 7 + d)).replace(hour=0, minute=0, second=0, microsecond=0)
                for k in range(4):
                    ts = day + timedelta(hours=6 * k + 3)
                    if ts <= now:
                        samples.append(ntu(ts))
            out.append((f"Wk{4 - wk}", round(sum(samples) / max(1, len(samples)), 2)))
        return out


# ---------------------------------------------------------------------------
# Patch the store (tirtha_core is shipped compiled, so we extend it at runtime)
# ---------------------------------------------------------------------------
def install(store_cls, SensorReading, NotificationRecord) -> None:
    from tirtha_core import ComplaintRecord, IncidentRecord, evaluate_node_status, evaluate_parameter_status

    orig_set_node_connected = store_cls.set_node_connected
    orig_refresh = store_cls._refresh_alerts_and_incidents

    def sim(self) -> Simulator:
        s = getattr(self, "_sim", None)
        if s is None:
            s = Simulator(self)
            self._sim = s
            self._sim_off = set()      # nodes the simulator took offline
            self._sim_manual = set()   # nodes a person took offline (never auto-restored)
        return s

    def make_reading(self, node, ts) -> "SensorReading":
        ph, ntu, tmp, flow = sim(self).reading_values(node.node_id, ts)
        return SensorReading(node_id=node.node_id, timestamp=ts, ph=ph, turbidity=ntu,
                             temperature=tmp, flow_rate=flow, device_status="online")

    def apply_connectivity(self, now) -> None:
        """Simulated drop-outs: take a node offline and bring it back later.
        A node switched off by a person stays off."""
        s = sim(self)
        t = now.timestamp()
        for nid, node in self.nodes.items():
            if nid in self._sim_manual:
                continue
            off = s.is_offline(nid, t)
            if off and node.connected:
                node.connected = False
                node.current_reading = None
                node.sensor_health = "No heartbeat (simulated drop-out)"
                self._sim_off.add(nid)
            elif not off and nid in self._sim_off:
                self._sim_off.discard(nid)
                node.connected = True
                node.sensor_health = "Healthy (Simulated)"
                node.current_reading = make_reading(self, node, now)
                node.last_seen = now

    # ------------------------------------------------------------------
    def household_symptom(self, node) -> Optional[Tuple[str, str]]:
        if node is None or not node.connected or node.current_reading is None:
            return None
        r, cfg = node.current_reading, self.thresholds
        if evaluate_parameter_status("turbidity", r.turbidity, True, cfg) != "Normal":
            return "Cloudy water", "The water from the kitchen tap looks cloudy and slightly brown."
        if evaluate_parameter_status("flow_rate", r.flow_rate, True, cfg) != "Normal":
            return "Low pressure", "Very weak flow from the taps since this morning."
        if evaluate_parameter_status("ph", r.ph, True, cfg) != "Normal":
            return "Unusual taste", "The water tastes a bit sour/metallic today."
        return None

    def sim_refresh(self) -> None:
        orig_refresh(self)
        if not getattr(self, "demo_mode", False) or getattr(self, "_sim", None) is None:
            return
        now = datetime.now()
        open_refs = {i.node_or_segment for i in self.incidents}
        for nid, node in self.nodes.items():
            status = evaluate_node_status(node, self.thresholds)
            if nid in self._sim_off and nid not in open_refs:
                title, sev = f"Sensor offline at {node.name}", "Medium"
                before = "Node stopped sending heartbeats. Check power, Wi-Fi and the MQTT link."
            elif status == "Critical" and nid not in open_refs:
                r = node.current_reading
                title, sev = f"Abnormal readings at {node.name}", "High"
                before = (f"pH {r.ph:.2f}, {r.turbidity:.2f} NTU, {r.flow_rate:.1f} L/min. "
                          "Compare with the upstream node to tell a pipe problem from a sensor fault.")
            else:
                continue
            self.incidents.insert(0, IncidentRecord(
                incident_id=f"INC-{len(self.incidents) + 101}", title=title, zone_id=node.zone_id,
                node_or_segment=nid, severity=sev, status="New", assigned_engineer="engineer1",
                before_summary=before, created_at=now, updated_at=now))
            open_refs.add(nid)
        # a household that notices a problem reports it (once per symptom)
        for hh in self.households.values() if hasattr(self, "households") else []:
            symptom = household_symptom(self, self.nodes.get(hh.node_id))
            if symptom is None:
                continue
            cid = f"CMP-SIM-{hh.household_id}-{symptom[0].split()[0].upper()}"
            if any(c.complaint_id == cid for c in self.complaints):
                continue
            self.complaints.insert(0, ComplaintRecord(
                complaint_id=cid, household_id=hh.household_id, node_id=hh.node_id,
                category=symptom[0], description=symptom[1], photo_name="", status="Submitted",
                created_at=now))

    def rebuild_notifications(self, now) -> None:
        s = sim(self)
        notes = []
        hh_node = self.nodes.get("TIRTHA_N004")
        hh_status = evaluate_node_status(hh_node, self.thresholds) if hh_node else "Offline"
        kinds = {e.kind for e in s.events}
        if "rain" in kinds:
            notes.append(NotificationRecord("NOTIF-SIM-1", "all", None, None, "Heavy rain in your area",
                                            "Water may look cloudier than usual for a few hours. "
                                            "Engineers are monitoring turbidity.", "warning", now))
        if "pressure" in kinds and any(e.kind == "pressure" and e.strength(now.timestamp()) > 0.2
                                       for e in s.events):
            notes.append(NotificationRecord("NOTIF-SIM-3", "all", None, None, "Low water pressure",
                                            "Supply pressure is reduced across the network. "
                                            "Taps may run weakly until it recovers.", "warning", now))
        if kinds & {"leak", "contamination", "drift", "fault"} and hh_status not in ("Normal",):
            notes.append(NotificationRecord("NOTIF-SIM-1b", "household", "ZONE_A", "HH_104",
                                            "We're checking readings near your home",
                                            "Our sensors found unusual readings in your area. "
                                            "Engineers have been alerted.", "warning", now))
        if not notes:
            notes.append(NotificationRecord("NOTIF-SIM-1", "all", None, None, "Network operating normally",
                                            "All monitored readings in your area are within limits.",
                                            "info", now))
        for ev in s.events:
            if ev.kind in ("leak", "contamination") and s.segment_label(ev):
                kind = "Possible leak" if ev.kind == "leak" else "Possible contamination"
                notes.append(NotificationRecord(f"NOTIF-SIM-{ev.kind}", "engineer", "ZONE_A", None,
                                                f"{kind} on {s.segment_label(ev)}",
                                                "Differential analysis shows readings changing across this pipe.",
                                                "critical", now))
        # keep real notifications (e.g. new complaints); replace only simulated ones
        kept = [n for n in self.notifications if not str(n.notif_id).startswith("NOTIF-SIM")]
        self.notifications = notes + kept

    def load_day(self, now) -> None:
        # a fresh simulated day: drop untouched simulated incidents and complaints
        self.incidents = [i for i in self.incidents if i.status != "New"]
        self.complaints = [c for c in self.complaints if not str(c.complaint_id).startswith("CMP-SIM")]
        for nid, node in self.nodes.items():
            if nid in self._sim_manual:
                continue
            node.connected = True
            node.last_seen = now
            node.sensor_health = "Healthy (Simulated)"
            node.history = [make_reading(self, node, now - timedelta(hours=23 - k)) for k in range(24)]
            node.current_reading = make_reading(self, node, now)
        self._sim_off = set()
        apply_connectivity(self, now)

    def enable_demo_mode(self, scenario: Optional[str] = None, seed: Optional[int] = None) -> None:
        now = datetime.now()
        s = sim(self)
        s.configure(scenario or s.scenario, seed, None, live=False, now=now)
        self.demo_mode = True
        self._sim_manual = set()
        load_day(self, now)
        self._refresh_alerts_and_incidents()
        rebuild_notifications(self, now)

    def step_demo_tick(self) -> None:
        if not self.demo_mode:
            return
        now = datetime.now()
        apply_connectivity(self, now)
        for node in self.nodes.values():
            if not node.connected:
                continue
            r = make_reading(self, node, now)
            node.current_reading = r
            node.last_seen = now
            node.history.append(r)
            if len(node.history) > 48:
                node.history = node.history[-48:]
        self._refresh_alerts_and_incidents()
        rebuild_notifications(self, now)

    def get_history_series(self, node_id: str, window: str):
        node = self.nodes.get(node_id)
        if node is None or not self.demo_mode or node_id in getattr(self, "_sim_manual", set()):
            return []
        return sim(self).history_series(node_id, window)

    def set_node_connected(self, node_id: str, connected: bool, actor: str) -> None:
        sim(self)
        if connected:
            self._sim_manual.discard(node_id)
        else:
            self._sim_manual.add(node_id)
        self._sim_off.discard(node_id)
        orig_set_node_connected(self, node_id, connected, actor)
        node = self.nodes.get(node_id)
        if node is not None and connected and self.demo_mode:
            now = datetime.now()
            node.sensor_health = "Healthy (Simulated)"
            node.current_reading = make_reading(self, node, now)
            node.history = [make_reading(self, node, now - timedelta(hours=23 - i)) for i in range(24)]
            self._refresh_alerts_and_incidents()

    def sim_configure(self, scenario: str, seed: Optional[int] = None, live: bool = False) -> None:
        s = sim(self)
        s.configure(scenario, seed, None, live=live)
        if self.demo_mode:
            now = datetime.now()
            if not live:
                load_day(self, now)
            else:
                apply_connectivity(self, now)
            self._refresh_alerts_and_incidents()
            rebuild_notifications(self, now)

    def sim_status(self) -> dict:
        s = sim(self)
        return {"scenario": s.scenario, "kind": s.resolved_kind, "seed": s.seed,
                "intensity": s.intensity, "segment": s.segment_label(), "detail": s.describe()}

    store_cls._refresh_alerts_and_incidents = sim_refresh
    store_cls.enable_demo_mode = enable_demo_mode
    store_cls.step_demo_tick = step_demo_tick
    store_cls.get_history_series = get_history_series
    store_cls.set_node_connected = set_node_connected
    store_cls.sim_configure = sim_configure
    store_cls.sim_status = sim_status
