"""成年角色的模拟参数。分数、浓度变化均为游戏量。"""

import math
import random


DEVICES = {
    "hand": ("手动", "压力和节奏可自主调整，无电机", 0, 0.92),
    "compact_vibration": ("小型外部震动器", "小接触面，刺激容易集中，可调节强度", 9, 1.00),
    "wand": ("按摩棒", "较大的头部带来较宽的接触范围，震动更容易传导", 12, 1.06),
    "air_pulse": ("空气脉冲设备", "开口附近的压力脉冲，触感不同于普通持续震动", 10, 1.04),
    "internal": ("内部震动器", "接触位置与形状影响感受，强度可以调节", 7, 0.98),
    "dual": ("双点震动器", "两个接触区域，贴合度依角色偏好决定", 11, 1.03),
}

DEFAULT_RECOVERY = {"oxytocin": 12, "prolactin": 45, "endorphin": 30, "stress": 35, "mood": 45}


def conception_window(body):
    """与身体插件统一使用周期中点。日期只供角色仿真。"""
    peak = float(body["cycle_length"]) / 2
    distance = float(body["cycle_day"]) - peak
    # 六日窗从排卵前约五天起。分值为模拟曲线，排卵日附近最高。
    weight = max(0.0, 1 - abs(distance) / (5 if distance < 0 else 1))
    return peak, weight


def clamp(value, minimum=0, maximum=100):
    return max(minimum, min(maximum, value))


def desire(body, settings):
    stress = clamp(float(body.get("stress", 0) or 0))
    energy = clamp(float(body.get("energy", 50) or 0))
    pain = clamp(float(body.get("pain", 0) or 0))
    value = settings.base_desire + (energy - 50) * 0.25 - stress * 0.30 - pain * 0.35
    if body.get("cycle_ready") and body.get("cycle_enabled", True) and not body.get("pregnant") and body.get("gestation_phase") in (None, "", "recovered"):
        e2 = clamp(float(body.get("estrogen", 0) or 0), 0, 1)
        p4 = clamp(float(body.get("progesterone", 0) or 0), 0, 1)
        value += settings.cycle_sensitivity * (e2 * 18 - p4 * 12)
        if body.get("menstruating"):
            value += settings.menstruation_modifier
    return round(clamp(value), 1)


def choose_device(available, preferred):
    options = [device for device in dict.fromkeys(available) if device in DEVICES]
    if not options:
        return None
    return random.choices(options, weights=[4 if item == preferred else 1 for item in options], k=1)[0]


def effect(body, settings, device, orgasm, rng=None, *, intensity=60, duration_minutes=12, kind="masturbation", progress=None):
    rng = rng or random
    drive = desire(body, settings)
    name, _, contribution, character = DEVICES[device]
    pain = clamp(float(body.get("pain", 0) or 0))
    stress = clamp(float(body.get("stress", 0) or 0))
    intensity = clamp(intensity) / 100
    duration = clamp(duration_minutes, 1, 120)
    # 逐渐达到平台。刺激太短和强度过高都会降低该角色的耐受度。
    buildup = (1 - math.exp(-duration / 6)) / (1 - math.exp(-12 / 6))
    scores = (progress or {}).get("scores", {})
    def stat(key, fallback):
        return scores[key] if scores.get(key) is not None else fallback
    kind_key = "partner_sensitivity" if kind == "intercourse" else "solo_sensitivity"
    kind_gain = stat(kind_key, getattr(settings, kind_key, 50)) / 50
    sensitivity = getattr(settings, "stimulation_sensitivity", 1.0)
    contact_key = "internal_sensitivity" if device == "internal" else "external_sensitivity"
    contact = stat(contact_key, getattr(settings, contact_key, 50))
    if device == "dual":
        contact = (stat("internal_sensitivity", getattr(settings, "internal_sensitivity", 50)) + contact) / 2
    if kind == "intercourse":
        contact = stat("internal_sensitivity", 50)
    sensitivity_gain = (0.65 + 0.35 * kind_gain) * (0.7 + 0.3 * contact / 50)
    if kind == "intercourse":
        name, contribution, character = None, 7, 1.0
    load = max(0, intensity - 0.8) * 26 + max(0, duration - 35) * 0.16
    load *= 1 - (stat("tolerance", 50) - 50) * .008
    equipment = ((progress or {}).get("devices", {}).get(device, 0) if kind != "intercourse" else 0)
    stimulus = (23 + contribution * sensitivity + (intensity - 0.60) * 32 + equipment * .05) * buildup * sensitivity_gain
    engagement = min(1, intensity / 0.60) * min(1, buildup)
    pleasure = clamp(0.64 * drive * engagement * sensitivity_gain + stimulus * min(1, intensity / 0.60)
                     + rng.uniform(-8, 8) * engagement - pain * 0.18 - load)
    threshold = getattr(settings, "orgasm_threshold", 52)
    reached = pleasure >= threshold if orgasm is None and kind == "masturbation" else orgasm
    if reached:
        pleasure = clamp(pleasure + 12)
    scale = (pleasure / 100) * character
    discomfort = max(0.0, pain - 25) / 12 + max(0.0, stress - 70) / 20 + load * 0.32
    discomfort += (50 - stat("relaxation", 50)) * .035
    feedback = getattr(settings, "feedback_gain", 1.0)
    stress_delta = clamp(feedback * (discomfort - scale * (8 if reached else 4)), -12, 12)
    mood_delta = clamp(feedback * (scale * (8 if reached else 3) - discomfort), -10, 10)
    hormone_gain = getattr(settings, "hormone_gain", 1.0)
    return {"device": None if kind == "intercourse" else device, "device_label": name, "kind": kind, "desire": drive, "pleasure": round(pleasure, 1),
            "orgasm": reached, "stress_delta": round(stress_delta, 2), "mood_delta": round(mood_delta, 2),
            "duration_minutes": duration, "intensity": round(intensity * 100),
            "recovery_rate": getattr(settings, "recovery_rate", 1.0),
            "hormones": {"oxytocin": round(clamp(scale * (0.32 if reached else 0.09) * hormone_gain, 0, 0.5), 3),
                         "prolactin": round(clamp(scale * 0.43 * hormone_gain, 0, 0.5), 3) if reached else 0.0,
                         "endorphin": round(clamp(scale * settings.endorphin_boost * hormone_gain, 0, 0.3), 3) if reached else 0.0}}


def decayed(effect, minutes):
    minutes *= effect.get("recovery_rate", 1.0)
    return {"pleasure": round(effect["pleasure"] * math.exp(-minutes / 15), 1),
            "stress_delta": round(effect["stress_delta"] * (2 ** (-minutes / DEFAULT_RECOVERY['stress'])), 2),
            "mood_delta": round(effect["mood_delta"] * (2 ** (-minutes / DEFAULT_RECOVERY['mood'])), 2),
            "hormones": {key: round(value * (2 ** (-minutes / DEFAULT_RECOVERY[key])), 3)
                         for key, value in effect["hormones"].items()}}
