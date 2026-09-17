# Clash Royale 对手圣水训练工具设计规格

**状态：** 已批准，作为实现与验收的唯一权威规格  
**日期：** 2026-09-17  
**目标平台：** Windows  
**首选技术栈：** Python、OpenCV、MSS、NumPy、PySide6、pytest

## 产品目标与 MVP 边界

本项目是训练与受控测试用途的 Windows 桌面工具。它捕获指定的安卓模拟器或 Google Play Games 游戏窗口，从对手在竞技场中的出牌视觉信号检测出牌事件，在预先配置的 8 张卡牌中识别具体卡牌，根据规则配置重放有效事件时间线，实时估算对手剩余圣水，并在游戏窗口旁的置顶小窗口中显示结果。

MVP 只支持：

- 一个预先指定的 Windows 游戏窗口来源；
- 一种固定窗口分辨率、固定 UI 位置和比例；
- 标准 1v1 友谊赛及一份明确版本化的规则配置；
- 一个预先指定、视觉差异明显的 8 卡卡组；
- 普通部队和建筑优先；
- 手动全局快捷键启动比赛，固定倒计时区域 OCR 辅助校时；
- 独立置顶 Side Panel，不覆盖游戏画面；
- 受控测试中同步录制的对手视角作为独立 ground truth。

MVP 不支持：自动分辨率检测、多模拟器、手机投屏、采集卡、天梯、锦标赛、2v2、特殊挑战、镜像、克隆、英雄技能、进化形态、动态费用卡、难以凭短暂特效稳定识别的法术、透明 Overlay、鼠标穿透、DirectX Overlay、进程注入或渲染 Hook。MVP 不引入 YOLO、CNN、PyTorch 或大型机器学习模型；只有基线数据证明 OpenCV 路线无法达到目标时才重新评估。

## 验收层级与目标指标

### Feasibility Gate

首先证明以下完整链路可以稳定运行并自动记录所有关键指标：

`Screen Capture → Event Detection → Card Recognition → Decision → Effective Timeline → Elixir Estimation → Side Panel`

某项指标未达到目标不代表架构失败；系统必须能把误差定位到视觉检测、卡牌识别、时间同步、恢复模型、阶段切换、封顶或事件修正。

### Stable Training Target

以下均为待基线测试验证和调优的 Target Metrics，不是未经实验的绝对承诺：

| 指标 | 目标 |
|---|---:|
| 出牌事件召回率 | ≥ 90% |
| 自动生效事件精确率 | ≥ 95% |
| 已匹配检测的卡牌识别准确率 | ≥ 95% |
| 重复检测率 | ≤ 2% |
| Candidate onset 到 Side Panel 更新 P95 延迟 | ≤ 750 ms |
| OCR 时间与内部比赛时间平均绝对误差 | ≤ 300 ms |
| Event-corrected 圣水平均绝对误差 | ≤ 0.25 |
| End-to-End 圣水平均绝对误差 | ≤ 1.0 |

测试报告还必须包含事件 Precision、False Positive Rate、Miss Rate，卡牌 Per-card Accuracy 和 Confidence Distribution，时间 P95 Error，圣水 P95/Maximum Error，Capture/Processing FPS，并按 Raw Vision、Auto Accepted、Human Corrected、End-to-End 四个视角报告。

## 1. 总体组件边界

采用事件驱动的模块化单体：一个 Python 进程，清晰模块边界，不预建服务化或通用 IPC 框架。

### 四层边界

1. **Adapters / Workers**：Windows/MSS 捕获、OpenCV Vision、OCR、SQLite 持久化、录像、快捷键及 PySide6 适配。
2. **Application**：Runtime Coordinator、Commands、Worker Messages、应用生命周期、不可变 ApplicationStateSnapshot。
3. **Domain Core**：Timeline projection、Elixir Engine、Match Phase、Confidence Decision、Clock Model 的纯确定性规则。
4. **Replay / Evaluation**：审计重放、视频重放、ground truth 对齐、指标和报告。

Runtime Coordinator 是实时状态变化的唯一写入口。Capture、Vision、OCR、Persistence 等 Worker 只能发送结构化消息；不得直接修改 Application State、Timeline、Elixir State 或 Match Phase。UI 只读 Snapshot，并把操作转为 Application Command。

领域核心应同步、确定性、可重放、无 UI/文件/系统时钟依赖。未来若性能数据要求把 Vision Worker 移至独立进程，Timeline、Clock、Elixir 和 Evaluation API 不应重写，但 MVP 不实现多进程抽象。

## 2. 实时数据流

### 应用预热与启动

应用启动后依次初始化 Capture Adapter、模板/ROI/OpenCV 资源、OCR Engine 和配置，并让关键 Worker 进入 `IDLE_ARMED`。只有全部关键 Worker Ready 且窗口/ROI 校验成功，应用才进入 `APPLICATION_READY`，此时才启用 StartMatch 快捷键。StartMatch 不执行耗时初始化。

用户按下快捷键时立即记录 `started_at_monotonic_ns`、创建新的 `session_id` 和递增 `generation`，建立 `match_time=0` 的初始 Clock Model，并开始捕获。所有 Worker Message 进入 Coordinator 的单消费者有序邮箱；Coordinator 为每个接受的状态变化分配严格递增 `runtime_sequence`。`runtime_sequence` 表示处理顺序，不替代事件的比赛时间顺序。

### 数据面与控制面

高频 Frame 不经过 Coordinator：Capture Worker 将只读 `FramePacket` 放入 Capture→Vision 小容量有界队列，队列满时丢旧保新并记录 dropped-frame 计数。OCR 使用独立最新帧槽或低频采样路径，与 Vision 互不阻塞。Vision 输出和 OCR 输出作为 Worker Message 进入 Coordinator。

Coordinator 同步执行：消息验证、session/generation 过滤、事实追加请求、Decision、Timeline projection、Clock/Elixir 重算、Snapshot 发布。慢 I/O 通过有界 Persistence 队列异步执行；它不能阻塞实时路径。达到持久化压力阈值时系统必须显式降级健康状态、减少非关键诊断资产或停止接收新比赛，不能静默丢失权威审计事实。

### 时间戳

- `captured_at_monotonic_ns`：画面实际捕获时刻；
- `candidate_onset_monotonic_ns`：候选首次可靠出现的捕获时刻；
- `emitted_at_monotonic_ns`：Worker 完成结果的时刻；
- `effective_match_time_ns`：通过该结果当时绑定的 Clock revision 从捕获/候选时刻投影得到；
- `recorded_at_utc`：仅用于审计展示，不参与比赛计算；
- `runtime_sequence`：Coordinator 接受事实的全序号；
- `snapshot_revision`：不可变 UI 快照版本。

迟到检测保留其实际比赛时间，可插入历史 Timeline 并触发完整重算；Reset 后旧 generation 的消息被记录为 stale 或忽略，不能污染新局。

### 暂停、恢复、重置和结束

仅隐藏 UI 不暂停 Capture、Vision 或 Clock。真正 Pause 会记录 capture gap；真实比赛 Clock 不冻结。Resume 后可继续调试和人工修正，但 Session 标记 `incomplete_live_observation=true`，不得作为完整 End-to-End 样本。Reset 结束当前 generation、清空实时 projection、创建新 generation；旧消息无效。Match End 停止接收新实时观察，排空必须持久化的权威记录，冻结 session 结束元数据和 audit cutoff。

Worker 故障形成 `WorkerFault`。OCR 故障时以单调时钟继续且同步健康降级；Persistence 故障时停止可审计比赛或明确标记不完整；Capture/Vision 故障产生 capture gap 并使 End-to-End 不合格；UI 故障不得修改领域状态。

## 3. 核心数据模型与事件模型

所有事实是不可变记录。后续事实可以在 Projection 中逻辑覆盖先前事实，但不得物理修改或删除原始记录。使用普通 frozen dataclass、Enum 和小型 value object，不建立 ORM Entity、BaseFact 继承树或通用事件总线框架。

### ID 与引用关系

- `session_id`：一场工具 Session；
- `detection_id`：一个 Vision RawDetection；
- `decision_id`：对某 detection 的自动置信度决定；
- `event_id`：一个可进入 Timeline 的逻辑出牌事件，自动事件和人工补录统一使用；
- `action_id`：用户确认、拒绝、修正、撤销、恢复或回退操作；
- `clock_observation_id` / `clock_decision_id`：OCR 观测及校时决定；
- `timeline_revision` / `clock_revision` / `snapshot_revision`：Projection 版本。

自动事件保持 `event_id → decision_id → detection_id` lineage；人工补录事件只有 `event_id → ManualEventAddedFact`。同一事件多次修改以多个按 `runtime_sequence` 排序的 `UserCorrectionFact` 表示；撤销一次人工操作使用 `UserActionRevertedFact(target_action_id=...)`，而非删除记录。撤回和恢复事件分别记录 `EventWithdrawalFact` 和 `EventRestoredFact`。

### 文件级事实划分

`domain/timeline_facts.py` 只定义：

- `RawDetectionFact`
- `DetectionDecisionFact`
- `UserReviewActionFact`
- `UserCorrectionFact`
- `ManualEventAddedFact`
- `EventWithdrawalFact`
- `EventRestoredFact`
- `UserActionRevertedFact`

`domain/clock_facts.py` 只定义：

- `OcrObservationFact`
- `TimeSyncDecisionFact`
- `ClockModelState`

`application/session_facts.py` 定义：

- `SessionStartedFact`
- `SessionEndedFact`
- `CaptureGapStartedFact`
- `CaptureGapEndedFact`
- `WorkerFaultFact`
- 其他明确的运行事实。

Persistence codec 能编码领域和应用 payload；事实类型本身不依赖 SQLite。

### RawDetection 与 EffectivePlayEvent

`RawDetectionFact` 是 Vision 当时所见的不可变事实，至少包含 detection/card confidence 分量、combined confidence、预测 card、候选时刻、发出时刻、Vision 配置引用和诊断引用。`EffectivePlayEvent` 是从全部审计事实折叠得到的 Projection，包含最终 card、有效比赛时间、source、lineage 和 Timeline 顺序。二者绝不能使用同一个对象；用户把“火球 0.78”改为“骑士”时，RawDetection 永远仍是火球。

所有 Replay 必需字段包括 schema version、session/generation、ID/lineage、runtime sequence、单调/比赛时间、配置和资源 hash、决定阈值、用户动作、resulting clock state、Timeline revision/hash、命令来源和幂等键。图像 patch、各模板得分、帧差统计、耗时 breakdown 等诊断字段可选，并通过资产引用关联。

## 4. Event Timeline

Timeline 是 append-only Audit Records 的确定性 Projection，不是可变事实库。它按 `effective_match_time_ns` 排序，相同时间按稳定的 Timeline tie-break key（事实的有效 runtime sequence 和 event_id）排序。其 fold 输入有明确 audit cutoff；输出 `TimelineProjection`，并提供只读的 `TimelineView` 查询表面；包含：

- 有效事件列表；
- Pending Review 列表；
- 低置信度/拒绝/撤回集合；
- lineage 与每个字段的当前来源；
- `timeline_revision` 和 canonical `timeline_hash`；
- projection diagnostics。

只有自动接受、用户确认或人工补录的事件进入 Effective Timeline。用户拒绝、中低置信度仅记录、已撤回事件不生效。修正改变有效 card 或时间；Revert 取消指定用户动作的投影影响，之前未被回退的事实重新成为当前状态。Restore 使最近的有效 card/time 重新进入 Timeline。

每次会改变 Effective Timeline 的事实使 revision 增加；无效、重复或幂等重放不增加 revision。Hash 使用稳定 schema、字段顺序和整数编码，不能依赖 Python 对象 repr。完整 fold 是 MVP 的默认实现，不做增量缓存。

## 5. Elixir State Engine

Elixir Engine 是纯函数式、确定性计算组件。输入显式包含 `effective_events`、`GameRuleSet`、`CardCatalog` 和 `query_match_time_ns`；不得读取系统时间、文件、UI、Worker 或 Session 单调起点，也不得修改 Timeline。

`GameRuleSet` 包含 `rule_config_ref`、初始圣水、最大圣水、阶段、配置的最大比赛时间、封顶行为和 `regeneration_model`。阶段区间位于逻辑比赛时间坐标中。Session 的 `started_at_monotonic_ns` 只由 Clock 管理，不属于规则。

MVP 仅实现显式的 `CONTINUOUS_RATE`，每阶段用精确有理数表达“圣水单位/纳秒”。核心计算使用整数纳秒和分数，不用 float；跨阶段积分，先恢复、按 Timeline 顺序扣除事件、每段应用满圣水封顶。连续模型是可验证的规则假设，必须用 ground truth 检查；不实现 `DISCRETE_TICK`，但接口不得声称连续模型是永恒真理。

未知 card_id 是 fatal diagnostic，结果 `INCOMPLETE`；不得默认为 0。费用不足产生 `INSUFFICIENT_ELIXIR_BEFORE_EVENT`，仍继续确定性计算 raw 值，结果标记 `INCONSISTENT`。`raw_estimated_elixir` 可为负以支持诊断，`physical_display_elixir=clamp(raw, 0, maximum)`。正常结果是 `CONSISTENT`。Calculation Trace 是可选输出，不形成新事实。

## 6. Time Synchronization

单调时钟是唯一持续基础时间源；wall clock 不参与计算。OCR 读取固定倒计时 ROI，只提供外部观测，失败时比赛时间继续运行。

Clock Model 是可完整序列化的有序整数 Segment 集合。每段保存单调 anchor、match-time anchor、整数 rate numerator/denominator、slew 目标与边界。`project(monotonic_ns)` 查找对应段并用整数运算投影；新段在更新时刻与旧 Model 连续。负向修正只能减速，任何输入下投影不得倒退。

OCR 整数秒读数映射为可能的 match-time 区间，不伪装为纳秒点。Residual 在 `captured_at_monotonic_ns` 上计算：若预测落在区间内则为 0，否则为到最近边界的有符号距离。confidence、格式、计时方向、阶段兼容性、ROI 健康和残差共同决定 `ACCEPT`、`ACCEPT_WITH_LIMIT` 或带原因的 `REJECT`。所有阈值配置化；最大单次校正受限，校正通过 slew 渐进收敛，不直接改 anchor 造成跳变。

`UNSYNCED` 使用 Acquisition 配置：允许更大残差，但要求更多连续高质量、方向和阶段一致、残差近似一致的 Observation；建立校正后经过稳定条件转入 Tracking。Tracking 使用更严格的 deadband、normal limit、hard outlier limit 和 consensus。单条异常不能大幅改变 Clock。

Time Synchronizer 维护 `last_accepted_observation_capture_time` 和 `last_clock_update_monotonic_ns`。捕获时刻不晚于最近接受观测的迟到/乱序 OCR 只记录 `REJECT_STALE_OBSERVATION` 或 `RECORDED_LATE_OBSERVATION`，不能产生新 slew。实时校正只沿 observation time 前进；MVP 不为乱序观测重建 Clock 历史。

每个改变映射的决定增加 `clock_revision` 并把完整 `resulting_clock_state` 写入审计。Replay 直接恢复历史 state，不用新版本算法重算。历史 Detection 已保存的 `effective_match_time_ns` 与其绑定 clock revision 不因后续校时而改写。Phase 边界按投影时间决定，并由 Evaluation 专门检查边界误差。

同步健康状态至少含 `UNSYNCED`、`ACQUIRING`、`SYNCED`、`DEGRADED`、`FAILED`，它与数学 Clock state 分离。UI 在未同步时仍可显示估算，但必须标识未校准。可选诊断指标含 `time_to_first_sync`。OCR residual 只评估同步器内部一致性；Mean/P95 Time Error 必须相对独立 ground truth 计算。

## 7. Vision Pipeline

### 边界与契约

Vision Core 只把 `FramePacket` 转为 `VisionOutput`，不依赖 Domain、UI、Coordinator、Queue、Qt 或 SQLite。`vision/models.py` 拥有 `FramePacket`、`VisionOutput` 和候选不可变模型；不得导入 `application.worker_messages`。

Live 路径为：

`CaptureWorker → Vision Frame Contract → VisionPipeline → VisionOutput → VisionWorker → Application Worker Message → Coordinator`

Offline Replay 直接调用同一 VisionPipeline。Frame Contract 含 `frame_id`、可选 session/generation、捕获单调时间、source sequence、只读 NumPy 图像、ROI/profile identity；不含队列、线程或 UI 对象。

### MVP 算法

选择固定 ROI + 帧差/状态变化 Candidate Detection + 模板匹配。ORB 可作为诊断实验，不是默认决策路径；深度模型不进入 MVP。

固定分辨率 profile 配置 arena event ROI、timer ROI、mask、缩放/颜色预处理、8 张模板资源 hash 和全部阈值。Event Detection 与 Card Recognition 分开：前者回答是否发生一次出牌及其 onset，后者回答 8 张中的哪张；分别输出 `event_confidence` 和 `card_confidence`。

候选生命周期为 `ARMED → ACCUMULATING → FINALIZED/CANCELLED → SUPPRESSED → REARMED`。变化超过 onset 条件建立候选，连续多帧积累空间/时间 evidence；稳定窗口达到 finalize 条件时输出一次结果；证据衰减、超时或不满足形态时取消。Finalize 后同一局部区域保持 suppression，只有变化回落并持续满足 rearm 条件才重新武装。因此同一张卡日后可再次检测，而同次出牌不会逐帧重复。

多个快速出牌通过可配置空间簇、时间间隔和独立候选槽区分；若证据无法可靠拆分，输出 ambiguity diagnostic，不能伪造两个高置信事件。丢帧不做帧数假设，所有窗口使用捕获时间；Processing FPS 低时因丢旧保新保持低延迟，并把 sampling gap 写入诊断。

Recognition 对规范化候选 patch 与每张卡多个模板计算可解释得分，保存 top-1、top-2、margin 和质量指标。`combined_confidence` 由版本化配置中的明确单调公式组合 event/card confidence 并限制到 `[0,1]`；它是策略分数，不宣称校准概率。具体卡无法确定时输出 `predicted_card_id=None`，保留事件候选供记录/复核。

模板集必须覆盖实际固定来源中的合理动画、背景和轻微时间差；正样本来自已标注真实出牌 patch，负样本包含无出牌、特效、单位经过、塔攻击、UI 动画和相似卡。训练/调参/测试按整场比赛分割，防止相邻帧泄漏。

## 8. Confidence Decision 与人工修正

Confidence Decision 是纯策略层，输入 RawDetection 和版本化阈值配置，输出不可变 `DetectionDecisionFact`：

- `combined_confidence >= auto_accept_threshold`：`AUTO_ACCEPTED`，立即创建有效 event；
- `review_threshold <= confidence < auto_accept_threshold`：`PENDING_REVIEW`，不影响圣水；
- `confidence < review_threshold`：`RECORD_ONLY`，不影响圣水。

必须满足 `0 <= review_threshold <= auto_accept_threshold <= 1`。缺少 card_id 的检测即使 event confidence 高也不能自动生效。Decision 保存原始分数组件、策略版本和阈值引用，不因未来调参改变。

用户命令包括确认、拒绝、修改卡牌/时间、补录、撤回、恢复和回退某个人工动作。Coordinator 校验 session、generation、expected revision、权限范围和 command idempotency key，然后追加事实并重建 Timeline、Elixir 与 Snapshot。高置信自动事件也允许事后修改或撤回。任何操作均不能直接加减圣水。

UI 只允许编辑最近若干事件，但审计和 Projection 不限制完整历史。并发或重复点击通过 `command_id` 和 `expected_snapshot_revision` 得到确定的 accepted/already-processed/conflict 结果。

## 9. Application State 与 PySide6 UI

应用生命周期至少包含 `INITIALIZING`、`APPLICATION_READY`、`MATCH_RUNNING`、`MATCH_PAUSED_WITH_GAP`、`MATCH_ENDED`、`DEGRADED`、`SHUTTING_DOWN`。ApplicationStateSnapshot 是不可变值，包含 revision、lifecycle、session/generation、当前 match time/phase/rate、Elixir result 与可靠性、最近事件、pending count、最近 card、OCR/internal time、sync health、FPS/latency、Worker health、persistence health 和 evaluation eligibility。

Coordinator 将最新 Snapshot 发布到线程安全 latest-value slot；Qt Bridge 以限频 pull 或 queued signal 把快照送入主线程，旧 revision 被丢弃。UI 更新不得阻塞 Vision，也不得让每个高频状态形成无限队列。

Side Panel 支持 Always on Top、拖动、紧凑尺寸、默认置于游戏窗口旁。主视图显示当前对手圣水、阶段、最近识别卡、Running/Paused/Degraded、pending 数量及可靠性。展开的 Debug/Event 面板显示最近事件、费用、时间戳、confidence、状态、OCR/internal time/residual、FPS、处理延迟和最近成功校时。操作通过 ViewModel 生成 Application Command。

Windows 适配处理固定窗口 attach、DPI/坐标验证和全局快捷键。无目标窗口或 ROI 不匹配时阻止 StartMatch。MVP 不捕获/排除自身 Overlay，因为 Side Panel 位于游戏窗口旁且 Capture 只取明确窗口 ROI。

## 10. Persistence / Logging

SQLite 是唯一权威 Audit Store；运行时不维护第二份 JSONL 权威日志。大图像、视频、patch 等二进制资产以内容 hash 命名存储，SQLite 保存引用、长度和校验和。

Audit Record envelope 至少包含 `schema_version`、`record_id`、`record_type`、`session_id`、`generation`、`runtime_sequence`、`occurred_monotonic_ns`、`recorded_at_utc`、`payload_schema_version`、`payload`、`config_refs`、`source_command_id`、`checksum`。Codec 对明确注册的 dataclass/enum/value object 编解码，未知 schema 明确失败，不做静默猜测。

Persistence Worker 使用单 writer、事务批次和 SQLite WAL。Durability profile 明确配置 synchronous 等级、批次上限、flush 间隔和 shutdown flush deadline，并写入 Session 元数据。Coordinator 只有在关键事实进入受控 persistence queue 后才推进相应 durability watermark；不能把“入内存队列”宣称为已落盘。

每局冻结 rule/card/vision/sync/decision/target metric 配置的版本、canonical 内容 hash 和资源 manifest。Session End 保存 `audit_cutoff_runtime_sequence`、完整性标志、capture gaps、最终 watermarks 和配置引用。恢复时扫描 checksum、sequence gap、未完成事务语义、缺失资产并形成显式 Recovery Report。

append-only 指业务事实不可 UPDATE/DELETE。允许独立的 processed-command 表或记录来实现幂等，但其结果必须可审计。Persistence 慢或失败时按压力等级保留权威事实，优先丢弃可选诊断资产；无法保证权威事实时停止合格 Session 并标记 incomplete。

## 11. Offline Replay 与 Evaluation

Replay 与 Evaluation 独立于实时 Side Panel，并复用 Timeline、Clock state restore、Elixir Engine 和 Vision Core API。

### 三种重放模式

1. **Audit-only Replay**：按 session、generation、audit cutoff 和 runtime sequence 解码事实，恢复历史 Clock state，重建 Timeline/Elixir/Snapshot；验证 hash 与水位。
2. **Faithful Processed-frame Replay**：只使用现场实际送入 Vision 的 frame manifest、原配置和资源，复现当时数据面条件。
3. **Full-video Evaluation**：从原始录像以指定新配置重新采样并创建新的 Evaluation Run；不得冒充现场历史。

每个 Evaluation Run 保存 run id、模式、输入 session、audit cutoff、算法/配置/资源 hash、ground truth version、匹配策略版本和结果 hash。

### Ground Truth 与对齐

测试同步保存被测视角录像、对手视角录像、系统 Raw/Decision/Corrected events、OCR observations/decisions、估算值、真实圣水值及关键时间戳。对手视角真实圣水是独立 ground truth；人工修正事件只是 Reference Event Timeline，不能替代它。

对齐模型保存两个录像各自的时间轴、同步锚点、整数 offset/drift 表达、人工校验点、版本和置信诊断。事件匹配使用版本化的一对一匹配窗口和 card 条件，不能让一个检测匹配多个 GT 事件。Duplicate 是额外匹配同一 GT 的检测；miss 是无匹配 GT；false positive 是无匹配检测。

### 评估层级

- **Vision Evaluation**：事件检测与卡牌识别；
- **Event-corrected Evaluation**：人工修正完整事件，隔离 Clock/规则/Elixir Engine；
- **End-to-End Evaluation**：完全使用自动路径对真实圣水；
- 报告额外切片 Raw Vision、Auto Accepted、Human Corrected。

圣水误差在版本化采样点计算 MAE、P95、Maximum，并单独报告阶段边界和满圣水封顶附近。延迟以 `candidate_onset_monotonic_ns → snapshot/UI applied monotonic_ns` 定义，报告平均和 P95。Time Sync ground-truth error 与 OCR residual 分开。

有 capture gap、缺失权威审计、配置/资源 hash 不完整、ground truth 对齐不合格或 fatal replay mismatch 的 Session 不得作为完整 End-to-End 样本；报告必须说明排除原因。Feasibility Gate 与 Stable Target 由独立版本化 target metric 配置评定。

## 12. 并发与线程模型

线程集合：PySide6 Main、Runtime Coordinator、Capture、Vision、OCR、Persistence，以及按需 Recorder 和 Asset Loader。不得“每一步一个线程”。Domain 计算默认由 Coordinator 同步调用。

边界通信：

- Capture→Vision：容量很小的 latest-biased bounded queue；
- Capture→OCR：独立 latest frame slot/低频触发；
- Worker→Coordinator：有界结构化消息队列；
- Coordinator→Persistence：有界审计写请求；
- Coordinator→UI：latest immutable Snapshot；
- UI→Coordinator：Application Command queue。

共享对象限于不可变配置、只读模板、只读 Frame、不可变 Message/Snapshot 和明确拥有者的队列。NumPy Frame 在发布后必须 `writeable=False` 或由所有权约定保证不再修改。

每个 Worker 有 heartbeat、state、last_success、last_error 和 queue pressure。Startup 使用 readiness/barrier，Session Binding 在 StartMatch 时把 session/generation 绑定到已预热 Worker；绑定确认前若存在短暂空窗，必须记录 startup capture gap，不能伪称完整。Shutdown 先禁用命令、停止生产、结束 Session、排空权威持久化、停止 Worker、关闭 SQLite、退出 Qt；daemon 线程只作为进程强退的最后保障。

## 13. 工程落地结构与模块 API 边界

### 错误处理与恢复

错误分为可恢复数据质量问题、组件降级、Session 完整性破坏和 fatal application error。所有错误以结构化 reason code、组件、时间、session/generation、可恢复性和诊断保存。

- Capture/Vision sampling gap：继续运行，标记 capture gap 和 E2E 不合格；
- OCR 暂时失败：Clock 自由运行，health 逐级降级；
- OCR stale/outlier：记录但不校正；
- 未知 card：Elixir `INCOMPLETE`，UI 显示不完整；
- 费用不足：继续 raw 计算，`INCONSISTENT`；
- Persistence backpressure：降低可选资产，不能丢权威事实；
- SQLite/校验失败：停止合格采集，保留可恢复信息；
- UI 关闭：触发受控 shutdown，不直接杀 Worker；
- Worker 崩溃：Coordinator 记录 fault，可按明确策略单次重启或保持 degraded；重启形成 gap。

应用重启可以读取未正常结束 Session 并生成 Recovery Report，但 MVP 不要求无缝继续一场仍在进行的真实比赛。

### 配置管理

配置分为：application、capture/window profile、ROI、vision/template manifest、OCR、sync acquisition/tracking、confidence decision、card catalog、game rules、persistence durability、UI、evaluation matching、target metrics。

配置使用显式 schema version、稳定 canonical serialization 和内容 hash。启动时验证跨配置约束：固定分辨率与 ROI 边界、8 张 enabled card 与模板完整性、费用存在、阶段连续无重叠、阈值顺序、整数比率有效、资源 hash 匹配。任何会影响结果的参数不得硬编码在算法中。

Session 开始冻结完整配置引用；运行中修改只影响下一局。测试报告同时记录规则版本、阈值版本、算法版本和资源 hash。

### 测试策略

所有实现遵循 pytest TDD。

- **纯单元测试**：ID/value objects、Clock projection/slew、Timeline fold、correction/revert、Elixir phase/cap/diagnostics、Decision boundaries、codec、metrics；
- **Property/参数化测试**：Clock 不倒退、fold 幂等、同输入同 hash、Elixir 分段积分、confidence 边界；
- **Golden Audit 测试**：固定审计流得到固定 Timeline/Clock/Elixir/hash；
- **Golden Frame/Video 测试**：ROI、候选 lifecycle、模板 top-1、重复抑制、丢帧时间语义；
- **集成测试**：SQLite recovery、Worker pressure、generation 隔离、binding barrier、UI command/snapshot；
- **E2E 受控测试**：双视角录像、ground truth 对齐、自动报告和 gates；
- **性能测试**：Capture FPS、Processing FPS、队列丢帧、candidate-to-overlay P95、持久化压力。

Golden 数据必须小、版本化、许可明确；大录像放资产目录并以 manifest/hash 引用。随机或时间相关测试使用 fake monotonic clock 和固定 seed。

### 推荐目录结构与 API

推荐包名 `cr_elixir_tracker`：

```text
pyproject.toml
src/cr_elixir_tracker/
  domain/
    ids.py
    time_values.py
    cards.py
    rules.py
    timeline_facts.py
    timeline.py
    elixir.py
    confidence.py
    clock_facts.py
    clock.py
  vision/
    models.py
    profiles.py
    preprocess.py
    candidates.py
    recognition.py
    pipeline.py
  application/
    commands.py
    worker_messages.py
    session_facts.py
    coordinator.py
    state.py
    snapshots.py
  workers/
    capture.py
    vision.py
    ocr.py
    persistence.py
    recorder.py
  persistence/
    audit.py
    codec.py
    sqlite_store.py
    assets.py
    recovery.py
  replay/
    audit_replay.py
    frame_replay.py
  evaluation/
    models.py
    alignment.py
    matching.py
    metrics.py
    reports.py
    gates.py
  ui/
    bridge.py
    viewmodels.py
    main_window.py
    event_panel.py
    debug_panel.py
  windows/
    window_source.py
    hotkeys.py
    dpi.py
  config/
    loader.py
    validation.py
  bootstrap.py
tests/
  unit/
  golden/
  integration/
  e2e/
configs/
assets/
  templates/
  golden/
```

关键 API 方向：

```text
ClockModel.project(monotonic_ns: int) -> int
TimeSynchronizer.observe(model, observation, config) -> TimeSyncOutcome
project_timeline(records, cutoff_runtime_sequence) -> TimelineProjection
calculate_elixir(events, rules, cards, query_match_time_ns, trace=False) -> ElixirCalculationResult
decide_detection(raw_detection, policy) -> DetectionDecisionFact
VisionPipeline.process(frame: FramePacket) -> tuple[VisionOutput, ...]
AuditStore.append(batch: Sequence[AuditRecord]) -> AppendReceipt
AuditReplay.rebuild(run_spec: ReplayRunSpec) -> ReplayResult
EvaluationRunner.run(spec: EvaluationRunSpec) -> EvaluationResult
RuntimeCoordinator.handle(message_or_command) -> CoordinatorEffects
```

模块依赖必须单向：Domain 不导入 Application/Persistence/UI/Vision；Vision Core 不导入 Application；Application 可编排 Domain 并消费 Vision DTO；Adapters 实现边界；Replay/Evaluation 调用 Core API。PySide6 只存在 UI/Windows composition 边界。

### 开发顺序

1. Foundation & Clock；
2. Timeline, Elixir & Decision；
3. Persistence, Audit & Replay；
4. Vision Baseline；
5. Runtime Coordinator & Workers；
6. PySide6 & Windows Integration；
7. Evaluation & End-to-End Validation。

每一阶段必须产生可独立测试的工作结果，并通过相应单元/Golden/集成 gate 后进入下一阶段。禁止为了未来功能提前引入通用插件框架、多进程 IPC、深度模型、透明 Overlay 或多分辨率自动校准。

### 主要技术风险与缓解

| 风险 | 缓解 |
|---|---|
| 竞技场动画/特效造成误检 | 固定 ROI、时空候选证据、负样本、suppression/rearm、保留诊断 patch |
| 同一次出牌跨多帧重复 | Candidate lifecycle，而非单一固定 cooldown |
| 快速连续出牌合并 | 空间簇与独立候选；不确定时标记 ambiguity |
| 模板对动画/背景敏感 | 每卡多模板、标准化、top1-top2 margin、整局隔离评估 |
| 捕获快于处理造成高延迟 | 小容量有界队列、丢旧保新、基于时间而非帧数 |
| 用户启动偏差使 OCR 永不接受 | 独立 Acquisition 模式与严格共识 |
| OCR 异常导致时间跳变 | interval residual、outlier reject、限幅 slew、单调约束 |
| 乱序 OCR 二次拉偏 | observation capture watermark，stale 只审计不校正 |
| 修正覆盖原始证据 | append-only facts，RawDetection 与 EffectiveEvent 分离 |
| 规则模型不符合真实游戏 | 规则版本化，continuous model 显式为假设，用对手视角验证 |
| Persistence 拖慢实时链路 | 单独 Worker、有界队列、批事务、压力降级、不阻塞 Vision |
| UI 阻塞/消息风暴 | immutable latest Snapshot、限频桥接、Qt 主线程只渲染 |
| Session Reset 后旧结果污染 | session_id + generation 校验 |
| 评估数据泄漏或时间错位 | 按整局分割、版本化对齐、独立 ground truth、一对一匹配 |

### 明确不变式

1. `RawDetectionFact ≠ EffectivePlayEvent`。
2. Coordinator 是实时状态唯一写入口。
3. UI 不计算也不直接修改圣水。
4. OCR 不是比赛时钟；单调时钟持续运行。
5. Clock 校正不能让 match time 倒退。
6. 原始事实 append-only；修正通过新增事实表达。
7. Effective Timeline 是 Elixir Engine 的主要事实来源。
8. 实时和 Replay 使用同一 Domain/Vision Core API。
9. 所有结果相关配置均版本化并冻结到 Session。
10. Capture gap 的 Session 不冒充完整 End-to-End 样本。
11. Persistence 慢不能阻塞实时 Vision 路径，也不能静默丢失权威事实。
12. MVP 优先简单、可测、可解释；复杂度必须由数据证明。
