"""매일 점검 `AP.DAILY`의 처리와 일일 알림 추출기 (그룹웨어 03 7.11절, 4.7절, 7.10절). 예약 작업 껍데기는 `jobs/daily.py`.

| 단계 | 처리 |
|---|---|
| 1 오래된 보류 | `AP-HOLD-AGED`(보류한 사람, 기안자). 같은 문서는 `ap.hold_aged_biz_days`(3)영업일마다 한 번 |
| 2 ERP 회신 없음 | `AP-ERP-NOREPLY`를 결재관리자·시스템관리자에게 한 장. `done_acked`인 문서만(04 `ex_notify_state`) |
| 3 놓친 퇴직·휴직 | 01 `og_status_changes(지난 실행 시각)` → `ap_on_org_change` 다시 부름 |
| 4 멈춘 문서 | 차례인 칸의 `blocked_reason`을 맞추고, 대결자 없음이면 02 `delegate_problem` |
| 5 만료된 연동 임시저장 | 만료·취소 뒤 `ap.expired_draft_keep_days`(7)일이 지난 것을 지운다 |
| 6 보존 기한 집계 | `ap_retain_overdue_count()`(읽을 때 센다. 이 단계는 건수를 실행 기록에 남긴다) |

`AP-HOLD-AGED`는 규칙이 `일일`이라 `NT.DAILY`의 `@nt_extractor`(`ap_hold_aged_targets`)로도 대상을 뽑는다. 같은 대상을 `AP.DAILY`가 먼저 넣으면(7.11절 1단계)
추출기는 이미 넣은 것을 거르므로 겹치지 않는다. 처리는 커밋하지 않는다(실행기가 한다).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db.engine import current_session

from gw.core import emp_can_draft, emp_get, env_int, group_members, nt_extractor, nt_put, og_status_changes
from gw.modules.al.services import delegate_of, delegate_problem
from gw.modules.nt.models import NtItem
from gw.modules.nt.services import business_days_between, get_rule

from . import hooks
from .drafts import delete_draft_rows
from .models import ApDoc, ApLine
from .notify import _name_title, base_params, uid
from .org_change import ap_on_org_change
from .reads import ap_retain_overdue_count
from .util import C, N, ST_DONE, ST_DRAFT, ST_RUN, TURN_STATUSES, SYSTEM, doc_key, lines_of, now

AUTO_REASONS = ("결재자 퇴직", "결재자 휴직", "계정 중지")


# ---------------------------------------------------------------- 1 오래된 보류


def hold_aged_rows(s: Session, day: date) -> list[tuple]:
    """`[(recipients, target, params, dedup_key, importance, merge_key)]` — `@nt_extractor`의 출력 모양. 이미 넣은 회차(같은 문서·같은 `k`)는 뺀다."""
    limit = max(env_int("ap.hold_aged_biz_days", 3, session=s), 1)
    rule = get_rule(s, "AP-HOLD-AGED")
    rows: list[tuple] = []
    q = (select(ApDoc, ApLine).join(ApLine, (ApLine.doc_seq == ApDoc.doc_seq) & (ApLine.line_no == ApDoc.current_line_no))
         .where(ApDoc.status == C("3501", ST_RUN, s), ApLine.status == C("3503", "보류", s), ApDoc.hold_since.is_not(None))
         .order_by(ApDoc.doc_seq))
    for d, ln in s.execute(q):
        days = business_days_between(d.hold_since.date(), day)
        k = days // limit
        if k < 1:
            continue
        key = f"DOC:{d.doc_id}:HOLD{k}"
        if s.scalars(select(NtItem.item_seq).where(NtItem.rule_seq == rule.rule_seq, NtItem.dedup_key == key).limit(1)).first() is not None:
            continue
        actor = ln.actor_emp_no or ln.emp_no
        rec = [(uid(s, ln.emp_no), "결재자")]
        if actor != ln.emp_no:
            rec.append((uid(s, actor), "결재자"))
        rec.append((uid(s, d.drafter_emp_no), "기안자"))
        rec = [(u, r) for u, r in rec if u is not None]
        params = base_params(s, d, hold_days=days, actor_label=_name_title(s, actor), hold_since=d.hold_since.date(),
                             comment=ln.comment or "")
        rows.append((rec, {"ref_table": "ap_doc", "ref_seq": d.doc_seq, "sec_grade": d.sec_grade}, params, key, None, doc_key(d)))
    return rows


@nt_extractor("AP-HOLD-AGED")
def ap_hold_aged_targets(day: date) -> list[tuple]:
    """`NT.DAILY`가 부르는 추출기(규칙 `AP-HOLD-AGED`의 `extractor` 이름)."""
    return hold_aged_rows(current_session(), day)


def step_hold_aged(s: Session, day: date) -> int:
    n = 0
    for rec, tgt, par, dedup, imp, mk in hold_aged_rows(s, day):
        n += len(nt_put("AP-HOLD-AGED", rec, tgt, par, dedup, imp, mk, base_date=day, src="AP.DAILY", session=s))
    return n


# ---------------------------------------------------------------- 2 ERP 회신 없음


def erp_noreply_docs(s: Session, at: datetime) -> list[ApDoc]:
    """연동 문서 중 완료된 지 `ap.erp_reply_wait_hours`(2시간)가 지났고, ERP가 완료 이벤트를 실제로 받았는데(`done_acked`) 회신이 비어 있는 것.
    `done_acked`가 거짓이거나 04가 상태를 주지 않으면(등록 없음) 세지 않는다 — 통지 실패는 04 `EX.DAILY`가 센다(4.7절)."""
    wait = timedelta(hours=env_int("ap.erp_reply_wait_hours", 2, session=s))
    out = []
    q = (select(ApDoc).where(ApDoc.origin_kind == C("3511", "연동", s), ApDoc.status == C("3501", ST_DONE, s), ApDoc.ended_at.is_not(None))
         .order_by(ApDoc.doc_seq))
    for d in s.scalars(q):
        if d.ended_at + wait > at:
            continue
        ns = hooks.call_ex("ex_notify_state", d.doc_seq)
        if not ns or not ns.get("done_acked"):
            continue
        if hooks.call_ex("ex_result_of", d.doc_seq):
            continue
        out.append(d)
    return out


def step_erp_noreply(s: Session, day: date, at: datetime) -> int:
    docs = erp_noreply_docs(s, at)
    if not docs:
        return 0
    hours = lambda d: f"{int((at - d.ended_at).total_seconds() // 3600)}시간"  # noqa: E731
    rec = [(u, "결재관리자") for u in group_members("APPRADMIN", session=s)] + [(u, "시스템관리자") for u in group_members("SYSADMIN", session=s)]
    params = {"count": f"{len(docs)}", "items_text": ", ".join(d.doc_id for d in docs),
              "form_name": ", ".join(dict.fromkeys(d.form_name for d in docs)),
              "done_at": ", ".join(d.ended_at.strftime("%Y-%m-%d %H:%M") for d in docs),
              "elapsed": ", ".join(hours(d) for d in docs)}
    from .notify import PARAM_DESC

    full = {k: "" for k in PARAM_DESC}
    full.update(params, doc_id=docs[0].doc_id)  # 링크 틀이 요구하는 값
    nt_put("AP-ERP-NOREPLY", rec, {"ref_table": "ap_doc"}, full, f"ERP-NOREPLY:{day.isoformat()}", base_date=day, src="AP.DAILY", session=s)
    return len(docs)


# ---------------------------------------------------------------- 3 놓친 퇴직·휴직


def step_missed_org(s: Session, since: datetime) -> int:
    n = 0
    for ch in og_status_changes(since, session=s):
        n += ap_on_org_change(ch["emp_no"], {"work_status": ch["from_status"]}, {"work_status": ch["to_status"]}, session=s)
    return n


# ---------------------------------------------------------------- 4 멈춘 문서


def blocked_reason_for(s: Session, doc: ApDoc, line: ApLine, day: date) -> tuple[str | None, dict | None]:
    """차례인 칸의 멈춘 사유: 원 결재자의 `결재자 퇴직`·`결재자 휴직`·`계정 중지`, 부재인데 02 `delegate_of`가 "없음"(why ≠ `부재 아님`)이면 `대결자 없음`
    (why가 `대결자 없음`이 아니면 `대결자 없음 (why)`). `(사유, 대결자 없음일 때 delegate_of의 결과)`."""
    e = emp_get(line.emp_no, session=s)
    ws = (e or {}).get("work_status")
    if ws == "퇴직":
        return "결재자 퇴직", None
    if ws == "휴직":
        return "결재자 휴직", None
    ok = emp_can_draft(line.emp_no, day, session=s)
    if not ok["ok"] and ok["reason"] in ("계정 중지", "계정 없음"):
        return "계정 중지", None
    dd = delegate_of(line.emp_no, day, doc.sec_grade, doc.drafter_emp_no, session=s)
    if dd["none"] and dd["why"] != "부재 아님":
        return ("대결자 없음" if dd["why"] == "대결자 없음" else f"대결자 없음 ({dd['why']})"), dd
    return None, None


def step_stuck(s: Session, day: date) -> dict:
    """차례인 칸의 `blocked_reason`을 맞춘다(03-11 `멈춘 문서만`이 읽는다). 대결자 없음이면 02 `delegate_problem`(02가 하루 한 번으로 거른다)."""
    turn = [C("3503", n, s) for n in TURN_STATUSES]
    q = (select(ApDoc, ApLine).join(ApLine, (ApLine.doc_seq == ApDoc.doc_seq) & (ApLine.line_no == ApDoc.current_line_no))
         .where(ApDoc.status == C("3501", ST_RUN, s), ApLine.line_no > 0, ApLine.status.in_(turn)).order_by(ApDoc.doc_seq))
    changed = stuck = 0
    for d, ln in s.execute(q).all():
        want, dd = blocked_reason_for(s, d, ln, day)
        if want is not None:
            stuck += 1
        if dd is not None and dd.get("absence_seq"):
            delegate_problem(dd["absence_seq"], d.doc_id, dd["why"], session=s)
        cur = ln.blocked_reason
        if want is None and cur and (cur in AUTO_REASONS or cur.startswith("대결자 없음")):
            ln.blocked_reason = None
            changed += 1
        elif want is not None and want != cur:
            ln.blocked_reason = want
            changed += 1
    s.flush()
    return {"stuck": stuck, "changed": changed}


# ---------------------------------------------------------------- 5 만료된 연동 임시저장


def _as_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime.combine(v, datetime.min.time())
    return None


def step_expired_drafts(s: Session, day: date) -> int:
    """작성구분 `연동`·상태 `임시저장`이고 04 `ex_draft_check(draft_seq, user_seq=None)`가 `만료`·`취소`인 문서를 그 뒤 `ap.expired_draft_keep_days`(7)일이 지나면
    지운다(행·딸린 행, 기안자가 더한 첨부는 `attach_delete`). 만료 시각은 04 `ex_draft_get`의 `expires_at`(없으면 `submit_deadline`, 그것도 없으면 마지막 저장 일시).
    결재 문서 ID가 없는 문서라 처리 이력은 없고 실행 기록에 건수만 남는다. 04가 등록하지 않았으면 아무것도 하지 않는다."""
    if not hooks.has_ex("ex_draft_check"):
        return 0
    keep = env_int("ap.expired_draft_keep_days", 7, session=s)
    q = select(ApDoc).where(ApDoc.origin_kind == C("3511", "연동", s), ApDoc.status == C("3501", ST_DRAFT, s), ApDoc.draft_seq.is_not(None))
    n = 0
    for d in list(s.scalars(q)):
        chk = hooks.call_ex("ex_draft_check", d.draft_seq, user_seq=None)
        if not chk or chk.get("ok") or chk.get("reason") not in ("만료", "취소"):
            continue
        base = None
        if hooks.has_ex("ex_draft_get"):
            dr = hooks.call_ex("ex_draft_get", d.draft_seq) or {}
            base = _as_dt(dr.get("expires_at"))
        base = base or _as_dt(chk.get("submit_deadline")) or d.saved_at
        if day >= base.date() + timedelta(days=keep):
            delete_draft_rows(s, d)
            n += 1
    return n


# ---------------------------------------------------------------- 전체


def run_daily(s: Session, day: date, *, since: datetime | None = None, at: datetime | None = None) -> dict:
    """여섯 단계를 순서대로. `{hold, erp, org, stuck, stuck_changed, drafts, overdue}`."""
    at = at or now()
    since = since or (at - timedelta(days=1))
    out: dict[str, Any] = {"hold": step_hold_aged(s, day), "erp": step_erp_noreply(s, day, at), "org": step_missed_org(s, since)}
    st = step_stuck(s, day)
    out.update(stuck=st["stuck"], stuck_changed=st["changed"], drafts=step_expired_drafts(s, day),
               overdue=ap_retain_overdue_count(session=s)["docs"])
    return out
