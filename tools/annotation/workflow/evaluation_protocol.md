# Pilot 135–185s 评价协议 v2（2026-11-07，尚未运行）

## v2三时间合同（替代v1起点含义与通用容差）

先锁定GT、字段语义、各自证据、缺失数量和时间精度，再匹配预测。不得从video_time_s自动回退推断三时间。

- Deployment Cue Detection Accuracy：指部署cue上的Precision/Recall，无TN不报普通分类accuracy。deployment_cue_pts_s对预测first_seen_video_time_s，一对一时间窗口±300ms，不等待单位完全生成。区间GT按点到闭区间距离≤300ms建立边并最小化该距离；宽度>300ms单列时间未解，保留事件存在性、数量及Recall上下界，不伪造精确时刻。
- First Visible Recognition Accuracy：沿cue一对一配对，在身份已知、first_unit_visible_pts_s有直接参考的样本中，取该时刻起+500ms内最早识别结果；正确卡牌数/合格配对数，无结果或预测UNKNOWN算错误。提前正确结果单列early；另报识别输出时间减可辨认时间的延迟。区间只报告延迟界，不取中点；身份未知、时间缺失、边界截断单列。当前日志若没有真实识别输出时间则N/A，不拿候选起点冒充识别时刻。
- Elixir Commit Timing Accuracy：仅有独立直接扣费GT且PTS已对齐时，评价系统用于引擎的事件时间相对elixir_commit_pts_s的MAE/P95及±100ms命中率。区间GT仅报误差界及确定通过/失败/未解数。没有独立实际扣费GT则N/A；禁止B/C减固定延迟生成A，禁止以视觉起点冒充实际扣费时间。

300/500/100ms是本版本预先固定的开发诊断标准，不是实测承诺，不能看结果后挑选。time_uncertainty_ms不自动扩大容差；记录源帧小数不表示毫秒级物理精度。
ambiguous只表示部署性质/阵营不确定。仅时间不确定不删事件，按每项可评价性单列覆盖率；缺失cue或区间跨135/185边界须单列时间/边界未解，不能算确定FP/FN。
当前单侧录像没有独立对手扣费GT，因此本轮不得报告Elixir Commit Timing Accuracy。本轮不执行任何匹配、准确率计算或引擎修改。

本协议由本轮准备阶段制定，尚未看任何独立 GT 与预测匹配结果。
时间容差等是本轮明确采用的开发诊断规则，不宣称已经通过准确率实验验证。
不实施匹配代码、不输出 Precision/Recall；冻结规则与实现评价是两件事。

## A. 盲标、锁定与版本

阶段 A 只能看无预测原视频、PTS索引、无框原画面概览、人工草稿。
不得根据候选列表决定何处标注。若曾看过预测，需要记录标注者接触情况；尽可能第二人盲复核。
当前段是已用于 Pilot/诊断的开发片段，不是独立 Held-out。后续在此调参必须标开发结果；正式验证需要另一段未参与调参的视频。

人工完成：完整观察135–185秒两遍；检查每条起点和阵营；运行只读校验；解决 errors；对 warnings 写复核理由。
`gt_complete=false` 是工具故意保留的结果：软件不能证明你看完了全部部署。
在 review_notes.md 签署姓名/日期、覆盖范围、是否独立、未解决歧义、是否完整看完、卡表批准人。
复制工作稿为 ground_truth_locked_v1.csv，保留草稿和书签，不覆盖既有标注。
对以下文件用 PowerShell `Get-FileHash -Algorithm SHA256 -LiteralPath '完整路径'` 保存到 lock_manifest_v1.txt：
锁定GT、review_notes、canonical_cards.csv、本协议、source_timestamps.csv、原视频、已有 clip_frame_time_mapping.csv。
workflow_manifest.json是历史准备包hash；本次修订后须对当前schema、协议、validator建立新版本hash清单，不用旧hash声称新版一致。空表只有经人工明确证明无事件才可能锁定，不是默认零事件。

阶段 B 入口条件：人工明确提交锁定声明、文件及 hash。匹配前检查 hash，一旦变动暂停并建立新版本。
明确错误可在看预测后建立 corrected_v2，但必须同时保留 independent_v1，并报告改动理由与受污染状态；不能回写 v1。
规则若改变，另建 protocol_v2 与 Evaluation Run，保留 v1 结果，不按更高分挑协议。

## B. 评价对象和时间

GT主目标：可见的 OPPONENT CARD_DEPLOYMENT，ambiguous=false，原 PTS 在[135,185)。
UNKNOWN身份但确定部署/阵营的GT保留；时间可评价性按v2分类报告，不因仅时间不确定而标事件ambiguous。
SELF 行不进入对手 GT；来源未知/UNRESOLVED/ambiguous 行单列，不悄悄删除。
卡牌部署包括有明确部署证据的部队、建筑、法术，不受八张测试卡约束；衍生单位不算新卡牌部署。

预测输入是原始终止 FINALIZED，每个 candidate_id 只读一个终止记录。
时间使用 first_seen_video_time_s（与原始源 PTS 对齐），不是 finalized_time，不用日志 wall time或片段相对时间。
报告运行版本、配置hash、时间字段和完整候选输入hash。不重新调阈值或重跑后替换现场历史。
目前所有预测阵营UNVERIFIED、卡牌UNKNOWN；原始FINALIZED不等于自动有效事件。

以下一对一事件关联仅针对deployment cue，固定容差≤0.300秒（闭区间），不适用于Recognition或Elixir Commit，也不代表300ms同步目标已达成。
使用整数微秒，十进制秒 ROUND_HALF_UP 到微秒；不靠二进制float决定边界。
不得看结果后把容差扩大。可报告匹配对起点误差分布，但不将新容差的更优结果替代v1。

边界：标完整[135,185)，不删难场景。预测纳入此范围，并额外读取[134.7,135)与[185,185.3)作边界匹配上下文。
这些范围外预测可以匹配范围内GT，但不进入范围内预测分母；这类跨界匹配单列。
距标注边界≤0.300秒的未匹配GT/预测标为BOUNDARY_UNRESOLVED，不直接下漏检/误检结论。
主体指标只用无边界歧义部分，并同时报告全范围原始计数、边界排除数量和原因。

## C. 一对一匹配（先检测，后身份）

在GT锁定后才构建二分图；合格边只由时间差≤300000微秒决定，不使用card_id、费用或预测置信度挑边。
同一预测最多匹配一个GT，一个GT最多匹配一个预测。
先最大化匹配数量，再最小化绝对时间差总和；完全同分按排序后的(event_id,candidate_id)配对序列字典序打破平局。
相同PTS多个真实部署保持独立ID；不按卡名冷却合并。不采用依赖文件原行顺序的贪心。
保留全部候选边和最终分配，供重现冲突。检测匹配完成后才比较卡牌身份。

匹配对象分开执行：

1. Raw FINALIZED：全部原始候选，用来回答其对对手部署的诊断相关性。
2. Auto Effective：仅有可审计历史自动接受决定的预测。当前Pilot未运行此层，必须 N/A，不能把FINALIZED伪装成Auto Accepted。
3. Human Corrected：若未来存在，单独输入版本；不能把独立GT直接拿来当系统人工修正输入再声称端到端性能。

Raw 当前没有阵营判别，因此结果标题必须是“未区分阵营的原始候选 vs 对手部署 GT（Pilot）”，不是已具备对手识别能力的正式准确率。
若未来提供OPPONENT/SELF/UNKNOWN预测阵营，只用被系统声称OPPONENT的集合评价对手自动有效Precision，并单报UNKNOWN覆盖率；版本不可混合。

## D. 未匹配预测 / GT 与歧义

先匹配明确GT。剩余预测若靠近任何 ambiguous/UNKNOWN-team/UNRESOLVED GT（≤300ms），标AMBIGUOUS_UNRESOLVED，报告数量，不强行算FP或重复。
其余未匹配预测若在某个已经匹配的明确GT的300ms内，则为重复候选；若有多个GT可归属，按时间差、event_id决定，保存归属。
这是预先固定的时间定义；额外晚到的实体重检测可能超出窗口，暂归未匹配预测，不能假称已量出全体实体重复率。
再对明确SELF部署作一对一时间匹配仅用于分类，标SELF_DEPLOYMENT_FP；不把本方事件当对手TP。
其余范围内非边界预测为UNMATCHED_FP，人工可追加塔动画/已有单位移动/环境/衍生/无法判断的证据标签。
不能按半场坐标或模型身份自动生成这些人工根因标签，也不能回写GT。
未匹配且非边界明确对手GT为FN；未匹配 ambiguous GT 不计FN，列排除数量。
被排除预测、GT和时间窗口必须可见；当歧义影响一对一竞争时，报告该冲突组并将相关主体结果标provisional，附上下界，不给无条件单一分数。

## E. 指标口径（零分母一律N/A）

主体可评分预测集合 P：在[135,185)且非边界未解、非歧义未解的该层预测。
主体可评分GT集合 G：明确对手部署，非边界未解；清晰UNKNOWN身份保留。
跨界匹配必须单列，避免将范围外预测加入P；检测Recall可计其成功覆盖的范围内GT，Precision只计P内匹配成功预测。

- Detection Recall = 成功覆盖的G数 / |G|。
- Raw Diagnostic Precision = P内匹配到G的预测数 / |P|；所有未匹配含重复均留在分母。
- Auto Effective Precision：相同公式但P来自真实自动有效事件；当前 N/A。
- Duplicate Rate（时间窗定义）= P内重复候选数 / |P|；重复也属于Precision中的FP，不另减一次。
- Miss Rate = FN / |G|。
- False Discovery Fraction = (|P|-TP_P)/|P|；不要把它误称需要TN定义的False Positive Rate。没有非事件机会/TN定义时FPR=N/A。
- Conditional Card Recognition Accuracy = 检测匹配对中GT身份已批准且已知、且P内预测卡牌正确的数 / 这些已知GT身份匹配对数。
- 预测UNKNOWN面对已知GT计身份错误；GT UNKNOWN排除身份分母但保留检测分母，报告数量和已知身份覆盖率；不能把UNKNOWN==UNKNOWN当识别正确。

另报总GT、OPPONENT/SELF/UNKNOWN、ambiguous数量、各类排除、匹配冲突、UNKNOWN预测数、未匹配分类和卡牌身份分母。
当前没有独立GT和自动接受事件，本轮所有真实准确率/召回率/重复率都不计算。
