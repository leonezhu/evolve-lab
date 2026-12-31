#!/usr/bin/env python3
"""3代×6变体进化主循环，逐卷存档防超时。"""
import json, random, sys
from engine import (random_genes, mutate, crossover, build_quiz, judge_quiz,
                    score_quiz, score_generation, objective_metrics, GENE_SPEC)

DIR = "/Users/xiong/Documents/GitHub/evolve-lab/listening"
HIST = f"{DIR}/evolution_history.jsonl"
BASE_RNG_SEED = 20260613

def run_generation(gen_no, parent_genes, rng, api_calls_so_far):
    n = 6
    seeds = [BASE_RNG_SEED + gen_no * 100 + i for i in range(n)]
    # 构造本代6个变体的基因：gen1=6多样种子；后续=2精英+4子代
    if gen_no == 1:
        variants = [random_genes(random.Random(s)) for s in seeds]
    else:
        elites = parent_genes  # 已排序 top-2
        pool = list(elites)
        while len(pool) < 4:
            pool.append(mutate(random.choice(elites), random.Random(rng.random())))
        variants = []
        rng2 = random.Random(seeds[0])
        for i in range(n):
            if i < 2:
                variants.append(json.loads(json.dumps(elites[i])))
            else:
                a, b = elites[0], elites[1]
                child = crossover(a, b, random.Random(seeds[i] + i))
                child = mutate(child, random.Random(seeds[i] + i + 1), rate=0.6)
                variants.append(child)
    # 组卷 + 判官（代内维护 pair_history 模拟间隔复习）
    quizzes, judges = [], []
    pair_history = {}
    for i, (genes, seed) in enumerate(zip(variants, seeds)):
        qz = build_quiz(genes, seed=seed, pair_history=pair_history)
        for pid in qz["pair_ids"]:
            pair_history[pid] = gen_no * 100 + i
        quizzes.append(qz)
        jd = judge_quiz(qz)
        judges.append(jd)
        import time
        time.sleep(3)  # 卷间限速，降低 1302 概率
        # 逐卷存档
        with open(HIST, "a", encoding="utf-8") as f:
            f.write(json.dumps({"gen": gen_no, "variant": i, "seed": seed,
                                "genes": genes, "judge_ok": jd["ok"],
                                "error_rate": jd["error_rate"]}, ensure_ascii=False) + "\n")
        print(f"  gen{gen_no} v{i} seed={seed} ok={jd['ok']} err={jd.get('error_rate')} "
              f"(API累计 {api_calls_so_far + i + 1})", flush=True)
    gen = score_generation(quizzes, judges)
    gen["genes"] = [v for v in variants]
    gen["quiz_len_used"] = [len(qz["questions"]) for qz in quizzes]
    with open(f"{DIR}/gen_{gen_no}.json", "w", encoding="utf-8") as f:
        json.dump(gen, f, ensure_ascii=False, indent=1)
    return gen

def main():
    import collections
    rng = random.Random(BASE_RNG_SEED)
    api_budget = 150
    history = []
    elites = None
    for gen_no in range(1, 4):
        print(f"=== GEN {gen_no} ===", flush=True)
        gen = run_generation(gen_no, elites, rng, len(open(DIR+"/glm_api_log.jsonl").readlines()) if False else 0)
        history.append(gen)
        print(f"  GEN{gen_no} avg={gen['gen_avg']} obj={gen['objective']}", flush=True)
        ranked = sorted(gen["per_quiz"], key=lambda p: -p["score"]["total"])
        elites = [r["genes"] for r in ranked[:2]]
    # 最优基因 = 全历史最高分卷的基因
    best = max((p for g in history for p in g["per_quiz"]), key=lambda p: p["score"]["total"])
    best_genes = best["genes"]
    best_loc = next(gi for gi, g in enumerate(history, 1)
                    if any(p["genes"] == best_genes for p in g["per_quiz"]))
    # 分数曲线
    curve = {"gens": [g["gen_avg"] for g in history],
             "best": {"score": best["score"]["total"], "genes": best_genes,
                      "gen": best_loc, "seed": best["seed"], "error_rate": best["error_rate"]}}
    json.dump({"curve": curve, "best_genes": best_genes},
              open(f"{DIR}/evolution_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n=== CURVE ===", json.dumps(curve, ensure_ascii=False))
    print("best genes:", json.dumps(best_genes, ensure_ascii=False))

if __name__ == "__main__":
    main()
