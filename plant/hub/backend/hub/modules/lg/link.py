"""잇는 길 확인(AI 20 4절): 앞 경보 후보, 시스템 그래프의 길, 길 위의 기록을 조회 기록으로 센 상태, 결론의 `relations` 칸 검사, 되묻기.

`[lg.investigate] link_check`가 `off`면 이 모듈은 쓰이지 않는다(`investigate.py`의 `Plan.link`가 None). 그래서 머리말·도구·첫 글·결론·응답이 이 장치 전과 같다.

허브가 하는 일(모델이 지키기를 기대하지 않는다). 허브는 **길과 수집 범위만** 준다. 기록의 글을 읽고 잇는지 판단하지 않는다(10절):
- 후보(4.1절): 이번 경보 첫 시각 전 `link_window_min`분 안에 난 상·중 경보, 이번 조사 건의 경보가 아니고, 자산이 이번 경보와 **다른 서버**이고,
  시스템 그래프에서 두 서버 사이에 길이 있다(`sys.reach`와 같은 계산: 같은 구역 · 바로 허용 흐름 · `sg.tools._chains`로 이어 붙인 흐름).
  가까운 시각 순으로 `link_max`개까지. 경로 규칙에서 제외되는 등급의 경보는 넣지 않는다. 그래프를 이 공급자에게 쓸 수 없으면 고르지 않는다(`no_graph`).
- `[앞 경보]` 구역은 첫 글의 데이터 구획 **밖**(`[승인된 작업]`·`[프로그램 대조]`와 같은 자리)이다. 제목은 가명 처리·출력 정리·주입 의심 검사를 거친다.
- 길(4.3절): 짧은 것 둘까지, 양 끝과 중간 서버. 항목은 길 위의 서버마다 통신·로그인·로그·프로세스(변경·반출은 넣지 않는다).
  처음 상태는 그래프의 서버별 수집 상태이고, 그 서버에 수집 엣지가 하나도 없으면 `모름`이다. 상태는 19의 4.2절 규칙(`hypo.HypoTurn.count`)을 그대로 쓰고
  시각 범위는 앞 경보 첫 시각부터 이번 경보 첫 시각까지다.
- 결론(4.4절): 후보가 아닌 번호는 뺀다. 빠진 후보는 `판단 못함`. refs는 이 조사에서 보여 준 ref만, 다섯 개까지. `이어짐`인데 refs가 비면 `낮음`과
  확인 순서 맨 앞에 19의 4.4절 글. `판단 못함`은 낮추지 않는다. `판단 못함`에 `안 봄` 또는 ref가 있는 `봤음`이 남았으면 되묻기 대상(`reask_for`),
  아니면 `수집 안 함`·`모름` 항목을 19의 4.5절 글로 unknowns에 더한다.
"""

from __future__ import annotations

import copy
import itertools
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ..kb.related import RECORD_TOOLS
from ..tl.route import EXCLUDED, KIND_OPS, META_ONLY, WITHHELD_TEXT, active_rules, is_suspect, judge
from . import hypo, sanitize
from . import hypo_guide as HG
from . import link_guide as G
from .gateway import SUSPECT_WITHHELD_TEXT
from .providers import ToolSpec

MODES = ("off", "mark", "reask")
LINKED, APART, UNSURE = "이어짐", "별개", "판단 못함"
VERDICTS = (LINKED, APART, UNSURE)
REASK_REASONS = ("link",)  # 이 장치의 되묻기 사유(D2·AI 19와 한 번을 함께 쓴다)
LINK_KINDS = ("통신", "로그인", "로그", "프로세스")  # 서버 사이를 넘어간 흔적을 담는 기록 종류(4.3절)
SEVERITIES = ("상", "중")
PATHS_MAX, HOP_SERVERS_MAX, MAX_REFS, MAX_ROWS, WHY_MAX, TITLE_MAX = 2, 3, 5, 10, 200, 100
NO_GRAPH, NO_HOST = "no_graph", "no_host"
MARK_TOOL = "lg.link"  # 허브가 구성 정보를 읽은 표지 항목의 도구 코드(판 고정·조사당 그래프 항목 수, `kb.related.hub_collect`와 같다)
ORIGIN_OWN, GRADE_CONFIDENTIAL = 1, 3
_ALERT_NO = re.compile(r"\d{1,9}")


def wire(tool_cd: str) -> str:
    return tool_cd.replace(".", "_")


# ---------------------------------------------------------------- 모델에 보이는 선언과 지침


def with_relations(spec: ToolSpec) -> ToolSpec:
    """`conclude` 선언에 필수 칸 `relations`를 더한 사본(후보가 하나 이상일 때만 부른다)."""
    params = copy.deepcopy(spec.parameters)
    s = {"type": "string"}
    params["properties"]["relations"] = {
        "type": "array", "description": G.RELATIONS_DESC,
        "items": {"type": "object", "properties": {"alert": {"type": "integer", "description": G.ALERT_DESC},
                                                   "verdict": {**s, "enum": list(VERDICTS), "description": G.VERDICT_DESC},
                                                   "refs": {"type": "array", "items": dict(s), "description": G.REFS_DESC},
                                                   "why": {**s, "description": G.WHY_DESC}},
                  "required": ["alert", "verdict", "refs", "why"]}}
    params["required"].append("relations")
    return ToolSpec(spec.name, spec.description, params)


_RULE_NO = re.compile(r"(?m)^(\d+)\. ")


def rules_in(text: str, tail: str) -> str:
    """머리말(`tail` 앞까지가 지침)의 마지막 번호 다음에 한 줄을 붙인다(`hypo.rules_in`과 같은 방식)."""
    i = text.find(tail) if tail else -1
    head, rest = (text[:i], text[i:]) if i >= 0 else (text, "")
    n = max((int(x) for x in _RULE_NO.findall(head)), default=0)
    return head + f"{n + 1}. {G.LINK_RULE}" + rest


# ---------------------------------------------------------------- 그래프: 서버와 길


def _server(g, text: Any) -> dict | None:
    """경보 자산 → 그래프의 서버 노드. 서비스·업무 시스템이면 그것이 도는 서버. 모르면 None."""
    if not isinstance(text, str) or not text.strip():
        return None
    n = g.resolve(text)
    if n is None:
        return None
    if n["type"] == "서버":
        return n
    if n["type"] in ("서비스", "업무시스템"):
        h = n.get("host") or next((e["to"] for e in g.edges if e["type"] == "돈다" and e["from"] == n["id"]), None)
        m = g.nodes.get(h) if h else None
        return m if m is not None and m["type"] == "서버" else None
    return None


def paths(g, src: dict, dst: dict) -> list[list[list[dict]]]:
    """두 서버 사이의 길(`sys.reach`와 같은 계산), 짧은 것 둘까지. 길 = 마디 목록, 마디 = 서버 노드 목록(양 끝은 하나, 중간은 세 대까지).
    같은 구역이거나 바로 허용 흐름이 있으면 중간 없이 [[src], [dst]]. 길이 없으면 빈 목록."""
    from ..sg import tools as sgtools

    if src["id"] == dst["id"]:
        return []
    zs = g.zone_of(src)
    if (zs is not None and zs == g.zone_of(dst)) or any(g.covers(f["from"], src) and g.covers(f["to"], dst) for f in g.flows):
        return [[[src], [dst]]]
    out, seen = [], set()
    for chain in itertools.islice(sgtools._chains(g, src, dst, None), 50):
        hops = [[src]]
        for a, b in zip(chain, chain[1:]):
            mids = [n for n in g.nodes.values() if n["type"] == "서버" and n["id"] not in (src["id"], dst["id"])
                    and g.covers(a["to"], n) and g.covers(b["from"], n)]
            hops.append(sorted(mids, key=lambda n: n["name"])[:HOP_SERVERS_MAX])
        hops.append([dst])
        key = tuple(tuple(n["id"] for n in h) for h in hops)
        if key in seen:
            continue
        seen.add(key)
        out.append(hops)
        if len(out) >= PATHS_MAX:
            break
    return out


def base_state(g, n: dict, kind: str) -> str:
    """그래프에서 읽은 그 서버·기록 종류의 처음 상태(19의 4.2절 이름). 그 서버에 수집 엣지가 하나도 없으면(통신은 방화벽 공통 값도 없으면) `모름`."""
    if not g.collect_edges(n) and not (kind == "통신" and g.global_comm()):
        return hypo.UNKNOWN
    return hypo._STATE_OF.get(g.collect_states(n)[0].get(kind), hypo.UNKNOWN)


def _hop_text(hop: list[dict]) -> str:
    return G.HOP_SEP.join(n["name"] for n in hop) if hop else HG.NO_HOST


# ---------------------------------------------------------------- 한 차례의 후보와 상태


@dataclass
class Cand:
    alert: int
    at: datetime
    node: dict  # 앞 경보의 서버
    dst: dict  # 길이 닿은 이번 경보의 서버
    severity: str
    title: str
    paths: list
    case: dict | None = None  # 앞 조사의 inv_* 칸(D3 `_prior_cases`와 같은 값)


@dataclass
class LinkTurn:
    mode: str
    skipped: str | None = None
    cands: list[Cand] = field(default_factory=list)
    graph: Any = None
    row: Any = None
    first: datetime | None = None
    done: list[dict] = field(default_factory=list)  # 끝난 기록 조회 {"tool", "args", "refs", "at"}
    known: dict[str, str] = field(default_factory=dict)
    reask_for: list[int] = field(default_factory=list)  # 마지막 결론에서 되물을 후보
    last_paths: list[dict] = field(default_factory=list)

    @property
    def seqs(self) -> list[int]:
        return [c.alert for c in self.cands]

    # ---- 첫 글의 [앞 경보] 구역 (4.1절)
    def section(self) -> str | None:
        if not self.cands:
            return None
        esc = sanitize.escape_data
        lines = [G.SECTION_HEAD]
        for c in self.cands:
            ln = G.SECTION_ITEM.format(alert=c.alert, at=f"{c.at:%Y-%m-%d %H:%M}", host=esc(c.node["name"]), severity=c.severity, title=esc(c.title))
            if c.case and c.case.get("inv_status") == "완료":
                ln += G.SECTION_CASE.format(status="완료")
                if isinstance(c.case.get("inv_likelihood"), str):
                    ln += G.SECTION_LIKELIHOOD.format(likelihood=esc(c.case["inv_likelihood"]))
                if isinstance(c.case.get("inv_verdict"), str):
                    ln += G.SECTION_VERDICT.format(verdict=esc(c.case["inv_verdict"]))
            lines.append(ln)
        return "\n".join(lines)

    def head(self) -> dict:
        """응답 머리(결론 밖)의 칸."""
        return {"link_candidates": [{"alert": c.alert, "at": c.at.isoformat(timespec="seconds"), "host": c.node["name"], "to": c.dst["name"],
                                     "severity": c.severity, "title": c.title} for c in self.cands]}

    # ---- 상태 세기 (4.3절, 19의 4.2절 규칙)
    def bind(self, answered: list, known: dict[str, str]) -> LinkTurn:
        from ..tl.registry import TOOLS

        self.known = dict(known)
        self.done = []
        for t in answered:
            for c in json.loads(t.calls):
                tool = str(c.get("tool") or "")
                if c.get("status") == "완료" and tool.startswith(("rec.", "ops.")) and tool in TOOLS:
                    self.done.append({"tool": tool, "args": c.get("args") or {}, "refs": list(c.get("refs") or []), "at": t.created_at})
        return self

    def items(self, c: Cand) -> list[dict]:
        counter = hypo.HypoTurn(mode="mark", min_calls=0, max_rounds=0, known=self.known, times={}, inv_refs=frozenset(), cards={},
                                window=(c.at, self.first or c.at), alert_host=None, alert_record="로그", done=self.done,
                                records_done=len(self.done), sys_graph=self.graph)
        servers: list[dict] = []
        for p in c.paths:
            for hop in p:
                for n in hop:
                    if all(n["id"] != m["id"] for m in servers):
                        servers.append(n)
        out = []
        for n in servers:
            for kind in LINK_KINDS:
                tool = RECORD_TOOLS[kind]
                st, refs, note = counter.count({"base": base_state(self.graph, n, kind), "tool": tool, "host": n["name"]})
                d = {"host": n["name"], "record": kind, "tool": wire(tool), "state": st, "refs": [r for r in refs if r in self.known][:MAX_REFS]}
                if note:
                    d["note"] = note
                out.append(d)
        return out

    # ---- 결론 (4.4절)
    def finish(self, out: dict, raw: dict, text) -> None:
        """결론의 `relations`를 검사해 `relations`·`link_paths`·`link_gaps`를 채우고 가능성·확인 순서·unknowns를 고친다.
        `text`는 결론 글 정리(지운 곳을 센다). 후보가 없으면 아무것도 하지 않는다."""
        self.reask_for, self.last_paths = [], []
        if not self.cands:
            return
        ids = set(self.seqs)
        said: dict[int, tuple[str, list[str], str, int]] = {}
        rows = raw.get("relations") if isinstance(raw.get("relations"), list) else []
        for x in rows[:MAX_ROWS]:
            if not isinstance(x, dict):
                continue
            a = x.get("alert")
            if isinstance(a, str) and _ALERT_NO.fullmatch(a.strip()):
                a = int(a.strip())
            if isinstance(a, bool) or not isinstance(a, int) or a not in ids or a in said:
                continue
            verdict = x.get("verdict") if x.get("verdict") in VERDICTS else UNSURE
            given = x.get("refs") if isinstance(x.get("refs"), list) else []
            refs = list(dict.fromkeys(r.strip() for r in given[:20] if isinstance(r, str) and r.strip() in self.known))[:MAX_REFS]
            why = text(x.get("why"), WHY_MAX)
            said[a] = (verdict, refs, SUSPECT_WITHHELD_TEXT if why and is_suspect(why) else why,
                       sum(1 for r in given[:20] if not (isinstance(r, str) and r.strip() in self.known)))
        relations, link_paths, extra = [], [], []
        gaps: set[tuple[str, str]] = set()
        lowered = False
        for c in self.cands:
            verdict, refs, why, dropped = said.get(c.alert, (UNSURE, [], "", 0))
            items = self.items(c)
            relations.append({"alert": c.alert, "verdict": verdict, "refs": refs, "why": why, "refs_dropped": dropped})
            link_paths.append({"alert": c.alert, "from": c.node["name"], "to": c.dst["name"], "paths": [[_hop_text(h) for h in p] for p in c.paths],
                               "items": items})
            if verdict == UNSURE:
                unseen = [i for i in items if i["state"] == hypo.NOT_SEEN]
                seen = [i for i in items if i["state"] == hypo.SEEN and i["refs"]]
                gaps |= {(i["host"], i["record"]) for i in unseen}
                if unseen or seen:
                    self.reask_for.append(c.alert)
                else:
                    needs = G.UNKNOWN_NEEDS.format(alert=c.alert)
                    for i in items:
                        if i["state"] == hypo.NOT_COLLECTED:
                            extra.append(HG.UNKNOWN_NOT_COLLECTED.format(host=i["host"], record=i["record"], needs=needs))
                        elif i["state"] == hypo.UNKNOWN:
                            extra.append(HG.UNKNOWN_STATE.format(host=i["host"], record=i["record"], needs=needs))
            elif verdict == LINKED and not refs:
                lowered = True
        self.last_paths = link_paths
        out |= {"relations": relations, "link_paths": link_paths, "link_gaps": len(gaps)}
        if lowered:  # W1 쪽 안전장치(19의 4.4절과 같은 글). 판단 못함은 낮추지 않는다
            out["likelihood"] = "낮음"
            out["steps"] = [HG.LINK_STEP, *[x for x in out["steps"] if x != HG.LINK_STEP]][:10]
        for line in extra:
            if line not in out["unknowns"]:
                out["unknowns"].append(line)

    def reask_text(self) -> str:
        """4.5절 되묻기 글. 마지막 결론에서 되물을 후보마다 길과 길 위의 기록 상태를 싣는다."""
        parts = [G.REASK_HEAD]
        for p in self.last_paths:
            if p["alert"] not in self.reask_for:
                continue
            parts.append(G.REASK_ALERT.format(alert=p["alert"]))
            parts += [G.REASK_PATH.format(path=G.PATH_SEP.join(hops)) for hops in p["paths"]]
            parts.append(G.REASK_ITEMS)
            for i in p["items"]:
                if i["state"] == hypo.SEEN and i["refs"]:
                    parts.append(G.REASK_ITEM_REFS.format(host=i["host"], record=i["record"], state=i["state"], refs=", ".join(i["refs"])))
                else:
                    parts.append(G.REASK_ITEM.format(host=i["host"], record=i["record"], state=i["state"]))
        parts.append(G.REASK_TAIL)
        return "".join(parts)

    def audit(self, shown: dict | None, reasons: list[str], held: bool) -> dict:
        d: dict[str, Any] = {"candidates": len(self.cands)}
        if shown and "relations" in shown:
            rel = shown["relations"]
            d |= {"verdicts": {v: sum(r["verdict"] == v for r in rel) for v in VERDICTS}, "gaps": shown.get("link_gaps", 0),
                  "linked_no_refs": sum(r["verdict"] == LINKED and not r["refs"] for r in rel),
                  "refs_dropped": sum(r.get("refs_dropped", 0) for r in rel)}
        mine = [r for r in reasons if r in REASK_REASONS]
        d |= {"reask": int(held and bool(mine)), "reask_reasons": mine}
        return d

    # ---- 판 고정 (쓰기 단계에서 부른다)
    def leave_mark(self, s, scope: str, agent_cd: str) -> None:
        """후보를 골랐고 이 조사가 아직 판을 고정하지 않았으면 표지 항목 하나를 남긴다(처음 읽은 판을 끝까지 쓴다, AI 10 5.3절)."""
        from ..sg import tools as sgtools
        from ..tl.route import Shaper

        if not self.cands or self.row is None or sgtools.pinned_row(s, scope) is not None:
            return
        sh = Shaper(s, scope=scope, agent_cd=agent_cd, tool_cd=MARK_TOOL)
        sh.shape({"hosts": [c.node["name"] for c in self.cands]}, {"hosts": KIND_OPS}, grade=GRADE_CONFIDENTIAL, origin=ORIGIN_OWN,
                 source_system="hub", section=f"{sgtools.GRAPH_SECTION}{self.row.graph_hash[:12]}")
        s.flush()


def head_of(stored: Any) -> dict:
    """되돌렸던 결론을 확정할 때(`_finalize_held`)의 응답 머리. 되돌릴 때 그 줄에 남긴 후보 목록."""
    return {"link_candidates": list(stored) if isinstance(stored, list) else []}


def _title(s, scope: str, agent_cd: str, a) -> str:
    """앞 경보 제목: 대외비면 생략, 아니면 가명 처리 → 출력 정리 → 주입 의심이면 가림(모델에 보이는 다른 글과 같은 함수)."""
    from . import gateway

    if judge(a.grade, ORIGIN_OWN, active_rules()).route == META_ONLY:
        return WITHHELD_TEXT
    raw = a.title or ""
    t = sanitize.clean_output(gateway.tokenize(s, scope, agent_cd, raw)[0], TITLE_MAX)[0]
    return SUSPECT_WITHHELD_TEXT if is_suspect(raw) or is_suspect(t) else (t or "-")


def select(s, scope: str, ic, inv, agent_cd: str, fixed: list[int] | None = None) -> LinkTurn:
    """앞 경보 후보를 고른다(4.1절). `fixed`(첫 호출 때 고른 번호)를 주면 그 안에서만 고른다(차례마다 같은 후보)."""
    from sqlalchemy import or_, select as sql

    from plant_common.codes import code, code_name

    from ..op import drill
    from ..op.investigate import alerts_of
    from ..op.models import OpAlert
    from ..sg import config as sgconfig
    from ..sg import graph as sg
    from ..sg import tools as sgtools
    from ..tl.tools import _prior_cases

    turn = LinkTurn(mode=ic.link_check)
    sgc = sgconfig.current()
    row = sgtools.row_for(s, scope) if sgc.enabled else None
    if row is None or not sgtools.row_allowed(row, ic, sgc):
        turn.skipped = NO_GRAPH
        return turn
    g = sg.open_graph(row)
    turn.graph, turn.row = g, row
    mine = alerts_of(s, inv.inv_seq)
    starts = [a.occurred_at or a.received_at for a in mine]
    if not starts:
        return turn
    turn.first = first = min(starts)
    dsts: list[dict] = []
    for a in mine:
        n = _server(g, a.asset)
        if n is not None and all(n["id"] != d["id"] for d in dsts):
            dsts.append(n)
    if not dsts:
        turn.skipped = NO_HOST
        return turn
    lo = first - timedelta(minutes=ic.link_window_min)
    q = sql(OpAlert).where(drill.only_alerts(s, scope), OpAlert.alert_seq.not_in([a.alert_seq for a in mine]),
                           OpAlert.severity.in_([code("1040", n, session=s) for n in SEVERITIES]),
                           or_(OpAlert.occurred_at >= lo, OpAlert.received_at >= lo))
    if fixed is not None:
        q = q.where(OpAlert.alert_seq.in_(fixed or [-1]))
    rows = [a for a in s.scalars(q.limit(500)) if lo <= (a.occurred_at or a.received_at) < first]
    rows.sort(key=lambda a: (a.occurred_at or a.received_at, a.alert_seq), reverse=True)  # 가까운 시각 순
    for a in rows:
        if judge(a.grade, ORIGIN_OWN, active_rules()).route == EXCLUDED:
            continue
        src = _server(g, a.asset)
        if src is None or any(src["id"] == d["id"] for d in dsts):
            continue
        for d in dsts:
            if (ps := paths(g, src, d)):
                break
        else:
            continue
        turn.cands.append(Cand(alert=a.alert_seq, at=a.occurred_at or a.received_at, node=src, dst=d, severity=code_name(a.severity),
                               title=_title(s, scope, agent_cd, a), paths=ps))
        if len(turn.cands) >= ic.link_max:
            break
    if turn.cands:
        prior = _prior_cases(s, turn.seqs, scope)
        for c in turn.cands:
            c.case = prior.get(c.alert)
    return turn
