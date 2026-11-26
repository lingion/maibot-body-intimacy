"""同一妊娠记录的模拟时间、发育与身体反馈。所有数值均为角色设定。"""

from hashlib import sha256
from math import floor

DAY = 86400
DUE = 266
EARLIEST_LABOR = 245
RECOVERY_DAYS = 42
LABOR_HOURS = 10
PLACENTA_SECONDS = 30 * 60
MOVEMENT_START = 140
STAGES = {
    "first": "孕早期", "second": "孕中期", "third": "孕晚期", "due": "待产",
    "early_labor": "产程：早期", "active_labor": "产程：活跃期", "birth_ready": "等待确认出生",
    "labor_paused": "产程暂停", "placenta": "胎盘阶段", "postpartum": "产后恢复",
    "other_recovery": "妊娠结束后恢复", "recovered": "恢复阶段结束",
}
FEEDING = {"unknown": "未指定", "lactation": "泌乳模拟", "other": "其他喂养"}
CARE = {"feeding": "记录喂养", "sleep": "开始休息", "wake": "结束休息", "comfort": "记录安抚", "care": "记录日常照护"}
MILESTONES = (
    (14, "early_observation", "进入早期妊娠观察阶段"),
    (42, "early_development", "胚胎早期发育"),
    (56, "fetal_stage", "进入胎儿发育阶段"),
    (84, "second_trimester", "进入孕中期"),
    (126, "movement_window", "进入胎动观察阶段"),
    (MOVEMENT_START, "first_movement", "记录到首次模拟胎动"),
    (182, "third_trimester", "进入孕晚期"),
    (EARLIEST_LABOR, "late_growth", "进入待产准备阶段"),
    (DUE, "estimated_due", "到达预计日期"),
)
HORMONES = {
    "hcg": ((0, 0), (14, .08), (56, 1), (105, .40), (266, .21)),
    "estrogen": ((0, .35), (42, .58), (100, .9), (182, 1.28), (266, 1.65)),
    "progesterone": ((0, .48), (42, .84), (100, 1.11), (182, 1.43), (266, 1.82)),
    "placental_lactogen": ((0, 0), (35, .03), (100, .25), (182, .59), (266, 1)),
    "relaxin": ((0, .1), (42, .92), (112, .43), (182, .34), (266, .40)),
    "prolactin": ((0, .12), (84, .25), (182, .56), (266, .90)),
    "oxytocin": ((0, .10), (182, .12), (266, .15)),
}
DECAY = {"hcg": (0, 1.5), "estrogen": (.12, .75), "progesterone": (.12, .75),
         "placental_lactogen": (0, .14), "relaxin": (.1, 1.5), "prolactin": (.13, 3), "oxytocin": (.1, .08)}
SUGGESTIONS = {
    "rest": ("安排休息", "留一段空档休息，不会推开已有安排。"),
    "check_in": ("安排近况检查", "给角色安排一次普通的近况检查。"),
    "care": ("安排照护时间", "留出一段普通照护日程，不写入对象或原因。"),
}


def curve(day, points):
    for (left, low), (right, high) in zip(points, points[1:]):
        if day <= right:
            return low + (high - low) * max(0, day - left) / (right - left)
    return points[-1][1]


def movement_slots(case_id, day):
    if day < MOVEMENT_START:
        return ()
    digest = sha256(f"{case_id}:{day}".encode()).digest()
    seconds = {slot*3600 + digest[i+1]*13 for i, slot in enumerate((8, 13, 18, 22))}
    days = tuple(day * DAY + offset for offset in sorted(seconds))
    return days[:2 + digest[0] % 3]


def recovery_length(ending):
    if ending["kind"] == "pregnancy_birth":
        return RECOVERY_DAYS
    return 7 if ending["conception_day"] < 84 else 21 if ending["conception_day"] < 182 else 35


def labor_elapsed(world, labor):
    since = labor["pause_at"] if "pause_at" in labor else world
    return max(0.0, (since - labor["world_t"] - labor.get("paused_seconds", 0)) / 3600)


def snapshot(started, world, labor=None, ending=None, feeding="unknown", last_feed=None):
    effective_end = ending["world_t"] if ending else world
    day = max(0.0, (effective_end - started) / DAY)
    week, weekday = divmod(floor(day) + 14, 7)
    hormones = {key: curve(day, points) for key, points in HORMONES.items()}
    load = curve(day, ((0, 0), (38, 4), (98, 2), (182, 4), (DUE, 11)))
    pain = curve(day, ((0, 0), (84, 0), (182, 2), (DUE, 8)))
    phase = "first" if day < 84 else "second" if day < 182 else "third" if day < DUE else "due"
    fetal_stage = ("早期胚胎发育" if day < 42 else "胚胎结构形成" if day < 56 else
                   "胎儿早期发育" if day < 126 else "胎动与快速生长" if day < 182 else
                   "后期发育" if day < EARLIEST_LABOR else "待产准备")
    fetus = {"stage": fetal_stage,
             "growth_index": round(curve(day, ((0, 0), (56, .5), (126, 10), (182, 33), (245, 81), (DUE, 100))), 1),
             "placental_index": round(curve(day, ((0, 0), (42, 15), (84, 51), (182, 90), (DUE, 100))), 1),
             "movement_window_open": day >= 126, "first_movement_reached": day >= MOVEMENT_START}
    data = {"conception_days": round(day, 1), "gestation_week": week, "gestation_weekday": weekday,
            "days_to_due": round(DUE - day, 1), "fetus": fetus, "newborn": None,
            "clock_available": True, "recovery_days": None, "recovery_target": None}
    allowed = ["labor"] if day >= EARLIEST_LABOR else []
    if labor:
        hours = labor_elapsed(effective_end, labor)
        phase = ("labor_paused" if "pause_at" in labor else "early_labor" if hours < 4 else
                 "active_labor" if hours < LABOR_HOURS else "birth_ready")
        data["labor_hours"] = round(min(hours, LABOR_HOURS), 2)
        data["labor_remaining_hours"] = round(max(0.0, LABOR_HOURS - hours), 2)
        if phase in {"early_labor", "active_labor"}:
            hormones["oxytocin"] = curve(hours, ((0, .25), (4, .45), (LABOR_HOURS, 1.25)))
            pain = curve(hours, ((0, 12), (4, 35), (LABOR_HOURS, 66)))
            load += min(15, hours * 1.5)
            allowed = ["pause"]
        elif phase == "birth_ready":
            pain, load = 16, 12
            allowed = ["birth", "pause"]
        else:
            pain, load = 8, 8
            allowed = ["resume"]
    if ending:
        birth = ending["kind"] == "pregnancy_birth"
        elapsed = max(0, world - ending["world_t"])
        recovery = max(0, elapsed - (PLACENTA_SECONDS if birth else 0)) / DAY
        target = recovery_length(ending)
        nursing = birth and feeding == "lactation"
        allowed = ["feeding", "care"] if birth else []
        if birth:
            data["newborn"] = {"id": ending["newborn_id"], "age_days": round(elapsed / DAY, 2),
                               "born_at": ending["at"], "feeding": feeding}
        if birth and elapsed < PLACENTA_SECONDS:
            phase = "placenta"
            pain, load = 32, 19
        else:
            phase = "recovered" if recovery >= target else "postpartum" if birth else "other_recovery"
            data.update(recovery_days=round(min(recovery, target), 2), recovery_target=target)
            severity = 1 if birth else .38 if target == 7 else .60 if target == 21 else .80
            load = severity * curve(recovery, ((0, 20), (target*.08, 14), (target*.34, 6), (target, 0)))
            pain = severity * curve(recovery, ((0, 24), (target*.08, 13), (target*.34, 4), (target, 0)))
            hormones = {key: base + (hormones[key] - base) * 2 ** (-recovery / half)
                        for key, (base, half) in DECAY.items()}
            if nursing:
                pulse = 0 if last_feed is None else 2 ** (-max(0, world - last_feed) / 2700)
                hormones["prolactin"] = max(hormones["prolactin"], .46 + .19 * pulse)
                hormones["oxytocin"] += .23 * pulse
        data.update(fetus=None, days_to_due=None)
    else:
        allowed.append("other")
    data.update(phase=phase, phase_label=STAGES[phase], hormones={k: round(v, 3) for k,v in hormones.items()},
                body_effects={"energy_cost": round(load + 2*hormones["hcg"] + 2*hormones["placental_lactogen"], 2),
                              "pain_target": round(pain, 2),
                              "strain_relief": round(hormones["relaxin"] * 2, 2),
                              "calm": round(max(0, hormones["oxytocin"] - .1) * (3 if ending else 1), 2),
                              "hunger_load": round(hormones["placental_lactogen"]*4 + (2*hormones["prolactin"] if ending else 0), 2)},
                cycle_suppressed=phase != "recovered", allowed_actions=allowed)
    return data


def preview(day):
    return snapshot(0.0, day * DAY)
