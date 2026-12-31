#!/usr/bin/env python3
"""续跑：从已有 gen 精英补全后续代。"""
import json, random
from engine import (crossover, mutate, build_quiz, judge_quiz,
                   score_generation, GENE_SPEC)

DIR = "/Users/xiong/Documents/GitHub/evolve-lab/listening"
BASE_RNG_SEED = 20260613

def run_generation(gen_no, parent_elites, rng, variants_override=None):
    n = 6
    seeds = [BASE_RNG_SEED + gen_no * 100 + i for i in range(n)]
    if variants_override is None:
        elites = parent_elites
        variants = []
        for i in range(n):
            if i < 2:
                variants.append(json.loads(json.dumps(elites[i])))
            else:
                child = crossover(elites[0], elites[1], random.Random(seeds[i] + i))
                child = mutate(child, random.Random(seeds[i] + i + 1), rate=0.6)
                variants.append(child)
    else:
        variants = variants_override
    quizzes, judges = [], []
    pair_history = {}
    import time
    for i, (genes, seed) in enumerate(zip(variants, seeds)):
        qz = build_quiz(genes, seed=seed, pair_history=pair_history)
        for pid in qz["pair_ids"]:
            pair_history[pid] = gen_no * 100 + i
        quizzes.append(qz)
        jd = judge_quiz(qz)
        judges.append(jd)
        time.sleep(3)
        with open(f"{DIR}/evolution_history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"gen": gen_no, "variant": i, "seed": seed,
                                "genes": genes, "judge_ok": jd["ok"],
                                "error_rate": jd.get("error_rate")}, ensure_ascii=False) + "\n")
        print(f"  gen{gen_no} v{i} seed={seed} ok={jd['ok']} err={jd.get('error_rate')}", flush=True)
    gen = score_generation(quizzes, judges)
    gen["genes"] = variants
    json.dump(gen, open(f"{DIR}/gen_{gen_no}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return gen

def elites_of(g):
    ranked = sorted(g["per_quiz"], key=lambda p: -p["score"]["total"])
    return [r["genes"] for r in ranked[:2]]

def main():
    history = []
    g1 = json.load(open(f"{DIR}/gen_1.json", encoding="utf-8"))
    history.append(g1)
    e1 = elites_of(g1)
    print("gen1 elites:", json.dumps(e1, ensure_ascii=False), flush=True)
    rng = random.Random(BASE_RNG_SEED)
    g2 = run_generation(2, e1, rng)
    history.append(g2)
    print("gen2 avg:", g2["gen_avg"], flush=True)
    e2 = elites_of(g2)
    g3 = run_generation(3, e2, rng)
    history.append(g3)
    print("gen3 avg:", g3["gen_avg"], flush=True)
    # 全历史最优
    best = max((p for g in history for p in g["per_quiz"]), key=lambda p: p["score"]["total"])
    best_loc = next(gi for gi, g in enumerate(history, 1) if any(p["genes"] == best["genes"] for p in g["per_quiz"]))
    summary = {"curve": {"gens": [g["gen_avg"] for g in history],
                         "best": {"score": best["score"]["total"], "genes": best["genes"],
                                  "gen": best_loc, "seed": best["seed"], "error_rate": best["error_rate"]}},
               "best_genes": best["genes"]}
    json.dump(summary, open(f"{DIR}/evolution_summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\nCURVE:", json.dumps(summary["curve"], ensure_ascii=False))
    print("BEST genes:", json.dumps(best["genes"], ensure_ascii=False))

if __name__ == "__main__":
    main()
