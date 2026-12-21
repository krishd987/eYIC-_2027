"""Unit tests for TIRTHA core logic, RBAC, disconnected 0 mode, and differential analysis."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tirtha_core import (  # noqa: E402
    SAFETY_DISCLAIMER,
    TirthaStore,
    evaluate_node_status,
)


class TirthaCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TirthaStore(export_dir=Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_disconnected_nodes_default_to_zero(self) -> None:
        self.assertFalse(self.store.demo_mode)
        for node in self.store.nodes.values():
            self.assertFalse(node.connected)
            r = node.reading_or_zero()
            self.assertEqual(r.ph, 0.0)
            self.assertEqual(r.turbidity, 0.0)
            self.assertEqual(r.temperature, 0.0)
            self.assertEqual(r.flow_rate, 0.0)
            self.assertEqual(evaluate_node_status(node, self.store.thresholds), "Offline")

    def test_demo_mode_localizes_suspected_segment(self) -> None:
        self.store.enable_demo_mode()
        eng = self.store.authenticate("engineer1", "eng123")
        self.assertIsNotNone(eng)
        findings = self.store.get_differential_findings(eng)
        self.assertTrue(len(findings) >= 1)
        seg = findings[0]
        self.assertEqual(seg.upstream_node_id, "TIRTHA_N002")
        self.assertEqual(seg.downstream_node_id, "TIRTHA_N003")
        self.assertIn("Turbidity", seg.affected_parameters)
        self.assertIn(seg.confidence, ("Medium", "High"))

    def test_rbac_scopes_household_and_engineer(self) -> None:
        hh_user = self.store.authenticate("household1", "tirtha123")
        eng_user = self.store.authenticate("engineer1", "eng123")
        admin_user = self.store.authenticate("admin", "admin123")
        self.assertEqual([n.node_id for n in self.store.get_visible_nodes(hh_user)], ["TIRTHA_N004"])
        eng_zones = {n.zone_id for n in self.store.get_visible_nodes(eng_user)}
        self.assertEqual(eng_zones, {"ZONE_A"})
        self.assertEqual(len(self.store.get_visible_nodes(admin_user)), 6)

    def test_complaint_incident_and_csv_export(self) -> None:
        self.store.enable_demo_mode()
        hh_user = self.store.authenticate("household1", "tirtha123")
        comp = self.store.submit_complaint(hh_user, "Odor", "Metallic smell", "img.jpg")
        self.assertIsNotNone(comp)
        csv_path = self.store.export_report_csv(hh_user)
        content = csv_path.read_text(encoding="utf-8")
        self.assertIn("TIRTHA_N004", content)
        self.assertIn(SAFETY_DISCLAIMER, content)

        eng = self.store.authenticate("engineer1", "eng123")
        inc = self.store.get_visible_incidents(eng)[0]
        ok = self.store.update_incident(eng, inc.incident_id, "Verified", repair_details="Valve flushed")
        self.assertTrue(ok)
        self.assertEqual(inc.status, "Verified")


if __name__ == "__main__":
    unittest.main()
