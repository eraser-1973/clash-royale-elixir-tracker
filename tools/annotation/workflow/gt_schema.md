# GT CSV v2：三种时间分离（兼容六字段，不改变 Core 契约）

UTF-8（接受 BOM），英文逗号分隔，第一行字段名。不使用 Excel 公式。
含逗号、换行或双引号的备注须按 CSV 规则加双引号、双引号转义。
核心六字段保持原名和含义，扩展字段只用于标注和评价适配。

| 字段 | 规则 |
| --- | --- |
| session_id | 固定 `real-pilot-20261016` |
| event_id | 人工唯一 ID，例如 `gt_0001`；不是 candidate_id；改动后保留同一事件 ID |
| video_time_s | 兼容旧工具的原 MP4 参考帧，[135,185)。新行建议取cue观测帧，区间时取可回看的参考帧；不是精确起点。旧行保留原值，不自动解释为以下三种时间 |
| card_id | 项目认可 canonical ID 或大写 UNKNOWN，不使用中文名/猜测/合成 card_01…08 |
| ambiguous | 小写 true/false；仅部署性质或阵营不明时为true。仅时间不确定不改变明确事件；身份未知用UNKNOWN+notes |
| notes | UNKNOWN 或 ambiguous=true 必须解释原因；其他行可空；记录遮挡、卡名证据、衍生关系、起点区间等 |
| team | 本工作流每行填写 OPPONENT / SELF / UNKNOWN；原六列文件可读但缺 team 将警告且不能锁定 |
| event_type | CARD_DEPLOYMENT / UNRESOLVED；来源不明或部署性质不明用后者且 ambiguous=true |
| original_frame_index | 推荐填写，原视频从 0 开始的解码帧号，不是 CFR 片段帧号 |
| original_pts_s | 推荐填写，与 video_time_s 同一原视频 PTS，不是 clip_time_s 或 raw_backend_pts |

GT 主表记录真实卡牌部署及待核实部署。SELF 部署可记录供误检分类，不计对手 GT 分母。
移动、跨桥、攻击、塔动画、场景变化和确定的衍生单位不是部署，不写成 CARD_DEPLOYMENT。
可在独立文字复核日志记录这些排除项；不要求把每一帧动画都标注一行。
群体卡一次部署记一条，不按单位数量计数。同一张牌后来再次使用是另一事件。
清晰可见的法术部署也可记录；本片不受 MVP 八卡限制。只有无身份但有足够部署证据才用清晰 UNKNOWN 事件。

## 时间含义

原视频不是严格 30FPS。六位/九位小数用于可重复寻帧，不等于微秒/纳秒真实标注精度。
部署cue区间是 `(前一帧尚无部署证据的 PTS, 首次部署证据的 PTS]`，不是等待单位完全生成。
遮挡导致更宽区间时在time_notes记录，时间不确定本身不改变ambiguous。
校验器允许原 PTS 四舍五入导致的最多1ms数值差，这不是评价时间容差，也不证明起点语义正确。
建议直接复制源 PTS。CFR 的135+显示时间只代表采样网格，不能直接当源 PTS。

## 主CSV新增六个可选字段（不采用sidecar）

每次部署仍一行，避免sidecar的event_id关联丢失。旧六字段仍可读；新字段不自动填充、不从video_time_s回退推断。

| 字段 | 定义与用途 |
| --- | --- |
| deployment_cue_pts_s | B：首次可确认新部署视觉证据的原PTS；Vision Event Detection GT |
| first_unit_visible_pts_s | C：首次能人工辨认新单位/建筑身份的原PTS，不要求完全生成或开始移动；Card Recognition时间参考；无可辨认单位则空 |
| elixir_commit_pts_s | A：游戏接受出牌、实际扣费时刻；Elixir Engine需要的时间。只能来自直接扣费证据，无法观察就空，不能以B/C冒充或减固定延迟 |
| time_uncertainty_ms | 所记录各时间区间宽度的最大值（保守上界，单位ms），不是±误差，不是部署延迟；未知则空 |
| time_evidence | 分号分隔标签，例如cue=VISUAL_DEPLOYMENT;visible=IDENTIFIABLE_UNIT；扣费必须含commit=DIRECT_ELIXIR_OBSERVATION，且备注证据来源 |
| time_notes | JSON对象：时间字段名对应原PTS区间[lo,hi]，detail键为证据来源、遮挡、跨视频对齐说明 |

只有区间可靠时，点字段留空。例如time_notes为 `{"deployment_cue_pts_s":[140.0,140.1],"detail":"动画遮挡"}`，time_uncertainty_ms至少100；不取中点伪装真值。
区间必须有序、覆盖已填点、在源视频索引范围内。辅助时间可跨135/185边界，片段归属由cue确定。能确定源帧时填点，仍建议备注相邻源帧的分辨率区间。
实际扣费不可观察就空，连扣费区间也不能猜测。跨视角证据必须先独立对齐原PTS并记录误差。
当前单侧录像不能视为对手实际扣费日志。校验器只能检查格式及声明，不能证明人工证据真实；锁定前仍需复核。

## Canonical ID 注册

当前 configs/cards.example.yaml 只是测试夹具，没有真实卡名映射。
可立即用 UNKNOWN+中文卡名/证据开始独立标注。不得把已知真实卡牌强行压到八个测试 ID。
需要识别率评价前，由项目负责人确认真实卡名到稳定 ID 的映射，在 canonical_cards.csv 添加
`card_id,name,approved_by`，ID 格式为 `[a-z][a-z0-9_]*`，唯一且非测试占位符。
这是标注包本地批准表，不修改核心 CardCatalog。任意 snake_case 只是语法合法，不等于已认可。
UNKNOWN 可保留在锁定 GT；已知身份覆盖率必须报告。不能为了通过校验捏造 ID。

## 只读检查与锁定

validator 返回 errors、warnings、映射行、文件 hash；不写回 GT，不读预测。
errors 非空退出码1；格式有效退出0，仍可能有空表/重复提示，`gt_complete` 永远 false。
空表、退出0、无警告都不能证明完整性。锁定必须人工完整检查、解决警告或写明保留理由。
疑似重复阈值为同阵营同 card_id 相差≤100ms，仅警告，不是最终 Duplicate Rate。
连续不同事件可有相同 PTS，不自动删除、不按卡牌冷却合并。
