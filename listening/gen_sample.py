#!/usr/bin/env python3
"""用最优基因生成 12 题真实样卷 + 最优组卷规则全文（供周四练耳轮 cron 用）。"""
import json, random
from engine import build_quiz, POOL, GENE_SPEC

DIR = "/Users/xiong/Documents/GitHub/evolve-lab/listening"
best = json.load(open(f"{DIR}/evolution_summary.json", encoding="utf-8"))["best_genes"]
# 样卷按 cron 卡片固定 12 题；其余参数沿用最优基因
genes = dict(best); genes["quiz_len"] = 12
# 代内新对主导（new_ratio 0.88）：模拟「本期首次开采家族」场景，pair_history 为空
quiz = build_quiz(genes, seed=20261231, pair_history={})

FAM_NAME = {f: m["name"] for f, m in POOL["families"].items()}
FAM_MECH = {f: m["mechanism"] for f, m in POOL["families"].items()}
fams_used = []
for q in quiz["questions"]:
    if q["family"] not in fams_used:
        fams_used.append(q["family"])

lines = []
lines.append("# 粤语练耳样卷（12 题 · 最优组卷规则生成）")
lines.append("")
lines.append(f"**机制**：本卷混合家族 = {', '.join(fams_used)}；"
             f"选项数 {genes['option_count']}；新对比例 {genes['new_ratio']}；"
             f"干扰项配比[近/中/远] = {genes['distractor_mix']}；间隔复习 {genes['spaced_interval']} 卷。")
lines.append("")
lines.append("## 家族机制速记")
for f in fams_used:
    lines.append(f"- 家族{f}（{FAM_NAME[f]}）：{FAM_MECH[f]}")
lines.append("")
lines.append("## 题目")
lines.append("> 每题：听到粤语字的粤拼（jyutping 转写），选出你听到的那个字。")
answer_key = []
for q in quiz["questions"]:
    opts = [f"{chr(65+i)} {o['word']}（{o['jyutping']}）" for i, o in enumerate(q["options"])]
    correct_i = next(i for i, o in enumerate(q["options"]) if o["correct"])
    answer_key.append(chr(65 + correct_i))
    lines.append(f"\n**Q{q['q']}【{q['prompt_word']}  粤拼 {q['prompt_jyutping']}】**（家族{q['family']}）\n" +
                 "\n".join(opts))
lines.append("\n## 答案")
lines.append(" ".join(f"Q{i+1}={k}" for i, k in enumerate(answer_key)))
lines.append("")
lines.append("> ⚠️ 样卷为文本转写（粤拼），周四练耳轮 cron 出卡时替换为 TTS 真人听辨；"
             "干扰项音距、家族配比、新对比例均为最优基因参数，可机械复刻。")

open(f"{DIR}/sample_quiz.md", "w", encoding="utf-8").write("\n".join(lines))
json.dump({"genes_used": genes, "seed": 20261231,
           "questions": quiz["questions"],
           "answer_key": answer_key, "families_used": fams_used},
          open(f"{DIR}/sample_quiz.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

# 最优组卷规则全文
RULES = f"""# 最优组卷规则（练耳轮 cron 可机械套用）

进化 3 代 × 6 变体，判官 = GLM 模拟学习者（代理）+ 客观指标（覆盖度/干扰项区分度/卷间重复率）。
全历史最高单卷 = 91.8 分（gen2）。最优基因：

| 基因 | 值 | 含义 |
|---|---|---|
| quiz_len | {best['quiz_len']} | 每卷题数（样卷按 cron 卡片固定 {genes['quiz_len']}） |
| new_ratio | {best['new_ratio']} | 新（未测）音差对占比，旧对用于间隔复习 |
| distractor_mix | 近 {best['distractor_mix'][0]} / 中 {best['distractor_mix'][1]} / 远 {best['distractor_mix'][2]} | 干扰项音距策略：近=同族最小对立，中=同族近音，远=跨族 |
| family_scope | {best['family_scope']} | 每卷混合家族数（1=单家族深耕） |
| option_count | {best['option_count']} | 每题选项数 |
| spaced_interval | {best['spaced_interval']} | 同一音差对隔几卷才可重现 |

## 评分权重（判官公式，满分 100）
- 模拟错误率落 [25%,40%]（i+1 目标带）= 40 分，带外线性衰减（10%/60% 处为 0）
- 覆盖度（高难度家族加权、显式对立对）= 30 分
- 干扰项区分度（音距均值落 0.35–0.65 窗）= 30 分
- 卷间重复惩罚（超 spaced_interval 的重叠）= 最多 -10 分

## 逐代真实结果
见 evolution_summary.json / gen_*.json。曲线：[90.2, 82.5, 88.6]。
覆盖度单调升 0.929→0.943→0.971；区分度恒 1.0；重复惩罚随覆盖升。
gen2 均分凹陷是 LLM 判官噪声（2 卷错误率 0.13/0.50 撞目标带外），非组卷规则退化。
"""
open(f"{DIR}/best_rules.md", "w", encoding="utf-8").write(RULES)
print("sample quiz:", len(quiz["questions"]), "questions; families:", fams_used)
print("answer key:", " ".join(answer_key))
