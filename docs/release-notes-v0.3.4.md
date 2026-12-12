# maibot-body-intimacy v0.3.4

> Journal correctness release: interrupted activities now close cleanly on every path.

## Fixes

- `activity_interrupted` events carry `world_t`, so the timeline can place interruptions correctly.
- The `:start` body mark is removed when an activity ends, eliminating duplicate timeline rows after an interruption.
- Both early-exit branches (autonomy disabled, gestation-stage inapplicable) now close the maiweave slot when they interrupt a running activity; slots no longer hang open.

## Verification

- Tests: `python -m unittest` 9 tests OK (4 new regression locks, all red before the fix).

---

# maibot-body-intimacy v0.3.4

> 日志正确性版本:被中止的活动在所有路径上都干净收尾。

## 修复

- `activity_interrupted` 事件携带 `world_t`,时间线可正确定位中止时刻。
- 活动结束时删除 `:start` 身体标记,中止后不再出现时间线双行。
- 两个提前退出分支(autonomy 关闭、孕产阶段不适用)中止运行中活动时都会关闭麦织时段;时段不再悬挂。

## 验证

- 测试:`python -m unittest` 9 项通过(4 个新回归锁,修复前全红)。