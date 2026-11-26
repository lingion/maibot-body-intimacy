"""角色成长的游戏参数，与同意、保护和怀孕判定分开。"""

from datetime import date
from math import exp


METRICS = {
    "development": ("开发程度", "两类熟悉度的综合分。只能由已记录、完成的有效活动增加。"),
    "solo": ("自慰熟悉度", "已完成的独处活动累积。补录和试算不增加。"),
    "partner": ("性交熟悉度", "明确同意并登记完成的活动累积。私聊只计算可见记录。"),
    "solo_sensitivity": ("当前自慰敏感度", "基础敏感度，加上熟悉度修正，再扣除尚未恢复的负荷。"),
    "partner_sensitivity": ("当前性交敏感度", "基础敏感度，加上熟悉度修正，再扣除尚未恢复的负荷。"),
    "external_sensitivity": ("外部接触敏感度", "外部设备的接触分。双点设备会合并内外两项。"),
    "internal_sensitivity": ("内部接触敏感度", "内部设备的接触分。双点设备会合并内外两项。"),
    "laxity": ("长期松弛度", "虚构性器官紧致度的长期变化。0 为紧致一端，100 为松弛一端；角色年龄与长期性交记录按设定分别计入。"),
    "relaxation": ("短时放松度", "角色当下的放松程度。受压力、疼痛和恢复负荷影响。"),
    "tolerance": ("耐受度", "熟悉度提高耐受；恢复负荷会暂时降低耐受。"),
    "fatigue": ("恢复负荷", "活动留下的短时负荷。强度、时长越大通常越高，会随模拟时钟消退。"),
    "afterglow": ("余韵", "已完成活动留下的短时积极反馈，随模拟时钟消退。"),
    "fantasy_focus": ("魅虫上脑", "可关闭的幻想状态。表示注意力占用，不改变角色选择或授权。"),
}


def cap(value, low=0.0, high=100.0):
    return min(high, max(low, value))


def score(points, baseline=0):
    return round(100 - (100 - baseline) * exp(-max(0, points) / 50), 1)


def pulse(feedback, settings, *, archived=False):
    """只为正式完成且具备身体反馈的事件生成增量，数值入日志后不重算。"""
    if archived or not isinstance(feedback, dict) or not settings.development_enabled:
        return None
    intensity = cap(feedback["intensity"]) / 100
    duration = cap(feedback["duration_minutes"], 0, 120)
    if intensity == 0 or duration == 0:
        return None
    pleasure = cap(feedback["pleasure"]) / 100
    effort = min(duration, 40) / 20 * intensity
    learning = cap((.55 + .45*pleasure) * effort * 3 * settings.development_rate, 0, 8)
    load = cap((8 + 28 * intensity**2) * min(duration, 60) / 24, 0, 65)
    return {
        "practice": round(learning, 3),
        "device": feedback.get("device"),
        "fatigue": round(load, 2),
        "relaxation": round(cap(-feedback["stress_delta"] * 1.25 - max(0, load - 24) * .25, -18, 15), 2),
        "afterglow": round(cap(feedback["mood_delta"] * 2.5, 0, 30), 2),
        "fantasy_focus": round(cap(settings.fantasy_gain * pleasure * min(effort*2, 1), 0, 100), 2)
        if settings.fantasy_enabled else 0.0,
        "load_half_life": settings.development_recovery_minutes,
        "fantasy_half_life": settings.fantasy_half_life_minutes,
    }


def decay(entry, minutes):
    return {
        "fatigue": entry["fatigue"] * 2**(-minutes/entry["load_half_life"]),
        "relaxation": entry["relaxation"] * 2**(-minutes/45),
        "afterglow": entry["afterglow"] * 2**(-minutes/35),
        "fantasy_focus": entry["fantasy_focus"] * 2**(-minutes/entry["fantasy_half_life"]),
    }


def laxity_profile(settings, completed_intercourse, today=None):
    """分别计算年龄和已登记经历，再按剩余空间逐渐接近上限。"""
    age = settings.character_age or None
    if settings.character_birth_date:
        born = date.fromisoformat(settings.character_birth_date)
        current = today or date.today()
        age = current.year - born.year - ((current.month, current.day) < (born.month, born.day))
        if not 18 <= age <= 150:
            age = None
    years = max(0, age - settings.laxity_age_start) if age is not None else 0
    age_points = years * settings.laxity_per_year
    experience_points = completed_intercourse * settings.laxity_per_intercourse
    base = settings.laxity_base
    remaining = 100 - base
    # 在低分区按设置的增量近似线性，高分区递减，保持在 0–100。
    def gain(points):
        return remaining * (1 - exp(-points / remaining)) if remaining else 0.0
    combined = gain(age_points + experience_points)
    share = age_points / (age_points + experience_points) if combined else 0
    return {"value": round(base + combined, 1), "baseline": base, "age": age,
            "age_contribution": round(combined * share, 1),
            "experience_contribution": round(combined * (1-share), 1),
            "completed_intercourse": completed_intercourse}


def snapshot(settings, body, totals, recent, devices, completed_intercourse=0):
    if not settings.development_enabled:
        return {"enabled": False, "fantasy_enabled": False}
    solo = score(totals.get("masturbation",0), settings.solo_familiarity_base)
    partner = score(totals.get("intercourse",0), settings.partner_familiarity_base)
    developed = round(.55*solo + .45*partner, 1)
    available = bool(body.get("ok") and body.get("world_t") is not None)
    impulse = {"fatigue":0.0,"relaxation":0.0,"afterglow":0.0,"fantasy_focus":0.0}
    for item, minutes in recent:
        for key, value in decay(item, minutes).items():
            impulse[key] += value
    fatigue = cap(impulse["fatigue"])
    relaxation = cap(settings.relaxation_base + impulse["relaxation"] - fatigue*.20
                     - (float(body.get("stress",0) or 0)-25)*.20 - float(body.get("pain",0) or 0)*.18)
    laxity = laxity_profile(settings, completed_intercourse)
    values = {
        "development": developed, "solo": solo, "partner": partner, "laxity": laxity["value"],
        "solo_sensitivity": cap(settings.solo_sensitivity + .20*solo - .28*fatigue) if available else None,
        "partner_sensitivity": cap(settings.partner_sensitivity + .20*partner - .28*fatigue) if available else None,
        "external_sensitivity": cap(settings.external_sensitivity + .12*solo - .18*fatigue) if available else None,
        "internal_sensitivity": cap(settings.internal_sensitivity + .12*partner - .18*fatigue) if available else None,
        "relaxation": relaxation if available else None,
        "tolerance": cap(settings.tolerance_base + .3*developed - .32*fatigue) if available else None,
        "fatigue": fatigue if available else None,
        "afterglow": cap(impulse["afterglow"]) if available else None,
        "fantasy_focus": cap(impulse["fantasy_focus"]) if available and settings.fantasy_enabled else None,
    }
    values = {key: round(value,1) if value is not None else None for key, value in values.items()}
    return {"enabled": True, "fantasy_enabled": settings.fantasy_enabled, "body_available": available, "scores": values,
            "laxity_breakdown": laxity, "devices": {key: score(points) for key, points in devices.items()}}


def rows(data):
    return [{"key": key,"label": label,"description": description,"value": value,
             "disabled": key=="fantasy_focus" and not data["fantasy_enabled"]}
            for key,value in data.get("scores",{}).items() for label, description in (METRICS[key],)]
