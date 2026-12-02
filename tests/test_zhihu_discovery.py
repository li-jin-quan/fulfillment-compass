"""
知乎客户端新能力的验收测试：热榜、问题推荐、问题回答、搜索按时间过滤、帖子的时间 / 认证 / 正文 / 所属问题字段、
"问题发现"每日调用上限。全部用假网络层, 不联网、不需要真密钥。

用法（项目根目录）：
    python tests/test_zhihu_discovery.py
"""
import json
import os
import sys
import tempfile
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.intel import zhihu  # noqa: E402

PASSED, FAILED = [], []
SECRET = "zh-SECRET-def987654"
T0 = 1764547200.0   # 2025-12-01 08:00 北京时间


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"  PASS  {name}")
    else:
        FAILED.append(name)
        print(f"  FAIL  {name}  {detail}")


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, BaseException):
            raise r
        return r


def body(data):
    return json.dumps({"Code": 0, "Message": "success", "Data": data}, ensure_ascii=False).encode("utf-8")


def qs(call):
    u = urllib.parse.urlparse(call["url"])
    return u.path, urllib.parse.parse_qs(u.query), u.query


def safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:  # noqa: BLE001
        return e


SEARCH_ITEM = {
    "Title": "带电耳机发美国被扣了三周", "ContentType": "Answer", "ContentID": "456",
    "ContentText": "洛杉矶<em>查验</em>开箱，" + "细节" * 400,
    "Url": "https://www.zhihu.com/question/123/answer/456?utm_medium=openapi_platform&utm_source=x",
    "CommentCount": 8, "VoteUpCount": 210, "AuthorName": "物流人", "AuthorityLevel": "3",
    "AuthorBadgeText": "<b>跨境物流</b>  从业者", "EditTime": 1760000000, "CreateTime": 1750000000,
}

# ------------------------------------------------------------------ 1. 帖子新字段
print("[1] 搜索结果的新字段")
c = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body({"Items": [SEARCH_ITEM]}))), clock=Clock())
r = c.search("带电 耳机 美国")
it = r.items[0]
check("edited_at 是 int", it.edited_at == 1760000000 and type(it.edited_at) is int, it.edited_at)
check("badge 去标签压空白", it.badge == "跨境物流 从业者", repr(it.badge))
check("body 去标签", "<em>" not in it.body and it.body.startswith("洛杉矶查验开箱"), it.body[:20])
check("body 截断 600 加省略号", len(it.body) == 601 and it.body.endswith("…"), len(it.body))
check("snippet 仍是 160", len(it.snippet) == 161, len(it.snippet))
check("question_url 规范化", it.question_url == "https://www.zhihu.com/question/123", it.question_url)
check("位置参数兼容（旧 8 个字段）", zhihu.IntelItem("t", "u", "a", "s", 1, 2, "3", "Answer").edited_at == 0)

variants = [
    ("https://www.zhihu.com/answer/1903044959663284716?utm_medium=openapi_platform", ""),
    ("https://zhuanlan.zhihu.com/p/123456789?utm_medium=x", ""),
    ("https://zhihu.com/question/77", "https://www.zhihu.com/question/77"),
    ("http://www.zhihu.com/question/88/answer/9", "https://www.zhihu.com/question/88"),
    ("https://evil.example.com/question/99", ""),
    ("javascript:alert(1)//www.zhihu.com/question/1", ""),
]
for url, want in variants:
    item = dict(SEARCH_ITEM, Url=url)
    rr = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body({"Items": [item]}))),
                           clock=Clock()).search("q")
    check(f"question_url {url[:40]}", rr.ok and rr.items[0].question_url == want, rr.items[0].question_url if rr.ok else rr)

for raw, want in [("1760000000", 1760000000), (None, 0), ("abc", 0), (-5, 0), (True, 0), (1.5e9, 0)]:
    item = dict(SEARCH_ITEM, EditTime=raw)
    rr = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body({"Items": [item]}))),
                           clock=Clock()).search("q")
    check(f"EditTime {raw!r} -> {want}", rr.ok and rr.items[0].edited_at == want, rr.items[0].edited_at if rr.ok else rr)
item = {k: v for k, v in SEARCH_ITEM.items() if k not in ("AuthorBadgeText", "EditTime")}
rr = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body({"Items": [item]}))), clock=Clock()).search("q")
check("缺新字段不崩", rr.ok and rr.items[0].badge == "" and rr.items[0].edited_at == 0, rr)

# ------------------------------------------------------------------ 2. 搜索按时间过滤
print("[2] 搜索 since")
t = FakeTransport((200, body({"Items": [SEARCH_ITEM]})))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=Clock())
c.search("带电 耳机", count=5, since=1750000000)
path, q, raw = qs(t.calls[0])
check("SortBy 时间过滤", q.get("SortBy") == ["EditTime:none:(1750000000,)"], q)
check("参数顺序 Query Count SortBy", raw.index("Query=") < raw.index("Count=") < raw.index("SortBy="), raw)
c.search("带电 耳机", count=5)
_, q2, _ = qs(t.calls[1])
check("不给 since 没有 SortBy", "SortBy" not in q2 and len(t.calls) == 2, q2)
c.search("带电 耳机", count=5, since=1750000000)
check("since 进缓存键", len(t.calls) == 2, len(t.calls))
n = len(t.calls)
for bad in (-1, 1.5, "1750000000", True):
    res = safe(c.search, "带电 耳机", since=bad)
    check(f"since 非法 {bad!r}", isinstance(res, zhihu.IntelResult) and res.error == "bad_request" and len(t.calls) == n,
          res)
res = safe(c.search, "带电 耳机", source="global", since=1750000000)
check("全网搜索不支持 since", isinstance(res, zhihu.IntelResult) and res.error == "bad_request" and len(t.calls) == n, res)

# ------------------------------------------------------------------ 3. 热榜
print("[3] 热榜")
HOT = {"Total": 3, "Items": [
    {"Title": "美国宣布对华加征关税", "Url": "https://www.zhihu.com/question/555", "ThumbnailUrl": "https://pic1.zhimg.com/a.jpg",
     "Summary": "据报道<em>关税</em>将上调", },
    {"Title": "一篇热文", "Url": "https://zhuanlan.zhihu.com/p/987", "ThumbnailUrl": "", "Summary": ""},
    {"Title": "坏链接", "Url": "javascript:alert(1)", "ThumbnailUrl": "", "Summary": "x"},
]}
t = FakeTransport((200, body(HOT)))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=Clock())
r = safe(c.hot_list)
check("hot_list 存在且返回 IntelResult", isinstance(r, zhihu.IntelResult), r)
if isinstance(r, zhihu.IntelResult):
    path, q, _ = qs(t.calls[0])
    check("热榜路径", path == "/api/v1/content/hot_list" and t.calls[0]["method"] == "GET", path)
    check("默认 Limit 30", q.get("Limit") == ["30"], q)
    check("热榜鉴权头", t.calls[0]["headers"].get("Authorization") == "Bearer " + SECRET)
    check("热榜 ok/source", r.ok and r.source == "hot_list" and len(r.items) == 3, r)
    h = r.items[0]
    check("热榜条目", h.title == "美国宣布对华加征关税" and h.content_type == "hot" and h.snippet == "据报道关税将上调"
          and h.body == "据报道关税将上调" and h.question_url == "https://www.zhihu.com/question/555", h)
    check("文章没有 question_url", r.items[1].question_url == "", r.items[1])
    c.hot_list()
    check("热榜缓存", len(t.calls) == 1, len(t.calls))
    for lim, want in [(0, "1"), (99, "30"), (10, "10")]:
        tt = FakeTransport((200, body(HOT)))
        zhihu.ZhihuClient(secret=SECRET, transport=tt, clock=Clock()).hot_list(limit=lim)
        check(f"Limit {lim} -> {want}", qs(tt.calls[0])[1].get("Limit") == [want], tt.calls[0]["url"])
    rl = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, b'{"Code":30001,"Message":"rl"}')),
                           clock=Clock()).hot_list()
    check("热榜限流", rl.ok is False and rl.error == "rate_limited", rl)
    check("热榜未配置", zhihu.ZhihuClient(secret="").hot_list().error == "disabled")

# ------------------------------------------------------------------ 4. 问题推荐
print("[4] 问题推荐")
REC = {"Items": [{"Title": "蓝牙耳机怎么发美国最划算？", "Url": "https://www.zhihu.com/question/321"},
                 {"Title": "带电产品海运要什么资料", "Url": "https://www.zhihu.com/question/654?utm=x"}]}
clock = Clock()
t = FakeTransport((200, body(REC)))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=clock)
r = safe(c.recommend_questions, "  蓝牙耳机 出口美国  ", count=5)
check("recommend_questions 存在", isinstance(r, zhihu.IntelResult), r)
if isinstance(r, zhihu.IntelResult):
    path, q, raw = qs(t.calls[0])
    check("推荐路径", path == "/api/v1/user/question_recommendations", path)
    check("推荐参数", q.get("Query") == ["蓝牙耳机 出口美国"] and q.get("Count") == ["5"], q)
    check("推荐 Query 在 Count 前", raw.index("Query=") < raw.index("Count="), raw)
    check("推荐结果", r.ok and r.source == "question_recommendations" and r.items[0].title == "蓝牙耳机怎么发美国最划算？"
          and r.items[0].content_type == "question" and r.items[1].question_url == "https://www.zhihu.com/question/654", r)
    n = len(t.calls)
    check("空主题不发请求", c.recommend_questions("   ").error == "bad_request" and len(t.calls) == n)
    check("非字符串主题", safe(c.recommend_questions, None).error == "bad_request" and len(t.calls) == n)
    c.recommend_questions("x", count=99)
    check("Count 最多 20", qs(t.calls[-1])[1].get("Count") == ["20"], t.calls[-1]["url"])
    c.recommend_questions("y", count=0)
    check("Count 最少 1", qs(t.calls[-1])[1].get("Count") == ["1"], t.calls[-1]["url"])
    # 问题发现额度紧: 默认缓存 24 小时（搜索仍是 cache_ttl）
    n = len(t.calls)
    clock.t += 3600 * 5
    c.recommend_questions("蓝牙耳机 出口美国", count=5)
    check("5 小时后仍走缓存", len(t.calls) == n, len(t.calls))
    clock.t += 86400
    c.recommend_questions("蓝牙耳机 出口美国", count=5)
    check("超过 24 小时重新请求", len(t.calls) == n + 1, len(t.calls))
    for code, want in [(30002, "rate_limited"), (30003, "rate_limited"), (10001, "bad_request"), (20001, "auth")]:
        rr = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, json.dumps({"Code": code}).encode())),
                               clock=Clock()).recommend_questions("q")
        check(f"推荐 Code {code}", rr.ok is False and rr.error == want, rr)

# ------------------------------------------------------------------ 5. 问题回答
print("[5] 问题回答")
ANS = {"Items": [
    {"ContentType": "answer", "ContentToken": "456", "Url": "https://www.zhihu.com/question/123/answer/456",
     "Summary": "上个月发了一票带电耳机，<b>MSDS</b> 没带被退回。" + "经验" * 400},
    {"ContentType": "answer", "ContentToken": "789", "Url": "https://www.zhihu.com/question/123/answer/789",
     "Summary": "海运走美森还行"},
], "Paging": {"IsEnd": False, "NextOffset": 20, "Totals": 57}}
clock = Clock()
t = FakeTransport((200, body(ANS)))
c = zhihu.ZhihuClient(secret=SECRET, transport=t, clock=clock)
r = safe(c.question_answers, "https://www.zhihu.com/question/123/answer/999?utm_source=x")
check("question_answers 存在", isinstance(r, zhihu.IntelResult), r)
if isinstance(r, zhihu.IntelResult):
    path, q, raw = qs(t.calls[0])
    check("回答路径", path == "/api/v1/content/question_answers", path)
    check("QuestionUrl 规范化", q.get("QuestionUrl") == ["https://www.zhihu.com/question/123"], q)
    check("Offset 0 Limit 10", q.get("Offset") == ["0"] and q.get("Limit") == ["10"], q)
    check("参数顺序", raw.index("QuestionUrl=") < raw.index("Offset=") < raw.index("Limit="), raw)
    check("回答结果", r.ok and r.source == "question_answers" and len(r.items) == 2
          and r.query == "https://www.zhihu.com/question/123", r)
    a = r.items[0]
    check("回答字段", a.content_type == "answer" and a.url == "https://www.zhihu.com/question/123/answer/456"
          and a.question_url == "https://www.zhihu.com/question/123" and "<b>" not in a.body
          and len(a.body) == 601 and len(a.snippet) == 161, a)
    check("只取第一页", len(t.calls) == 1)
    n = len(t.calls)
    for bad in ("", "https://www.zhihu.com/people/abc", "https://evil.com/question/123", "javascript:x",
                "https://www.zhihu.com/question/abc", None, 123):
        res = safe(c.question_answers, bad)
        check(f"非法问题链接 {bad!r}", isinstance(res, zhihu.IntelResult) and res.error == "bad_request"
              and len(t.calls) == n, res)
    c.question_answers("https://www.zhihu.com/question/123", limit=99)
    check("同一问题不同 limit 算不同键 / Limit 最多 20", qs(t.calls[-1])[1].get("Limit") == ["20"], t.calls[-1]["url"])
    n = len(t.calls)
    c.question_answers("http://zhihu.com/question/123")
    check("等价链接命中同一缓存", len(t.calls) == n, len(t.calls))
    clock.t += 86400 - 1
    c.question_answers("https://www.zhihu.com/question/123")
    check("24 小时内走缓存", len(t.calls) == n, len(t.calls))

# ------------------------------------------------------------------ 6. 问题发现每日上限
print("[6] 问题发现每日上限")
clock = Clock()
t = FakeTransport((200, body(REC)))
c = safe(zhihu.ZhihuClient, secret=SECRET, transport=t, clock=clock, discovery_daily_cap=2)
check("构造参数 discovery_daily_cap", isinstance(c, zhihu.ZhihuClient), c)
if isinstance(c, zhihu.ZhihuClient):
    c.recommend_questions("a")
    c.recommend_questions("a")                       # 缓存命中不计数
    c.question_answers("https://www.zhihu.com/question/1")
    check("两次真实请求", len(t.calls) == 2, len(t.calls))
    r3 = c.recommend_questions("b")
    check("超上限不发请求", len(t.calls) == 2 and r3.ok is False and r3.error == "rate_limited", (len(t.calls), r3))
    # 上限的 1/4（最多 20 次）只留给问题推荐: 自动读回答用满了, 用户点"生成经验帖"仍能拿到推荐
    t2 = FakeTransport((200, body(REC)))
    c2 = zhihu.ZhihuClient(secret=SECRET, transport=t2, clock=Clock(), discovery_daily_cap=8)
    got = [c2.question_answers(f"https://www.zhihu.com/question/{i}").ok for i in range(1, 9)]
    check("自动读回答最多用到上限的 3/4", got == [True] * 6 + [False] * 2, got)
    check("留给问题推荐的额度还在", c2.recommend_questions("c").ok and c2.recommend_questions("d").ok)
    check("推荐也用完后才拒", c2.recommend_questions("e").error == "rate_limited")
    s = c.search("搜索不受问题发现上限影响")
    check("搜索不受影响", len(t.calls) == 3 and s.ok, len(t.calls))
    clock.t += 86400
    r4 = c.recommend_questions("b")
    check("第二天重置", len(t.calls) == 4 and r4.ok, (len(t.calls), r4))
    # 北京时间自然日: T0 是 08:00, 往后 15 小时 59 分仍是同一天, 16 小时后是第二天 00:00
    clock2 = Clock(T0)
    t2 = FakeTransport((200, body(REC)))
    c2 = zhihu.ZhihuClient(secret=SECRET, transport=t2, clock=clock2, discovery_daily_cap=1)
    c2.recommend_questions("d1")
    clock2.t = T0 + 15 * 3600 + 59 * 60
    check("北京时间当天仍算同一天", c2.recommend_questions("d2").error == "rate_limited" and len(t2.calls) == 1)
    clock2.t = T0 + 16 * 3600
    check("北京时间零点后重置", c2.recommend_questions("d3").ok and len(t2.calls) == 2, len(t2.calls))
    c0 = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(REC))), clock=Clock())
    check("默认上限 80", getattr(c0, "_discovery_cap", None) == 80, getattr(c0, "_discovery_cap", None))

# ------------------------------------------------------------------ 7. 快照
print("[7] 快照")
tmpd = tempfile.mkdtemp()
snap = os.path.join(tmpd, "snap.json")
zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(HOT))), clock=Clock(), snapshot_path=snap).hot_list()
zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(REC))), clock=Clock(),
                  snapshot_path=snap).recommend_questions("快照主题")
zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(ANS))), clock=Clock(),
                  snapshot_path=snap).question_answers("https://www.zhihu.com/question/123")
zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body({"Items": [SEARCH_ITEM]}))), clock=Clock(),
                  snapshot_path=snap).search("快照搜索", count=3, since=1750000000)
off = lambda: zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), clock=Clock(), snapshot_path=snap)  # noqa: E731
r = off().hot_list()
check("热榜快照", r.ok and r.source == "snapshot" and r.items[0].question_url == "https://www.zhihu.com/question/555", r)
r = off().recommend_questions("快照主题")
check("推荐快照", r.ok and r.source == "snapshot" and r.items[0].content_type == "question", r)
r = off().question_answers("https://www.zhihu.com/question/123")
check("回答快照", r.ok and r.source == "snapshot" and len(r.items[0].body) == 601, r)
r = off().search("快照搜索", count=3, since=1750000000)
check("搜索快照带新字段", r.ok and r.source == "snapshot" and r.items[0].edited_at == 1760000000
      and r.items[0].badge == "跨境物流 从业者", r)
capped = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(REC))), clock=Clock(),
                           snapshot_path=snap, discovery_daily_cap=0)
r = capped.recommend_questions("快照主题")
check("超上限时用快照", r.ok and r.source == "snapshot" and r.error == "rate_limited", r)
# 旧格式快照（没有新字段）照样能读
old_snap = os.path.join(tmpd, "old.json")
json.dump({"zhihu_search|旧词|3": {"ok": True, "source": "zhihu_search", "query": "旧词", "answer": None, "error": None,
                                  "fetched_at": T0, "items": [{"title": "t", "url": "https://www.zhihu.com/question/5",
                                                               "author": "a", "snippet": "s", "votes": 1, "comments": 0,
                                                               "authority": "2", "content_type": "Answer"}]}},
          open(old_snap, "w", encoding="utf-8"), ensure_ascii=False)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), snapshot_path=old_snap).search("旧词", count=3)
check("旧快照兼容", r.ok and r.source == "snapshot" and r.items[0].edited_at == 0 and r.items[0].body == "", r)
bad_snap = os.path.join(tmpd, "bad.json")
json.dump({"zhihu_search|坏词|3": {"ok": True, "source": "zhihu_search", "query": "坏词", "answer": None, "error": None,
                                  "fetched_at": T0, "items": [{"title": "t", "url": "u", "author": "a", "snippet": "s",
                                                               "votes": 1, "comments": 0, "authority": "2",
                                                               "content_type": "Answer", "edited_at": "x"}]}},
          open(bad_snap, "w", encoding="utf-8"), ensure_ascii=False)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport(TimeoutError()), snapshot_path=bad_snap).search("坏词", count=3)
check("快照字段类型不对时不用", r.ok is False and r.error == "timeout", r)

# ------------------------------------------------------------------ 8. 密钥不外露
print("[8] 密钥不外露")
leak = {"Items": [{"Title": "x " + SECRET, "Url": "https://www.zhihu.com/question/1", "ThumbnailUrl": "",
                   "Summary": SECRET}]}
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(leak))), clock=Clock()).hot_list()
check("热榜里的密钥被清掉", SECRET not in json.dumps(r.__dict__, default=lambda o: o.__dict__, ensure_ascii=False), r)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(REC))), clock=Clock()).recommend_questions(
    "主题 " + SECRET)
check("主题含密钥不发请求", r.ok is False and r.error == "bad_request", r)
r = zhihu.ZhihuClient(secret=SECRET, transport=FakeTransport((200, body(ANS))), clock=Clock()).question_answers(
    "https://www.zhihu.com/question/123?x=" + SECRET)
check("链接含密钥不发请求", r.ok is False and r.error == "bad_request", r)

print()
print(f"通过 {len(PASSED)} / 失败 {len(FAILED)}")
sys.exit(1 if FAILED else 0)
