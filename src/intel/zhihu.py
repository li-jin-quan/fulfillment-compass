"""
知乎数据开放平台客户端。只用标准库, 默认 urllib。

官方文档（2026-12 读取, developer.zhihu.com 文档中心）要点：
  鉴权: 请求头 Authorization: Bearer <access_secret>; X-Request-Timestamp: 秒级 Unix 时间戳（与服务端相差不超过 10 分钟）;
        Content-Type: application/json
  知乎搜索  GET  https://developer.zhihu.com/api/v1/content/zhihu_search   Query(必填) Count(默认10, 最大10)
  全网搜索  GET  https://developer.zhihu.com/api/v1/content/global_search  Query(必填) Count(默认10, 最大20)
            两者响应: {"Code":0,"Message":"success","Data":{"HasMore":false,"Items":[Item...]}}
            Item: Title, ContentType, ContentID, ContentText(摘要, 全网搜索里高亮用 <em>), Url, CommentCount,
                  VoteUpCount, AuthorName, AuthorityLevel(字符串 "1"~"4"), EditTime ...
            错误码: 10001 参数错误 / 20001 鉴权失败 / 30001 频率限制 / 90001 内部错误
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
        snippet: str        # ContentText 去掉所有 HTML 标签（如 <em>）, 压缩空白, 超过 160 字截断并在末尾加 "…"
        votes: int
        comments: int
        authority: str      # AuthorityLevel 原样字符串, 没有就 ""
        content_type: str

    @dataclass
    class IntelResult:
        ok: bool
        source: str                 # "zhihu_search" | "global_search" | "zhida" | "snapshot" | "disabled"
        items: list[IntelItem]
        answer: str | None = None   # 直答的回答正文（去首尾空白, 超过 1200 字截断加 "…"）
        error: str | None = None    # None | "disabled" | "timeout" | "auth" | "rate_limited" | "bad_request"
                                    #      | "server" | "network" | "bad_response"
        fetched_at: float | None = None   # 结果取得的时间（快照里存的那个时间, 或本次请求的 clock()）
        query: str = ""

    class ZhihuClient:
        def __init__(self, secret: str | None = None, base: str = "https://developer.zhihu.com",
                     timeout: float = 4.0, transport=None, clock=time.time,
                     cache_ttl: float = 600.0, snapshot_path: str | None = None):
            secret 为 None 时读环境变量 ZHIHU_ACCESS_SECRET; 空串视为未配置。
        def enabled(self) -> bool
        def search(self, query: str, count: int = 5, source: str = "zhihu") -> IntelResult
            source="zhihu" -> zhihu_search（Count 夹到 1..10）; source="global" -> global_search（Count 夹到 1..20）;
            其他 source 值 -> ok=False, error="bad_request", 不发请求。
            query 去首尾空白; 空串 -> ok=False, error="bad_request", 不发请求; 超过 100 字符截断到 100。
            URL 用 urllib.parse.urlencode 拼 Query 和 Count（顺序 Query 在前）。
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
        JSON 里 Code: 10001 -> "bad_request", 20001 -> "auth", 30001 -> "rate_limited", 其他非 0 -> "server"
        直答 JSON 里有 error 对象: code 含 "auth"/"key"/"permission" -> "auth"; "rate" -> "rate_limited";
            type == "invalid_request_error" 或 code 含 "not_found"/"missing" -> "bad_request"; 其他 -> "server"

    缓存: 成功结果按 (接口, query, count 或 model) 缓存 cache_ttl 秒（用注入的 clock 判断过期）; 失败不缓存。线程安全。

    快照（现场断网兜底, 只存公开内容）：
        给了 snapshot_path 时, 每次 search/answer 成功都把结果写进这个 JSON 文件, 键是 "接口|query|count或model",
        值含 fetched_at 和结果内容; 写入要原子（先写临时文件再 os.replace）, 线程安全。
        之后同一个键请求失败（timeout / network / server / rate_limited / disabled）时, 如果快照里有,
        返回 ok=True, source="snapshot", 内容与 fetched_at 取自快照, error 仍记录这次失败的原因。
        auth 和 bad_request 不走快照（那是配置问题, 要让人看见）。
        快照文件不存在或损坏时当作空快照, 不抛异常。

    secret 不能出现在 repr(client)、repr(result)、任何 IntelResult 字段、快照文件里。
"""
import time
from dataclasses import dataclass, field


def urllib_transport(method, url, headers, body, timeout):
    raise NotImplementedError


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


@dataclass
class IntelResult:
    ok: bool
    source: str
    items: list = field(default_factory=list)
    answer: str = None
    error: str = None
    fetched_at: float = None
    query: str = ""


class ZhihuClient:
    def __init__(self, secret=None, base="https://developer.zhihu.com", timeout=4.0,
                 transport=None, clock=time.time, cache_ttl=600.0, snapshot_path=None):
        raise NotImplementedError

    def enabled(self) -> bool:
        raise NotImplementedError

    def search(self, query: str, count: int = 5, source: str = "zhihu") -> IntelResult:
        raise NotImplementedError

    def answer(self, question: str, model: str = "zhida-fast-1p5") -> IntelResult:
        raise NotImplementedError

    def quota(self) -> list:
        raise NotImplementedError
