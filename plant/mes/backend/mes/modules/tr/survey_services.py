"""추적조사(`tr_case`·`tr_case_item`) — MES 06 7.7절, 4.5절 상태.

자재 결함 통보·용접사 자격 취소 같은 계기로 정추적의 영향 범위를 **저장 때의 사본**으로 남기고(결과 고정), 행마다 조치와 판단 근거를 적는 조사 기록이다.
색인이 바뀌어도 조사의 대상 목록은 바뀌지 않고, [다시 계산]은 없던 행만 더한다.

- 이 파일은 조치 상태만 바꾼다. 기능 권한(`TR.CASE`·`TR.CASE.CLOSE`)·화면 권한·공장 쓰기 권한은 화면(`screens/s06_04.py`)이 건다(8.2절).
- 거절은 공용 `plant_common.errors`의 예외다(`Invalid` 422, `Conflict` 409, `NotFound` 404). 커밋하지 않는다.
- 상태(4.5절): `조사중`(영향 범위 저장, 미정 행이 남음) → `조치중`(모든 행의 조치가 정해짐) → `종결`(품질책임자, 결론★). `미정`으로 되돌리면 `조사중`으로 돌아간다.
  [종결]은 영향 범위를 저장했고 `미정` 행이 없을 때만 된다(정함: 조치가 정해지지 않은 조사를 닫지 못하게). 부적합발행 행의 부적합이 미결이어도 종결할 수 있다(7.7절 "상태").
- 조치 규칙(7.7절 "조치"): `미정`이 아니면 판단 근거★. `부적합발행`은 실제 부적합번호(`nc_ncr.ncr_no`)가, `재검사`는 실제 검사요청번호(`qi_req.req_no`)가 `follow_no`로 있어야 한다
  (05 창이 돌려준 번호를 사람이 옮긴다). `격리`는 03 화면에서 보류한 뒤 사람이 확인한다 — 이 파일은 03 테이블에 쓰지 않는다.
- 데이터북(7.7절): 조사 행의 호기에 `발행`된 데이터북이 있으면 저장·다시 계산 때 그 데이터북의 `changed_after_issue`를 켜고 `change_note`에 조사번호를 적는다
  (7.13절. `book` 폴더에 그것만 쓰는 처리가 없어 `db_book`의 두 칸을 직접 고친다 — 보고에 적었다).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Invalid, NotFound

from ..nc.models import NcNcr
from ..qi.models import QiReq
from ..sy.services import code, code_name, grade_max, next_no
from ..wo.models import WoPlan, WoWorkorder
from .models import TrCase, TrCaseItem
from .services import FORWARD_KINDS, TrReject, _s, trace_forward

SAVED_KINDS = ("이음", "피스", "식별표", "생산Lot", "호기")  # 7.7절·5.4절 규칙 ①: 작업지시·간선은 저장하지 않는다
NEED_FOLLOW = {"부적합발행": "부적합번호", "재검사": "검사요청번호"}


def _kind_cd(s: Session, name_or_cd: str | None) -> str:
    if not name_or_cd:
        raise Invalid("시작 구분을 고르십시오.")
    v = str(name_or_cd)
    name = code_name(v, session=s) if (len(v) == 7 and v.isdigit()) else v
    if name not in FORWARD_KINDS:
        raise Invalid(f"추적조사의 시작 구분이 아닙니다: {name}")
    return code("6501", name, session=s)


def _row(c: TrCase, s: Session) -> dict:
    d = {k.key: getattr(c, k.key) for k in c.__mapper__.column_attrs}
    d.update(trigger_name=code_name(c.trigger, session=s), status_name=code_name(c.status, session=s), start_kind_name=code_name(c.start_kind, session=s),
             sec_grade_name=code_name(c.sec_grade, session=s))
    return d


# ================================================================ 만들기·고치기

def case_create(data: dict, *, session: Session | None = None) -> TrCase:
    """조사를 만든다(7.7절 "만들기"). `data`: `plant_seq`★, `trigger`★(6507 이름·코드), `recv_date`★, `notice_text`★, `start_kind`★(6501 이름·코드), `start_key`★,
    `owner_worker_seq`★, 선택 `notifier_cust_cd`·`notifier_text`·`notice_attach_group_seq`·`from_date`·`to_date`. 번호는 `next_no('TR_CASE', 접수일)`."""
    s = _s(session)
    miss = [lbl for k, lbl in (("plant_seq", "공장"), ("trigger", "계기"), ("recv_date", "접수일"), ("notice_text", "통보 내용"), ("start_key", "시작 값"),
                               ("owner_worker_seq", "담당자")) if data.get(k) in (None, "")]
    if miss:
        raise Invalid(f"{', '.join(miss)}을(를) 넣으십시오.")
    recv = _date(data["recv_date"])
    f, t = _date(data.get("from_date")), _date(data.get("to_date"))
    if f and t and f > t:
        raise Invalid("기록 기간의 시작이 끝보다 뒤입니다.")
    trig = data["trigger"]
    trig = trig if (len(str(trig)) == 7 and str(trig).isdigit()) else code("6507", str(trig), session=s)
    c = TrCase(case_no=next_no("TR_CASE", recv, session=s), plant_seq=int(data["plant_seq"]), trigger=trig, recv_date=recv,
               notifier_cust_cd=data.get("notifier_cust_cd") or None, notifier_text=(data.get("notifier_text") or None),
               notice_text=str(data["notice_text"]).strip()[:1000], notice_attach_group_seq=data.get("notice_attach_group_seq") or None,
               start_kind=_kind_cd(s, data.get("start_kind")), start_key=str(data["start_key"]).strip()[:60], from_date=f, to_date=t,
               owner_worker_seq=int(data["owner_worker_seq"]), status=code("6508", "조사중", session=s), sec_grade=code("1511", "사내", session=s))
    if not c.notice_text:
        raise Invalid("통보 내용을 넣으십시오.")
    s.add(c)
    s.flush()
    _claim_notice(c, s)
    return c


def _claim_notice(c: TrCase, s: Session) -> None:
    """통보 문서 묶음은 클라이언트가 보낸 키다: 이 조사(`tr_case`)의 묶음이고 다른 문서에 붙지 않았는지 확인하고 원천 키를 채운다(남의 묶음을 못 붙인다)."""
    if c.notice_attach_group_seq:
        from plant_common import attach as attachmod

        attachmod.claim(c.notice_attach_group_seq, "tr_case", c.case_seq, session=s)


def case_update(case_seq: int, data: dict, *, session: Session | None = None) -> TrCase:
    """머리를 고친다. 종결된 조사는 [재개] 뒤에만. 영향 범위를 저장한 뒤에는 시작·기간을 바꾸지 못한다(대상 목록이 그 시작의 결과라서)."""
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) == "종결":
        raise Conflict("종결된 조사는 고칠 수 없습니다. [재개]를 먼저 하십시오.")
    for k in ("trigger", "recv_date", "notice_text", "owner_worker_seq", "notifier_cust_cd", "notifier_text", "notice_attach_group_seq", "start_kind",
              "start_key", "from_date", "to_date"):
        if k not in data:
            continue
        v = data[k]
        if k in ("start_kind", "start_key", "from_date", "to_date") and c.saved_at is not None:
            cur = getattr(c, k)
            nv = _kind_cd(s, v) if k == "start_kind" else (_date(v) if k.endswith("date") else (str(v).strip() if v is not None else None))
            if nv != cur:
                raise Conflict("영향 범위를 저장한 조사는 시작 구분·값·기간을 바꿀 수 없습니다. 새 조사를 만드십시오.")
            continue
        if k == "trigger" and v and not (len(str(v)) == 7 and str(v).isdigit()):
            v = code("6507", str(v), session=s)
        elif k == "start_kind":
            v = _kind_cd(s, v)
        elif k in ("recv_date", "from_date", "to_date"):
            v = _date(v)
        elif k == "notice_text":
            v = (str(v or "").strip())[:1000]
            if not v:
                raise Invalid("통보 내용을 넣으십시오.")
        elif k == "start_key":
            v = str(v or "").strip()[:60]
            if not v:
                raise Invalid("시작 값을 넣으십시오.")
        elif k == "owner_worker_seq":
            if not v:
                raise Invalid("담당자를 넣으십시오.")
            v = int(v)
        setattr(c, k, v or None if k in ("notifier_cust_cd", "notifier_text", "notice_attach_group_seq") else v)
    if c.from_date and c.to_date and c.from_date > c.to_date:
        raise Invalid("기록 기간의 시작이 끝보다 뒤입니다.")
    if "notice_attach_group_seq" in data:
        _claim_notice(c, s)
    s.flush()
    return c


def _date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None


def case_get(case_seq: int | str, *, session: Session | None = None) -> TrCase:
    s = _s(session)
    c = s.get(TrCase, case_seq) if isinstance(case_seq, int) else s.scalars(select(TrCase).where(TrCase.case_no == case_seq)).first()
    if c is None:
        raise NotFound("없는 추적조사입니다.")
    return c


def items_of(case_seq: int, *, session: Session | None = None) -> list[TrCaseItem]:
    return list(_s(session).scalars(select(TrCaseItem).where(TrCaseItem.case_seq == case_seq).order_by(TrCaseItem.line_no)))


def case_info(case_seq: int, *, session: Session | None = None) -> dict:
    """머리 + 행 요약(`items`·`undecided`)."""
    s = _s(session)
    c = case_get(case_seq, session=s)
    its = items_of(c.case_seq, session=s)
    und = code("6509", "미정", session=s)
    return {**_row(c, s), "item_count": len(its), "undecided": sum(1 for i in its if i.action == und)}


# ================================================================ 영향 범위 (저장·다시 계산)

def _trace(c: TrCase, s: Session) -> dict:
    start = {"kind": code_name(c.start_kind, session=s), "key": c.start_key}
    try:
        return trace_forward(start, {"plant_seq": c.plant_seq, "from": c.from_date, "to": c.to_date, "include_remain": False}, session=s)
    except TrReject as e:
        raise Invalid(e.message or e.code) from e


def _candidates(res: dict) -> list[dict]:
    """저장할 행: 이음·피스·식별표·생산 Lot·호기(작업지시·간선·값 마디는 저장하지 않는다). 깊이·번호 순."""
    rows = [n for n in res["nodes"] if n["kind"] in SAVED_KINDS]
    order = {k: i for i, k in enumerate(SAVED_KINDS)}
    return sorted(rows, key=lambda r: (order[r["kind"]], r["key"]))


def _add_items(c: TrCase, rows: list[dict], res: dict, s: Session, *, recalc: bool) -> int:
    have = {(i.node_kind, i.node_key) for i in items_of(c.case_seq, session=s)}
    line = int(s.scalar(select(func.max(TrCaseItem.line_no)).where(TrCaseItem.case_seq == c.case_seq)) or 0)
    books: dict[str, dict | None] = {u["unit_no"]: u["book"] for u in res["units"]}
    undecided = code("6509", "미정", session=s)
    added = 0
    for r in rows:
        k = (r["kind_cd"], r["key"])
        if k in have:
            continue
        line += 1
        b = books.get(r["unit_no"]) if r["unit_no"] else None
        s.add(TrCaseItem(case_seq=c.case_seq, line_no=line, node_kind=r["kind_cd"], node_key=r["key"], ref_table=r["ref_table"], ref_seq=r["ref_seq"],
                         item_seq=r["item_seq"], pjt_no=r["pjt_no"], unit_no=r["unit_no"], state_text=r["state"],
                         book_no=b["book_no"] if b else None, book_status=b["status"] if b else None, book_rev=b["cur_rev"] if b else None,
                         action=undecided, added_by_recalc=recalc))
        added += 1
    s.flush()
    return added


def _flag_books(c: TrCase, s: Session) -> int:
    """조사 행의 호기에 발행된 데이터북이 있으면 발행 뒤 변경으로 표시한다(7.7절 "데이터북").

    표시·이력(`원본변경감지`)·알림(`DB-ISSUED-CHANGED`)은 06 데이터북의 처리 `book_flag_changed`가 한다(7.13절의 감시와 같은 규칙).
    돌려주는 값은 이번에 새로 켜졌거나 새 사유가 더해진 데이터북 수.
    """
    from ..book.services import book_flag_changed

    units = sorted({i.unit_no for i in items_of(c.case_seq, session=s) if i.unit_no})
    new: set[int] = set()
    for u in units:
        r = book_flag_changed(u, f"추적조사 {c.case_no}", source="추적조사", plant_seq=c.plant_seq, session=s)
        new.update(r["new"])
    s.flush()
    return len(new)


def _case_grade(c: TrCase, res: dict, s: Session) -> None:
    """조사 등급 = 대상 호기 등급 중 가장 높은 것(7.7절). 통보 문서 첨부는 그 등급 이상으로 올린다."""
    g = c.sec_grade
    for u in res["units"]:
        for p in s.scalars(select(WoPlan.sec_grade).where(WoPlan.plant_seq == c.plant_seq, WoPlan.unit_no == u["unit_no"])):
            g = grade_max(g, p, session=s) or g
    c.sec_grade = g
    if c.notice_attach_group_seq:
        from ..sy.attach_services import attach_raise_grade

        try:
            attach_raise_grade(c.notice_attach_group_seq, g, session=s)
        except Invalid:  # 이미 더 높은 등급
            pass


def save_scope(case_seq: int, *, session: Session | None = None) -> dict:
    """[영향 범위 저장]: `trace_forward(시작, 기간)`을 돌려 이음·피스·식별표·생산 Lot·호기 행을 저장한다. 조치는 `미정`, 색인 기준 시각을 `index_as_of`에 남긴다."""
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) == "종결":
        raise Conflict("종결된 조사입니다. [재개]를 먼저 하십시오.")
    if c.saved_at is not None:
        raise Conflict("영향 범위를 이미 저장했습니다. 늘어난 행은 [다시 계산]으로 더하십시오.")
    res = _trace(c, s)
    rows = _candidates(res)
    added = _add_items(c, rows, res, s, recalc=False)
    c.saved_at, c.index_as_of = clock.now(), res["as_of"]
    _case_grade(c, res, s)
    c.status = code("6508", "조사중", session=s)
    flagged = _flag_books(c, s)
    s.flush()
    return {"added": added, "as_of": res["as_of"], "warnings": res["warnings"], "books_flagged": flagged, "units": [u["unit_no"] for u in res["units"]]}


def recalc(case_seq: int, *, session: Session | None = None) -> dict:
    """[다시 계산]: 같은 시작으로 다시 돌려 **없던 행만** 더한다(`added_by_recalc`). 있던 행은 지우지 않는다. 늘어난 `미정` 행이 있으면 `조치중`은 `조사중`으로 돌아간다."""
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) == "종결":
        raise Conflict("종결된 조사입니다. [재개]를 먼저 하십시오.")
    if c.saved_at is None:
        raise Conflict("영향 범위를 먼저 저장하십시오.")
    res = _trace(c, s)
    added = _add_items(c, _candidates(res), res, s, recalc=True)
    c.index_as_of = res["as_of"]
    _case_grade(c, res, s)
    if added and code_name(c.status, session=s) == "조치중":
        c.status = code("6508", "조사중", session=s)
    flagged = _flag_books(c, s)
    s.flush()
    return {"added": added, "as_of": res["as_of"], "warnings": res["warnings"], "books_flagged": flagged}


# ================================================================ 조치·종결·재개

def _sync_status(c: TrCase, s: Session) -> None:
    """모든 행의 조치가 `미정`이 아니면 `조치중`, 하나라도 `미정`이면 `조사중`(종결은 건드리지 않는다)."""
    if code_name(c.status, session=s) == "종결":
        return
    its = items_of(c.case_seq, session=s)
    und = code("6509", "미정", session=s)
    done = bool(its) and all(i.action != und for i in its)
    c.status = code("6508", "조치중" if done else "조사중", session=s)


def _check_follow(s: Session, c: TrCase, it: TrCaseItem, name: str, follow: str) -> None:
    """후속 번호(부적합번호·검사요청번호)가 실제로 있고, 이 조사의 공장 것이며, 행의 호기와 이어지는지(호기가 서로 적혀 있으면 같은지) 본다(5.4절 규칙 ②, 7.7절 조치)."""
    if name == "부적합발행":
        n = s.scalars(select(NcNcr).where(NcNcr.ncr_no == follow)).first()
        plant, unit = (n.plant_seq, n.unit_no) if n is not None else (None, None)
    else:
        r = s.scalars(select(QiReq).where(QiReq.req_no == follow)).first()
        w = s.get(WoWorkorder, r.wo_seq) if r is not None else None
        plant, unit = (r.plant_seq, w.unit_no if w is not None else None) if r is not None else (None, None)
        n = r
    if n is None:
        raise Invalid(f"{it.node_key}: {NEED_FOLLOW[name]} {follow}이(가) 없습니다.")
    if plant != c.plant_seq:
        raise Invalid(f"{it.node_key}: {NEED_FOLLOW[name]} {follow}은(는) 이 조사의 공장 것이 아닙니다.")
    if it.unit_no and unit and unit != it.unit_no:
        raise Invalid(f"{it.node_key}: {NEED_FOLLOW[name]} {follow}은(는) 이 행의 호기({it.unit_no})가 아니라 {unit}의 것입니다.")


def set_action(case_seq: int, line_no: int, action: str, reason: str | None = None, follow_no: str | None = None, *, worker_seq: int | None,
               session: Session | None = None) -> TrCaseItem:
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) == "종결":
        raise Conflict("종결된 조사입니다. [재개]를 먼저 하십시오.")
    it = s.get(TrCaseItem, (case_seq, line_no))
    if it is None:
        raise NotFound("없는 행입니다.")
    name = action if not (len(str(action)) == 7 and str(action).isdigit()) else code_name(action, session=s)
    cd = code("6509", name, session=s)
    reason = (reason or "").strip() or None
    follow = (follow_no or "").strip() or None
    if name != "미정":
        if not reason:
            raise Invalid(f"{it.node_key}: 조치({name})의 판단 근거를 적으십시오.")
        if name in NEED_FOLLOW:
            if not follow:
                raise Invalid(f"{it.node_key}: {name}은(는) {NEED_FOLLOW[name]}가 있어야 저장됩니다. 05 창에서 만든 번호를 넣으십시오.")
            _check_follow(s, c, it, name, follow)
    it.action, it.reason, it.follow_no = cd, reason, (follow if name in NEED_FOLLOW else None)
    if name == "미정":
        it.acted_by = it.acted_at = None
    else:
        it.acted_by, it.acted_at = worker_seq, clock.now()
    s.flush()
    _sync_status(c, s)
    s.flush()
    return it


def set_actions(case_seq: int, lines: list[int], action: str, reason: str | None, follow_no: str | None, *, worker_seq: int | None,
                session: Session | None = None) -> int:
    """[조치 일괄]: 고른 행에 같은 조치. 한 행이라도 규칙을 어기면 아무것도 바꾸지 않는다(호출 쪽 트랜잭션이 되돌린다)."""
    if not lines:
        raise Invalid("행을 먼저 고르십시오.")
    for ln in lines:
        set_action(case_seq, int(ln), action, reason, follow_no, worker_seq=worker_seq, session=session)
    return len(lines)


def close(case_seq: int, conclusion: str | None, *, user_seq: int | None, session: Session | None = None) -> TrCase:
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) == "종결":
        raise Conflict("이미 종결된 조사입니다.")
    if not (conclusion or "").strip():
        raise Invalid("결론을 적으십시오.")
    if c.saved_at is None:
        raise Conflict("영향 범위를 먼저 저장하십시오.")
    und = code("6509", "미정", session=s)
    left = sum(1 for i in items_of(c.case_seq, session=s) if i.action == und)
    if left:
        raise Conflict(f"조치가 미정인 행이 {left}개 남았습니다.")
    c.conclusion, c.closed_by, c.closed_at = conclusion.strip()[:1000], user_seq, clock.now()
    c.status = code("6508", "종결", session=s)
    s.flush()
    return c


def reopen(case_seq: int, reason: str | None, *, session: Session | None = None) -> TrCase:
    s = _s(session)
    c = case_get(case_seq, session=s)
    if code_name(c.status, session=s) != "종결":
        raise Conflict("종결된 조사만 재개할 수 있습니다.")
    if not (reason or "").strip():
        raise Invalid("재개 사유를 적으십시오.")
    c.reopen_reason, c.closed_by, c.closed_at = reason.strip()[:200], None, None
    c.status = code("6508", "조사중", session=s)
    _sync_status(c, s)
    s.flush()
    return c


__all__ = ["case_create", "case_update", "case_get", "case_info", "items_of", "save_scope", "recalc", "set_action", "set_actions", "close", "reopen",
           "SAVED_KINDS", "NEED_FOLLOW"]
