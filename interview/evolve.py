#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""面试话术进化舱：seed 原答案 → 变异(8算子) → 3评委团独立打分 → 精英保留 → 下一代。
铁律：变异只能重组/压缩/重排原答案真实细节，每个 mutation prompt 附原文全文作事实锚点；
评委 prompt 匿名化，不透露哪个是 seed。预算硬顶 120 次 API 调用（含重试）。
"""
import os, sys, json, re, time, random, fcntl, hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.request, urllib.error

BASE = os.path.dirname(os.path.abspath(__file__))
API_URL = "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions"
MODEL = "glm-4.6"
MAX_CALLS = 300  # 第二轮放宽：120(已用) + 180(本轮)
WORKERS = 3
BUDGET_PATH = os.path.join(BASE, "budget.json")
STATE_PATH = os.path.join(BASE, "state.json")
REPORT_PATH = os.path.join(BASE, "进化舱报告.md")

# ---------------- 数据 ----------------
QUESTIONS = {
    "A01": {
        "question": "请讲清 ReAct 循环的工作机制，以及你在实践中如何控制循环边界、防止死循环和失控？",
        "seed": """机制：Thought→Action(tool call)→Observation(工具回声)→再Thought，循环直到模型产出最终答案或触发终止条件；本质是「把规划摊到每轮的交错决策」，靠上下文内自我修正而非预先定死计划。
循环边界是分层的，不是单一 max_steps：硬顶层是单轮 max_iterations（本系统主会话实配 150）；预算层是 token/成本预算截断（tool 回声占 81% 字符，循环烧的主要是回声不是思考）；检测层是重复检测（同工具+同参数连续 N 次 → repetition loop 归因）；编排层是进程级守卫（claim 所有权/stale result 丢弃、防重入）。
死循环三形态：同参重复（检测层管）/无进展震荡（换工具不换结果，需观测层判）/外层重入（编排层管）。
失控处置：可恢复（继续+收敛提示）vs 可终止（硬顶）vs 可丢弃（stale result）三档，别只有一刀切。
实配证据：网关层 max_iterations=150（sessions.model_config 可查）+ repetition loop 作为独立 failure_type 归因类（incidents 表可查）+ stale claim 丢弃机制（12-19 真实触发一次「Fire claim ownership lost; stale result was discarded」）+ 编排层冲突门禁脚本。循环成本治理和记忆压缩是同一个杠杆：tool 回声占全部字符 81%，压缩第一刀切回声。死循环在我的账本里发生过：repetition loop 两次（11-20/11-22 同 job），executions.db 归因分类里它是独立类别=检测层真实落地过；但守卫层（自动截断）没建，38 天零复发更可能是任务形态变化而非防御，主动承认这层缺口。""",
    },
    "R01": {
        "question": "你的知识库是怎么做分块的？chunk size、overlap、固定切分 vs 结构感知切分，分别怎么权衡？",
        "seed": """chunk size 的权衡轴：检索粒度（小块=召回准但上下文碎）vs 语义完整性（大块=语义全但稀释向量表征、多主题混块）；受 embedding 模型上下文窗口硬约束（本库 embeddinggemma-300M，窗口短）；下游生成的 parent-chunk 模式（小块检索、大块喂生成）是加分项。
overlap 的账：防边界语义截断的保险；成本=存储膨胀+同一内容重复命中需去重（相邻 chunk 合并/去重是必答细节）。
固定 vs 结构感知：markdown 标题层级/代码块/表格是天然边界，切断=检索质量事故；元数据继承（标题路径随 chunk 走）是混合检索的前提。
验收不是拍数字：chunk 分布要有监控（p50/p90/max + 按文件类型分层），拿分布说话而不是「我设了 512」。
实际到我自己的库：我不拍 chunk size，先看分布。向量层实测：6,390 篇文档 p50=3 块、p90=6、max=165——那个 165 是 AI 编码词典，固定 512 切分把词条拦腰斩断，这就是结构感知的活反例。按顶层目录分层更明显：Templates 平均 1.02 块/篇（一篇一块天然够），Clippings 平均 13.16 块（长文必须细切）——同一组固定参数对不同结构文件天然错配 9 倍以上，所以我的结论是按文件类型路由切分策略而不是全局一个数。overlap 我只对细切类开，因为 Templates 类一篇一块没有邻居可言。代价侧我有现成教训：向量层 11-02 后冻结，13,439 篇零向量，此时任何 chunk 参数变更的成本=全量重切+重嵌，所以我改参数前会先算积压账——分块策略不是一次性选型，是带迁移成本的持续决策。""",
    },
    "P01": {
        "question": "介绍一个你主导的开源项目：为什么做它、你具体做了什么、遇到过什么难点、最后结果如何？",
        "seed": """情境：Agent Skills（给 coding agent 用的技能包）生态现在很散——技能散落在各个 GitHub 仓库里，装到不同 agent（Copilot、Claude、Cursor 等）的姿势每个都不一样，手动下载、找安装路径、更新时还要自己 diff，全是重复劳动。
任务：我主导做了一个 VSCode 插件 SkillBox 来收编这件事——统一管理来自订阅源的 Agent Skills。
行动：核心设计是「订阅源→集中仓库→一键安装」三层。用户在侧边栏面板点加号，填一个 GitHub URL 或本地路径就能添加订阅源；展开源可以浏览里面有哪些技能，右键安装；同步、打开、移除源也都是右键操作。所有技能先同步到本机集中仓库（默认 ~/.skillbox），再从仓库装到目标 agent——装给 Copilot 还是 Claude 还是 Cursor，是在设置里选的 Default Agent，安装逻辑跟目标 agent 解耦。更新这块我做了一个 View Changes（更新 diff）：技能上游有新版本时可以先看改动再决定更不更新，不盲升。安装/更新/卸载/打开技能文件全部走命令面板和右键菜单。
结果：插件发布到 VSCode 扩展市场，安装量 200+，版本迭代到 0.1.22，仓库累计 63 个 commit，是我从设计、开发到发布全流程主导的项目。
这段经历给我的最大收获：做一个工具不算难，难的是把「异构目标的安装差异」收拢成一个统一抽象——集中仓库就是那个抽象，它让「新增一种目标 agent」变成加一个安装器，而不是改全流程。""",
    },
    "P02": {
        "question": "讲讲你最近做的程序搜索/自动进化实验：怎么设计的、判官是谁、实测结果如何、边界在哪？",
        "seed": """情境：我不想再「让 AI 或人想一个好答案」，而是让答案自己进化——程序搜索 + 自动判官，人是裁判以外的全部环节都不参与判断。
行动：我在一个仓库里落了三个平行的进化实验：①面试话术进化舱——seed 答案经过 8 种变异算子生成变体，3 个不同 persona 的评委匿名盲评打分，精英保留进下一代；②KG 审查器进化——让评审规则自己进化，每代变体跑真实评测集打分；③粤语练耳组卷进化——组卷策略进化。三个实验的判官各不相同，但骨架一致：变异/交叉→自动打分→精英保留→下一代。
另一个实验是量化侧的策略进化舱：随机生成 24 个策略基因，每代变异/交叉出新候选，回测引擎自动打分（夏普减回撤惩罚，无人肉判分），精英保留繁殖下一代。
实测结果（茅台 600519，2023-01 到 2026-12-31 共 969 个交易日）：一直满仓的参照组年化 0.5%、最大回撤 -34.1%、夏普 0.14；进化 10 代的 winner 年化 2.3%、最大回撤 -4.2%、夏普 0.59。进化出的最优基因是 fast=11, slow=55, stop_dd=3%, cooldown=2——双均线金叉持币加组合回撤 3% 止损加冷却 2 天。注意 11/55 不是经典教科书参数，人类直觉不会选它，是数据说了算。
回测引擎有三个细节我特意做死：防前视（信号 shift 一位）、分段复利、年化/回撤/夏普统一口径。
边界我主动交代：单票单段行情，过拟合风险真实存在——winner 是「在茅台这 969 天里活得好」，不是永远好；下一步是多标的、训练/验证分段。参数基因也只是程序搜索的最简形态，完整形态是让模型发明「新的策略形态」本身。这一整套实验让我确信：门槛不在算力，在自动判官——判官不需要人参与判断，飞轮才转得起来。""",
    },
}

OPS = {
    "compact": "更紧凑：压缩到原文约六成篇幅，只删冗余和重复表述，不丢任何真实数字、事故和案例",
    "star": "STAR重排：重排为 结论→情境→行动→证据 的顺序，第一句直接给核心论点",
    "ammo_first": "数字弹药前置：把最有冲击力的真实数字/活事故提到最前面开场，先声夺人，再展开机制",
    "followup_preempt": "追问预埋：预判面试官最可能追问的点，把防御性细节自然织入正文，提前堵住追问",
    "cut_weak": "砍弱细节：删掉原文里较弱、重复或容易被追问打穿的表述，收束更果断（不得新增事实）",
    "story": "故事线重组：以一个真实事故/真实数据为叙事线索串起整个答案，像讲一段亲身经历",
    "dense": "高密度分点：改写成清晰的口播分点结构，每点信息密度拉满，便于面试官记笔记",
    "hook": "钩子开场：用原文中最反直觉的一个数字或事实设计开场钩子，制造好奇后再展开",
    "contrast_yield": "对比+让步+转折：模仿品味判词式表达（如「老三国比新版好看一点点，拍得用心但武打场景不如新的」）——把答案里的关键权衡改写成这种结构：先给明确的对比性结论，再让步承认另一方的长处（「确实用心/确实更好」），随后用「但」转折给出自己的判断和依据。全篇至少有一处这样「对比→让步→转折」的权衡表达，用于展示判断的成熟度，不改变任何事实",
}
OP_ORDER = ["compact", "star", "ammo_first", "followup_preempt", "cut_weak", "story", "dense", "hook"]

JUDGES = {
    "tech": "你是资深 AI 基础设施面试官，只看重技术深度。评分标准：技术准确性、机制理解的深度、真实实践证据的具体程度（真实数字/真实事故/实配细节才算证据）、对边界与权衡的把握。空谈框架名词扣分，具体真实细节加分。",
    "structure": "你是结构化表达教练评委。评分标准：逻辑结构是否清晰（有无主线、分层、顺序）、是否紧扣题目、听众能否一遍跟上、收束有没有总结力。跳跃堆砌、主线混乱扣分。",
    "concise": "你是高强度面试官（一天听30场），最烦啰嗦。评分标准：信息密度、简洁度、有没有让人记住的记忆点或钩子、废字和重复叙述明显扣分。长度本身不加分。",
}

# ---------------- 预算 ----------------
def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default

def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

def _locked_budget(fn):
    lock = BUDGET_PATH + ".lock"
    with open(lock, "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            b = load_json(BUDGET_PATH, {"used": 0, "log": []})
            b = fn(b)
            save_json(BUDGET_PATH, b)
            return b
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)

def spend(tag):
    def mod(b):
        if b["used"] >= MAX_CALLS:
            raise RuntimeError(f"BUDGET_EXHAUSTED: {MAX_CALLS} 次已用完，拒绝调用 ({tag})")
        b["used"] += 1
        b.setdefault("log", []).append(tag)
        return b
    return _locked_budget(mod)["used"]

def budget_left():
    return MAX_CALLS - load_json(BUDGET_PATH, {"used": 0})["used"]

# ---------------- GLM 调用 ----------------
CACHE_DIR = os.path.join(BASE, "cache")

def call_glm(messages, temperature, tag, max_tokens=4096, max_retries=10):
    key = os.environ.get("ZHIPU_API_KEY", "")
    if not key:
        raise RuntimeError("ZHIPU_API_KEY 不在环境变量中（需先 source ~/.zshrc）")
    payload_obj = {"model": MODEL, "messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, "thinking": {"type": "disabled"}}
    # md5 逐条落盘缓存：命中直接返回，不计预算
    ck = hashlib.md5(json.dumps(payload_obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    cpath = os.path.join(CACHE_DIR, ck + ".json")
    if os.path.exists(cpath):
        with open(cpath, encoding="utf-8") as f:
            return json.load(f)["content"]
    last_err = None
    backoffs=[10, 20, 40, 60, 90, 120, 180, 240, 300, 300]
    for attempt in range(max_retries):
        n = spend(f"{tag}#a{attempt+1}")
        payload = json.dumps(payload_obj).encode()
        req = urllib.request.Request(API_URL, data=payload, headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                d = json.loads(r.read().decode())
            txt = d["choices"][0]["message"]["content"]
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump({"tag": tag, "content": txt}, f, ensure_ascii=False)
            return txt
        except Exception as e:
            last_err = e
            wait = backoffs[min(attempt, len(backoffs)-1)]
            print(f"  [retry] {tag} attempt{attempt+1} err={type(e).__name__}: {str(e)[:100]} sleep {wait}s (used={n})", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"call_glm failed after {max_retries}: {tag}: {last_err}")

def extract_json(text):
    t = re.sub(r"```(?:json)?", "", text).strip()
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(t[i:j+1])
        except Exception:
            pass
    return None

# ---------------- 变异 ----------------
def digit_tokens(text):
    return set(re.findall(r"\d+", text.replace(",", "")))

def mutation_prompt(question, style_base, fact_anchor, op):
    return f"""你是面试话术教练。下面是一位候选人在面试中对一道题的回答，需要你按指令做一次变异改写。

【题目】{question}

【改写风格底稿】
{style_base}

【事实锚点（原始答案全文，所有事实、数字、案例只能出自这里）】
{fact_anchor}

【变异指令】{OPS[op]}

【铁律】只能重组、压缩、重排底稿与锚点中真实存在的细节、数字、案例；严禁编造任何新事实、新数字、新案例，锚点里没有的数字一个都不能出现。保持第一人口语化面试表达。
【输出】只输出改写后的答案正文，不要任何解释、前言、标题或元评论。"""

def run_mutations(qid, gen, jobs, on_result=None):
    """jobs: list of dict(op, style_base, parent_id). returns list of variant dicts"""
    q = QUESTIONS[qid]
    results = [None] * len(jobs)
    def work(i, job):
        p = mutation_prompt(q["question"], job["style_base"], q["seed"], job["op"])
        txt = call_glm([{"role": "user", "content": p}], 0.7, f"mut:{qid}:g{gen}:{job['op']}")
        txt = txt.strip()
        viol = sorted(digit_tokens(txt) - digit_tokens(q["seed"]))
        return {"id": f"{qid}-g{gen}-{random.Random(time.time()).randrange(10**9):09d}",
                "qid": qid, "gen": gen, "op": job["op"], "parent_id": job["parent_id"],
                "kind": "variant", "text": txt, "digit_violations": viol, "scores": {}, "avg": None}
    with ThreadPoolExecutor(WORKERS) as ex:
        futs = {ex.submit(work, i, job): i for i, job in enumerate(jobs)}
        for f in as_completed(futs):
            i = futs[f]
            results[i] = f.result()
            if on_result:
                on_result(results[i])
            print(f"  [mut ok] {qid} g{gen} #{i+1}/{len(jobs)} op={results[i]['op']} viol={results[i]['digit_violations']}", flush=True)
    return results

# ---------------- 评委 ----------------
def judge_prompt(persona, question, pool_labels):
    cands = "\n\n".join(f"【{lab}】\n{c['text']}" for lab, c in pool_labels.items())
    keys = "、".join(pool_labels.keys())
    return f"""{JUDGES[persona]}

以下是同一位候选人应聘的 {len(pool_labels)} 个候选答案（对同一道题）。请逐个独立打分（1-10 分，可带一位小数；6 分=及格的普通回答，10 分=现场最出色的回答）。

【题目】{question}

{cands}

【输出】严格输出一个 JSON 对象，不要输出任何其他文字：
{{"scores": {{{", ".join(f'"{k}": {{"score": 数字, "reason": "一句话理由"}}' for k in pool_labels)}}}}}"""

def norm_label(key, valid):
    m = re.search(r"\d+", str(key))
    if m:
        for v in valid:
            if re.search(r"\d+", v) and re.search(r"\d+", v).group() == m.group():
                return v
    return None

def parse_scores(raw, labels):
    out = {}
    data = extract_json(raw)
    if data and "scores" in data and isinstance(data["scores"], dict):
        for k, v in data["scores"].items():
            lab = norm_label(k, labels)
            if lab and isinstance(v, dict) and "score" in v:
                try:
                    out[lab] = {"score": float(v["score"]), "reason": str(v.get("reason", ""))[:200]}
                except Exception:
                    pass
        if len(out) >= len(labels) - 1:
            return out
    # 回退：逐候选正则（容忍 reason 内引号破坏整体 JSON）
    for lab in labels:
        m = re.search(re.escape(lab) + r'["\s]*[:：]\s*\{([^{}]*)\}', raw)
        block = m.group(1) if m else ""
        sm = re.search(r'"?score"?\s*[:：]\s*([\d.]+)', block) if block else None
        if not sm:
            sm = re.search(re.escape(lab) + r'["\s]*[:：][^\{\n]*?"?score"?\s*[:：]\s*([\d.]+)', raw)
        rm = re.search(r'"?reason"?\s*[:：]\s*"([^"]{0,300})', block) if block else None
        if sm:
            out[lab] = {"score": float(sm.group(1)), "reason": (rm.group(1) if rm else "")[:200]}
    if len(out) >= max(1, len(labels) - 1):
        return out
    return None

def run_judging(qid, gen, pool):
    """pool: list of candidate dicts with text; adds scores in place"""
    q = QUESTIONS[qid]
    labels = {}
    order = list(pool)
    random.Random(f"{qid}-{gen}").shuffle(order)
    for i, c in enumerate(order, 1):
        lab = f"候选{i}"
        labels[lab] = c
    def work(persona):
        base = judge_prompt(persona, q["question"], labels)
        for attempt in range(3):
            p = base if attempt == 0 else base + "\n\n注意：上一次输出无法解析。请严格只输出可被 json.loads 直接解析的 JSON，reason 字段内不得包含双引号。"
            raw = call_glm([{"role": "user", "content": p}], 0.2, f"judge:{qid}:g{gen}:{persona}", max_tokens=8192)
            out = parse_scores(raw, labels)
            if out is not None:
                return persona, out
        raise RuntimeError(f"judge parse failed: {qid} g{gen} {persona}")
    with ThreadPoolExecutor(3) as ex:
        futs = [ex.submit(work, p) for p in JUDGES]
        for f in as_completed(futs):
            persona, scores = f.result()
            for lab, s in scores.items():
                labels[lab].setdefault("scores", {})[persona] = s
            print(f"  [judge ok] {qid} g{gen} {persona}", flush=True)
    for c in pool:
        if c.get("scores"):
            c["avg"] = round(sum(v["score"] for v in c["scores"].values()) / len(c["scores"]), 2)

# ---------------- 进化主流程 ----------------
def cand(qid, gen, kind, text, op="-", parent="-"):
    return {"id": f"{qid}-g{gen}-{random.Random(time.time()).randrange(10**9):09d}",
            "qid": qid, "gen": gen, "kind": kind, "op": op, "parent_id": parent,
            "text": text, "scores": {}, "avg": None}

def stage(qid, gen):
    st = load_json(STATE_PATH, {})
    sq = st.setdefault(qid, {"gens": {}, "seed_avg": None, "all": []})
    gkey = str(gen)
    if gkey in sq["gens"] and sq["gens"][gkey].get("done"):
        print(f"[skip] {qid} g{gen} already done"); return
    q = QUESTIONS[qid]
    for c in sq["all"]:  # 归一化历史候选字段（resume 兼容）
        c.setdefault("id", f'{c.get("qid", qid)}-{c.get("gen", 0)}-old'); c.setdefault("kind", "variant")
        c.setdefault("avg", None); c.setdefault("scores", {})
    print(f"[stage] {qid} gen{gen} budget_left={budget_left()}", flush=True)
    if gen == 1:
        jobs = [{"op": op, "style_base": q["seed"], "parent_id": "seed"} for op in OP_ORDER]
        seed_c = next((c for c in sq["all"] if c["kind"] == "seed"), None)
        if seed_c is None:
            seed_c = cand(qid, 1, "seed", q["seed"], "seed", "seed")
            sq["all"].append(seed_c)
        variants = [c for c in sq["all"] if c["gen"] == 1 and c["kind"] == "variant"]
        have_ops = {c["op"] for c in variants}
        todo = [op for op in OP_ORDER if op not in have_ops]
        if todo:
            def save_one(v):
                sq["all"].append(v); save_json(STATE_PATH, st)
            jobs = [{"op": op, "style_base": q["seed"], "parent_id": "seed"} for op in todo]
            run_mutations(qid, 1, jobs, on_result=save_one)
        pool = [seed_c] + [c for c in sq["all"] if c["gen"] == 1 and c["kind"] == "variant"]
    else:
        prev = sq["gens"][str(gen-1)]
        ranked = sorted([c for c in sq["all"] if c["avg"] is not None],
                        key=lambda c: -c["avg"])
        # 上代池 top3（精英保留：整体最优也进池）
        prev_pool_ids = set(prev["pool_ids"])
        top3 = [c for c in ranked if c["id"] in prev_pool_ids][:3]
        seed_c = next(c for c in sq["all"] if c["kind"] == "seed")
        dist = [["compact", "followup_preempt"], ["ammo_first", "cut_weak"], ["story", "dense"]]
        jobs = []
        for pi, p in enumerate(top3):
            for op in dist[pi]:
                jobs.append({"op": op, "style_base": p["text"], "parent_id": p["id"]})
        for op in (["hook", "star"] if gen < 4 else ["hook", "contrast_yield"]):
            # gen>=4 注入新算子 contrast_yield（对比+让步+转折），hook 继续回到原始锚点防漂移
            jobs.append({"op": op, "style_base": q["seed"], "parent_id": "seed"})
        n_have = len([c for c in sq["all"] if c["gen"] == gen and c["kind"] == "variant"])
        if n_have < 8:
            def save_one(v):
                sq["all"].append(v); save_json(STATE_PATH, st)
            run_mutations(qid, gen, jobs[n_have:] if n_have else jobs, on_result=save_one)
        elite = top3[0]
        newvs = [c for c in sq["all"] if c["gen"] == gen and c["kind"] == "variant"]
        pool = newvs + [elite, seed_c]
    save_json(STATE_PATH, st)

    run_judging(qid, gen, pool)
    ranked = sorted(pool, key=lambda c: (-(c["avg"] or 0)))
    newv = [c for c in pool if c["gen"] == gen]
    sq["gens"][gkey] = {"done": True, "pool_ids": [c["id"] for c in pool],
                        "best_id": ranked[0]["id"], "best_kind": ranked[0]["kind"],
                        "best_avg": ranked[0]["avg"],
                        "new_best_avg": max(c["avg"] for c in newv),
                        "new_mean_avg": round(sum(c["avg"] for c in newv) / len(newv), 2),
                        "seed_avg": next((c["avg"] for c in pool if c["kind"] == "seed"), None)}
    save_json(STATE_PATH, st)
    print(f"[done] {qid} g{gen} best={ranked[0]['avg']} ({ranked[0]['kind']}/{ranked[0]['op']}) "
          f"new_mean={sq['gens'][gkey]['new_mean_avg']} used={load_json(BUDGET_PATH,{'used':0})['used']}", flush=True)

# ---------------- 报告 ----------------
def bar(v, mx=10.0, w=30):
    n = int(round(v / mx * w))
    return "█" * n + "░" * (w - n)

def report():
    st = load_json(STATE_PATH, {})
    used = load_json(BUDGET_PATH, {"used": 0})["used"]
    lines = ["# 面试话术进化舱 — 运行报告", "",
             f"模型: {MODEL} | API 总调用: {used} (硬顶 {MAX_CALLS}) | 评委: 3 persona 独立打分取均值 | 匿名盲评（评委不知 seed 身份）", ""]
    winners = {}
    for qid, q in QUESTIONS.items():
        sq = st.get(qid, {})
        if not sq.get("gens"):
            continue
        lines += [f"## 题目 {qid}", "", f"**Q**: {q['question']}", "", "| 代 | 本代新变异最佳 | 本代新变异均值 | 池内最佳(含精英/seed) | seed 分 |", "|---|---|---|---|---|"]
        seed_avg = None
        for g in sorted(sq["gens"], key=int):
            ginfo = sq["gens"][g]
            seed_avg = ginfo.get("seed_avg") or seed_avg
            lines.append(f"| G{g} | {ginfo['new_best_avg']} | {ginfo['new_mean_avg']} | {ginfo['best_avg']} ({ginfo['best_kind']}) | {seed_avg or '-'} |")
        lines.append("")
        last_g = sorted(sq["gens"], key=int)[-1]
        g3 = sq["gens"][last_g]
        best = next(c for c in sq["all"] if c["id"] == g3["best_id"])
        winners[qid] = best
        lines += ["### 分数进化曲线（池内最佳）", "```"]
        for g in sorted(sq["gens"], key=int):
            gi = sq["gens"][g]
            sc = gi["seed_avg"] or 0
            v = gi["best_avg"]
            lines.append(f"G{g} {v:.2f} |{bar(v)}|  (seed={sc})")
        lines.append("```")
        lines.append("")
        # winner 详情
        jud = best.get("scores", {})
        lines += [f"### {qid} Winner（G{best['gen']}，算子 {best['op']}，均分 {best['avg']}）", "", "评委逐人："]
        for persona, s in jud.items():
            lines.append(f"- {persona}: {s['score']} — {s['reason']}")
        lines += ["", "**Winner 全文**：", "", "> " + best["text"].replace("\n", "\n> "), ""]
        seed_avg = sq["gens"]["1"].get("seed_avg")
        lines += [f"### 对比 seed（均分 {seed_avg}）", "",
                  f"提升: {best['avg'] - seed_avg:+.2f} 分；变异链: {best['op']}(G{best['gen']}) ← parent {best['parent_id']}", ""]
    # 改进点分析（2 次调用）
    if budget_left() >= 4:
        for qid, w in winners.items():
            seed_avg = st[qid]["gens"]["1"].get("seed_avg")
            p = f"""对比两段面试答案（同一候选人对同一题）。第二段是进化后的 winner。请列出 winner 相比第一段具体好在哪（3-5 条，须引用两段原文中的具体表述对照），以及 winner 是否丢掉了第一段中值得保留的东西（如有请指出）。只基于两段文本本身。

【第一段（原答案，均分 {seed_avg}）】
{QUESTIONS[qid]['seed']}

【第二段（winner，均分 {w['avg']}）】
{w['text']}"""
            try:
                txt = call_glm([{"role": "user", "content": p}], 0.3, f"analyze:{qid}")
                lines += [f"### {qid} Winner vs seed 改进点分析（LLM 对比）", "", txt.strip(), ""]
            except Exception as e:
                lines += [f"### {qid} 改进点分析失败: {e}", ""]
    lines += ["## 诚实局限", "",
              "1. LLM 自评偏差：评委与变异者是同一模型（glm-4.6），存在同源偏好；分数只反映该模型 rubric 下的排序，不等价于真人面试官。",
              "2. 过拟合评委 rubric 风险：进化目标是三个 persona 的均分，winner 可能是「对 rubric 优化」而非「对真人面试官最优」。",
              "3. 数字防伪造检查是机械的（数字 token 白名单），只能拦「锚点里没有的阿拉伯数字」，拦不住改写中文数字或语义性歪曲。",
              "4. 每代池 8 变体+精英，搜索空间小，曲线上升部分来自对评分方差的利用。",
              ""]
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print("\n".join(lines))
    print(f"\n[report] written -> {REPORT_PATH}", flush=True)

# ---------------- 第二轮报告（追加「第二轮」节） ----------------
def report_round2():
    st = load_json(STATE_PATH, {})
    used = load_json(BUDGET_PATH, {"used": 0})["used"]
    lines = ["", "---", "", "# 第二轮（G4-G6 续跑 + 新弹药题 P01/P02，预算放宽至 300）", "",
             f"模型: {MODEL} | 累计 API 调用: {used}/{MAX_CALLS} | 本轮新增：算子 contrast_yield（对比+让步+转折，取自用户品味判词式表达）、新题 P01（SkillBox 项目 STAR）、P02（程序搜索/进化实验 STAR） | 评委 3 persona 匿名盲评不变", ""]
    # 1. 各代分数曲线
    lines += ["## 各代分数曲线", ""]
    for qid in ["A01", "R01", "P01", "P02"]:
        sq = st.get(qid)
        if not sq or not sq.get("gens"):
            continue
        lines += [f"### {qid}：{QUESTIONS[qid]['question']}", "",
                  "| 代 | 本代新变异最佳 | 本代新变异均值 | 池内最佳(含精英/seed) | seed 分 |", "|---|---|---|---|---|"]
        seed_avg = None
        for g in sorted(sq["gens"], key=int):
            gi = sq["gens"][g]
            seed_avg = gi.get("seed_avg") or seed_avg
            lines.append(f"| G{g} | {gi['new_best_avg']} | {gi['new_mean_avg']} | {gi['best_avg']} ({gi['best_kind']}) | {seed_avg or '-'} |")
        lines += ["", "```"]
        for g in sorted(sq["gens"], key=int):
            gi = sq["gens"][g]
            lines.append(f"G{g} {gi['best_avg']:.2f} |{bar(gi['best_avg'])}|  (seed={gi['seed_avg'] or '-'})")
        lines += ["```", ""]
    # 2. 最佳弹药 TOP5
    all_c = []
    for qid, sq in st.items():
        for c in sq.get("all", []):
            if c.get("avg") is not None and c.get("kind") in ("variant", "seed"):
                all_c.append(c)
    all_c.sort(key=lambda c: -c["avg"])
    lines += ["## 最佳弹药 TOP5（全池，含新项目 STAR）", ""]
    for i, c in enumerate(all_c[:5], 1):
        jud = "；".join(f"{p}={s['score']}" for p, s in c.get("scores", {}).items())
        lines += [f"### TOP{i} [{c['qid']}] {c['kind']}/{c['op']} G{c['gen']} 均分 {c['avg']}（{jud}）", "",
                  "> " + c["text"].replace("\n", "\n> "), ""]
    # 3. 评委分歧点
    lines += ["## 评委分歧点（同一答案 3 评委分差 ≥3 分，取前 15 条）", ""]
    diverg = []
    for c in all_c:
        ss = [s["score"] for s in c.get("scores", {}).values()]
        if len(ss) >= 3 and max(ss) - min(ss) >= 3.0:
            names = "、".join(f"{p}{s['score']}" for p, s in c.get("scores", {}).items())
            diverg.append((max(ss) - min(ss), f"- [{c['qid']}] {c['kind']}/{c['op']} G{c['gen']}（均分 {c['avg']}）分差 {max(ss)-min(ss):.1f}：{names}"))
    diverg.sort(key=lambda x: -x[0])
    for _, d in diverg[:15]:
        lines.append(d)
    lines.append("")
    # 4. 新题 winner vs seed（LLM 对比，各 1 次调用）
    if budget_left() >= 4:
        for qid in ["P01", "P02"]:
            sq = st.get(qid, {})
            if not sq.get("gens"):
                continue
            last_g = sorted(sq["gens"], key=int)[-1]
            best = next((c for c in sq["all"] if c["id"] == sq["gens"][last_g]["best_id"]), None)
            seed_avg = sq["gens"]["1"].get("seed_avg")
            if not best:
                continue
            p = f"""对比两段面试答案（同一候选人对同一题）。第二段是进化后的 winner。请列出 winner 相比第一段具体好在哪（3-5 条，须引用两段原文中的具体表述对照），以及 winner 是否丢掉了第一段中值得保留的东西（如有请指出）。只基于两段文本本身。

【第一段（原答案，均分 {seed_avg}）】
{QUESTIONS[qid]['seed']}

【第二段（winner，均分 {best['avg']}）】
{best['text']}"""
            try:
                txt = call_glm([{"role": "user", "content": p}], 0.3, f"analyze2:{qid}")
                lines += [f"### {qid} Winner vs seed 改进点分析（LLM 对比）", "", txt.strip(), ""]
            except Exception as e:
                lines += [f"### {qid} 改进点分析失败: {e}", ""]
    with open(REPORT_PATH, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\n[round2 report] appended -> {REPORT_PATH}", flush=True)

# ---------------- CLI ----------------
def run_q(qid):
    for g in (1, 2, 3):
        stage(qid, g)
    print(f"[question done] {qid}", flush=True)

if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "question":
        run_q(sys.argv[2])
    elif cmd == "round2":
        plan = [("A01", (4, 5, 6)), ("R01", (4, 5, 6)), ("P01", (1, 2, 3)), ("P02", (1, 2, 3))]
        for qid, gens in plan:
            for g in gens:
                stage(qid, g)
    elif cmd == "round2report":
        report_round2()
    elif cmd == "stage":
        stage(sys.argv[2], int(sys.argv[3]))
    elif cmd == "report":
        report()
    elif cmd == "status":
        st = load_json(STATE_PATH, {})
        for qid, sq in st.items():
            for g in sorted(sq.get("gens", {}), key=int):
                gi = sq["gens"][g]
                print(f"{qid} G{g}: best={gi['best_avg']}({gi['best_kind']}) new_best={gi['new_best_avg']} mean={gi['new_mean_avg']} seed={gi.get('seed_avg')}")
        print(f"budget used={load_json(BUDGET_PATH, {'used': 0})['used']}/{MAX_CALLS}")
