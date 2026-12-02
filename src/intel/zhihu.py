"""
知乎数据开放平台客户端。只用标准库, 默认 urllib。

官方文档（2026-12 读取, developer.zhihu.com 文档中心）要点：
  鉴权: 请求头 Authorization: Bearer <access_secret>; X-Request-Timestamp: 秒级 Unix 时间戳（与服务端相差不超过 10 分钟）;
        Content-Type: application/json
  知乎搜索  GET  https://developer.zhihu.com/api/v1/content/zhihu_search   Query(必填) Count(默认10, 最大10)
            SortBy 可按编辑时间过滤。EditTime:none:(1750000000,) 保留该秒级时间戳及之后的结果和原排序。
  全网搜索  GET  https://developer.zhihu.com/api/v1/content/global_search  Query(必填) Count(默认10, 最大20)
            两者响应: {"Code":0,"Message":"success","Data":{"HasMore":false,"Items":[Item...]}}
            Item: Title, ContentType, ContentID, ContentText(摘要, 全网搜索里高亮用 <em>), Url, CommentCount,
                  VoteUpCount, AuthorName, AuthorityLevel(字符串 "1"~"4"), EditTime, AuthorBadgeText ...
  热榜      GET  https://developer.zhihu.com/api/v1/content/hot_list  Limit(1..30)
            Data: {Total, Items: [{Title, Url, ThumbnailUrl, Summary}]}，条目为问题和文章。
  问题推荐  GET  https://developer.zhihu.com/api/v1/user/question_recommendations  Query, Count(1..20)
            Data: {Items: [{Title, Url}]}
  问题回答  GET  https://developer.zhihu.com/api/v1/content/question_answers  QuestionUrl, Offset(≥0), Limit(1..50)
            Data: {Items: [{ContentType: "answer", ContentToken, Url, Summary}], Paging: {IsEnd, NextOffset, Totals}}
  问题发现  问题推荐和问题回答共享平台每日 100 次额度（未实名 10 次），按北京时间自然日计。
  直答      POST https://developer.zhihu.com/v1/chat/completions
            body {"model": "zhida-fast-1p5" | "zhida-thinking-1p5" | "zhida-agent", "messages": [...], "stream": false}
            响应 OpenAI 格式 choices[0].message.content; 错误 {"error": {"message","type","param","code"}}
  额度      GET  https://developer.zhihu.com/api/v1/quota  -> {"Code":0,"Data":[{"APIID","APIName","TotalQuota","TotalUsed","RemainingQuota"}]}

接口约定（实现必须遵守）：

    Transport = Callable[[str, str, dict, bytes | None, float], tuple[int, bytes]]
        (method, url, headers, body, timeout) -> (HTTP 状态码, 响应体)。
        非 2xx 也要返回状态码而不是抛异常; 超时抛 TimeoutError（或 socket.timeout）; 其他网络问题抛 OSError / URLError。
    def urllib_transport(method, url, headers, body, timeout) -> tuple[int, bytes]   # 默认实现

    @dataclass
    class IntelItem:
        title: str
        url: str
        author: str
        snippet: str        # 搜索取 ContentText，热榜和问题回答取 Summary。去标签、压缩空白，超过 160 字截断加 "…"
        votes: int
        comments: int
        authority: str      # AuthorityLevel 原样字符串, 没有就 ""
        content_type: str
        edited_at: int = 0  # 搜索的 EditTime，接受非负整数（排除 bool）或纯数字字符串
        badge: str = ""     # 搜索的 AuthorBadgeText，去标签、压缩空白，超过 40 字截断加 "…"
        body: str = ""      # 与 snippet 取同一原文，去标签、压缩空白，超过 600 字截断加 "…"
        question_url: str = ""  # 可识别时为 https://www.zhihu.com/question/<数字>

    @dataclass
    class IntelResult:
        ok: bool
        source: str                 # "zhihu_search" | "global_search" | "zhida" | "hot_list" | "question_recommendations"
                                    # | "question_answers" | "snapshot" | "disabled"
        items: list[IntelItem]
        answer: str | None = None   # 直答的回答正文（去首尾空白, 超过 1200 字截断加 "…"）
        error: str | None = None    # None | "disabled" | "timeout" | "auth" | "rate_limited" | "bad_request"
                                    #      | "server" | "network" | "bad_response"
        fetched_at: float | None = None   # 结果取得的时间（快照里存的那个时间, 或本次请求的 clock()）
        query: str = ""

    class ZhihuClient:
        def __init__(self, secret: str | None = None, base: str = "https://developer.zhihu.com",
                     timeout: float = 4.0, transport=None, clock=time.time,
                     cache_ttl: float = 600.0, snapshot_path: str | None = None,
                     discovery_ttl: float = 86400.0, discovery_daily_cap: int | None = None, discovery_reserve: int = 20):
            secret 为 None 时读环境变量 ZHIHU_ACCESS_SECRET; 空串视为未配置。
        def enabled(self) -> bool
        def search(self, query: str, count: int = 5, source: str = "zhihu", since: int | None = None) -> IntelResult
            source="zhihu" -> zhihu_search（Count 夹到 1..10）; source="global" -> global_search（Count 夹到 1..20）;
            其他 source 值 -> ok=False, error="bad_request", 不发请求。
            query 去首尾空白; 空串 -> ok=False, error="bad_request", 不发请求; 超过 100 字符截断到 100。
            URL 用 urllib.parse.urlencode 按顺序拼 Query、Count。知乎搜索传入非负整数 since（排除 bool）时追加 SortBy。
            无效 since 或全网搜索传入 since 时返回 bad_request。
        def hot_list(self, limit: int = 30) -> IntelResult
            Limit 夹到 1..30，query 为空，条目的 content_type 为 "hot"。
        def recommend_questions(self, query: str, count: int = 5) -> IntelResult
            query 规则同搜索，按顺序拼 Query、Count（夹到 1..20），条目的 content_type 为 "question"。
        def question_answers(self, question_url: str, limit: int = 10) -> IntelResult
            按顺序拼 QuestionUrl、Offset=0、Limit（夹到 1..20），只取第一页。query 和条目的 question_url
            都使用规范链接，条目的 content_type 为 "answer"。无效问题链接返回 bad_request。
        问题链接接受 http 或 https，主机名为 zhihu.com 或 www.zhihu.com（忽略大小写），路径以 /question/<数字> 段开头。
        规范化时仅保留数字 ID，去掉后续路径、查询参数和片段。Count 和 Limit 必须是整数（排除 bool）。
        def answer(self, question: str, model: str = "zhida-fast-1p5") -> IntelResult
            POST JSON {"model": model, "messages": [{"role": "user", "content": question}], "stream": false}
            （json.dumps(..., ensure_ascii=False).encode("utf-8")）。question 规则同 query（空串 bad_request, 截断 300 字）。
            成功: ok=True, source="zhida", answer=正文, items=[]。
        def quota(self) -> list[dict]
            成功返回 Data 列表, 任何失败返回 []。

    请求头: Authorization "Bearer <secret>"; X-Request-Timestamp str(int(clock())); Content-Type "application/json"。

    错误映射（任何情况都不抛异常, 返回 ok=False 的 IntelResult）：
        未配置 secret                          -> "disabled"（不调用 transport）
        TimeoutError / socket.timeout          -> "timeout"
        其他异常（OSError、URLError…）           -> "network"
        HTTP 401 / 403                         -> "auth"
        HTTP 429                               -> "rate_limited"
        HTTP 400 / 404 / 422                   -> "bad_request"
        HTTP >= 500                            -> "server"
        HTTP 2xx 但不是 JSON、或缺 Data/choices    -> "bad_response"
        JSON 里 Code: 10001 -> "bad_request", 20001 -> "auth", 30001/30002/30003 -> "rate_limited", 其他非 0 -> "server"
            30001 为频率限制，30002 为额外额度耗尽，30003 为风控拒绝。
        直答 JSON 里有 error 对象: code 含 "auth"/"key"/"permission" -> "auth"; "rate" -> "rate_limited";
            type == "invalid_request_error" 或 code 含 "not_found"/"missing" -> "bad_request"; 其他 -> "server"

    缓存: 成功结果按 (接口, query, option) 缓存。问题发现使用 discovery_ttl，其他结果接口使用 cache_ttl。
        用注入的 clock 判断过期，失败不缓存，线程安全。

    链接: 条目的 Url 只认 zhihu.com / www.zhihu.com / zhuanlan.zhihu.com 上的内容页（问题、回答、专栏文章、视频、想法）,
        统一成 https、去掉查询参数和锚点（跟踪参数不同的同一回答算同一个链接）; 别的主机、路径、协议一律置空。
        快照回放出来的条目同样规范化。
    时间窗: 带 since 的搜索, 不管结果来自接口、缓存还是快照, 返回前都丢掉编辑时间早于 since 的条目。

    每日上限: 每个客户端实例按北京时间自然日共用 discovery_daily_cap 次问题发现请求，默认取环境变量
        ZHIHU_DISCOVERY_CAP，没有时 80 次（实名账号官方额度 100 次; 未实名 10 次, 部署时把它调到 8 左右）。
        其中 min(discovery_reserve, 上限的 1/4) 次（默认 20）只留给问题推荐（用户点"生成经验帖"时用）, 自动读回答用不到。
        仅调用 transport 的请求计数，包括请求失败。日期按 int((clock() + 8*3600) // 86400) 计算，
        计数线程安全。当日已达本地上限时按 rate_limited 处理，可用快照兜底。

    快照（现场断网兜底, 只存公开内容）：
        给了 snapshot_path 时，结果接口成功后写入 JSON 文件。键是 "接口|query|option"：
        搜索使用 count，带 since 的知乎搜索使用 <count>/within:<N>d（N = 起点距现在的天数, 四舍五入）,
        这样同一天里预热的快照和缓存在下一秒仍能命中; 请求本身仍按精确的 since 过滤。直答使用 model。
        新接口的键为 hot_list||<limit>、question_recommendations|<query>|<count>、
        question_answers|<规范链接>|<limit>。
        值含 fetched_at 和结果内容; 写入要原子（先写临时文件再 os.replace）, 线程安全。
        之后同一个键请求失败（timeout / network / server / rate_limited / disabled）时, 如果快照里有,
        返回 ok=True, source="snapshot", 内容与 fetched_at 取自快照, error 仍记录这次失败的原因。
        auth 和 bad_request 不走快照（那是配置问题, 要让人看见）。
        旧快照缺少新增条目字段时使用默认值，条目字段类型错误时丢弃该快照结果。
        快照文件不存在或损坏时当作空快照, 不抛异常。

    secret 不能出现在 repr(client)、repr(result)、任何 IntelResult 字段、快照文件里。
"""
import json
import math
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser


Transport = Callable[[str, str, dict, bytes | None, float], tuple[int, bytes]]

_HTTP_ERRORS = {
    400: "bad_request",
    401: "auth",
    403: "auth",
    404: "bad_request",
    422: "bad_request",
    429: "rate_limited",
}
_API_ERRORS = {
    10001: "bad_request",
    20001: "auth",
    30001: "rate_limited",
    30002: "rate_limited",
    30003: "rate_limited",
}
_LIST_ITEM_TYPES = {
    "hot_list": "hot",
    "question_recommendations": "question",
    "question_answers": "answer",
}
_DISCOVERY_ENDPOINTS = {"question_recommendations", "question_answers"}
_ZHIHU_HOSTS = {"zhihu.com", "www.zhihu.com", "zhuanlan.zhihu.com"}
_ZHIHU_PATH = re.compile(r"/(?:question/\d+(?:/answer/\d+)?|answer/\d+|zvideo/\d+|pin/\d+)")
_ZHUANLAN_PATH = re.compile(r"/p/\d+")
_SNAPSHOT_ERRORS = {"timeout", "network", "server", "rate_limited", "disabled"}
_SNAPSHOT_LOCK = threading.Lock()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urllib_transport(method, url, headers, body, timeout) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    authorization = request.get_header("Authorization", "")
    try:
        authorization.encode("latin-1")
    except UnicodeEncodeError:
        raise ValueError("Invalid Authorization header") from None
    if "\r" in authorization or "\n" in authorization:
        raise ValueError("Invalid Authorization header")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        try:
            response = opener.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return response.getcode(), response.read()
    except urllib.error.URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise error.reason from None
        raise


@dataclass
class IntelItem:
    title: str
    url: str
    author: str
    snippet: str
    votes: int
    comments: int
    authority: str
    content_type: str
    edited_at: int = 0
    badge: str = ""
    body: str = ""
    question_url: str = ""


@dataclass
class IntelResult:
    ok: bool
    source: str
    items: list[IntelItem] = field(default_factory=list)
    answer: str | None = None
    error: str | None = None
    fetched_at: float | None = None
    query: str = ""


class _RequestFailure(Exception):
    pass


def _reject_json_constant(_):
    raise ValueError("Invalid JSON number")


class _SnippetParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _truncate(text, limit):
    return text[:limit] + "…" if len(text) > limit else text


def _count(value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    return 0


def _edit_time(value):
    if type(value) is int:
        return max(value, 0)
    if isinstance(value, str) and value.isdecimal():
        return _count(value)
    return 0


def _check_answer_error(error):
    if not isinstance(error, dict):
        return
    code = error.get("code")
    code = code.lower() if isinstance(code, str) else ""
    if any(part in code for part in ("auth", "key", "permission")):
        raise _RequestFailure("auth")
    if "rate" in code:
        raise _RequestFailure("rate_limited")
    if error.get("type") == "invalid_request_error" or "not_found" in code or "missing" in code:
        raise _RequestFailure("bad_request")
    raise _RequestFailure("server")


class ZhihuClient:
    def __init__(self, secret: str | None = None, base: str = "https://developer.zhihu.com",
                 timeout: float = 4.0, transport=None, clock=time.time,
                 cache_ttl: float = 600.0, snapshot_path: str | None = None,
                 discovery_ttl: float = 86400.0, discovery_daily_cap: int | None = None, discovery_reserve: int = 20):
        self._secret = os.environ.get("ZHIHU_ACCESS_SECRET", "") if secret is None else secret
        self._base = base
        self._timeout = timeout
        self._transport = urllib_transport if transport is None else transport
        self._clock = clock
        self._cache_ttl = cache_ttl
        self._cache = {}
        self._cache_lock = threading.Lock()
        self._snapshot_path = snapshot_path
        self._discovery_ttl = discovery_ttl
        if discovery_daily_cap is None:
            try:
                discovery_daily_cap = int(os.environ.get("ZHIHU_DISCOVERY_CAP") or 80)
            except ValueError:
                discovery_daily_cap = 80
        self._discovery_cap = discovery_daily_cap
        self._discovery_reserve = discovery_reserve
        self._discovery_calls = {}

    def __repr__(self):
        return f"ZhihuClient(enabled={self.enabled()})"

    def enabled(self) -> bool:
        return bool(self._secret)

    def search(self, query: str, count: int = 5, source: str = "zhihu", since: int | None = None) -> IntelResult:
        query = self._public_text(query).strip()[:100]
        if source == "zhihu":
            endpoint, max_count = "zhihu_search", 10
        elif source == "global":
            endpoint, max_count = "global_search", 20
        else:
            return IntelResult(False, "zhihu_search", error="bad_request", query=query)

        if not query or not isinstance(count, int) or isinstance(count, bool):
            return IntelResult(False, endpoint, error="bad_request", query=query)
        count = min(max(count, 1), max_count)
        option = count
        params = {"Query": query, "Count": count}
        try:
            if since is not None:
                if source != "zhihu" or not isinstance(since, int) or isinstance(since, bool) or since < 0:
                    return IntelResult(False, endpoint, error="bad_request", query=query)
                params["SortBy"] = f"EditTime:none:({since},)"
                days = max(0, round((float(self._clock()) - since) / 86400))
                option = f"{count}/within:{days}d"
            encoded = urllib.parse.urlencode(params)
        except ValueError:
            return IntelResult(False, endpoint, error="bad_request", query=query)
        result = self._lookup((endpoint, query, option), "GET", f"/api/v1/content/{endpoint}?{encoded}")
        if since is not None and result.ok:
            # 缓存和快照的键是"近 N 天", 命中的可能是稍早取的结果: 按这次的起点再筛一遍
            result.items = [it for it in result.items if not it.edited_at or it.edited_at >= since]
        return result

    def hot_list(self, limit: int = 30) -> IntelResult:
        endpoint = "hot_list"
        if not isinstance(limit, int) or isinstance(limit, bool):
            return IntelResult(False, endpoint, error="bad_request")
        limit = min(max(limit, 1), 30)
        params = urllib.parse.urlencode({"Limit": limit})
        return self._lookup((endpoint, "", limit), "GET", f"/api/v1/content/{endpoint}?{params}")

    def recommend_questions(self, query: str, count: int = 5) -> IntelResult:
        endpoint = "question_recommendations"
        query = self._public_text(query).strip()[:100]
        if not query or not isinstance(count, int) or isinstance(count, bool):
            return IntelResult(False, endpoint, error="bad_request", query=query)
        count = min(max(count, 1), 20)
        try:
            params = urllib.parse.urlencode({"Query": query, "Count": count})
        except UnicodeError:
            return IntelResult(False, endpoint, error="bad_request", query=query)
        return self._lookup((endpoint, query, count), "GET", f"/api/v1/user/{endpoint}?{params}")

    def question_answers(self, question_url: str, limit: int = 10) -> IntelResult:
        endpoint = "question_answers"
        query = self._question_url(question_url)
        if not query or not isinstance(limit, int) or isinstance(limit, bool):
            return IntelResult(False, endpoint, error="bad_request", query=query)
        limit = min(max(limit, 1), 20)
        params = urllib.parse.urlencode({"QuestionUrl": query, "Offset": 0, "Limit": limit})
        return self._lookup((endpoint, query, limit), "GET", f"/api/v1/content/{endpoint}?{params}")

    def answer(self, question: str, model: str = "zhida-fast-1p5") -> IntelResult:
        question = self._public_text(question).strip()[:300]
        if not question or not isinstance(model, str) or self._has_secret(model):
            return IntelResult(False, "zhida", error="bad_request", query=question)
        request = {
            "model": model,
            "messages": [{"role": "user", "content": question}],
            "stream": False,
        }
        try:
            body = json.dumps(request, ensure_ascii=False).encode("utf-8")
        except UnicodeError:
            return IntelResult(False, "zhida", error="bad_request", query=question)
        return self._lookup(("zhida", question, model), "POST", "/v1/chat/completions", body)

    def quota(self) -> list[dict]:
        if not self.enabled():
            return []
        try:
            data = self._request("GET", "/api/v1/quota", None, self._clock())["Data"]
            if isinstance(data, list) and all(isinstance(row, dict) for row in data):
                if not self._has_secret(json.dumps(data, ensure_ascii=False)):
                    return data
        except Exception:
            pass
        return []

    def _has_secret(self, text):
        return bool(self._secret and self._secret in text)

    def _public_text(self, value):
        return value if isinstance(value, str) and not self._has_secret(value) else ""

    def _question_url(self, value):
        try:
            url = urllib.parse.urlsplit(self._public_text(value))
        except ValueError:
            return ""
        if url.scheme not in ("http", "https") or url.hostname not in ("zhihu.com", "www.zhihu.com"):
            return ""
        match = re.match(r"/question/([0-9]+)(?:/|$)", url.path)
        if match is None:
            return ""
        return self._public_text(f"https://www.zhihu.com/question/{match[1]}")

    def _canonical_url(self, value):
        try:
            url = urllib.parse.urlsplit(self._public_text(value))
            port = url.port
        except ValueError:
            return ""
        host = (url.hostname or "").lower()
        path = (url.path or "").rstrip("/")
        allowed = _ZHUANLAN_PATH if host == "zhuanlan.zhihu.com" else _ZHIHU_PATH
        if url.scheme not in ("http", "https") or host not in _ZHIHU_HOSTS or port not in (None, 80, 443) \
                or url.username or url.password or not allowed.fullmatch(path):
            return ""
        host = "zhuanlan.zhihu.com" if host == "zhuanlan.zhihu.com" else "www.zhihu.com"
        return self._public_text(f"https://{host}{path}")

    def _request(self, method, path, body, now, *, discovery=None):
        headers = {
            "Authorization": f"Bearer {self._secret}",
            "X-Request-Timestamp": str(int(now)),
            "Content-Type": "application/json",
        }
        url = self._base.rstrip("/") + path
        if discovery is not None:
            day = int((now + 8 * 3600) // 86400)
            with self._cache_lock:
                calls = self._discovery_calls.get(day, 0)
                if calls >= discovery:
                    raise _RequestFailure("rate_limited")
                self._discovery_calls[day] = calls + 1
        status, raw = self._transport(method, url, headers, body, self._timeout)
        if not isinstance(status, int):
            raise _RequestFailure("bad_response")
        if status >= 500:
            raise _RequestFailure("server")
        if not 200 <= status < 300:
            raise _RequestFailure(_HTTP_ERRORS.get(status, "bad_response"))
        try:
            payload = json.loads(raw, parse_constant=_reject_json_constant)
        except (ValueError, TypeError, RecursionError):
            raise _RequestFailure("bad_response") from None
        if not isinstance(payload, dict):
            raise _RequestFailure("bad_response")
        code = payload.get("Code", 0)
        if type(code) is not int:
            raise _RequestFailure("bad_response")
        if code:
            raise _RequestFailure(_API_ERRORS.get(code, "server"))
        return payload

    def _lookup(self, key, method, path, body=None):
        endpoint, query, _ = key
        discovery = endpoint in _DISCOVERY_ENDPOINTS
        ttl = self._discovery_ttl if discovery else self._cache_ttl
        try:
            if not self.enabled():
                raise _RequestFailure("disabled")
            now = self._clock()
            with self._cache_lock:
                cached = self._cache.get(key)
                if cached is not None and now - cached.fetched_at >= ttl:
                    del self._cache[key]
                    cached = None

            if cached is not None:
                result = deepcopy(cached)
            else:
                limit = None
                if discovery:
                    reserve = min(self._discovery_reserve, self._discovery_cap // 4)
                    limit = self._discovery_cap - (reserve if endpoint == "question_answers" else 0)
                payload = self._request(method, path, body, now, discovery=limit)
                result = self._parse_result(endpoint, query, payload)
                if ttl > 0:
                    with self._cache_lock:
                        self._cache[key] = deepcopy(result)
        except Exception as error:
            if isinstance(error, _RequestFailure):
                reason = error.args[0]
            else:
                cause = error.reason if isinstance(error, urllib.error.URLError) else error
                reason = "timeout" if isinstance(cause, TimeoutError) else "network"
            if reason in _SNAPSHOT_ERRORS:
                fallback = self._restore_snapshot(key, reason)
                if fallback is not None:
                    return fallback
            source = "disabled" if reason == "disabled" else endpoint
            return IntelResult(False, source, error=reason, query=query)

        self._save_snapshot(key, result)
        return result

    def _parse_result(self, endpoint, query, payload):
        try:
            if endpoint == "zhida":
                _check_answer_error(payload.get("error"))
                choices = payload["choices"]
                if not isinstance(choices, list):
                    raise _RequestFailure("bad_response")
                content = choices[0]["message"]["content"]
                if not isinstance(content, str):
                    raise _RequestFailure("bad_response")
                answer = self._public_text(_truncate(self._public_text(content).strip(), 1200))
                items = []
            else:
                raw_items = payload["Data"]["Items"]
                if not isinstance(raw_items, list) or not all(isinstance(item, dict) for item in raw_items):
                    raise _RequestFailure("bad_response")
                content_type = _LIST_ITEM_TYPES.get(endpoint)
                if content_type is None:
                    items = [self._parse_item(item) for item in raw_items]
                else:
                    items = [self._parse_list_item(item, content_type, query) for item in raw_items]
                answer = None
        except (KeyError, IndexError, TypeError):
            raise _RequestFailure("bad_response") from None
        fetched_at = float(self._clock())
        if not math.isfinite(fetched_at):
            raise _RequestFailure("network")
        return IntelResult(True, endpoint, items, answer, fetched_at=fetched_at, query=query)

    def _plain_text(self, value):
        parser = _SnippetParser()
        try:
            parser.feed(self._public_text(value))
            parser.close()
        except AssertionError:
            # HTMLParser can reject malformed declarations.
            raise _RequestFailure("bad_response") from None
        return self._public_text(" ".join("".join(parser.parts).split()))

    def _parse_item(self, item):
        text = self._plain_text(item.get("ContentText"))
        try:
            badge = self._plain_text(item.get("AuthorBadgeText"))
        except _RequestFailure:
            badge = ""
        url = self._canonical_url(item.get("Url"))
        edited_at = item.get("EditTime")
        if isinstance(edited_at, str):
            edited_at = self._public_text(edited_at)
        return IntelItem(
            title=self._public_text(item.get("Title")),
            url=url,
            author=self._public_text(item.get("AuthorName")),
            snippet=self._public_text(_truncate(text, 160)),
            votes=_count(item.get("VoteUpCount")),
            comments=_count(item.get("CommentCount")),
            authority=self._public_text(item.get("AuthorityLevel")),
            content_type=self._public_text(item.get("ContentType")),
            edited_at=_edit_time(edited_at),
            badge=self._public_text(_truncate(badge, 40)),
            body=self._public_text(_truncate(text, 600)),
            question_url=self._question_url(url),
        )

    def _parse_list_item(self, item, content_type, query):
        url = self._canonical_url(item.get("Url"))
        title = "" if content_type == "answer" else self._public_text(item.get("Title"))
        summary = "" if content_type == "question" else self._plain_text(item.get("Summary"))
        question_url = query if content_type == "answer" else self._question_url(url)
        return IntelItem(
            title=title,
            url=url,
            author="",
            snippet=self._public_text(_truncate(summary, 160)),
            votes=0,
            comments=0,
            authority="",
            content_type=self._public_text(content_type),
            body=self._public_text(_truncate(summary, 600)),
            question_url=question_url,
        )

    def _read_snapshots(self):
        try:
            with open(self._snapshot_path, encoding="utf-8") as file:
                raw = file.read()
            if self._has_secret(raw):
                return {}
            entries = json.loads(raw, parse_constant=_reject_json_constant)
            return entries if isinstance(entries, dict) else {}
        except (OSError, ValueError, TypeError, RecursionError):
            return {}

    def _restore_snapshot(self, key, reason):
        if not self._snapshot_path:
            return None
        endpoint, query, option = key
        with _SNAPSHOT_LOCK:
            entry = self._read_snapshots().get(f"{endpoint}|{query}|{option}")
        if not isinstance(entry, dict) or entry.get("query", query) != query:
            return None
        try:
            fetched_at, raw_items, answer = entry["fetched_at"], entry["items"], entry.get("answer")
            if type(fetched_at) not in (int, float) or not math.isfinite(fetched_at):
                return None
            if not isinstance(raw_items, list):
                return None
            if endpoint == "zhida" and (raw_items or not isinstance(answer, str)):
                return None
            if endpoint != "zhida" and answer is not None:
                return None
            items = []
            for raw in raw_items:
                item = IntelItem(**raw)
                for name, value in vars(item).items():
                    if type(value) is not IntelItem.__annotations__[name]:
                        return None
                    if isinstance(value, str):
                        setattr(item, name, self._public_text(value))
                # 旧快照里的链接可能还带跟踪参数, 或者不是知乎的: 回放时一样规范化
                item.url = self._canonical_url(item.url)
                if item.question_url:
                    item.question_url = self._question_url(item.question_url)
                items.append(item)
        except (KeyError, TypeError, OverflowError):
            return None
        if answer is not None:
            answer = self._public_text(answer)
        return IntelResult(True, "snapshot", items, answer, reason, fetched_at, query)

    def _save_snapshot(self, key, result):
        if not self._snapshot_path:
            return
        endpoint, query, option = key
        snapshot_key = f"{endpoint}|{query}|{option}"
        with _SNAPSHOT_LOCK:
            temp_path = None
            try:
                entries = self._read_snapshots()
                previous = entries.get(snapshot_key)
                if isinstance(previous, dict) and previous.get("query", query) == query:
                    previous_time = previous.get("fetched_at")
                    if type(previous_time) in (int, float) and previous_time > result.fetched_at:
                        return
                entries[snapshot_key] = asdict(result)
                raw = json.dumps(entries, ensure_ascii=False, allow_nan=False)
                if self._has_secret(raw):
                    return
                directory = os.path.dirname(os.path.abspath(self._snapshot_path))
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
                    temp_path = file.name
                    file.write(raw)
                os.replace(temp_path, self._snapshot_path)
                temp_path = None
            except (OSError, ValueError, TypeError, RecursionError):
                pass
            finally:
                if temp_path is not None:
                    try:
                        os.unlink(temp_path)
                    except OSError:
                        pass
