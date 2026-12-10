"""01 기준정보 관리 화면(01-02~01-05·01-15)이 함께 쓰는 처리. 다른 문서가 부르는 처리(9.5절)는 `services.py`가 맡고,
이 파일은 관리 화면의 저장 규칙이 쓰는 것만 둔다. 커밋하지 않는다(화면 API의 트랜잭션).

- `end_pop_sessions`: 열린 POP 세션을 끝낸다(공장 `POP 사용` 끔, 작업반 사용 중지, 작업자 `POP 사용` 끔).
- `stop_terminals`: 단말을 `정지`로 바꾸고 세션을 끝낸다(작업반 사용 중지, 5.3절).
- `crew_references`: 작업반을 가리키는 다른 테이블의 행(작업반 삭제 막기, 5.3절 "실적·단말이 있는 작업반").
- `joint_count`: 04 `joint_count(item_seq)`를 부르는 자리(5.15절 · 9.6절). 04가 아직 없으면 0이다.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name

from ...db import Base
from ..sy.models import SyPopSession, SyPopTerminal
from ..sy.services import account_log


def end_pop_sessions(s: Session, *, term_seqs=None, worker_seq: int | None = None, end_kind: str = "강제",
                     by: int | None = None) -> int:
    """열린 POP 세션을 끝낸다(1504 `end_kind` 이름). 끝낸 수를 돌려준다.
    끝내는 일은 POP 쪽 정식 처리 `sy.pop_services.pop_end_sessions`가 한다(세션과 `sy_pop_login_log`의 로그아웃 칸을 함께 채운다).
    단말 목록과 작업자를 둘 다 주면 `pop_end_sessions`처럼 둘 중 하나에 걸리는 세션을 끝낸다(지금 화면은 하나만 준다)."""
    from ..sy.pop_services import pop_end_sessions  # 순환 import를 피하려고 안에서 부른다

    if term_seqs is not None:
        term_seqs = list(term_seqs)
        if not term_seqs:
            return 0
    if term_seqs is None and worker_seq is None:
        return 0
    if worker_seq is None:
        return sum(pop_end_sessions(term_seq=t, kind=end_kind, by=by, session=s) for t in term_seqs)
    if term_seqs is None:
        return pop_end_sessions(worker_seq=worker_seq, kind=end_kind, by=by, session=s)
    return sum(pop_end_sessions(worker_seq=worker_seq, term_seq=t, kind=end_kind, by=by, session=s) for t in term_seqs)  # 둘 다: 둘 중 하나에 걸리는 세션(교대)


def stop_terminals(s: Session, terms: list[SyPopTerminal], *, by: int | None, reason: str) -> int:
    """`사용` 단말을 `정지`로 바꾸고 세션을 끝낸다. 계정 변경 기록(`단말정지`)을 남긴다. 바꾼 단말 수."""
    used, stopped = code("1505", "사용", session=s), code("1505", "정지", session=s)
    n = 0
    for t in terms:
        if t.status != used:
            continue
        t.status = stopped
        end_pop_sessions(s, term_seqs=[t.term_seq], end_kind="단말정지", by=by)
        account_log(s, "단말정지", "단말", t.term_seq, {"term_no": t.term_no, "reason": reason})
        n += 1
    if n:
        s.flush()
    return n


def crew_references(s: Session, crew_seq: int) -> list[str]:
    """작업반을 가리키는 행이 있는 테이블 이름과 건수(`md_crew` 자신은 뺀다). 열 이름이 `crew_seq`인 모든 테이블을 본다.

    02·03이 만든 테이블(배분·실적)도 같은 열 이름을 쓰면 자동으로 걸린다.
    """
    out: list[str] = []
    for t in Base.metadata.sorted_tables:
        if t.name == "md_crew" or "crew_seq" not in t.columns:
            continue
        n = s.scalar(select(func.count()).select_from(t).where(t.c.crew_seq == crew_seq)) or 0
        if n:
            out.append(f"{t.name} {n}건")
    return out


def joint_count(item_seq: int) -> int:
    """04 `joint_count(item_seq)`: 그 품목의 이음 수. 04(`wd/services.py`)가 생기면 그것을 부른다. 아직 없으면 0."""
    try:
        from ..wd.services import joint_count as impl  # type: ignore[attr-defined]
    except ImportError:
        return 0
    return int(impl(item_seq))


def term_count_by_plant(s: Session, plant_seqs: list[int]) -> dict[int, int]:
    """공장별 단말 수(`폐기` 제외)."""
    if not plant_seqs:
        return {}
    gone = code("1505", "폐기", session=s)
    q = (select(SyPopTerminal.plant_seq, func.count()).where(SyPopTerminal.plant_seq.in_(plant_seqs),
                                                           SyPopTerminal.status != gone)
         .group_by(SyPopTerminal.plant_seq))
    return {p: n for p, n in s.execute(q)}


def status_name(c: str | None) -> str | None:
    return code_name(c) if c else None
