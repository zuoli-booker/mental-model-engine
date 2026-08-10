# -*- coding: utf-8 -*-
"""orchestrate.py — 主干四阶段编排：路由 → 提名 → 专家 → 汇编（+ 可选基线对比）。
用法(命令行): python3 mvp/scripts/orchestrate.py "你的问题"
用法(模块): from orchestrate import run; result = run(question, on_event=cb)
"""
import json
import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")
OUTPUT_DIR = os.path.join(HERE, "..", "output")

import sys
sys.path.insert(0, HERE)
import llm_client as LLM  # noqa: E402

SECTION_CAP = 4000  # 每个章节送入专家 prompt 的最大字符数


def _load():
    with open(os.path.join(DATA_DIR, "models.json"), encoding="utf-8") as fh:
        compact = json.load(fh)
    with open(os.path.join(DATA_DIR, "models_full.json"), encoding="utf-8") as fh:
        full = json.load(fh)
    return compact, full


def _cap(s, n=SECTION_CAP):
    s = s or ""
    return s if len(s) <= n else s[:n] + "…(截断)"


def _tokenize(text):
    """简单分词：中文按二字组、英文按词，返回小写集合。"""
    tokens = set()
    tokens.update(w.lower() for w in re.findall(r'[a-zA-Z]{2,}', text or ""))
    chars = re.findall(r'[\u4e00-\u9fff]', text or "")
    for i in range(len(chars) - 1):
        tokens.add(chars[i] + chars[i + 1])
    return tokens


def _filter_app_cards(question, activated_meta, app_cards, limit=50):
    """预过滤应用卡：按问题关键词 + 激活元卡标签匹配，取 top N。"""
    q_tokens = _tokenize(question)
    meta_tags = set()
    for m in activated_meta:
        meta_tags |= _tokenize(m.get("name", "")) | _tokenize(m.get("oneliner", ""))
    scored = []
    for c in app_cards:
        text = c["name"] + " " + c.get("oneliner", "") + " " + "/".join(c.get("tags", []))
        c_tokens = _tokenize(text)
        score = len(q_tokens & c_tokens) + len(meta_tags & c_tokens) * 0.5
        scored.append((score, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:limit]]


def _stage_router(question, meta_cards, cfg, on_event):
    cards_txt = "\n".join(
        f'- {m["id"]}｜{m["name"]}｜{m["oneliner"]}｜标签:{"/".join(m["tags"]) or "无"}'
        for m in meta_cards
    )
    prompt = (
        f"问题：{question}\n\n"
        f"元框架卡列表（每张含 id｜名｜一句话｜标签）：\n{cards_txt}\n\n"
        f"请对每张元卡评估与该问题的关联度，返回关联分(0-10整数)与一句话理由。"
        f"只输出 JSON：{{\"scores\":[{{\"id\":\"M001\",\"score\":8,\"reason\":\"…\"}},…]}}，必须覆盖全部 {len(meta_cards)} 张元卡。"
    )
    # 尝试 LLM 调用（含 1 次重试换模型）
    r = None
    models_to_try = [None]  # None 表示用 role 默认模型
    for em in cfg.get("expertModels", []):
        if em not in models_to_try:
            models_to_try.append(em)
            break
    for model in models_to_try[:2]:
        try:
            r = LLM.chat("router", [{"role": "user", "content": prompt}],
                         temperature=cfg.get("routerTemp", 0.1), json_mode=True, max_tokens=1200,
                         config=cfg, provider_model=model, top_p=cfg.get("routerTopP"))
            break
        except Exception:
            continue
    # 回退：关键词匹配激活
    if r is None or not (r.get("parsed") or {}).get("scores"):
        q_tokens = _tokenize(question)
        enriched = []
        for m in meta_cards:
            m_tokens = _tokenize(m["name"] + " " + m.get("oneliner", "") + " " + "/".join(m.get("tags", [])))
            score = min(10, len(q_tokens & m_tokens) * 2)
            enriched.append({"id": m["id"], "name": m["name"], "oneliner": m["oneliner"],
                             "score": score, "reason": "关键词回退匹配" if score > 0 else "未匹配",
                             "activated": score >= cfg.get("threshold", 6)})
        activated = [e for e in enriched if e["activated"]]
        if on_event:
            on_event("router", {"all": enriched, "threshold": cfg.get("threshold", 6), "call": None, "fallback": True})
        return enriched, activated, r or {"mock": True, "usage": {"prompt_tokens": 0, "completion_tokens": 0}, "latency_ms": 0}

    scores = (r.get("parsed") or {}).get("scores", [])
    by_id = {s.get("id"): s for s in scores if s.get("id")}
    threshold = cfg.get("threshold", 6)
    enriched = []
    for m in meta_cards:
        s = by_id.get(m["id"], {"id": m["id"], "score": 0, "reason": "未返回"})
        enriched.append({"id": m["id"], "name": m["name"], "oneliner": m["oneliner"],
                         "score": int(s.get("score", 0)), "reason": s.get("reason", ""),
                         "activated": int(s.get("score", 0)) >= threshold})
    activated = [e for e in enriched if e["activated"]]
    if on_event:
        on_event("router", {"all": enriched, "threshold": threshold, "call": _call_info(r)})
    return enriched, activated, r


def _stage_nominator(question, activated_meta, app_cards, cfg, on_event):
    meta_txt = "\n".join(f'- {m["id"]}｜{m["name"]}（{m["oneliner"][:50]}）' for m in activated_meta) or "（无激活元卡）"
    app_txt = "\n".join(f'- {m["id"]}｜{m["name"]}｜{m["oneliner"][:60]}' for m in app_cards)
    max_n = cfg.get("maxAppCards", 5)
    if max_n <= 0:
        # 无应用层卡名额，跳过 LLM 调用
        if on_event:
            on_event("nominator", {"nominations": [], "call": None, "skipped": True})
        return [], None
    prompt = (
        f"问题：{question}\n\n已激活的元框架卡：\n{meta_txt}\n\n"
        f"可选应用层卡清单（id｜名｜一句话）：\n{app_txt}\n\n"
        f"请从应用层卡中提名最多 {max_n} 张与问题及元卡视角最相关的卡（不要重复元卡）。"
        f"只输出 JSON：{{\"nominations\":[{{\"id\":\"M007\",\"reason\":\"…\"}}]}}"
    )
    r = LLM.chat("nominator", [{"role": "user", "content": prompt}],
                 temperature=cfg.get("nominatorTemp", 0.2), json_mode=True, max_tokens=3000,
                 config=cfg, top_p=cfg.get("nominatorTopP"))
    noms = (r.get("parsed") or {}).get("nominations", [])

    # 截断恢复：finish_reason=="length" 且 JSON 解析失败时，尝试从截断内容中提取提名
    if not noms and r.get("finish_reason") == "length":
        raw = r.get("content", "")
        partial_noms = []
        for m in re.finditer(
            r'\{\s*"id"\s*:\s*"(M\d+)"\s*,\s*"reason"\s*:\s*"([^"]*)"\s*\}', raw
        ):
            partial_noms.append({"id": m.group(1), "reason": m.group(2)})
        if not partial_noms and '"nominations"' in raw:
            last_valid = raw.rfind('}')
            bracket_start = raw.find('[')
            if last_valid > bracket_start >= 0:
                try:
                    repaired = json.loads(raw[:last_valid+1] + ']}')
                    partial_noms = repaired.get("nominations", [])
                except Exception:
                    pass
        noms = partial_noms

    seen = set(m["id"] for m in activated_meta)
    picked = []
    for n in noms:
        nid = n.get("id")
        if nid and nid not in seen and nid in {a["id"] for a in app_cards}:
            seen.add(nid)
            picked.append({"id": nid, "reason": n.get("reason", "")})
            if len(picked) >= max_n:
                break
    if on_event:
        on_event("nominator", {"nominations": picked, "call": _call_info(r)})
    return picked, r


def _expert_call(card_meta, full_card, question, cfg, provider_model=None, peer_cards=None):
    name = card_meta["name"]
    peer_txt = ""
    if peer_cards:
        peer_txt = "\n\n【协作上下文 — 其他已激活的思维模型】\n" + "\n".join(
            f"- {p['name']}：{p.get('oneliner','')[:60]}" for p in peer_cards
        )
    prompt = (
        f"【你的模型档案：{name}】\n"
        f"一句话：{full_card.get('oneliner','')}\n"
        f"核心框架：\n{_cap(full_card.get('framework',''), 2000)}\n\n"
        f"关键洞见：\n{_cap(full_card.get('insights',''), 2000)}\n\n"
        f"案例（可引用）：\n{_cap(full_card.get('cases',''), 800)}\n\n"
        f"检查清单（可参考）：\n{_cap(full_card.get('checklist',''), 800)}\n\n"
        f"{peer_txt}\n\n"
        f"【用户问题】{question}\n\n"
        f"请以「{name}」专家视角分析问题，按以下结构输出（共400-600字）：\n"
        f"【核心诊断】本模型视角下问题的关键症结（1-2句）\n"
        f"【独特切入】本模型独有的分析角度，区别于其他模型\n"
        f"【跨模型关联】与协作上下文中其他思维模型的交叉洞见\n"
        f"【行动建议】基于以上分析的具体建议"
    )
    r = LLM.chat("expert", [{"role": "system", "content": f"你是「{name}」思维模型专家。严格基于该模型的核心框架/洞见/案例/检查清单分析问题，突出本模型独有视角。按【核心诊断】【独特切入】【跨模型关联】【行动建议】四段结构输出，不要输出思考过程。"},
                            {"role": "user", "content": prompt}],
                 temperature=cfg.get("expertTemp", 0.85), max_tokens=2000, config=cfg,
                 provider_model=provider_model, top_p=cfg.get("expertTopP"))
    model_label = f"{r['provider']}/{r['model']}"
    return {"cardId": card_meta["id"], "name": name, "oneliner": card_meta.get("oneliner", ""),
            "content": r["content"], "call": _call_info(r), "mock": r["mock"], "model": model_label}


def _expert_call_with_retry(card_meta, full_card, question, cfg, provider_model, expert_models, model_idx, peer_cards):
    """专家调用：每个模型重试 2 次，失败后降级到其他专家模型。"""
    primary_idx = model_idx % len(expert_models) if expert_models else 0
    models_to_try = [provider_model] + [m for i, m in enumerate(expert_models) if i != primary_idx]
    last_err = None
    for attempt, model in enumerate(models_to_try):
        for retry in range(2):
            try:
                return _expert_call(card_meta, full_card, question, cfg, provider_model=model, peer_cards=peer_cards)
            except Exception as e:
                last_err = e
                if retry < 1:
                    time.sleep(3)
                elif attempt < len(models_to_try) - 1:
                    continue
    raise last_err


def _stage_experts(activated_cards, full_map, question, cfg, on_event, expert_models=None):
    # activated_cards: list of {id,name,oneliner,...}
    if not activated_cards:
        return []
    if not expert_models:
        expert_models = [cfg["roles"].get("expert", "deepseek/deepseek-chat")]
    workers = min(8, len(activated_cards))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {}
        for i, c in enumerate(activated_cards):
            model = expert_models[i % len(expert_models)]
            peer_cards = [{"name": o["name"], "oneliner": o.get("oneliner", "")}
                          for j, o in enumerate(activated_cards) if j != i]
            futures[ex.submit(_expert_call_with_retry, c, full_map.get(c["id"], {}),
                              question, cfg, model, expert_models, i, peer_cards)] = c
        results = []
        for fut in futures:
            c = futures[fut]
            try:
                results.append(fut.result())
            except Exception as e:
                results.append({"cardId": c["id"], "name": c["name"], "oneliner": c.get("oneliner", ""),
                                "content": f"[专家调用失败] {e}", "call": None, "mock": True, "model": "unknown"})
    # 保持顺序按原激活顺序
    order = {c["id"]: i for i, c in enumerate(activated_cards)}
    results.sort(key=lambda x: order.get(x["cardId"], 999))
    if on_event:
        on_event("experts", {"count": len(results), "calls": [r["call"] for r in results if r["call"]]})
    return results


def _stage_aggregator(question, proposals, cfg, on_event):
    valid_proposals = [p for p in proposals if not p["content"].startswith("[专家调用失败]")]
    props_txt = "\n\n".join(
        f"--- 专家：{p['name']}（{p.get('oneliner', '')}） ---\n{p['content']}" for p in valid_proposals
    ) or "（无有效专家提案）"
    prompt = (
        f"【用户问题】{question}\n\n各专家提案：\n{props_txt}\n\n"
        f"请将以上专家提案整合优化为一个连贯的综合方案。要求：\n"
        f"1. 合并相同观点、标注分歧点、保留独特洞见，形成有逻辑递进的方案\n"
        f"2. 按以下结构输出：\n"
        f"   - 问题重定义：揭示用户提问中隐含的认知误区或错误框架\n"
        f"   - 风险结构分析：用跨模型视角分析各选项的风险结构\n"
        f"   - 行动方案：具体的、可量化的行动建议（含资金分配、时间节点、里程碑）\n"
        f"   - 不确定性提示：坦诚说明无法预测的部分\n"
        f"3. 正文不要出现来源编号（如M001等）\n"
        f"4. 方案末尾添加'参考模型'章节，列出参与分析的思维模型名称及一句话简介"
    )
    # 尝试 LLM 调用（含 1 次重试换模型）
    r = None
    models_to_try = [None]
    for em in cfg.get("expertModels", []):
        if em not in models_to_try and not _is_reasoning_model(em):
            models_to_try.append(em)
            break
    for model in models_to_try[:2]:
        try:
            r = LLM.chat("aggregator",
                         [{"role": "system", "content": "将多位思维模型专家的提案整合优化为一个连贯的综合方案，不要简单罗列，不要输出确认语。按'问题重定义→风险结构分析→行动方案→不确定性提示'四段结构输出，正文中不要标注来源编号，末尾附'参考模型'章节。直接输出方案正文。"},
                          {"role": "user", "content": prompt}],
                         temperature=cfg.get("aggregatorTemp", 0.4), max_tokens=4000,
                         config=cfg, provider_model=model, top_p=cfg.get("aggregatorTopP"))
            break
        except Exception:
            continue
    # 回退：拼接专家方案
    if r is None:
        fallback = "## 综合方案（汇编回退模式）\n\n由于汇编模型暂时不可用，以下为各专家方案的要点整合：\n\n"
        for p in valid_proposals:
            fallback += f"### {p['name']}\n{p['content'][:500]}…\n\n"
        fallback += "\n---\n\n*注：此为汇编模型降级输出，完整综合方案将在汇编模型恢复后生成。*"
        if on_event:
            on_event("aggregator", {"call": None, "fallback": True})
        return fallback, {"mock": True, "usage": {"prompt_tokens": 0, "completion_tokens": 0}, "latency_ms": 0}

    if on_event:
        on_event("aggregator", {"call": _call_info(r)})
    return r["content"], r


def _is_reasoning_model(model_str):
    """判断模型是否为推理模型（响应慢，不适合基线快速对比）。"""
    lower = (model_str or "").lower()
    return any(kw in lower for kw in ["reasoner", "think", "r1", "o1", "o3"])


def _strip_preamble(text):
    """去除模型输出开头的确认语/寒暄，保留正文。支持多种前导模式。"""
    if not text:
        return text
    import re as _re
    # 阶段1：确认语 + 可选角色自称 + 动作描述（支持"作为汇总编辑"、"汇总编辑。已将"等模式）
    stripped = _re.sub(
        r'^(好的[，,！!]?|收到[，,！!]?|明白[，,！!]?|当然[，,。。]?|没问题[，,！!]?|是的[，,。.]?)\s*'
        r'(作为\s*)?(汇总编辑|编辑|汇编者|助手)?[。，,.!！]?\s*'
        r'(已将|我将|我来|让我|现在|以下是|已整合|已为您)[^\n#*]*'
        r'[\n。！!]*',
        '', text, count=1
    )
    # 阶段2：单行前导语兜底（确认语 + 同行内容直到句号）
    if stripped == text:
        stripped = _re.sub(
            r'^(好的[，,！!]?|收到[，,！!]?|明白[，,！!]?|当然[，,。。]?|没问题[，,！!]?)'
            r'[^\n]*?[。！!]\s*',
            '', text, count=1
        )
    return stripped if stripped else text


def _baseline_rag(question, compact, full_map, cfg):
    """传统 RAG 基线：关键词检索 → 拼接上下文 → 单次 LLM 回答（含模型降级，60s 超时）。"""
    keywords = _tokenize(question)
    scored = []
    for c in compact:
        text = c["name"] + " " + c.get("oneliner", "") + " " + "/".join(c.get("tags", []))
        score = len(keywords & _tokenize(text))
        scored.append((score, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    top_cards = scored[:5]

    context_parts = []
    for score, c in top_cards:
        full = full_map.get(c["id"], {})
        framework = _cap(full.get("framework", ""), 800)
        context_parts.append(f"### {c['id']}｜{c['name']}\n{c['oneliner']}\n\n核心框架：\n{framework}")
    context = "\n\n---\n\n".join(context_parts) or "（未检索到相关卡片）"

    prompt = (
        f"以下是从知识库中检索到的相关思维模型卡片：\n\n{context}\n\n"
        f"【用户问题】{question}\n\n"
        f"请基于以上知识库内容，给出综合分析和建议。"
    )
    messages = [
        {"role": "system", "content": "你是知识库问答助手。基于检索到的思维模型卡片内容回答用户问题。"},
        {"role": "user", "content": prompt}
    ]

    # 构建模型降级链：基线模型 → 所有非推理专家模型 → 路由模型
    baseline_model = cfg["roles"].get("baseline", "deepseek/deepseek-chat")
    models_to_try = [baseline_model]

    # 加入所有非推理的专家模型（扩大降级池）
    for em in cfg.get("expertModels", []):
        if em not in models_to_try and not _is_reasoning_model(em):
            models_to_try.append(em)

    # 加入路由模型（通常响应快）
    router_model = cfg["roles"].get("router", "")
    if router_model and router_model not in models_to_try and not _is_reasoning_model(router_model):
        models_to_try.append(router_model)

    # 兜底：如果以上全是推理模型，至少加一个专家模型
    if len(models_to_try) < 2:
        for em in cfg.get("expertModels", []):
            if em not in models_to_try:
                models_to_try.append(em)
                break

    last_err = None
    tried_count = 0
    for model in models_to_try[:5]:
        tried_count += 1
        try:
            r = LLM.chat("baseline", messages,
                         temperature=cfg.get("baselineTemp", 0.3), max_tokens=3000,
                         config=cfg, provider_model=model, timeout=60,
                         top_p=cfg.get("baselineTopP"))
            return r["content"], r
        except Exception as e:
            last_err = e
            continue

    return f"[基线调用失败] 已尝试 {tried_count} 个模型均失败。最后错误: {last_err}", None


def _call_info(r):
    if not r:
        return None
    return {"provider": r["provider"], "model": r["model"], "mock": r["mock"],
            "usage": r["usage"], "latency_ms": r["latency_ms"],
            "finish_reason": r.get("finish_reason", "")}


def run(question, on_event=None, run_baseline=True, config=None):
    cfg = config if config is not None else LLM.load_config()
    compact, full_map = _load()
    meta_cards = [c for c in compact if c["isMeta"]]
    app_cards = [c for c in compact if not c["isMeta"]]
    t0 = time.time()
    stage_log = []
    usage = {"calls": 0, "total_tokens": 0, "latency_ms": 0}

    def _emit(stage, data):
        stage_log.append({"stage": stage, "data": data})
        if on_event:
            on_event(stage, data)

    # 基线对比与主流程并行启动（基线仅需 question + 知识库，不依赖路由/专家结果）
    _baseline_holder = {"answer": None, "call": None}
    _baseline_thread = None
    if run_baseline:
        def _run_baseline():
            _baseline_holder["answer"], _baseline_holder["call"] = _baseline_rag(question, compact, full_map, cfg)
        _baseline_thread = threading.Thread(target=_run_baseline, daemon=True)
        _baseline_thread.start()

    # 阶段1 路由
    _emit("start", {"question": question, "metaCount": len(meta_cards)})
    enriched_meta, activated_meta, r1 = _stage_router(question, meta_cards, cfg, _emit)
    usage["calls"] += 1
    usage["total_tokens"] += r1["usage"]["prompt_tokens"] + r1["usage"]["completion_tokens"]
    usage["latency_ms"] += r1["latency_ms"]

    # 阶段2 提名（预过滤应用卡，减少 prompt 体积）
    filtered_apps = _filter_app_cards(question, activated_meta, app_cards)
    nominations, r2 = _stage_nominator(question, activated_meta, filtered_apps, cfg, _emit)
    if r2:
        usage["calls"] += 1
        usage["total_tokens"] += r2["usage"]["prompt_tokens"] + r2["usage"]["completion_tokens"]
        usage["latency_ms"] += r2["latency_ms"]
    nom_ids = {n["id"] for n in nominations}
    activated_apps = [dict(c, reason=n["reason"]) for c in app_cards if c["id"] in nom_ids for n in nominations if n["id"] == c["id"]]

    # 合并激活集（元卡 + 应用卡），按 maxActivated 截断（优先保留高分元卡）
    max_activated = cfg.get("maxActivated", 8)
    all_activated_raw = [
        {"id": m["id"], "name": m["name"], "oneliner": m["oneliner"], "_score": m.get("score", 0)}
        for m in activated_meta
    ] + [
        {"id": a["id"], "name": a["name"], "oneliner": a["oneliner"], "_score": 0}
        for a in activated_apps
    ]
    all_activated_raw.sort(key=lambda x: x["_score"], reverse=True)
    activated_all = [
        {"id": c["id"], "name": c["name"], "oneliner": c["oneliner"]}
        for c in all_activated_raw[:max_activated]
    ]

    # 阶段3 专家（多模型轮询）
    expert_models = cfg.get("expertModels", [])
    if not expert_models:
        expert_models = [cfg["roles"].get("expert", "deepseek/deepseek-chat")]
    proposals = _stage_experts(activated_all, full_map, question, cfg, _emit, expert_models=expert_models)
    for p in proposals:
        if p.get("call"):
            usage["calls"] += 1
            usage["total_tokens"] += p["call"]["usage"]["prompt_tokens"] + p["call"]["usage"]["completion_tokens"]
            usage["latency_ms"] += p["call"].get("latency_ms", 0)

    # 阶段4 汇编
    final_answer, r4 = _stage_aggregator(question, proposals, cfg, _emit)
    # 后处理：去除汇编输出开头的确认语（如"好的，汇总编辑"等）
    final_answer = _strip_preamble(final_answer)
    # 兜底：如果开头仍有非结构化文本，找到首个 markdown 标记截断
    first_struct = re.search(r'^(#{1,4}\s|\*\*[^*])', final_answer, re.MULTILINE)
    if first_struct and first_struct.start() > 0:
        preamble_check = final_answer[:first_struct.start()].strip()
        if len(preamble_check) < 100:
            final_answer = final_answer[first_struct.start():]
    usage["calls"] += 1
    usage["total_tokens"] += r4["usage"]["prompt_tokens"] + r4["usage"]["completion_tokens"]
    usage["latency_ms"] += r4["latency_ms"]

    # 等待基线完成（最多再等 120 秒，主流程已耗时一部分）
    baseline_answer, rb = (None, None)
    if _baseline_thread:
        _baseline_thread.join(timeout=120)
        baseline_answer = _baseline_holder["answer"]
        rb = _baseline_holder["call"]
        if rb:
            usage["calls"] += 1
            usage["total_tokens"] += rb["usage"]["prompt_tokens"] + rb["usage"]["completion_tokens"]
        if baseline_answer is None:
            baseline_answer = "[基线仍在执行或已超时]"

    total_ms = int((time.time() - t0) * 1000)
    result = {
        "question": question,
        "router": {"threshold": cfg.get("threshold", 6), "metaScores": enriched_meta},
        "activatedMeta": [{"id": m["id"], "name": m["name"], "score": m["score"], "reason": m["reason"]} for m in activated_meta],
        "activatedApps": [{"id": a["id"], "name": a["name"], "reason": a.get("reason", "")} for a in activated_apps],
        "expertProposals": [{"cardId": p["cardId"], "name": p["name"], "oneliner": p.get("oneliner", ""),
                             "content": p["content"], "model": p.get("model", "")} for p in proposals],
        "finalAnswer": final_answer,
        "baselineAnswer": baseline_answer,
        "usage": {**usage, "wall_ms": total_ms},
        "stageLog": stage_log,
        "mock": r1["mock"],
    }

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out_path = os.path.join(OUTPUT_DIR, f"{ts}.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    result["outputPath"] = out_path
    _emit("done", {"outputPath": out_path, "usage": result["usage"]})
    return result


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "我该不该辞职去创业？"
    res = run(q, on_event=lambda s, d: print(f"[{s}] {str(d)[:120]}"))
    print("\n=== 最终汇编 ===\n", res["finalAnswer"][:800])
    print("\n=== 基线 ===\n", (res["baselineAnswer"] or "")[:400])
    print("\nusage:", res["usage"])
