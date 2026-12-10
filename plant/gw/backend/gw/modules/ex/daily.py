"""매일 점검 `EX.DAILY`의 처리와 일일 알림 추출기 (그룹웨어 04 7.10절, 4.9절). 예약 작업 껍데기는 `jobs/daily.py`.

| 단계 | 찾는 것 | 하는 일 |
|---|---|---|
| 1 통지 미해결 | `ex_link.notify_state`가 `실패`·`취소`, 또는 `대기`가 `ex.notify_warn_min` 넘음 | `EX-DAILY-CHECK` 목록의 "통지 미해결 n건" |
| 2 확정실패 미해결 | 마지막 회신 `확정실패`이고 `ex.fail_open_hours` 지남 | "확정실패 미해결 n건"(문서마다 `EX-CONFIRM-FAIL`을 다시 보내지 않는다) |
| 3 ERP 거절로 닫힌 문서 | 지난 실행 뒤 `link_state`가 `ERP거절`이 된 문서 | "ERP 거절 n건" |
| 4 짝 불일치 | 지난 실행 뒤 `문서종류없음`·`양식코드다름` 거절, `erp_seen_*`와 기대값이 다른 매핑 | "짝 불일치 n건"(문서 종류 수) |
| 5 끝난 작성 건 정리 | `만료`·`취소`이고 `closed_at` + `ex.expired_body_keep_days` 지남, `purged_at` 없음 | 본문·추천 결재선 비움, ERP 첨부 사본 삭제 표시(행·해시·번호·기록은 남김) |
| 6 실행 기록 | — | 단계마다 건수. 1~4가 모두 0이면 `EX-DAILY-CHECK`를 보내지 않는다 |

완료 뒤 회신이 오지 않는 문서는 03 `AP.DAILY`가 맡는다(4.9절 경계): `done_acked`가 참인 문서만 그쪽이 센다. 처리는 커밋하지 않는다(실행기가 한다).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

from gw.core import nt_extractor, nt_put

from ..nt.models import NtItem
from ..nt.services import get_rule
from ..sy.attach_services import attach_delete, attach_list
from ..sy.services import env_int
from .mapping import map_by_seq
from .models import ExDocMap, ExDraft, ExDraftReject, ExLink
from .notify import admin_users

RULE = "EX-DAILY-CHECK"
PURGE_REASON = "상신되지 않은 연동 작성 건"


def _recipients(s: Session) -> list[tuple[int, str]]:
    return [(u, "결재관리자") for u in admin_users(s, "APPRADMIN")] + [(u, "시스템관리자") for u in admin_users(s, "SYSADMIN")]


def notify_unresolved(s: Session, at: datetime) -> list[ExLink]:
    """1단계. `거절`(ERP 거절로 닫힘)은 3단계의 몫이라 세지 않는다."""
    warn = timedelta(minutes=env_int("ex.notify_warn_min", 10, session=s))
    bad = [code("4507", n, session=s) for n in ("실패", "취소")]
    wait = code("4507", "대기", session=s)
    out = []
    for l in s.scalars(select(ExLink).order_by(ExLink.link_seq)):
        if l.notify_state in bad or (l.notify_state == wait and l.notify_wait_since and l.notify_wait_since + warn <= at):
            out.append(l)
    return out


def fail_unresolved(s: Session, at: datetime) -> list[ExLink]:
    """2단계."""
    limit = timedelta(hours=env_int("ex.fail_open_hours", 24, session=s))
    fail = code("4506", "확정실패", session=s)
    return [l for l in s.scalars(select(ExLink).where(ExLink.last_reply_kind == fail).order_by(ExLink.link_seq))
            if l.last_reply_at and l.last_reply_at + limit <= at]


def rejected_docs(s: Session, since: datetime) -> list[ExLink]:
    """3단계. 닫힌 때(`ended_at`)가 지난 실행 뒤인 `ERP거절` 문서."""
    st = code("4508", "ERP거절", session=s)
    return list(s.scalars(select(ExLink).where(ExLink.link_state == st, ExLink.ended_at >= since).order_by(ExLink.link_seq)))


def mismatched_kinds(s: Session, since: datetime) -> list[str]:
    """4단계. 문서 종류 코드(중복 없이): 지난 실행 뒤 `문서종류없음`·`양식코드다름`으로 거절된 것과, ERP가 보낸 값이 기대값과 다른 매핑."""
    kinds: dict[str, None] = {}
    reasons = [code("4509", n, session=s) for n in ("문서종류없음", "양식코드다름")]
    for r in s.scalars(select(ExDraftReject).where(ExDraftReject.reason_cd.in_(reasons), ExDraftReject.received_at >= since)
                       .order_by(ExDraftReject.rej_seq)):
        kinds[r.doc_kind_cd] = None
    for m in s.scalars(select(ExDocMap).where(ExDocMap.erp_seen_at.is_not(None), ExDocMap.erp_seen_at >= since).order_by(ExDocMap.map_seq)):
        d = map_by_seq(m.map_seq, session=s) or {}
        if ((m.erp_seen_form_cd and m.erp_seen_form_cd != d.get("form_cd"))
                or (m.erp_seen_confirm_name and m.erp_expect_use_yn and m.erp_seen_confirm_name != m.erp_confirm_name)
                or (m.erp_seen_kind_name and m.erp_expect_use_yn and m.erp_seen_kind_name != m.doc_kind_name)):
            kinds[m.doc_kind_cd] = None
    return list(kinds)


def purge_closed_drafts(s: Session, at: datetime) -> int:
    """5단계: 만료·취소 뒤 `ex.expired_body_keep_days`가 지난 작성 건의 본문 사본을 비우고 ERP 첨부 사본을 삭제 표시한다."""
    keep = timedelta(days=env_int("ex.expired_body_keep_days", 7, session=s))
    states = [code("4501", n, session=s) for n in ("만료", "취소")]
    n = 0
    for d in s.scalars(select(ExDraft).where(ExDraft.status.in_(states), ExDraft.closed_at.is_not(None), ExDraft.purged_at.is_(None))
                       .order_by(ExDraft.draft_seq)):
        if d.closed_at + keep > at:
            continue
        d.body_json, d.suggested_json, d.purged_at = None, None, at
        if d.attach_group_seq:
            for f in attach_list(d.attach_group_seq, session=s):
                attach_delete(d.attach_group_seq, f["serl"], PURGE_REASON, session=s)
        n += 1
    s.flush()
    return n


def run_daily(s: Session, day: date, *, since: datetime | None = None, at: datetime | None = None, put: bool = True) -> dict:
    """여섯 단계를 순서대로. `{notify, fail, reject, mismatch, purged, sent}`. `sent` = `EX-DAILY-CHECK`로 넣은 알림 수."""
    at = at or clock.now()
    since = since or (at - timedelta(days=1))
    out = {"notify": len(notify_unresolved(s, at)), "fail": len(fail_unresolved(s, at)), "reject": len(rejected_docs(s, since)),
           "mismatch": len(mismatched_kinds(s, since))}
    out["purged"] = purge_closed_drafts(s, at)
    out["sent"] = 0
    if put and any(out[k] for k in ("notify", "fail", "reject", "mismatch")):
        out["sent"] = len(nt_put(RULE, _recipients(s), {"ref_table": "ex_link"}, card_params(day, out), key_of(day), base_date=day,
                                 src="EX.DAILY", session=s))
    return out


def key_of(day: date) -> str:
    return f"EX-DAILY:{day.isoformat()}"


def card_params(day: date, c: dict) -> dict:
    return {"date": day.isoformat(), "notify_n": c["notify"], "fail_n": c["fail"], "reject_n": c["reject"], "mismatch_n": c["mismatch"]}


@nt_extractor(RULE)
def ex_daily_check_targets(day: date) -> list[tuple]:
    """`NT.DAILY`가 부르는 추출기. `EX.DAILY`가 이미 그날 알림을 넣었으면(같은 중복 키) 만들지 않는다. 지난 실행 시각을 알 수 없어 하루 전부터 본다."""
    from plant_common.db import current_session

    s = current_session()
    at = datetime.combine(day, time(8, 10)) if day != clock.today() else clock.now()
    rule = get_rule(s, RULE)
    if s.scalars(select(NtItem.item_seq).where(NtItem.rule_seq == rule.rule_seq, NtItem.dedup_key == key_of(day)).limit(1)).first() is not None:
        return []
    c = run_daily(s, day, since=at - timedelta(days=1), at=at, put=False)
    if not any(c[k] for k in ("notify", "fail", "reject", "mismatch")):
        return []
    return [(_recipients(s), {"ref_table": "ex_link"}, card_params(day, c), key_of(day), None, None)]
