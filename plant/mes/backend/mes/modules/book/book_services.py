"""06 데이터북 처리 — 만들기·템플릿 바꾸기·수록 항목 더하기·빼기·해당없음·무효 (MES 06 7.8·7.10절, 4.3·4.4절, 6.5절).

화면 06-08이 쓰고 `RP.DAILY`(7.18절 3)가 만들기·모으기에 쓴다. 세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않는다).
거절은 `plant_common.errors`의 `Invalid`(422)·`Conflict`(409)·`Forbidden`(403)·`NotFound`(404). **기능 권한은 `who`를 주면 서버가 본다**(화면은 늘 `ctx.user`를 준다,
8.2절). `who=None`은 시스템 처리(배치)다.

| 처리 | 하는 일 | 기능(8.2절) |
|---|---|---|
| `book_create` | 호기 하나에 데이터북 하나(무효 제외). 템플릿을 고르고 목차를 복사한다(7.8절) | `DB.ASSEMBLE` |
| `book_change_template` | 발행 이력이 없을 때만. 목차를 새 Rev로 다시 복사, 사람이 넣은 항목은 같은 순번으로 옮기고 없으면 `제외` | `DB.ISSUE` |
| `item_add` | [항목 추가]: 올린 파일 묶음 또는 다른 문서의 기록(검사번호·부적합번호·차지번호)의 묶음 | `DB.ASSEMBLE` |
| `item_exclude` | [항목 제외]: 자동·사람 항목 모두 `제외`(자동 항목은 다시 모아도 `제외`) | `DB.ASSEMBLE` |
| `sec_na` | [해당없음]: 요구가 `해당시필수`·`선택`인 목차만, 사유★. 필수는 안 된다(4.4절) | `DB.ASSEMBLE` |
| `book_void` | [무효]: 발행 이력이 없을 때만, 사유★ | `DB.ISSUE` |
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..sy import services as _sy
from ..sy.models import SyAttachGroup
from ..sy.services import Who
from ..sy.attach_services import attach_list
from ..wo.models import WoPlan
from . import tmpl_services as _ts
from .collect import GENERATED_KINDS, collect_book, recompute_section, recompute_sections
from .common import (ASSEMBLE_FUNC, ISSUE_FUNC, OPEN_STATES, get_book, hist, item_of_book, need_func, need_open, sec_of, secs_of, state,
                     user_seq_of, uid, used_items)
from .models import DbBook, DbBookItem, DbBookSec, DbIssue
from .scope import Scope

__all__ = ["book_create", "book_change_template", "item_add", "item_exclude", "sec_na", "book_void", "units_without_book"]


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _pick_origin(plans: list[WoPlan]) -> str | None:
    """출처(1512): 호기의 생산계획 중 가장 제한이 큰 것(코드값이 큰 쪽)."""
    vals = [p.data_origin for p in plans if p.data_origin]
    return max(vals) if vals else None


def live_book(s: Session, plant_seq: int, unit_no: str) -> DbBook | None:
    """그 호기의 무효 아닌 데이터북(7.8절 "하나")."""
    return s.scalars(select(DbBook).where(DbBook.plant_seq == plant_seq, DbBook.unit_no == unit_no,
                                          DbBook.status != _sy.code("6510", "무효", session=s)).order_by(DbBook.book_seq)).first()


def units_without_book(s: Session, plant_seq: int | None = None) -> list[tuple[int, str]]:
    """02 `wo_plan`에 생산계획이 있고 무효 아닌 데이터북이 없는 호기 `(공장, 호기번호)`(7.8절 자동 생성·06-08 코드도움)."""
    q = select(WoPlan.plant_seq, WoPlan.unit_no).where(WoPlan.unit_no.is_not(None), WoPlan.unit_no != "").distinct()
    if plant_seq is not None:
        q = q.where(WoPlan.plant_seq == plant_seq)
    have = {(b.plant_seq, b.unit_no) for b in s.scalars(select(DbBook).where(DbBook.status != _sy.code("6510", "무효", session=s)))}
    return sorted((p, u) for p, u in s.execute(q) if (p, u) not in have)


def _copy_secs(s: Session, b: DbBook, secs: list[dict]) -> None:
    pending = _sy.code("6512", "판단대기", session=s)
    for x in secs:
        s.add(DbBookSec(book_seq=b.book_seq, sec_no=x["sec_no"], sec_name=x["sec_name"], req_kind=x["req_kind"], src_kind=x["src_kind"],
                        src_filter=x["src_filter"], na_rule=x["na_rule"] or "없음", guide_text=x["guide_text"], fill_status=pending, item_cnt=0, na_auto=False))
    s.flush()


def book_create(unit_no: str, plant_seq: int, *, tmpl_cd: str | None = None, kind: str = "수동", base_date: date | None = None,
                who: Who = None, by: int | None = None, session: Session | None = None) -> DbBook:
    """데이터북을 만든다(7.8절). 번호는 01 `next_no('DB_BOOK', 기준일, parent=호기번호)`(`DB-` + 호기번호)다.

    - 그 공장·호기에 02 생산계획이 하나도 없으면 422, 무효 아닌 데이터북이 이미 있으면 409.
    - 템플릿: `tmpl_cd`를 주면 그 코드의 유효 개정, 아니면 프로젝트번호가 적용 규칙에 맞는 것, 없으면 `db.default_tmpl`(06-07 `tmpl_for`). 유효 템플릿이 없으면 422.
    - 머리 값(프로젝트명·매출처명·호기품명·납품예정일)은 가장 최근에 받은 생산계획의 것, 등급은 생산계획 중 가장 높은 것.
    - 목차는 템플릿의 목차를 복사하고, 수록 상태를 처음 계산한다(자동 모으기는 따로).
    """
    s = _s(session)
    need_func(who, ASSEMBLE_FUNC, s, "데이터북을 만들")
    unit_no = (unit_no or "").strip()
    if not unit_no:
        raise Invalid("호기번호를 넣으십시오.")
    plans = list(s.scalars(select(WoPlan).where(WoPlan.plant_seq == plant_seq, WoPlan.unit_no == unit_no).order_by(WoPlan.plan_seq)))
    if not plans:
        raise Invalid(f"호기 {unit_no}의 생산계획이 없습니다. 생산계획이 있는 호기에만 데이터북을 만들 수 있습니다.")
    if live_book(s, plant_seq, unit_no) is not None:
        raise Conflict(f"호기 {unit_no}의 데이터북이 이미 있습니다. 호기 하나에 데이터북은 하나입니다.")
    latest = max(plans, key=lambda p: (p.last_recv_at, p.plan_seq))
    tmpl = _ts.tmpl_for(tmpl_cd.strip() if tmpl_cd else None, pjt_no=latest.pjt_no, session=s)
    if tmpl is None:
        raise Invalid("쓸 수 있는 유효 데이터북 템플릿이 없습니다. 06-07에서 템플릿을 승인하십시오.")
    base = base_date or clock.today()
    no = _sy.next_no("DB_BOOK", base, parent=unit_no, session=s)
    grade = None
    for p in plans:
        grade = _sy.grade_max(grade, p.sec_grade, session=s)
    b = DbBook(book_no=no, plant_seq=plant_seq, pjt_no=latest.pjt_no or "", unit_no=unit_no, pjt_name=latest.pjt_name or "", cust_name=latest.cust_name or "",
               unit_name=latest.unit_name or "", tmpl_seq=tmpl["tmpl_seq"], status=_sy.code("6510", "조립중", session=s), base_date=base,
               sec_grade=grade or latest.sec_grade, data_origin=_pick_origin(plans) or latest.data_origin, created_kind="자동" if kind == "자동" else "수동",
               deliv_plan_date=latest.unit_due_date, deliv_date_src="연동" if latest.unit_due_date else "없음", block_cnt=0, warn_cnt=0,
               changed_after_issue=False)
    s.add(b)
    s.flush()
    _copy_secs(s, b, tmpl["secs"])
    recompute_sections(s, b)
    hist(s, b, "생성", f"{'자동' if kind == '자동' else '수동'} 생성: 템플릿 {tmpl['tmpl_cd']} Rev.{tmpl['rev_no']}, 목차 {len(tmpl['secs'])}", by=by if by is not None else user_seq_of(who))
    return b


def book_change_template(book: int | str | DbBook, tmpl_cd: str, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBook:
    """[템플릿 바꾸기](7.8절): 발행 이력이 없을 때만. 목차를 새 Rev로 다시 복사한다. 사람이 넣은 수록 항목은 같은 순번이 있으면 그 순번으로 두고 없으면 `제외`,
    자동 항목은 이어서 자동 모으기로 다시 맞춘다. 이력 `템플릿변경`."""
    s = _s(session)
    need_func(who, ISSUE_FUNC, s, "템플릿을 바꿀")
    b = get_book(s, book)
    need_open(s, b, "템플릿을 바꿀")
    if s.scalar(select(func.count()).select_from(DbIssue).where(DbIssue.book_seq == b.book_seq)):
        raise Conflict("발행한 적이 있는 데이터북은 템플릿을 바꿀 수 없습니다. 개정 발행으로 고치십시오.")
    tmpl = _ts.tmpl_for((tmpl_cd or "").strip() or None, pjt_no=b.pjt_no, session=s)
    if tmpl is None:
        raise Invalid("유효한 템플릿이 아닙니다. 06-07에서 승인된 템플릿 코드를 넣으십시오.")
    if tmpl["tmpl_seq"] == b.tmpl_seq:
        raise Conflict("이미 이 템플릿 Rev를 쓰고 있습니다.")
    old = {x.sec_no: x for x in secs_of(s, b.book_seq)}
    new = {x["sec_no"]: x for x in tmpl["secs"]}
    gone_sec = [n for n in old if n not in new]
    out_cd = _sy.code("6521", "제외", session=s)
    used = _sy.code("6521", "사용", session=s)
    for it in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.add_kind == "사람", DbBookItem.item_status == used,
                                                 DbBookItem.sec_no.in_(gone_sec or [""]))):
        it.item_status, it.excluded_by, it.excluded_at = out_cd, uid(s, by if by is not None else user_seq_of(who)), clock.now()
        it.exclude_reason = "템플릿 변경: 새 목차에 같은 순번이 없음"
    gone_cd = _sy.code("6521", "원천없음", session=s)
    for n in gone_sec:  # 목차에서 빠진 순번: 자동 항목은 `원천없음`으로 두고, 이어지는 자동 모으기가 새 순번에서 다시 보면 `사용`으로 돌려 옮긴다
        for it in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.sec_no == n, DbBookItem.add_kind == "자동",
                                                     DbBookItem.item_status == used)):
            it.item_status = gone_cd
        s.delete(old[n])
    s.flush()
    for n, x in new.items():
        row = old.get(n)
        if row is None:
            _copy_secs(s, b, [x])
        else:
            row.sec_name, row.req_kind, row.src_kind, row.src_filter = x["sec_name"], x["req_kind"], x["src_kind"], x["src_filter"]
            row.na_rule, row.guide_text = x["na_rule"] or "없음", x["guide_text"]
    b.tmpl_seq = tmpl["tmpl_seq"]
    s.flush()
    hist(s, b, "템플릿변경", f"템플릿 {tmpl['tmpl_cd']} Rev.{tmpl['rev_no']}로 바꿈", by=by if by is not None else user_seq_of(who))
    collect_book(b, by=by if by is not None else user_seq_of(who), session=s)
    return b


# ================================================================ 수록 항목


def _ref_group(sc: Scope, ref_kind: str, ref_no: str) -> tuple[int | None, str, str | None]:
    """다른 문서의 기록(검사번호·부적합번호·차지번호)의 첨부 묶음 `(묶음, 제목, 원천 테이블)`. 그 호기 범위 안의 기록만."""
    no = (ref_no or "").strip()
    if ref_kind == "검사":
        for k in ("nde_reports", "proc_reports", "hydro_reports"):
            for r in sc.insp_items.get(k, []):
                if r["insp_no"] == no:
                    return r.get("print_attach_group_seq"), f"검사 {no}", "qi_insp"
    elif ref_kind == "부적합":
        for r in sc.insp_items.get("ncr_reports", []):
            if r["ncr_no"] == no:
                return r.get("print_attach_group_seq"), f"부적합 {no}", "nc_ncr"
    elif ref_kind == "차지":
        for r in sc.weld_items.get("pwht", []):
            if r["charge_no"] == no:
                return r.get("chart_bundle"), f"PWHT {no}", "ht_charge"
    else:
        raise Invalid("기록 종류는 검사·부적합·차지 중 하나입니다.")
    raise Invalid(f"이 호기 범위에서 {ref_kind} {no}을(를) 찾을 수 없습니다.")


def item_add(book: int | str | DbBook, sec_no: str, title: str, *, attach_group_seq: int | None = None, ref_kind: str | None = None,
             ref_no: str | None = None, src_no: str | None = None, plan_seq: int | None = None, who: Who = None, by: int | None = None,
             session: Session | None = None) -> DbBookItem:
    """[항목 추가](5.8절): 목차 순번★, 제목★, 파일(올린 묶음) 또는 다른 문서의 기록. 수록 항목은 `사람`이 넣은 것(`MAN:{일련번호}`)이다.

    - 올린 묶음(`attach_group_seq`)은 01 첨부 화면 틀로 올린 것: 소유 표가 `db_book_item`이고 아직 어느 수록 항목도 가리키지 않으며, 만든 사람이 지금 사람이고,
      파일이 하나 이상이며, **등급이 데이터북 등급보다 낮지 않아야** 한다(7.16절).
    - 다른 문서의 기록은 `ref_kind`(검사·부적합·차지)와 `ref_no`로 그 호기 범위의 기록 묶음을 가리킨다(복사하지 않는다).
    - 그 목차 항목에 사람이 정한 해당없음이 있었으면 풀린다(수록이 생겼으므로, 12절).
    """
    s = _s(session)
    need_func(who, ASSEMBLE_FUNC, s, "수록 항목을 더할")
    b = get_book(s, book)
    need_open(s, b, "수록 항목을 더할")
    sec = sec_of(s, b.book_seq, (sec_no or "").strip())
    if sec is None:
        raise Invalid("목차 순번이 없습니다.")
    title = (title or "").strip()
    if not title:
        raise Invalid("제목을 넣으십시오.")
    sc = Scope(s, b)
    tbl = None
    src_tbl = None
    if attach_group_seq:
        g = s.get(SyAttachGroup, int(attach_group_seq))
        if g is None or g.src_table != "db_book_item":
            raise Invalid("이 화면에서 올린 파일 묶음이 아닙니다.")
        if s.scalar(select(func.count()).select_from(DbBookItem).where(DbBookItem.attach_group_seq == g.attach_group_seq)):
            raise Conflict("이미 수록 항목에 쓴 파일 묶음입니다.")
        uid_ = user_seq_of(who)
        if uid_ is not None and g.created_by != uid_ and not _sy.is_super(who):
            raise Forbidden("다른 사람이 올린 파일 묶음은 쓸 수 없습니다.")
        if not attach_list(g.attach_group_seq, session=s):
            raise Invalid("파일을 먼저 올리십시오.")
        if _sy.grade_level(g.sec_grade, session=s) < _sy.grade_level(b.sec_grade, session=s):
            raise Invalid("올린 파일의 등급은 데이터북 등급보다 낮게 둘 수 없습니다.")
        group = g.attach_group_seq
    elif ref_kind and ref_no:
        group, auto_title, src_tbl = _ref_group(sc, ref_kind, ref_no)
        if not group:
            raise Invalid(f"{auto_title}의 출력 묶음이 없어 수록할 수 없습니다.")
        src_no = src_no or ref_no.strip()
    else:
        raise Invalid("파일을 올리거나 다른 문서의 기록을 고르십시오.")
    n = int(s.scalar(select(func.count()).select_from(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key.like("MAN:%"))) or 0) + 1
    while s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key == f"MAN:{n}")).first() is not None:
        n += 1
    grp = s.get(SyAttachGroup, group)
    now = clock.now()
    it = DbBookItem(book_seq=b.book_seq, sec_no=sec.sec_no, line_no=int(s.scalar(select(func.coalesce(func.max(DbBookItem.line_no), 0))
                                                                              .where(DbBookItem.book_seq == b.book_seq, DbBookItem.sec_no == sec.sec_no)) or 0) + 1,
                    title=title[:200], src_kind=_sy.code("6513", "사람", session=s), src_table=src_tbl, src_no=(src_no or None), collect_key=f"MAN:{n}",
                    plan_seq=plan_seq, attach_group_seq=group, file_cnt=len(attach_list(group, session=s)), sec_grade=grp.sec_grade,
                    item_status=_sy.code("6521", "사용", session=s), add_kind="사람", added_by=uid(s, by if by is not None else user_seq_of(who)), added_at=now)
    s.add(it)
    s.flush()
    if sec.na_by is not None and not sec.na_auto:  # 사람이 정한 해당없음은 수록이 생기면 풀린다
        sec.na_by, sec.na_at, sec.na_reason, sec.na_auto = None, None, None, False
    b.sec_grade = _sy.grade_max(b.sec_grade, grp.sec_grade, session=s) or b.sec_grade
    recompute_section(s, b, sec, sc)
    hist(s, b, "항목추가", f"{sec.sec_no} {title}", sec_no=sec.sec_no, by=by if by is not None else user_seq_of(who))
    return it


def item_exclude(book: int | str | DbBook, bitem_seq: int, reason: str, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBookItem:
    """[항목 제외]: 수록 항목을 `제외`로 둔다(지우지 않는다). 사람이 뺀 자동 항목은 다시 모아도 `제외`로 남는다(6.5절). 사유 필수.
    키로 찾은 항목이 이 데이터북의 것인지 대조한다(아니면 404)."""
    s = _s(session)
    need_func(who, ASSEMBLE_FUNC, s, "수록 항목을 제외할")
    b = get_book(s, book)
    need_open(s, b, "수록 항목을 제외할")
    it = item_of_book(s, b.book_seq, bitem_seq)
    if not (reason or "").strip():
        raise Invalid("제외 사유를 넣으십시오.")
    out_cd = _sy.code("6521", "제외", session=s)
    if it.item_status == out_cd:
        raise Conflict("이미 제외한 항목입니다.")
    if (it.collect_key or "").startswith("SYS:") or _sy.code_name(it.src_kind, session=s) in GENERATED_KINDS:
        raise Conflict("이 문서가 발행 때 스스로 만드는 항목(표지·목차·자재 목록 등 시스템생성)은 제외할 수 없습니다. 필수 목차는 사람 판단으로 풀 수 없습니다(4.4절).")
    it.item_status, it.excluded_by, it.excluded_at, it.exclude_reason = out_cd, uid(s, by if by is not None else user_seq_of(who)), clock.now(), reason.strip()[:200]
    s.flush()
    sec = sec_of(s, b.book_seq, it.sec_no)
    if sec is not None:
        recompute_section(s, b, sec)
    hist(s, b, "항목제외", f"{it.sec_no} {it.title}: {reason.strip()}", sec_no=it.sec_no, by=by if by is not None else user_seq_of(who))
    return it


def sec_na(book: int | str | DbBook, sec_no: str, reason: str, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBookSec:
    """[해당없음](4.4절): 요구가 `해당시필수`·`선택`인 목차만, 사유★. 필수는 사람이 해당없음으로 둘 수 없다(템플릿을 개정한다). `사용` 항목이 있으면 안 된다."""
    s = _s(session)
    need_func(who, ASSEMBLE_FUNC, s, "해당없음을 정할")
    b = get_book(s, book)
    need_open(s, b, "해당없음을 정할")
    sec = sec_of(s, b.book_seq, (sec_no or "").strip())
    if sec is None:
        raise Invalid("목차 순번이 없습니다.")
    if _sy.code_name(sec.req_kind, session=s) == "필수":
        raise Conflict("필수 목차 항목은 해당없음으로 둘 수 없습니다. 템플릿을 개정하십시오.")
    if not (reason or "").strip():
        raise Invalid("해당없음 사유를 넣으십시오.")
    if used_items(s, b.book_seq, sec.sec_no):
        raise Conflict("수록 항목이 있는 목차는 해당없음으로 둘 수 없습니다. 항목을 제외한 뒤에 하십시오.")
    sec.na_by, sec.na_at, sec.na_reason, sec.na_auto = uid(s, by if by is not None else user_seq_of(who)), clock.now(), reason.strip()[:200], False
    sec.fill_status = _sy.code("6512", "해당없음", session=s)
    s.flush()
    hist(s, b, "해당없음판단", f"{sec.sec_no} {sec.sec_name}: {reason.strip()}", sec_no=sec.sec_no, by=by if by is not None else user_seq_of(who))
    return sec


def book_void(book: int | str | DbBook, reason: str, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBook:
    """[무효](4.3절): 잘못 만든 데이터북. **발행 이력이 없을 때만**, 사유★. 무효 뒤에는 열람만 된다."""
    s = _s(session)
    need_func(who, ISSUE_FUNC, s, "데이터북을 무효로 둘")
    b = get_book(s, book)
    if state(s, b) not in OPEN_STATES:
        raise Conflict(f"상태가 '{state(s, b)}'인 데이터북은 무효로 둘 수 없습니다.")
    if s.scalar(select(func.count()).select_from(DbIssue).where(DbIssue.book_seq == b.book_seq)):
        raise Conflict("발행한 적이 있는 데이터북은 무효로 둘 수 없습니다.")
    if not (reason or "").strip():
        raise Invalid("무효 사유를 넣으십시오.")
    b.status, b.void_reason = _sy.code("6510", "무효", session=s), reason.strip()[:200]
    s.flush()
    hist(s, b, "무효", reason.strip(), by=by if by is not None else user_seq_of(who))
    return b
