"""私密事件、概率判定和怀孕状态使用同一份持久日志。"""

from datetime import datetime
import json
from pathlib import Path
import secrets
import sqlite3
from uuid import uuid4

from .physiology import conception_window, decayed
from .pregnancy_store import CASE_LABELS, PregnancyStore
from .development import pulse, snapshot


DAY_SECONDS = 86400
LABELS = {
    "masturbation": "自慰", "intercourse": "性交", "pregnancy_confirmed": "模拟怀孕确认",
    "pregnancy_negative": "模拟怀孕未发生", "pregnancy_ended": "模拟怀孕结束",
    "activity_interrupted": "自主活动中止",
    **CASE_LABELS,
}


class Journal(PregnancyStore):
    def __init__(self, path: Path):
        path.touch(mode=0o600, exist_ok=True)
        path.chmod(0o600)
        self.db = sqlite3.connect(path)
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, event_key TEXT UNIQUE NOT NULL, at TEXT NOT NULL, kind TEXT NOT NULL, details TEXT NOT NULL)")
            self.db.execute("CREATE INDEX IF NOT EXISTS events_at ON events(at DESC)")
            self.db.execute("CREATE TABLE IF NOT EXISTS pregnancy (event_id TEXT PRIMARY KEY, due REAL NOT NULL, conceived INTEGER NOT NULL, started REAL NOT NULL, state TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS evaluations (name TEXT PRIMARY KEY, slot INTEGER NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS running_activity (slot INTEGER PRIMARY KEY CHECK (slot=1), detail TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS record_notes (id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, at TEXT NOT NULL, note TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS body_marks (id TEXT PRIMARY KEY, stage TEXT NOT NULL, world_t REAL, at TEXT NOT NULL, location TEXT)")
            self.init_pregnancy()

    def add(self, event_key, kind, details, *, at=None):
        event_id = uuid4().hex
        at = (at or datetime.now().astimezone()).isoformat(timespec="seconds")
        result = self.db.execute("INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?)",
                                 (event_id, event_key, at, kind, json.dumps(details, ensure_ascii=False)))
        return event_id if result.rowcount else None

    def activity(self, event_key, kind, protection, body, settings, *, effect=None, location=None,
                 origin="manual", scope="", at=None, archival=False, note="", device_label=None, place_id=None, consent=True):
        with self.db:
            return self._activity(event_key, kind, protection, body, settings, effect=effect, location=location,
                                  origin=origin, scope=scope, at=at, archival=archival, note=note, device_label=device_label, place_id=place_id, consent=consent)

    def _activity(self, event_key, kind, protection, body, settings, *, effect=None, location=None,
                 origin="manual", scope="", at=None, archival=False, note="", device_label=None, place_id=None, consent=True):
        if kind == "intercourse" and (consent is not True or protection not in {"protected","unprotected","unknown"}):
            raise ValueError("性交记录需要明确同意及保护状态。")
        prior = self.db.execute("SELECT kind,details FROM events WHERE event_key=?", (event_key,)).fetchone()
        if prior:
            if prior[0] != kind or json.loads(prior[1]).get("protection") != protection:
                raise ValueError("同一操作编号不能登记不同类型或保护状态。")
            return {"duplicate": True}
        if archival:
            origin, body, effect = "archive", {}, None
        active = self.db.execute("SELECT 1 FROM pregnancy WHERE state='active' LIMIT 1").fetchone()
        details = {"protection": protection, "consent_recorded": kind == "intercourse",
                   "phase": body.get("phase", ""), "cycle_day": body.get("cycle_day"),
                   "estrogen": body.get("estrogen"), "progesterone": body.get("progesterone"),
                   "endorphin": body.get("endorphin"), "location": location, "origin": origin,
                   "world_t": body.get("world_t"), "effect": effect, "scope": scope, "note": note,
                   "device_label": device_label, "place_id": place_id}
        gestation = self.gestation(body.get("world_t")) if not active and kind == "intercourse" else None
        recovering = bool(gestation and (gestation.get("cycle_suppressed") or gestation.get("clock") == "rollback"))
        eligible = kind == "intercourse" and protection == "unprotected" and not active and not recovering and not archival
        if eligible and body.get("ok") and body.get("cycle_enabled") and body.get("cycle_ready") and body.get("reproductive_sync") != "rollback":
            _, weight = conception_window(body)
            chance = settings.baseline_chance + (settings.peak_chance - settings.baseline_chance) * weight
            details.update(pregnancy="pending", simulation_chance=round(chance, 4))
        else:
            details["pregnancy"] = ("archive_only" if archival else "cycle_unavailable" if eligible else
                                    "recovery" if recovering and kind=="intercourse" and protection=="unprotected" else "not_evaluated")
        progression = pulse(effect, settings, archived=archival) if body.get("ok") else None
        if progression is not None:
            details["development"] = progression
        event_id = self.add(event_key, kind, details, at=at)
        if details["pregnancy"] == "pending":
            world = float(body["world_t"])
            conceived = secrets.randbelow(10000) < round(chance * 10000)
            self.db.execute("INSERT INTO pregnancy VALUES (?, ?, ?, ?, 'pending')",
                             (event_id, world + settings.result_days * DAY_SECONDS, conceived, world))
            self.start_clock(event_id, world, getattr(settings, "gestation_speed", 1.0))
        if event_id and not archival:
            self._body_mark(event_id, kind, body.get("world_t"), datetime.now().astimezone().isoformat(timespec="seconds"), location)
        return {"id": event_id, **details}

    def _body_mark(self, event_id, stage, world_t, at, location):
        self.db.execute("INSERT OR IGNORE INTO body_marks VALUES (?, ?, ?, ?, ?)",
                        (event_id, stage, world_t, at, location))

    def body_events(self):
        rows = self.db.execute("""
            SELECT id, stage, world_t, at, location FROM body_marks
            UNION ALL
            SELECT id, CASE kind WHEN 'activity_interrupted' THEN 'interrupted' ELSE kind END,
                   json_extract(details, '$.world_t'), at, json_extract(details, '$.location')
              FROM events
             WHERE kind IN ('masturbation', 'intercourse', 'activity_interrupted')
               AND COALESCE(json_extract(details, '$.origin'), '') != 'archive'
               AND NOT EXISTS (SELECT 1 FROM body_marks WHERE body_marks.id IN (events.id, events.event_key || ':end'))
             ORDER BY at DESC, id DESC LIMIT 60
        """).fetchall()
        return [{"id": event_id, "stage": stage, "world_t": world_t, "at": at, "location": place}
                for event_id, stage, world_t, at, place in rows]

    def advance(self, world_t, rate=1.0):
        with self.db:
            self.advance_pregnancy(world_t, rate)

    def history(self, month, filter_name="all", scope=None, *, day=None):
        extra = {"all": "", "sexual_activity": "AND kind IN ('masturbation','intercourse')",
                 "pregnancy": "AND kind LIKE 'pregnancy_%'"}[filter_name]
        start, end = (day, day + "T24") if day else (month, month + "-32")
        rows = self.db.execute(f"SELECT id, at, kind, details FROM events WHERE at >= ? AND at < ? {extra} AND NOT EXISTS (SELECT 1 FROM pregnancy_voids WHERE event_id=events.id) ORDER BY at DESC, rowid DESC",
                               (start, end)).fetchall()
        result = []
        for key, at, kind, details in rows:
            values = json.loads(details)
            owner = values.pop("scope", "")
            if scope is not None and not owner and values.get("source_event"):
                parent = self.db.execute("SELECT json_extract(details, '$.scope') FROM events WHERE id=?",
                                         (values["source_event"],)).fetchone()
                owner = parent[0] if parent else ""
            if scope is not None and owner != scope and values.get("origin") != "autonomous":
                continue
            if scope is None:
                values["amendments"] = [{"at": time, "note": note} for time, note in self.db.execute(
                    "SELECT at,note FROM record_notes WHERE event_id=? ORDER BY id", (key,)).fetchall()]
            result.append({"id": key, "at": at, "type": kind, "label": LABELS[kind], **values})
        return result

    def append_note(self, event_id, note):
        with self.db:
            if not self.db.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
                return False
            at = datetime.now().astimezone().isoformat(timespec="seconds")
            last = self.db.execute("SELECT note FROM record_notes WHERE event_id=? ORDER BY id DESC LIMIT 1", (event_id,)).fetchone()
            if last is None or last[0] != note:
                self.db.execute("INSERT INTO record_notes(event_id,at,note) VALUES (?, ?, ?)", (event_id, at, note))
            return True

    def running(self):
        row = self.db.execute("SELECT detail FROM running_activity WHERE slot=1").fetchone()
        return json.loads(row[0]) if row else None

    def start_activity(self, detail):
        with self.db:
            result = self.db.execute("INSERT OR IGNORE INTO running_activity VALUES (1, ?)",
                                     (json.dumps(detail, ensure_ascii=False),))
            if result.rowcount != 1:
                return False
            self._body_mark(detail["id"] + ":start", "started", detail.get("started_world_t"),
                            detail["started_at"], detail["location"])
            return True

    def resolve_activity(self, running, *, body, settings, feedback=None, reason=None, location=None):
        with self.db:
            if self.running() != running:
                return False
            if reason:
                self.add(running["id"], "activity_interrupted", {"origin": running.get("origin", "autonomous"), "scope": running.get("scope", ""), "location": running["location"],
                         "outcome": reason, "started_at": running["started_at"], "world_t": body.get("world_t")})
                self._body_mark(running["id"] + ":end", "interrupted", body.get("world_t"),
                                datetime.now().astimezone().isoformat(timespec="seconds"), location or running["location"])
                # 中止即终态: started 标记与 interrupted 行并存会让时间线双行
                self.db.execute("DELETE FROM body_marks WHERE id=?", (running["id"] + ":start",))
            else:
                self._activity(running["id"], "masturbation", "not_applicable", body, settings,
                              effect=feedback, location=location or running["location"], origin=running.get("origin", "autonomous"),
                               scope=running.get("scope", ""), place_id=running.get("place_id"))
            self.db.execute("DELETE FROM running_activity WHERE slot=1")
            return True

    def begin_autonomy_check(self, now, interval_minutes):
        slot = int(now.timestamp() // (interval_minutes * 60))
        with self.db:
            result = self.db.execute("INSERT INTO evaluations(name, slot) VALUES ('autonomy', ?) "
                                     "ON CONFLICT(name) DO UPDATE SET slot=excluded.slot WHERE excluded.slot!=evaluations.slot", (slot,))
        return result.rowcount > 0

    def eligible_today(self, now, daily_max, cooldown_minutes):
        progress = self.autonomy_progress(now, cooldown_minutes)
        return progress["today"] < daily_max and progress["cooldown_minutes"] <= 0

    def autonomy_progress(self, now, cooldown_minutes, scope=None):
        day = now.date().isoformat()
        visible = """(? IS NULL OR json_extract(details,'$.scope')=?
                     OR json_extract(details,'$.origin')='autonomous')"""
        count = self.db.execute(f"SELECT count(*) FROM events WHERE kind='masturbation' AND at>=? AND at<? AND {visible}",
                                (day, day + 'T24', scope, scope)).fetchone()[0]
        row = self.db.execute(f"SELECT at FROM events WHERE kind IN ('masturbation','intercourse') AND {visible} ORDER BY at DESC LIMIT 1",
                              (scope, scope)).fetchone()
        elapsed = (now - datetime.fromisoformat(row[0])).total_seconds() / 60 if row else cooldown_minutes
        return {"today": count, "cooldown_minutes": round(max(0.0, cooldown_minutes - elapsed), 2)}

    def current_effect(self, world_t, scope=None):
        if world_t is None:
            return None
        row = self.db.execute("SELECT details FROM events WHERE kind IN ('masturbation','intercourse') "
                              "AND json_extract(details, '$.effect') IS NOT NULL AND (? IS NULL "
                              "OR json_extract(details,'$.scope')=? OR json_extract(details,'$.origin')='autonomous') "
                              "ORDER BY at DESC, rowid DESC LIMIT 1", (scope, scope)).fetchone()
        if row:
            details = json.loads(row[0])
            minutes = (world_t - details["world_t"]) / 60
            if 0 <= minutes and minutes * details["effect"].get("recovery_rate", 1.0) <= 240:
                return decayed(details["effect"], minutes)
        return None


    def development(self, settings, body, scope=None):
        if not settings.development_enabled:
            return snapshot(settings, body, {}, [], {})
        totals, devices, recent = {}, {}, []
        world = body.get("world_t") if body.get("ok") else None
        for kind, device, practice in self.db.execute("""
            SELECT kind, json_extract(details, '$.development.device'),
                   SUM(json_extract(details, '$.development.practice'))
            FROM events WHERE json_type(details,'$.development')='object'
              AND (? IS NULL OR json_extract(details,'$.scope')=? OR json_extract(details,'$.origin')='autonomous')
            GROUP BY kind, json_extract(details, '$.development.device')
        """, (scope, scope)):
            totals[kind] = totals.get(kind, 0) + (practice or 0)
            if kind=="masturbation" and device:
                devices[device] = devices.get(device, 0) + (practice or 0)
        if world is not None:
            for stamp, raw in self.db.execute("""
                SELECT json_extract(details,'$.world_t'), json_extract(details,'$.development')
                FROM events WHERE json_type(details,'$.development')='object'
                  AND (? IS NULL OR json_extract(details,'$.scope')=? OR json_extract(details,'$.origin')='autonomous')
                  AND json_extract(details,'$.world_t') BETWEEN ? AND ?
            """, (scope, scope, world - 360*12*60, world)):
                recent.append((json.loads(raw), (world-stamp)/60))
        completed = self.db.execute("""
            SELECT count(*) FROM events WHERE kind='intercourse'
                AND json_extract(details,'$.consent_recorded')=1
                AND COALESCE(json_extract(details,'$.origin'),'')!='archive'
                AND (? IS NULL OR json_extract(details,'$.scope')=?)
        """, (scope, scope)).fetchone()[0]
        return snapshot(settings, body, totals, recent, devices, completed)

    def experience(self, baseline, since="", scope=None, until=""):
        counts = {"masturbation": 0, "intercourse": 0, "protected": 0, "unprotected": 0, "unknown": 0}
        archive = {"masturbation": 0, "intercourse": 0}
        first = None
        for kind, at, raw in self.db.execute("""SELECT kind,at,details FROM events
            WHERE kind IN ('masturbation','intercourse') AND at>=? AND (?='' OR at<?)
            AND (? IS NULL OR json_extract(details,'$.scope')=? OR json_extract(details,'$.origin')='autonomous')
            ORDER BY at,rowid""", (since,until,until,scope,scope)):
            details = json.loads(raw)
            counts[kind] += 1
            if details.get("origin") == "archive":
                archive[kind] += 1
            if kind == "intercourse":
                protection = details.get("protection")
                counts[protection if protection in {"protected","unprotected","unknown"} else "unknown"] += 1
                first = first or at
        return {"counts": counts, "archive_counts": archive, "first_recorded_at": first,
                "experience": "experienced" if first or baseline=="experienced" else baseline,
                "experience_basis": "recorded" if first else "character_setting",
                "scope": "character" if scope is None else "this_chat"}
