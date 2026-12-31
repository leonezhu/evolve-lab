# -*- coding: utf-8 -*-
"""KG 链接审查器 judge prompt 进化实验。

数据源: notes/knowledge-graph/link-actions.json (verdict 标注)
防泄漏: prompt 只见 a 路径 / b 路径 / shared 数; reason 与 action 绝不进 prompt。
"""
import json, os, re, random, time, threading, urllib.request, urllib.error, hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed

def _pkey(prompt):
    return hashlib.md5(prompt.encode('utf-8')).hexdigest()[:12]

_cache_lock = threading.Lock()

WORK = "/Users/xiong/Documents/GitHub/evolve-lab/kg-review"
SRC = "/Users/xiong/Documents/GitHub/notes/knowledge-graph/link-actions.json"
API_URL = "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions"
MODEL = "glm-4.6"
API_KEY = None  # set via set_key()

_cache_path = os.path.join(WORK, "cache.json")
_usage_path = os.path.join(WORK, "usage.json")

def set_key():
    import subprocess
    out = subprocess.run(["zsh", "-c", "source ~/.zshrc >/dev/null 2>&1; echo $ZHIPU_API_KEY"],
                         capture_output=True, text=True)
    global API_KEY
    API_KEY = out.stdout.strip()
    if not API_KEY:
        # fallback: ~/.hermes/.env 的 GLM_API_KEY
        envp = os.path.expanduser("~/.hermes/.env")
        if os.path.exists(envp):
            for line in open(envp):
                if line.startswith("GLM_API_KEY"):
                    API_KEY = line.split("=", 1)[1].strip().strip('"')
                    break
    return bool(API_KEY)

def load_binary():
    with open(SRC) as f:
        data = json.load(f)
    binary = [d for d in data if d.get("verdict") in ("duplicate", "complement")]
    return binary

def make_splits(n_test=50, n_train=80, seed=42):
    """分层抽样保持 duplicate/complement 比例, 存 splits.json。"""
    random.seed(seed)
    binary = load_binary()
    for idx, d in enumerate(binary):
        d["_i"] = idx
    pos = [d for d in binary if d["verdict"] == "duplicate"]
    neg = [d for d in binary if d["verdict"] == "complement"]
    total = len(binary)
    pos_n_test = round(n_test * len(pos) / total)
    pos_n_train = round(n_train * len(pos) / total)
    random.shuffle(pos); random.shuffle(neg)
    test = pos[:pos_n_test] + neg[:n_test - pos_n_test]
    train = pos[pos_n_test:pos_n_test + pos_n_train] + neg[n_test - pos_n_test:n_test - pos_n_test + n_train - pos_n_train]
    random.shuffle(test); random.shuffle(train)
    splits = {
        "train": [{"i": d["_i"], "a": d["a"], "b": d["b"], "shared": d.get("shared", 0), "label": d["verdict"]} for d in train],
        "test": [{"i": d["_i"], "a": d["a"], "b": d["b"], "shared": d.get("shared", 0), "label": d["verdict"]} for d in test],
    }
    with open(os.path.join(WORK, "splits.json"), "w") as f:
        json.dump(splits, f, ensure_ascii=False, indent=1)
    return splits

def get_splits():
    with open(os.path.join(WORK, "splits.json")) as f:
        return json.load(f)

# ---------- cache ----------
def _load_cache():
    if os.path.exists(_cache_path):
        with open(_cache_path) as f:
            return json.load(f)
    return {"calls": 0, "results": {}}

def _save_cache(c):
    with open(_cache_path, "w") as f:
        json.dump(c, f, ensure_ascii=False)

# ---------- API ----------
def _call_api(messages, temperature=0.1, max_tokens=2048, retries=2):
    body = json.dumps({"model": MODEL, "messages": messages, "temperature": temperature,
                       "max_tokens": max_tokens}).encode()
    last_err = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(API_URL, data=body, headers={
            "Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                resp = json.load(r)
            with _cache_lock:
                c = _load_cache(); c["calls"] += 1; _save_cache(c)
            return resp["choices"][0]["message"].get("content") or ""
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}"
            if e.code == 429:
                time.sleep(5 * (attempt + 1))
            else:
                time.sleep(2)
        except Exception as e:
            last_err = str(e); time.sleep(3)
    raise RuntimeError(f"API failed after retries: {last_err}")

_JSON_RE = re.compile(r"\{[^{}]*\}")

def parse_verdict(content):
    """从回复中提取 verdict; 解析失败返回 None。"""
    if not content:
        return None
    m = _JSON_RE.search(content)
    if m:
        try:
            v = json.loads(m.group(0)).get("verdict")
            if v in ("duplicate", "complement"):
                return v
        except Exception:
            pass
    low = content.lower()
    if '"duplicate"' in low or "duplicate" in low and "complement" not in low:
        return "duplicate"
    if '"complement"' in low or "complement" in low and "duplicate" not in low:
        return "complement"
    return None

def judge_one(prompt, item, max_parse_retries=1):
    """单条判题, 带缓存。key = hash(prompt)+item index。"""
    c = _load_cache()
    key = f"{_pkey(prompt)}:{item['i']}"
    if key in c["results"]:
        return c["results"][key]
    messages = [
        {"role": "system", "content": prompt},
        {"role": "user", "content": f"笔记A路径: {item['a']}\n笔记B路径: {item['b']}\n共享实体数: {item['shared']}\n\n请输出JSON判定。"},
    ]
    content = _call_api(messages)
    v = parse_verdict(content)
    attempts = 0
    while v is None and attempts < max_parse_retries:
        attempts += 1
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": '格式错误。只输出一个JSON对象: {"verdict":"duplicate"} 或 {"verdict":"complement"}, 不要其他文字。'})
        content = _call_api(messages)
        v = parse_verdict(content)
    res = {"pred": v, "raw": content[:300]}
    with _cache_lock:
        c = _load_cache(); c["results"][key] = res; _save_cache(c)
    return res

def evaluate(prompt, split_name, label):
    """在指定 split 上评测 prompt, 返回指标 dict。"""
    splits = get_splits()
    items = splits[split_name]
    results = [None] * len(items)
    with ThreadPoolExecutor(8) as ex:
        futs = {ex.submit(judge_one, prompt, it): k for k, it in enumerate(items)}
        for f in as_completed(futs):
            k = futs[f]
            try:
                results[k] = f.result()
            except Exception as e:
                results[k] = {"pred": None, "raw": f"EXC:{e}"}
    n = len(items)
    correct = sum(1 for it, r in zip(items, results) if r["pred"] == it["label"])
    parse_err = sum(1 for r in results if r["pred"] is None)
    tp = sum(1 for it, r in zip(items, results) if r["pred"] == "duplicate" and it["label"] == "duplicate")
    fp = sum(1 for it, r in zip(items, results) if r["pred"] == "duplicate" and it["label"] == "complement")
    fn = sum(1 for it, r in zip(items, results) if r["pred"] == "complement" and it["label"] == "duplicate")
    metrics = {"label": label, "split": split_name, "n": n, "correct": correct,
               "acc": round(correct / n, 4), "parse_errors": parse_err,
               "duplicate_recall": round(tp / max(1, tp + fn), 3),
               "duplicate_precision": round(tp / max(1, tp + fp), 3)}
    errors = [{"a": it["a"], "b": it["b"], "shared": it["shared"], "label": it["label"],
               "pred": r["pred"]} for it, r in zip(items, results) if r["pred"] != it["label"]]
    return metrics, errors

def save_eval(name, metrics, errors):
    with open(os.path.join(WORK, name), "w") as f:
        json.dump({"metrics": metrics, "errors": errors}, f, ensure_ascii=False, indent=1)

def calls_used():
    c = _load_cache()
    return c["calls"]
