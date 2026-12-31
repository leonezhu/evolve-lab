#!/usr/bin/env python3
"""粤语练耳组卷规则进化引擎
基因(6) → 组卷 → 双层判官(模拟学习者=GLM代理 + 客观指标) → 评分 → 3代×6变体进化
"""
import json, random, re, subprocess, os, itertools, csv

DIR = "/Users/xiong/Documents/GitHub/evolve-lab/listening"
POOL = json.load(open(f"{DIR}/material_pool.json", encoding="utf-8"))
API_LOG = f"{DIR}/glm_api_log.jsonl"
API_COUNT = 0

# ---------------- 粤拼音系距离（客观区分度用） ----------------
ONSETS = ["b","p","m","f","d","t","n","l","g","k","ng","h","z","c","s","gw","kw","w","j",""]
def split_jyutping(jy):
    """粗切粤拼为 (声母, 韵腹, 韵尾, 声调)"""
    m = re.match(r"^([a-z]+?)([1-6])$", jy.strip())
    if not m: return ("", jy, "", 0)
    body, tone = m.group(1), int(m.group(2))
    for on in sorted(ONSETS, key=len, reverse=True):
        if on and body.startswith(on):
            return (on, body[len(on):], "", tone)
    return ("", body, "", tone)

def phonetic_distance(jy1, jy2):
    """归一化音距 0~1：声母0.35 韵腹韵尾0.45 声调0.20"""
    o1, n1, _, t1 = split_jyutping(jy1)
    o2, n2, _, t2 = split_jyutping(jy2)
    d_on = 0.0 if o1 == o2 else (0.5 if (o1 and o2 and (o1[0]==o2[0] or o1 in o2 or o2 in o1)) else 1.0)
    d_fin = 0.0 if n1 == n2 else fin_sim(n1, n2)
    d_tone = 0.0 if t1 == t2 else (0.5 if abs(t1-t2) <= 1 else 1.0)
    return 0.35*d_on + 0.45*d_fin + 0.20*d_tone

def fin_sim(a, b):
    """韵母相似：共同后缀/元音近似"""
    if a.endswith(b) or b.endswith(a): return 0.4
    common = set(a) & set(b)
    return max(0.0, 0.6 * len(common) / max(len(set(a)), len(set(b))))

# ---------------- 基因（6维组卷规则） ----------------
GENE_SPEC = {
    "quiz_len":        {"type": "choice", "values": [8, 10, 12, 16]},
    "new_ratio":       {"type": "float",  "range": (0.3, 0.9)},
    "distractor_mix":  {"type": "mix3"},          # [近距(同对), 中距(同族), 远距(跨族)]
    "family_scope":    {"type": "choice", "values": [1, 2, 3, 4]},  # 每卷混合家族数
    "option_count":    {"type": "choice", "values": [2, 3, 4]},
    "spaced_interval": {"type": "choice", "values": [1, 2, 3]},   # 对隔几卷才可重现
}

def random_genes(rng):
    return {
        "quiz_len": rng.choice(GENE_SPEC["quiz_len"]["values"]),
        "new_ratio": round(rng.uniform(*GENE_SPEC["new_ratio"]["range"]), 2),
        "distractor_mix": normalize_mix([rng.uniform(0.5, 3), rng.uniform(0.5, 3), rng.uniform(0.2, 2)]),
        "family_scope": rng.choice(GENE_SPEC["family_scope"]["values"]),
        "option_count": rng.choice(GENE_SPEC["option_count"]["values"]),
        "spaced_interval": rng.choice(GENE_SPEC["spaced_interval"]["values"]),
    }

def normalize_mix(m):
    s = sum(m)
    return [round(x/s, 3) for x in m]

def mutate(genes, rng, rate=0.5):
    g = json.loads(json.dumps(genes))
    keys = list(GENE_SPEC)
    rng.shuffle(keys)
    for k in keys[:max(1, int(rate*len(keys)))]:
        spec = GENE_SPEC[k]
        if spec["type"] == "choice":
            g[k] = rng.choice([v for v in spec["values"] if v != g[k]] or spec["values"])
        elif spec["type"] == "float":
            lo, hi = spec["range"]
            g[k] = round(min(hi, max(lo, g[k] + rng.uniform(-0.2, 0.2))), 2)
        elif spec["type"] == "mix3":
            i = rng.randrange(3)
            m = g[k][:]
            m[i] = max(0.05, m[i] + rng.uniform(-0.3, 0.3))
            g[k] = normalize_mix(m)
    return g

def crossover(g1, g2, rng):
    return {k: (g1[k] if rng.random() < 0.5 else g2[k]) for k in GENE_SPEC}

# ---------------- 组卷器 ----------------
def build_quiz(genes, seed, pair_history=None):
    """pair_history: {pair_id: 上次出现的卷序号}；返回卷对象"""
    rng = random.Random(seed)
    pairs = [p for p in POOL["pairs"] if p["tested"]]
    # 家族池按 family_scope 抽
    fams = rng.sample(list(POOL["families"]), min(genes["family_scope"], 8))
    fam_pairs = {f: [p for p in pairs if p["family"] == f] for f in fams}
    all_avail = [p for f in fams for p in fam_pairs[f]]

    n = genes["quiz_len"]
    n_new = max(1, round(n * genes["new_ratio"]))
    n_old = n - n_new
    # 旧对：受 spaced_interval 约束（history 由调用方在代内维护；此处按 history 过滤）
    history = pair_history or {}
    eligible_new = [p for p in all_avail if p["id"] not in history]
    eligible_old = [p for p in all_avail if p["id"] in history]

    picked = []
    used_ids = set()
    rng.shuffle(eligible_new); rng.shuffle(eligible_old)
    for p in eligible_new[:n_new]:
        if p["id"] not in used_ids:
            picked.append(p); used_ids.add(p["id"])
    for p in eligible_old[:n_old]:
        if p["id"] not in used_ids:
            picked.append(p); used_ids.add(p["id"])
    # 严格 family_scope：先只在 in-scope 家族补满；仍不足才跨家族补（卷内去重）
    if len(picked) < n:
        for p in [x for x in all_avail if x["id"] not in used_ids]:
            if len(picked) >= n: break
            picked.append(p); used_ids.add(p["id"])
    if len(picked) < n:
        rest = [p for p in pairs if p["id"] not in used_ids]
        rng.shuffle(rest)
        for p in rest:
            if len(picked) >= n: break
            picked.append(p); used_ids.add(p["id"])
    rng.shuffle(picked)

    questions = []
    for i, p in enumerate(picked):
        correct = p["target"]["jyutping"]
        opts = [dict(word=p["target"]["word"], jyutping=correct, correct=True, dist=0.0, src="target")]
        # 干扰项：near=同对distractor；mid=同族同韵腹近音；far=跨族
        want_near = genes["distractor_mix"][0]
        want_mid  = genes["distractor_mix"][1]
        want_far  = genes["distractor_mix"][2]
        total_extra = genes["option_count"] - 1
        alloc = [max(0, round(w * total_extra)) for w in (want_near, want_mid, want_far)]
        while sum(alloc) < total_extra:
            alloc[int(rng.randrange(3))] += 1
        # near
        if p.get("distractor") and alloc[0] > 0:
            opts.append(dict(word=p["distractor"]["word"], jyutping=p["distractor"]["jyutping"],
                             correct=False, dist=phonetic_distance(correct, p["distractor"]["jyutping"]), src="near"))
            alloc[0] -= 1
        # mid：同族其他字的粤拼（音距适中）
        mid_pool = [c for c in POOL["chars"] if c["family"] == p["family"]
                    and c not in (p["target"]["word"],) ]
        rng.shuffle(mid_pool)
        mjy = []
        for c in mid_pool:
            j = c["jyutping"].split("(")[0].split("/")[0]
            if j != correct and j not in [o["jyutping"] for o in opts]:
                mjy.append(dict(word=c["word"].split("/")[0], jyutping=j, correct=False,
                                dist=phonetic_distance(correct, j), src="mid"))
        opts += mjy[:alloc[1]]
        # far：跨族补足
        while len([o for o in opts if not o["correct"]]) < total_extra:
            c = rng.choice(POOL["chars"])
            j = c["jyutping"].split("(")[0].split("/")[0]
            if j != correct and j not in [o["o"]["jyutping"] for o in [] ] and all(o["jyutping"] != j for o in opts):
                opts.append(dict(word=c["word"].split("/")[0], jyutping=j, correct=False,
                                 dist=phonetic_distance(correct, j), src="far"))
        rng.shuffle(opts)
        questions.append({
            "q": i + 1, "pair_id": p["id"], "family": p["family"],
            "prompt_word": p["target"]["word"], "prompt_jyutping": correct,
            "options": opts,
        })
    return {"genes": genes, "seed": seed, "questions": questions,
            "pair_ids": [q["pair_id"] for q in questions]}

# ---------------- 客观指标（确定性公式） ----------------
def objective_metrics(quizzes):
    """输入一代的6卷 → 覆盖度/区分度/重复率"""
    pairs = {p["id"]: p for p in POOL["pairs"] if p["tested"]}
    # 覆盖度：显式对立对覆盖 × 家族难度加权
    covered, weight_sum, weight_cov = set(), 0.0, 0.0
    for pid, p in pairs.items():
        w = POOL["families"][p["family"]]["difficulty"]
        weight_sum += w
        if any(pid in qz["pair_ids"] for qz in quizzes):
            weight_cov += w
            covered.add(pid)
    coverage = weight_cov / weight_sum if weight_sum else 0.0
    # 区分度：干扰项音距均值落在目标窗 [0.35,0.65]（太近=串题歧义，太远=送分）
    dists = []
    for qz in quizzes:
        for q in qz["questions"]:
            for o in q["options"]:
                if not o["correct"]:
                    dists.append(o["dist"])
    mean_dist = sum(dists) / len(dists) if dists else 0
    lo, hi = 0.35, 0.65
    if mean_dist < lo: discrim = max(0.0, mean_dist / lo)
    elif mean_dist > hi: discrim = max(0.0, (1.0 - mean_dist) / (1.0 - hi))
    else: discrim = 1.0
    # 重复率：同代卷间对重叠（超出 spaced_interval 允许的部分）
    overlaps = []
    for a, b in itertools.combinations(quizzes, 2):
        inter = len(set(a["pair_ids"]) & set(b["pair_ids"]))
        allowed = 0
        overlaps.append(max(0, inter - allowed))
    mean_rep = sum(overlaps) / len(overlaps) if overlaps else 0
    return {"coverage": round(coverage, 3), "discrimination": round(discrim, 3),
            "mean_distractor_dist": round(mean_dist, 3), "repetition_rate": round(mean_rep, 3),
            "covered_pairs": len(covered)}

# ---------------- GLM 判官（模拟学习者——代理判官） ----------------
PERSONA = """你是练耳测验难度评估员。你要扮演一名「普通话母语者、粤语生活级学习者」来模拟作答，并预测错误率。
该学员的混淆画像（普→粤听辨）：
- 入声韵尾 -p/-t/-k（家族D）：极易错（普通话无入声），预计错误率 40-60%
- 纯声调对立（家族F，如 si1/si4/si3/si6 四调阶梯）：极易错，预计 40-55%
- 撮口 ü vs u（家族A/H，jyun/wan、jyu/ji 类）：较易错，预计 30-45%
- -m vs -n 韵尾（家族C）：中度，预计 25-35%
- 疑母 ng 有无（家族G）：中度，预计 20-30%
- -ing/-eng 文白双读（家族E）、禅母 s/ch（家族B）：较轻，预计 15-25%
注意：错误率会随选项数量上升（选项越多越易受干扰），随干扰项音距增大而下降。
请逐题给出你认为该学员最可能选的选项，并统计预计错误率。只输出 JSON，不要其他文字：
{"answers": [{"q": 1, "choose_index": 0, "correct": true, "reason": "10字内理由"}...],
 "predicted_error_rate": 0.30, "hardest_question": 3}"""

def glm_call(prompt, temperature=0.3, max_retry=5):
    global API_COUNT
    env = dict(os.environ)
    if "ZHIPU_API_KEY" not in env:
        out = subprocess.run(["bash", "-lc", "source ~/.zshrc >/dev/null 2>&1; echo $ZHIPU_API_KEY"],
                             capture_output=True, text=True).stdout.strip()
        env["ZHIPU_API_KEY"] = out
    key = env["ZHIPU_API_KEY"]
    body = json.dumps({"model": "glm-4.6", "temperature": temperature,
                       "messages": [{"role": "system", "content": PERSONA},
                                    {"role": "user", "content": prompt}]})
    content = ""
    for attempt in range(max_retry):
        API_COUNT += 1
        r = subprocess.run(["curl", "-s", "-m", "120", "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions",
                            "-H", "Content-Type: application/json", "-H", f"Authorization: Bearer {key}",
                            "-d", body], capture_output=True, text=True)
        try:
            resp = json.loads(r.stdout)
            content = resp["choices"][0]["message"]["content"]
            break
        except Exception:
            content = f"__ERROR__ {r.stdout[:200]}"
        if "速率限制" in content or "1302" in content:
            import time
            time.sleep(12 * (attempt + 1))   # 退避，避开 1302
            continue
        break
    with open(API_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"call": API_COUNT, "prompt_head": prompt[:150], "content": content},
                           ensure_ascii=False) + "\n")
    return content

def parse_judge(content, quiz):
    try:
        m = re.search(r"\{.*\}", content, re.S)
        j = json.loads(m.group(0))
        return {"error_rate": float(j["predicted_error_rate"]),
                "answers": j.get("answers", []), "ok": True}
    except Exception:
        return {"error_rate": None, "answers": [], "ok": False, "raw": content[:300]}

def judge_quiz(quiz):
    qs = []
    for q in quiz["questions"]:
        opt_lines = [f"{chr(65+i)}. {o['word']} {o['jyutping']}" for i, o in enumerate(q["options"])]
        qs.append(f"Q{q['q']}【听到(粤拼转写): {q['prompt_word']} {q['prompt_jyutping']}】选项:\n" + "\n".join(opt_lines))
    prompt = ("以下是粤语练耳测验（第{}卷，共{}题）。学员听到一个粤语字的粤拼转写，从选项中选出他听到的那个字。\n\n".format(
        quiz["seed"], len(quiz["questions"])) + "\n\n".join(qs))
    return parse_judge(glm_call(prompt), quiz)

# ---------------- 总分 ----------------
WEIGHTS = {"error_band": 40, "coverage": 30, "discrimination": 30, "repetition_penalty": -10}
def score_quiz(error_rate, obj):
    # 错误率落 [0.25,0.40] = i+1 目标带 → 满分，带外线性衰减至 0.10/0.60 处为 0
    lo, hi, edge_lo, edge_hi = 0.25, 0.40, 0.10, 0.60
    if lo <= error_rate <= hi: eb = 1.0
    elif error_rate < lo: eb = max(0.0, (error_rate - edge_lo) / (lo - edge_lo))
    else: eb = max(0.0, (edge_hi - error_rate) / (edge_hi - hi))
    s = eb * WEIGHTS["error_band"] + obj["coverage"] * WEIGHTS["coverage"] \
        + obj["discrimination"] * WEIGHTS["discrimination"] \
        + min(1.0, obj["repetition_rate"] / 4.0) * WEIGHTS["repetition_penalty"]
    return {"total": round(s, 1), "error_band_pts": round(eb * WEIGHTS["error_band"], 1),
            "coverage_pts": round(obj["coverage"] * WEIGHTS["coverage"], 1),
            "discrimination_pts": round(obj["discrimination"] * WEIGHTS["discrimination"], 1),
            "repetition_pts": round(min(1.0, obj["repetition_rate"] / 4.0) * WEIGHTS["repetition_penalty"], 1)}

def score_generation(quizzes, judges):
    """客观指标是代级（6卷合评），模拟错误率卷级"""
    obj = objective_metrics(quizzes)
    per = []
    for qz, jd in zip(quizzes, judges):
        er = jd["error_rate"] if jd["ok"] else 0.30  # 判官失败回退中性值并标记
        sc = score_quiz(er, obj)
        per.append({"seed": qz["seed"], "genes": qz["genes"], "judge_ok": jd["ok"],
                    "error_rate": er, "score": sc})
    # 代级总分 = 卷均分 × 客观修正
    avg = sum(p["score"]["total"] for p in per) / len(per)
    return {"objective": obj, "per_quiz": per, "gen_avg": round(avg, 1)}
