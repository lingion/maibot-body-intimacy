"""本机成年虚构角色的私密健康日志与身体联动。"""

import asyncio
from contextlib import suppress
from datetime import date, datetime
import json
from math import isfinite
from time import monotonic
from typing import Literal
from pathlib import Path
import random
import re
import sqlite3
from uuid import uuid4

from maibot_sdk import API, Command, ConfigWidget, ConfigWidgetState, Field, HookHandler, MaiBotPlugin, PluginConfigBase, Tool
from pydantic import model_validator

from .journal import Journal
from .development import METRICS, rows as development_rows
from .gestation import CARE, FEEDING, preview
from . import panel_settings
from .physiology import DEVICES, choose_device, conception_window, decayed, desire, effect


BODY = "maibot-body-emulator"
LIFE = "ilworkcn.maiweave"
DEFAULT_PLACE_ALIASES = {"租屋卧室": "bedroom", "卧室床铺": "bed", "租屋浴室": "bathroom"}
BODY_UNAVAILABLE = {"ok": False}
PROTECTION = {"有保护": "protected", "未保护": "unprotected", "未知": "unknown"}
COMMAND = r"^/亲密(?:\s+(?P<action>.+?))?\s*$"
CONFIG_PATH = Path(__file__).with_name("config.toml")
PLANNER_PROMPT = (
    "收到亲密邀请时，先判断 角色此刻自己的意愿。她确实想亲近、当下方便，且这项邀请符合她的边界时，"
    "可以直接接受，也可以提出她自己喜欢的方式。她想亲近但对方还未表达意愿时，可以自然地邀请，并等对方回应。"
    "她愿意但有条件时，先说清一个具体条件；只有确实不想或不方便时才拒绝或推迟。"
    "身体状态和数值只供参考，不能替任何一方作决定。问当前状态时查快照，回顾某天时查记录。"
    "区分愿意、计划中和已发生；只有回顾或登记已完成事件时才核实相关记录。"
)
REPLY_PROMPT = (
    "用 角色自然的第一人称回应。愿意时先把愿意说出来，例如「好呀，我也想和你亲近一点」；"
    "她自己想邀请时可以说「我想抱抱你，可以吗？」。愿意但希望慢一点，可以说「我愿意，我们慢慢来」。"
    "不确定时说清自己在意什么；不想或当下不方便时，简短说明即可。不要把每次邀请都说成规则说明或反复确认。"
    "如果话题是已发生的事件，再以日志为准；保护状态或判定未知就照实说。"
)
HISTORY_TYPES = ("all", "sexual_activity", "pregnancy")
INVITATION_TOPICS = ("亲密", "想亲近", "想靠近你", "想抱你", "想抱抱", "想亲你",
                     "可以亲你", "可以抱你", "可以抱抱", "抱抱我", "亲亲我")


def tool_schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def tool_result(**data):
    return {"success": True, "content": json.dumps(data, ensure_ascii=False)}


def tool_error(reason):
    return {"success": False, "error": reason}


class PluginSettings(PluginConfigBase):
    __ui_label__ = "插件"
    __ui_icon__ = "package"
    __ui_order__ = 0

    enabled: bool = Field(default=True, description="启用私密健康记录")
    config_version: str = Field(default="0.3.1", json_schema_extra={"label": "配置版本", "disabled": True})


class Privacy(PluginConfigBase):
    __ui_label__ = "私聊与提示词"
    __ui_icon__ = "lock"
    __ui_order__ = 1

    private_accounts: list[str] = Field(default_factory=list, description="允许操作的私聊账号，格式如 qq:123456", json_schema_extra={"label": "私聊账号白名单", "group": "访问权限"})
    inject_planner: bool = Field(default=True, description="允许在相关白名单私聊的规划提示词里注入角色模拟状态", json_schema_extra={"label": "注入 Planner", "group": "提示词"})
    inject_replyer: bool = Field(default=True, description="允许在相关白名单私聊的回复提示词里注入角色模拟状态", json_schema_extra={"label": "注入 Replyer", "group": "提示词"})
    share_body_timeline: bool = Field(default=True, description="在登录后的麦麦身体时间线显示活动。只同步类型、时间、进度和地点，不同步当事人、保护状态或备注。", json_schema_extra={"label": "显示在身体时间线", "group": "联动"})
    planner_prompt: str = Field(default=PLANNER_PROMPT, max_length=1500, description="Planner 怎样辨别问法、查证信息和处理不确定性", json_schema_extra={"label": "Planner 提示词", "group": "提示词", "ui_type": "textarea"})
    replyer_prompt: str = Field(default=REPLY_PROMPT, max_length=1500, description="Replyer 怎样描述角色体感、保护和怀孕判定", json_schema_extra={"label": "Replyer 提示词", "group": "提示词", "ui_type": "textarea"})
    include_anatomy_in_prompt: bool = Field(default=False, description="当白名单的私聊正在讨论私密健康时，提供虚构解剖资料", json_schema_extra={"label": "提供角色解剖设定", "group": "提示词"})
    character_anatomy: str = Field(default=("角色是成年虚构女性。设定补充：外阴自然着色，小阴唇轻微左右不对称，"
                                           "阴蒂头大部分由阴蒂包皮覆盖。阴道口、尿道口及外阴其余外观保持自然个体差异。"
                                           "敏感度按她自己的偏好和当时状态变化。"), max_length=600,
                                   description="成年角色的虚构解剖资料，可按人设修改")


class Autonomy(PluginConfigBase):
    __ui_label__ = "自主触发"
    __ui_icon__ = "clock"
    __ui_order__ = 2

    enabled: bool = Field(default=False, description="允许角色自主模拟自慰并写入私密历史", json_schema_extra={"label": "启用自主触发", "group": "频率与额度"})
    daily_max: int = Field(default=1, ge=0, le=12, description="每个现实日内的次数上限，包含手动记录", json_schema_extra={"label": "每日上限（次）", "group": "频率与额度"})
    interval_minutes: int = Field(default=30, ge=5, le=240, description="每隔多少分钟最多尝试一次", json_schema_extra={"label": "检查间隔（分钟）", "group": "频率与额度"})
    probability: float = Field(default=0.18, ge=0, le=1, description="每次具备条件时的基础概率", json_schema_extra={"label": "每次基础概率（0 至 1）", "group": "频率与额度"})
    cooldown_minutes: int = Field(default=180, ge=15, le=1440, description="两次亲密事件之间的最短间隔", json_schema_extra={"label": "冷却（分钟）", "group": "频率与额度"})
    start_hour: int = Field(default=21, ge=0, le=23, description="允许开始小时，以现实本机时间为准", json_schema_extra={"label": "开始时刻（小时）", "group": "允许时段"})
    end_hour: int = Field(default=0, ge=0, le=24, description="结束小时，小于开始小时表示跨午夜", json_schema_extra={"label": "结束时刻（小时）", "group": "允许时段"})
    minimum_desire: float = Field(default=50, ge=0, le=100, description="允许考虑开始的最低模拟欲望", json_schema_extra={"label": "最低欲望（分）", "group": "身体条件"})
    maximum_pain: float = Field(default=55, ge=0, le=100, description="疼痛达到此值时跳过自主触发", json_schema_extra={"label": "疼痛上限（分）", "group": "身体条件"})
    maximum_stress: float = Field(default=100, ge=0, le=100, description="压力超过此值时跳过；100 表示无额外限制", json_schema_extra={"label": "压力上限（分）", "group": "身体条件"})
    private_locations: list[str] = Field(default_factory=lambda: ["bedroom", "bed", "bathroom"], description="从角色的麦织地点库选择。保存地点编号，改名不影响联动。", json_schema_extra={"label": "私密地点清单", "group": "地点与设备", "hidden": True})
    devices: list[str] = Field(default_factory=lambda: ["hand", "compact_vibration", "wand", "air_pulse", "internal", "dual"], description="从内置设备库选择。自主活动、偏好和试算使用同一份可用清单。", json_schema_extra={"label": "允许使用的设备", "group": "地点与设备", "hidden": True})
    preferred_device: str = Field(default="compact_vibration", description="只可从已加入的设备中选。留空时无偏好。", json_schema_extra={"label": "偏好设备", "group": "地点与设备", "hidden": True})
    preferred_location: str = Field(default="bed", description="只可从已加入的私密地点中选。角色在该地点时抽样权重较高。", json_schema_extra={"label": "偏好地点", "group": "地点与设备", "hidden": True})
    preferred_hour: int = Field(default=22, ge=0, le=23, description="优先考虑的本机小时，仍必须在允许时段内", json_schema_extra={"label": "偏好时刻（小时）", "group": "允许时段"})
    duration_min: int = Field(default=8, ge=1, le=120, description="自主活动进入进行中后，可能选择的最短模拟时长", json_schema_extra={"label": "最短持续时间（模拟分钟）", "group": "过程"})
    duration_max: int = Field(default=20, ge=1, le=120, description="自主活动进入进行中后，可能选择的最长模拟时长", json_schema_extra={"label": "最长持续时间（模拟分钟）", "group": "过程"})
    intensity: int = Field(default=60, ge=0, le=100, description="角色在自主活动中偏好的模拟强度，过高会增加不适", json_schema_extra={"label": "偏好强度（分）", "group": "过程"})

    @model_validator(mode="after")
    def validate_duration(self):
        if self.duration_min > self.duration_max:
            raise ValueError("最短持续时间不能超过最长持续时间")
        if any(device not in DEVICES for device in self.devices):
            raise ValueError("可用设备中有未识别的设备编号")
        return self


class Simulation(PluginConfigBase):
    __ui_label__ = "周期与身体反馈"
    __ui_icon__ = "activity"
    __ui_order__ = 3

    peak_chance: float = Field(default=0.25, ge=0, le=1, description="虚构模拟的峰值怀孕概率", json_schema_extra={"label": "峰值概率（0 至 1）", "group": "模拟怀孕"})
    baseline_chance: float = Field(default=0.02, ge=0, le=1, description="虚构模拟的基础怀孕概率", json_schema_extra={"label": "基础概率（0 至 1）", "group": "模拟怀孕"})
    result_days: float = Field(default=14.0, gt=0, le=60, description="多少模拟天后显示判定结果", json_schema_extra={"label": "显示结果的等待时间（模拟日）", "group": "模拟怀孕"})
    emotion_link: bool = Field(default=True, description="记录新事件时轻微调整模拟身体压力", json_schema_extra={"label": "写回身体的情绪与压力", "group": "身体反馈"})
    base_desire: float = Field(default=52, ge=0, le=100, description="角色基础欲望值", json_schema_extra={"label": "基础欲望（分）", "group": "身体反馈"})
    cycle_sensitivity: float = Field(default=1, ge=0, le=3, description="周期相关激素对模拟欲望的影响", json_schema_extra={"label": "周期影响倍率", "group": "身体反馈"})
    menstruation_modifier: float = Field(default=-4, ge=-30, le=30, description="角色经期偏移，可正可负", json_schema_extra={"label": "经期欲望修正（分）", "group": "身体反馈"})
    endorphin_boost: float = Field(default=0, ge=0, le=0.3, description="高潮后的虚构内啡肽增量系数，默认不强行增加", json_schema_extra={"label": "内啡肽模拟系数", "group": "身体反馈"})
    stimulation_sensitivity: float = Field(default=1, ge=0, le=3, description="放大或减小不同设备的相对差异", json_schema_extra={"label": "设备敏感度倍率", "group": "身体反馈"})
    orgasm_threshold: int = Field(default=52, ge=1, le=100, description="只有结果未知时，模拟分数达到门槛才记为达到高潮", json_schema_extra={"label": "自主结果门槛（分）", "group": "身体反馈"})
    feedback_gain: float = Field(default=1, ge=0, le=2, description="活动结束后情绪与压力偏移的倍率", json_schema_extra={"label": "情绪与压力倍率", "group": "恢复"})
    hormone_gain: float = Field(default=1, ge=0, le=2, description="短时催产素、催乳素和可选内啡肽偏移的倍率", json_schema_extra={"label": "激素偏移倍率", "group": "恢复"})
    recovery_rate: float = Field(default=1, ge=0.25, le=4, description="倍率越高，活动后的反馈消退越快。保存时只影响以后的活动", json_schema_extra={"label": "恢复速率倍率", "group": "恢复"})

    gestation_speed: float = Field(default=1, ge=0.1, le=1440, description="妊娠时钟相对于身体时钟的倍率。影响待判定、孕程、产程及产后；不改变麦麦身体或麦织的时间。", json_schema_extra={"label": "孕程速度（倍）", "group": "孕程时钟"})
    character_experience: Literal["unknown", "none", "experienced"] = Field(
        default="unknown", description="角色开始记账前的虚构设定。没有历史不会自动推断为没有经历。", json_schema_extra={
            "label": "初始性交经历", "group": "角色经历",
            "choices_zh": {"unknown": "未设定／未知", "none": "设定为此前没有", "experienced": "设定为此前有过"}})
    solo_sensitivity: int = Field(default=50, ge=0, le=100, description="独处活动时整体感受的模拟敏感度，50 为默认。", json_schema_extra={"label": "自慰敏感度", "group": "角色敏感度"})
    partner_sensitivity: int = Field(default=50, ge=0, le=100, description="双方活动时整体感受的模拟敏感度，不影响同意或受孕判定。", json_schema_extra={"label": "性交敏感度", "group": "角色敏感度"})
    external_sensitivity: int = Field(default=50, ge=0, le=100, description="用于外部接触方式的模拟敏感度，50 为默认。", json_schema_extra={"label": "外部接触敏感度", "group": "角色敏感度"})
    internal_sensitivity: int = Field(default=50, ge=0, le=100, description="用于内部接触方式的模拟敏感度，50 为默认。", json_schema_extra={"label": "内部接触敏感度", "group": "角色敏感度"})

    development_enabled: bool = Field(default=True, description="在有效活动完成后记录成长与状态变化。关闭后保留已积累记录。", json_schema_extra={"label": "启用角色开发属性", "group": "角色开发"})
    development_rate: float = Field(default=1, ge=0, le=4, description="仅影响新事件获取的熟悉度。0 只暂停长期成长，短时反馈仍会变化。", json_schema_extra={"label": "成长速度（倍）", "group": "角色开发"})
    solo_familiarity_base: int = Field(default=0, ge=0, le=100, description="开始记账前的自慰熟悉度。", json_schema_extra={"label": "基础自慰熟悉度", "group": "角色开发"})
    partner_familiarity_base: int = Field(default=0, ge=0, le=100, description="开始记账前的性交熟悉度；与既往经历设定分开。", json_schema_extra={"label": "基础性交熟悉度", "group": "角色开发"})
    relaxation_base: int = Field(default=50, ge=0, le=100, description="角色模拟里的基础放松水平。反映当下状态，不表示永久的身体变化。", json_schema_extra={"label": "基础短时放松度", "group": "短时状态"})
    tolerance_base: int = Field(default=50, ge=0, le=100, description="角色对较高强度与较长时长的基础耐受。", json_schema_extra={"label": "基础耐受度", "group": "短时状态"})
    development_recovery_minutes: int = Field(default=90, ge=10, le=360, description="恢复负荷减半所需的模拟分钟。只影响之后活动生成的反馈。", json_schema_extra={"label": "负荷半衰期（分钟）", "group": "短时状态"})
    fantasy_enabled: bool = Field(default=True, description="显示并记录「魅虫上脑」幻想值，不改变选择、同意或受孕判定。", json_schema_extra={"label": "启用魅虫上脑", "group": "幻想属性"})
    fantasy_gain: int = Field(default=24, ge=0, le=100, description="一次已完成活动对幻想专注值的增幅系数。", json_schema_extra={"label": "魅虫增长系数", "group": "幻想属性"})
    fantasy_half_life_minutes: int = Field(default=45, ge=5, le=360, description="幻想专注值减半所需的模拟分钟。", json_schema_extra={"label": "魅虫半衰期（分钟）", "group": "幻想属性"})

    character_age: int = Field(default=0, ge=0, le=150, description="角色虚构年龄，只接受成年人；0 表示未设定。如果填了角色出生日期，以生日推算为准。", json_schema_extra={"label": "角色年龄（岁）", "group": "长期松弛度"})
    character_birth_date: str = Field(default="", max_length=10, description="可选。填写成年角色的虚构出生日期，格式 YYYY-MM-DD，年龄会随日历增长。留空使用上面的年龄。", json_schema_extra={"label": "角色出生日期", "group": "长期松弛度"})
    laxity_base: int = Field(default=0, ge=0, le=100, description="角色的基础长期松弛度；0 为紧致一端，100 为松弛一端。既往设定可体现在此。", json_schema_extra={"label": "基础长期松弛度", "group": "长期松弛度"})
    laxity_age_start: int = Field(default=30, ge=18, le=150, description="从这个年龄起累加年龄因素，仅为游戏规则。", json_schema_extra={"label": "开始计入年龄的岁数", "group": "长期松弛度"})
    laxity_per_year: float = Field(default=0.7, ge=0, le=10, description="年龄每增加一年的基础增量，越接近上限增长越慢。0 关闭年龄贡献。", json_schema_extra={"label": "年龄增量（每年）", "group": "长期松弛度"})
    laxity_per_intercourse: float = Field(default=0.2, ge=0, le=5, description="每条明确同意并登记完成的性交记录的基础增量。补录、自慰和试算不计；0 关闭记录贡献。", json_schema_extra={"label": "记录增量（每次）", "group": "长期松弛度"})

    @model_validator(mode="after")
    def validate_chance(self):
        if 0 < self.character_age < 18:
            raise ValueError("角色年龄只允许为 0（未设定）或至少 18 岁。")
        if self.character_birth_date:
            try:
                born = date.fromisoformat(self.character_birth_date)
                if born.isoformat() != self.character_birth_date:
                    raise ValueError
            except ValueError:
                raise ValueError("角色出生日期请填 YYYY-MM-DD。") from None
            today = date.today()
            age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
            if not 18 <= age <= 150:
                raise ValueError("角色出生日期需要对应 18 至 150 岁。")
        if self.baseline_chance > self.peak_chance:
            raise ValueError("基础概率不能高于峰值概率")
        return self


class Config(PluginConfigBase):
    plugin: PluginSettings = Field(default_factory=PluginSettings)
    privacy: Privacy = Field(default_factory=Privacy)
    simulation: Simulation = Field(default_factory=Simulation)
    autonomy: Autonomy = Field(default_factory=Autonomy)


class IntimacyPlugin(MaiBotPlugin):
    config_model = Config
    config_widgets = [
        ConfigWidget(id="check_linkage", kind="action", label="检查身体和麦织联动"),
        ConfigWidget(id="linkage_result", kind="status", label="联动检查结果"),
    ]

    async def on_load(self):
        self.ctx.paths.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.journal = Journal(self.ctx.paths.data_dir / "intimacy.sqlite3")
        self.world_t = None
        self._body_at = None
        self._poll_at = None
        self._poll_error = None
        self._poll_failures = 0
        self._schedule_tickets = {}
        self._last_attempt = None
        self._linkage_result = None
        self._task = asyncio.create_task(self._poll())
        self.ctx.logger.info("私密健康已加载")

    async def on_unload(self):
        task = getattr(self, "_task", None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        journal = getattr(self, "journal", None)
        if journal is not None:
            journal.db.close()

    async def on_config_update(self, scope: str, config_data: dict, version: str) -> None:
        """宿主更新配置对象后，后续操作直接读取新配置。"""
        return None

    async def _read_body(self):
        try:
            result = await asyncio.wait_for(self.ctx.api.call(f"{BODY}.reproductive_snapshot"), timeout=5)
        except Exception:
            return BODY_UNAVAILABLE
        if not isinstance(result, dict) or not result.get("ok"):
            return BODY_UNAVAILABLE
        world = result.get("world_t")
        if type(world) not in (int, float) or not isfinite(world) or world < 0:
            return BODY_UNAVAILABLE
        result = dict(result)
        for key, fallback in {"stress": 0, "pain": 0, "energy": 50, "estrogen": 0,
                              "progesterone": 0, "endorphin": 0, "cycle_day": None, "cycle_length": None}.items():
            value = result.get(key)
            if type(value) not in (int,float) or not isfinite(value):
                result[key] = fallback
        if result["cycle_day"] is None or not result["cycle_length"] or result.get("gestation_phase") not in (None, "", "recovered"):
            result["cycle_ready"] = False
        return result

    async def _body(self):
        result = await self._read_body()
        if result.get("ok"):
            self.world_t = float(result["world_t"])
            self._body_at = monotonic()
            self.journal.advance(self.world_t, self.config.simulation.gestation_speed)
        return result

    def _fresh_world(self):
        return self.world_t if self._body_at is not None and monotonic() - self._body_at < 95 else None

    def _poll_state(self):
        now = monotonic()
        return {"running": bool(self._task and not self._task.done()),
                "last_poll_age": round(now-self._poll_at) if self._poll_at is not None else None,
                "body_age": round(now-self._body_at) if self._body_at is not None else None,
                "consecutive_failures": self._poll_failures, "error": self._poll_error}

    async def _poll(self):
        while True:
            try:
                body = await self._body()
                self._poll_at = monotonic()
                if body.get("ok"):
                    running = self.journal.running()
                    if running:
                        await self._advance_activity(running, body)
                    elif self.config.autonomy.enabled:
                        await self._autonomous(body)
                    self._poll_error, self._poll_failures = None, 0
                else:
                    self._poll_error = "麦麦身体暂时不可用，孕程和活动暂停；正在自动重试。"
                    self._poll_failures += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._poll_error = f"本轮推进失败（{type(exc).__name__}），将自动重试。"
                self._poll_failures += 1
                if self._poll_failures in (1, 5) or self._poll_failures % 20 == 0:
                    self.ctx.logger.warning(self._poll_error)
            await asyncio.sleep(30)

    async def _location(self):
        try:
            life = await asyncio.wait_for(self.ctx.api.call(f"{LIFE}.get_life_status"), timeout=5)
        except Exception:
            return {}
        return life if isinstance(life, dict) and life.get("ready") and life.get("enabled") else {}

    async def _places(self):
        try:
            result = await asyncio.wait_for(self.ctx.api.call(f"{LIFE}.get_place_catalog"), timeout=4)
        except Exception:
            return None
        if not isinstance(result, dict) or not result.get("ok") or not isinstance(result.get("places"), list):
            return None
        return [place for place in result["places"] if isinstance(place, dict)
                and isinstance(place.get("id"), str) and isinstance(place.get("name"), str)]

    def _place_settings(self, places):
        cfg = self.config.autonomy
        aliases = {**DEFAULT_PLACE_ALIASES, **{p["name"]: p["id"] for p in places or []}}
        allowed = [aliases.get(key, key) for key in cfg.private_locations]
        preferred = aliases.get(cfg.preferred_location, cfg.preferred_location)
        return list(dict.fromkeys(allowed)), preferred

    def _autonomy_rules(self, body, life, now):
        cfg = self.config.autonomy
        hour = now.hour
        in_window = (cfg.start_hour <= hour < cfg.end_hour if cfg.start_hour < cfg.end_hour
                     else hour >= cfg.start_hour or hour < cfg.end_hour if cfg.start_hour > cfg.end_hour else False)
        drive = desire(body, self.config.simulation)
        location = life.get("location")
        allowed_places, preferred_place = self._place_settings(None)
        place_id = life.get("place_id")
        current = life.get("current")
        current = current if isinstance(current, dict) else {}
        preference = (1.0 if not preferred_place or place_id == preferred_place else 0.8) * (1.0 if hour == cfg.preferred_hour else 0.8)
        quota = self.journal.autonomy_progress(now, cfg.cooldown_minutes)
        rules = [
            ("开关", cfg.enabled, "自主模式已暂停"),
            ("身体", bool(body.get("ok")), "无法读取身体状态"),
            ("允许时段", in_window, "当前不在允许时段"),
            ("清醒", not (body.get("sleeping") or life.get("effective_sleeping") or life.get("sleeping")), "角色正在睡眠"),
            ("疼痛", float(body.get("pain", 0) or 0) < cfg.maximum_pain, "疼痛达到上限"),
            ("压力", float(body.get("stress", 0) or 0) <= cfg.maximum_stress, "压力超过上限"),
            ("欲望", drive >= cfg.minimum_desire, "欲望低于门槛"),
            ("每日限额", quota["today"] < cfg.daily_max, "已达到每日限额"),
            ("冷却", quota["cooldown_minutes"] <= 0, "上次活动仍在冷却期"),
            ("麦织", bool(life), "无法读取麦织状态"),
            ("孕产阶段", self._allows_self_activity(), "当前处于产程或恢复，角色暂停自主活动"),
            ("私密地点", bool(place_id and place_id in allowed_places), "当前位置未登记或不在已选地点内"),
            ("日程", not current or current.get("kind") in {"rest", "leisure"}, "正在进行其他安排"),
            ("设备", any(device in DEVICES for device in cfg.devices), "没有可用设备"),
        ]
        blocked = next((reason for _, passed, reason in rules if not passed), None)
        return {"allowed": blocked is None, "reason": blocked, "checks": [
                    {"label": label, "passed": passed, "reason": None if passed else reason} for label, passed, reason in rules],
                "desire": drive, "probability": round(cfg.probability * drive / 100 * preference, 5),
                "location": location, "place_id": place_id, "today": quota["today"], "daily_max": cfg.daily_max,
                "cooldown_minutes": quota["cooldown_minutes"]}

    def _allows_self_activity(self):
        case = self.journal.gestation(self._fresh_world())
        return not case or (case.get("clock") == "ready" and case.get("phase") not in {
            "early_labor", "active_labor", "birth_ready", "labor_paused", "placenta", "postpartum", "other_recovery"})

    @staticmethod
    def _visible_activity(running, scope):
        return running if running and (running.get("origin", "autonomous") == "autonomous" or running.get("scope") == scope) else None

    def _experience(self, since="", scope=None, until=""):
        # 初始角色设定可在面板查，聊天里只陈述当前私聊所知的事实。
        baseline = self.config.simulation.character_experience if scope is None else "unknown"
        data = self.journal.experience(baseline, since, scope, until)
        data["initial_character_setting"] = self.config.simulation.character_experience
        if scope is None and (since or until):
            lifetime = self.journal.experience(baseline)
            for field in ("experience","experience_basis","first_recorded_at"):
                data[field] = lifetime[field]
        return data

    async def _autonomous(self, body):
        cfg = self.config.autonomy
        now = datetime.now().astimezone()
        if not self.journal.begin_autonomy_check(now, cfg.interval_minutes):
            return
        rules = self._autonomy_rules(body, await self._location(), now)
        self._last_attempt = {"at": now.isoformat(timespec="seconds"), "result": rules["reason"] or "本次未抽中"}
        if not rules["allowed"] or random.random() >= rules["probability"]:
            return
        device = choose_device(cfg.devices, cfg.preferred_device)
        if not device or not self.journal.eligible_today(now, cfg.daily_max, cfg.cooldown_minutes):
            return
        if await self._start_self_activity(body, rules, now, device):
            self._last_attempt["result"] = "自主活动开始"

    async def _sync_maiweave_slot_start(self, activity, now, duration):
        try:
            res = await asyncio.wait_for(
                self.ctx.api.call(
                    f"{LIFE}.create_activity_slot",
                    title="私人放松",
                    kind="leisure",
                    start=now.isoformat(),
                    duration_minutes=duration,
                    location=activity.get("location") or "",
                ),
                timeout=5,
            )
        except Exception:
            return None
        if isinstance(res, dict) and res.get("ok") and res.get("plan_id"):
            activity["maiweave_plan_id"] = res["plan_id"]
            with self.journal.db:
                self.journal.db.execute(
                    "UPDATE running_activity SET detail=? WHERE slot=1",
                    (json.dumps(activity, ensure_ascii=False),),
                )
            return res["plan_id"]
        return None

    async def _close_maiweave_slot(self, running, *, completed: bool):
        plan_id = running.get("maiweave_plan_id") if isinstance(running, dict) else None
        if not plan_id:
            return
        with suppress(Exception):
            await asyncio.wait_for(
                self.ctx.api.call(
                    f"{LIFE}.close_activity_slot",
                    plan_id=plan_id,
                    status="completed" if completed else "cancelled",
                ),
                timeout=5,
            )

    async def _start_self_activity(self, body, rules, now, device, duration=None, *, scope=""):
        cfg = self.config.autonomy
        if duration is None:
            duration = random.randint(cfg.duration_min, cfg.duration_max)
        activity = {"id": f"auto:{uuid4().hex}", "started_at": now.isoformat(timespec="seconds"),
                "started_world_t": body["world_t"], "place_id": rules["place_id"],
                "until": body["world_t"] + duration * 60, "duration": duration, "intensity": cfg.intensity,
                "device": device, "location": rules["location"], "origin": "chat" if scope else "autonomous", "scope": scope}
        if not self.journal.start_activity(activity):
            return None
        await self._sync_maiweave_slot_start(activity, now, duration)
        return activity

    @staticmethod
    def _activity_summary(running, body):
        if not running:
            return None
        remaining = max(0, running["until"] - body["world_t"]) if body.get("ok") else None
        return {"activity_id": running["id"], "state": "running", "started_at": running["started_at"],
                "location": running["location"], "device": running["device"],
                "remaining_simulation_minutes": round(remaining / 60, 1) if remaining is not None else None}

    def _development(self, body, scope=None):
        return self.journal.development(self.config.simulation, body, scope=scope)

    def _activity_effect(self, body, device, reached, *, kind="masturbation", intensity=60,
                         duration_minutes=12, rng=None, scope=None):
        progress = self._development(body, scope)
        return effect(body, self.config.simulation, device, reached, rng, kind=kind, intensity=intensity,
                      duration_minutes=duration_minutes, progress=progress)

    async def _advance_activity(self, running, body):
        cfg = self.config.autonomy
        if not cfg.enabled:
            if self.journal.resolve_activity(running, body=body, settings=self.config.simulation, reason="自主模式已暂停或当前孕产阶段不适用"):
                await self._close_maiweave_slot(running, completed=False)
            return
        if not body.get("ok"):
            return
        if not self._allows_self_activity():
            if self.journal.resolve_activity(running, body=body, settings=self.config.simulation, reason="孕产阶段暂不适用"):
                await self._close_maiweave_slot(running, completed=False)
            return
        life = await self._location()
        sleeping_now = bool(
            body.get("sleeping")
            or (isinstance(life, dict) and (life.get("sleeping") or life.get("effective_sleeping")))
        )
        if (sleeping_now
                or float(body.get("pain", 0) or 0) >= cfg.maximum_pain
                or float(body.get("stress", 0) or 0) > cfg.maximum_stress):
            if self.journal.resolve_activity(running, body=body, settings=self.config.simulation, reason="身体、地点或日程已变化"):
                await self._close_maiweave_slot(running, completed=False)
        elif body["world_t"] >= running["until"]:
            feedback = self._activity_effect(body, running["device"], None, intensity=running["intensity"],
                                             duration_minutes=running["duration"], scope=running.get("scope") or "")
            loc_now = life.get("location") if isinstance(life, dict) else None
            if self.journal.resolve_activity(running, body=body, settings=self.config.simulation, feedback=feedback,
                                             location=loc_now):
                await self._close_maiweave_slot(running, completed=True)

    async def _allowed(self, platform, user_id, stream_id, group_id):
        if group_id or not platform or not user_id or not stream_id:
            return False
        if f"{platform}:{user_id}" not in self.config.privacy.private_accounts:
            return False
        try:
            result = await asyncio.wait_for(self.ctx.chat.get_private_streams(platform), timeout=5)
        except Exception:
            return False
        streams = result.get("streams") if isinstance(result, dict) and result.get("success") else None
        return isinstance(streams, list) and any(
            isinstance(s, dict) and str(s.get("stream_id")) == stream_id and str(s.get("user_id")) == user_id and s.get("chat_type") == "private"
            for s in streams
        )

    async def _tool_allowed(self, context):
        return await self._allowed(*(str(context.get(key) or "") for key in
                                    ("platform", "user_id", "stream_id", "group_id")))

    @Tool("private_health_status", chat_scope="private", description=(
        "在已授权私聊读取角色此刻的模拟私密健康状态、周期、自主活动及可选设备。"
        "可查开发程度、当前敏感度、长期松弛度、短时放松度、熟悉度、魅虫上脑和恢复状态。回顾某天用 private_health_history。"
    ), parameters=tool_schema({}))
    async def tool_status(self, **context):
        if not await self._tool_allowed(context):
            return tool_error("当前会话无权使用此工具。")
        body, life = await self._connections()
        rules = self._autonomy_rules(body, life, datetime.now().astimezone())
        world_t = body.get("world_t")
        scope = str(context["stream_id"])
        recovery = self.journal.current_effect(world_t, scope=scope)
        running = self._activity_summary(self._visible_activity(self.journal.running(), scope), body)
        pregnancy = self.journal.status(world_t, scope=scope)
        phase = body.get("phase")
        private_stage = bool(body.get("gestation_phase") or phase in {"pregnancy","postpartum"})
        quota = self.journal.autonomy_progress(datetime.now().astimezone(), self.config.autonomy.cooldown_minutes, scope)
        return tool_result(
            body_available=bool(body.get("ok")), cycle_phase=None if private_stage else phase,
            cycle_day=None if private_stage else body.get("cycle_day"), pregnancy=pregnancy, activity=running,
            experience=self._experience(scope=scope),
            development=self._development(body, scope=scope),
            sensitivities={key: getattr(self.config.simulation, key) for key in
                           ("solo_sensitivity", "partner_sensitivity", "external_sensitivity", "internal_sensitivity")},
            recovery={k: recovery[k] for k in ("mood_delta", "stress_delta")} if recovery else None,
            can_start=rules["allowed"] and not self.journal.running(),
            blocked_reason=None if rules["allowed"] and not self.journal.running() else "当前条件不允许开始",
            today=quota["today"], daily_max=rules["daily_max"], cooldown_minutes=quota["cooldown_minutes"],
            devices=[{"id": key, "name": DEVICES[key][0], "characteristic": DEVICES[key][1]}
                     for key in self.config.autonomy.devices],
        )

    @Tool("private_health_history", chat_scope="private", description=(
        "在已授权私聊回查角色已记录的模拟私密活动，按日期或月份查询。"
        "仅返回本会话的记录和角色自主活动；结果为空表示没有记录。"
    ), parameters=tool_schema({
        "period": {"type": "string", "description": "YYYY-MM-DD 查询某天，YYYY-MM 查询整月，省略为今天"},
        "category": {"type": "string", "enum": list(HISTORY_TYPES), "description": "记录类型，省略为全部"},
    }))
    async def tool_history(self, period="", category="all", **context):
        if not await self._tool_allowed(context):
            return tool_error("当前会话无权使用此工具。")
        if not isinstance(period, str) or not isinstance(category, str) or category not in HISTORY_TYPES:
            return tool_error("请使用 YYYY-MM-DD 或 YYYY-MM，并选择工具列出的记录类型。")
        period = period.strip() or date.today().isoformat()
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", period):
                raise ValueError
            date.fromisoformat(period if len(period) == 10 else period + "-01")
        except ValueError:
            return tool_error("日期无效，请使用 YYYY-MM-DD 或 YYYY-MM。")
        rows = self.journal.history(period[:7], category, scope=str(context["stream_id"]),
                                    day=period if len(period) == 10 else None)
        keys = ("at", "type", "label", "protection", "origin", "outcome")
        return tool_result(period=period, total=len(rows), records=[
            {key: row[key] for key in keys if key in row} for row in rows[:20]
        ])

    @Tool("private_health_activity", chat_scope="private", description=(
        "在已授权私聊开始或中止角色自己的私密模拟活动。先用 private_health_status 查看条件、设备和活动 ID。"
        "开始后只标记进行中，由模拟器推进。不能代替双方确认或登记双方活动。"
    ), parameters=tool_schema({
        "action": {"type": "string", "enum": ["start", "stop"], "description": "开始或中止"},
        "device": {"type": "string", "description": "开始时可选，使用状态工具返回的设备 ID；省略按角色偏好选择"},
        "minutes": {"type": "integer", "description": "开始时可选，模拟分钟数，须在设置的持续时间范围内"},
        "activity_id": {"type": "string", "description": "中止时必填，使用当前活动 ID"},
    }, ["action"]))
    async def tool_activity(self, action="", device="", minutes=None, activity_id="", **context):
        if not await self._tool_allowed(context):
            return tool_error("当前会话无权使用此工具。")
        scope = str(context["stream_id"])
        if action == "stop":
            running = self._visible_activity(self.journal.running(), scope)
            if not running or not activity_id or activity_id != running["id"]:
                return tool_error("请查询当前活动并填写对应的活动 ID。")
            body = await self._read_body()
            if not self.journal.resolve_activity(running, body=body, settings=self.config.simulation,
                                                 reason="角色主动中止"):
                return tool_error("活动状态已变化，请重新查询。")
            await self._close_maiweave_slot(running, completed=False)
            return tool_result(activity_id=activity_id, state="interrupted")
        if action != "start":
            return tool_error("请选择开始或中止。")
        cfg = self.config.autonomy
        if not isinstance(device, str) or (device and device not in cfg.devices):
            return tool_error("请选择状态工具返回的可用设备。")
        if minutes is not None and (type(minutes) is not int or not cfg.duration_min <= minutes <= cfg.duration_max):
            return tool_error(f"持续时间须为 {cfg.duration_min} 至 {cfg.duration_max} 个模拟分钟。")
        body, life = await self._connections()
        now = datetime.now().astimezone()
        cfg = self.config.autonomy
        if (device and device not in cfg.devices) or (minutes is not None and not cfg.duration_min <= minutes <= cfg.duration_max):
            return tool_error("设备或时长设置已变化，请重新查询。")
        if self.journal.running():
            return tool_error("当前条件不允许开始。")
        rules = self._autonomy_rules(body, life, now)
        if not rules["allowed"]:
            return tool_error("当前条件不允许开始。")
        picked = device or choose_device(cfg.devices, cfg.preferred_device)
        running = await self._start_self_activity(body, rules, now, picked, minutes, scope=scope)
        if not running:
            return tool_error("当前条件不允许开始。")
        return tool_result(activity=self._activity_summary(running, body))

    @Command("body_intimacy", description="查看或记录私密健康状态", pattern=COMMAND, intercept_message_level=1)
    async def handle(self, stream_id: str = "", platform: str = "", user_id: str = "", group_id: str = "",
                     matched_groups: dict | None = None, message: dict | None = None, **kwargs):
        if not await self._allowed(platform, user_id, stream_id, group_id):
            return True, None, True
        action = ((matched_groups or {}).get("action") or "").split()
        if action == ["状态"]:
            body = await self._body()
            status = self.journal.status(self._fresh_world(), scope=stream_id)
            drive = f" 模拟欲望 {desire(body, self.config.simulation):g}/100。" if body.get("ok") and not body.get("gestation_phase") and body.get("phase") not in {"pregnancy","postpartum"} else ""
            if status["pregnant"]:
                days = status["simulation_days"]
                return True, (f"本私聊有已确认的模拟怀孕，已过 {days:g} 个模拟日。" if days is not None else "模拟怀孕中。") + drive, True
            return True, f"当前未确认模拟怀孕。有 {status['pending']} 条记录待判定。" + drive, True
        if action == ["孕程"]:
            body = await self._read_body()
            case = self.journal.gestation(body.get("world_t"), scope=stream_id)
            if not case:
                return True, "本私聊暂无妊娠过程记录。", True
            if not case["clock_available"]:
                return True, "身体时钟暂未同步。", True
            return True, (f"{case['phase_label']}。"
                          f"{'当前' if case['active'] else '结束时'}显示孕周："
                          f"{case['gestation_week']} 周 {case['gestation_weekday']} 天。"), True
        if action == ["次数"]:
            data = self._experience(scope=stream_id)
            return True, (f"本私聊可见：自慰 {data['counts']['masturbation']} 次，"
                          f"性交 {data['counts']['intercourse']} 次。空白记录不代表没有更早经历。"), True
        if action == ["开发"]:
            body = await self._read_body()
            data = self._development(body, stream_id)
            if not data["enabled"]:
                return True, "角色开发属性已关闭。", True
            lines = [f"{METRICS[k][0]}：{v:g}/100" for k,v in data["scores"].items() if v is not None]
            if data["laxity_breakdown"]["age"] is None:
                lines.append("角色年龄未设定，长期松弛度未计入年龄因素。")
            if not data["body_available"]:
                lines.append("身体时钟暂未同步，仅显示长期属性。")
            return True, "\n".join(lines), True
        if action == ["设备"]:
            available = [key for key in self.config.autonomy.devices if key in DEVICES]
            return True, "\n".join(f"{key}：{DEVICES[key][0]}，{DEVICES[key][1]}" for key in available), True
        if action == ["历史"]:
            records = self.journal.history(date.today().isoformat()[:7], scope=stream_id)[:10]
            labels = {"protected": "有保护", "unprotected": "未保护", "unknown": "保护未知"}
            lines = [f"{row['at'][:16].replace('T', ' ')} {row['label']} {labels.get(row.get('protection'), '')}".rstrip()
                     for row in records]
            return True, "\n".join(lines) if lines else "本月暂无私密健康记录。", True
        device, reached = None, None
        if action[:2] == ["记录", "自慰"] and len(action) <= 4:
            kind, protection = "masturbation", "not_applicable"
            options = action[2:]
            outcomes = {"达到高潮": True, "未达到高潮": False}
            if options and options[-1] in outcomes:
                reached = outcomes[options.pop()]
            if options:
                if len(options) != 1 or options[0] not in DEVICES or options[0] not in self.config.autonomy.devices:
                    return True, "设备不在可用清单里。用 /亲密 设备 查询。", True
                device = options[0]
        elif len(action) in (4, 5) and action[:2] == ["记录", "性交"] and action[2] in PROTECTION and action[3] == "双方同意":
            kind, protection = "intercourse", PROTECTION[action[2]]
            if len(action) == 5:
                outcomes = {"达到高潮": True, "未达到高潮": False, "结果未知": None}
                if action[4] not in outcomes:
                    return True, "结果请选择达到高潮、未达到高潮或结果未知。", True
                reached = outcomes[action[4]]
        elif action in (["产程", "开始", "确认"], ["出生", "确认"],
                        ["结束", "怀孕", "分娩", "确认"], ["结束", "怀孕", "其他结束", "确认"]):
            body = await self._body()
            world = body.get("world_t")
            case = self.journal.gestation(world, scope=stream_id)
            if not case:
                return True, "本私聊没有对应的妊娠记录。", True
            transition = "labor" if action[0] == "产程" else "other" if action[2:3] == ["其他结束"] else "birth"
            message_id = str((message or {}).get("message_id") or (message or {}).get("id") or "")
            if not message_id:
                return True, "此条消息缺少事件 ID，未记账。", True
            result = self.journal.transition_gestation(case["case_id"], transition, world, scope=stream_id,
                                                       request_id=message_id, rate=self.config.simulation.gestation_speed)
            return True, ("已记录。" if result["ok"] else result["error"]), True
        else:
            return True, ("/亲密 状态\n/亲密 开发\n/亲密 历史\n/亲密 孕程\n/亲密 次数\n/亲密 记录 自慰\n"
                          "/亲密 设备\n/亲密 记录 性交 有保护|未保护|未知 双方同意\n"
                          "/亲密 产程 开始 确认\n/亲密 出生 确认\n/亲密 结束 怀孕 其他结束 确认"), True
        message_id = str((message or {}).get("message_id") or (message or {}).get("id") or "").strip()
        if not message_id:
            return True, "此条消息缺少事件 ID，未记账。", True
        event_key = f"{stream_id}:{message_id}"
        body = await self._body()
        if kind == "intercourse":
            device = "hand"
        else:
            device = device or choose_device(self.config.autonomy.devices, self.config.autonomy.preferred_device)
        duration = 12 if kind == "intercourse" else (self.config.autonomy.duration_min + self.config.autonomy.duration_max) // 2
        effect_data = self._activity_effect(body, device, reached, kind=kind, scope=stream_id,
                                           intensity=self.config.autonomy.intensity, duration_minutes=duration) if device and body.get("ok") else None
        if kind == "intercourse" and effect_data:
            effect_data.update(device=None, device_label=None)
        life = await self._location()
        try:
            result = self.journal.activity(event_key, kind, protection, body, self.config.simulation,
                                           effect=effect_data, location=life.get("location"), scope=stream_id,
                                           place_id=life.get("place_id"), consent=kind!="intercourse" or action[3]=="双方同意")
        except ValueError as exc:
            return True, str(exc), True
        if result.get("duplicate"):
            return True, "这条记录已登记。", True
        suffix = {"pending": "，将在模拟时间到达后显示怀孕判定",
                  "recovery": "，当前在恢复或时钟待对齐，未进行怀孕判定",
                  "cycle_unavailable": "，身体周期数据暂不可用，未进行怀孕判定"}.get(result["pregnancy"], "")
        if self.config.simulation.emotion_link and effect_data is None:
            suffix += "，身体情感联动暂不可用"
        return True, f"已记下{suffix}。", True

    async def _private_note(self, session, text, *, stage="planner"):
        if not any(word in text for word in (*INVITATION_TOPICS, "自慰", "性交", "处女", "性行为", "第一次", "敏感度", "松弛度", "放松度", "紧致度", "开发度", "开发程度", "魅虫", "避孕", "性欲", "怀孕", "孕期", "孕周", "胎儿",
                                              "胎动", "分娩", "待产", "产程", "产后", "新生儿", "哺乳",
                                              "私密健康", "性器官", "外阴", "阴蒂", "阴道", "解剖")):
            return None
        for account in self.config.privacy.private_accounts:
            platform, separator, user_id = account.partition(":")
            if separator and await self._allowed(platform, user_id, session, ""):
                break
        else:
            return None
        note = ("\n【私密健康模拟】按这一轮的情境回应。遇到邀请时，角色愿意且方便就直接接受；"
                "她自己有意愿也可以主动提议，给对方留出回应空间。有具体顾虑时说清条件，不愿意时才拒绝。"
                "表达意愿属于对话；陈述保护状态、已经发生的活动或妊娠结果时，以本会话的记录为准。")
        if any(word in text for word in ("怀孕", "孕期", "孕周", "胎儿", "胎动", "分娩", "待产", "产程", "产后", "新生儿")):
            status = self.journal.status(self._fresh_world(), scope=session)
            note += f"当前私聊可查的模拟怀孕状态：{'已确认' if status['pregnant'] else '无已确认记录'}。"
        if stage == "planner":
            note += ("需要当前状态、设备或属性时用 private_health_status；回顾具体日期用 private_health_history；"
                     "查询孕程用 private_health_gestation；角色明确自己开始或中止独处活动时用 private_health_activity。"
                     "第一次使用这些工具时可以先用 tool_search。对亲密邀请表达接受或提议时直接回复即可；"
                     "需要登记双方已经完成的活动时，走现有私聊命令。")
        asks_body = any(word in text for word in ("体感", "性欲", "欲望", "周期", "经期", "压力", "疼痛", "恢复"))
        body = await self._read_body() if asks_body else BODY_UNAVAILABLE
        if body.get("ok") and not body.get("gestation_phase") and body.get("phase") not in {"pregnancy", "postpartum"}:
            note += f"当前模拟欲望 {desire(body, self.config.simulation):g}/100，压力 {body.get('stress', 0)}。"
            note += "周期可能改变倾向，经期感受按当前体感，不要套固定规则。"
        if asks_body or any(word in text for word in ("进行中", "自慰", "刚才", "做过")):
            if self._visible_activity(self.journal.running(), session):
                note += "一项自主活动正在进行，尚未取得结果。"
            feedback = self.journal.current_effect(self._fresh_world(), scope=session)
            if feedback:
                note += f"活动后模拟反馈仍在衰减：情绪 {feedback['mood_delta']:+g}，压力 {feedback['stress_delta']:+g}。"
        if self.config.privacy.include_anatomy_in_prompt:
            if any(word in text for word in ("性器官", "外阴", "阴蒂", "阴道", "解剖")):
                note += "成年虚构角色自身设定：" + self.config.privacy.character_anatomy
        guidance = self.config.privacy.replyer_prompt if stage == "replyer" else self.config.privacy.planner_prompt
        if guidance.strip():
            note += "\n【本环节的表达要求】" + guidance.strip()
        return note

    @HookHandler("maisaka.planner.before_request", name="private_health_context")
    async def private_context(self, **kwargs):
        if not self.config.privacy.inject_planner:
            return None
        items = kwargs.get("items") or []
        latest = next((item for item in reversed(items) if item.get("item_type") == "UserMessageItem"), {})
        text = " ".join(part.get("text", "") for part in latest.get("parts", []) if part.get("type") == "text")
        note = await self._private_note(str(kwargs.get("session_id") or ""), text)
        if not note:
            return None
        for index, item in enumerate(items):
            if item.get("item_type") == "SystemMessageItem":
                updated = list(items)
                updated[index] = {**item, "parts": [*(item.get("parts") or []), {"type": "text", "text": note}]}
                return {"action": "continue", "modified_kwargs": {**kwargs, "items": updated}}
        return None

    @HookHandler("maisaka.replyer.before_request", name="private_health_reply_context")
    async def private_reply_context(self, **kwargs):
        if not self.config.privacy.inject_replyer:
            return None
        note = await self._private_note(str(kwargs.get("session_id") or ""), str(kwargs.get("reply_reason") or ""), stage="replyer")
        if note:
            return {"action": "continue", "modified_kwargs": {**kwargs, "extra_prompt": (kwargs.get("extra_prompt") or "") + note}}
        return None

    async def _connections(self):
        return await asyncio.gather(self._read_body(), self._location())

    async def get_config_widget_state(self):
        return {
            "check_linkage": ConfigWidgetState(),
            "linkage_result": self._linkage_result or ConfigWidgetState(text="检查连接不会写入活动或触发模拟。"),
        }

    async def on_config_widget_action(self, action_id):
        if action_id == "check_linkage":
            body, life = await self._connections()
            self._linkage_result = ConfigWidgetState(
                text=f"身体：{'可读' if body.get('ok') else '不可达'}。麦织：{'可读' if life else '不可达或停用'}。",
                tone="success" if body.get("ok") and life else "warning",
            )

    @API(name="read_development", description="在登录后的控制台查看游戏成长属性与恢复状态", version="1", public=False)
    async def read_development(self):
        body = await self._read_body()
        data = self._development(body)
        return {"ok": True, **data, "metrics": development_rows(data),
                "devices": [{"id": key,"name": DEVICES[key][0],"value": data["devices"].get(key, 0)}
                            for key in self.config.autonomy.devices] if data["enabled"] else []}

    @API(name="private_overview", description="读取联动状态、触发条件和可用设备", version="1", public=False)
    async def private_overview(self):
        body, life = await self._connections()
        now = datetime.now().astimezone()
        running = self.journal.running()
        activity = None
        if running:
            device = DEVICES[running["device"]][0]
            remaining = max(0, running["until"] - body["world_t"]) if body.get("ok") else None
            activity = {"label": "活动进行中", "device": device, "location": running["location"],
                        "remaining_minutes": round(remaining / 60, 1) if remaining is not None else None}
        cycle_peak = conception_window(body)[0] if body.get("cycle_ready") and body.get("cycle_length") and not body.get("pregnant") else None
        return {"checked_at": now.isoformat(timespec="seconds"), "body_ok": bool(body.get("ok")),
                "life_ok": bool(life), "phase": body.get("phase"), "cycle_day": body.get("cycle_day"),
                "cycle_ready": bool(body.get("cycle_ready")), "stress": body.get("stress"),
                "pain": body.get("pain"), "energy": body.get("energy"), "estrogen": body.get("estrogen"),
                "progesterone": body.get("progesterone"), "autonomy": self._autonomy_rules(body, life, now),
                "last_attempt": self._last_attempt, "poller": self._poll_state(), "experience": self._experience(), "pregnancy": self.journal.status(body.get("world_t")),
                "activity": activity, "cycle_peak": cycle_peak, "menstruating": bool(body.get("menstruating")),
                "recovery": self.journal.current_effect(body.get("world_t")),
                "devices": [{"id": key, "name": item[0], "characteristic": item[1]}
                            for key, item in DEVICES.items() if key in self.config.autonomy.devices],
                "interval_minutes": self.config.autonomy.interval_minutes, "preferred_device": self.config.autonomy.preferred_device,
                "autonomy_enabled": self.config.autonomy.enabled, "emotion_link": self.config.simulation.emotion_link}

    @Tool("private_health_gestation", chat_scope="private", description=(
        "查询当前私聊对应的虚构角色孕周、发育、阶段里程碑、分娩状态、出生确认与产后恢复。"
        "读取实际记录；只提供虚构模拟状态，不能自行变更状态。"
    ), parameters=tool_schema({"case_id": {"type":"string","description":"可选，从本工具返回的妊娠记录中选择"}}))
    async def tool_gestation(self, **context):
        if not await self._tool_allowed(context):
            return tool_error("当前会话无权使用此工具。")
        body = await self._read_body()
        scope = str(context["stream_id"])
        requested = context.get("case_id")
        view = self.journal.gestation(body.get("world_t"), scope=scope, timeline=True,
                                     case_id=requested if isinstance(requested, str) and requested else None)
        if view and view.get("newborn"):
            view["newborn"].pop("id", None)
        if view:
            for field in ("suggestions","allowed_actions","trend"):
                view.pop(field, None)
            for item in view.get("timeline", []):
                item.pop("note", None)
            view["timeline"] = view.get("timeline", [])[-20:]
        return tool_result(gestation=view, cases=self.journal.cases(scope),
                           status=self.journal.status(body.get("world_t"), scope),
                           message=None if view else "本私聊暂无妊娠过程记录。")

    @API(name="read_gestation", description="读取妊娠、产程及恢复界面", version="1", public=False)
    async def read_gestation(self, case_id: str = ""):
        body = await self._read_body()
        world = body.get("world_t")
        cases = self.journal.cases()
        picked = case_id or next((x["id"] for x in cases if x["status"] in {"active","pending","ended"}), "")
        view = self.journal.gestation(world, timeline=True, case_id=picked) if picked else None
        return {"ok": True, "status": self.journal.status(world), "gestation": view, "cases": cases,
                "poller": self._poll_state(), "speed": self.config.simulation.gestation_speed}

    @API(name="preview_gestation", description="预览某个模拟日，不读取或改变正式记录", version="1", public=False)
    async def preview_gestation(self, day: int):
        if type(day) is not int or not 0 <= day <= 290:
            return {"ok": False, "error": "模拟日请选择 0 至 290。"}
        return {"ok": True, "gestation": preview(day)}

    @API(name="operate_gestation", description="执行已确认的妊娠、喂养或照护操作", version="1", public=False)
    async def operate_gestation(self, case_id: str, action: str, request_id: str, feeding: str = "unknown",
                                care: str = "", reason: str = ""):
        if (action not in {"labor","pause","resume","birth","other","feeding","care","correct","rebase"}
            or feeding not in FEEDING or not re.fullmatch(r"[a-zA-Z0-9_-]{12,72}", request_id)
            or (action == "care" and care not in CARE) or len(reason) > 500):
            return {"ok": False, "error": "请选择有效操作，并使用面板生成的操作编号。"}
        body = await self._body()
        return self.journal.transition_gestation(case_id, action, body.get("world_t"), feeding=feeding,
                                                care=care, reason=reason.strip(), request_id=request_id,
                                                rate=self.config.simulation.gestation_speed)

    @API(name="schedule_gestation", description="将用户确认的一般活动加入麦织，不传私密状态", version="1", public=False)
    async def schedule_gestation(self, case_id: str, suggestion: str, start: str):
        body = await self._read_body()
        view = self.journal.gestation(body.get("world_t"), timeline=True, case_id=case_id)
        if not view or suggestion not in {x["id"] for x in view.get("suggestions", [])}:
            return {"ok": False, "error": "这项建议已不可用，请刷新。"}
        try:
            at = datetime.fromisoformat(start)
            if at.tzinfo is None:
                raise ValueError
        except ValueError:
            return {"ok": False, "error": "请选择有效的本地日期和时间。"}
        start_value = at.isoformat()
        ticket = uuid4().hex
        self._schedule_tickets[ticket] = (suggestion, start_value, monotonic() + 9)
        try:
            result = await asyncio.wait_for(self.ctx.api.call(f"{LIFE}.schedule_wellbeing_slot",
                                                             kind=suggestion, start=start_value, ticket=ticket), timeout=7)
        except Exception:
            return {"ok": False, "error": "麦织暂时无法确认写入。请查看日程，或以相同时间重试。"}
        finally:
            self._schedule_tickets.pop(ticket, None)
        return result if isinstance(result, dict) else {"ok": False, "error": "未收到麦织确认。"}

    @API(name="consume_schedule_ticket", description="验证本机面板已确认的一次普通日程操作", version="1", public=True)
    async def consume_schedule_ticket(self, ticket: str, kind: str, start: str):
        linked = self._schedule_tickets.get(ticket)
        if not linked or linked[:2] != (kind,start) or linked[2] < monotonic():
            return {"ok": False}
        self._schedule_tickets.pop(ticket)
        return {"ok": True}

    @API(name="preview_feedback", description="试算设备反馈，不执行模拟或写入记录", version="1", public=False)
    async def preview_feedback(self, device: str, reached: bool, intensity: int = 60, duration_minutes: int = 12,
                               kind: str = "masturbation", outcome: str = "given"):
        if kind not in {"masturbation","intercourse"} or outcome not in {"given","unknown"}:
            return {"ok": False, "error": "请选择活动类型和结果。"}
        if kind=="intercourse":
            device = "hand"
        elif device not in DEVICES or device not in self.config.autonomy.devices:
            return {"ok": False, "error": "此设备未启用"}
        body = await self._read_body()
        if not body.get("ok"):
            return {"ok": False, "error": "暂时无法读取身体状态"}
        feedback = self._activity_effect(body, device, reached if outcome=="given" else None, rng=random.Random(0),
                                         intensity=intensity, duration_minutes=duration_minutes, kind=kind)
        return {"ok": True, "effect": feedback, "recovery": [
            {"minutes": minutes, **decayed(feedback, minutes)} for minutes in (15, 30, 60, 120, 240)
        ]}

    @API(name="read_panel_settings", description="读取参数、单位、说明和编辑版本", version="1", public=False)
    async def read_panel_settings(self):
        data = panel_settings.describe(self.config, CONFIG_PATH.read_bytes())
        data["devices"] = [{"id": key, "label": item[0], "description": item[1]} for key, item in DEVICES.items()]
        places = await self._places()
        data["places"] = places
        if places is not None:
            locations, preferred = self._place_settings(places)
            data["values"]["autonomy"].update(private_locations=locations, preferred_location=preferred)
        return data

    @API(name="save_panel_settings", description="验证并保存面板参数", version="1", public=False)
    async def save_panel_settings(self, revision: str, patch_json: str):
        import json

        try:
            changes = json.loads(patch_json)
            if not isinstance(changes, dict) or not changes:
                return {"ok": False, "error": "没有可保存的更改。"}
            auto = changes.get("autonomy")
            if auto is not None and not isinstance(auto, dict):
                return {"ok": False, "error": "自主安排设置格式无效。"}
            if auto and {"private_locations", "preferred_location"} & auto.keys():
                places = await self._places()
                if places is None:
                    return {"ok": False, "error": "麦织地点库暂不可读，请重新载入。"}
                known = {p["id"] for p in places}
                old_ids, old_preferred = self._place_settings(places)
                selected = auto.get("private_locations", old_ids)
                preferred = auto.get("preferred_location", old_preferred)
                if (not isinstance(selected, list) or any(not isinstance(item, str) or item not in known for item in selected)
                        or not isinstance(preferred, str) or (preferred and preferred not in selected)):
                    return {"ok": False, "error": "地点已变更，请重新载入并从麦织列表选择。偏好地点必须在已选清单内。"}
                auto.update(private_locations=list(dict.fromkeys(selected)), preferred_location=preferred)
            if auto and {"devices", "preferred_device"} & auto.keys():
                selected = auto.get("devices", self.config.autonomy.devices)
                preferred = auto.get("preferred_device", self.config.autonomy.preferred_device)
                if not isinstance(selected, list) or not isinstance(preferred, str) or (preferred and preferred not in selected):
                    return {"ok": False, "error": "偏好设备必须在已选设备内，也可以留空。"}
            saved = panel_settings.save(CONFIG_PATH, Config, revision, changes)
            self.set_plugin_config(saved.model_dump())
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        except OSError:
            return {"ok": False, "error": "本机配置文件无法写入。请检查文件权限后重试。"}
        return {"ok": True, **await self.read_panel_settings()}

    @API(name="archive_activity", description="补录过去的事件，仅写历史", version="1", public=False)
    async def archive_activity(self, request_id: str, kind: str, happened_at: str, protection: str,
                               consent: bool = False, note: str = "", place_id: str = "", device: str = ""):
        if not re.fullmatch(r"[A-Za-z0-9_-]{12,72}", request_id):
            return {"ok": False, "error": "操作编号无效，请重新打开表单。"}
        if kind not in {"masturbation", "intercourse"}:
            return {"ok": False, "error": "请选择事件类型。"}
        if kind == "intercourse" and (not consent or protection not in PROTECTION.values()):
            return {"ok": False, "error": "请明确双方同意并选择保护状态。"}
        try:
            when = datetime.fromisoformat(happened_at).astimezone()
        except ValueError:
            return {"ok": False, "error": "请选择有效的日期和时间。"}
        if when > datetime.now().astimezone():
            return {"ok": False, "error": "只能补录过去的时间。"}
        if kind == "masturbation":
            protection = "not_applicable"
        location = None
        if place_id:
            location = next((p["name"] for p in await self._places() or [] if p["id"] == place_id), None)
            if location is None:
                return {"ok": False, "error": "地点已变更，请从最新列表重选，或留空。"}
        if device and (kind != "masturbation" or device not in DEVICES):
            return {"ok": False, "error": "设备不适用于这条记录。"}
        try:
            record = self.journal.activity(f"archive:{request_id}", kind, protection, {}, self.config.simulation,
                                           origin="archive", at=when, archival=True, note=note.strip(), location=location,
                                           place_id=place_id or None, consent=consent,
                                           device_label=DEVICES[device][0] if device else None)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "duplicate": bool(record.get("duplicate")), "month": when.strftime("%Y-%m")}

    @API(name="add_record_note", description="追加更正说明，保留原记录与判定", version="1", public=False)
    async def add_record_note(self, event_id: str, note: str):
        note = note.strip()
        if not note or len(note) > 500:
            return {"ok": False, "error": "请输入 1 至 500 字的更正说明。"}
        if not self.journal.append_note(event_id, note):
            return {"ok": False, "error": "记录未找到。请刷新后重选。"}
        return {"ok": True}

    @API(name="private_history", description="本机健康面板的私密历史", version="1", public=False)
    async def private_history(self, month: str = "", filter: str = "all") -> dict:
        month = month or date.today().isoformat()[:7]
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month) or filter not in {"all", "sexual_activity", "pregnancy"}:
            return {"success": False, "error": "月份或筛选项无效"}
        return {"month": month, "status": self.journal.status(self.world_t), "entries": self.journal.history(month, filter),
                "experience": self._experience(month, until=month+"-32"),
                "places": await self._places(),
                "active_effect": self.journal.current_effect(self.world_t),
                "devices": [{"id": key, "name": item[0], "characteristic": item[1], "parameter": item[2]}
                            for key, item in DEVICES.items() if key in self.config.autonomy.devices]}

    @API(name="reproductive_context", description="仅供身体仿真同步是否怀孕及已经过的模拟天数", version="1", public=True)
    async def reproductive_context(self) -> dict:
        world = self._fresh_world()
        status = self.journal.status(world)
        active = self.journal.current_effect(world) if self.config.simulation.emotion_link else None
        if active:
            active = {key: active[key] for key in ("hormones", "stress_delta", "mood_delta")}
        view = self.journal.gestation(world)
        fields = ("phase", "phase_label", "cycle_suppressed", "hormones", "body_effects")
        physical = {k: view[k] for k in fields} if view and view.get("clock_available") else None
        if physical and physical["phase"] == "recovered" and physical["hormones"]["prolactin"] < .2:
            physical = None
        return {"ok": True, "pregnant": status["pregnant"], "simulation_days": status["simulation_days"],
                "clock_ready": world is not None and (not view or view.get("clock") == "ready"),
                "clock_state": view.get("clock") if view else ("ready" if world is not None else "offline"),
                "gestation": physical, "effect": active}

    @API(name="body_activity_timeline", description="向麦麦身体提供最小化的活动时间线摘要", version="1", public=True)
    async def body_activity_timeline(self):
        if not self.config.privacy.share_body_timeline:
            return {"ok": True, "enabled": False, "events": [], "running": None}
        activity = self.journal.running()
        return {"ok": True, "enabled": True, "events": self.journal.body_events(),
                "running": {"location": activity["location"], "until": activity["until"]} if activity else None}


def create_plugin() -> IntimacyPlugin:
    return IntimacyPlugin()
