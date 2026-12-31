#!/usr/bin/env python3
"""解析粤普音差高频字表 → 结构化素材池 material_pool.json"""
import json, re, sys

SRC = "/Users/xiong/Documents/GitHub/notes/References/Language Learning/粤语学习/粤普音差高频字表—练耳轮素材正身.md"
OUT = "/Users/xiong/Documents/GitHub/evolve-lab/listening/material_pool.json"

text = open(SRC, encoding="utf-8").read()

# 家族难度先验：判官换血前用字表+音系学常识定级（1易-3难，普→粤听辨视角）
FAMILY_META = {
    "A": {"name": "撮口üan拆家", "mechanism": "普分 wan/yuan，粤全 jyun", "difficulty": 2},
    "B": {"name": "禅母分流", "mechanism": "普卷舌ch，粤齿音s", "difficulty": 2},
    "C": {"name": "-m尾存古", "mechanism": "普全归-n", "difficulty": 1},   # -m/-n 普人可学
    "D": {"name": "入声-p/-t/-k", "mechanism": "普零入声", "difficulty": 3},  # 普无入声，最难
    "E": {"name": "-ing/-eng文白两读", "mechanism": "同字双读", "difficulty": 2},
    "F": {"name": "声调对立", "mechanism": "普同音粤异调", "difficulty": 3},  # 纯调听辨最难
    "G": {"name": "疑母ng存古", "mechanism": "普脱落", "difficulty": 1},
    "H": {"name": "真撮口ü", "mechanism": "syu/jyu类", "difficulty": 2},
}

lines = text.split("\n")
pool = {"families": {}, "pairs": [], "chars": []}
cur_family = None
pair_id = 0

for ln in lines:
    m = re.match(r"^##\s+家族([A-H])\s", ln)
    if m:
        cur_family = m.group(1)
        pool["families"][cur_family] = dict(FAMILY_META[cur_family])
        pool["families"][cur_family]["pairs"] = []
        continue
    if not ln.startswith("|") or cur_family is None:
        continue
    cells = [c.strip() for c in ln.strip().strip("|").split("|")]
    if len(cells) < 4 or cells[0] in ("字词", "---") or set(cells[0]) <= set("-"):
        continue
    word, pty, jy, drill = cells[0], cells[1], cells[2], cells[3]
    # 主条目（字词本身）
    main_jy = jy.split("(")[0].split("/")[0].strip()
    pool["chars"].append({"family": cur_family, "word": word, "mandarin": pty,
                          "jyutping": jy, "drill": drill})
    # 对立对解析：'X jyX / Y jyY' 或 '文白同字双读'
    m2 = re.match(r"^(.+?)\s+([a-z]+[0-9]+)\s*/\s*(.+?)\s+([a-z]+[0-9]+)$", drill)
    if m2:
        pair_id += 1
        p = {
            "id": f"P{pair_id:02d}", "family": cur_family,
            "target": {"word": m2.group(1), "jyutping": m2.group(2)},
            "distractor": {"word": m2.group(3), "jyutping": m2.group(4)},
            "tested": True,   # 表内有显式练耳对立 → 高优先素材
        }
        pool["families"][cur_family]["pairs"].append(p["id"])
        pool["pairs"].append(p)
    elif drill.strip() == "—":
        pass  # 无显式对立，字仍可进干扰项池
    else:
        # 特殊标注（同音/文白双读/四连调阶梯）→ 一条隐式对，不做 [，;；] 拆分（避免同字出多条）
        pair_id += 1
        p = {
            "id": f"P{pair_id:02d}", "family": cur_family,
            "target": {"word": word, "jyutping": main_jy},
            "distractor": None,  # 隐式对：组卷时按同族近音生成
            "tested": True, "note": " ".join(spec.strip() for spec in re.split(r"[，;；]", drill) if spec.strip()),
        }
        pool["families"][cur_family]["pairs"].append(p["id"])
        pool["pairs"].append(p)

# 卷内/池内去重：同家族同 target word 只留一条隐式对
seen = set(); dedup = []
for p in pool["pairs"]:
    key = (p["family"], p["target"]["word"])
    if p["distractor"] is None and key in seen:
        continue
    seen.add(key); dedup.append(p)
pool["pairs"] = dedup

json.dump(pool, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
tested = [p for p in pool["pairs"] if p["tested"]]
with_pair = [p for p in tested if p["distractor"]]
print(f"families={len(pool['families'])} chars={len(pool['chars'])} "
      f"pairs_total={len(pool['pairs'])} pairs_with_distractor={len(with_pair)}")
for f, meta in pool["families"].items():
    print(f"  {f} {meta['name']}: pairs={len(meta['pairs'])} diff={meta['difficulty']}")
