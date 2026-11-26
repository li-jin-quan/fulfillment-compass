"""
LLM 客户端: 一个极简的 OpenAI 兼容接口调用器, 故意不装 SDK。

用环境变量配:
  LLM_API_KEY   必填, 不填就当 LLM 不存在, 所有模块自动走兜底
  LLM_BASE_URL  默认 https://api.deepseek.com/v1 , 换别家只改这里
  LLM_MODEL     默认 deepseek-chat

为什么用 urllib 不用 openai 包: 少一个依赖, 谁拉下来都能跑, 也不会有
SDK 版本地狱。报错一律返回 None, 让上层自己决定怎么降级。
"""
import json
import os
import urllib.request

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
    """要 JSON 的场合用这个, 解析失败也返回 None。"""
    text = chat(messages, force_json=True, temperature=temperature)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None
