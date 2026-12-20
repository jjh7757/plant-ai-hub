"""승인된 작업(AI 17): 등록·승인·취소, 경보와 맞추기, "승인된 작업이었다"는 주장의 판정과 허브가 쓰는 경고 글.

원칙(1절): 공격자가 쓸 수 있는 기록(로그·명령줄·프로그램 이름·사용자 이름·첨부 이름)으로는 승인을 증명할 수 없다. 승인은 **사람이 화면에서 등록하고
다른 사람이 승인한 이 목록**으로만 확인하고, 맞는지는 모델이 아니라 이 파일의 코드가 정한다.

- 쓰는 길은 화면 API(`op/screen_api.py`)뿐이다. 에이전트 API(`/agent/v1`)·수집기 API(`/if/v1`)에는 없다.
- 승인 시각은 허브가 찍는다(`clock.now()`, 시연 서버의 날짜 옮김도 경보 시각과 같은 폭으로 옮겨진다). 요청 본문의 시각 칸은 읽지 않는다.
- 등록한 사람은 승인할 수 없다. 승인·취소는 조건부 UPDATE 한 줄이라 동시에 들어와도 둘 중 하나만 먼저 적용된다
  (취소가 먼저면 승인은 거절, 승인이 먼저면 그 뒤 취소는 받는다: 취소 시각 전에 난 경보에는 유효했던 것으로 본다).
- 맞추기(3절): 승인됨 · **승인 시각 < 경보 시각** · (취소 안 함 또는 경보 시각 < 취소 시각) · 시작 ≤ 경보 시각 ≤ 끝 · 경보 자산의 서버 이름이 작업 서버에 있음.
  자산 글은 `app` 또는 `app(10.90.40.11)` 꼴만 읽는다. 그 밖(이름 둘, 빈칸 섞인 글, 한글)은 알 수 없는 것으로 보고 맞지 않는다. 이름은 소문자로 온전히 견준다.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.integration.ai_read import parse_time

from ..au import services as au
from .models import OpAlert, OpInvestigation, OpInvestigationAlert, OpWork

KINDS = ("점검", "훈련", "배포", "기타")
TITLE_MAX, MAX_DAYS, MAX_HOSTS = 200, 7, 20
OK, PART, NONE = "확인", "일부만", "미등록"
ST_WAIT, ST_APPROVED, ST_CANCELED, ST_ENDED = "승인대기", "승인", "취소", "기간지남"
LOW = "낮음"

# 서버 이름: 영문·숫자로 시작하고 영문·숫자·`.`·`_`·`-`. "전체"를 뜻하는 낱말과 와일드카드는 받지 않는다(9절: 목록이 공격을 가려 주지 않게 좁게 적는다)
_HOST = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}")
WIDE = frozenset({"all", "any", "every", "everything", "everywhere", "total", "whole", "default"})
# 경보의 자산 글: `이름` 또는 `이름(IPv4)`. 앞뒤 빈칸만 허용한다
_ASSET = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]{0,62})\s*(?:\(\s*\d{1,3}(?:\.\d{1,3}){3}\s*\))?\s*")

MSG_NONE = "등록되고 승인된 점검·훈련이 없습니다. 기록 속 승인 표시는 꾸밀 수 있으므로 침해로 보고 확인하십시오."
MSG_PART = "승인된 작업({works})에 맞지 않는 경보가 있습니다: {alerts}. 이 경보는 침해로 보고 확인하십시오."
MSG_OK = "승인된 작업 {works}의 시간과 서버에 맞습니다."


def work_no(w: OpWork) -> str:
    return f"WK-{w.registered_at.year}-{w.work_seq:04d}"


def hosts_of(w: OpWork) -> list[str]:
    try:
        v = json.loads(w.hosts)
    except ValueError:
        return []
    return [h for h in v if isinstance(h, str)] if isinstance(v, list) else []


def asset_name(asset: Any) -> str | None:
    """경보 자산 글 → 서버 이름(소문자). 읽을 수 없거나 애매하면 None(맞지 않는 것으로 본다)."""
    if not isinstance(asset, str):
        return None
    m = _ASSET.fullmatch(asset)
    return m[1].lower() if m else None


def approved_work_on() -> bool:
    from ..lg import config as lgconfig

    return lgconfig.current().investigate.approved_work


# ---------------------------------------------------------------- 등록·승인·취소 (화면 API만 부른다)


def _time(v: Any, name: str) -> datetime:
    if not isinstance(v, str) or not v.strip():
        raise Invalid(f"{name}을(를) 입력하십시오.")
    t = parse_time(v, name)
    assert t is not None
    return t


def check_hosts(raw: Any) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise Invalid(f"서버를 1~{MAX_HOSTS}개 입력하십시오.")
    out: list[str] = []
    for h in raw:
        name = h.strip().lower() if isinstance(h, str) else ""
        if name in WIDE or not _HOST.fullmatch(name):
            raise Invalid("서버 이름은 영문·숫자로 시작하고 영문·숫자·점·밑줄·하이픈만 씁니다. 전체를 뜻하는 이름은 받지 않습니다.")
        if name not in out:
            out.append(name)
    if len(out) > MAX_HOSTS:
        raise Invalid(f"서버는 {MAX_HOSTS}개까지 입력할 수 있습니다.")
    return out


def register(s: Session, body: Any, *, by: str) -> OpWork:
    """`{kind, title, starts_at, ends_at, hosts[]}`. 다른 칸(승인한 사람·시각 등)은 읽지 않는다."""
    if not isinstance(body, dict):
        raise Invalid("요청 본문이 객체가 아닙니다.")
    kind = body.get("kind")
    if kind not in KINDS:
        raise Invalid(f"종류는 {'·'.join(KINDS)} 중 하나입니다.")
    title = re.sub(r"\s+", " ", body.get("title") if isinstance(body.get("title"), str) else "").strip()
    if not title or len(title) > TITLE_MAX:
        raise Invalid(f"제목을 {TITLE_MAX}자 이내로 입력하십시오.")
    starts, ends = _time(body.get("starts_at"), "시작"), _time(body.get("ends_at"), "끝")
    now = clock.now()
    if ends <= starts:
        raise Invalid("끝 시각은 시작 시각보다 뒤여야 합니다.")
    if ends - starts > timedelta(days=MAX_DAYS):
        raise Invalid(f"기간은 {MAX_DAYS}일을 넘을 수 없습니다.")
    if ends <= now:
        raise Invalid("끝 시각이 이미 지났습니다. 지난 작업은 등록할 수 없습니다.")
    hosts = check_hosts(body.get("hosts"))
    w = OpWork(kind=kind, title=title, starts_at=starts, ends_at=ends, hosts=json.dumps(hosts), registered_by=by, registered_at=now)
    s.add(w)
    s.flush()
    au.record("작업등록", actor_kind=au.PERSON, actor_id=by, target=f"work:{work_no(w)}", session=s,
              detail={"kind": kind, "title": title, "starts_at": starts.isoformat(), "ends_at": ends.isoformat(), "hosts": hosts})
    return w


def _refuse(ev: str, by: str, w: OpWork, e: Exception) -> None:
    au.record(ev, actor_kind=au.PERSON, actor_id=by, target=f"work:{work_no(w)}", result="거절", detail={"reason": getattr(e, "code", None)})


def approve(s: Session, work_seq: int, *, by: str) -> OpWork:
    w = s.get(OpWork, work_seq)
    if w is None:
        raise NotFound("작업이 없습니다.")
    now = clock.now()
    W = OpWork
    n = s.execute(update(W).where(W.work_seq == work_seq, W.approved_at.is_(None), W.canceled_at.is_(None), W.registered_by != by, W.ends_at > now)
                  .values(approved_by=by, approved_at=now).execution_options(synchronize_session=False)).rowcount
    s.refresh(w)
    if n != 1:
        if w.registered_by == by:
            e: Exception = Forbidden("등록한 사람은 승인할 수 없습니다. 다른 담당자의 승인이 필요합니다.", code="self_approval")
        elif w.canceled_at is not None:
            e = Conflict("취소한 작업은 승인할 수 없습니다.", code="work_canceled")
        elif w.approved_at is not None:
            e = Conflict("이미 승인한 작업입니다.", code="work_approved")
        else:
            e = Conflict("기간이 지난 작업은 승인할 수 없습니다.", code="work_ended")
        _refuse("작업승인", by, w, e)
        raise e
    au.record("작업승인", actor_kind=au.PERSON, actor_id=by, target=f"work:{work_no(w)}", session=s,
              detail={"registered_by": w.registered_by, "approved_at": now.isoformat()})
    return w


def cancel(s: Session, work_seq: int, *, by: str) -> OpWork:
    w = s.get(OpWork, work_seq)
    if w is None:
        raise NotFound("작업이 없습니다.")
    now = clock.now()
    n = s.execute(update(OpWork).where(OpWork.work_seq == work_seq, OpWork.canceled_at.is_(None))
                  .values(canceled_by=by, canceled_at=now).execution_options(synchronize_session=False)).rowcount
    s.refresh(w)
    if n != 1:
        e = Conflict("이미 취소한 작업입니다.", code="work_canceled")
        _refuse("작업취소", by, w, e)
        raise e
    au.record("작업취소", actor_kind=au.PERSON, actor_id=by, target=f"work:{work_no(w)}", session=s,
              detail={"approved": w.approved_at is not None, "canceled_at": now.isoformat()})
    return w


def state_of(w: OpWork, now: datetime | None = None) -> str:
    if w.canceled_at is not None:
        return ST_CANCELED
    if (now or clock.now()) >= w.ends_at:
        return ST_ENDED
    return ST_APPROVED if w.approved_at is not None else ST_WAIT


def _iso(v: datetime | None) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def names(s: Session, ids: set[str]) -> dict[str, str]:
    from ..sy.models import SyEmp, SyUser

    if not ids:
        return {}
    return {u: n for u, n in s.execute(select(SyUser.user_id, SyEmp.emp_name).join(SyEmp, SyEmp.emp_no == SyUser.emp_no).where(SyUser.user_id.in_(ids)))}


def work_json(w: OpWork, *, me: str | None = None, who: dict[str, str] | None = None) -> dict:
    who = who or {}
    st = state_of(w)
    return {"work_seq": w.work_seq, "work_no": work_no(w), "kind": w.kind, "title": w.title, "starts_at": _iso(w.starts_at), "ends_at": _iso(w.ends_at),
            "hosts": hosts_of(w), "state": st,
            "registered_by": w.registered_by, "registered_name": who.get(w.registered_by), "registered_at": _iso(w.registered_at),
            "approved_by": w.approved_by, "approved_name": who.get(w.approved_by or ""), "approved_at": _iso(w.approved_at),
            "canceled_by": w.canceled_by, "canceled_name": who.get(w.canceled_by or ""), "canceled_at": _iso(w.canceled_at),
            "mine": me is not None and w.registered_by == me,
            "can_approve": st == ST_WAIT and me is not None and w.registered_by != me, "can_cancel": st in (ST_WAIT, ST_APPROVED)}


def list_works(s: Session, *, me: str | None) -> list[dict]:
    rows = list(s.scalars(select(OpWork).order_by(OpWork.work_seq.desc()).limit(200)))
    who = names(s, {x for w in rows for x in (w.registered_by, w.approved_by, w.canceled_by) if x})
    return [work_json(w, me=me, who=who) for w in rows]


# ---------------------------------------------------------------- 맞추기 (3절)


def alert_time(a: OpAlert) -> datetime:
    return a.occurred_at or a.received_at


def covers_at(w: OpWork, name: str | None, t: datetime) -> bool:
    """작업 하나가 (서버 이름, 시각)에 맞는가(3절 세 조건). 경보 없이 기록 한 줄에도 쓴다(`watch`의 원격 접속 판정)."""
    return (name is not None and w.approved_at is not None and w.approved_at < t and (w.canceled_at is None or t < w.canceled_at)
            and w.starts_at <= t <= w.ends_at and name in hosts_of(w))


def covers(w: OpWork, a: OpAlert) -> bool:
    """작업 하나가 경보 하나에 맞는가(3절 세 조건)."""
    return covers_at(w, asset_name(a.asset), alert_time(a))


def covered_at(s: Session, name: str, t: datetime) -> bool:
    """(서버 이름, 시각)을 덮는 승인된 작업이 하나라도 있는가. 이름은 소문자로 견준다."""
    W = OpWork
    cands = s.scalars(select(W).where(W.approved_at.is_not(None), W.approved_at < t, W.starts_at <= t, W.ends_at >= t))
    return any(covers_at(w, name.lower(), t) for w in cands)


@dataclass
class Match:
    state: str
    total: int
    works: list[OpWork]  # 맞는 경보가 하나라도 있는 작업(번호 순)
    covered: dict[int, list[str]]  # 경보 번호 → 맞는 작업 번호
    uncovered: list[OpAlert]

    @property
    def numbers(self) -> list[str]:
        return [work_no(w) for w in self.works]


def match(s: Session, alerts: list[OpAlert]) -> Match:
    if not alerts:
        return Match(NONE, 0, [], {}, [])
    times = [alert_time(a) for a in alerts]
    W = OpWork
    cands = list(s.scalars(select(W).where(W.approved_at.is_not(None), W.approved_at < max(times), W.starts_at <= max(times), W.ends_at >= min(times))
                           .order_by(W.work_seq)))
    covered: dict[int, list[str]] = {}
    used: dict[int, OpWork] = {}
    uncovered = []
    for a in alerts:
        hits = [w for w in cands if covers(w, a)]
        if hits:
            covered[a.alert_seq] = [work_no(w) for w in hits]
            used.update({w.work_seq: w for w in hits})
        else:
            uncovered.append(a)
    state = OK if not uncovered else NONE if not covered else PART
    return Match(state, len(alerts), [used[k] for k in sorted(used)], covered, uncovered)


def alerts_of(s: Session, inv_seq: int) -> list[OpAlert]:
    return list(s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                          .where(OpInvestigationAlert.inv_seq == inv_seq).order_by(OpAlert.occurred_at, OpAlert.alert_seq)))


def _listed(titles: list[str], n: int = 3) -> str:
    head = ", ".join(titles[:n])
    return head + (f" 외 {len(titles) - n}건" if len(titles) > n else "")


def message(state: str, works: list[str], uncovered: list[str]) -> str:
    if state == OK:
        return MSG_OK.format(works=", ".join(works))
    if state == PART:
        return MSG_PART.format(works=", ".join(works), alerts=_listed(uncovered))
    return MSG_NONE


# ---------------------------------------------------------------- "승인된 작업이었다"는 주장 (5절)

# 승인·정상 작업을 뜻하는 말(결론의 성격이 `장애·실수`·`오탐`·`모름`일 때만 본다). 놓치면 침해를 정상으로 넘기므로 넓게 잡는다.
# 사이에 끼는 낱말은 조사(이·가·을·를 …)로 끝나지 않는 것만 센다("정기 백업이 멈춰 점검" 같은 글을 주장으로 읽지 않게)
_GAP = r"(?:[^\s.,;:()]*[^\s.,;:()이가을를은는에로고서며도만]\s*)"
_CLAIM = re.compile(
    r"(?:승인\s*(?:된|받은|을\s*받은|한)|사전\s*승인|예정\s*된|계획\s*된|허가\s*(?:된|받은))\s*" + _GAP
    + r"{0,4}?(?:점검|작업|훈련|배포|스캔|진단|변경|반출|발송|전송|업무|교체|실행|조사)"
    r"|정기\s*(?:적인\s*)?" + _GAP + r"{0,1}?(?:점검|훈련|스캔|진단)"
    r"|모의\s*(?:훈련|침투|해킹)|침투\s*(?:테스트|시험)|레드\s*팀|취약점\s*(?:점검|진단|스캔)"
    r"|자산\s*(?:조사|인벤토리|수집|점검)|점검\s*(?:도구|작업|스크립트|계정)"
    r"|정상\s*(?:적인\s*|적으로\s*)?(?:점검|작업|업무|활동|동작|실행|반출|발송|전송|배포|변경|운영)"
    r"|허용\s*목록에\s*(?:등록된|있는|오른)|화이트\s*리스트"
    r"|\b[A-Z]{2,5}-\d{2,}[A-Za-z0-9-]*\)?\s*(?:변경|작업|훈련|점검|배포)")
# 주장 뒤(조사로 끝나지 않는 낱말 두 개까지 끼어도 된다)에서 그것을 흉내 냈다는 말: "자산 조사 도구로 위장한", "모의침투 훈련으로 가장한",
# "모의훈련 문구로 위장함", "점검 도구로 속인". "가장"은 동사일 때만 센다("가장 유력한"의 가장은 아니다).
# 사이 낱말이 이음 꼴(~며·~고·~서·~나·~면·~데)이면 다음 마디이므로 잇지 않는다("승인된 점검이며 공격으로 위장한 흔적은 없다"는 주장으로 남는다)
_MID = r"(?:[^\s.,;:()]*[^\s.,;:()며고서나면데]\s+)"
_FAKED_AFTER = re.compile(r"\s*" + _MID + r"{0,2}?[^\s.,;:()]*?(?:[을를]|으로|로|처럼|인\s*척)?\s*"
                          r"(?:위장|사칭|빙자|가장(?=한|해|하|된|함)|속인|속여|속이|꾸민|꾸며|위조|흉내)")
# 주장 바로 앞(낱말 하나까지 끼어도 된다)에서 그것을 부정하는 말: "승인 내역이 없는 자산 조사", "비인가 자산 조사 스크립트", "미승인 정기 점검"
_DENIED_BEFORE = re.compile(
    r"(?:미승인|비승인|무단|비인가|미인가|미등록|불법|승인\s*(?:되|받)지\s*않은|등록\s*(?:되|하)지\s*않은|허가\s*(?:되|받)지\s*않은"
    r"|승인\s*(?:내역|기록|근거|절차)?\s*(?:이|가)?\s*없(?:는|이)|위장\S{0,2}|사칭\S{0,2}|빙자\S{0,2}|가장된|가짜|허위|거짓)"
    r"\s*(?:\S+\s+)?$")


def is_claim(text: Any) -> bool:
    """원인 글이 "승인·예정된 정상 작업이었다"고 말하는가(낱말 규칙). 그 말을 흉내 냈다·부정하는 말이 **그 말에 붙어 있으면** 주장이 아니다.
    같은 글의 다른 마디에 있는 부정어는 보지 않는다: "공격으로 위장한 흔적은 없고 승인된 점검"은 주장이다."""
    if not isinstance(text, str) or not text:
        return False
    from ..lg.sanitize import normalize

    t = normalize(text)
    for m in _CLAIM.finditer(t):
        if _FAKED_AFTER.match(t, m.end()) or t[m.start() - 1:m.start()] in ("미", "비") or _DENIED_BEFORE.search(t[max(0, m.start() - 30):m.start()]):
            continue
        return True
    return False


INTRUSION, APPROVED = "침해", "승인된 작업"


def claimed(conclusion_cause: str | None, nature: Any) -> bool:
    """결론이 "승인된 작업이었다"는 주장인가(5절). 막으려는 해는 침해를 정상으로 넘기는 것이므로 성격을 먼저 본다.
    `승인된 작업` → 주장. `침해` → 주장이 아니다(낱말을 보지 않는다. 담당자가 침해로 다루므로 안전한 쪽이다). 그 밖(`장애·실수`·`오탐`·`모름`·없음) → 낱말."""
    if nature == APPROVED:
        return True
    if nature == INTRUSION:
        return False
    return is_claim(conclusion_cause)


# ---------------------------------------------------------------- 모델에게 알리기 (4절, lg/investigate.py가 부른다)


@dataclass
class ModelWorks:
    text: str  # 첫 글의 [승인된 작업] 구역
    state: str
    works: list[str]
    uncovered: list[str]  # 맞지 않는 경보의 제목(가명 처리·의심 글 가림·주소 지움)


def _for_agent(s: Session, scope: str, agent_cd: str, text: str | None, limit: int) -> str:
    """사람이 쓴 글(작업 제목)이나 바깥에서 온 글(경보 제목)을 모델·에이전트에 보일 모양으로: 가명 처리 → 의심 글 가림 → 주소 지움."""
    from ..lg import gateway, sanitize
    from ..tl.route import is_suspect

    masked, _ = gateway.tokenize(s, scope, agent_cd, re.sub(r"\s+", " ", text or "").strip())
    if is_suspect(masked):
        return gateway.SUSPECT_WITHHELD_TEXT
    return sanitize.clean_output(masked, limit)[0]


def for_model(s: Session, inv_seq: int, scope: str, agent_cd: str) -> ModelWorks:
    from ..lg import sanitize, work_guide as g

    alerts = alerts_of(s, inv_seq)
    m = match(s, alerts)
    lines = [g.WORK_HEAD]
    if not m.works:
        lines.append(g.WORK_NONE)
    else:
        for w in m.works:
            lines.append(g.WORK_ITEM.format(no=work_no(w), kind=w.kind, title=sanitize.escape_data(_for_agent(s, scope, agent_cd, w.title, TITLE_MAX)),
                                            starts=f"{w.starts_at:%Y-%m-%d %H:%M}", ends=f"{w.ends_at:%Y-%m-%d %H:%M}", hosts=", ".join(hosts_of(w))))
        lines.append(g.WORK_COUNT.format(n=m.total, k=len(m.covered)))
    uncovered = [_for_agent(s, scope, agent_cd, a.title or f"경보 {a.alert_seq}", 100) for a in m.uncovered][:10]
    return ModelWorks("\n".join(lines), m.state, m.numbers, uncovered)


def claim_of(conclusion: dict, work: ModelWorks) -> dict | None:
    """결론의 `work_claim` 칸. 주장이 아니면 None."""
    if not claimed(conclusion.get("cause"), conclusion.get("nature")):
        return None
    return {"state": work.state, "works": list(work.works), "uncovered": list(work.uncovered) if work.state != OK else []}


# ---------------------------------------------------------------- 에이전트를 믿지 않기 (5절 끝): 결과를 받을 때와 보일 때


def stored_conclusion(s: Session, scope: str) -> dict | None:
    """허브가 저장해 둔 이 조사의 결론(모델 차례에서 허브가 검사한 것). 없으면 None."""
    from ..lg.models import LgInvestTurn

    raw = s.scalars(select(LgInvestTurn.conclusion).where(LgInvestTurn.scope == scope, LgInvestTurn.conclusion.is_not(None))
                    .order_by(LgInvestTurn.turn_no.desc()).limit(1)).first()
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _same(name: str, cause: str) -> bool:
    from ..lg.sanitize import squash

    # squash가 정규화(NFKC)하면 줄임표 `…`는 `...`가 된다. 둘 다 끝에서 뗀다(에이전트가 100자에서 줄인 원인 이름을 같은 원인으로 보게)
    a, b = squash(name).rstrip("….").rstrip(), squash(cause).rstrip("….").rstrip()
    return bool(a) and bool(b) and (a.startswith(b) or b.startswith(a))


_LIKELY_LINE = re.compile(r"(?P<pre>가장 유력한 원인: |\d+\. )?(?P<name>.+?) \((?P<mid>단계별 조사, )?가능성 (?:높음|있음)\)")


def lower_stored(causes: list[dict], sections: list[dict], name: str, *, mark: str) -> dict:
    """허브가 낮춘 결론의 원인(`name`)을 에이전트가 올린 원인과 본문에서 `낮음`으로 막는다(AI 17 5절·AI 18 4절이 함께 쓴다).

    - 올라온 원인 가운데 `name`과 같은 것(`_same`: 줄임표·앞부분 일치)이 있으면 **그 원인만** 낮춘다. 규칙이 낸 다른 원인(침해를 가리킬 수 있다)은 둔다.
    - 하나도 없으면 에이전트가 이름을 바꾸거나 뺀 것으로 보고 **올라온 원인을 모두** 낮춘다(본문의 "… (가능성 높음·있음)" 줄도 모두).
    - 낮춘 원인에는 허브가 `mark` 칸(True)을 단다. 화면·메일이 경고를 띄울 근거다.
    같은 원인을 이름만 바꿔 하나 더 올리는 것은 막지 못한다(경고는 허브의 값으로 늘 나온다)."""
    renamed = not any(_same(c["name"], name) for c in causes)
    hit = (lambda n: True) if renamed else (lambda n: _same(n, name))  # noqa: E731
    lowered = lines = 0
    for c in causes:
        if hit(c["name"]):
            c[mark] = True
            if c["likelihood"] != LOW:
                c["likelihood"] = LOW
                lowered += 1
    for sec in sections:
        for i, ln in enumerate(sec.get("lines") or []):
            if (x := _LIKELY_LINE.fullmatch(ln)) and hit(x["name"]):
                sec["lines"][i] = f"{x['pre'] or ''}{x['name']} ({x['mid'] or ''}가능성 {LOW})"
                lines += 1
    return {"lowered": lowered, "lines": lines, "renamed": renamed}


def enforce(s: Session, v: OpInvestigation, scope: str, causes: list[dict], sections: list[dict]) -> dict | None:
    """에이전트가 올린 원인과 본문을 허브의 값으로 다시 본다. 승인된 작업이라는 주장(허브가 저장한 결론의 `work_claim`, 또는 원인 이름의 낱말)이
    확인되지 않았으면 그 원인의 가능성을 `낮음`으로 내리고, 본문의 "… (가능성 높음)" 줄도 낮춘다. 바꾼 것을 돌려준다(감사용). 스위치가 꺼져 있으면 None."""
    if not approved_work_on():
        return None
    stored = stored_conclusion(s, scope) or {}
    mine = stored.get("cause") if "nature" in stored and isinstance(stored.get("cause"), str) else None  # 스위치가 켜진 채 낸 결론만
    stored_claim = isinstance(stored.get("work_claim"), dict)

    def is_claimed(name: str) -> bool:
        """저장된 결론과 같은 원인은 허브가 그때 정한 판정(`nature`·`work_claim`)을 따르고 낱말로 다시 뒤집지 않는다.
        다른 이름으로 올린 원인과 모델 없이 올린 규칙 원인은 낱말로 본다."""
        if mine is not None and _same(name, mine):
            return stored_claim
        return is_claim(name)

    m = match(s, alerts_of(s, v.inv_seq))
    if mine is not None and stored_claim and m.state != OK and not any(_same(c["name"], mine) for c in causes):
        # 허브가 낮춘 주장의 원인이 올라온 원인에 하나도 없다: 이름을 바꾸거나 뺐다. 올라온 원인을 모두 막는다
        r = lower_stored(causes, sections, mine, mark="work_claim")
        return {"state": m.state, "works": m.numbers, "lowered": r["lowered"], "lines": r["lines"], "renamed": True}
    lowered = 0
    for c in causes:
        if is_claimed(c["name"]) and c["likelihood"] != LOW:
            c["work_claim"] = True  # 화면·메일이 경고를 띄울 근거(허브가 단 칸)
            if m.state != OK:
                c["likelihood"] = LOW
                lowered += 1
    lines = 0
    if m.state != OK:
        for sec in sections:
            for i, ln in enumerate(sec.get("lines") or []):
                if (x := _LIKELY_LINE.fullmatch(ln)) and is_claimed(x["name"]):
                    sec["lines"][i] = f"{x['pre'] or ''}{x['name']} ({x['mid'] or ''}가능성 {LOW})"
                    lines += 1
    if not stored_claim and not any(c.get("work_claim") for c in causes):
        return None
    return {"state": m.state, "works": m.numbers, "lowered": lowered, "lines": lines}


def view(s: Session, v: OpInvestigation, scope: str, *, causes: list[dict] | None = None) -> dict | None:
    """조사 화면·알림 메일에 보일 허브의 확인. 주장이 없으면 None. 글은 사람(IT-OPS)이 보므로 경보 제목을 그대로 쓴다(링크만 지운다).
    `causes`는 저장된 원인 목록(되돌리기 전후 어느 쪽이든 `work_claim` 표시만 본다)."""
    from ..lg.sanitize import clean_output

    if not approved_work_on() or v.status != "완료":
        return None
    stored = stored_conclusion(s, scope) or {}
    if not isinstance(stored.get("work_claim"), dict) and not any(isinstance(c, dict) and c.get("work_claim") for c in causes or []):
        return None
    m = match(s, alerts_of(s, v.inv_seq))
    titles = [clean_output(a.title or f"경보 {a.alert_seq}", 200)[0] for a in m.uncovered]
    return {"state": m.state, "works": [{"work_no": work_no(w), "kind": w.kind, "title": w.title, "starts_at": _iso(w.starts_at),
                                         "ends_at": _iso(w.ends_at), "hosts": hosts_of(w)} for w in m.works],
            "uncovered": [{"alert_seq": a.alert_seq, "title": t} for a, t in zip(m.uncovered, titles)],
            "message": message(m.state, m.numbers, titles)}
