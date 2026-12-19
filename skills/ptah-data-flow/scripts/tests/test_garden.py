"""Exercise both Ptah routes without a provider, server or credentials."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import ptah_garden as garden


class RoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target in ("socket.socket", "subprocess.Popen", "pathlib.Path.write_bytes"):
            guard = patch(target, side_effect=AssertionError(target))
            guard.start()
            self.addCleanup(guard.stop)

    def store(self, filename, data):
        (self.root / filename).write_text(json.dumps(data), encoding="utf-8")

    def test_existing_project_needs_no_binding_access_or_migration(self):
        self.store("ptah-data-flow.state.json", {"version": 2, "dataset": "world"})
        (self.root / ".env").write_text("PRIVATE_CANARY")
        with patch.object(Path, "read_bytes", side_effect=AssertionError("unexpected read")):
            route = garden.resolve(self.root)
        self.assertEqual(route, {"mode": "legacy"})
        with self.assertRaises(ValueError):
            garden.prepare(route, "summary")
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_managed_route_wins_over_stale_legacy_state(self):
        (self.root / "ptah-data-flow.state.json").write_text("invalid old handoff")
        self.store(garden.BINDING, {"datasetId": "world"})
        managed = garden.resolve(self.root)
        self.assertEqual(managed["mode"], "garden")
        self.assertEqual(garden.prepare(managed, "schema"), {
            "tool": "garden_schema", "arguments": {"datasetId": "world"}})
        with self.assertRaises(ValueError):
            garden.resolve(self.root, "second")
        self.assertEqual(garden.resolve(self.root), managed)

    def test_recover_only_permitted_pointers(self):
        route = garden.resolve(self.root, "world")
        self.assertEqual(garden.prepare(route, "resume"), {
            "tool": "garden_job", "arguments": {"datasetId": "world"}})
        for pointer, tool in [({"jobId": "001"}, "garden_job"),
                              ({"changeId": "007"}, "garden_changes")]:
            self.store(garden.HANDOFF, {
                "datasetId": "world", "revision": 3, "requestKey": "original", **pointer})
            self.assertEqual(garden.prepare(garden.resolve(self.root, "world"), "resume"),
                             {"tool": tool, "arguments": {"datasetId": "world", **pointer}})
            for dataset in (None, "other"):
                with self.assertRaises(ValueError):
                    garden.resolve(self.root, dataset)
        self.store(garden.HANDOFF, {"datasetId": "world", "credentials": "CANARY"})
        with self.assertRaises(ValueError):
            garden.resolve(self.root, "world")

    def test_bad_metadata_never_falls_back(self):
        marker = self.root / garden.BINDING
        for bad in ["", "null", "[]", '{"datasetId":" "}', '{"datasetId":"a","datasetId":"b"}',
                    '{"datasetId":"a","command":"other"}', " " * 4097]:
            marker.write_text(bad)
            with self.assertRaises(ValueError):
                garden.resolve(self.root)
        marker.unlink()
        marker.symlink_to(self.root / "absent")
        with self.assertRaises(ValueError):
            garden.resolve(self.root)
        with self.assertRaises(ValueError):
            garden.resolve(self.root / "absent")

    def test_read_only_request_drafts(self):
        managed = garden.resolve(self.root, "directory")
        body = {"operation": "audit", "check": "missing", "fields": ["yearFounded"],
                "scope": {"kind": "release", "releaseId": "opaque"},
                "externalRequests": False, "maxCost": {"amount": 0, "currency": "USD"}}
        draft = garden.prepare(managed, "audit", body, "stable-key")
        self.assertEqual(draft["arguments"]["payload"], body)
        self.assertEqual(draft["arguments"]["requestKey"], "stable-key")
        for extra in [
            {"check": "freshness", "policyVersion": "v1", "asOf": "2026-12-19"},
            {"scope": dict(body["scope"], revision=3)}, {"operation": "discover"},
            {"externalRequests": True}, {"maxCost": {"amount": 1, "currency": "USD"}},
            {"actor": "owner"}, {"fields": []}, {"fields": ["a", "a"]},
            {"query": "unregistered"}, {"scope": {"kind": "working", "revision": 2}},
        ]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                garden.prepare(managed, "audit", {**body, **extra}, "key")
        for action in ("research", "approve", "deploy", "airtable", "unknown"):
            with self.assertRaises(ValueError):
                garden.prepare(managed, action)

    def test_documented_world_draft_and_working_freshness(self):
        guide = (ROOT / "references/garden.md").read_text(encoding="utf-8")
        body = json.loads(re.search(r"<<'JSON'\n(.*?)\nJSON", guide, re.S).group(1))
        route = garden.resolve(self.root, "world")
        for check in ("evidenceAge", "freshness"):
            draft = garden.prepare(route, "audit", dict(body, check=check), "same-key")
            self.assertEqual(draft["tool"], "garden_audit")
            self.assertEqual(draft["arguments"]["payload"]["scope"]["revision"], 3)
        self.assertEqual(list(self.root.iterdir()), [])
