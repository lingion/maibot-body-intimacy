"""以临时数据库验证时间、授权、幂等和角色联动。"""

import asyncio
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("intimacy_fixture", PLUGIN / "__init__.py",
                                               submodule_search_locations=[str(PLUGIN)])
_package = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _package
_spec.loader.exec_module(_package)

from intimacy_fixture.gestation import DAY, DUE, EARLIEST_LABOR, LABOR_HOURS, PLACENTA_SECONDS, RECOVERY_DAYS
from intimacy_fixture.journal import Journal
from intimacy_fixture.physiology import effect
from intimacy_fixture.plugin import Config, IntimacyPlugin


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = Path(self.folder.name) / "case.sqlite3"
        self.db = Journal(self.file)
        self.addCleanup(lambda: self.db.db.close())
        self.raw = 20 * DAY
        self.body = {"world_t": self.raw, "ok": True, "cycle_ready": True, "cycle_enabled": True,
                     "cycle_day": 14.0, "cycle_length": 28.0, "energy": 73.0, "stress": 5.0, "pain": 0.0}
        self.p = IntimacyPlugin()
        cfg = Config.model_validate({
            "privacy":{"private_accounts":["qq:42"]},
            "autonomy":{"enabled":True,"start_hour":0,"end_hour":24,"minimum_desire":0,
                        "private_locations":["bedroom"],"devices":["hand"]},
            "simulation":{"baseline_chance":1,"peak_chance":1,"result_days":14,"gestation_speed":10}})
        self.p.set_plugin_config(cfg.model_dump())
        self.p.journal = self.db
        self.p.world_t = None
        self.p._body_at = self.p._poll_at = self.p._poll_error = self.p._task = None
        self.p._poll_failures = 0
        self.p._schedule_tickets = {}
        self.p._read_body = self.read
        self.p._location = self.place
        self.p._ctx = SimpleNamespace(chat=SimpleNamespace(get_private_streams=self.streams))
        self.cfg = cfg.simulation

    async def read(self):
        return self.body

    async def place(self):
        return {"place_id":"bedroom","location":"测试地点","current":{"kind":"rest"}}

    async def streams(self, platform):
        return {"success":True,"streams":[{"chat_type":"private","user_id":"42","stream_id":x} for x in ("p","q")]}

    def event(self, key, protection, **kwargs):
        return self.db.activity(key, "intercourse", protection, self.body, self.cfg, **kwargs)

    async def at(self, days):
        self.body["world_t"] = self.raw + days * DAY / 10
        await self.p._body()

    async def operate(self, case, action, *, request=None, **kwargs):
        return await self.p.operate_gestation(case, action, request or f"operation-{action}-key", **kwargs)

    async def test_case_persists_across_speed_pause_rollback_and_correction(self):
        active = self.event("initial", "unprotected", scope="p")["id"]
        await self.at(13.9)
        case=(await self.p.read_gestation())["gestation"]
        self.assertEqual(case["case_status"],"pending")
        await self.at(14)
        first=(await self.p.read_gestation())["gestation"]
        self.assertEqual((first["phase"],first["gestation_week"]),("first",4))
        await self.at(146)
        middle=(await self.p.read_gestation())["gestation"]
        self.assertEqual(middle["phase"],"second")
        self.assertGreater(middle["fetus"]["movement_last_24h"],0)
        self.assertEqual(len(middle["trend"]),8)
        await self.at(1)
        stalled=(await self.p.read_gestation())["gestation"]
        self.assertEqual((stalled["clock"],stalled["conception_days"]),("rollback",146))
        self.assertFalse((await self.operate(active,"labor"))["ok"])
        self.assertTrue((await self.operate(active,"rebase"))["ok"])
        restored=(await self.p.read_gestation())["gestation"]
        self.assertEqual((restored["clock"],restored["conception_days"]),("ready",146))
        await self.at(1 + EARLIEST_LABOR-146)
        self.assertEqual((await self.p.read_gestation())["gestation"]["phase"], "third")
        self.assertTrue((await self.operate(active,"labor"))["ok"])
        self.assertTrue((await self.operate(active,"labor"))["duplicate"])
        await self.at(1 + EARLIEST_LABOR-146 + 3/24)
        self.assertTrue((await self.operate(active,"pause"))["ok"])
        await self.at(1 + EARLIEST_LABOR-146 + 1 + 3/24)
        paused=(await self.p.read_gestation())["gestation"]
        self.assertAlmostEqual(paused["labor_hours"],3,places=1)
        self.assertTrue((await self.operate(active,"resume"))["ok"])
        await self.at(1 + EARLIEST_LABOR-146 + 1 + (LABOR_HOURS + .01)/24)
        waiting=(await self.p.read_gestation())["gestation"]
        self.assertEqual(waiting["phase"],"birth_ready")
        self.assertLess(waiting["body_effects"]["pain_target"],20)
        self.assertIsNone(waiting["newborn"])
        self.assertTrue((await self.operate(active,"birth"))["ok"])
        birth=(await self.p.read_gestation())["gestation"]
        self.assertTrue(birth["can_correct"])
        self.assertTrue((await self.operate(active,"feeding",feeding="lactation"))["ok"])
        self.assertTrue((await self.operate(active,"care",care="feeding"))["ok"])
        self.assertTrue((await self.operate(active,"care",care="feeding"))["duplicate"])
        self.assertTrue((await self.operate(active,"care",care="sleep",request="sleep-event-2026"))["ok"])
        born=(await self.p.read_gestation())["gestation"]["newborn"]
        self.assertEqual((born["feeding_today"],born["sleeping"]), (1, True))
        self.db.db.close()
        self.db = Journal(self.file)
        self.p.journal = self.db
        self.assertEqual((await self.p.read_gestation())["gestation"]["newborn"],born)
        self.assertTrue((await self.operate(active,"correct",reason="测试更正"))["ok"])
        corrected=(await self.p.read_gestation())["gestation"]
        self.assertTrue(corrected["active"])
        self.assertIsNone(corrected["newborn"])
        self.assertTrue(any(x["voided"] and x["type"]=="pregnancy_birth" for x in corrected["timeline"]))
        self.assertTrue((await self.operate(active,"birth",request="separate-new-birth"))["ok"])
        self.assertNotEqual((await self.p.read_gestation())["gestation"]["newborn"]["id"],born["id"])
        after = (self.body["world_t"] - self.raw) * 10 / DAY
        await self.at(after + RECOVERY_DAYS + 1)
        self.assertEqual((await self.p.read_gestation())["gestation"]["phase"],"recovered")

    async def test_scope_counts_unknown_and_protection(self):
        with self.assertRaisesRegex(ValueError,"同意"):
            self.event("denied","unprotected",consent=False)
        self.assertEqual(self.event("protected","protected",scope="p")["pregnancy"],"not_evaluated")
        with self.assertRaisesRegex(ValueError,"操作编号"):
            self.event("protected","unprotected",scope="p")
        self.assertEqual(self.event("archive","unprotected",archival=True)["pregnancy"],"archive_only")
        self.event("unprotected","unprotected",scope="p",effect=effect(self.body,self.cfg,"hand",True))
        await self.at(14)
        session = {"platform":"qq","user_id":"42","stream_id":"q"}
        state=json.loads((await self.p.tool_status(**session))["content"])
        self.assertFalse(state["pregnancy"]["pregnant"])
        self.assertEqual(state["experience"]["experience"],"unknown")
        self.assertEqual(state["experience"]["counts"]["intercourse"],0)
        self.assertIsNone(state["recovery"])
        self.assertFalse((await self.p.tool_status(**session,group_id="x"))["success"])
        all_stats=self.db.experience("none")
        self.assertEqual((all_stats["counts"]["intercourse"],all_stats["experience"],all_stats["archive_counts"]["intercourse"]),
                         (3,"experienced",1))
        own=json.loads((await self.p.tool_status(**{**session,"stream_id":"p"}))["content"])
        self.assertTrue(own["pregnancy"]["pregnant"])
        self.assertEqual(own["experience"]["counts"]["intercourse"],2)

    async def test_other_outcomes_and_historical_selection(self):
        case=self.event("first","unprotected",scope="p")["id"]
        await self.at(15)
        self.assertTrue((await self.operate(case,"other"))["ok"])
        self.assertEqual((await self.p.read_gestation())["gestation"]["recovery_target"],7)
        await self.at(23)
        next_id=self.event("next","unprotected",scope="p")["id"]
        await self.at(38)
        self.assertEqual((await self.p.read_gestation())["gestation"]["case_id"],next_id)
        self.assertEqual((await self.p.read_gestation(case))["gestation"]["phase"],"recovered")
        self.assertFalse((await self.p.read_gestation(case))["gestation"]["can_correct"])
        self.assertIn("first", (await self.p.preview_gestation(21))["gestation"]["phase"])
        self.assertEqual(len(self.db.cases()),2)

    async def test_intimacy_sensitivity_and_unknown_outcome(self):
        low=self.cfg.model_copy(update={"solo_sensitivity":0,"external_sensitivity":0,"partner_sensitivity":0})
        high=self.cfg.model_copy(update={"solo_sensitivity":100,"external_sensitivity":100,"partner_sensitivity":100})
        def trial(conf, kind):
            return effect(self.body,conf,"hand",None,random.Random(9),intensity=44,duration_minutes=12,kind=kind)
        self.assertGreater(trial(high,"masturbation")["pleasure"],trial(low,"masturbation")["pleasure"])
        self.assertGreater(trial(high,"intercourse")["pleasure"],trial(low,"intercourse")["pleasure"])
        self.assertIsNone(trial(high,"intercourse")["orgasm"])

    async def test_schedule_passes_neutral_payload_with_confirmation(self):
        case=self.event("case","unprotected",scope="p")["id"]
        await self.at(15)
        approved=[]
        async def call(name, **args):
            self.assertTrue(name.endswith(".schedule_wellbeing_slot"))
            self.assertEqual(set(args),{"start","kind","ticket"})
            self.assertTrue((await self.p.consume_schedule_ticket(**args))["ok"])
            self.assertFalse((await self.p.consume_schedule_ticket(**args))["ok"])
            approved.append(True)
            return {"ok":True,"title":"安排休息"}
        self.p._ctx.api=SimpleNamespace(call=call)
        when=(datetime.now().astimezone()+timedelta(hours=1)).isoformat()
        self.assertTrue((await self.p.schedule_gestation(case,"rest",when))["ok"])
        self.assertEqual(approved,[True])


if __name__ == "__main__":
    unittest.main()
