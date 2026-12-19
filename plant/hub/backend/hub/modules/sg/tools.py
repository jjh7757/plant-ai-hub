"""조회 도구 `sys.map`·`sys.host`·`sys.reach`·`sys.where` (AI 10 6절).

모두 읽기 전용이고 경보 에이전트의 열린 조사 건에서만 쓴다. 적용된 판(`sg_graph`)을 읽는다.

- 판: 조사 한 건은 **처음 조회한 판을 끝까지** 쓴다(5.3절). 처음 조회한 판의 해시 앞 12자를 항목의 `section`(`host@3f9a1c0b77e2`)에 남겨 두고
  다음 조회가 그것을 따른다. 아직 조회하지 않았으면 지금 적용된 판이다. 쓸 수 없으면 409 `graph_unavailable`.
- 보이는 조건(7.1절): `[sg] enabled`, 판이 있음, `external = "none"`이면 외부 공급자(gemini·bedrock·anthropic)의 조사에서는 쓰지 않음,
  `demo_data_only` 공급자에는 `demo: true`인 판만. 모델에 도구를 보일 때(`lg/investigate.py`)와 부를 때 같은 검사를 쓴다.
- 등급: 그래프 항목은 대외비(3), 출처 자사(1)다. 운영 칸은 메타데이터로 가고 흐름의 `why`(자유글)는 `[대외비 글 생략]`로 간다.
- 한도(6.3절): 결과 하나 20항목(`sys.map`은 60), 항목 하나 2,000자, 조사 한 건에서 그래프 항목 `[sg] max_items_per_run`(40)개.
  다 쓴 뒤에는 409 `graph_limit`, 남은 자리보다 많으면 남은 만큼만 주고 `counts.cut`에 자른 수를 적는다.
- 결과의 `counts.graph`에 판의 해시 앞 12자·만든 시각·적용 시각·`pending`(적용을 기다리는 더 새 판이 있나)이 든다.
  조사 글(`lg/investigate.py`)이 이것으로 `[설계 자료]` 머리를 붙인다.
- 말의 선택(6.2절): `허용흐름-없음`은 "방화벽을 지나는 길이 설계에 없다"는 뜻이다. 그래프에 없는 이름은 `모름`이지 "없다"가 아니다.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden, Invalid

from ..ag.services import MODE_ALERT
from ..lg import config as lgconfig
from ..tl.models import TlItem
from ..tl.route import KIND_FREE, KIND_OPS
from ..tl.tools import ToolContext, _result
from . import config as sgconfig
from . import graph as sg
from .models import SgGraph

SYS_TOOLS = ("sys.map", "sys.host", "sys.reach", "sys.where")
HEADER_FIXED = "[설계 자료] 정의 파일에서 만든 구성(의도)이다. 일어난 일의 기록이 아니다. 기록과 다르면 기록을 믿는다."
PENDING_NOTE = "[주의] 더 새 판이 적용을 기다리고 있다. 이 자료는 앞 판이다."
EXTERNAL_PROVIDERS = ("gemini", "bedrock", "anthropic")
GRADE_CONFIDENTIAL, ORIGIN_OWN = 3, 1
SHOW, SHOW_MAP, ITEM_CHARS = 20, 60, 2000
HOPS = 3

DIRECT_YES, DIRECT_NONE, DIRECT_SAME, UNKNOWN = "허용흐름-있음", "허용흐름-없음", "같은구역", "모름"
VIA_YES, VIA_NONE, VIA_NA = "이어붙인-길-있음", "이어붙인-길-없음", "해당없음"
TRIED_DROP = "방화벽이-버리고-차단기록에-남음"
TRIED_NOLOG = "방화벽을-거치지-않아-기록없음"
TRIED_ALLOWED = "허용된-통신은-기록에-남지-않음"


# ---------------------------------------------------------------- 판 고르기와 보이는 조건


GRAPH_SECTION = "sg@"  # 다른 도구가 구성 정보를 읽어 만든 항목의 표지(`kb.related`의 수집 상태, AI 16 5.5절). 판 고정과 항목 수에 함께 든다


def _graph_items():
    return or_(TlItem.tool_cd.like("sys.%"), TlItem.section.like(GRAPH_SECTION + "%"))


def pinned_row(s: Session, scope: str) -> SgGraph | None:
    """이 조사가 이미 조회한 판(처음 조회한 판)."""
    sec = s.scalars(select(TlItem.section).where(TlItem.scope == scope, _graph_items()).order_by(TlItem.item_seq).limit(1)).first()
    if not sec or "@" not in sec:
        return None
    return s.scalars(select(SgGraph).where(SgGraph.graph_hash.like(sec.split("@", 1)[1] + "%"))).first()


def row_for(s: Session, scope: str) -> SgGraph | None:
    return pinned_row(s, scope) or sg.active(s)


def row_allowed(row: SgGraph | None, ic: Any, sgc: sgconfig.SgConfig) -> bool:
    if row is None or not sgc.enabled:
        return False
    if sgc.external == "none" and ic.provider in EXTERNAL_PROVIDERS:
        return False
    if ic.demo_data_only and not row.demo:  # 시연 전용 공급자에는 꾸민 망의 판만(허브는 모르므로 표시가 없으면 닫는다)
        return False
    return True


def investigation_visible(s: Session, scope: str, ic: Any) -> bool:
    """`sys.*`를 모델에 보일 수 있는가(도구 목록과 지침 9~11에 함께 쓴다). `[sg] model_tools = false`면 에이전트만 부를 수 있다."""
    sgc = sgconfig.current()
    return sgc.model_tools and row_allowed(row_for(s, scope), ic, sgc)


def used_items(s: Session, scope: str) -> int:
    return int(s.scalar(select(func.count()).select_from(TlItem).where(TlItem.scope == scope, _graph_items())) or 0)


def _open(ctx: ToolContext) -> tuple[SgGraph, sg.Graph, int, sgconfig.SgConfig]:
    if ctx.auth.run_mode != MODE_ALERT:
        raise Forbidden("시스템 그래프는 경보 에이전트의 열린 조사 건에서만 씁니다.", code="run_not_open")
    sgc, ic = sgconfig.current(), lgconfig.current().investigate
    row = row_for(ctx.s, ctx.scope)
    if not row_allowed(row, ic, sgc):
        raise Conflict("쓸 수 있는 시스템 그래프가 없습니다(꺼져 있거나 적용된 판이 없거나 이 공급자에는 보내지 않는 판입니다). 건너뛰십시오.",
                       code="graph_unavailable")
    used = used_items(ctx.s, ctx.scope)
    if used >= sgc.max_items_per_run:
        raise Conflict(f"이 조사에서 가져갈 수 있는 그래프 항목({sgc.max_items_per_run}개)을 다 썼습니다. 지금까지 모은 것으로 판단하십시오.",
                       code="graph_limit")
    return row, sg.open_graph(row), used, sgc


# ---------------------------------------------------------------- 결과 조립


def _fit(item: dict) -> dict:
    """항목 하나는 2,000자 안이다. 넘으면 가장 긴 목록부터 반씩 줄이고 끝에 `…외 n개`를 적는다."""
    orig = {k: v for k, v in item.items() if isinstance(v, list) and len(v) > 1}
    keep = {k: len(v) for k, v in orig.items()}
    item = dict(item)
    while len(json.dumps(item, ensure_ascii=False)) > ITEM_CHARS:
        cand = [k for k, n in keep.items() if n > 1]
        if not cand:
            break
        k = max(cand, key=lambda x: len(json.dumps(orig[x][:keep[x]], ensure_ascii=False)))
        keep[k] = max(1, keep[k] // 2)
        item[k] = [*orig[k][:keep[k]], f"…외 {len(orig[k]) - keep[k]}개"]
    return item


def _finish(ctx: ToolContext, row: SgGraph, used: int, sgc: sgconfig.SgConfig, items: list[dict], *, kind: str, matched: int | None = None,
            show: int = SHOW, **extra: Any) -> dict:
    from ..tl.route import Shaper

    items = [_fit(i) for i in items[:show]]
    room = max(0, sgc.max_items_per_run - used)
    cut = max(0, len(items) - room)
    items = items[:room]
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    shaped = []
    for it in items:
        kinds = {k: (KIND_FREE if k == "why" else KIND_OPS) for k in it}
        v = sh.shape(it, kinds, grade=GRADE_CONFIDENTIAL, origin=ORIGIN_OWN, source_system="hub", section=f"{kind}@{row.graph_hash[:12]}")
        if v is not None:
            shaped.append(v)
    meta = {"hash": row.graph_hash[:12], "generated_at": sg.fmt_time(row.generated_at), "applied_at": sg.fmt_time(row.applied_at),
            "demo": bool(row.demo), "pending": bool(sg.pending(ctx.s))}
    out = {"graph": meta, "matched": len(items) + cut if matched is None else matched, "shown": len(shaped)}
    if cut:
        out["cut"] = cut
    return _result(sh, shaped, **out, **extra)


def _item(**kw: Any) -> dict:
    return {k: v for k, v in kw.items() if v is not None}


def _zone_name(g: sg.Graph, n: dict) -> str | None:
    z = g.zone_of(n)
    return g.nodes[z]["name"] if z in g.nodes else (z.split(":", 1)[-1] if z else None)


def _names(g: sg.Graph, ids: list[str]) -> list[str]:
    return [g.label(i) for i in ids]


# ---------------------------------------------------------------- sys.map


def sys_map(ctx: ToolContext, args: dict) -> dict:
    row, g, used, sgc = _open(ctx)
    items = [_item(type="구역", name=z["name"], cidr=z.get("cidr"), outside=z.get("outside"), basis=z["basis"])
             for z in g.nodes.values() if z["type"] == "구역"]
    for n in g.nodes.values():
        if n["type"] not in ("서버", "업무시스템"):
            continue
        states, collected = g.collect_states(n)
        items.append(_item(type=n["type"], name=n["name"], zone=_zone_name(g, n), addr=n.get("addr"), kind=n.get("kind"),
                           collects=[k for k, v in states.items() if v == "수집"], collected=collected, basis=n["basis"]))
    return _finish(ctx, row, used, sgc, items, kind="map", matched=len(items), show=SHOW_MAP)


# ---------------------------------------------------------------- sys.host


def _host_card(g: sg.Graph, n: dict) -> dict:
    states, collected = g.collect_states(n)
    inb, outb = g.flow_ids(n)
    z = g.zone_of(n)
    controls = [e["code"] for e in g.edges if e["type"] == "통제" and e["from"] == n["id"]]
    if n["type"] == "서버":
        same = [m["name"] for m in g.nodes.values() if m["type"] == "서버" and m["id"] != n["id"] and g.zone_of(m) == z]
        return _item(name=n["name"], type="서버", zone=_zone_name(g, n), addr=n.get("addr"), kind=n.get("kind"), stand_in=n.get("stand_in"),
                     ports=n.get("ports", []), baseline=n.get("baseline", []), services=[x["name"] for x in g.hosted(n)], collect=states,
                     collected=collected, inbound=inb, outbound=outb, same_zone=same, controls=controls or None, basis=n["basis"])
    host = next((e["to"] for e in g.edges if e["type"] == "돈다" and e["from"] == n["id"]), n.get("host"))
    links = [{"to": g.label(e["to"]), "account": e["account"], "ifs": e.get("ifs", [])} for e in g.edges
             if e["type"] == "연동" and e["from"] == n["id"]]
    back = [{"from": g.label(e["from"]), "account": e["account"], "ifs": e.get("ifs", [])} for e in g.edges
            if e["type"] == "연동" and e["to"] == n["id"]]
    return _item(name=n["name"], type=n["type"], zone=_zone_name(g, n), runs_on=g.label(host) if host else None, port=n.get("port"),
                 check_id=n.get("health") or n.get("check_id"), collect=states, collected=collected, inbound=inb, outbound=outb,
                 links_to=links or None, links_from=back or None, controls=controls or None, basis=n["basis"])


def sys_host(ctx: ToolContext, args: dict) -> dict:
    row, g, used, sgc = _open(ctx)
    n = g.resolve(args["name"])
    if n is None or n["type"] == "저장소":
        item = {"type": UNKNOWN, "name": str(args["name"])[:100], "known": UNKNOWN, "basis": "계산"}
        return _finish(ctx, row, used, sgc, [item], kind="host", matched=0)
    return _finish(ctx, row, used, sgc, [_host_card(g, n)], kind="host", matched=1)


# ---------------------------------------------------------------- sys.reach


def _flow_item(g: sg.Graph, f: dict) -> dict:
    return _item(type="허용", id=f["id"], **{"from": _names(g, f["from"]), "to": _names(g, f["to"])}, ports=f["ports"], proto=f["proto"],
                 why=f.get("why"), basis=f["basis"])


def _chains(g: sg.Graph, src: dict, dst: dict, port: int | None) -> Iterator[list[dict]]:
    """허용 흐름을 이어 붙인 길을 짧은 것부터(최대 `HOPS`개). 중간 흐름은 포트를 따지지 않고 마지막 흐름만 `port`를 따진다.
    `dst`에 닿은 길은 더 잇지 않는다. 첫 값이 `sys.reach`의 길이다(`_chain`). 잇는 길 확인(AI 20, `lg/link.py`)은 둘까지 받는다."""
    frontier: list[tuple[list[dict], list[str]]] = [([], [src["id"]])]
    for _depth in range(HOPS):
        nxt: list[tuple[list[dict], list[str]]] = []
        for path, at in frontier:
            for f in g.flows:
                if f in path:
                    continue
                starts = [g.nodes[i] for i in at if i in g.nodes]
                if not any(g.covers(f["from"], n) for n in starts):
                    continue
                if g.covers(f["to"], dst) and (port is None or port in f["ports"]):
                    yield [*path, f]
                    continue
                nxt.append(([*path, f], [i for i in f["to"] if i in g.nodes]))
        frontier = nxt[:2000]


def _chain(g: sg.Graph, src: dict, dst: dict, port: int | None) -> list[dict] | None:
    """허용 흐름을 이어 붙인 가장 짧은 길(최대 `HOPS`개). 중간 흐름은 포트를 따지지 않고 마지막 흐름만 `port`를 따진다."""
    return next(_chains(g, src, dst, port), None)


def sys_reach(ctx: ToolContext, args: dict) -> dict:
    if not args.get("src") and not args.get("dst"):
        raise Invalid("src나 dst 중 하나는 있어야 합니다.", code="invalid_args")
    row, g, used, sgc = _open(ctx)
    port = args.get("port")
    src = g.resolve(args["src"]) if args.get("src") else None
    dst = g.resolve(args["dst"]) if args.get("dst") else None
    items: list[dict] = []
    if args.get("src") and args.get("dst"):
        v = _item(type="판정", src=args["src"][:100], dst=args["dst"][:100], port=port, check_with="rec.flows", basis="계산")
        if src is None or dst is None:
            v |= {"direct": UNKNOWN, "via": UNKNOWN, "if_tried": UNKNOWN}
            return _finish(ctx, row, used, sgc, [v], kind="reach", matched=0)
        direct = [f for f in g.flows if g.covers(f["from"], src) and g.covers(f["to"], dst) and (port is None or port in f["ports"])]
        if src["id"] == dst["id"] or (g.zone_of(src) == g.zone_of(dst) and g.zone_of(src) is not None):
            v |= {"direct": DIRECT_SAME, "via": VIA_NA, "if_tried": TRIED_NOLOG}
        elif direct:
            v |= {"direct": DIRECT_YES, "via": VIA_NA, "if_tried": TRIED_ALLOWED}
        else:
            path = _chain(g, src, dst, port)
            v |= {"direct": DIRECT_NONE, "hops_checked": HOPS,
                  "via": VIA_YES if path else VIA_NONE, "if_tried": TRIED_ALLOWED if path else TRIED_DROP}
            if path:
                v |= {"path": [f["id"] for f in path]}
                direct = path
        items.append(v)
        items += [_flow_item(g, f) for f in direct]
        matched = len(items)
    else:
        end = src or dst
        if end is None:
            v = _item(type="판정", src=args.get("src"), dst=args.get("dst"), direct=UNKNOWN, basis="계산")
            return _finish(ctx, row, used, sgc, [v], kind="reach", matched=0)
        flows = [f for f in g.flows if (g.covers(f["from"], end) if src else g.covers(f["to"], end)) and (port is None or port in f["ports"])]
        matched = len(flows)
        items = [_flow_item(g, f) for f in flows] or [_item(type="판정", src=args.get("src"), dst=args.get("dst"), port=port,
                                                            direct=DIRECT_NONE, if_tried=TRIED_DROP, check_with="rec.flows", basis="계산")]
    return _finish(ctx, row, used, sgc, items, kind="reach", matched=matched)


# ---------------------------------------------------------------- sys.where


def sys_where(ctx: ToolContext, args: dict) -> dict:
    topic = str(args["topic"]).strip()
    if len(topic) > 40:
        raise Invalid("topic은 40자 이내입니다.", code="invalid_args")
    row, g, used, sgc = _open(ctx)
    stores = [n for n in g.nodes.values() if n["type"] == "저장소"]
    norm = lambda x: "".join(str(x).split()).lower()  # noqa: E731  공백을 없애고 견준다("반출 승인" = "반출승인")
    low = norm(topic)
    hits = [n for n in stores if any(low == norm(k) or (low and (low in norm(k) or norm(k) in low)) for k in [n["name"], *n.get("aliases", [])] if k)]
    items = []
    for n in hits:
        e = next((x for x in g.edges if x["type"] == "맡음" and x["from"] == n["id"]), None)
        items.append(_item(type="저장소", store=n["name"], held_by=g.label(e["to"]) if e else None, config=e["config"] if e else None,
                           single=n.get("single"), matched_on=n.get("matched_on"), changes_in=e.get("changes_in") if e else None,
                           basis=n["basis"]))
    if not items:  # 맞는 주제가 없으면 주제 이름 목록을 준다
        items = [{"type": UNKNOWN, "topic": topic, "topics": sorted(n["name"] for n in stores), "basis": "계산"}]
    return _finish(ctx, row, used, sgc, items, kind="where", matched=len(hits))


RUNNERS = {"sys.map": sys_map, "sys.host": sys_host, "sys.reach": sys_reach, "sys.where": sys_where}
