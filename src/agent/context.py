"""一次 agent 运行的上下文。真值（精确数值、底价、原文）只在这里, 永远不直接进模型请求。"""
import os
import secrets
import threading
import time
from dataclasses import dataclass, field


def _env_int(name, default):
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


MAX_LLM_CALLS = _env_int("AGENT_MAX_LLM_CALLS", 12)
MAX_TOOL_CALLS = _env_int("AGENT_MAX_TOOL_CALLS", 18)
MAX_SECONDS = _env_int("AGENT_MAX_SECONDS", 90)
MAX_ASKS = 2
MAX_REJECTS = 2
MAX_INTEL = 2

ROLES = ("internal", "customer")


@dataclass
class RunContext:
    user: str
    role: str
    tier: str
    kb: object                      # knowledge.private_store.Snapshot
    gate: object                    # privacy.egress.EgressGate
    profile: dict                   # 本地真值
    original_text: str = ""         # 用户输入原文（只回显给本人, 不出站）
    safe: object = None             # privacy.safe_fields.SafeText（给模型看的原话）
    source: str = "text"            # text / file
    file_name: str = ""
    injection: list = field(default_factory=list)
    run_id: str = field(default_factory=lambda: secrets.token_hex(8))
    created: float = field(default_factory=time.time)
    engine: str = "local"           # llm / local
    protocol: str = "tools"         # tools / json
    model: str = ""

    # 工具状态（真值）
    refs: dict = field(default_factory=dict)        # "C1" -> 渠道（规则调整后, 含 _private）
    ref_of: dict = field(default_factory=dict)      # 渠道 id -> "C1"
    scored: dict = field(default_factory=dict)      # ref -> 打分后的渠道条目（含 cost_usd）
    shortlists: list = field(default_factory=list)  # [{"priority", "refs"}]
    blocked: list = field(default_factory=list)     # [(渠道, [RuleHit])]
    hits_by: dict = field(default_factory=dict)     # 渠道 id -> [RuleHit]
    hs_candidates: list = field(default_factory=list)
    classified: bool = False
    compliance: dict = None
    shipment_hits: list = field(default_factory=list)
    landed: dict = field(default_factory=dict)      # ref -> {"cost": cost_engine 结果, "alerts": [...]}
    splits: list = field(default_factory=list)
    intel: list = field(default_factory=list)       # 公开情报结果（每次查询一条）
    intel_calls: int = 0
    community_posts: list = field(default_factory=list)   # 知乎帖子（公开内容, 去重后累积）
    max_days: int = None                             # 模型筛渠道时给过的时效上限（本地收尾重筛时沿用）
    read_questions: list = field(default_factory=list)    # 已经读过回答的知乎问题
    community: dict = None                           # signals.analyze 的结果
    community_effect: dict = None                    # 生效信号合并后的效果（只收紧）
    community_deltas: list = field(default_factory=list)  # 社区信号实际改了什么 {"what","from","to","by"}
    community_flags: dict = field(default_factory=dict)   # 渠道 id -> [{"code","message"}]
    plan_without_community: dict = None              # 不看知乎时的方案（对照）
    asks: list = field(default_factory=list)        # {"field","question","options","answer","parsed"}
    pending: dict = None                            # 待用户回答的追问
    rejects: int = 0
    submission: dict = None
    final: dict = None
    done: bool = False

    # 预算与对话
    llm_calls: int = 0
    tool_calls: int = 0
    seen_calls: set = field(default_factory=set)
    messages: list = field(default_factory=list)    # 已发给模型的对话（脱敏后的形态）
    llm_failures: int = 0
    events: list = field(default_factory=list)
    busy: object = field(default_factory=threading.Lock, repr=False)  # 同一运行同一时刻只允许一个请求在驱动

    def elapsed(self) -> float:
        return time.time() - self.created

    def over_budget(self) -> str:
        if self.tool_calls >= MAX_TOOL_CALLS:
            return f"工具调用达到上限 {MAX_TOOL_CALLS} 次"
        if self.elapsed() >= MAX_SECONDS and not self.pending:
            return f"运行时间超过 {MAX_SECONDS} 秒"
        return ""

    def ref_for(self, channel: dict) -> str:
        cid = channel["id"]
        if cid not in self.ref_of:
            ref = f"C{len(self.ref_of) + 1}"
            self.ref_of[cid] = ref
        return self.ref_of[cid]

    def latest_shortlist(self, priority: str = None):
        for s in reversed(self.shortlists):
            if priority is None or s["priority"] == priority:
                return s
        return None
