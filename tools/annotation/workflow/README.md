# 独立人工标注工作流

2026-11-07协议v2：主CSV增加六个可选字段，部署cue、首次可辨认、实际扣费分开记录。扣费不可见则空，禁止固定延迟推断；仅时间不确定不标ambiguous。旧六字段仍可读，但新评价需要人工复核时间语义。

workflow_manifest.json与verification.json保留2026-10-28历史准备记录，旧hash不代表本次修订。不得篡改历史记录或声称旧hash仍匹配；锁定新GT时，对当前schema/协议/validator/CSV建立新版本hash清单，不覆盖任何已锁定GT。

先打开 `annotation_guide_zh.md`，再双击 `start_annotation.cmd`。本目录没有真实事件标签。

- 复用上级 `gt_annotation_package/review_135_185_cfr30.mp4` 与已有时间映射；不重新导出。
- 精确检查使用原视频逐帧查看器，逐帧 PTS 与独立索引核对；不运行 Vision。
- `source_timestamps.csv` 仅从已有 frame_manifest 提取源帧号与 PTS，不包含候选或识别信息。
- `ground_truth_blank.csv` 是空白模板，另存为 `ground_truth.csv` 后人工填写。
- `ground_truth_example.csv` 完全虚构，不是本片真值，校验器会拒绝其 session_id。
- `canonical_cards.csv` 暂为空：现有项目只有合成测试 ID，未建立真实卡牌 canonical 字典。不要填 card_01 等占位符；先用 UNKNOWN 并在 notes 写卡名证据，后续人工批准 ID 映射。
- `gt_schema.md` 定义字段；`evaluation_protocol.md` 固定未来匹配规则；不在此阶段匹配预测或计算指标。
- `verification.json` 是本次准备检查，不是“GT 已完成”证明。

阶段 A 到完成、检查、人工签署锁定之前，不打开 candidate_events.csv、预测接触表或候选审查文件。
阶段 B 使用锁定副本与协议 hash，再单独申请/运行评估。本片为开发诊断数据，不是 Held-out。

无需安装依赖。使用现有 worktree 的 Python/OpenCV。移动 worktree 后需修改两个 cmd 中的 Python 路径。
查看器窗口须处于前台才能接收按键；Ctrl+C/异常退出可能来不及保存，正常按 Q 保存书签。
