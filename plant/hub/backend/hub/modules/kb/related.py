"""조회 도구 `kb.related` (AI 16 5.5절, 2단계). 찾은 기법을 그 서버에서 확인하려면 우리 기록 가운데 무엇을 봐야 하고, 그 기록을 모으고 있는지.

```
기법 ─탐지─▶ 기록 요소(DC…) ─짝 표─▶ 우리 기록 종류 ─수집(구성 정보 `collect_states`)─▶ 그 서버의 상태
```

- 경보 에이전트의 열린 조사 건에서 **모델이 고른 조회(`call_id`)로만** 쓴다(`kb.search`와 같다: 에이전트가 스스로 부르면 409 `kb_model_only`).
- 보이는 조건: `kb.search`가 보이고, 이 조사가 쓰는 판(처음 찾은 판)에 관계가 있을 때. 아니면 409 `kb_unavailable`.
- `id`는 **이 조사에서 `kb.search`가 보여 준 카드의 번호**만 받는다(하위 기법 카드를 보여 줬으면 상위 번호도, 옛 번호는 새 번호의 카드를 보여 줬을 때).
  아니면 409 `unknown_id`. 모델에게는 허브가 먼저 `unknown_id`로 돌려준다(`invest.KbTurn.limit`).
- 한도: 조사 한 건에 `[kb] max_related`(3)번, 조회 30번에 함께 센다. 넘으면 409 `kb_limit`.
- `host`를 주면 구성 정보(`sg`)의 수집 상태를 그대로 싣는다. 쓸 수 있는 구성 정보가 없으면 **`모름`**("수집"으로 채우지 않는다)이고 까닭을 한 낱말로 준다:
  `[sg]` 꺼짐·적용된 판 없음 → `구성 정보 없음`, 이 조사·공급자에게 보낼 수 없는 판(`row_allowed`: 외부 공급자 `none`, 시연 전용 공급자) → `보낼 수 없음`,
  조사당 그래프 항목 수를 다 씀 → `한도`, 판에 없는 이름 → `서버 모름`. `[sg] model_tools = false`여도 읽는다(5.5절).
  구성 정보의 판 고정과 조사당 항목 수는 `sys.*`의 것을 같이 쓴다: 구성 정보를 읽은 결과의 항목은 `sg@<판>` 표지를 달아 `sg/tools.py`가 함께 센다.
- 등급: `host`가 든 결과는 우리 시스템의 정보라 `sys.*`와 같은 대외비(3), 없으면 `kb.search`와 같은 공개(1). 출처는 자사(1). 모든 칸이 운영 칸이다.
- 결과 하나에 항목 하나: `look_at`은 우리 기록 종류별로 합친 줄(기록 종류·부를 도구·상태·기록 요소 이름·짝 표의 note)과,
  우리 기록으로 볼 수 없는 기록 요소를 모은 한 줄(`record: null`). 짝이 하나도 없으면 `visible: false`.
- 수집 방법 조건(짝 표의 `method`, `plant/tools/kb/eval/ROUND5.md`): 줄에 `method`({기록 요소 이름: 방법})로 조건을 보인다.
  `host`의 구성 정보를 읽었으면 그 서버의 수집 엣지(`collect_states`와 같은 범위)에서 기록 종류별 방법을 구해 `Graph.related(…, methods=)`로 판단한다.
  그 서버가 그 방법으로 모으지 않는 기록 요소는 볼 수 없는 줄(`record: null`)로 옮긴다. 조건을 만족한 `설정파일` 조건이 든 `변경` 줄에는
  그 서버에서 바뀐 줄을 모으는 설정 파일 이름(`configs`, `CONFIGS_MAX`개까지)을 붙인다(host가 든 결과라 대외비).
  구성 정보가 없거나(`모름`) 그 종류의 방법이 적혀 있지 않으면 판단하지 않고 조건만 보인다("수집"으로 채우지 않는다).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden

from ..ag.services import MODE_ALERT
from ..tl.models import TlItem
from ..tl.route import KIND_OPS, Shaper
from ..tl.tools import ToolContext, _result
from . import config as kbconfig
from . import release as kbrel
from . import tools as kbtools
from .invest import ID_RE, ids_in

TOOL = "kb.related"
RECORD_TOOLS = {"로그": "rec.logs", "변경": "rec.changes", "프로세스": "rec.processes", "로그인": "rec.logins", "통신": "rec.flows", "반출": "rec.transfers"}
GRADE_PUBLIC, GRADE_CONFIDENTIAL, ORIGIN_OWN = 1, 3, 1
NEEDS_MAX, MITIGATIONS_MAX = 8, 6
CONFIGS_MAX, CONFIG_NAME_MAX = 8, 100
CONFIG_METHOD = "설정파일"  # configs를 붙이는 수집 방법
GOT = ("수집", "차단만")  # 방법이 적히는 상태
UNKNOWN, NOT_COLLECTED = "모름", "수집안함"
NO_GRAPH, NOT_ALLOWED, LIMIT, NO_HOST = "구성 정보 없음", "보낼 수 없음", "한도", "서버 모름"


def wire(tool_cd: str) -> str:
    """모델에 보이는 도구 이름(`lg/investigate.py`의 `wire`와 같은 규칙: 점을 밑줄로)."""
    return tool_cd.replace(".", "_")


def norm_id(v: Any) -> str:
    t = str(v or "").strip()
    return t.upper() if ID_RE.fullmatch(t) else t


def accepts(tid: str, shown: set[str] | frozenset[str], redirects: dict) -> bool:
    """보여 준 카드의 번호인가. 하위 기법 카드를 보여 줬으면 상위 번호도(`ids_in`과 같다), 옛 번호는 새 번호의 카드를 보여 줬을 때."""
    return tid in shown or redirects.get(tid) in shown


def card_ids(ids: list[str]) -> set[str]:
    out: set[str] = set()
    for i in ids:
        out |= {i} | ids_in(i)
    return out


def shown_ids(s: Session, scope: str) -> set[str]:
    """이 조사에서 `kb.search`가 에이전트에게 준 카드의 번호(가려진 것은 뺀다)."""
    ids = []
    for raw in s.scalars(select(TlItem.agent_view).where(TlItem.scope == scope, TlItem.tool_cd == kbtools.TOOL, TlItem.agent_view.is_not(None))):
        i = json.loads(raw).get("id")
        if isinstance(i, str):
            ids.append(i)
    return card_ids(ids)


def redirects_of(row) -> dict:
    try:
        v = json.loads(row.redirects or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def methods_of(g, n: dict) -> tuple[dict[str, frozenset[str] | None], list[str]]:
    """그 서버의 기록 종류별 수집 방법과 `변경`의 설정 파일 이름. 범위는 `collect_states`와 같다(서버 + 그 서버에서 도는 서비스·업무 시스템,
    통신은 서버에 따로 없으면 방화벽 한 곳의 것). 모으는 엣지에 `method`가 없으면 그 종류는 None(방법을 모른다).
    자료 도구 `plantkb/evalgraph.py`의 `collect_methods`와 같은 규칙이다."""
    def merge(es) -> dict[str, frozenset[str] | None]:
        got: dict[str, set[str] | None] = {}
        for e in es:
            if e.get("state") not in GOT:
                continue
            k, ms = e["kind"], e.get("method")
            if not isinstance(ms, list) or got.get(k, set()) is None:
                got[k] = None
            else:
                got[k] = (got.get(k) or set()) | {x for x in ms if isinstance(x, str)}
        return {k: (frozenset(v) if v is not None else None) for k, v in got.items()}

    mine = g.collect_edges(n)
    got, own = merge(mine), {e.get("kind") for e in mine}
    comm = [e for e in g.edges if e.get("type") == "수집" and e.get("kind") == "통신"]
    out: dict[str, frozenset[str] | None] = {}
    for k in RECORD_TOOLS:
        if k in got:
            out[k] = got[k]
        elif k == "통신" and comm and k not in own:
            out[k] = merge(comm).get("통신", frozenset())
        else:
            out[k] = frozenset()
    configs = sorted({str(c)[:CONFIG_NAME_MAX] for e in mine if e.get("kind") == "변경" and e.get("state") in GOT
                      for c in (e.get("configs") or []) if isinstance(c, str) and c})
    return out, configs


def collect(s: Session, scope: str, host: str) -> tuple[dict | None, str | None, Any, dict | None, tuple | None]:
    """그 서버의 수집 상태. (상태, 모름의 까닭, 읽은 구성 정보 판, 노드, (수집 방법, 설정 파일 이름)).
    구성 정보는 `sys.*`와 같은 판 고정·보내는 조건·항목 수를 따른다."""
    from ..lg import config as lgconfig
    from ..sg import config as sgconfig
    from ..sg import graph as sg
    from ..sg import tools as sgtools

    sgc, ic = sgconfig.current(), lgconfig.current().investigate
    row = sgtools.row_for(s, scope) if sgc.enabled else None
    if row is None:
        return None, NO_GRAPH, None, None, None
    if not sgtools.row_allowed(row, ic, sgc):
        return None, NOT_ALLOWED, None, None, None
    if sgtools.used_items(s, scope) >= sgc.max_items_per_run:
        return None, LIMIT, None, None, None
    g = sg.open_graph(row)
    n = g.resolve(host)
    if n is None or n["type"] in ("구역", "저장소"):
        return None, NO_HOST, row, None, None
    return g.collect_states(n)[0], None, row, n, methods_of(g, n)


def build(rel: dict, *, host: str | None, states: dict | None, reason: str | None, asked: str,
          methods: dict | None = None, configs: list[str] | None = None) -> dict:
    """`Graph.related`의 결과를 모델에 줄 모양으로(5.5절). `host`가 없으면 `state` 칸을 뺀다.
    `methods`는 `rel`을 만들 때 준 그 서버의 수집 방법(판단했을 때만), `configs`는 그 서버의 설정 파일 이름."""
    rows: dict[str, dict] = {}
    blind: list[str] = []
    for x in rel["look_at"]:
        rec, name = x.get("record"), x.get("needs")
        if rec in RECORD_TOOLS:
            r = rows.setdefault(rec, {"needs": [], "notes": [], "method": {}, "configs": False})
            if name not in r["needs"]:
                r["needs"].append(name)
            if x.get("note") and x["note"] not in r["notes"]:
                r["notes"].append(x["note"])
            if x.get("method"):
                r["method"][name] = x["method"]
                # 판단해서 남은(조건을 만족한) 설정 파일 조건이면 그 서버의 설정 파일 이름을 붙인다
                r["configs"] |= x["method"] == CONFIG_METHOD and methods is not None and methods.get(rec) is not None
        elif name not in blind:
            blind.append(name)
    look = []
    for rec, tool in RECORD_TOOLS.items():
        if rec not in rows:
            continue
        line: dict[str, Any] = {"record": rec, "tool": wire(tool)}
        if host is not None:
            line["state"] = states.get(rec, UNKNOWN) if states else UNKNOWN
        line["needs"] = rows[rec]["needs"]
        if rows[rec]["notes"]:
            line["note"] = " / ".join(rows[rec]["notes"])
        if rows[rec]["method"]:
            line["method"] = rows[rec]["method"]  # 그 기록 종류 가운데 이 수집 방법으로 모을 때만 담는 기록 요소
        if rows[rec]["configs"] and host is not None and configs:
            line["configs"] = configs[:CONFIGS_MAX]
            if len(configs) > CONFIGS_MAX:
                line["configs_more"] = len(configs) - CONFIGS_MAX
        look.append(line)
    if blind:
        line = {"record": None, **({"state": NOT_COLLECTED} if host is not None else {}), "needs": blind[:NEEDS_MAX]}
        if len(blind) > NEEDS_MAX:
            line["more"] = len(blind) - NEEDS_MAX
        look.append(line)
    out: dict[str, Any] = {"id": rel["id"], "title": rel["title"]}
    if host is not None:
        out["host"] = host
    if asked != rel["id"]:
        out["redirected_from"] = asked
    out["look_at"] = look
    if not rows:
        out["visible"] = False  # 우리 기록으로는 볼 수 없다
    if any(x.get("inherited") for x in rel["look_at"]):
        out |= {"inherited": True, "parent": rel.get("parent")}
    mits = rel.get("mitigations") or []
    out["mitigations"] = [f"{m['id']} {m['name']}" for m in mits[:MITIGATIONS_MAX]]
    if len(mits) > MITIGATIONS_MAX:
        out["mitigations_more"] = len(mits) - MITIGATIONS_MAX
    if host is not None and states is None:
        out["state_reason"] = reason or NO_GRAPH
    return out


def compute(g, tid: str, host: str | None, got: tuple | None) -> dict | None:
    """`kb.related` 도구와 허브의 확인 목록(AI 19 4.3절)이 함께 쓰는 계산. `got`은 `collect`의 결과(host가 없으면 None).
    그 서버의 수집 방법을 읽었으면 그것으로 조건을 판단한다(구성 정보가 없으면 판단하지 않고 조건만 보인다). 번호가 판에 없으면 None."""
    states, reason, _row, node, how = got if got is not None else (None, None, None, None, None)
    methods, configs = how if how is not None else (None, None)
    rel = g.related(tid, methods) if methods is not None else g.related(tid)
    if rel is None:
        return None
    return build(rel, host=(node["name"] if node else str(host)[:100]) if host else None, states=states, reason=reason, asked=tid,
                 methods=methods, configs=configs)


HUB_TOOL = "lg.hypothesize"  # 허브가 확인 목록을 만들며 구성 정보를 읽은 표지 항목의 도구 코드(AI 19)


def hub_collect(s: Session, scope: str, agent_cd: str, host: str) -> tuple:
    """허브(AI 19 확인 목록)가 그 서버의 수집 상태를 읽는다. `collect`와 같은 판 고정·보내는 조건·항목 수를 따르고,
    구성 정보를 읽었으면 `sg@<판>` 표지 항목 하나를 남겨 조사당 그래프 항목 수(`[sg] max_items_per_run`)에 센다.
    모델의 `kb.related` 횟수(`[kb] max_related`)에는 세지 않는다(조회 줄을 만들지 않는다)."""
    from ..sg import tools as sgtools

    got = collect(s, scope, host)
    _states, _reason, grow, node, _how = got
    if grow is not None and node is not None:
        sh = Shaper(s, scope=scope, agent_cd=agent_cd, tool_cd=HUB_TOOL)
        sh.shape({"host": node["name"], "states": got[0]}, {"host": KIND_OPS, "states": KIND_OPS}, grade=GRADE_CONFIDENTIAL, origin=ORIGIN_OWN,
                 source_system="hub", section=f"{sgtools.GRAPH_SECTION}{grow.graph_hash[:12]}")
        s.flush()
    return got


def hub_related(s: Session, scope: str, tid: str, host: str | None, got: tuple | None) -> dict | None:
    """허브(AI 19)가 카드의 기법으로 확인 목록을 만든다: 이 조사가 쓰는 지식 판에 관계가 없으면 None(기본 목록을 쓴다)."""
    g = kbrel.graph_of(s, kbtools.release_for(s, scope))
    return compute(g, tid, host, got) if g is not None else None


def kb_related(ctx: ToolContext, args: dict) -> dict:
    if ctx.auth.run_mode != MODE_ALERT:
        raise Forbidden("지식 검색은 경보 에이전트의 열린 조사 건에서만 씁니다.", code="run_not_open")
    c = kbconfig.current()
    row = kbtools.release_for(ctx.s, ctx.scope)
    g = kbrel.graph_of(ctx.s, row)
    if g is None:
        raise Conflict("관계가 든 지식 자료가 없습니다(꺼져 있거나 적용된 판이 없거나 관계가 없는 판입니다). 건너뛰십시오.", code="kb_unavailable")
    calls = kbtools.calls_of(ctx.s, ctx.scope, TOOL)
    if not any(x.get("status") == "실행중" for x in calls):
        raise Conflict("kb.related는 모델이 고른 조회(call_id)로만 씁니다.", code="kb_model_only")
    if sum(x.get("status") in kbtools.USED for x in calls) > c.max_related:
        raise Conflict(f"이 조사의 기록 확인 방법 조회 횟수({c.max_related}번)를 다 썼습니다.", code="kb_limit")
    tid = norm_id(args["id"])
    if not accepts(tid, shown_ids(ctx.s, ctx.scope), redirects_of(row)) or g.related(tid) is None:
        raise Conflict("이 조사에서 kb.search가 보여 준 카드의 번호만 받습니다.", code="unknown_id")
    host = args.get("host")
    got = collect(ctx.s, ctx.scope, host) if host else None
    item = compute(g, tid, host, got)
    grow = got[2] if got is not None else None
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    from ..sg import graph as sg
    from ..sg import tools as sgtools

    section = f"{sgtools.GRAPH_SECTION}{grow.graph_hash[:12]}" if grow is not None else f"kb@{row.pack_hash[:12]}"
    v = sh.shape(item, {k: KIND_OPS for k in item}, grade=GRADE_CONFIDENTIAL if host else GRADE_PUBLIC, origin=ORIGIN_OWN, source_system="hub",
                 section=section)
    extra: dict[str, Any] = {"kb": kbtools.meta(row)}
    if grow is not None:  # 구성 정보의 판(조사 글이 `[설계 자료]` 줄을 붙인다, AI 10 6.2절)
        extra["graph"] = {"hash": grow.graph_hash[:12], "generated_at": sg.fmt_time(grow.generated_at), "applied_at": sg.fmt_time(grow.applied_at),
                          "demo": bool(grow.demo), "pending": bool(sg.pending(ctx.s))}
    return _result(sh, [v] if v is not None else [], **extra, matched=1, shown=int(v is not None))


def run(ctx: ToolContext, args: dict) -> dict:
    return kb_related(ctx, args)
