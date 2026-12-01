# 135–185秒：第一次人工标注操作指南

## 2026-11-07时间修订：不要等单位完全生成

同一次部署记录三个不同时间，均使用原MP4 PTS：

1. 发现新单位后按B回看，首次能确认新部署的动画/线索出现时按E，记录deployment_cue_pts_s。
2. 按N前进到首次可以辨认单位身份的帧，再按E，记录first_unit_visible_pts_s。不要等完全生成或开始移动；无法辨认则空并说明。
3. 只有直接观察实际扣费才记elixir_commit_pts_s。当前单侧录像看不到对手扣费就空，不能复制前两项，也不能减一个固定部署延迟。

E书签不区分类型，请在自己的记录中注明cue/visible/commit和event_id；无需更换查看器。
只知道区间时点字段留空，在time_notes用JSON写原PTS区间，time_uncertainty_ms填最大区间宽度。例如[140.0,140.1]宽100ms，这只是虚构示例。
time_evidence填cue=VISUAL_DEPLOYMENT;visible=IDENTIFIABLE_UNIT；直接扣费才加commit=DIRECT_ELIXIR_OBSERVATION，并在time_notes的detail说明出处。JSON放CSV的双引号转义方式见ground_truth_example.csv。
仅时间不确定，确定的对手部署仍ambiguous=false；只有部署性质/阵营不明才true。
video_time_s是兼容参考帧，新行建议取cue帧，但评价不得自动当任何一种时间。original_frame_index/original_pts_s仍对应该参考帧。
旧标注不自动迁移；保留旧文件，人工复核后另存新版本，禁止改已锁定GT。

目标是你自己找出所有可见的对手新部署，不是给模型的候选打勾。本目录已经准备好，但没有替你填写任何真实事件。

## 1. 先准备文件

在资源管理器打开：
`C:\Users\yurui\Videos\Captures\royale-pilot-20261016\failure-analysis\gt_annotation_workflow\`

先看本指南。把 `ground_truth_blank.csv` 复制一份，重命名为 `ground_truth.csv`（确保不是 .csv.csv）。
用记事本打开副本，保留第一行。推荐记事本手填，避免表格软件改变小数、编码或 ID。
若使用 Excel/WPS，导出为 UTF-8 CSV，所有 ID 当文本，时间保留小数点，不要保存为 xlsx。
`ground_truth_example.csv` 仅演示格式，完全虚构，不要复制进真实文件。

## 2. 先独立通看，再逐帧

双击本目录的 `start_annotation.cmd`。它调用现有 Python/OpenCV，无需安装新软件。
第一次从原文件开头顺序解码到135秒，需要稍等；这是为避免 VFR 随机定位不准确。
出现的是完整原画面，底部为原帧号和原 PTS，没有候选框、置信度或卡牌预测。

先从135秒完整看一遍到185秒，建立局势印象；然后关闭按 Q，再打开做逐帧标注。
需要更早的上下文时可退到135秒前，只用于判断单位是否早已存在，不标注范围外事件。
不要打开 candidate_events.csv、finalized_contact_sheet 或带候选框的诊断样本。
已有 `gt_annotation_package/keyframe_contact_sheet.png` 是不带预测的原画面概览，可以看。

点击视频窗口后使用：

- 空格：播放/暂停。跟不上时会慢放，不跳帧，不把播放速度当真实处理速度。
- N：下一原始帧；B：上一原始帧。
- J / L：向后/前30个原始帧，约1秒，不是严格1秒。长距离回退可能重新解码，需稍等。
- E：暂停并给当前原帧加人工书签，只记源帧号和 PTS，不填写任何标签。
- Q：正常退出，保存 `bookmarks_日期_时间.csv`。不要靠关终端保存。

原画面为1920×1200；为了适配屏幕显示缩小一半，时间和源帧不改变。
若卡牌细节在缩小画面中看不清，可用原始 MP4 的系统播放器全屏复核（不使用其进度条作为精确时间），再回查看器定位。
本机检查到 OpenCV WIN32UI 可显示窗口；如启动报错，把终端错误发回来，不要安装依赖或改核心。

也可在 PowerShell 手动执行（整行复制）：
```powershell
& 'D:\皇室战争\.worktrees\plan4-vision-baseline\.venv\Scripts\python.exe' 'C:\Users\yurui\Videos\Captures\royale-pilot-20261016\failure-analysis\gt_annotation_workflow\annotation_viewer.py'
```

## 3. 判断一条事件

上方红方 Ray 为对手，下方蓝方 Fede 为本方，但不要仅凭出现在哪半场判阵营。
发现疑似新单位/建筑时先暂停，按B回看部署cue，再按N分别记录cue与可辨认帧：

1. 前一帧没有这个新部署，随后出现可解释的部署动画/新实体，且有足够证据归属对手，才记对手部署。
2. 连续追踪已有单位：移动、跨桥、攻击、血条/等级变化不是新出牌。
3. 塔自身攻击、河水、阴影和爆炸变化不是部署；本方部署不计对手事件。
4. 一张群体卡带来多个单位只记一次；已部署卡召唤/分裂/死亡产生的衍生单位不额外记一次卡牌部署。
5. 不知道来源或画面拥挤无法区分新部署与衍生时，保留待核实行：UNKNOWN、ambiguous=true，写原因。不要猜。
6. 能确认对手部署但不能认卡：card_id=UNKNOWN、ambiguous=false，备注解释身份未知；仅时间不确定也不改变此布尔值。

本片允许出现八卡以外的牌，也包括证据清晰的法术，不强行映射预设八卡。
一张牌在不同时间反复使用应记多条，而不是按卡名去重。

## 4. 开始第一条记录

找到第一条事件，回看部署cue按E，再在首次可辨认帧按E；分别填时间，扣费不可见就空。
正常按 Q 后，在新生成的 bookmarks CSV 中找到该书签（只有帧号和原 PTS）。
把这两个值复制到 GT 副本。之后可重新启动继续，已有书签不会被覆盖。
按从早到晚的顺序，event_id 从 gt_0001、gt_0002 递增。真实 session_id 固定 real-pilot-20261016。

以下是**虚构示例，既非本片标签也非真实源 PTS，请勿当 GT 提交**：
```csv
session_id,event_id,video_time_s,card_id,ambiguous,notes,team,event_type,original_frame_index,original_pts_s
FICTIONAL_EXAMPLE_NOT_REAL,example_0001,140.000000,UNKNOWN,false,虚构：确定对手新部署但身份待核实,OPPONENT,CARD_DEPLOYMENT,,
```

真实行必须换成你独立观察并复制的 PTS、源帧号和正确 session_id。
`video_time_s` 与 `original_pts_s` 填相同源 PTS，绝不是比赛倒计时，也不是片段显示的0–50秒。
查看器给出多位小数用于复现，不代表你拥有毫秒级部署真值。备注可写前一帧 PTS、遮挡区间。

## 5. 卡牌 ID 与不确定项

当前项目未提供真实卡牌 canonical 字典，只有 card_01…08 测试占位符，禁止把它们拿来标真实牌。
先统一使用 UNKNOWN，在 notes 写你有证据的中文卡名、辨认依据或“不认识”。
若你确认卡名，可提交给项目负责人批准 `canonical_cards.csv` 的稳定 ID，再人工替换对应行。
不能凭自己拼一个英文字符串就宣称是项目已认可 ID。不需要为了收集事件而等卡表准备完成。
team 填 OPPONENT、SELF 或 UNKNOWN；UNKNOWN 必须 ambiguous=true。
仅收集对手也可以；明确看见的本方部署可额外写 SELF 供后续误检分类。
无法决定的事件保留，不强行清空或删除；是否排除由已固定协议决定，并报告数量。

## 6. CFR30 旧片段怎样使用

可以用已有 `..\gt_annotation_package\review_135_185_cfr30.mp4` 通看，但不要重导出。
片段相对时间只用于粗定位。在 `clip_frame_time_mapping.csv` 查对应 clip_frame_index 行：
source_video_time_s 才是该显示图像原 PTS，source_frame_index 是原源帧号。
grid_original_time_s 和135+clip_time_s只是采样网格，不等于原图时间。
本次核对最大 hold 偏差为35.2ms；重采样可能漏掉首次可见的源帧，不能直接宣称精确部署时刻。
第0张显示图像源 PTS=134.981966667，略早于135秒，只作上下文，不是本段 GT。
因此最终标注请回原视频查看器以 B/N 检查相邻源帧，复制实际 PTS。
如果只能使用重采样图像，记录映射与区间、说明受限，不冒充精确起点；仅时间不确定不要求ambiguous=true。

## 7. 检查有没有漏填

保存 UTF-8 的 ground_truth.csv。第二遍从135秒连续通看到185秒，不依赖第一次的书签位置。
检查每个新部署是否有一行、群体/衍生有没有重复、跨桥/塔动画有没有误算、本方阵营有没有标错。
对每条记录回看前后帧；同一时刻多个部署可有相同 PTS，但 event_id 不同。
边界规则是135≤PTS<185，135秒前已存在的单位不算，185秒及之后不算。
在 `review_notes.md`（你新建的文字文件）记已完整看过两遍、模糊区域、未解决问题和是否有遗漏风险。

双击 `validate_gt.cmd`，默认检查 ground_truth.csv；或执行：
```powershell
& 'D:\皇室战争\.worktrees\plan4-vision-baseline\.venv\Scripts\python.exe' 'C:\Users\yurui\Videos\Captures\royale-pilot-20261016\failure-analysis\gt_annotation_workflow\gt_validator.py' 'C:\Users\yurui\Videos\Captures\royale-pilot-20261016\failure-analysis\gt_annotation_workflow\ground_truth.csv'
```
errors 需人工修正；warnings 需人工复核或在 review_notes 写保留原因。工具不会自动删改你的数据。
空表也可能格式有效，但不是完成；重复提示不等于重复出牌已被证实。

## 8. 保存、锁定、提交

工作文件保存在本目录 `ground_truth.csv`，不要覆盖旧 annotations_blank.csv、源视频或诊断成果。
完成复核后复制为 `ground_truth_locked_v1.csv`，保留工作稿；不要在副本锁定后偷偷修改。
按 evaluation_protocol.md 锁定步骤保存 SHA256 清单和人工声明。未建立真实卡表时可保留 UNKNOWN，报告身份覆盖率。
将锁定 GT、review_notes、canonical_cards.csv、锁定 hash 清单和协议一起提交给下一阶段。
只有你声明阶段 A 完成并锁定后，才可以请求阶段 B 匹配分析；不能边看模型候选边回填遗漏再称独立 GT。
已看过预测的人应声明这一点；尽量让未看预测的同学独立复核。准备工具的人不代替独立标注者。

本轮工作流 READY ≠ GT 已完成。下一步需要你亲自观察、填写、复核、锁定。
