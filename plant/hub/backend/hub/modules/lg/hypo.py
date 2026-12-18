"""가설 중심 조사(AI 19 4절): 도구 `hypothesize`, 가설마다의 확인 목록, 조회 기록으로 센 상태, 결론의 `hypotheses` 칸 검사.

`[lg.investigate] hypotheses`가 `off`면 이 모듈은 쓰이지 않는다(`investigate.py`의 `Plan.hypo`가 None). 그래서 머리말·도구·결론·응답이 이 장치 전과 같다.

허브가 하는 일(모델이 지키기를 기대하지 않는다):
- `hypothesize`는 에이전트가 실행하는 도구가 아니다(`conclude`처럼 허브 안에서 처리). 매니페스트와 설치 동의는 그대로다.
- 끝난 기록 조회(`rec.*`·`ops.*`)가 `hypo_min_calls`번이 되기 전에는 받지 않는다(`too_early`). 조사 한 건에 `hypo_max_rounds`번, 가설은 모두 다섯 개까지.
- `basis`는 이 조사에서 보여 준 ref만 남긴다(남은 것이 없으면 그 가설을 받지 않는다). `card`는 보여 준 카드만(아니면 카드 없이).
  `host`는 구성 정보에 있는 이름만(구성 정보를 쓸 수 없으면 이 조사에서 본 기록·경보에 나온 이름만, 아니면 서버 없이 → 경보 자산).
- 확인 목록: 카드가 있고 관계가 든 지식 판이 있으면 `kb.related`와 같은 계산(`kb/related.py`의 `compute`), 아니면 성격별 기본 목록(`hypo_guide.DEFAULT_LISTS`).
  허브가 부르는 이 계산은 모델의 `kb.related` 횟수에 세지 않고, 구성 정보를 읽었으면 조사당 그래프 항목 수에는 센다(`related.hub_collect`).
- 상태는 이 조사의 조회 기록으로 허브가 센다: 도구가 같고, 인자 host·src·dst가 그 서버이고, 시각 범위(없으면 조회 때부터 6시간 전)가
  첫 경보 `change_window_min`분 전부터 첫 경보까지를 덮는 끝난 조회가 있으면 `봤음`(결과 있음)·`봤음·비어 있음`. 모델이 "봤다"고 쓴 것은 쓰지 않는다.
- 결론: 채택은 하나까지(뒤의 것은 `판단 못함`), 빠진 가설은 `판단 못함`. 채택 가설에 `안 봄`이 남으면 `높음`→`있음`, 잇는 기록 항목이 `안 봄`이면
  `낮음`과 확인 순서 맨 앞에 허브의 글. 채택이 없으면 `있음`을 넘지 않는다. 채택 가설의 `수집 안 함`·`모름` 항목은 정해진 글로 unknowns에 더한다.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from plant_common.integration.ai_read import parse_time

from ..kb import related as kbrelated
from ..tl.registry import TOOLS
from ..tl.route import is_suspect
from . import hypo_guide as G
from . import sanitize, work_guide
from .gateway import SUSPECT_WITHHELD_TEXT
from .providers import ToolSpec

HYPO = "hypothesize"
MODES = ("off", "mark", "reask")
NATURES = tuple(n for n in work_guide.NATURES if n != "모름")
ADOPT, DROP, UNSURE = "채택", "버림", "판단 못함"
VERDICTS = (ADOPT, DROP, UNSURE)
NOT_SEEN, SEEN, SEEN_EMPTY, NOT_COLLECTED, BLOCKED_ONLY, UNKNOWN = "안 봄", "봤음", "봤음·비어 있음", "수집 안 함", "차단만", "모름"
SEEN_STATES = (SEEN, SEEN_EMPTY)
REASK_REASONS = ("checklist", "no_hypotheses")  # 이 장치의 되묻기 사유(D2의 changes·cause_cut과 한 번을 함께 쓴다)
C_HUB = "허브처리"  # 허브 안에서 처리한 hypothesize(에이전트에게 주지 않고, 조회 횟수에 세지 않는다)
H_WAIT = "허브대기"  # 모델 단계를 읽은 직후, 허브가 처리하기 전(저장되지 않는다)
MAX_TOTAL, MAX_ITEMS, MAX_BASIS, MAX_ROWS = 5, 3, 5, 10
LIST_CHARS = 3000
REC_DEFAULT = timedelta(hours=6)  # 시각 인자가 없는 조회의 범위(tl/tools.py `_rec_span`과 같다)
SHOW_REFS = 3
_STATE_OF = {"수집": NOT_SEEN, "수집안함": NOT_COLLECTED, "해당없음": NOT_COLLECTED, "차단만": BLOCKED_ONLY, "모름": UNKNOWN}
_PAIR = re.compile(r"(.+?)\s*\((.+?)\)")


def wire(tool_cd: str) -> str:
    return tool_cd.replace(".", "_")


# ---------------------------------------------------------------- 모델에 보이는 선언과 지침


def tool_spec() -> ToolSpec:
    s = {"type": "string"}
    item = {"type": "object", "properties": {
        "name": {**s, "description": G.NAME_DESC},
        "nature": {**s, "enum": list(NATURES), "description": G.NATURE_DESC},
        "host": {**s, "description": G.HOST_DESC},
        "card": {**s, "description": G.CARD_DESC},
        "basis": {"type": "array", "items": dict(s), "description": G.BASIS_DESC}}, "required": ["name", "nature", "basis"]}
    return ToolSpec(HYPO, G.HYPO_DESC, {"type": "object", "properties": {"items": {"type": "array", "items": item, "description": G.ITEMS_DESC}},
                                        "required": ["items"]})


def with_hypotheses(spec: ToolSpec) -> ToolSpec:
    """`conclude` 선언에 필수 칸 `hypotheses`를 더한 사본."""
    params = copy.deepcopy(spec.parameters)
    s = {"type": "string"}
    params["properties"]["hypotheses"] = {
        "type": "array", "description": G.CONCLUDE_DESC,
        "items": {"type": "object", "properties": {"id": {**s, "description": G.ID_DESC},
                                                   "verdict": {**s, "enum": list(VERDICTS), "description": G.VERDICT_DESC},
                                                   "why": {**s, "description": G.WHY_DESC}, "link": {**s, "description": G.LINK_DESC}},
                  "required": ["id", "verdict", "why"]}}
    params["required"].append("hypotheses")
    return ToolSpec(spec.name, spec.description, params)


_RULE_NO = re.compile(r"(?m)^(\d+)\. ")


def rules_in(text: str, tail: str) -> str:
    """머리말(`tail` 앞까지가 지침)의 마지막 번호 다음에 네 줄을 붙인다(`kb_guide.add_rules`와 같은 방식)."""
    i = text.find(tail) if tail else -1
    head, rest = (text[:i], text[i:]) if i >= 0 else (text, "")
    n = max((int(x) for x in _RULE_NO.findall(head)), default=0)
    return head + "".join(f"{n + k + 1}. {r}" for k, r in enumerate(G.HYPO_RULES)) + rest


# ---------------------------------------------------------------- 한 차례의 가설 상태


def _when(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(v).replace(tzinfo=None) if isinstance(v, str) else None
    except ValueError:
        return None


def _span_time(v: Any, name: str) -> datetime | None:
    if not isinstance(v, str) or not v:
        return None
    try:
        return parse_time(v, name).replace(tzinfo=None)
    except Exception:  # noqa: BLE001  모양이 틀린 값은 시각이 없는 것으로 본다
        return None


@dataclass
class HypoTurn:
    """이 차례에서 허브가 아는 가설과 조회 기록. `_open_turn`이 만들고 `_call`이 가설을 받으면 더한다."""

    mode: str
    min_calls: int
    max_rounds: int
    known: dict[str, str]  # 보여 준 ref → 도구 코드
    times: dict[str, datetime]  # 보여 준 ref → 기록 시각
    inv_refs: frozenset[str]  # prior_cases가 켜졌을 때: 이미 조사한 경보의 자료(inv_ 칸)
    cards: dict[str, str]  # 보여 준 카드 ref → 기법 번호
    window: tuple[datetime, datetime] | None  # (첫 경보 - change_window_min, 첫 경보)
    alert_host: str | None
    alert_record: str  # 오탐 기본 목록의 기록 종류(경보를 만든 기록)
    done: list[dict]  # 끝난 기록 조회 {"tool", "args", "refs", "at"}
    records_done: int
    hypos: list[dict] = field(default_factory=list)
    rounds: int = 0
    seen_hosts: frozenset[str] = frozenset()  # 구성 정보가 없을 때 받는 서버 이름(이 조사의 기록·경보에 나온 것)
    sys_graph: Any = None  # 서버 이름 맞추기(sg Graph). 이 공급자에게 보낼 수 있는 판일 때만
    out_hosts: frozenset[str] = frozenset()  # 출력 정리에서 남기는 도메인·파일 이름(investigate의 Plan과 같다)
    out_files: frozenset[str] = frozenset()
    kb: Any = None  # 이 차례의 지식 검색(`kb.invest.KbTurn`). 있으면 가설 글에서 보여 준 적 없는 기법 번호를 지운다(다른 결론 글과 같은 규칙)
    taken: int = 0  # 이 차례에 받은 가설 수
    dropped: int = 0  # 이 차례에 뺀 가설 수
    _got: dict = field(default_factory=dict)

    # ---- 글 정리
    def clean(self, v: Any, limit: int) -> str:
        t = sanitize.clean_output(v if isinstance(v, str) else "", limit, self.out_hosts, self.out_files)[0]
        return SUSPECT_WITHHELD_TEXT if t and is_suspect(t) else t

    def ids(self, v: Any) -> tuple[Any, int]:
        """이 조사에서 보여 준 적 없는 기법 번호를 지운다(`KbTurn.scrub_text`). `[kb]`가 꺼져 있으면 다른 결론 글처럼 그대로 둔다."""
        return self.kb.scrub_text(v) if self.kb is not None else (v, 0)

    # ---- 서버 이름
    def key(self, host: Any) -> str | None:
        if not isinstance(host, str) or not host.strip():
            return None
        t = host.strip()
        if self.sys_graph is not None:
            n = self.sys_graph.resolve(t)
            if n is not None:
                return "node:" + n["id"]
        m = _PAIR.fullmatch(t)
        return (m.group(1).strip() if m else t).lower()

    def _host(self, v: Any) -> str | None:
        t = self.clean(v, 100)
        if not t or t == SUSPECT_WITHHELD_TEXT:
            return None
        if self.sys_graph is not None:
            n = self.sys_graph.resolve(t)
            return n["name"] if n is not None and n["type"] not in ("구역", "저장소") else None
        m = _PAIR.fullmatch(t)
        return t if (m.group(1).strip() if m else t).lower() in self.seen_hosts else None

    # ---- 상태 세기 (4.2절)
    def _covers(self, c: dict) -> bool:
        if self.window is None or "since" not in TOOLS[c["tool"]].schema.get("properties", {}):
            return True  # 시각 인자가 없는 도구(rec.processes: 가장 최근 목록)
        until = _span_time(c["args"].get("until"), "until") or c["at"]
        since = _span_time(c["args"].get("since"), "since") or until - REC_DEFAULT
        return since <= self.window[0] and until >= self.window[1]

    def count(self, it: dict) -> tuple[str, list[str], str | None]:
        base = it["base"]
        if base == NOT_COLLECTED or not it.get("tool"):
            return base, [], None
        hk = self.key(it.get("host"))
        best = None
        if hk is not None:
            for c in self.done:
                if c["tool"] != it["tool"] or not self._covers(c):
                    continue
                if hk not in {self.key(c["args"].get(k)) for k in ("host", "src", "dst")}:
                    continue
                if c["refs"]:
                    best = c
                    break
                best = best or c
        if best is None:
            return (base if base in (BLOCKED_ONLY, UNKNOWN) else NOT_SEEN), [], None
        return (SEEN if best["refs"] else SEEN_EMPTY), list(best["refs"][:5]), G.BLOCKED_NOTE if base == BLOCKED_ONLY else None

    def items_of(self, h: dict, link: str | None = None) -> list[dict]:
        out = []
        for it in h["items"]:
            if it["record"] == G.LINK_RECORD:  # 허브는 잇는지를 판단할 수 없다: 결론의 link로만 채운다(4.4절)
                st, refs, note = (SEEN, [link], None) if link else (NOT_SEEN, [], None)
            else:
                st, refs, note = self.count(it)
            d = {"hypothesis": h["id"], "id": it["id"], "record": it["record"], "tool": wire(it["tool"]) if it.get("tool") else None,
                 "host": it.get("host"), "needs": list(it["needs"]), "state": st, "refs": refs}
            if note:
                d["note"] = note
            out.append(d)
        return out

    # ---- hypothesize 처리 (4.1절)
    def take(self, s, scope: str, agent_cd: str, call: dict) -> dict:
        """`_read`가 남긴 `허브대기` 줄을 처리한다. 받았으면 상태 `허브처리`, 아니면 `거절`과 오류 코드."""
        args = call.pop("_args", None)
        base = {k: v for k, v in call.items()}

        def refuse(code: str, msg: str, dropped: int = 0) -> dict:
            self.dropped += dropped
            return base | {"status": "거절", "error": code, "message": msg, "dropped": dropped}

        if self.records_done < self.min_calls:
            return refuse("too_early", G.TOO_EARLY)
        if self.rounds >= self.max_rounds:
            return refuse("too_many_rounds", G.TOO_MANY_ROUNDS)
        items = args.get("items") if isinstance(args, dict) else None
        lo = 2 if self.rounds == 0 else 1
        if not isinstance(items, list) or not lo <= len(items) <= MAX_ITEMS:
            return refuse("invalid_args", G.BAD_ITEMS.format(lo=lo, hi=MAX_ITEMS))
        taken, dropped = [], 0
        names = {h["name"] for h in self.hypos}
        for x in items:
            h = self._one(x)
            if h is None or h["name"] in names or len(self.hypos) + len(taken) >= MAX_TOTAL:
                dropped += 1
                continue
            names.add(h["name"])
            taken.append(h)
        if not taken:
            return refuse("no_hypothesis", G.NONE_TAKEN, dropped)
        for h in taken:
            h["id"] = f"H{len(self.hypos) + 1}"
            h["round"] = self.rounds + 1
            h["items"] = self._items(s, scope, agent_cd, h)
            self.hypos.append(h)
        self.rounds += 1
        self.taken += len(taken)
        self.dropped += dropped
        msg = G.TAKEN.format(ids=", ".join(h["id"] for h in taken)) + (G.DROPPED.format(n=dropped) if dropped else "")
        return base | {"status": C_HUB, "error": None, "message": msg, "hypotheses": taken, "dropped": dropped}

    def _one(self, x: Any) -> dict | None:
        if not isinstance(x, dict):
            return None
        name = self.ids(self.clean(x.get("name"), 100))[0]
        nature = x.get("nature")
        if not name or nature not in NATURES:
            return None
        raw = x.get("basis") if isinstance(x.get("basis"), list) else []
        basis = list(dict.fromkeys(r.strip() for r in raw[:20] if isinstance(r, str) and r.strip() in self.known))[:MAX_BASIS]
        if not basis:
            return None
        card = x.get("card").strip() if isinstance(x.get("card"), str) else None
        return {"name": name, "nature": nature, "host": self._host(x.get("host")), "card": self.cards.get(card) if card else None, "basis": basis}

    def _collect(self, s, scope: str, agent_cd: str, host: str | None):
        """그 서버의 수집 상태(허브 계산). 같은 차례에서 같은 서버는 한 번만 읽는다."""
        if not host:
            return None
        k = self.key(host)
        if k not in self._got:
            self._got[k] = kbrelated.hub_collect(s, scope, agent_cd, host)
        return self._got[k]

    def _items(self, s, scope: str, agent_cd: str, h: dict) -> list[dict]:
        host = h["host"] or self.alert_host
        got = self._collect(s, scope, agent_cd, host)
        lines: list[tuple[str | None, list[str], str]] = []  # (기록 종류, 봐야 하는 것, 처음 상태)
        if h["card"]:
            look = kbrelated.hub_related(s, scope, h["card"], host, got)
            for x in (look or {}).get("look_at") or []:
                if x.get("record") in kbrelated.RECORD_TOOLS:
                    lines.append((x["record"], [str(n) for n in x.get("needs") or []], _STATE_OF.get(x.get("state"), UNKNOWN) if host else UNKNOWN))
                else:  # 우리 기록으로 볼 수 없는 기록 요소를 모은 줄
                    lines.append((None, [str(n) for n in x.get("needs") or []], NOT_COLLECTED))
        if not lines:  # 카드가 없거나, 관계가 든 판이 없거나, 짝이 없다: 성격별 기본 목록(4.3절)
            states = got[0] if got else None
            for rec, needs in G.DEFAULT_LISTS[h["nature"]]:
                rec = self.alert_record if rec == G.ALERT_RECORD else rec
                lines.append((rec, [needs], _STATE_OF.get(states.get(rec), UNKNOWN) if states and host else UNKNOWN))
        out = []
        for rec, needs, st in lines:
            out.append({"id": f"{h['id']}-{len(out) + 1}", "record": rec, "tool": kbrelated.RECORD_TOOLS.get(rec) if rec else None,
                        "host": host, "needs": needs, "base": st})
        if self._needs_link(h["basis"]):
            out.append({"id": f"{h['id']}-{len(out) + 1}", "record": G.LINK_RECORD, "tool": None, "host": host, "needs": [G.LINK_NEEDS],
                        "base": NOT_SEEN})
        return out

    def _needs_link(self, basis: list[str]) -> bool:
        """4.4절: basis 가운데 첫 경보 창보다 앞선 기록, 또는(prior_cases) 이미 조사한 경보의 자료가 있다."""
        for r in basis:
            at = self.times.get(r)
            if self.window is not None and at is not None and at < self.window[0]:
                return True
            if r in self.inv_refs:
                return True
        return False

    def _link_ok(self, link: Any, basis: list[str]) -> str | None:
        ref = link.strip() if isinstance(link, str) else None
        if not ref or ref not in self.known or ref in basis:
            return None
        at = self.times.get(ref)
        before = [self.times[b] for b in basis if b in self.times]
        if at is None or (before and at <= max(before)):
            return None
        return ref

    # ---- 모델에 보이는 [확인 목록] (4.6절)
    def section(self) -> str | None:
        if not self.hypos:
            return None
        esc = sanitize.escape_data
        blocks = []
        for h in self.hypos:
            head = f"{h['id']} {h['nature']} · {esc(h['name'])}" + (f" (카드 {h['card']})" if h["card"] else "")
            full, short, seen = [], [], []
            for i in self.items_of(h):
                host = esc(i["host"]) if i["host"] else G.NO_HOST
                what = f"{host} {i['record']}" if i["record"] else G.BLIND
                ln = f"  {i['id']} {what} · {esc(', '.join(i['needs']))} · {i['state']}"
                if i["refs"]:
                    ln += " " + " ".join(i["refs"][:SHOW_REFS])
                if i.get("note"):
                    ln += f" ({i['note']})"
                full.append(ln)
                if i["state"] in SEEN_STATES:
                    seen.append(i["id"])
                else:
                    short.append(ln)
            blocks.append((head, full, short, seen))
        text = "\n".join([G.LIST_HEAD, *(ln for head, full, _, _ in blocks for ln in (head, *full))])
        if len(text) > LIST_CHARS:  # 넘으면 봤음 항목부터 한 줄로 줄인다
            text = "\n".join([G.LIST_HEAD, *(ln for head, _, short, seen in blocks
                                              for ln in (head, *short, *([f"  봤음 {len(seen)}개: {', '.join(seen)}"] if seen else [])))])
        if len(text) > LIST_CHARS:
            text = text[: LIST_CHARS - 2] + "\n…"
        return text

    def head(self) -> dict:
        """응답 머리(결론 밖)의 칸: 지금까지 받은 가설(판정 없이)과 목록."""
        return {"hypotheses": [{k: h[k] for k in ("id", "name", "nature", "host", "card")} for h in self.hypos],
                "checklist": [i for h in self.hypos for i in self.items_of(h)]}

    # ---- 결론 (4.5절)
    def finish(self, out: dict, raw: dict, text) -> None:
        """결론의 `hypotheses`를 검사해 `hypotheses`·`checklist`·`check_gaps`·`rejected_unchecked`를 채우고 가능성·확인 순서·unknowns를 고친다.
        `text`는 결론 글 정리(지운 곳을 센다)."""
        ids = {h["id"] for h in self.hypos}
        said: dict[str, tuple[str, str, Any]] = {}
        order: list[str] = []
        rows = raw.get("hypotheses") if isinstance(raw.get("hypotheses"), list) else []
        for x in rows[:MAX_ROWS]:
            if not isinstance(x, dict):
                continue
            hid = str(x.get("id") or "").strip().upper()
            if hid not in ids or hid in said:
                continue
            why = text(x.get("why"), 200)
            said[hid] = (x.get("verdict") if x.get("verdict") in VERDICTS else UNSURE, SUSPECT_WITHHELD_TEXT if why and is_suspect(why) else why,
                         x.get("link"))
            order.append(hid)
        adopted = [h for h in order if said[h][0] == ADOPT]
        for h in adopted[1:]:  # 채택은 하나까지: 앞의 것만 둔다
            said[h] = (UNSURE, said[h][1], said[h][2])
        table, checklist, unchecked, extra = [], [], [], []
        gaps, link_missing, removed = 0, False, 0
        for h in self.hypos:
            verdict, why, link = said.get(h["id"], (UNSURE, "", None))
            ok = self._link_ok(link, h["basis"]) if any(i["record"] == G.LINK_RECORD for i in h["items"]) else None
            items = self.items_of(h, ok)
            name, n1 = self.ids(h["name"])
            why, n2 = self.ids(why)
            removed += n1 + n2
            table.append({"id": h["id"], "name": name or "-", "nature": h["nature"], "host": h["host"], "card": h["card"], "verdict": verdict,
                          "why": why, "link": ok})
            checklist += items
            if verdict == ADOPT:
                gaps = sum(i["state"] == NOT_SEEN for i in items)
                link_missing = any(i["record"] == G.LINK_RECORD and i["state"] == NOT_SEEN for i in items)
                for i in items:
                    host, needs = i["host"] or G.NO_HOST, ", ".join(i["needs"])
                    if i["state"] == NOT_COLLECTED:
                        extra.append(G.UNKNOWN_NOT_COLLECTED.format(host=host, record=i["record"], needs=needs) if i["record"]
                                     else G.UNKNOWN_BLIND.format(host=host, needs=needs))
                    elif i["state"] == UNKNOWN:
                        extra.append(G.UNKNOWN_STATE.format(host=host, record=i["record"], needs=needs))
            elif verdict == DROP and not any(i["state"] in SEEN_STATES for i in items) and any(i["state"] == NOT_SEEN for i in items):
                unchecked.append(h["id"])
        out |= {"hypotheses": table, "checklist": checklist, "check_gaps": gaps, "rejected_unchecked": unchecked,
                "no_hypotheses": not self.hypos}  # 가설을 하나도 받지 않은 결론(hypothesize와 conclude를 같은 단계에 낸 것도 같다)
        if removed:
            out["kb_ids_removed"] = out.get("kb_ids_removed", 0) + removed
        if out["likelihood"] == "높음" and (not adopted or gaps):  # 가설이 없으면 채택도 없다: 있음을 넘지 않는다
            out["likelihood"] = "있음"
        if link_missing:
            out["likelihood"] = "낮음"
            out["steps"] = [G.LINK_STEP, *[x for x in out["steps"] if x != G.LINK_STEP]][:10]
        for line in extra:
            if line not in out["unknowns"]:
                out["unknowns"].append(line)

    def reask_text(self, conclusion: dict, reasons: list[str] | None = None) -> str:
        """4.5절 되묻기 글. 채택 가설의 `안 봄` 항목만 끼운다. 사유가 `no_hypotheses`면 가설 없이 낸 결론의 글."""
        if reasons is not None and "no_hypotheses" in reasons:
            return G.REASK_NO_HYPO
        h = next((x for x in conclusion.get("hypotheses") or [] if x.get("verdict") == ADOPT), None)
        if h is None:
            return ""
        items = [i for i in conclusion.get("checklist") or [] if i["hypothesis"] == h["id"] and i["state"] == NOT_SEEN]
        lines = [G.REASK_ITEM.format(item=i["id"], host=i["host"] or G.NO_HOST, record=i["record"] or G.BLIND, needs=", ".join(i["needs"]))
                 for i in items]
        return "".join([G.REASK_HEAD.format(h=h["id"], n=len(items)), *lines, G.REASK_TAIL])

    def audit(self, shown: dict | None, reasons: list[str], held: bool) -> dict:
        d: dict[str, Any] = {"count": len(self.hypos), "taken": self.taken, "dropped": self.dropped, "rounds": self.rounds}
        if shown:
            d |= {"check_gaps": shown.get("check_gaps", 0), "rejected_unchecked": len(shown.get("rejected_unchecked") or []),
                  "adopted": sum(h.get("verdict") == ADOPT for h in shown.get("hypotheses") or []), "no_hypotheses": bool(shown.get("no_hypotheses"))}
        mine = [r for r in reasons if r in REASK_REASONS]
        d |= {"reask": int(held and bool(mine)), "reask_reasons": mine}
        return d


def head_of(conclusion: dict) -> dict:
    """되돌렸던 결론을 확정할 때(`_finalize_held`)의 응답 머리: 결론의 표에서 판정을 뺀 것."""
    return {"hypotheses": [{k: h.get(k) for k in ("id", "name", "nature", "host", "card")} for h in conclusion.get("hypotheses") or []],
            "checklist": list(conclusion.get("checklist") or [])}


def prepare(s, scope: str, ic, inv, m, answered: list, known: dict[str, str], kb, hosts: frozenset[str], files: frozenset[str]) -> HypoTurn:
    """`[lg.investigate] hypotheses`가 켜진 차례의 가설 상태. `answered`는 끝난 차례(`lg_invest_turn`), `m`은 조사 자료(`investigate.Material`)."""
    import json

    from plant_common.codes import code_name

    from ..op.investigate import alerts_of
    from ..sg import config as sgconfig
    from ..sg import graph as sg
    from ..sg import tools as sgtools

    alerts = alerts_of(s, inv.inv_seq)
    starts = [a.occurred_at or a.received_at for a in alerts]
    window = (min(starts) - timedelta(minutes=ic.change_window_min), min(starts)) if starts else None
    sgc = sgconfig.current()
    row = sgtools.row_for(s, scope) if sgc.enabled else None
    sys_graph = sg.open_graph(row) if row is not None and sgtools.row_allowed(row, ic, sgc) else None
    done, hypos, rounds = [], [], 0
    for t in answered:
        for c in json.loads(t.calls):
            tool = str(c.get("tool") or "")
            if c.get("status") == "완료" and tool.startswith(("rec.", "ops.")) and tool in TOOLS:
                done.append({"tool": tool, "args": c.get("args") or {}, "refs": list(c.get("refs") or []), "at": t.created_at})
            elif tool == HYPO and c.get("status") == C_HUB:
                hypos += c.get("hypotheses") or []
                rounds += 1
    times, inv_refs, seen = {}, set(), set()
    for r in known:
        if r not in m.items:
            continue
        view = m.block(r)[1].view or {}
        if (at := _when(m._time(r))) is not None:
            times[r] = at
        if ic.prior_cases and any(str(k).startswith("inv_") for k in view):
            inv_refs.add(r)
        for k in ("host", "src", "dst", "asset"):
            v = view.get(k)
            if isinstance(v, str) and v.strip():
                pm = _PAIR.fullmatch(v.strip())
                seen.add((pm.group(1).strip() if pm else v.strip()).lower())
    asset = next((a.asset for a in alerts if a.asset), None)
    turn = HypoTurn(mode=ic.hypotheses, min_calls=ic.hypo_min_calls, max_rounds=ic.hypo_max_rounds, known=dict(known), times=times,
                    inv_refs=frozenset(inv_refs), cards={r: x["id"] for r, x in (kb.cards.items() if kb is not None else [])}, window=window,
                    alert_host=None, alert_record="통신" if any(code_name(a.source) == "방화벽" for a in alerts) else "로그", done=done,
                    records_done=len(done), hypos=hypos, rounds=rounds, sys_graph=sys_graph, out_hosts=hosts, out_files=files, kb=kb)
    for a in alerts:
        if a.asset:
            pm = _PAIR.fullmatch(a.asset.strip())
            seen.add((pm.group(1).strip() if pm else a.asset.strip()).lower())
    turn.seen_hosts = frozenset(seen)
    if asset:  # 경보 자산: 구성 정보의 이름으로 맞추고, 못 맞추면 정리한 글 그대로
        turn.alert_host = turn._host(asset) or turn.clean(asset, 100) or None
        if turn.alert_host == SUSPECT_WITHHELD_TEXT:
            turn.alert_host = None
    return turn
