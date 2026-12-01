"""
LLM 客户端: 一个极简的 OpenAI 兼容接口调用器, 故意不装 SDK。

用环境变量配:
  LLM_API_KEY   必填, 不填就当 LLM 不存在, 所有模块自动走兜底
  LLM_BASE_URL  默认 https://api.deepseek.com/v1 , 换别家只改这里
  LLM_MODEL     默认 deepseek-chat

为什么用 urllib 不用 openai 包: 少一个依赖, 谁拉下来都能跑, 也不会有
SDK 版本地狱。报错一律返回 None, 让上层自己决定怎么降级。
"""
import hashlib
import json
import os
import socket
import urllib.error
import urllib.request

from src import guard

DEFAULT_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
TIMEOUT = 60


def enabled() -> bool:
    return bool(os.environ.get("LLM_API_KEY"))


def chat(messages: list, force_json: bool = True, temperature: float = 0.2):
    """发一轮对话, 成功返回文本, 任何失败返回 None (上层好降级)。"""
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return None
    if not guard.take_llm_slot():
        return None  # 今天的额度用完了, 让上层走本地规则
    base = os.environ.get("LLM_BASE_URL", DEFAULT_BASE).rstrip("/")
    model = os.environ.get("LLM_MODEL", DEFAULT_MODEL)
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if force_json:
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "User-Agent": "fulfillment-compass",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
    except Exception:
        return None


def chat_json(messages: list, temperature: float = 0.2):
    """要 JSON 的场合用这个, 解析失败也返回 None。同一份输入只问一次模型。"""
    model = os.environ.get("LLM_MODEL", DEFAULT_MODEL)
    ck = guard.cache_key("chat", json.dumps(messages, sort_keys=True, ensure_ascii=False)
                         + "|" + model + "|" + str(temperature))
    hit = guard.cache_get(ck)
    if hit is not None:
        return hit
    text = chat(messages, force_json=True, temperature=temperature)
    if text is None:
        return None
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        return None
    guard.cache_set(ck, result)
    return result


class LLMError(Exception):
    """一次模型调用失败。kind: disabled / budget / timeout / http / bad_response / tools_unsupported。"""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


def model_name() -> str:
    return os.environ.get("LLM_MODEL", DEFAULT_MODEL)


def chat_raw(payload: dict, timeout: float = TIMEOUT) -> dict:
    """发一个已经过出站口检查的完整请求体, 返回 choices[0].message（dict）。失败抛 LLMError。
    调用方负责先把 payload 交给 EgressGate.check —— 这里不再做任何拼接。"""
    key = os.environ.get("LLM_API_KEY")
    if not key:
        raise LLMError("disabled")
    if not guard.take_llm_slot():
        raise LLMError("budget", "今日模型额度已用完")
    base = os.environ.get("LLM_BASE_URL", DEFAULT_BASE).rstrip("/")
    body = dict(payload)
    body.setdefault("model", model_name())
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json",
                 "User-Agent": "fulfillment-compass"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            msg = ""
        if e.code in (400, 422) and "tool" in msg.lower():
            raise LLMError("tools_unsupported", msg)
        raise LLMError("http", f"{e.code} {msg}")
    except (TimeoutError, socket.timeout):
        raise LLMError("timeout")
    except Exception as e:  # noqa: BLE001
        raise LLMError("http", type(e).__name__)
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise LLMError("bad_response", str(data)[:200])


def vision_json(image_bytes: bytes, mime: str, prompt: str, temperature: float = 0.1):
    """
    图片报关资料 (截图/拍照的发票) 走多模态模型理解。
    用 OpenAI 兼容的 image_url + base64 格式, 支持换任意视觉模型。
    模型从 LLM_VISION_MODEL 读; 没配就退回 LLM_MODEL; 都没有就返回 None 让上层降级。
    """
    key = os.environ.get("LLM_API_KEY")
    if not key:
        return None
    model = os.environ.get("LLM_VISION_MODEL") or os.environ.get("LLM_MODEL", DEFAULT_MODEL)
    ck = guard.cache_key("vision", hashlib.sha256(image_bytes).hexdigest()
                         + "|" + prompt + "|" + model)
    hit = guard.cache_get(ck)
    if hit is not None:
        return hit
    if not guard.take_llm_slot():
        return None
    base = os.environ.get("LLM_BASE_URL", DEFAULT_BASE).rstrip("/")
    import base64 as _b64
    data_uri = "data:%s;base64,%s" % (mime, _b64.b64encode(image_bytes).decode("ascii"))
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": data_uri}},
        ]}],
        "temperature": temperature,
    }
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "User-Agent": "fulfillment-compass",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
            text = data["choices"][0]["message"]["content"]
            result = json.loads(text)
            guard.cache_set(ck, result)
            return result
    except Exception:
        return None
