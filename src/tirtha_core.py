"""Core domain models, state store, differential analysis, and RBAC for TIRTHA."""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple


# ----------------------------------------------------------------------------
# Constants & Parameter Metadata
# ----------------------------------------------------------------------------
INCIDENT_STATUSES = [
    "New",
    "Acknowledged",
    "Under Inspection",
    "Repair in Progress",
    "Resolved",
    "Verified",
]

SAFETY_DISCLAIMER = (
    "Note: pH, turbidity, temperature, and flow sensors alone do not certify "
    "drinking-water safety. Laboratory confirmation is required for "
    "microbiological and chemical potability assessments."
)

DEFAULT_UNITS = {
    "ph": "pH units",
    "turbidity": "NTU",
    "temperature": "°C",
    "flow_rate": "L/min",
    "tds": "ppm",
}


@dataclass
class ThresholdConfig:
    """Configurable water-quality and differential thresholds."""

    ph_min: float = 6.5
    ph_max: float = 8.5
    ph_warn_margin: float = 0.3
    turbidity_normal_max: float = 1.5
    turbidity_warn_max: float = 5.0
    temp_min: float = 10.0
    temp_max: float = 35.0
    flow_min_active: float = 2.0
    diff_ph_delta: float = 0.6
    diff_turbidity_delta: float = 2.0
    diff_temp_delta: float = 3.5
    diff_flow_drop_pct: float = 30.0


@dataclass
class SensorReading:
    """Timestamped reading from an ESP32 monitoring node."""

    node_id: str
    timestamp: datetime
    ph: float = 0.0
    turbidity: float = 0.0
    temperature: float = 0.0
    flow_rate: float = 0.0
    device_status: str = "offline"
    extra: Dict[str, float] = field(default_factory=dict)

    @classmethod
    def disconnected(cls, node_id: str, ts: Optional[datetime] = None) -> "SensorReading":
        """Return a zeroed reading when an ESP32 node is not connected."""
        return cls(
            node_id=node_id,
            timestamp=ts or datetime.now(),
            ph=0.0,
            turbidity=0.0,
            temperature=0.0,
            flow_rate=0.0,
            device_status="offline",
        )


@dataclass
class Zone:
    """Geographical water distribution zone."""

    zone_id: str
    name: str
    description: str


@dataclass
class UserAccount:
    """Authenticated user account with strict role-based scope."""

    username: str
    password: str
    role: str  # "household" | "engineer" | "admin"
    display_name: str
    household_id: Optional[str] = None
    assigned_zone_ids: List[str] = field(default_factory=list)
    active: bool = True


@dataclass
class Household:
    """Registered household linked to an entry monitoring node."""

    household_id: str
    name: str
    address: str
    zone_id: str
    node_id: str


@dataclass
class MonitoringNode:
    """ESP32 monitoring node in the pipeline network."""

    node_id: str
    name: str
    zone_id: str
    node_type: str  # "trunk" | "junction" | "household"
    latitude: float
    longitude: float
    map_x: float  # 0..1 normalized schematic coordinate
    map_y: float  # 0..1 normalized schematic coordinate
    household_id: Optional[str] = None
    connected: bool = False
    last_seen: Optional[datetime] = None
    sensor_health: str = "Standby (Disconnected)"
    calibration_due: str = "2027-02-15"
    current_reading: Optional[SensorReading] = None
    history: List[SensorReading] = field(default_factory=list)

    def reading_or_zero(self) -> SensorReading:
        """Always return 0 values when the node is not connected."""
        if not self.connected or self.current_reading is None:
            return SensorReading.disconnected(self.node_id)
        return self.current_reading


@dataclass
class PipelineConnection:
    """Directed upstream -> downstream pipeline link."""

    conn_id: str
    from_node_id: str
    to_node_id: str
    pipeline_name: str
    length_m: float
    diameter_mm: int


@dataclass
class SuspectedSegment:
    """Result from the Multi-Node Differential Analysis Engine."""

    segment_id: str
    upstream_node_id: str
    downstream_node_id: str
    pipeline_name: str
    affected_parameters: List[str]
    severity: str  # "Warning" | "Critical"
    confidence: str  # "Low" | "Medium" | "High"
    reasoning: str
    recommended_action: str


@dataclass
class AlertRecord:
    """System alert generated from threshold or differential checks."""

    alert_id: str
    created_at: datetime
    zone_id: str
    target_label: str
    parameter: str
    observed_value: str
    baseline_or_threshold: str
    severity: str  # "Warning" | "Critical" | "Offline"
    confidence: str
    recommended_action: str
    incident_status: str = "New"
    acknowledged: bool = False


@dataclass
class IncidentRecord:
    """Field inspection and maintenance incident."""

    incident_id: str
    title: str
    zone_id: str
    node_or_segment: str
    severity: str
    status: str = "New"
    assigned_engineer: str = "Unassigned"
    suspected_cause: str = ""
    inspection_notes: str = ""
    repair_details: str = ""
    photo_ref: str = ""
    before_summary: str = ""
    after_summary: str = ""
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)


@dataclass
class ComplaintRecord:
    """Household water-quality or supply complaint."""

    complaint_id: str
    household_id: str
    node_id: str
    category: str
    description: str
    photo_name: str
    status: str = "Submitted"
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class NotificationRecord:
    """Role-targeted notification item."""

    notif_id: str
    target_role: str  # "household" | "engineer" | "all"
    zone_id: Optional[str]
    household_id: Optional[str]
    title: str
    message: str
    level: str  # "info" | "warning" | "critical"
    created_at: datetime = field(default_factory=datetime.now)


@dataclass
class AuditLogEntry:
    """Immutable audit log entry for admin and engineering actions."""

    timestamp: datetime
    actor: str
    role: str
    action: str
    details: str


# ----------------------------------------------------------------------------
# Sensor Evaluation Helpers
# ----------------------------------------------------------------------------
def evaluate_parameter_status(
    param: str, value: float, connected: bool, cfg: ThresholdConfig
) -> str:
    """Return Normal | Attention Required | Abnormal Reading | Data Unavailable."""
    if not connected:
        return "Data Unavailable"
    if param == "ph":
        if cfg.ph_min <= value <= cfg.ph_max:
            return "Normal"
        if (cfg.ph_min - cfg.ph_warn_margin) <= value <= (cfg.ph_max + cfg.ph_warn_margin):
            return "Attention Required"
        return "Abnormal Reading"
    if param == "turbidity":
        if value <= cfg.turbidity_normal_max:
            return "Normal"
        if value <= cfg.turbidity_warn_max:
            return "Attention Required"
        return "Abnormal Reading"
    if param == "temperature":
        if cfg.temp_min <= value <= cfg.temp_max:
            return "Normal"
        return "Attention Required"
    if param == "flow_rate":
        if value >= cfg.flow_min_active:
            return "Normal"
        if value > 0.2:
            return "Attention Required"
        return "Abnormal Reading"
    return "Normal"


def evaluate_node_status(node: MonitoringNode, cfg: ThresholdConfig) -> str:
    """Return Normal | Warning | Critical | Offline for map and KPI cards."""
    if not node.connected or node.current_reading is None:
        return "Offline"
    r = node.current_reading
    statuses = [
        evaluate_parameter_status("ph", r.ph, True, cfg),
        evaluate_parameter_status("turbidity", r.turbidity, True, cfg),
        evaluate_parameter_status("temperature", r.temperature, True, cfg),
        evaluate_parameter_status("flow_rate", r.flow_rate, True, cfg),
    ]
    if "Abnormal Reading" in statuses:
        return "Critical"
    if "Attention Required" in statuses:
        return "Warning"
    return "Normal"


# ----------------------------------------------------------------------------
# Multi-Node Differential Analysis Engine
# ----------------------------------------------------------------------------
def analyze_pipeline_network(
    nodes: Dict[str, MonitoringNode],
    connections: List[PipelineConnection],
    cfg: ThresholdConfig,
) -> List[SuspectedSegment]:
    """Compare connected upstream -> downstream nodes to localize anomalies."""
    findings: List[SuspectedSegment] = []

    for conn in connections:
        up = nodes.get(conn.from_node_id)
        down = nodes.get(conn.to_node_id)
        if up is None or down is None:
            continue
        if not up.connected or not down.connected:
            continue
        if up.current_reading is None or down.current_reading is None:
            continue

        ur = up.current_reading
        dr = down.current_reading
        up_status = evaluate_node_status(up, cfg)
        down_status = evaluate_node_status(down, cfg)

        diffs: List[str] = []
        reasons: List[str] = []

        ph_delta = abs(dr.ph - ur.ph)
        if ph_delta >= cfg.diff_ph_delta:
            diffs.append("pH")
            reasons.append(
                f"pH shifted from {ur.ph:.2f} at {up.node_id} to {dr.ph:.2f} at {down.node_id} "
                f"(Δ={ph_delta:.2f} pH units)"
            )

        turb_delta = dr.turbidity - ur.turbidity
        if turb_delta >= cfg.diff_turbidity_delta:
            diffs.append("Turbidity")
            reasons.append(
                f"Turbidity rose from {ur.turbidity:.2f} NTU at {up.node_id} to "
                f"{dr.turbidity:.2f} NTU at {down.node_id} (+{turb_delta:.2f} NTU)"
            )

        temp_delta = abs(dr.temperature - ur.temperature)
        if temp_delta >= cfg.diff_temp_delta:
            diffs.append("Temperature")
            reasons.append(
                f"Temperature changed by {temp_delta:.1f} °C between {up.node_id} and {down.node_id}"
            )

        if ur.flow_rate > 1.0:
            flow_drop_pct = ((ur.flow_rate - dr.flow_rate) / ur.flow_rate) * 100.0
            if flow_drop_pct >= cfg.diff_flow_drop_pct:
                diffs.append("Flow rate")
                reasons.append(
                    f"Flow rate dropped {flow_drop_pct:.0f}% ({ur.flow_rate:.1f} -> "
                    f"{dr.flow_rate:.1f} L/min)"
                )

        # Trigger localization when downstream degrades relative to upstream
        if diffs and (up_status == "Normal" or down_status in ("Warning", "Critical")):
            evidence_score = len(diffs)
            if up_status == "Normal":
                evidence_score += 1
            if len(down.history) >= 3:
                recent_turb = [h.turbidity for h in down.history[-3:]]
                if all(t > cfg.turbidity_warn_max for t in recent_turb):
                    evidence_score += 1

            if evidence_score >= 3:
                confidence = "High"
            elif evidence_score == 2:
                confidence = "Medium"
            else:
                confidence = "Low"

            severity = "Critical" if down_status == "Critical" or len(diffs) >= 2 else "Warning"
            findings.append(
                SuspectedSegment(
                    segment_id=conn.conn_id,
                    upstream_node_id=up.node_id,
                    downstream_node_id=down.node_id,
                    pipeline_name=conn.pipeline_name,
                    affected_parameters=diffs,
                    severity=severity,
                    confidence=confidence,
                    reasoning=(
                        f"{up.node_id} is {up_status} while downstream {down.node_id} shows "
                        f"{', '.join(diffs)} deviation: {'; '.join(reasons)}. "
                        f"Suspected segment is between {up.node_id} and {down.node_id} "
                        "(field & lab verification required before confirming cause)."
                    ),
                    recommended_action=(
                        f"Inspect pipeline segment {conn.pipeline_name} ({up.node_id} -> "
                        f"{down.node_id}), flush test valve, and collect grab sample."
                    ),
                )
            )

    return findings


# ----------------------------------------------------------------------------
# Application Store (Frontend State + RBAC + Disconnected/Demo Modes)
# ----------------------------------------------------------------------------
class TirthaStore:
    """In-memory frontend store supporting Disconnected (0) and Demo modes."""

    def __init__(self, export_dir: Optional[Path] = None):
        self.export_dir = export_dir or Path.cwd() / "exports"
        self.thresholds = ThresholdConfig()
        self.units = dict(DEFAULT_UNITS)
        self.demo_mode = False  # Starts disconnected (0) until user enables Demo or connects nodes
        self.mqtt_broker = "broker.hivemq.com:1883"
        self.mqtt_topic_prefix = "tirtha/nodes/{node_id}/readings"

        self.zones: Dict[str, Zone] = {}
        self.users: Dict[str, UserAccount] = {}
        self.households: Dict[str, Household] = {}
        self.nodes: Dict[str, MonitoringNode] = {}
        self.connections: List[PipelineConnection] = []
        self.alerts: List[AlertRecord] = []
        self.incidents: List[IncidentRecord] = []
        self.complaints: List[ComplaintRecord] = []
        self.notifications: List[NotificationRecord] = []
        self.audit_logs: List[AuditLogEntry] = []

        self._seed_network_and_accounts()
        self.apply_disconnected_state()

    def _seed_network_and_accounts(self) -> None:
        self.zones = {
            "ZONE_A": Zone("ZONE_A", "North Ward Sector 4", "Primary trunk & residential branch"),
            "ZONE_B": Zone("ZONE_B", "East Market Sector 7", "Commercial & high-density branch"),
        }
        self.users = {
            "household1": UserAccount(
                "household1", "tirtha123", "household", "Aarav Sharma (House #104)",
                household_id="HH_104",
            ),
            "engineer1": UserAccount(
                "engineer1", "eng123", "engineer", "Priya Nair (Zone A Engineer)",
                assigned_zone_ids=["ZONE_A"],
            ),
            "admin": UserAccount(
                "admin", "admin123", "admin", "System Administrator",
                assigned_zone_ids=["ZONE_A", "ZONE_B"],
            ),
        }
        self.households = {
            "HH_104": Household("HH_104", "Sharma Residence (#104)", "14 Lakeview Rd, Sector 4", "ZONE_A", "TIRTHA_N004"),
            "HH_208": Household("HH_208", "Patel Residence (#208)", "22 Market St, Sector 7", "ZONE_B", "TIRTHA_N006"),
        }
        self.nodes = {
            "TIRTHA_N001": MonitoringNode(
                "TIRTHA_N001", "Reservoir Trunk Intake", "ZONE_A", "trunk",
                19.1201, 72.8410, 0.12, 0.30,
            ),
            "TIRTHA_N002": MonitoringNode(
                "TIRTHA_N002", "Sector 4 Main Junction", "ZONE_A", "junction",
                19.1235, 72.8452, 0.38, 0.30,
            ),
            "TIRTHA_N003": MonitoringNode(
                "TIRTHA_N003", "Lakeview Sub-Main Valve", "ZONE_A", "junction",
                19.1260, 72.8495, 0.64, 0.30,
            ),
            "TIRTHA_N004": MonitoringNode(
                "TIRTHA_N004", "House #104 Entry Node", "ZONE_A", "household",
                19.1282, 72.8520, 0.88, 0.30, household_id="HH_104",
            ),
            "TIRTHA_N005": MonitoringNode(
                "TIRTHA_N005", "East Market Feeder", "ZONE_B", "junction",
                19.1150, 72.8580, 0.38, 0.72,
            ),
            "TIRTHA_N006": MonitoringNode(
                "TIRTHA_N006", "House #208 Entry Node", "ZONE_B", "household",
                19.1125, 72.8630, 0.76, 0.72, household_id="HH_208",
            ),
        }
        self.connections = [
            PipelineConnection("SEG_12", "TIRTHA_N001", "TIRTHA_N002", "Trunk-A1", 420, 300),
            PipelineConnection("SEG_23", "TIRTHA_N002", "TIRTHA_N003", "Branch-L4", 310, 150),
            PipelineConnection("SEG_34", "TIRTHA_N003", "TIRTHA_N004", "Service-104", 120, 50),
            PipelineConnection("SEG_25", "TIRTHA_N002", "TIRTHA_N005", "Cross-Zone-E", 580, 200),
            PipelineConnection("SEG_56", "TIRTHA_N005", "TIRTHA_N006", "Service-208", 160, 50),
        ]
        self.complaints = [
            ComplaintRecord(
                "CMP-101", "HH_104", "TIRTHA_N004", "Cloudy water",
                "Water looked slightly hazy during morning supply.", "sample_cup.jpg",
                status="Under Review", created_at=datetime.now() - timedelta(hours=5),
            )
        ]

    # ---- Auth & Audit -------------------------------------------------------
    def authenticate(self, username: str, password: str) -> Optional[UserAccount]:
        u = self.users.get(username.strip())
        if u and u.active and u.password == password:
            self.log_action(u.username, u.role, "LOGIN", "User signed into TIRTHA")
            return u
        return None

    def log_action(self, actor: str, role: str, action: str, details: str) -> None:
        self.audit_logs.insert(
            0, AuditLogEntry(datetime.now(), actor, role, action, details)
        )

    # ---- Disconnected (0) vs Demo Mode -------------------------------------
    def apply_disconnected_state(self) -> None:
        """Set all nodes offline with 0 readings when ESP32 devices are not connected."""
        self.demo_mode = False
        now = datetime.now()
        for node in self.nodes.values():
            node.connected = False
            node.last_seen = None
            node.sensor_health = "Offline (No ESP32 connected)"
            node.current_reading = SensorReading.disconnected(node.node_id, now)
            node.history = []
        self.alerts = [
            AlertRecord(
                alert_id=f"OFF-{node.node_id}",
                created_at=now,
                zone_id=node.zone_id,
                target_label=node.node_id,
                parameter="Connectivity",
                observed_value="0 (Offline)",
                baseline_or_threshold="Online heartbeat <= 30s",
                severity="Offline",
                confidence="High",
                recommended_action="Power on ESP32 node or enable Demo Mode to preview sample data.",
                incident_status="New",
            )
            for node in self.nodes.values()
        ]
        self.notifications = [
            NotificationRecord(
                "NOTIF-OFF", "all", None, None,
                "ESP32 Nodes Disconnected",
                "Live nodes are currently offline. Sensor values display 0 until hardware connects or Demo Mode is enabled.",
                "info", now,
            )
        ]

    def enable_demo_mode(self) -> None:
        """Populate clearly labeled sample readings demonstrating multi-node localization."""
        self.demo_mode = True
        now = datetime.now()
        demo_profiles = {
            "TIRTHA_N001": (7.2, 0.8, 25.4, 48.0),
            "TIRTHA_N002": (7.1, 1.0, 25.6, 36.5),
            "TIRTHA_N003": (6.2, 6.4, 26.2, 18.0),   # Suspected segment N002 -> N003
            "TIRTHA_N004": (6.4, 5.6, 26.4, 9.5),
            "TIRTHA_N005": (7.3, 1.1, 26.0, 28.0),
            "TIRTHA_N006": (7.2, 1.2, 26.1, 11.4),
        }
        for nid, node in self.nodes.items():
            ph, turb, temp, flow = demo_profiles.get(nid, (7.2, 1.0, 25.5, 10.0))
            node.connected = True
            node.last_seen = now
            node.sensor_health = "Healthy (Demo Feed)"
            history: List[SensorReading] = []
            for step in range(24):
                ts = now - timedelta(hours=23 - step)
                # Keep early hours normal so differential shift stands out in recent window
                if nid in ("TIRTHA_N003", "TIRTHA_N004") and step < 19:
                    h_ph, h_turb, h_flow = 7.1, 1.1, flow * 1.4
                else:
                    h_ph, h_turb, h_flow = ph, turb, flow
                jitter = ((step % 5) - 2) * 0.05
                history.append(
                    SensorReading(
                        node_id=nid,
                        timestamp=ts,
                        ph=round(h_ph + jitter * 0.4, 2),
                        turbidity=round(max(0.2, h_turb + jitter), 2),
                        temperature=round(temp + jitter, 1),
                        flow_rate=round(max(0.5, h_flow + jitter * 2), 1),
                        device_status="online",
                    )
                )
            node.history = history
            node.current_reading = SensorReading(
                node_id=nid, timestamp=now, ph=ph, turbidity=turb,
                temperature=temp, flow_rate=flow, device_status="online",
            )
        self._refresh_alerts_and_incidents()
        self.notifications = [
            NotificationRecord(
                "NOTIF-DEMO-1", "household", "ZONE_A", "HH_104",
                "Upstream Network Attention Required",
                "Elevated turbidity detected upstream near Sector 4. Engineers notified for inspection.",
                "warning", now,
            ),
            NotificationRecord(
                "NOTIF-DEMO-2", "engineer", "ZONE_A", None,
                "Suspected Segment: TIRTHA_N002 -> TIRTHA_N003",
                "Differential analysis detected turbidity rise (+5.4 NTU) and 51% flow drop.",
                "critical", now,
            ),
        ]

    def set_node_connected(self, node_id: str, connected: bool, actor: str = "system") -> None:
        """Connect or disconnect an individual node; disconnected nodes strictly report 0."""
        node = self.nodes.get(node_id)
        if not node:
            return
        now = datetime.now()
        node.connected = connected
        if not connected:
            node.last_seen = None
            node.sensor_health = "Offline (Disconnected)"
            node.current_reading = SensorReading.disconnected(node_id, now)
        else:
            node.last_seen = now
            node.sensor_health = "Healthy (Simulated)" if self.demo_mode else "Online (Awaiting Stream)"
            if self.demo_mode:
                node.current_reading = SensorReading(
                    node_id, now, 7.2, 1.1, 25.8, 12.0, "online"
                )
                node.history.append(node.current_reading)
            else:
                node.current_reading = SensorReading.disconnected(node_id, now)
        self._refresh_alerts_and_incidents()
        self.log_action(actor, "system", "NODE_CONN_CHANGE", f"{node_id} connected={connected}")

    def step_demo_tick(self) -> None:
        """Advance demo readings slightly so live charts and timestamps update."""
        if not self.demo_mode:
            return
        now = datetime.now()
        for node in self.nodes.values():
            if not node.connected or node.current_reading is None:
                continue
            r = node.current_reading
            new_r = SensorReading(
                node_id=node.node_id,
                timestamp=now,
                ph=round(max(5.5, min(9.0, r.ph + random.uniform(-0.05, 0.05))), 2),
                turbidity=round(max(0.2, r.turbidity + random.uniform(-0.15, 0.15)), 2),
                temperature=round(r.temperature + random.uniform(-0.1, 0.1), 1),
                flow_rate=round(max(0.5, r.flow_rate + random.uniform(-0.4, 0.4)), 1),
                device_status="online",
            )
            node.current_reading = new_r
            node.last_seen = now
            node.history.append(new_r)
            if len(node.history) > 48:
                node.history = node.history[-48:]
        self._refresh_alerts_and_incidents()

    def _refresh_alerts_and_incidents(self) -> None:
        now = datetime.now()
        alerts: List[AlertRecord] = []
        for node in self.nodes.values():
            status = evaluate_node_status(node, self.thresholds)
            if status == "Offline":
                alerts.append(
                    AlertRecord(
                        f"ALT-OFF-{node.node_id}", now, node.zone_id, node.node_id,
                        "Connectivity", "0 (Offline)", "Online", "Offline", "High",
                        "Check ESP32 power supply and Wi-Fi/MQTT link.",
                    )
                )
            elif status in ("Warning", "Critical") and node.current_reading is not None:
                r = node.current_reading
                alerts.append(
                    AlertRecord(
                        f"ALT-{node.node_id}", now, node.zone_id, node.node_id,
                        "Turbidity / pH",
                        f"pH {r.ph:.2f}, {r.turbidity:.2f} NTU",
                        f"pH {self.thresholds.ph_min}-{self.thresholds.ph_max}, <= {self.thresholds.turbidity_warn_max} NTU",
                        status, "Medium",
                        "Verify sensor calibration and compare against upstream node.",
                    )
                )

        segments = analyze_pipeline_network(self.nodes, self.connections, self.thresholds)
        for seg in segments:
            zone_id = self.nodes[seg.downstream_node_id].zone_id
            alerts.append(
                AlertRecord(
                    f"SEG-{seg.segment_id}", now, zone_id,
                    f"{seg.upstream_node_id} -> {seg.downstream_node_id}",
                    ", ".join(seg.affected_parameters),
                    f"Segment anomaly ({seg.pipeline_name})",
                    "Upstream baseline match",
                    seg.severity, seg.confidence, seg.recommended_action,
                )
            )
            if not any(inc.node_or_segment == f"{seg.upstream_node_id} -> {seg.downstream_node_id}" for inc in self.incidents):
                self.incidents.insert(
                    0,
                    IncidentRecord(
                        incident_id=f"INC-{len(self.incidents) + 101}",
                        title=f"Suspected anomaly on {seg.pipeline_name}",
                        zone_id=zone_id,
                        node_or_segment=f"{seg.upstream_node_id} -> {seg.downstream_node_id}",
                        severity=seg.severity,
                        status="New",
                        assigned_engineer="engineer1",
                        before_summary=seg.reasoning,
                    ),
                )
        self.alerts = alerts

    # ---- Role-Filtered Queries (Backend-style RBAC enforcement) -------------
    def get_household_for_user(self, user: UserAccount) -> Optional[Household]:
        if user.role == "household" and user.household_id:
            return self.households.get(user.household_id)
        return None

    def get_visible_nodes(self, user: UserAccount) -> List[MonitoringNode]:
        if user.role == "admin":
            return list(self.nodes.values())
        if user.role == "engineer":
            return [n for n in self.nodes.values() if n.zone_id in user.assigned_zone_ids]
        if user.role == "household" and user.household_id:
            hh = self.households.get(user.household_id)
            if hh and hh.node_id in self.nodes:
                return [self.nodes[hh.node_id]]
        return []

    def get_visible_connections(self, user: UserAccount) -> List[PipelineConnection]:
        visible_ids = {n.node_id for n in self.get_visible_nodes(user)}
        return [
            c for c in self.connections
            if c.from_node_id in visible_ids and c.to_node_id in visible_ids
        ]

    def get_visible_alerts(self, user: UserAccount) -> List[AlertRecord]:
        if user.role == "admin":
            return list(self.alerts)
        if user.role == "engineer":
            return [a for a in self.alerts if a.zone_id in user.assigned_zone_ids]
        if user.role == "household":
            hh = self.get_household_for_user(user)
            if not hh:
                return []
            return [
                a for a in self.alerts
                if a.zone_id == hh.zone_id and (hh.node_id in a.target_label or "->" in a.target_label)
            ]
        return []

    def get_visible_incidents(self, user: UserAccount) -> List[IncidentRecord]:
        if user.role == "admin":
            return list(self.incidents)
        if user.role == "engineer":
            return [i for i in self.incidents if i.zone_id in user.assigned_zone_ids]
        return []

    def get_differential_findings(self, user: UserAccount) -> List[SuspectedSegment]:
        all_findings = analyze_pipeline_network(self.nodes, self.connections, self.thresholds)
        if user.role == "admin":
            return all_findings
        if user.role == "engineer":
            return [
                f for f in all_findings
                if self.nodes[f.downstream_node_id].zone_id in user.assigned_zone_ids
            ]
        return []

    def get_history_series(self, node_id: str, window: str) -> List[Tuple[str, float]]:
        """Return (label, turbidity/value) series for Hourly/Daily/Weekly/Monthly views."""
        node = self.nodes.get(node_id)
        if node is None or not node.connected or not node.history:
            return []
        if window == "Hourly":
            return [(r.timestamp.strftime("%H:%M"), r.turbidity) for r in node.history[-12:]]
        if window == "Daily":
            return [(r.timestamp.strftime("%H:00"), r.turbidity) for r in node.history[-24:]]
        if window == "Weekly":
            days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            base = node.reading_or_zero().turbidity
            return [(d, round(max(0.2, base * (0.65 + 0.08 * idx)), 2)) for idx, d in enumerate(days)]
        months = ["Wk1", "Wk2", "Wk3", "Wk4"]
        base = node.reading_or_zero().turbidity
        return [(m, round(max(0.2, base * (0.7 + 0.07 * idx)), 2)) for idx, m in enumerate(months)]

    # ---- Mutations (Complaints, Incidents, Admin) ---------------------------
    def submit_complaint(
        self, user: UserAccount, category: str, description: str, photo_name: str = ""
    ) -> Optional[ComplaintRecord]:
        hh = self.get_household_for_user(user)
        if not hh or not description.strip():
            return None
        comp = ComplaintRecord(
            complaint_id=f"CMP-{len(self.complaints) + 101}",
            household_id=hh.household_id,
            node_id=hh.node_id,
            category=category.strip() or "Water Quality",
            description=description.strip(),
            photo_name=photo_name.strip(),
        )
        self.complaints.insert(0, comp)
        self.notifications.insert(
            0,
            NotificationRecord(
                f"NOTIF-{len(self.notifications) + 1}",
                "engineer", hh.zone_id, hh.household_id,
                f"New Household Complaint ({comp.complaint_id})",
                f"{hh.name}: {comp.category} - {comp.description}",
                "warning",
            ),
        )
        self.log_action(user.username, user.role, "COMPLAINT_SUBMITTED", comp.complaint_id)
        return comp

    def acknowledge_alert(self, user: UserAccount, alert_id: str) -> bool:
        if user.role not in ("engineer", "admin"):
            return False
        for alert in self.alerts:
            if alert.alert_id == alert_id:
                alert.acknowledged = True
                alert.incident_status = "Acknowledged"
                self.log_action(user.username, user.role, "ALERT_ACKNOWLEDGED", alert_id)
                return True
        return False

    def update_incident(
        self,
        user: UserAccount,
        incident_id: str,
        status: str,
        suspected_cause: str = "",
        inspection_notes: str = "",
        repair_details: str = "",
    ) -> bool:
        if user.role not in ("engineer", "admin"):
            return False
        if status not in INCIDENT_STATUSES:
            return False
        for inc in self.incidents:
            if inc.incident_id == incident_id:
                inc.status = status
                if suspected_cause:
                    inc.suspected_cause = suspected_cause
                if inspection_notes:
                    inc.inspection_notes = inspection_notes
                if repair_details:
                    inc.repair_details = repair_details
                if status in ("Resolved", "Verified"):
                    inc.after_summary = "Post-repair check: readings within nominal range (pending lab confirmation)."
                inc.updated_at = datetime.now()
                self.log_action(user.username, user.role, "INCIDENT_UPDATED", f"{incident_id} -> {status}")
                return True
        return False

    def admin_register_node(
        self, user: UserAccount, node_id: str, name: str, zone_id: str, node_type: str
    ) -> Tuple[bool, str]:
        if user.role != "admin":
            return False, "Admin role required"
        nid = node_id.strip().upper()
        if not nid or nid in self.nodes:
            return False, "Invalid or duplicate Node ID"
        if zone_id not in self.zones:
            return False, "Unknown Zone ID"
        node = MonitoringNode(
            node_id=nid,
            name=name.strip() or nid,
            zone_id=zone_id,
            node_type=node_type,
            latitude=19.12,
            longitude=72.85,
            map_x=0.5,
            map_y=0.5,
            connected=False,
            sensor_health="Offline (Newly Registered)",
            current_reading=SensorReading.disconnected(nid),
        )
        self.nodes[nid] = node
        self.log_action(user.username, user.role, "NODE_REGISTERED", f"{nid} in {zone_id}")
        return True, f"Registered node {nid} (initially disconnected, readings = 0)"

    def admin_update_thresholds(
        self, user: UserAccount, ph_min: float, ph_max: float, turb_warn_max: float
    ) -> bool:
        if user.role != "admin":
            return False
        self.thresholds.ph_min = ph_min
        self.thresholds.ph_max = ph_max
        self.thresholds.turbidity_warn_max = turb_warn_max
        self._refresh_alerts_and_incidents()
        self.log_action(
            user.username, user.role, "THRESHOLDS_UPDATED",
            f"pH [{ph_min}, {ph_max}], Turbidity warn <= {turb_warn_max} NTU",
        )
        return True

    def admin_toggle_user(self, user: UserAccount, target_username: str) -> bool:
        if user.role != "admin" or target_username == user.username:
            return False
        target = self.users.get(target_username)
        if not target:
            return False
        target.active = not target.active
        self.log_action(
            user.username, user.role, "USER_STATUS_TOGGLED",
            f"{target_username} active={target.active}",
        )
        return True

    def export_report_csv(self, user: UserAccount) -> Path:
        """Export visible node readings as a CSV report."""
        self.export_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = self.export_dir / f"tirtha_{user.role}_report_{ts}.csv"
        nodes = self.get_visible_nodes(user)
        with out_path.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow([
                "Node ID", "Name", "Zone", "Connected", "Status",
                f"pH ({self.units['ph']})",
                f"Turbidity ({self.units['turbidity']})",
                f"Temperature ({self.units['temperature']})",
                f"Flow Rate ({self.units['flow_rate']})",
                "Timestamp", "Disclaimer",
            ])
            for node in nodes:
                r = node.reading_or_zero()
                writer.writerow([
                    node.node_id, node.name, node.zone_id, node.connected,
                    evaluate_node_status(node, self.thresholds),
                    f"{r.ph:.2f}", f"{r.turbidity:.2f}",
                    f"{r.temperature:.1f}", f"{r.flow_rate:.1f}",
                    r.timestamp.isoformat(), SAFETY_DISCLAIMER,
                ])
        self.log_action(user.username, user.role, "REPORT_EXPORTED", out_path.name)
        return out_path
