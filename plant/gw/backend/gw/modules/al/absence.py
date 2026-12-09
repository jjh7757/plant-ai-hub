"""부재와 대결 (그룹웨어 02 4.3절, 7.6절, 5.5·5.6절).

판정(`delegate_of`·`delegators_of`·`absence_of`)은 **날짜로만** 한다. 부재 상태 칸이 아니라 기간을 본다(`AL.DAILY`가 돌기 전에도 맞게).
예정·진행 상태의 부재만 본다(끝남·취소는 효력이 없다).

저장 함수(화면이 부른다): `absence_save`(만들기·고치기), `absence_cancel`, `absence_end_today`, `absence_decline`(대결 거절),
`absence_preview`(저장 전 안내), `absence_candidates`(대결자 후보 순서), `absence_list`(목록), `absence_check`(대결자 조건 표).
03의 처리는 등록형 자리(`hooks.py`)로 부른다.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..og.services import dept_chain, dept_members, emp_can_join_line, emp_get, emp_label, emp_of_user, emp_search
from ..sy.services import env_code, env_int, has_func, in_group
from .checkitems import SRC_DAILY, open_check
from .hooks import call_ap
from .models import AlAbsence
from .notify import _notify
from .regs import duty_ranks, emp_rank, reg_for
from .util import C, N, S, admin_recipients, day_of, emp_recipient, label_of, merge_recipients, uid_of

# ---------------------------------------------------------------- 읽기 (7.6절)


def _active(s: Session) -> list[str]:
    return [C("2510", "예정", s), C("2510", "진행", s)]


def _on(s: Session, emp_no: str, d: date) -> AlAbsence | None:
    return s.scalars(select(AlAbsence).where(
        AlAbsence.emp_no == emp_no, AlAbsence.status.in_(_active(s)), AlAbsence.from_date <= d, AlAbsence.to_date >= d)
        .order_by(AlAbsence.absence_seq)).first()


def absence_of(emp_no: str, on_date: date | datetime | None = None, *, session: Session | None = None) -> dict | None:
    """그날 그 사람의 부재 `{absence_seq, from_date, to_date, reason_cd, delegate_emp_no}` 또는 None."""
    s = S(session)
    a = _on(s, emp_no, day_of(on_date))
    if a is None:
        return None
    return {"absence_seq": a.absence_seq, "from_date": a.from_date, "to_date": a.to_date, "reason_cd": a.reason_cd,
            "delegate_emp_no": a.delegate_emp_no}


def delegators_of(delegate_emp_no: str, on_date: date | datetime | None = None, *, session: Session | None = None) -> list[dict]:
    """그날 그 사람을 대결자로 둔 원 결재자들 `[{emp_no, absence_seq}]`. 03이 먼저 추리고 문서마다 `delegate_of`로 다시 확인한다."""
    s = S(session)
    d = day_of(on_date)
    rows = s.scalars(select(AlAbsence).where(
        AlAbsence.delegate_emp_no == delegate_emp_no, AlAbsence.status.in_(_active(s)), AlAbsence.from_date <= d,
        AlAbsence.to_date >= d).order_by(AlAbsence.absence_seq))
    return [{"emp_no": a.emp_no, "absence_seq": a.absence_seq} for a in rows]


def delegate_of(emp_no: str, on_date: date | datetime | None = None, sec_grade: Any = None, drafter_emp_no: str | None = None,
                *, session: Session | None = None) -> dict:
    """그날 원 결재자 대신 결재할 사람. 대결자가 있으면 `{delegate_emp_no, label, absence_seq, from_date, to_date, reason_cd}`,
    없으면 `{none: True, why, absence_seq}`(`absence_seq`는 03이 `delegate_problem`에 넘기려고 더한 칸). 위에서부터 처음 맞는 줄이 결과다.
    대결자의 대결자를 따르지 않는다(사슬 없음)."""
    s = S(session)
    d = day_of(on_date)

    def none(why: str, a: AlAbsence | None = None) -> dict:
        return {"none": True, "why": why, "absence_seq": a.absence_seq if a else None}

    a = _on(s, emp_no, d)
    if a is None:
        return none("부재 아님")
    if not a.delegate_emp_no:
        return none("대결자 없음", a)
    if drafter_emp_no and a.delegate_emp_no == drafter_emp_no:
        return none("기안자 본인", a)
    j = emp_can_join_line(a.delegate_emp_no, d, sec_grade, session=s)
    if not j["ok"]:
        return none(j["reason"], a)
    if _on(s, a.delegate_emp_no, d) is not None:
        return none("대결자 부재", a)
    return {"none": False, "delegate_emp_no": a.delegate_emp_no, "label": emp_label(a.delegate_emp_no, "full", session=s),
            "absence_seq": a.absence_seq, "from_date": a.from_date, "to_date": a.to_date, "reason_cd": a.reason_cd}


# 대결자를 쓸 수 없는 사유 → 점검 종류(2513). 문서마다 다른 사유(기안자 본인·대결자 부재·등급)는 점검 항목이 아니다.
_WHY_KIND = {"재직 아님": "대결자 퇴직·휴직", "계정 중지": "대결자 퇴직·휴직", "계정 없음": "대결자 퇴직·휴직", "사원 아님": "대결자 퇴직·휴직"}


def delegate_problem(absence_seq: int, doc_id: str, why: str, *, session: Session | None = None) -> None:
    """03 `delegate_of`가 대결자를 못 찾았을 때 부른다. 원 결재자와 결재관리자에게 `AL-DELEGATE-INVALID`(같은 부재·같은 why는 하루 한 번:
    `dedup_key`), 퇴직·휴직·계정 문제면 점검 항목. 문서는 원 결재자에게 머문다."""
    s = S(session)
    a = s.get(AlAbsence, absence_seq)
    if a is None or why == "부재 아님":
        return
    today = clock.today()
    if why in _WHY_KIND:
        open_check(s, _WHY_KIND[why], "al_absence", str(a.absence_seq), f"{label_of(s, a.emp_no, 'short')}의 대결자를 쓸 수 없음({why})",
                   emp_no=a.delegate_emp_no, change_text=why, source=SRC_DAILY)
    waiting = len(call_ap("ap_waiting_steps_of", a.emp_no) or [])
    _delegate_invalid(s, a, why, waiting, dedup=f"delegate-invalid:{a.absence_seq}:{why}:{today.isoformat()}", doc_id=doc_id)


def _delegate_invalid(s: Session, a: AlAbsence, why: str, waiting: int | None, *, dedup: str, doc_id: str | None = None) -> None:
    _notify("AL-DELEGATE-INVALID", merge_recipients(emp_recipient(s, a.emp_no, "원결재자"), admin_recipients(s)),
            {"ref_table": "al_absence", "ref_key": str(a.absence_seq)},
            {"absence_seq": a.absence_seq, "emp_no": a.emp_no, "from_date": a.from_date.isoformat(),
             "to_date": a.to_date.isoformat(), "delegate_emp_no": a.delegate_emp_no, "why": why, "waiting": waiting,
             "doc_id": doc_id}, dedup_key=dedup, session=s)


# ---------------------------------------------------------------- 대결자의 조건 (7.6절 표)


def absence_check(emp_no: str, delegate_emp_no: str | None, from_date: date, to_date: date, *, by_admin: bool = False,
                  exclude_absence_seq: int | None = None, session: Session | None = None) -> dict:
    """대결자의 조건 여섯 줄. `{blocks: [{code, message}], warnings: [...]}`. 본인 설정이면 5·6번이 막음, 결재관리자 설정이면 경고다.
    `code`: 대결자 본인·자격·겹침·직책 서열·부서·최소 직책."""
    s = S(session)
    blocks: list[dict] = []
    warns: list[dict] = []

    def hit(code: str, msg: str, soft: bool = False) -> None:
        (warns if soft else blocks).append({"code": code, "message": msg})

    if not delegate_emp_no:
        hit("대결자 없음", "대결자를 고르십시오.")
        return {"blocks": blocks, "warnings": warns}
    if delegate_emp_no == emp_no:
        hit("대결자 본인", "대결자가 원 결재자 본인입니다.")
    j = emp_can_join_line(delegate_emp_no, from_date, None, session=s)
    if not j["ok"]:
        hit("자격", f"대결자를 쓸 수 없습니다({j['reason']}).")
    q = select(AlAbsence).where(AlAbsence.emp_no == delegate_emp_no, AlAbsence.status.in_(_active(s)),
                                AlAbsence.from_date <= to_date, AlAbsence.to_date >= from_date)
    if exclude_absence_seq is not None:
        q = q.where(AlAbsence.absence_seq != exclude_absence_seq)
    if s.scalars(q).first() is not None:
        hit("겹침", "대결자에게 같은 기간에 겹치는 부재가 있습니다.")
    reg = reg_for(clock.today(), session=s)
    ranks = duty_ranks(s, reg["reg_seq"]) if reg else {}
    drank = emp_rank(s, delegate_emp_no, ranks)
    if drank is None:
        hit("직책 서열", "대결자의 직책이 지금 전결 규정의 직책 서열 표에 없습니다.")
    me, dg = emp_get(emp_no, session=s), emp_get(delegate_emp_no, session=s)
    if me and dg:
        chain = {c["dept_cd"] for c in dept_chain(me["dept_cd"], session=s)} if me["dept_cd"] else set()
        if dg["dept_cd"] not in chain:
            hit("부서", "대결자의 부서가 원 결재자의 부서도, 그 위 부서도 아닙니다.", soft=by_admin)
    min_duty = env_code("al.delegate_min_duty", None, session=s)
    min_rank = ranks.get(min_duty) if min_duty else None
    if drank is not None:
        if min_rank is None:
            hit("최소 직책", "대결자 최소 직책의 서열이 직책 서열 표에 없어 비교할 수 없습니다.", soft=by_admin)
        elif drank < min_rank:
            hit("최소 직책", f"대결자의 직책이 최소 직책({N(min_duty, s)})보다 낮습니다.", soft=by_admin)
    return {"blocks": blocks, "warnings": warns}


def absence_candidates(emp_no: str, *, for_admin: bool = False, keyword: str | None = None, session: Session | None = None) -> list[dict]:
    """대결자 후보(코드도움)의 순서(7.6절): 같은 부서의 서열 높은 순 → 위 부서 사슬의 부서장 → (결재관리자만, 검색어가 있을 때) 그 밖.
    본인 설정은 최소 직책 이상만 싣는다. `[{emp_no, label, dept_name, rank_no, group}]`."""
    s = S(session)
    today = clock.today()
    me = emp_get(emp_no, session=s)
    if me is None:
        return []
    reg = reg_for(today, session=s)
    ranks = duty_ranks(s, reg["reg_seq"]) if reg else {}
    min_duty = env_code("al.delegate_min_duty", None, session=s)
    min_rank = ranks.get(min_duty, 0) if min_duty else 0
    out: list[dict] = []
    seen = {emp_no}

    def add(e_no: str, group: str, *, need_min: bool) -> None:
        if e_no in seen or not emp_can_join_line(e_no, today, None, session=s)["ok"]:
            return
        r = emp_rank(s, e_no, ranks)
        if r is None or (need_min and r < min_rank):
            return
        seen.add(e_no)
        e = emp_get(e_no, session=s)
        out.append({"emp_no": e_no, "label": emp_label(e_no, "full", session=s), "dept_name": e["dept_name"], "rank_no": r,
                    "group": group})

    if me["dept_cd"]:
        for n in sorted(dept_members(me["dept_cd"], session=s), key=lambda n: -(emp_rank(s, n, ranks) or 0)):
            add(n, "같은 부서", need_min=not for_admin)
        for c in dept_chain(me["dept_cd"], session=s)[1:]:
            if c["head_emp_no"]:
                add(c["head_emp_no"], "위 부서", need_min=not for_admin)
    if for_admin and keyword:
        for e in emp_search(keyword, for_line=True, session=s):
            add(e["emp_no"], "그 밖", need_min=False)
    return out


# ---------------------------------------------------------------- 저장 (7.6절 "부재 설정", 4.3절)


def _hook(s: Session, a: AlAbsence, kind: str) -> dict:
    return call_ap("ap_on_absence_change", a.emp_no, kind, {"absence_seq": a.absence_seq, "from_date": a.from_date,
                                                              "to_date": a.to_date, "delegate_emp_no": a.delegate_emp_no})


def _snapshot(a: AlAbsence) -> dict:
    return {"absence_seq": a.absence_seq, "from_date": a.from_date, "to_date": a.to_date, "delegate_emp_no": a.delegate_emp_no}


def _hook_snap(a_emp: str, kind: str, snap: dict) -> dict:
    return call_ap("ap_on_absence_change", a_emp, kind, snap)


def _actor(s: Session, user: Any, target_emp: str) -> tuple[int | None, str | None, bool]:
    """(user_seq, 로그인한 사람의 사번, 결재관리자로서 남의 부재를 다루는가). 남의 것을 다루려면 결재관리자 + `AL.ABSENCE.OTHERS`(7.6절·8.2절)."""
    uid = uid_of(user)
    me = emp_of_user(uid, session=s) if uid is not None else None
    if me == target_emp:
        return uid, me, False  # 결재관리자도 자기 부재는 본인 규칙(5.5절 ②)
    if not (in_group(user, "APPRADMIN", session=s) and has_func(user, "AL.ABSENCE.OTHERS", session=s)):
        raise Forbidden("다른 사람의 부재는 결재관리자(2단계 인증)만 다룰 수 있습니다.")
    return uid, me, True


def _reason_cd(s: Session, data: dict) -> str:
    v = data.get("reason_cd") or data.get("reason")
    if not v:
        raise Invalid("사유를 고르십시오.", [FieldError("head", None, "reason_cd", "사유를 고르십시오.")])
    v = str(v)
    cd = v if len(v) == 7 and v.isdigit() else C("2509", v, s)
    if not (N(cd, s) and cd.startswith("2509")):
        raise Invalid("사유 코드가 아닙니다.", [FieldError("head", None, "reason_cd", "사유 코드가 아닙니다.")])
    return cd


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _as_date(v: Any, field: str = "from_date") -> date:
    """날짜 입력을 날짜로. 문자열은 `YYYY-MM-DD` 꼴만 받는다. 아니면 칸 이름을 단 `Invalid`(422)다(날짜가 아닌 값이 500이 되지 않게)."""
    if isinstance(v, (date, datetime)):
        return day_of(v)
    if isinstance(v, str) and _ISO_DATE.fullmatch(v):
        try:
            return date.fromisoformat(v)
        except ValueError:
            pass
    label = "시작일" if field == "from_date" else "종료일"
    raise Invalid(f"{label}은(는) YYYY-MM-DD 꼴의 날짜여야 합니다.", [FieldError("head", None, field, f"{label}은(는) YYYY-MM-DD 꼴의 날짜여야 합니다.")])


def _validate(s: Session, *, target: str, f: date, t: date, delegate: str | None, by_self: bool, is_new_start: bool, today: date,
              exclude: int | None, set_reason: str | None) -> tuple[list[dict], list[dict]]:
    errs: list[FieldError] = []
    warns: list[dict] = []
    if t < f:
        errs.append(FieldError("head", None, "to_date", "종료일이 시작일보다 앞입니다."))
    if is_new_start and f < today:
        errs.append(FieldError("head", None, "from_date", "시작일은 오늘 이후여야 합니다(지난 날부터 시작할 수 없습니다)."))
    days = (t - f).days + 1
    if by_self:
        mx = env_int("al.absence_max_days", 30, session=s)
        if days > mx:
            errs.append(FieldError("head", None, "to_date", f"본인 부재는 {mx}일 이내입니다(더 길면 결재관리자에게 요청하십시오)."))
    elif days > 90:
        warns.append({"code": "90일 초과", "message": f"부재가 {days}일입니다(90일을 넘습니다)."})
    if not by_self and not (set_reason or "").strip():
        errs.append(FieldError("head", None, "set_reason", "다른 사람의 부재를 설정할 때는 설정 사유를 적어야 합니다."))
    q = select(AlAbsence).where(AlAbsence.emp_no == target, AlAbsence.status.in_(_active(s)), AlAbsence.from_date <= t,
                                AlAbsence.to_date >= f)
    if exclude is not None:
        q = q.where(AlAbsence.absence_seq != exclude)
    if s.scalars(q).first() is not None:
        errs.append(FieldError("head", None, "from_date", "같은 사람의 예정·진행 부재와 기간이 겹칩니다."))
    ck = absence_check(target, delegate, f, t, by_admin=not by_self, exclude_absence_seq=exclude, session=s)
    for b in ck["blocks"]:
        errs.append(FieldError("head", None, "delegate_emp_no", b["message"]))
    warns += ck["warnings"]
    if errs:
        raise Invalid(" / ".join(e.message for e in errs), errs)
    return ck["blocks"], warns


def _set_notice(s: Session, a: AlAbsence, what: str, by_self: bool, by_emp: str | None) -> None:
    rec = emp_recipient(s, a.delegate_emp_no, "대결자")
    if not by_self:
        rec = merge_recipients(emp_recipient(s, a.emp_no, "원결재자"), rec)
    _notify("AL-DELEGATE-SET", rec, {"ref_table": "al_absence", "ref_key": str(a.absence_seq)},
            {"what": what, "absence_seq": a.absence_seq, "emp_no": a.emp_no, "from_date": a.from_date.isoformat(),
             "to_date": a.to_date.isoformat(), "reason": N(a.reason_cd, s), "set_by": by_emp,
             "waiting": len(call_ap("ap_waiting_steps_of", a.emp_no) or [])}, session=s)


def absence_save(data: dict, *, user: Any, absence_seq: int | None = None, session: Session | None = None) -> dict:
    """부재 설정·수정. `data`: `{emp_no, from_date, to_date, reason | reason_cd, reason_text, delegate_emp_no, set_reason}`
    (`emp_no`를 비우면 로그인한 사람 본인). 본인과 결재관리자의 차이·대결자 조건은 7.6절 표 그대로다. 위반은 `Invalid`(칸별 `errors`),
    남의 것을 다루는데 결재관리자가 아니면 `Forbidden`.
    시작일이 오늘이면 저장 즉시 `진행`(03에 `시작`), 이후면 `예정`. 진행 중인 부재는 시작일을 못 바꾸고, 대결자를 바꾸면 `끝남` 뒤 새 대결자로 `시작`.
    돌려주는 값: `{absence_seq, status, warnings, set_kind}`."""
    s = S(session)
    today = clock.today()
    me = emp_of_user(uid_of(user), session=s) if uid_of(user) is not None else None
    old: AlAbsence | None = None
    if absence_seq is not None:
        old = s.get(AlAbsence, absence_seq)
        if old is None:
            raise NotFound("부재 설정이 없습니다.")
        if N(old.status, s) not in ("예정", "진행"):
            raise Conflict("예정·진행 중인 부재만 고칠 수 있습니다.")
    target = old.emp_no if old else (data.get("emp_no") or me)
    if not target:
        raise Invalid("원 결재자를 정하십시오.")
    if old is not None and data.get("emp_no") and data["emp_no"] != old.emp_no:
        raise Invalid("원 결재자는 바꿀 수 없습니다.")
    uid, me_emp, by_admin = _actor(s, user, target)
    f = _as_date(data["from_date"], "from_date") if data.get("from_date") else (old.from_date if old else None)
    t = _as_date(data["to_date"], "to_date") if data.get("to_date") else (old.to_date if old else None)
    if f is None or t is None:
        raise Invalid("시작일과 종료일을 넣으십시오.")
    in_progress = old is not None and N(old.status, s) == "진행"
    if in_progress and f != old.from_date:
        raise Invalid("진행 중인 부재는 시작일을 바꿀 수 없습니다.", [FieldError("head", None, "from_date", "진행 중인 부재는 시작일을 바꿀 수 없습니다.")])
    if in_progress and t < today:
        raise Invalid("종료일은 오늘 이후여야 합니다.", [FieldError("head", None, "to_date", "종료일은 오늘 이후여야 합니다.")])
    delegate = data.get("delegate_emp_no") if "delegate_emp_no" in data else (old.delegate_emp_no if old else None)
    set_reason = data.get("set_reason") if "set_reason" in data else (old.set_reason if old else None)
    _, warns = _validate(s, target=target, f=f, t=t, delegate=delegate, by_self=not by_admin, is_new_start=not in_progress,
                         today=today, exclude=old.absence_seq if old else None, set_reason=set_reason)
    reason_cd = _reason_cd(s, data) if (data.get("reason") or data.get("reason_cd") or old is None) else old.reason_cd
    status = C("2510", "진행" if (in_progress or f <= today) else "예정", s)
    was_progress = in_progress
    old_snap = _snapshot(old) if old is not None else None
    if old is None:
        a = AlAbsence(emp_no=target, from_date=f, to_date=t, reason_cd=reason_cd, reason_text=data.get("reason_text") or None,
                      delegate_emp_no=delegate, set_kind=C("2511", "결재관리자" if by_admin else "본인", s), set_by=uid or 0,
                      set_reason=(set_reason or None) if by_admin else None, status=status, check_yn=False)
        s.add(a)
    else:
        a = old
        a.from_date, a.to_date, a.reason_cd, a.delegate_emp_no, a.status = f, t, reason_cd, delegate, status
        if "reason_text" in data:
            a.reason_text = data["reason_text"] or None
        if by_admin:
            a.set_reason = set_reason
        a.check_yn, a.check_reason = False, None
        a.declined_at = a.decline_reason = None
    if N(status, s) == "진행" and a.started_at is None:
        a.started_at = clock.now()
    s.flush()
    # 03에 알린다(4.3절): 새로 진행이 되면 `시작`, 진행 중 대결자 바꿈이면 `끝남` 뒤 `시작`
    moved = 0
    if N(status, s) == "진행":
        if was_progress and old_snap["delegate_emp_no"] != delegate:
            _hook_snap(target, "끝남", old_snap)
            moved = _hook(s, a, "시작").get("moved", 0)
        elif not was_progress:
            moved = _hook(s, a, "시작").get("moved", 0)
    what = "지정" if old is None else ("바꿈" if (old_snap["delegate_emp_no"] != delegate or old_snap["from_date"] != f
                                                or old_snap["to_date"] != t) else "수정")
    _set_notice(s, a, what, not by_admin, me_emp)
    return {"absence_seq": a.absence_seq, "status": N(a.status, s), "warnings": warns,
            "set_kind": "결재관리자" if by_admin else "본인", "moved": moved}


def absence_preview(emp_no: str, from_date: date, to_date: date, delegate_emp_no: str | None, *, user: Any = None,
                    absence_seq: int | None = None, session: Session | None = None) -> dict:
    """저장 전 안내(02-06 안내 구역): 대결자 검사 결과와 "지금 내 차례인 진행 문서 {n}건은 {시작일}부터 {대결자}에게 갑니다"."""
    s = S(session)
    by_admin = False
    uid = uid_of(user)
    if uid is not None and emp_of_user(uid, session=s) != emp_no:
        by_admin = in_group(user, "APPRADMIN", session=s)
    ck = absence_check(emp_no, delegate_emp_no, from_date, to_date, by_admin=by_admin, exclude_absence_seq=absence_seq, session=s)
    n = len(call_ap("ap_waiting_steps_of", emp_no) or [])
    who = emp_label(delegate_emp_no, "short", session=s) if delegate_emp_no else "(대결자 없음)"
    return {**ck, "waiting_count": n,
            "message": f"지금 내 차례인 진행 문서 {n}건은 {from_date.isoformat()}부터 {who}에게 갑니다."}


def _owner_or_admin(s: Session, user: Any, a: AlAbsence) -> tuple[int | None, bool]:
    uid, _, by_admin = _actor(s, user, a.emp_no)
    return uid, by_admin


def absence_cancel(absence_seq: int, reason: str, *, user: Any, session: Session | None = None) -> dict:
    """[취소]: 본인·결재관리자, 사유 필수. 예정·진행만. 진행이었으면 03에 `끝남`. 대결자에게 `AL-DELEGATE-SET`(취소 안내)."""
    s = S(session)
    a = s.get(AlAbsence, absence_seq)
    if a is None:
        raise NotFound("부재 설정이 없습니다.")
    uid, by_admin = _owner_or_admin(s, user, a)
    if N(a.status, s) not in ("예정", "진행"):
        raise Conflict("예정·진행 중인 부재만 취소할 수 있습니다.")
    if not (reason or "").strip():
        raise Invalid("취소 사유를 적으십시오.")
    was = N(a.status, s)
    _cancel(s, a, reason.strip(), uid)
    me = emp_of_user(uid, session=s) if uid else None
    _set_notice(s, a, "취소", not by_admin, me)
    return {"absence_seq": a.absence_seq, "status": N(a.status, s), "was": was}


def _cancel(s: Session, a: AlAbsence, reason: str, uid: int | None) -> None:
    """상태를 취소로 바꾸고, 진행 중이었으면 03에 `끝남`(대결자의 결재할 문서에서 빠지고 원 결재자에게 돌아간다)."""
    was = N(a.status, s)
    a.status = C("2510", "취소", s)
    a.canceled_by, a.canceled_at, a.cancel_reason = uid, clock.now(), reason[:200]
    s.flush()
    if was == "진행":
        _hook(s, a, "끝남")


def absence_end_today(absence_seq: int, *, user: Any, session: Session | None = None) -> dict:
    """[오늘 끝내기]: 진행 중인 부재의 종료일을 오늘로. 다음 날 `AL.DAILY`가 `끝남`으로 바꾼다(4.3절)."""
    s = S(session)
    a = s.get(AlAbsence, absence_seq)
    if a is None:
        raise NotFound("부재 설정이 없습니다.")
    _owner_or_admin(s, user, a)
    if N(a.status, s) != "진행":
        raise Conflict("진행 중인 부재만 오늘 끝낼 수 있습니다.")
    a.to_date = min(a.to_date, clock.today())
    s.flush()
    return {"absence_seq": a.absence_seq, "to_date": a.to_date, "status": N(a.status, s)}


def absence_decline(absence_seq: int, reason: str, *, user: Any, session: Session | None = None) -> dict:
    """[대결 거절](02-06 탭): 대결자 본인이 사유와 함께 거절한다. 대결자를 비우고 점검 필요를 켜고 원 결재자·결재관리자에게
    `AL-DELEGATE-INVALID`. 진행 중이면 03에 `끝남`(대결자 없는 부재 중에는 문서가 원 결재자에게 머문다)."""
    s = S(session)
    a = s.get(AlAbsence, absence_seq)
    if a is None:
        raise NotFound("부재 설정이 없습니다.")
    uid = uid_of(user)
    if not a.delegate_emp_no or emp_of_user(uid, session=s) != a.delegate_emp_no:
        raise Forbidden("대결자로 지정된 본인만 거절할 수 있습니다.")
    if N(a.status, s) not in ("예정", "진행"):
        raise Conflict("예정·진행 중인 부재만 거절할 수 있습니다.")
    if not (reason or "").strip():
        raise Invalid("거절 사유를 적으십시오.")
    snap = _snapshot(a)
    a.delegate_emp_no = None
    a.declined_at, a.decline_reason = clock.now(), reason.strip()[:200]
    a.check_yn, a.check_reason = True, "대결자 거절"
    s.flush()
    if N(a.status, s) == "진행":
        _hook_snap(a.emp_no, "끝남", snap)
    a_waiting = len(call_ap("ap_waiting_steps_of", a.emp_no) or [])
    _delegate_invalid(s, a, "거절", a_waiting, dedup=f"delegate-invalid:{a.absence_seq}:거절:{clock.today().isoformat()}")
    return {"absence_seq": a.absence_seq, "status": N(a.status, s)}


# ---------------------------------------------------------------- 목록 (02-05·02-06)


def _view(s: Session, a: AlAbsence, *, show_text: bool, with_counts: bool) -> dict:
    d = {"absence_seq": a.absence_seq, "emp_no": a.emp_no, "emp_label": label_of(s, a.emp_no, "dept"), "from_date": a.from_date,
         "to_date": a.to_date, "reason_cd": a.reason_cd, "reason": N(a.reason_cd, s),
         "reason_text": a.reason_text if show_text else None, "delegate_emp_no": a.delegate_emp_no,
         "delegate_label": label_of(s, a.delegate_emp_no, "dept"), "status": N(a.status, s), "set_kind": N(a.set_kind, s),
         "set_by": a.set_by, "set_reason": a.set_reason, "check_yn": bool(a.check_yn), "check_reason": a.check_reason,
         "declined_at": a.declined_at, "decline_reason": a.decline_reason, "updated_at": a.updated_at}
    if with_counts:
        d["waiting"] = len(call_ap("ap_waiting_steps_of", a.emp_no) or [])
        d["delegated"] = len(call_ap("ap_delegated_actions", a.absence_seq) or [])
    return d


def absence_list(*, emp_no: str | None = None, delegate_emp_no: str | None = None, status: str | None = None,
                 date_from: date | None = None, date_to: date | None = None, dept_cd: str | None = None, include_sub: bool = True,
                 set_kind: str | None = None, check_only: bool = False, viewer_emp_no: str | None = None,
                 viewer_is_admin: bool = False, with_counts: bool = False, session: Session | None = None) -> list[dict]:
    """부재 목록. 기간은 겹치는 것. 사유 설명은 본인·결재관리자에게만 보인다(8.3절)."""
    s = S(session)
    q = select(AlAbsence).order_by(AlAbsence.from_date.desc(), AlAbsence.absence_seq.desc())
    if emp_no:
        q = q.where(AlAbsence.emp_no == emp_no)
    if delegate_emp_no:
        q = q.where(AlAbsence.delegate_emp_no == delegate_emp_no)
    if status:
        q = q.where(AlAbsence.status == C("2510", status, s))
    if date_from:
        q = q.where(AlAbsence.to_date >= date_from)
    if date_to:
        q = q.where(AlAbsence.from_date <= date_to)
    if set_kind:
        q = q.where(AlAbsence.set_kind == C("2511", set_kind, s))
    if check_only:
        q = q.where(AlAbsence.check_yn == True)  # noqa: E712
    rows = list(s.scalars(q))
    if dept_cd:
        from ..og.services import dept_members as dm
        members = set(dm(dept_cd, include_sub=include_sub, session=s))
        rows = [a for a in rows if a.emp_no in members]
    return [_view(s, a, show_text=viewer_is_admin or a.emp_no == viewer_emp_no, with_counts=with_counts) for a in rows]
