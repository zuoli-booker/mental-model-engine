# -*- coding: utf-8 -*-
"""llm_client.py — 厂商无关 OpenAI 兼容客户端（魔搭 / DeepSeek / 硅基流动）。
按角色路由到不同 provider/model；记录 token 与耗时。
当 provider 的 api_key 为空时自动走 mock 模式，便于无 key 时验收流程。
"""
import copy
import json
import os
import time
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "..", "config.json")

_cache = {"config": None}


def load_config():
    if _cache["config"] is None:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            _cache["config"] = json.load(fh)
    return _cache["config"]


def _resolve_role(role, cfg=None):
    """role → (provider_name, model_name)。roles 值格式 'provider/model'。"""
    if cfg is None:
        cfg = load_config()
    val = cfg["roles"].get(role) or cfg["roles"].get("expert")
    if "/" not in val:
        raise ValueError(f"roles.{role} 格式应为 'provider/model'，当前: {val}")
    provider, model = val.split("/", 1)
    return provider, model


def _is_mock(provider, cfg=None):
    if cfg is None:
        cfg = load_config()
    return not cfg["providers"].get(provider, {}).get("api_key")


def _extract_json(text):
    """从模型输出里稳健提取首个 JSON 对象（兼容包裹在 ```json 或多余文字中）。"""
    s = text.strip()
    if s.startswith("```"):
        s = re_strip_fence(s)
    try:
        return json.loads(s)
    except Exception:
        pass
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(s[start:i + 1])
                except Exception:
                    return None
    return None


def re_strip_fence(s):
    s = s.replace("```json", "```").replace("```JSON", "```")
    if "```" in s:
        parts = s.split("```")
        if len(parts) >= 3:
            return parts[1].strip()
    return s


def _mock_response(role, messages, temperature):
    """无 key 时的确定性 mock，用于流程验收。"""
    content = _messages_text(messages)
    now = "[MOCK]"
    if role == "router":
        return {"scores": [
            {"id": "M001", "score": 8, "reason": "mock：决策偏误类问题，系统1/2 高度相关"},
            {"id": "M031", "score": 7, "reason": "mock：涉及判断误差，偏差与噪声相关"},
            {"id": "M126", "score": 6, "reason": "mock：需多模型视角，多元思维模型相关"},
            {"id": "M051", "score": 3, "reason": "mock：风险共担关联弱"},
            {"id": "M135", "score": 2, "reason": "mock：反脆弱关联弱"},
        ]}
    if role == "nominator":
        return {"nominations": [
            {"id": "M007", "reason": "mock：锚定效应切题"},
            {"id": "M022", "reason": "mock：损失厌恶切题"},
            {"id": "M015", "reason": "mock：叙事谬误相关"},
        ]}
    if role == "aggregator":
        return ("## 综合方案（MOCK 汇编）\n\n"
                "本回答为 mock 模式产出，用于验证汇编流程。当 config.json 填入真实 api_key 后，"
                "此处将输出经去重、整合、标注来源的综合方案。\n\n"
                "涉及卡片：见上方各专家提案。")
    # expert
    return (f"### {now} 专家视角\n\n"
            f"这是 mock 模式下针对问题的专家提案，验证专家阶段已触发。"
            f"填入真实 key 后，将基于本卡完整内容产出有视角分化的方案。\n\n问题摘要：{content[:40]}")


def _messages_text(messages):
    return " ".join(m.get("content", "")[:60] for m in messages)


def chat(role, messages, temperature=0.7, max_tokens=1500, json_mode=False, config=None, provider_model=None, timeout=120, top_p=None):
    """调用 LLM。返回 dict: {content, provider, model, mock, usage, latency_ms, reasoning_content, finish_reason}。
    json_mode=True 时额外返回 parsed(JSON 对象或 None)。
    config 不为 None 时使用传入配置，否则读 config.json。
    provider_model 为 "provider/model" 字符串时，直接使用该模型，跳过 role 解析。
    timeout 为 urllib 请求超时秒数，默认 120s。
    top_p 为核采样参数，None 时不发送该字段。
    """
    cfg = config if config is not None else load_config()
    if provider_model:
        if "/" not in provider_model:
            raise ValueError(f"provider_model 格式应为 'provider/model'，当前: {provider_model}")
        provider, model = provider_model.split("/", 1)
    else:
        provider, model = _resolve_role(role, cfg)
    t0 = time.time()

    if _is_mock(provider, cfg):
        out = _mock_response(role, messages, temperature)
        latency = int((time.time() - t0) * 1000)
        if json_mode:
            return {"content": json.dumps(out, ensure_ascii=False), "parsed": out,
                    "provider": provider, "model": model, "mock": True,
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0}, "latency_ms": latency,
                    "reasoning_content": "", "finish_reason": "stop"}
        content = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=2)
        return {"content": content, "provider": provider, "model": model, "mock": True,
                "usage": {"prompt_tokens": 0, "completion_tokens": 0}, "latency_ms": latency,
                "reasoning_content": "", "finish_reason": "stop"}

    base_url = cfg["providers"][provider]["base_url"].rstrip("/")
    api_key = cfg["providers"][provider]["api_key"]
    url = base_url + "/chat/completions"
    # provider 侧 max_tokens 钳制：避免 provider 在更低阈值截断
    provider_caps = cfg.get("providerMaxTokens", {})
    model_cap = provider_caps.get(f"{provider}/{model}")
    if model_cap and max_tokens > model_cap:
        max_tokens = model_cap
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if top_p is not None:
        body["top_p"] = top_p
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body_txt = e.read().decode("utf-8", "ignore")[:500]
        raise RuntimeError(f"LLM 调用失败 [{provider}/{model}] HTTP {e.code}: {body_txt}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"LLM 网络错误 [{provider}/{model}]: {e.reason}") from None

    latency = int((time.time() - t0) * 1000)
    msg = raw["choices"][0]["message"]
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or ""
    # content 为空时，fallback 到 reasoning_content（思考模式模型可能将全部输出放在此处）
    if not content and reasoning:
        content = reasoning
    finish_reason = raw["choices"][0].get("finish_reason", "")
    usage = raw.get("usage", {})
    result = {
        "content": content, "provider": provider, "model": model, "mock": False,
        "usage": {"prompt_tokens": usage.get("prompt_tokens", 0),
                  "completion_tokens": usage.get("completion_tokens", 0)},
        "latency_ms": latency,
        "reasoning_content": reasoning,
        "finish_reason": finish_reason,
    }
    if json_mode:
        result["parsed"] = _extract_json(content)
    return result


def merge_config(base, override):
    """将 override 中的非空字段合并到 base 上，返回新 dict（不修改原对象）。"""
    if not override:
        return base
    merged = copy.deepcopy(base)
    for pname, pconf in (override.get("providers") or {}).items():
        if pname not in merged.get("providers", {}):
            merged["providers"][pname] = {"base_url": "", "api_key": "", "models": []}
        if pconf.get("base_url"):
            merged["providers"][pname]["base_url"] = pconf["base_url"]
        if pconf.get("api_key"):
            merged["providers"][pname]["api_key"] = pconf["api_key"]
        if pconf.get("models"):
            merged["providers"][pname]["models"] = pconf["models"]
    for rname, rval in (override.get("roles") or {}).items():
        if rval:
            merged["roles"][rname] = rval
    if override.get("expertModels"):
        merged["expertModels"] = override["expertModels"]
    return merged


def test_connection(base_url, api_key, model):
    """向指定 provider 发送最小化请求，验证连通性。返回 {ok, latency_ms, error, reply}。"""
    t0 = time.time()
    url = base_url.rstrip("/") + "/chat/completions"
    body = {"model": model, "messages": [{"role": "user", "content": "Hi"}], "max_tokens": 5}
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        latency = int((time.time() - t0) * 1000)
        reply = raw["choices"][0]["message"]["content"] if raw.get("choices") else ""
        return {"ok": True, "latency_ms": latency, "error": "", "reply": reply}
    except urllib.error.HTTPError as e:
        latency = int((time.time() - t0) * 1000)
        body_txt = e.read().decode("utf-8", "ignore")[:300]
        return {"ok": False, "latency_ms": latency, "error": f"HTTP {e.code}: {body_txt}", "reply": ""}
    except urllib.error.URLError as e:
        latency = int((time.time() - t0) * 1000)
        return {"ok": False, "latency_ms": latency, "error": f"网络错误: {e.reason}", "reply": ""}
    except Exception as e:
        latency = int((time.time() - t0) * 1000)
        return {"ok": False, "latency_ms": latency, "error": str(e), "reply": ""}


if __name__ == "__main__":
    # 自检：尝试 router 角色一次
    r = chat("router", [{"role": "user", "content": "测试"}], temperature=0.2, json_mode=True)
    print("mock" if r["mock"] else "real", r["provider"], r["model"], r.get("parsed"))
