"""
知乎开放平台客户端验收测试。全部用假网络层, 不联网、不需要真密钥。

用法（项目根目录）：
    python tests/test_zhihu.py
"""
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.intel import zhihu  # noqa: E402

PASSED, FAILED = [], []
SECRET = "zh-SECRET-abc123456"


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


class Clock:
    def __init__(self, t=1764547200.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeTransport:
    """按顺序返回预设响应; 记录每次调用。响应可以是 (status, body) 或要抛的异常。"""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body, "timeout": timeout})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, BaseException):
            raise r
        return r


def ok_body(items):
    return json.dumps({"Code": 0, "Message": "success",
                       "Data": {"HasMore": False, "SearchHashId": "1", "Items": items}},
                      ensure_ascii=False).encode("utf-8")


ITEM = {"Title": "蓝牙耳机发美国 FCC 认证踩坑", "ContentType": "Answer", "ContentID": "1",
        "ContentText": "先说结论：<em>FCC ID</em> 必须提前办，" + "清关细节" * 60,
        "Url": "https://www.zhihu.com/answer/1?utm_medium=openapi_platform", "CommentCount": 12,
        "VoteUpCount": 345, "AuthorName": "跨境老兵", "AuthorityLevel": "3", "EditTime": 1760000000}

print("[1] 未配置")
os.environ.pop("ZHIHU_ACCESS_SECRET", None)
t = FakeTransport((200, ok_body([ITEM])))
c = zhihu.ZhihuClient(secret="", transport=t)
r = c.search("蓝牙耳机 美国 清关")
check("未配置 enabled False", c.enabled() is False)
check("未配置返回 disabled", r.ok is False and r.error == "disabled" and r.source == "disabled", r)
check("未配置不发请求", t.calls == [])
os.environ["ZHIHU_ACCESS_SECRET"] = "from-env-secret-xyz"
check("读环境变量", zhihu.ZhihuClient(transport=t).enabled() is True)
os.environ.pop("ZHIHU_ACCESS_SECRET", None)

print("[2] 知乎搜索请求格式")
clock = Clock()
t = FakeTransport((200, ok_body([ITEM])))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=clock, timeout=3.5)
r = c.search("  蓝牙耳机 美国 清关  ", count=5)
call = t.calls[0]
u = urllib.parse.urlparse(call["url"])
q = urllib.parse.parse_qs(u.query)
check("GET", call["method"] == "GET")
check("路径", u.scheme == "https" and u.netloc == "developer.zhihu.com"
      and u.path == "/api/v1/content/zhihu_search", call["url"])
check("Query 去空白", q.get("Query") == ["蓝牙耳机 美国 清关"], q)
check("Count", q.get("Count") == ["5"], q)
check("Query 在 Count 前", u.query.index("Query=") < u.query.index("Count="), u.query)
check("Bearer", call["headers"].get("Authorization") == "Bearer " + SECRET)
check("时间戳", call["headers"].get("X-Request-Timestamp") == "1764547200")
check("Content-Type", call["headers"].get("Content-Type") == "application/json")
check("超时透传", call["timeout"] == 3.5)
check("body 为空", call["body"] in (None, b""))

print("[3] 解析")
check("ok", r.ok is True and r.source == "zhihu_search" and r.error is None, r)
it = r.items[0]
check("标题/链接/作者（链接去掉跟踪参数）", it.title == ITEM["Title"] and it.url == "https://www.zhihu.com/answer/1"
      and it.author == "跨境老兵", it.url)
check("数字字段", it.votes == 345 and it.comments == 12 and it.authority == "3" and it.content_type == "Answer")
check("去 HTML 标签", "<em>" not in it.snippet and "FCC ID" in it.snippet, it.snippet)
check("摘要截断 160 加省略号", len(it.snippet) <= 161 and it.snippet.endswith("…"), len(it.snippet))
check("fetched_at", r.fetched_at == 1764547200.0)
check("query 记录", r.query == "蓝牙耳机 美国 清关")
check("缺字段不崩", zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, ok_body([{"Title": "x"}]))))
      .search("q").items[0].title == "x")

print("[4] 全网搜索与 Count 夹取")
t = FakeTransport((200, ok_body([ITEM])))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=Clock())
c.search("q1", count=50, source="global")
c.search("q2", count=50, source="zhihu")
c.search("q3", count=0, source="zhihu")
q1 = urllib.parse.parse_qs(urllib.parse.urlparse(t.calls[0]["url"]).query)
q2 = urllib.parse.parse_qs(urllib.parse.urlparse(t.calls[1]["url"]).query)
q3 = urllib.parse.parse_qs(urllib.parse.urlparse(t.calls[2]["url"]).query)
check("全网路径", urllib.parse.urlparse(t.calls[0]["url"]).path == "/api/v1/content/global_search")
check("全网最多 20", q1["Count"] == ["20"], q1)
check("知乎最多 10", q2["Count"] == ["10"], q2)
check("最少 1", q3["Count"] == ["1"], q3)
n = len(t.calls)
bad = c.search("q", source="weibo")
check("未知 source", bad.ok is False and bad.error == "bad_request" and len(t.calls) == n)
empty = c.search("   ")
check("空查询", empty.ok is False and empty.error == "bad_request" and len(t.calls) == n)
c.search("长" * 300)
lq = urllib.parse.parse_qs(urllib.parse.urlparse(t.calls[-1]["url"]).query)["Query"][0]
check("查询截断 100", len(lq) == 100, len(lq))

print("[5] 错误映射")
cases = [
    ("超时", TimeoutError("t"), "timeout"),
    ("socket 超时", socket.timeout("t"), "timeout"),
    ("网络", urllib.error.URLError("down"), "network"),
    ("OSError", OSError("x"), "network"),
    ("401", (401, b"{}"), "auth"),
    ("403", (403, b"{}"), "auth"),
    ("429", (429, b"{}"), "rate_limited"),
    ("400", (400, b"{}"), "bad_request"),
    ("500", (500, b"oops"), "server"),
    ("503", (503, b""), "server"),
    ("非 JSON", (200, b"<html>"), "bad_response"),
    ("缺 Data", (200, b'{"Code":0}'), "bad_response"),
    ("Code 10001", (200, b'{"Code":10001,"Message":"bad"}'), "bad_request"),
    ("Code 20001", (200, b'{"Code":20001,"Message":"auth"}'), "auth"),
    ("Code 30001", (200, b'{"Code":30001,"Message":"rl"}'), "rate_limited"),
    ("Code 90001", (200, b'{"Code":90001,"Message":"x"}'), "server"),
    ("Code 其他", (200, b'{"Code":77,"Message":"x"}'), "server"),
]
for name, resp, want in cases:
    c = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(resp), clock=Clock())
    try:
        res = c.search("q")
        check(f"错误 {name}", res.ok is False and res.error == want and res.items == [], (res.ok, res.error))
    except Exception as e:  # noqa: BLE001
        check(f"错误 {name}", False, f"抛了 {type(e).__name__}")

print("[6] 缓存")
clock = Clock()
t = FakeTransport((200, ok_body([ITEM])))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=clock, cache_ttl=600)
c.search("缓存", count=3)
c.search("缓存", count=3)
check("TTL 内只请求一次", len(t.calls) == 1, len(t.calls))
c.search("缓存", count=4)
check("count 不同算不同键", len(t.calls) == 2, len(t.calls))
clock.t += 601
c.search("缓存", count=3)
check("过期后重新请求", len(t.calls) == 3, len(t.calls))
t2 = FakeTransport((500, b""), (200, ok_body([ITEM])))
c2 = zhihu.ZhihuClient(secret=SECRET, transport=t2, clock=Clock())
c2.search("失败不缓存")
r2 = c2.search("失败不缓存")
check("失败不缓存", len(t2.calls) == 2 and r2.ok, (len(t2.calls), r2.ok))

print("[7] 直答")
ans = {"id": "x", "object": "chat.completion", "model": "zhida-fast-1p5",
       "choices": [{"index": 0, "message": {"role": "assistant", "reasoning_content": "想想",
                                            "content": "  欧盟新电池法要求加贴电池标签……  "}, "finish_reason": "stop"}]}
t = FakeTransport((200, json.dumps(ans, ensure_ascii=False).encode("utf-8")))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=Clock())
r = c.answer("锂电池出口德国要注意什么")
call = t.calls[0]
body = json.loads(call["body"].decode("utf-8"))
check("POST", call["method"] == "POST")
check("直答路径", urllib.parse.urlparse(call["url"]).path == "/v1/chat/completions", call["url"])
check("body", body == {"model": "zhida-fast-1p5", "messages": [{"role": "user", "content": "锂电池出口德国要注意什么"}],
                       "stream": False}, body)
check("直答鉴权头", call["headers"].get("Authorization") == "Bearer " + SECRET
      and call["headers"].get("X-Request-Timestamp") == "1764547200")
check("回答去空白", r.ok and r.source == "zhida" and r.answer == "欧盟新电池法要求加贴电池标签……" and r.items == [], r)
long_ans = dict(ans)
long_ans["choices"] = [{"message": {"content": "长" * 2000}}]
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, json.dumps(long_ans).encode())),
                      clock=Clock()).answer("q")
check("回答截断 1200", r.ok and len(r.answer) <= 1201 and r.answer.endswith("…"), len(r.answer or ""))
for code, typ, want in [("model_not_found", "invalid_request_error", "bad_request"),
                        ("invalid_api_key", "auth_error", "auth"),
                        ("rate_limit_exceeded", "rate_limit_error", "rate_limited"),
                        ("internal_error", "server_error", "server")]:
    err = json.dumps({"error": {"message": "m", "type": typ, "param": None, "code": code}}).encode()
    rr = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, err)), clock=Clock()).answer("q")
    check(f"直答错误 {code}", rr.ok is False and rr.error == want, rr.error)
check("直答缺 choices", zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, b'{"id":1}')),
                                       clock=Clock()).answer("q").error == "bad_response")
check("直答空问题", zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, b"{}"))).answer(" ").error
      == "bad_request")

print("[8] 额度")
qb = json.dumps({"Code": 0, "Data": [{"APIID": "zhihu_search", "APIName": "知乎搜索", "TotalQuota": 5000,
                                      "TotalUsed": 3, "RemainingQuota": 4997}]}, ensure_ascii=False).encode()
t = FakeTransport((200, qb))
qd = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=Clock()).quota()
check("额度", qd and qd[0]["RemainingQuota"] == 4997, qd)
check("额度路径", urllib.parse.urlparse(t.calls[0]["url"]).path == "/api/v1/quota")
check("额度失败返回空", zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()),
                                      clock=Clock()).quota() == [])
check("额度未配置返回空", zhihu.ZhihuClient(secret="", transport=FakeTransport((200, qb))).quota() == [])

print("[9] 快照")
tmpd = tempfile.mkdtemp(prefix="fc-zh-")
snap = os.path.join(tmpd, "intel_snapshot.json")
clock = Clock()
c = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, ok_body([ITEM]))), clock=clock, snapshot_path=snap)
c.search("快照词", count=3)
check("写快照", os.path.isfile(snap))
raw = open(snap, encoding="utf-8").read()
check("快照不含 secret", SECRET not in raw)
check("快照是 JSON", isinstance(json.loads(raw), dict))
clock2 = Clock(1764550000.0)
off = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), clock=clock2, snapshot_path=snap)
r = off.search("快照词", count=3)
check("断网用快照", r.ok is True and r.source == "snapshot" and r.items and r.items[0].title == ITEM["Title"], r)
check("快照带原抓取时间", r.fetched_at == 1764547200.0, r.fetched_at)
check("快照记录失败原因", r.error == "timeout", r.error)
r = zhihu.ZhihuClient(secret="", snapshot_path=snap).search("快照词", count=3)
check("未配置也可用快照", r.ok and r.source == "snapshot" and r.error == "disabled", r)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((401, b"{}")), snapshot_path=snap).search("快照词", count=3)
check("鉴权失败不走快照", r.ok is False and r.error == "auth", r)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), snapshot_path=snap).search("没存过", count=3)
check("没存过的键照常失败", r.ok is False and r.error == "timeout")
# 带时间窗的搜索: 快照和缓存的键用"近 N 天", 不用精确到秒的起点, 预热后断网下一秒也能回放
win = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, ok_body([ITEM]))), clock=Clock(),
                        snapshot_path=snap)
t0 = int(Clock()())
win.search("窗口词", count=10, since=t0 - 180 * 86400)
off2 = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), clock=Clock(t0 + 1.0),
                         snapshot_path=snap)
r = off2.search("窗口词", count=10, since=t0 + 1 - 180 * 86400)
check("带时间窗的搜索下一秒断网也能用快照", r.ok and r.source == "snapshot", r)
cnt = FakeTransport((200, ok_body([ITEM])))
ck = Clock()
cc = zhihu.ZhihuClient(secret=SECRET, transport=cnt, clock=ck, snapshot_path=None)
cc.search("缓存词", count=10, since=t0 - 180 * 86400)
cc.search("缓存词", count=10, since=t0 + 5 - 180 * 86400)
check("带时间窗的搜索 10 分钟内走缓存", len(cnt.calls) == 1, len(cnt.calls))
edge = dict(ITEM, EditTime=t0 - 180 * 86400)
tw = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, ok_body([edge]))), clock=Clock(), snapshot_path=None)
ck2 = tw._clock
check("时间窗内的帖子照常返回", len(tw.search("边界词", count=10, since=t0 - 180 * 86400).items) == 1)
tw._clock = Clock(t0 + 1.0)
check("缓存命中后也按新时间窗过滤", tw.search("边界词", count=10, since=t0 + 1 - 180 * 86400).items == [])
old_snap = os.path.join(tmpd, "old.json")
json.dump({"zhihu_search|旧词|3": {"fetched_at": 1764547200.0, "query": "旧词", "answer": None, "ok": True,
           "source": "zhihu_search", "error": None,
           "items": [{**{k: v for k, v in zhihu.IntelItem(title="t", url="https://www.zhihu.com/answer/9?utm_source=x",
                                                          author="", snippet="", votes=0, comments=0, authority="", content_type="").__dict__.items()}},
                     {**{k: v for k, v in zhihu.IntelItem(title="t2", url="https://evil.example/answer/9",
                                                          author="", snippet="", votes=0, comments=0, authority="", content_type="").__dict__.items()}}]}},
          open(old_snap, "w"), ensure_ascii=False)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), snapshot_path=old_snap).search("旧词", count=3)
check("快照回放时链接也规范化", r.ok and [x.url for x in r.items] == ["https://www.zhihu.com/answer/9", ""], r)
pc = zhihu.ZhihuClient(secret=SECRET, snapshot_path=None)
check("知乎链接只认内容页路径", pc._canonical_url("https://www.zhihu.com/oauth/authorize") == ""
      and pc._canonical_url("https://www.zhihu.com/question/1/answer/2") == "https://www.zhihu.com/question/1/answer/2"
      and pc._canonical_url("https://zhuanlan.zhihu.com/p/3?x=1") == "https://zhuanlan.zhihu.com/p/3")
os.environ["ZHIHU_DISCOVERY_CAP"] = "10"
check("问题发现上限可用环境变量调（未实名账号每天 10 次）", zhihu.ZhihuClient(secret=SECRET)._discovery_cap == 10)
os.environ.pop("ZHIHU_DISCOVERY_CAP")
bad_snap = os.path.join(tmpd, "bad.json")
open(bad_snap, "w").write("{not json")
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), snapshot_path=bad_snap).search("x")
check("坏快照不崩", r.ok is False and r.error == "timeout")
ans_c = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, json.dumps(ans).encode())), clock=Clock(),
                          snapshot_path=snap)
ans_c.answer("快照问答")
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(urllib.error.URLError("x")), snapshot_path=snap).answer(
    "快照问答")
check("直答快照", r.ok and r.source == "snapshot" and "电池标签" in (r.answer or ""), r)

print("[10] 密钥不外露")
c = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, ok_body([ITEM]))), clock=Clock())
res = c.search("q")
check("repr(client)", SECRET not in repr(c))
check("repr(result)", SECRET not in repr(res))
check("result 字段", SECRET not in json.dumps(res.__dict__, default=lambda o: o.__dict__, ensure_ascii=False))

print()
print(f"通过 {len(PASSED)} / 失败 {len(FAILED)}")
sys.exit(1 if FAILED else 0)
