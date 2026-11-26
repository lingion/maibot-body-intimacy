"""妊娠时钟、阶段投影及追加式事件。由 Journal 在同一 SQLite 事务内使用。"""

from datetime import datetime
from math import floor, isfinite
from json import loads as json_load
from uuid import uuid4

from .gestation import (CARE, DAY, FEEDING, LABOR_HOURS, MILESTONES, MOVEMENT_START, PLACENTA_SECONDS,
                        SUGGESTIONS, labor_elapsed, movement_slots, recovery_length, snapshot)


CASE_LABELS = {
    "pregnancy_confirmed": "模拟怀孕确认", "pregnancy_negative": "模拟怀孕未发生",
    "pregnancy_ended": "模拟妊娠结束", "pregnancy_milestone": "妊娠里程碑",
    "pregnancy_labor": "确认产程开始", "pregnancy_labor_pause": "产程暂停",
    "pregnancy_labor_resume": "恢复产程", "pregnancy_birth": "确认出生",
    "pregnancy_placenta": "模拟胎盘阶段结束", "pregnancy_recovery": "恢复里程碑",
    "pregnancy_correction": "纠正妊娠结局", "pregnancy_clock_rebase": "重新连接妊娠时钟",
    "pregnancy_feeding": "调整喂养方式", "pregnancy_care": "新生儿照护", "pregnancy_movement": "模拟胎动",
}


class PregnancyStore:
    def init_pregnancy(self):
        self.db.execute("""CREATE TABLE IF NOT EXISTS pregnancy_clock (
            case_id TEXT PRIMARY KEY, source REAL NOT NULL, effective REAL NOT NULL, rate REAL NOT NULL
        )""")
        self.db.execute("CREATE TABLE IF NOT EXISTS pregnancy_voids (event_id TEXT PRIMARY KEY, correction_id TEXT NOT NULL)")
        self.db.execute("""CREATE INDEX IF NOT EXISTS idx_pregnancy_source
            ON events(json_extract(details, '$.source_event'), kind) WHERE kind LIKE 'pregnancy_%'""")

    def start_clock(self, case_id, world, rate):
        self.db.execute("INSERT OR IGNORE INTO pregnancy_clock VALUES (?,?,?,?)", (case_id, world, world, rate))

    def clock(self, case_id, started, world, rate=1.0, *, store=False):
        row = self.db.execute("SELECT source,effective,rate FROM pregnancy_clock WHERE case_id=?", (case_id,)).fetchone()
        if row:
            source, effective, old_rate = row
        else:
            # 旧版只有里程碑。至少保住已经登记的进度，避免首次升级恰逢身体存档回退。
            old_events = self._events(case_id, ("pregnancy_milestone","pregnancy_labor","pregnancy_birth","pregnancy_ended"))
            actual = [x["world_t"] for x in old_events if isinstance(x.get("world_t"), (int, float))]
            derived = [started + x["conception_day"]*DAY for x in old_events if isinstance(x.get("conception_day"), (int, float))]
            source = effective = max(started, *actual, *derived) if actual or derived else started
            old_rate = 1.0
        if world is None or not isfinite(world):
            return effective, "offline"
        if world + .01 < source:
            return effective, "rollback"
        value = effective + max(0.0, world - source) * old_rate
        if store and (not row or world > source or rate != old_rate):
            self.db.execute("""INSERT INTO pregnancy_clock VALUES (?,?,?,?) ON CONFLICT(case_id)
                DO UPDATE SET source=excluded.source,effective=excluded.effective,rate=excluded.rate""",
                            (case_id, max(world, source), value, rate))
        return value, "ready"

    def _cases(self, scope=None, case_id=None, include_resolved=False):
        return self.db.execute("""
            SELECT p.event_id,p.started,p.state,e.at
            FROM pregnancy p JOIN events e ON e.id=p.event_id
            WHERE (? IS NULL OR p.event_id=?) AND (? IS NULL OR json_extract(e.details, '$.scope')=?)
              AND (? OR p.state='active' OR p.state='ended')
            ORDER BY p.state='active' DESC,p.state='pending' DESC,p.started DESC,e.rowid DESC
        """, (case_id, case_id, scope, scope, include_resolved)).fetchall()

    def cases(self, scope=None):
        rows = self._cases(scope, include_resolved=True)
        return [{"id": ident, "status": state, "recorded_at": at} for ident, _, state, at in rows
                if state in {"active", "ended", "pending", "negative", "superseded"}]

    def _events(self, case_id, kinds, *, audited=False):
        placeholders = ','.join('?' for _ in kinds)
        return [{"id": event_id, "at": at, "kind": kind, **json_load(details), "voided": bool(voided)}
                for event_id, at, kind, details, voided in self.db.execute(f"""
            SELECT e.id,e.at,e.kind,e.details,v.event_id IS NOT NULL FROM events e
            LEFT JOIN pregnancy_voids v ON v.event_id=e.id
            WHERE e.kind LIKE 'pregnancy_%' AND json_extract(e.details, '$.source_event')=?
            AND e.kind IN ({placeholders}) AND (? OR v.event_id IS NULL) ORDER BY e.rowid
        """, (case_id, *kinds, audited))]

    def _ending(self, case_id):
        rows = self._events(case_id, ("pregnancy_birth", "pregnancy_ended"))
        return rows[-1] if rows else None

    def _delivery(self, case_id):
        labor = None
        for x in self._events(case_id, ("pregnancy_labor", "pregnancy_labor_pause", "pregnancy_labor_resume")):
            if "world_t" not in x:
                continue
            if x["kind"] == "pregnancy_labor":
                labor = {"world_t": x["world_t"], "paused_seconds": 0.0}
            elif labor is not None and x["kind"] == "pregnancy_labor_pause":
                labor["pause_at"] = x["world_t"]
            elif labor is not None and "pause_at" in labor:
                labor["paused_seconds"] += x["world_t"] - labor.pop("pause_at")
        return labor

    def _case_snapshot(self, case, world, *, timeline=False, rate=1.0):
        case_id, started, state, at = case
        effective, clock = self.clock(case_id, started, world, rate)
        base = dict(case_id=case_id, active=state=="active", case_status=state, clock=clock, recorded_at=at)
        due = self.db.execute("SELECT due FROM pregnancy WHERE event_id=?", (case_id,)).fetchone()[0]
        if state not in {"active", "ended"}:
            labels = {"pending": "等待妊娠判定", "negative": "模拟判定未怀孕", "superseded": "该候选已关闭"}
            return dict(base, clock_available=clock=="ready", phase_label=labels[state], newborn=None,
                        pending_days=round(max(0, due-effective)/DAY, 2) if state=="pending" else None,
                        allowed_actions=[], timeline=self._timeline(case_id) if timeline else [])
        ending = self._ending(case_id)
        labor = self._delivery(case_id)
        if state == "ended" and (not ending or "world_t" not in ending):
            return dict(base, clock_available=clock=="ready", phase_label="旧版妊娠结束记录",
                        newborn=None, allowed_actions=[], timeline=self._timeline(case_id) if timeline else [],
                        outcome=ending.get("outcome") if ending else None)
        care = self._events(case_id, ("pregnancy_feeding", "pregnancy_care")) if ending and ending["kind"]=="pregnancy_birth" else []
        feeding = next((e["feeding"] for e in reversed(care) if e["kind"]=="pregnancy_feeding"),
                       ending.get("feeding", "unknown") if ending else "unknown")
        last_feed = next((e["world_t"] for e in reversed(care) if e.get("care")=="feeding"), None)
        view = snapshot(started, effective, labor, ending, feeding, last_feed)
        view.update(base, clock_available=clock=="ready")
        if view["newborn"]:
            last_sleep = next((e for e in reversed(care) if e.get("care") in ("sleep", "wake")), None)
            view["newborn"].update(sleeping=bool(last_sleep and last_sleep.get("care")=="sleep"),
                                   last_feeding_at=next((e["at"] for e in reversed(care) if e.get("care")=="feeding"),None),
                                   last_sleep_at=last_sleep["at"] if last_sleep else None,
                                   feeding_today=sum(e.get("care")=="feeding" and effective-e["world_t"]<DAY for e in care),
                                   care_today=sum(e["kind"]=="pregnancy_care" and effective-e["world_t"]<DAY for e in care))
        if view["fetus"]:
            movement = self._events(case_id, ("pregnancy_movement",))
            view["fetus"].update(movement_last_24h=sum(effective-e["world_t"] < DAY for e in movement),
                                 last_movement_at=movement[-1]["at"] if movement else None)
        if timeline:
            view["can_correct"] = self._can_correct(case_id, started, ending) if state == "ended" else False
            view["timeline"] = self._timeline(case_id)
            view["outcome"] = ending.get("outcome") if ending else None
            view["suggestions"] = self._suggestions(view)
            is_recovery = ending is not None
            span = 14 if is_recovery else 28
            start = ending["world_t"] if ending else started
            view["trend"] = [{"day": round((point-start)/DAY, 1),
                              "values": snapshot(started, point, labor if labor and labor["world_t"]<=point else None,
                                                 ending, feeding)["hormones"]}
                             for point in [max(start, effective - span*DAY * i/7) for i in range(7,-1,-1)]]
        return view

    def _suggestions(self, view):
        if view.get("clock") != "ready":
            return []
        phase = view.get("phase")
        keys = ("rest", "check_in") if phase in {"first","second","third","due"} else (
            ("rest", "care") if phase in {"placenta","postpartum"} else
            ("rest",) if phase=="other_recovery" else ("care",) if view.get("newborn") else ())
        return [{"id": key, "label": SUGGESTIONS[key][0], "description": SUGGESTIONS[key][1]} for key in keys]

    def gestation(self, world, scope=None, *, timeline=False, case_id=None, rate=1.0):
        if case_id is not None:
            rows = self._cases(scope, case_id, include_resolved=True)
        else:
            rows = self._cases(scope)
        return self._case_snapshot(rows[0], world, timeline=timeline, rate=rate) if rows else None

    def _timeline(self, case_id):
        entries = self._events(case_id, tuple(CASE_LABELS), audited=True)
        recent_movement = {e["id"] for e in [row for row in entries if row["kind"]=="pregnancy_movement"][-30:]}
        entries = [e for e in entries if e["kind"]!="pregnancy_movement" or e["id"] in recent_movement]
        return [{"at": e["at"], "type": e["kind"], "label": e.get("label", CASE_LABELS[e["kind"]]),
                 "conception_day": e.get("conception_day"), "recovery_day": e.get("recovery_day"),
                 "voided": e["voided"], "note": e.get("reason")} for e in entries]

    def advance_pregnancy(self, world, rate=1.0):
        for case_id, started, state, _ in sorted(self._cases(include_resolved=True), key=lambda row: row[1]):
            if state not in {"active","ended","pending"}:
                continue
            ending = self._ending(case_id) if state=="ended" else None
            if state=="ended" and (not ending or "world_t" not in ending):
                continue
            existing = self.db.execute("SELECT effective FROM pregnancy_clock WHERE case_id=?", (case_id,)).fetchone()
            if ending and existing and existing[0]>=ending["world_t"]+(recovery_length(ending)+1)*DAY:
                continue
            effective, clock = self.clock(case_id, started, world, rate, store=True)
            if clock!="ready":
                continue
            if state=="pending":
                due, conceived = self.db.execute("SELECT due,conceived FROM pregnancy WHERE event_id=?", (case_id,)).fetchone()
                if effective < due:
                    continue
                active = self.db.execute("SELECT 1 FROM pregnancy WHERE state='active' LIMIT 1").fetchone()
                state = "superseded" if active else "active" if conceived else "negative"
                self.db.execute("UPDATE pregnancy SET state=? WHERE event_id=?", (state,case_id))
                if state == "superseded":
                    continue
                self.add(f"result:{case_id}", "pregnancy_confirmed" if conceived else "pregnancy_negative",
                         {"source_event":case_id, "world_t":due})
            if state in {"active","ended"}:
                self._milestones(case_id, started, effective, ending)

    def _milestones(self, case_id, started, world, ending=None):
        stop = ending["world_t"] if ending else world
        for day,key,label in MILESTONES:
            if stop >= started+day*DAY:
                self.add(f"gestation:{case_id}:{key}", "pregnancy_milestone",
                         {"source_event":case_id,"conception_day":day,"label":label,"world_t":started+day*DAY})
        day = floor((stop-started)/DAY)
        for d in range(max(MOVEMENT_START, day-2), day+1):
            for slot in movement_slots(case_id,d):
                if started+slot <= stop:
                    self.add(f"movement:{case_id}:{slot}", "pregnancy_movement",
                             {"source_event":case_id,"conception_day":round(slot/DAY,2),"world_t":started+slot})
        labor = self._delivery(case_id)
        if labor:
            for h,key,label in ((4,"active_labor","进入模拟活跃产程"),(LABOR_HOURS,"birth_ready","等待确认出生")):
                if labor_elapsed(stop,labor)>=h:
                    self.add(f"gestation:{case_id}:{key}", "pregnancy_milestone", {"source_event":case_id,"label":label})
        if not ending:
            return
        start = stop
        if ending["kind"]=="pregnancy_birth":
            start += PLACENTA_SECONDS
            if world>=start:
                self.add(f"placenta:{ending['id']}", "pregnancy_placenta", {"source_event":case_id,"ending_id":ending["id"],"world_t":start})
        length=recovery_length(ending)
        for n in sorted({1,7,min(21,length),length}):
            if world>=start+n*DAY:
                self.add(f"recovery:{ending['id']}:{n}", "pregnancy_recovery",
                         {"source_event":case_id,"ending_id":ending["id"],"recovery_day":n,
                          "world_t":start+n*DAY,"label":"模拟恢复结束" if n==length else f"恢复第 {n} 天"})

    def status(self, world, scope=None):
        rows = self._cases(scope, include_resolved=True)
        active = next((x for x in rows if x[2]=="active"),None)
        days = None
        if active:
            effective, _ = self.clock(active[0], active[1], world)
            days = round((effective-active[1])/DAY,1)
        return {"pregnant":active is not None,"simulation_days":days,"pending":sum(x[2]=="pending" for x in rows)}

    def _can_correct(self, ident, started, ending):
        return bool(ending and "world_t" in ending and not any(
            row[0]!=ident and row[1]>=started and row[2] in {"active","ended","pending"}
            for row in self._cases(include_resolved=True)))

    def transition_gestation(self, case_id, action, world, *, scope=None, feeding="unknown",
                             care="", reason="", request_id="", rate=1.0):
        with self.db:
            if world is None or not isfinite(world):
                return {"ok":False,"error":"身体时钟不可用。"}
            rows = self._cases(scope, case_id, True)
            if not rows:
                return {"ok":False,"error":"找不到这条妊娠记录。"}
            case = rows[0]
            ident, started, state, _ = case
            effective, clock = self.clock(ident, started, world)
            req_key = f"preg-operation:{ident}:{request_id}" if request_id else None
            if req_key:
                existing = self.db.execute("SELECT details FROM events WHERE event_key=?", (req_key,)).fetchone()
                if existing:
                    last = json_load(existing[0]).get("request")
                    return ({"ok":True,"duplicate":True} if last==[action,feeding,care,reason]
                            else {"ok":False,"error":"该操作编号已用于不同内容。"})
            if action=="rebase":
                if clock!="rollback" or state not in {"active","ended","pending"}:
                    return {"ok":False,"error":"只有检测到时钟回退的进程可重新连接。"}
                self.db.execute("""INSERT INTO pregnancy_clock VALUES (?,?,?,?) ON CONFLICT(case_id)
                                DO UPDATE SET source=excluded.source,effective=excluded.effective,rate=excluded.rate""",
                                (ident,world,effective,rate))
                kind="pregnancy_clock_rebase"
                extra={"reason":reason or "保留既有进度并重新对齐身体时钟"}
            elif clock!="ready":
                return {"ok":False,"error":"身体时钟回退，需先重新连接并保留既有进度。"}
            elif action=="correct":
                ending=self._ending(ident)
                if state!="ended" or not reason.strip() or not self._can_correct(ident, started, ending):
                    return {"ok":False,"error":"只可纠正最近的已确认结局，需要说明，且不能已有后续妊娠。"}
                correction_id=self.add(req_key or f"preg-correction:{uuid4().hex}", "pregnancy_correction",
                                       {"source_event":ident,"world_t":effective,"reason":reason,
                                        "request":[action,feeding,care,reason]})
                for item in self._events(ident, ("pregnancy_birth","pregnancy_ended","pregnancy_placenta",
                                                "pregnancy_recovery","pregnancy_feeding","pregnancy_care")):
                    self.db.execute("INSERT OR IGNORE INTO pregnancy_voids VALUES (?,?)",(item["id"],correction_id))
                self.db.execute("UPDATE pregnancy SET state='active' WHERE event_id=?",(ident,))
                # 恢复到误确认前的孕程时点，不把错误期间的产后时间算进孕期。
                self.db.execute("""INSERT INTO pregnancy_clock VALUES (?,?,?,?) ON CONFLICT(case_id)
                                DO UPDATE SET source=excluded.source,effective=excluded.effective,rate=excluded.rate""",
                                (ident,world,ending["world_t"],rate))
                return {"ok":True,"duplicate":False}
            else:
                if action == "birth" and feeding not in FEEDING:
                    return {"ok":False,"error":"请选择喂养方式。"}
                view=self._case_snapshot(case, world)
                if action not in view.get("allowed_actions",[]):
                    return {"ok":False,"error":"当前阶段不能执行此操作，请刷新。"}
                kind={"labor":"pregnancy_labor","pause":"pregnancy_labor_pause","resume":"pregnancy_labor_resume",
                      "birth":"pregnancy_birth","other":"pregnancy_ended","feeding":"pregnancy_feeding","care":"pregnancy_care"}[action]
                extra={}
                if action in {"birth","other"}:
                    self._milestones(ident,started,effective)
                    self.db.execute("UPDATE pregnancy SET state='ended' WHERE event_id=?",(ident,))
                    self.db.execute("UPDATE pregnancy SET state='superseded' WHERE state='pending'")
                    extra["outcome"]="出生" if action=="birth" else "其他结束"
                if action=="birth":
                    extra.update(newborn_id=uuid4().hex,feeding=feeding)
                if action=="feeding":
                    if feeding==view["newborn"]["feeding"]:
                        return {"ok":True,"duplicate":True}
                    if feeding not in FEEDING:
                        return {"ok":False,"error":"请选择喂养方式。"}
                    extra.update(feeding=feeding,label=f"喂养设定：{FEEDING[feeding]}")
                if action=="care":
                    if care not in CARE:
                        return {"ok":False,"error":"请选择照护类型。"}
                    if (care=="sleep" and view["newborn"]["sleeping"]) or (care=="wake" and not view["newborn"]["sleeping"]):
                        return {"ok":True,"duplicate":True}
                    extra.update(care=care,label=CARE[care])
                self.clock(ident,started,world,rate,store=True)
            self.add(req_key or f"preg-operation:{uuid4().hex}",kind,
                     {"source_event":ident,"world_t":effective,"conception_day":(effective-started)/DAY,
                      "request":[action,feeding,care,reason],**extra})
            return {"ok":True,"duplicate":False}

