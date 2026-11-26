<h1 align="center">Body Intimacy · 私密健康</h1>

<p align="center">
  A local-first intimate health, physiology &amp; gestation simulation plugin for adult fictional characters in MaiBot.<br>
  面向 MaiBot 成年虚构角色的本地私密健康与模拟妊娠插件 — 本地台账 · 身体/麦织联动 · 自主模拟 · 妊娠与产后 · WebUI 控制台
</p>

<p align="center">
  <a href="https://github.com/lingion/maibot-body-intimacy/releases"><img src="https://img.shields.io/github/v/release/lingion/maibot-body-intimacy?style=flat-square&label=version" alt="Latest Release"></a>
  <img src="https://img.shields.io/github/stars/lingion/maibot-body-intimacy?style=flat-square&logo=github" alt="Stars">
  <img src="https://img.shields.io/badge/MaiBot-1.4.0--1.4.99-4285F4?style=flat-square" alt="MaiBot Version">
  <img src="https://img.shields.io/badge/SDK-2.16.0+-7F52FF?style=flat-square" alt="SDK">
  <img src="https://img.shields.io/badge/lang-Python-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/license-MIT-blue?style=flat-square" alt="License">
</p>

<p align="center">
  <a href="https://github.com/lingion/maibot-body-intimacy/releases/latest">最新版本</a> ·
  <a href="#概要">概要</a> ·
  <a href="#私聊命令">私聊命令</a> ·
  <a href="#角色可调用的工具">Planner 工具</a> ·
  <a href="#身体与麦织联动">联动机制</a> ·
  <a href="#妊娠与产后">妊娠与产后</a> ·
  <a href="#安装与验证">安装与验证</a> ·
  <a href="RESEARCH.md">模型依据</a>
</p>

---

> **Keywords (SEO):** MaiBot plugin, MaiBot 插件, 私密健康, body-intimacy, maibot-body-emulator, MaiWeave, 麦织联动, 麦麦身体, 角色生理模拟, 模拟妊娠, WebUI 控制台, local-first SQLite, adult fictional character simulation

---

## 概要

| 项 | 值 |
|---|---|
| 插件 ID | `lingion.body-intimacy` |
| 插件类别 | `extension`（扩展） |
| 宿主兼容 | MaiBot `1.4.0 – 1.4.99` |
| SDK 兼容 | `2.16.0 – 2.99.99` |
| 声明能力 | `api.call` · `chat.get_private_streams` |
| 本地存储 | SQLite（`intimacy.sqlite3`，不上传第三方） |
| 可选联动 | `maibot-body-emulator`（麦麦身体）· `ilworkcn.maiweave`（麦织） |
| 许可证 | MIT |

本插件用于记录成年虚构角色的私密活动、保护状态、模拟反馈与模拟妊娠进程，全部数据仅保存在本地 SQLite 数据库中。白名单在 MaiBot 插件设置中按 `平台:账号` 配置，**仅已存在的对应私聊可调用命令与工具**，群聊不注入、私密记录不会主动分享。

功能导航：[WebUI 控制台](#webui-控制台) · [私聊命令](#私聊命令) · [Planner 工具](#角色可调用的工具) · [身体与麦织联动](#身体与麦织联动) · [自主模拟](#自主模拟) · [妊娠与产后](#妊娠与产后) · [经历、敏感度与开发属性](#经历敏感度与开发属性) · [安装与验证](#安装与验证)

---

## WebUI 控制台

插件提供 4 个原生 WebUI 页面，可在 MaiBot 管理端直接访问：

| 页面 | 用途 |
|---|---|
| **私密健康控制台** (`overview.html`) | 查看身体与麦织连通状态、当前周期、触发条件、今日次数与冷却剩余；支持按当前身体状态试算设备反馈（不写入历史） |
| **私密健康记录** (`history.html`) | 按月份查看实际模拟事件、保护状态、设备、地点与模拟反馈；支持历史补录与更正说明（附在原记录下方，不覆盖原记录） |
| **妊娠与产后** (`gestation.html`) | 管理模拟孕程时钟、发育/激素曲线、产程确认、出生与恢复照护、麦织中性日程建议及独立预演 |
| **私密健康设置** (`settings.html`) | 分组调整「自主安排」「反馈与模拟怀孕」「私聊与提示词」参数，提供「检查身体和麦织联动」单独诊断入口 |

---

## 私聊命令

仅白名单内已存在的私聊会话可执行：

| 命令 | 说明 |
|---|---|
| `/亲密 状态` | 查看当前周期、模拟欲望与模拟怀孕状态 |
| `/亲密 历史` | 查看本月最近 10 条活动记录 |
| `/亲密 记录 自慰 [设备编号] [达到高潮\|未达到高潮]` | 登记自慰事件；设备或结果缺省时由模拟器选择 |
| `/亲密 记录 性交 <有保护\|未保护\|未知> 双方同意` | 记录明确同意的已完成事件；仅「未保护 + 双方同意」触发受孕模拟概率 |
| `/亲密 孕程` | 查询本私聊的模拟孕周和当前阶段 |
| `/亲密 产程 开始 确认` | 到达预计日期后启动模拟产程 |
| `/亲密 出生 确认` | 产程就绪后记下出生（兼容旧命令 `/亲密 结束 怀孕 分娩 确认`） |
| `/亲密 结束 怀孕 其他结束 确认` | 记录其他结局并进入恢复，不创建出生记录 |
| `/亲密 设备` | 查看可用设备编号及特征 |
| `/亲密 开发` | 查看本会话累计的角色开发属性与短时状态 |

> 身体周期未就绪时仍会保留事件并标注「没有判定」；模拟结果按配置天数确认。

---

## 角色可调用的工具

Planner 可在私聊中通过 `tool_search` 发现以下工具，每次调用均实时校验私聊白名单与会话归属：

| 工具名 | 作用 |
|---|---|
| `private_health_status` | 查询当前状态、周期、恢复情况、已启用设备以及不能开始的原因 |
| `private_health_history` | 按天（`YYYY-MM-DD`）或月（`YYYY-MM`）查询本会话记录与角色自主活动，默认今天 |
| `private_health_activity` | 开始或中止角色自己的模拟活动；开始支持指定已启用设备与设置范围内的模拟时长，中止需传入当前活动 ID |
| `private_health_gestation` | 只读查询本私聊的孕周、发育、已确认里程碑、分娩与恢复状态，不修改进程 |

涉及双方同意登记或结束模拟怀孕的操作，仍强制通过上方的明确确认命令执行，Planner 与联网工具不能代替确认。

---

## 身体与麦织联动

- **麦麦身体 (`maibot-body-emulator`)**：读取周期、激素、疼痛、压力与模拟时钟；可在「私聊与提示词」开关 `share_body_timeline`，将事件类型、时间、地点与进行中剩余时间同步至「麦麦此刻的身体」与「体征时间线」（保护状态、备注与补录仍留在私密健康记录页）。
- **麦织 (`ilworkcn.maiweave`) 日程槽位同步**：
  - 自主活动或工具活动开始时，调用麦织 `create_activity_slot` 同步占用对应时段的中性日程槽位（默认标题 `私人放松`、`kind = "leisure"`，不传递私密设备、生理数值或活动细节）；
  - 活动自然完成、轮询中止或主动 `stop` 时，调用 `close_activity_slot` 将槽位标记为 `completed` 或 `cancelled` 并回收；
  - 推进轮询 `_advance_activity` 仅在进入睡眠（`sleeping` / `effective_sleeping`）或疼痛/压力达到上限时中止活动，避免因麦织日常切换活动或房间而频繁中断。
- **孕程日程建议**：麦织仅接收用户在面板显式确认的普通活动类别（`rest` / `check_in` / `care`）与带时区时间；有日程冲突直接拒绝，不挪动已有计划，不写入私聊编号、妊娠编号、原因或照护对象。

---

## 自主模拟

在「设置 → 自主触发」中开启，仅记录角色自主自慰活动：

- **频率与门槛**：支持每日次数上限、检查间隔、抽签概率、冷却期、允许时段（结束小时小于开始小时即跨午夜）、最低欲望、疼痛上限与压力上限。
- **地点与设备**：地点从麦织角色地点库按地点编号选取（改名不影响配置），偏好项仅从已选清单中选；设备特征仅影响接触方式与角色偏好系数。
- **提示词边界**：私聊提示词支持通过 `privacy` 配置角色设定与 `include_anatomy_in_prompt` 独立开关；仅在已验证私聊讨论相关主题时注入，群聊永不注入。

---

## 妊娠与产后

从控制台进入「妊娠与产后」，页面按以下结构排列（移动端单列同序）：

```text
记录选择｜推进和同步状态
当前阶段｜模拟孕周与倒计时
确认、纠正和照护
发育、激素和日程建议｜历史与审计
独立预演
```

- **独立计速时钟**：在「设置 → 反馈与模拟怀孕 → 孕程时钟」调整 `gestation_speed`，基于身体时钟单独计速，修改倍率仅影响后续时间；身体存档回退时保留已到达进度，可等待追平或重新连接。「独立预演」不推进真实记录。
- **分娩、照护与纠正**：后期到达允许阶段后可确认产程、暂停或恢复，仅确认出生才生成新生儿；支持喂养设定、休息与照护登记；最近一次结局支持填写原因后纠正（原记录保留并标明撤销，已有后续妊娠时禁止回改旧结局）。

---

## 经历、敏感度与开发属性

- **初始经历与敏感度**：可在设置中选择初始性交经历（未知 / 设定为此前没有 / 设定为此前已有），无记录时不推断为无经历。自慰、性交、外部接触与内部接触敏感度独立可调，仅影响新记录与试算，不改写旧反馈。
- **成长与短时状态**：仅升级后正式完成且有反馈的活动累计成长（进行中、中止、补录、试算与重复请求不计入）；涵盖长期熟悉度、设备熟练度、短时放松度、耐受度、恢复负荷、余韵与「魅虫上脑」（可单独开关及调参）。
- **长期松弛度**：独立角色游戏属性，按基础分、成年角色年龄贡献与本人同意且已完成的性交记录累计，越接近 100 增长越慢；不参与同意、敏感度、怀孕或身体变化计算。

> 以上所有数值、曲线与属性均为虚构角色模拟参数，不据此推断现实生理变化。

---

## 安装与验证

### 安装方式

1. 通过 MaiBot 插件中心安装 `lingion.body-intimacy`，或将本仓库克隆至 MaiBot 工作区的 `plugins/` 目录（目录名建议 `body-intimacy`）。
2. 重启或重载 MaiBot 宿主后，在 WebUI「设置 → 插件 → 私密健康」中配置 `private_accounts`（格式如 `qq:123456789`）。
3. 点击「检查身体和麦织联动」确认联动可读状态。

> 仓库根目录不包含 `config.toml`（已在 `.gitignore` 中排除），运行配置由宿主在本地生成与维护。

### 运行测试

```bash
# 使用 MaiBot 运行环境的 Python 执行生命周期测试
python -m py_compile plugin.py
python -m unittest tests/test_lifecycle.py
```

---

## 文档索引

- **[RESEARCH.md](RESEARCH.md)** — 模拟反馈、激素衰减与负荷模型的背景依据
- **[GLOSSARY.md](GLOSSARY.md)** — 插件内术语与状态定义说明
- **[PANEL-REVIEW.md](PANEL-REVIEW.md)** — WebUI 控制台信息架构与交互审阅记录

---

## License

[MIT](LICENSE)

---

<p align="center">
  <sub>本插件仅用于成年虚构角色的本地角色扮演与状态模拟。</sub>
</p>
