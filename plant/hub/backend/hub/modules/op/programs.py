"""프로그램 대조(AI 18): 사고 서버의 프로세스 기록을 시스템 구성(AI 10)의 평소 프로그램(`baseline`)과 견주고, "장애·오탐이었다"는 결론을 허브가 막는다.

원칙(1절): 공격자가 쓸 수 없는 자료로 허브가 확인한 사실을 모델에게 준다. 구성은 저장소의 정의 파일에서 만들고 사람이 적용한 판(`sg_graph`의 `적용`)이라
사고 서버를 빼앗은 공격자가 고칠 수 없다. 모델이 구성 조회 도구를 부르지 않아도 허브가 스스로 견줘 첫 글에 적는다.

- 판: 지금 `적용`인 판 하나. `[sg] enabled`·`model_tools`와 따로 동작한다(5절). 시연 전용 공급자(`demo_data_only`)에는 `demo: true`인 판만 쓴다.
- 서버(2절): 조사 건의 경보 자산(승인된 작업과 같은 읽기, `works.asset_name`). 경보 차례대로 최대 `MAX_HOSTS`대.
- 프로세스: 그 서버의 `op_record`(종류 `프로세스`) 가운데 **첫 경보 `WINDOW_MIN`분 전부터 조사를 연 때까지**(양 끝 포함) 본 것. 명령줄이 같은 것은 하나로 센다.
- 맞음: 명령줄 **전체**(공백 하나로 나눈 낱말)가 그 서버의 `baseline` 꼴 하나(프로그램 + 인자)와 낱말마다 같다. 포트 자리(`포트`·`<포트>`)에는 구성에 있는
  그 서버의 포트만 온다. 이름만 같은 것(`/tmp/.cache/nc …`), 인자가 다른 것, 대소문자·빈칸 장난은 맞지 않는다. 정규화해서 억지로 맞추지 않는다.
- 상태: `밖 있음`(구성에 없는 프로그램이 하나 이상) · `모두 구성에 있음` · `견줄 자료 없음`(판이 없음·쓸 수 없는 판·구성에 서버가 없음·꼴이 비었음·기록 없음,
  또는 기록이 상한에서 잘렸는데 밖의 것이 보이지 않음: 잘린 쪽에 있을 수 있다). `견줄 자료 없음`은 이상 없음이 아니다.
  상한은 둘이다: 이 파일이 읽는 `MAX_RECORDS`, 수집기가 묶음(서버·본 시각)마다 보내는 `COLLECTOR_PROC_CAP`.
- 강제(4절): 결론의 `nature`가 `장애·실수`·`오탐`이고, `밖 있음`인 서버가 있고, 승인된 작업(AI 17)이 `확인`이 아니면 가능성을 `낮음`으로 내리고 확인 순서 맨 앞에
  허브의 글을 넣는다. `submit`·메일·화면은 에이전트가 올린 값이 아니라 허브가 저장한 결론의 `program_check`를 쓴다.
- 프로그램 이름은 공격자가 지은 글이다. 가명 처리 뒤 사실 값 뽑기(`gateway.kept_name`)를 통과한 것만 적는다. 인자는 적지 않는다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import OpInvestigation, OpRecord

OUTSIDE, INSIDE, NO_DATA = "밖 있음", "모두 구성에 있음", "견줄 자료 없음"
STATES = (OUTSIDE, INSIDE, NO_DATA)
NATURES_ENFORCED = ("장애·실수", "오탐")
MAX_HOSTS, MAX_NAMES, MSG_NAMES = 5, 5, 3
WINDOW_MIN = 60
MAX_RECORDS = 5000  # 서버 하나에서 읽는 기록의 상한(그 창 안, 앞에서부터)
# 수집기는 컨테이너 하나에서 프로세스를 이만큼만 보낸다(`plantcollect/records.py`의 PROC_CAP). 잘렸다는 표시를 따로 보내지 않으므로
# 한 묶음(같은 서버·같은 본 시각)이 이 수에 닿으면 잘렸을 수 있는 것으로 본다
COLLECTOR_PROC_CAP = 200
PORT_SLOTS = ("포트", "<포트>")  # 수집기의 실제 꼴은 낱말 목록의 "포트", 손으로 쓴 명령줄 꼴은 "<포트>"
LOW = "낮음"

MSG_LOWERED = "{hosts}에서 시스템 구성에 없는 프로그램({names})이 돌고 있었습니다. 누가 넣었는지 확인하기 전에는 장애로 처리하지 말고 침해로 보고 확인하십시오."
# 사람이 보는 화면·메일의 한 줄(허브의 값으로 만든다)
SAY_OUTSIDE = "{host}에서 시스템 구성에 없는 프로그램 {n}개를 보았습니다: {names}."
SAY_INSIDE = "{host}에서 본 프로그램은 모두 시스템 구성에 있습니다."
SAY_NO_DATA = "{host}는 견줄 자료가 없습니다. 이상이 없다는 뜻은 아닙니다."


def program_check_on() -> bool:
    from ..lg import config as lgconfig

    return lgconfig.current().investigate.program_check


# ---------------------------------------------------------------- 견주기 (2절)


def _args(v: Any) -> list[str] | None:
    if isinstance(v, list):
        return list(v) if all(isinstance(x, str) for x in v) else None
    if isinstance(v, str):
        return v.split(" ") if v else []
    return None


def fits(cmd: str, base: dict, ports: frozenset[str]) -> bool:
    """명령줄 하나가 `baseline` 꼴 하나와 낱말마다 같은가. 포트 자리에는 `ports`(구성에 있는 그 서버의 포트)만 온다."""
    args = _args(base.get("args"))
    program = base.get("program")
    if args is None or not isinstance(program, str) or not program:
        return False
    want, got = [program, *args], cmd.split(" ")
    if len(want) != len(got):
        return False
    return all((g in ports) if w in PORT_SLOTS else (w == g) for w, g in zip(want, got))


# 스크립트를 대신 돌리는 프로그램. 이름만 적으면(`/bin/sh`) 무엇이 돌았는지 알 수 없어 스크립트의 경로를 적는다
RUNNERS = re.compile(r"(?:/usr)?(?:/local)?(?:/bin/)?(?:sh|bash|dash|ash|busybox|perl|ruby|node|python(?:\d(?:\.\d+)?)?)")


def shown_name(cmd: str) -> str:
    """명령줄에서 사람과 모델에게 적을 이름 하나. 셸·해석기가 첫 인자로 절대 경로의 스크립트를 받았으면 그 경로, 아니면 첫 낱말.
    견주기에는 쓰지 않는다(견주기는 명령줄 전체로 한다). 돌려준 이름도 사실 값 뽑기를 거쳐야 한다."""
    words = cmd.split(" ")
    if len(words) > 1 and RUNNERS.fullmatch(words[0]) and words[1].startswith("/"):
        return words[1]
    return words[0]


@dataclass
class Seen:
    cmd: str
    first_at: datetime


@dataclass
class HostCheck:
    host: str  # 경보 자산에서 읽은 이름(소문자)
    label: str  # 모델·사람에게 적는 이름(사실 값 뽑기를 거친 것)
    state: str
    seen: int = 0  # 본 명령줄 수(같은 것은 하나)
    outside: list[Seen] | None = None
    names: list[str] | None = None  # outside의 이름(사실 값 뽑기를 거친 것, 같은 차례)


@dataclass
class ModelPrograms:
    text: str  # 첫 글의 [프로그램 대조] 구역
    hosts: list[HostCheck]

    @property
    def outside_hosts(self) -> list[HostCheck]:
        return [h for h in self.hosts if h.state == OUTSIDE]

    def field(self, lowered: bool) -> dict:
        """결론의 `program_check` 칸(다른 에이전트와 약속한 모양)."""
        return {"hosts": [{"host": h.label, "state": h.state, "outside": list((h.names or [])[:MAX_NAMES]), "count": len(h.outside or [])}
                          for h in self.hosts], "lowered": lowered}


def graph_for(s: Session, ic: Any):
    """견줄 판: 지금 `적용`인 판. 쓸 수 없으면 None(모든 서버가 `견줄 자료 없음`). 시연 전용 공급자에는 `demo: true`인 판만."""
    from ..sg import graph as sg

    row = sg.active(s)
    if row is None or (ic.demo_data_only and not row.demo):
        return None
    try:
        return sg.open_graph(row)
    except Exception:  # noqa: BLE001  풀 수 없는 판은 견줄 자료가 없는 것으로 본다(이상 없음으로 보지 않는다)
        return None


def _server(graph, host: str) -> dict | None:
    hits = [n for n in graph.nodes.values() if n.get("type") == "서버" and isinstance(n.get("name"), str) and n["name"].lower() == host]
    return hits[0] if len(hits) == 1 else None


def _label(s: Session, scope: str, agent_cd: str, text: str, unnamed: str) -> str:
    """공격자가 지었을 수 있는 이름 → 모델·사람에게 적을 이름. 가명 처리 → 사실 값 뽑기. 못 하면 `unnamed`."""
    from ..lg import gateway

    masked, _ = gateway.tokenize(s, scope, agent_cd, text)
    return gateway.kept_name(masked) or unnamed


def check_host(s: Session, graph, host: str, start: datetime, end: datetime) -> tuple[str, int, list[Seen]]:
    """(상태, 본 명령줄 수, 구성에 없는 명령줄). 기록이 없거나 견줄 꼴이 없으면 `견줄 자료 없음`."""
    node = _server(graph, host) if graph is not None else None
    base = [b for b in (node or {}).get("baseline") or [] if isinstance(b, dict)]
    if node is None or not base:
        return NO_DATA, 0, []
    ports = frozenset(str(p) for p in node.get("ports") or [] if isinstance(p, int) and not isinstance(p, bool))
    R = OpRecord
    rows = s.execute(select(R.body, R.at).where(R.kind == "프로세스", R.host == node["name"], R.at >= start, R.at <= end)
                     .order_by(R.at, R.record_seq).limit(MAX_RECORDS)).all()
    if not rows:
        return NO_DATA, 0, []
    first: dict[str, datetime] = {}
    batches: dict[datetime, int] = {}
    for body, at in rows:
        first.setdefault(body or "", at)
        batches[at] = batches.get(at, 0) + 1
    outside = [Seen(c, t) for c, t in first.items() if not any(fits(c, b, ports) for b in base)]
    if outside:
        return OUTSIDE, len(first), outside
    cut = len(rows) >= MAX_RECORDS or any(n >= COLLECTOR_PROC_CAP for n in batches.values())
    return (NO_DATA if cut else INSIDE), len(first), []


def hosts_of(alerts: list) -> list[str]:
    from .works import asset_name

    out: list[str] = []
    for a in alerts:
        h = asset_name(a.asset)
        if h is not None and h not in out:
            out.append(h)
    return out


def compute(s: Session, inv: OpInvestigation, scope: str, agent_cd: str, ic: Any) -> ModelPrograms:
    """조사 건 하나의 대조와 첫 글의 구역."""
    from ..lg import program_guide as g
    from .works import OK, alert_time, alerts_of, approved_work_on, asset_name, match

    alerts = alerts_of(s, inv.inv_seq)
    names = hosts_of(alerts)
    graph = graph_for(s, ic) if names else None
    start = min(alert_time(a) for a in alerts) - timedelta(minutes=WINDOW_MIN) if alerts else inv.opened_at
    checks: list[HostCheck] = []
    for host in names[:MAX_HOSTS]:
        state, seen, outside = check_host(s, graph, host, start, inv.opened_at)
        hc = HostCheck(host, _label(s, scope, agent_cd, host, g.UNNAMED_HOST), state, seen, outside)
        hc.names = [_label(s, scope, agent_cd, shown_name(x.cmd), g.UNNAMED) for x in outside[:MAX_NAMES]]
        checks.append(hc)
    lines = [g.PROGRAM_HEAD]
    for hc in checks:
        if hc.state == OUTSIDE:
            items = [g.ITEM.format(name=n, at=f"{x.first_at:%H:%M}") for n, x in zip(hc.names or [], hc.outside or [])]
            more = g.MORE.format(n=len(hc.outside or []) - len(items)) if len(hc.outside or []) > len(items) else ""
            line = g.LINE_OUTSIDE.format(host=hc.label, n=len(hc.outside or []), names=", ".join(items) + more)
            if approved_work_on() and match(s, [a for a in alerts if asset_name(a.asset) == hc.host]).state == OK:
                line += "." + g.WORK_HERE
            lines.append(line)
        elif hc.state == INSIDE:
            lines.append(g.LINE_INSIDE.format(host=hc.label, n=hc.seen))
        else:
            lines.append(g.LINE_NO_DATA.format(host=hc.label))
    if not names:
        lines.append(g.LINE_NO_HOST)
    elif len(names) > MAX_HOSTS:
        lines.append(g.LINE_CUT_HOSTS.format(k=MAX_HOSTS, n=len(names) - MAX_HOSTS))
    return ModelPrograms("\n".join(lines), checks)


def for_model(s: Session, inv: OpInvestigation, scope: str, agent_cd: str) -> ModelPrograms:
    from ..lg import config as lgconfig

    return compute(s, inv, scope, agent_cd, lgconfig.current().investigate)


# ---------------------------------------------------------------- 강제 (4절)


def message(hosts: list[dict]) -> str:
    """허브가 쓰는 경고 글. `hosts`는 결론의 `program_check.hosts` 가운데 `밖 있음`인 것."""
    names = [n for h in hosts for n in h.get("outside") or []][:MSG_NAMES]
    total = sum(max(int(h.get("count") or 0), len(h.get("outside") or [])) for h in hosts)
    listed = ", ".join(names) + (f" 외 {total - len(names)}개" if total > len(names) else "")
    return MSG_LOWERED.format(hosts=", ".join(h["host"] for h in hosts), names=listed)


def must_lower(nature: Any, programs: ModelPrograms, work: Any) -> bool:
    """세 조건이 모두 참인가: 성격이 `장애·실수`·`오탐`, `밖 있음`인 서버가 있음, 승인된 작업(AI 17)이 `확인`이 아님(꺼져 있으면 확인이 아니다)."""
    from .works import OK

    return nature in NATURES_ENFORCED and bool(programs.outside_hosts) and not (work is not None and getattr(work, "state", None) == OK)


def apply(out: dict, nature: Any, programs: ModelPrograms, work: Any) -> None:
    """`check_conclusion`이 부른다. `program_check` 칸을 더하고, 강제 조건이면 `낮음`과 경고 글."""
    lowered = must_lower(nature, programs, work)
    out["program_check"] = pc = programs.field(lowered)
    if lowered:
        out["likelihood"] = LOW
        out["steps"] = [message([h for h in pc["hosts"] if h["state"] == OUTSIDE]), *out["steps"]][:10]


# ---------------------------------------------------------------- 에이전트를 믿지 않기: 결과를 받을 때와 보일 때


def stored_check(s: Session, scope: str) -> tuple[dict | None, dict]:
    """허브가 저장한 결론의 `program_check`(모양이 맞을 때만)와 그 결론."""
    from .works import stored_conclusion

    stored = stored_conclusion(s, scope) or {}
    pc = stored.get("program_check")
    if not isinstance(pc, dict) or not isinstance(pc.get("hosts"), list):
        return None, stored
    hosts = [h for h in pc["hosts"] if isinstance(h, dict) and isinstance(h.get("host"), str) and h.get("state") in STATES]
    return {"hosts": hosts, "lowered": pc.get("lowered") is True}, stored


def enforce(s: Session, v: OpInvestigation, scope: str, causes: list[dict], sections: list[dict]) -> dict | None:
    """에이전트가 올린 원인과 본문을 허브가 저장한 결론으로 다시 본다. 허브가 낮춘 결론(`program_check.lowered`)과 같은 원인은
    에이전트가 무엇을 올렸든 `낮음`으로 막고 본문의 "… (가능성 높음)" 줄도 낮춘다. 그 이름의 원인이 하나도 없으면 올라온 원인을 모두 낮춘다
    (`works.lower_stored`, 4절 끝). 에이전트가 보낸 `program_check` 칸은 읽지 않는다."""
    from .works import lower_stored

    if not program_check_on():
        return None
    pc, stored = stored_check(s, scope)
    mine = stored.get("cause") if isinstance(stored.get("cause"), str) else None
    if pc is None or not pc["lowered"] or mine is None:
        return None
    return lower_stored(causes, sections, mine, mark="program_check")


def say(h: dict) -> str:
    n = int(h.get("count") or 0)
    if h["state"] == OUTSIDE:
        names = list(h.get("outside") or [])
        listed = ", ".join(names) + (f" 외 {n - len(names)}개" if n > len(names) else "")
        return SAY_OUTSIDE.format(host=h["host"], n=n, names=listed)
    if h["state"] == INSIDE:
        return SAY_INSIDE.format(host=h["host"])
    return SAY_NO_DATA.format(host=h["host"])


def view(s: Session, v: OpInvestigation, scope: str) -> dict | None:
    """조사 화면·알림 메일에 보일 허브의 대조 결과. 허브가 저장한 결론의 값만 쓴다(에이전트가 올린 글이 아니다). 없으면 None."""
    if not program_check_on() or v.status != "완료":
        return None
    pc, _ = stored_check(s, scope)
    if pc is None:
        return None
    outside = [h for h in pc["hosts"] if h["state"] == OUTSIDE]
    return {"hosts": pc["hosts"], "lowered": pc["lowered"], "lines": [say(h) for h in pc["hosts"]],
            "message": message(outside) if pc["lowered"] and outside else None}


def mail_block(pv: dict | None) -> str:
    """알림 메일 맨 앞의 허브 글. 낮췄으면 경고, 아니면 구성에 없는 프로그램을 본 서버만 적는다. 적을 것이 없으면 빈 글."""
    if not pv:
        return ""
    if pv["message"]:
        return f"[허브 확인] {pv['message']}\n\n"
    outside = [say(h) for h in pv["hosts"] if h["state"] == OUTSIDE]
    return f"[허브 대조] {' '.join(outside)}\n\n" if outside else ""


def audit(pc: dict | None) -> dict | None:
    """감사 기록에 남길 요약(이름은 남기지 않는다)."""
    if not isinstance(pc, dict):
        return None
    return {"lowered": bool(pc.get("lowered")),
            "hosts": [{"host": h.get("host"), "state": h.get("state"), "count": h.get("count")} for h in pc.get("hosts") or [] if isinstance(h, dict)]}
