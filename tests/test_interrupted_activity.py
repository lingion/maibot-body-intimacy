"""中止活动的记账与日程联动回归:时间字段、时间线去重、麦织时段关闭。"""

import asyncio
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("intimacy_interrupt_fixture", PLUGIN / "__init__.py",
                                               submodule_search_locations=[str(PLUGIN)])
_package = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _package
_spec.loader.exec_module(_package)

from intimacy_interrupt_fixture.gestation import DAY
from intimacy_interrupt_fixture.journal import Journal
from intimacy_interrupt_fixture.plugin import Config, IntimacyPlugin


class InterruptedActivity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.db = Journal(Path(self.folder.name) / "case.sqlite3")
        self.addCleanup(lambda: self.db.db.close())
        self.body = {"world_t": 20 * DAY, "ok": True, "cycle_ready": True, "cycle_enabled": True,
                     "cycle_day": 14.0, "cycle_length": 28.0, "energy": 73.0, "stress": 5.0, "pain": 0.0}
        self.p = IntimacyPlugin()
        cfg = Config.model_validate({
            "privacy": {"private_accounts": ["qq:42"]},
            "autonomy": {"enabled": True, "start_hour": 0, "end_hour": 24, "minimum_desire": 0,
                         "private_locations": ["bedroom"], "devices": ["hand"]},
            "simulation": {"baseline_chance": 1, "peak_chance": 1, "result_days": 14, "gestation_speed": 1}})
        self.p.set_plugin_config(cfg.model_dump())
        self.cfg = cfg.simulation
        self.p.journal = self.db
        self.p.world_t = None
        self.p._body_at = self.p._poll_at = self.p._poll_error = self.p._task = None
        self.p._poll_failures = 0
        self.p._schedule_tickets = {}
        self.calls = []

        async def read():
            return self.body

        async def place():
            return {"place_id": "bedroom", "location": "卧室", "current": {"kind": "rest"}}

        async def streams(platform):
            return {"success": True, "streams": [
                {"chat_type": "private", "user_id": "42", "stream_id": x} for x in ("p", "q")]}

        async def call(name, **kw):
            self.calls.append((name, kw))
            if name.endswith("create_activity_slot"):
                return {"ok": True, "plan_id": "plan-1"}
            return {"ok": True}

        self.p._read_body = read
        self.p._location = place
        self.p._ctx = SimpleNamespace(chat=SimpleNamespace(get_private_streams=streams),
                                      api=SimpleNamespace(call=call))

    def running_detail(self, ident="auto:x1", origin="chat", scope="p"):
        return {"id": ident, "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "started_world_t": self.body["world_t"], "place_id": "bedroom",
                "until": self.body["world_t"] + 600, "duration": 10, "intensity": 60,
                "device": "hand", "location": "卧室", "origin": origin, "scope": scope}

    def test_interrupted_event_records_world_time(self):
        detail = self.running_detail()
        self.db.start_activity(detail)
        self.assertTrue(self.db.resolve_activity(detail, body=self.body, settings=self.cfg,
                                                 reason="角色主动中止"))
        row = self.db.db.execute("SELECT details FROM events WHERE kind='activity_interrupted'").fetchone()
        values = json.loads(row[0])
        self.assertEqual(values.get("world_t"), self.body["world_t"])
        self.assertEqual(values.get("scope"), "p")
        self.assertEqual(values.get("origin"), "chat")

    def test_timeline_shows_one_row_for_interrupted_activity(self):
        detail = self.running_detail()
        self.db.start_activity(detail)
        self.db.resolve_activity(detail, body=self.body, settings=self.cfg, reason="角色主动中止")
        rows = [e for e in self.db.body_events() if e["id"].startswith(detail["id"])]
        self.assertEqual([e["stage"] for e in rows], ["interrupted"])
        self.assertEqual(rows[0]["id"], detail["id"] + ":end")

    async def test_phase_interrupt_closes_maiweave_slot(self):
        detail = self.running_detail(ident="auto:x2")
        detail["maiweave_plan_id"] = "plan-9"
        self.assertTrue(self.db.start_activity(detail))
        case = self.db.activity("preg", "intercourse", "unprotected", self.body, self.cfg, scope="p")["id"]
        self.body["world_t"] = 20 * DAY + 260 * DAY
        await self.p._body()
        self.assertTrue(self.db.transition_gestation(case, "labor", self.body["world_t"], scope="p")["ok"])
        self.body["world_t"] += 11 * 3600
        await self.p._body()
        self.assertTrue(self.db.transition_gestation(case, "birth", self.body["world_t"], scope="p")["ok"])
        self.assertEqual(self.db.gestation(self.body["world_t"], scope="p")["phase"], "placenta")
        self.calls.clear()
        await self.p._advance_activity(self.db.running(), self.body)
        self.assertIsNone(self.db.running())
        closed = [(n, kw) for n, kw in self.calls if n.endswith("close_activity_slot")]
        self.assertEqual(closed, [("ilworkcn.maiweave.close_activity_slot",
                                   {"plan_id": "plan-9", "status": "cancelled"})])

    async def test_autonomy_off_interrupt_closes_maiweave_slot(self):
        detail = self.running_detail(origin="autonomous", scope="")
        detail["maiweave_plan_id"] = "plan-off"
        self.assertTrue(self.db.start_activity(detail))
        cfg = Config.model_validate({
            "privacy": {"private_accounts": ["qq:42"]},
            "autonomy": {"enabled": False, "start_hour": 0, "end_hour": 24, "minimum_desire": 0,
                         "private_locations": ["bedroom"], "devices": ["hand"]}})
        self.p.set_plugin_config(cfg.model_dump())
        self.calls.clear()
        await self.p._advance_activity(self.db.running(), self.body)
        self.assertIsNone(self.db.running())
        closed = [(n, kw) for n, kw in self.calls if n.endswith("close_activity_slot")]
        self.assertEqual(closed, [("ilworkcn.maiweave.close_activity_slot",
                                   {"plan_id": "plan-off", "status": "cancelled"})])


if __name__ == "__main__":
    unittest.main()