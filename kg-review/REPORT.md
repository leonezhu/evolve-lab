# KG 链接审查器 judge prompt 进化实验报告

日期：2026-12-31 · 模型：glm-4.6（coding 端点，thinking 开启）· 并发 8 · 总调用 1101 次（预算 ≤1200）

## 1. 机制

- 数据源 `notes/knowledge-graph/link-actions.json` 528 条 GLM 标注，过滤到二分类 520 条（complement 339 / duplicate 181；blocked 5、unrelated 3 已剔除并如实说明）。
- 分层抽样 130 条保持类别比例（train 80：dup 28/comp 52；test 50：dup 17/comp 33），seed=42。
- 防泄漏：judge 只见 3 个字段——笔记 A 路径、笔记 B 路径、共享实体数。标注的 `reason`/`action` 绝不进 prompt（它们是结论衍生物）。路径标题本身含主题语义，属合法输入。
- 进化：每代 4 个 prompt 变体在 train 上评测，精英保留。变异算子依次为：
  - Gen1：①判据细则 ②反例 few-shot ③输出格式强化 ④字段权重提示
  - Gen2（精英=Gen1 v1/v2 0.6625）：①反误报规则 ②判据+严格输出重组 ③保守 tie-break ④两步推理
  - Gen3（精英=g2b 0.6875）：①反例 few-shot（只用 train 错误对）②叙事替代性判法 ③反标题相似度 ④CoT 引导
- 解析失败按题计错（重试 1 次）。缓存 key 用确定性 md5（早期误用 Python hash()，跨进程随机，已修）。

## 2. 真实数字

| 阶段 | 集合 | 准确率 | 解析错 | duplicate recall | 备注 |
|---|---|---|---|---|---|
| 基线 | test(50) | **0.64** | 7 | 0.438 | 直白 prompt |
| 基线 | train(80) | 0.70 | 6 | 0.500 | 对照 |
| Gen1 最佳 v1/v2 | train | 0.6625 | 16/12 | 0.818/0.826 | 其余 0.65 / 0.5875 |
| Gen2 最佳 g2b | train | 0.6875 | 7 | 0.692 | 保守变体 recall 崩到 0 |
| Gen3 最佳 **g3b** | train | **0.75** | 6 | 0.692 | 叙事替代性判法 |
| **最终 g3b** | **test(50)** | **0.82** | 3 | 0.75 | 41/50 |

**提升：test 0.64 → 0.82（+18pp）；同集合 train 0.70 → 0.75。终测 9 错 = 3 解析 + 6 判定。**

## 3. 最优 prompt（g3b 全文）

```
你是知识库笔记审查器。判断两篇笔记是duplicate还是complement。
判法：用一句话概括A的主论点，再用一句话概括B的主论点。若两句话本质在说同一件事（同一对象+同一层因果/机制，措辞角度可以不同）→ duplicate；若两句话是并列的两个独立论点 → complement。
输出要求：直接输出单个JSON对象 {"verdict":"duplicate"}，以{开头}结尾，禁止解释、禁止代码块。
```

user 侧：`笔记A路径: {a}\n笔记B路径: {b}\n共享实体数: {shared}\n\n请输出JSON判定。`

## 4. 终测错误案例（9 条摘录）

1. 「阿兹特克帝国的崩溃」vs「阿兹特克帝国的贡赋体系崩溃」→ 判 complement（标 duplicate）：同一事件不同因果层。
2. 「外企工作英语实战手册」vs「职场英语」→ 判 duplicate（标 complement）：宽泛标题撞车。
3. 「大英帝国的金本位霸权」vs「金本位制度」→ 判 complement（标 duplicate）：跨目录（Business vs 社会学）抑制了判重。
4. 「伊斯兰黄金时代的知识传播」vs「阿拉伯文明的黄金时代」→ 判 complement（标 duplicate）。
5. 「郑和下西洋为何中断」vs「郑和下西洋的财政逻辑」→ 解析失败（标 duplicate，gen 全程老冤案）。
6. 「伯罗奔尼撒的雅典海军霸权」vs「希波战争：自由与帝国悖论」→ 解析失败。
7. 「治理」vs「产权理论」→ 判 duplicate（标 complement）：超短标题被「同一对象」带偏。
8. 「尾延迟—p99与扇出」vs「超时预算—层级与传递」→ 解析失败。
9. 「汉尼拔战略决策的博弈分析」vs「汉尼拔的战略赌注与罗马的制度韧性」→ 判 complement（标 duplicate）：跨目录抑制判重。

规律：跨目录（a/b 不同分类）会抑制判重、超短宽泛标题会诱发误判重——两条都是可继续修的病灶。

## 5. 诚实局限

1. **标注非纯人审**：520 条是 GLM 事后写的 verdict，标注本身有噪声——同构 pair 标签不一致（如「宋朝商业革命与制度约束 vs 制度困境」=complement，而「1929大萧条传导机制 vs 制度根源」=duplicate），上限被标注一致性压住。
2. **路径语义泄漏**：judge 见到的路径标题含主题词，进化出的「叙事替代性」判法本质上在利用标题语义；路径若被改写，效果未知。
3. **同分布**：train/test 同池分层抽样，0.82 是高估风险下的期望值，非同分布泛化。
4. **小样本**：test 仅 50 条，±1 条 = ±2pp，0.64→0.82 置信区间宽。
5. **调用统计**：早期并发写竞态导致 calls 计数偏低（43 vs 实际≈57），后续已加锁；1101 为下限。

## 文件清单

- evolve.py（判题/缓存/评测框架）、splits.json（切分）、cache.json（全量响应缓存）、usage 计数
- gen1_prompts.json / gen2_prompts.json / gen3_prompts.json + 各 *_eval.json（指标+错误）
- baseline_eval.json（test 0.64）、baseline_train_eval.json、final_eval.json（test 0.82）、final_errors.json
- REPORT.md（本文件）
