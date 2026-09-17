# Clash Royale Elixir Tracker Master Plan

**Canonical Spec:** `docs/superpowers/specs/2026-09-17-clash-royale-elixir-tracker-design.md`

## Plan Index

1. `docs/superpowers/plans/2026-09-17-01-foundation-clock.md` — 基础工程、值对象、配置与可序列化 Clock/Time Synchronizer。
2. `docs/superpowers/plans/2026-09-17-02-timeline-elixir-decision.md` — append-only Timeline projection、人工修正、Confidence Decision 与 Elixir Engine。
3. `docs/superpowers/plans/2026-09-17-03-persistence-audit-replay.md` — Audit envelope/codec、SQLite、恢复与 Audit-only Replay。
4. `docs/superpowers/plans/2026-09-17-04-vision-baseline.md` — 固定 ROI、Candidate lifecycle、模板识别与 Vision Golden 基线。
5. `docs/superpowers/plans/2026-09-17-05-runtime-workers.md` — Runtime Coordinator、Worker、并发队列、Session 生命周期和 fake-adapter simulation。
6. `docs/superpowers/plans/2026-09-17-06-pyside6-windows.md` — PySide6 Side Panel、Windows 窗口/DPI/快捷键和 live composition。
7. `docs/superpowers/plans/2026-09-17-07-evaluation-e2e.md` — Ground Truth、对齐、指标、报告、gates 与最终 E2E 验证。

## Dependency Order

```text
01 Foundation & Clock
    ↓
02 Timeline, Elixir & Decision
    ↓
03 Persistence, Audit & Replay
    ↓
04 Vision Baseline
    ↓
05 Runtime Coordinator & Workers
    ↓
06 PySide6 & Windows Integration
    ↓
07 Evaluation & End-to-End Validation
```

每份计划的开始条件是所有前置计划测试通过并完成 review。不得并行实现共享接口尚未冻结的相邻计划。

## Completion Checklist

- [ ] Plan 01：Clock 单调、Acquisition/Tracking、slew、序列化与 hash 测试通过。
- [ ] Plan 02：事实折叠、修正/回退、Timeline hash、Decision 边界和 Elixir Golden 测试通过。
- [ ] Plan 03：SQLite append-only、WAL/durability、恢复、cutoff 和 Audit Replay 测试通过。
- [ ] Plan 04：固定 ROI、候选去重/重武装、8 卡模板识别、Golden 视频和性能基线通过。
- [ ] Plan 05：预热、binding barrier、generation 隔离、背压、故障降级和无 Qt simulation 通过。
- [ ] Plan 06：Side Panel、事件操作、DPI/窗口验证、快捷键和 UI 集成测试通过。
- [ ] Plan 07：双视角 ground truth、三种 replay/evaluation、指标报告及 Feasibility Gate 通过。
- [ ] 全量命令 `pytest -q` 通过。
- [ ] 文档中的 Target Metrics 被报告为目标而非绝对承诺。
- [ ] 未引入多进程 IPC、透明 Overlay、自动分辨率或大型深度学习依赖。
