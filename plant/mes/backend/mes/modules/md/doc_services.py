"""표준류(작업표준서·검사기준서)·도면의 개정과 열람 — MES 01 7.10절, 처리 이름·입력·출력은 9.5절.

03·05·06이 부르는 처리(`doc_for_pop`·`doc_open_url`·`doc_list`·`doc_rev_get`)는 `mes/core.py`가 다시 내보낸다.
개정 흐름 처리(`std_*`·`dwg_*`·`rev_*`)는 01-19·01-20 화면과 예약 작업 `MD.DOC.EFFECTIVE`가 쓴다.
P01-04 문서 뷰어가 쓰는 서버 처리(`doc_viewer_list`, `doc_page_image`)도 여기 있다. POP 라우터(`/api/v1/pop/docs…`)는
`@pop_api`가 생긴 뒤 POP 쪽이 이 처리를 불러 붙인다.

세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않음). 작업자 인자에는 작업자 키(int) 또는 `Principal`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any, NamedTuple
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import attach as attachmod
from plant_common import clock
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..sy import attach_services as att
from ..sy import doc_render
from ..sy.models import SyAttachFile, SyAttachGroup, SyDocViewLog
from ..sy.services import (
    Who, _s, can_view_doc, code, code_name, env_int, grade_level, grade_max, has_func, next_no, worker_seq_of,
)
from .models import MdDrawing, MdDrawingItem, MdDrawingRev, MdItem, MdProc, MdStdDoc, MdStdDocRev, MdStdDocScope, MdWorker

KIND_WI, KIND_IS, KIND_DWG = "작업표준서", "검사기준서", "도면"
STD_KINDS = (KIND_WI, KIND_IS)
ALL_KINDS = (KIND_WI, KIND_IS, KIND_DWG)
APPROVE_FUNC = {KIND_WI: "MD.DOC.APPROVE.WI", KIND_IS: "MD.DOC.APPROVE.IS", KIND_DWG: "MD.DWG.APPROVE"}
NUMBER_RULE = {KIND_WI: "MD_STD_WI", KIND_IS: "MD_STD_IS"}
REV_TABLE = {KIND_WI: "md_std_doc_rev", KIND_IS: "md_std_doc_rev", KIND_DWG: "md_drawing_rev"}
IN_PROGRESS = ("작성", "검토", "승인")  # 한 문서에 동시에 하나만 있는 "진행 중" 개정

# 새 개정이 유효가 되었을 때 부르는 곳. `SY-DOC-REV` 알림은 `_make_effective`가 `nt.doc_rev`를 직접 불러 보낸다(7.10절).
# 이 목록은 다른 모듈이 더 얹을 일이 생겼을 때의 자리다:
# `ON_REV_EFFECTIVE.append(lambda s, kind, doc, rev: ...)`. 같은 트랜잭션 안에서 불린다.
ON_REV_EFFECTIVE: list[Callable[[Session, str, Any, Any], None]] = []

# 반장 확인 토큰 검사(7.10절 "외부직원 발췌본"). POP 반장 확인(`/auth/foreman-confirm`)을 만드는 쪽이
# `(토큰, 개정 키, 작업자 키) -> 확인한 반장의 작업자 키 | None`을 주입한다. 없으면 발췌본은 열리지 않는다.
EXTRACT_TOKEN_VERIFIER: Callable[[str, int, int], int | None] | None = None


# ================================================================ 도우미


def kind_name(doc_kind: Any, s: Session | None = None) -> str:
    """문서종류(1509 이름 또는 코드) → 이름. 세 종류 밖이면 422."""
    s = _s(s)
    v = str(doc_kind or "")
    if len(v) == 7 and v.isdigit():
        v = code_name(v, session=s) or v
    if v not in ALL_KINDS:
        raise Invalid(f"문서종류는 {', '.join(ALL_KINDS)} 중 하나입니다: {doc_kind}")
    return v


def _st(name: str, s: Session) -> str:
    return code("1510", name, session=s)


def _st_name(c: Any, s: Session) -> str | None:
    return code_name(c, session=s)


def _rev_model(kind: str):
    return MdDrawingRev if kind == KIND_DWG else MdStdDocRev


def _rev_key(kind: str) -> str:
    return "dwg_rev_seq" if kind == KIND_DWG else "doc_rev_seq"


def get_rev(s: Session, kind: str, rev_seq: int):
    rev = s.get(_rev_model(kind), rev_seq)
    if rev is None:
        raise NotFound("없는 개정입니다.")
    if kind != KIND_DWG:
        doc = s.get(MdStdDoc, rev.doc_seq)
        if code_name(doc.doc_kind, session=s) != kind:
            raise NotFound("없는 개정입니다.")
    return rev


def get_doc(s: Session, kind: str, rev) -> Any:
    return s.get(MdDrawing, rev.dwg_seq) if kind == KIND_DWG else s.get(MdStdDoc, rev.doc_seq)


def _actor_user(who: Who, s: Session) -> int | None:
    return att._actor(who, s)[0]


def _body_files(s: Session, group_seq: int | None) -> list[SyAttachFile]:
    return attachmod.list_files(group_seq, session=s) if group_seq else []


def _scope_items(s: Session, kind: str, doc_seq: int) -> list[int]:
    if kind == KIND_DWG:
        return [r for r in s.scalars(select(MdDrawingItem.item_seq).where(MdDrawingItem.dwg_seq == doc_seq))]
    return [r for r in s.scalars(select(MdStdDocScope.item_seq).where(MdStdDocScope.doc_seq == doc_seq,
                                                                       MdStdDocScope.item_seq.is_not(None)))]


def min_grade(s: Session, kind: str, doc_seq: int) -> str | None:
    """등급 하한(7.10절). 표준류: 적용 범위 품목 등급 중 가장 높은 것(품목이 없으면 `사내`). 도면: 연결 품목 중 가장 높은 것(없으면 하한 없음)."""
    top: str | None = None
    for item_seq in _scope_items(s, kind, doc_seq):
        it = s.get(MdItem, item_seq)
        if it is not None:
            top = grade_max(top, it.sec_grade, session=s)
    if top is None and kind != KIND_DWG:
        top = code("1511", "사내", session=s)
    return top


def check_rev_grade(s: Session, kind: str, doc_seq: int, rev, *, grade_reason: str | None = None) -> None:
    """등급·출처·발췌본 등급 규칙(7.10절 "등급 하한", 5.19절)."""
    lo = min_grade(s, kind, doc_seq)
    if lo is not None and grade_level(rev.sec_grade, session=s) < grade_level(lo, session=s):
        raise Invalid(f"등급은 적용 범위 품목의 가장 높은 등급({code_name(lo, session=s)}) 이상이어야 합니다.")
    if code_name(rev.data_origin, session=s) == "라이선서 제공" and \
            grade_level(rev.sec_grade, session=s) < grade_level(code("1511", "통제기술", session=s), session=s):
        if not (grade_reason or "").strip():
            raise Invalid("출처가 라이선서 제공이면 등급은 통제기술입니다. 낮추려면 사유를 넣으십시오.")
        log_change(REV_TABLE[kind], getattr(rev, _rev_key(kind)), "등급낮춤",
                   {"sec_grade": [None, code_name(rev.sec_grade, session=s)], "reason": grade_reason.strip()},
                   session=s)
    ext = getattr(rev, "extract_grade", None)
    if ext:
        if kind != KIND_WI:
            raise Invalid("발췌본은 작업표준서만 둘 수 있습니다.")
        if grade_level(ext, session=s) > grade_level(rev.sec_grade, session=s):
            raise Invalid("발췌본 등급은 본문 등급 이하여야 합니다.")


# ================================================================ 문서 만들기·개정 (7.10절)


def std_doc_create(doc_kind: str, title: str, main_proc_seq: int, *, owner_dept_cd: str | None = None,
                   ref_doc_text: str | None = None, remark: str | None = None,
                   session: Session | None = None) -> MdStdDoc:
    """표준류 머리. 문서번호는 채번(`MD_STD_WI`·`MD_STD_IS`, `(P)` = 주 공정의 공정코드)."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    if kind not in STD_KINDS:
        raise Invalid("표준류는 작업표준서·검사기준서입니다.")
    if not (title or "").strip():
        raise Invalid("제목이 필요합니다.")
    proc = s.get(MdProc, main_proc_seq)
    if proc is None:
        raise Invalid("주 공정이 없습니다.")
    no = next_no(NUMBER_RULE[kind], clock.today(), proc.proc_cd, session=s)
    doc = MdStdDoc(doc_kind=code("1509", kind, session=s), doc_no=no, title=title.strip(), main_proc_seq=main_proc_seq,
                   owner_dept_cd=owner_dept_cd or None, ref_doc_text=ref_doc_text or None, remark=remark or None,
                   use_yn=True)
    s.add(doc)
    s.flush()
    return doc


def dwg_create(drawing_no: str, title: str, *, erp_pjt_no: str | None = None, remark: str | None = None,
               session: Session | None = None) -> MdDrawing:
    s = _s(session)
    if not (drawing_no or "").strip() or not (title or "").strip():
        raise Invalid("도면번호와 제목이 필요합니다.")
    if s.scalars(select(MdDrawing).where(MdDrawing.drawing_no == drawing_no.strip())).first() is not None:
        raise Conflict(f"이미 있는 도면번호입니다: {drawing_no}")
    d = MdDrawing(drawing_no=drawing_no.strip(), title=title.strip(), erp_pjt_no=erp_pjt_no or None,
                  remark=remark or None, use_yn=True)
    s.add(d)
    s.flush()
    return d


def _in_progress(s: Session, kind: str, doc_seq: int) -> Any | None:
    model = _rev_model(kind)
    fk = model.dwg_seq if kind == KIND_DWG else model.doc_seq
    st = [_st(n, s) for n in IN_PROGRESS]
    return s.scalars(select(model).where(fk == doc_seq, model.status.in_(st))).first()


def rev_create(doc_kind: str, doc_seq: int, *, change_summary: str = "", effective_from: date | None = None,
               sec_grade: Any = None, data_origin: Any = None, extract_grade: Any = None, rev_no: str | None = None,
               attach_group_seq: int | None = None, grade_reason: str | None = None,
               session: Session | None = None):
    """새 개정(`작성`). 표준류의 Rev는 0부터 하나씩 자동이고, 도면의 Rev는 설계가 정한 값을 넣는다(`rev_no` 필수).
    진행 중(작성·검토·승인) 개정이 있으면 새로 만들지 못한다. 등급·출처의 기본값은 앞 개정의 값이다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    doc = s.get(MdDrawing if kind == KIND_DWG else MdStdDoc, doc_seq)
    if doc is None:
        raise NotFound("없는 문서입니다.")
    if _in_progress(s, kind, doc_seq) is not None:
        raise Conflict("진행 중인 개정이 있습니다. 끝낸 뒤 새 개정을 만드십시오.")
    model = _rev_model(kind)
    fk = model.dwg_seq if kind == KIND_DWG else model.doc_seq
    prev = s.scalars(select(model).where(fk == doc_seq).order_by(getattr(model, _rev_key(kind)).desc()).limit(1)).first()
    if kind == KIND_DWG:
        rev_no = (rev_no or "").strip()
        if not rev_no:
            raise Invalid("도면의 Rev는 설계가 정한 값을 넣어야 합니다.")
        if s.scalars(select(model).where(model.dwg_seq == doc_seq, model.rev_no == rev_no)).first() is not None:
            raise Conflict(f"이미 있는 Rev입니다: {rev_no}")
    else:
        nums = [int(r) for r in s.scalars(select(model.rev_no).where(model.doc_seq == doc_seq)) if str(r).isdigit()]
        rev_no = str(max(nums) + 1 if nums else 0)
    explicit = att._grade_code(sec_grade, s)
    origin = att._origin_code(data_origin, s) or (prev.data_origin if prev else None) or code("1512", "자사", session=s)
    grade = explicit or (prev.sec_grade if prev else None)
    if explicit is None:  # 기본값: 앞 개정 등급, 하한(적용 범위 품목) 이상, 출처 라이선서 제공이면 통제기술
        lo = min_grade(s, kind, doc_seq)
        grade = grade_max(grade, lo, session=s) if lo else grade
        if code_name(origin, session=s) == "라이선서 제공":
            grade = grade_max(grade, code("1511", "통제기술", session=s), session=s)
    if grade is None:
        grade = code("1511", "사내", session=s)
    user = ctxmod.current().user_seq or 0
    common: dict[str, Any] = dict(rev_no=rev_no, status=_st("작성", s), change_summary=change_summary or "",
                                  effective_from=effective_from or clock.today(), sec_grade=grade, data_origin=origin)
    if kind == KIND_DWG:
        rev = MdDrawingRev(dwg_seq=doc_seq, sheet_count=1, registered_by=user, attach_group_seq=0, **common)
    else:
        rev = MdStdDocRev(doc_seq=doc_seq, drafted_by=user, attach_group_seq=0, **common)
        if extract_grade:
            rev.extract_grade = att._grade_code(extract_grade, s)
    s.add(rev)
    s.flush()
    seq = getattr(rev, _rev_key(kind))
    if attach_group_seq:
        g = s.get(SyAttachGroup, attach_group_seq)
        if g is None or g.src_table not in (None, REV_TABLE[kind]) or g.src_seq not in (None, seq):
            raise Invalid("이 개정에 붙일 수 없는 첨부 묶음입니다.")
        g.src_table, g.src_seq = REV_TABLE[kind], seq
        if g.owner_doc is None:
            g.owner_doc = "01"
        rev.attach_group_seq = attach_group_seq
        att.attach_raise_grade(attach_group_seq, rev.sec_grade, session=s) if g.sec_grade and \
            grade_level(g.sec_grade, session=s) < grade_level(rev.sec_grade, session=s) else None
        if g.sec_grade is None:
            g.sec_grade = rev.sec_grade
    else:
        rev.attach_group_seq = att.attach_new_group("01", REV_TABLE[kind], seq, rev.sec_grade, rev.data_origin,
                                                    session=s)
    check_rev_grade(s, kind, doc_seq, rev, grade_reason=grade_reason)
    s.flush()
    return rev


def _require_status(s: Session, rev, expected: str, action: str) -> None:
    cur = _st_name(rev.status, s)
    if cur != expected:
        raise Conflict(f"'{expected}' 상태의 개정만 {action}할 수 있습니다(지금 {cur}).")


def rev_submit(doc_kind: str, rev_seq: int, *, session: Session | None = None):
    """[검토 요청]: `작성` → `검토`(표준류만). 바뀐 점·시행일·본문 파일이 있어야 한다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    if kind == KIND_DWG:
        raise Invalid("도면은 검토 단계가 없습니다. 바로 승인합니다.")
    rev = get_rev(s, kind, rev_seq)
    _require_status(s, rev, "작성", "검토 요청")
    if not (rev.change_summary or "").strip():
        raise Invalid("바꾼 점을 적어야 검토를 요청할 수 있습니다.")
    if not _body_files(s, rev.attach_group_seq):
        raise Invalid("본문 파일을 올려야 검토를 요청할 수 있습니다.")
    check_rev_grade(s, kind, rev.doc_seq, rev)
    rev.status = _st("검토", s)
    s.flush()
    return rev


def rev_reject(doc_kind: str, rev_seq: int, who: Who, *, session: Session | None = None):
    """[반려]: `검토` → `작성`. 승인 권한이 있는 사람이 한다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    if kind == KIND_DWG:
        raise Invalid("도면은 반려 단계가 없습니다.")
    rev = get_rev(s, kind, rev_seq)
    if not has_func(who, APPROVE_FUNC[kind], session=s):
        raise Forbidden(f"반려 권한({APPROVE_FUNC[kind]})이 없습니다.")
    _require_status(s, rev, "검토", "반려")
    rev.status = _st("작성", s)
    rev.reviewed_by = rev.reviewed_at = None
    s.flush()
    return rev


def _make_effective(s: Session, kind: str, doc, rev, now: datetime) -> None:
    """새 개정을 `유효`로: 같은 트랜잭션에서 앞 유효 개정을 `폐지`하고 `current_rev_seq`를 옮긴다(7.10절 "유효 개정 하나")."""
    key = _rev_key(kind)
    seq = getattr(rev, key)
    if doc.current_rev_seq and doc.current_rev_seq != seq:
        prev = s.get(_rev_model(kind), doc.current_rev_seq)
        if prev is not None and _st_name(prev.status, s) == "유효":
            prev.status = _st("폐지", s)
            prev.obsoleted_at = now
    rev.status = _st("유효", s)
    doc.current_rev_seq = seq
    doc.use_yn = True
    s.flush()
    from ..nt.doc_rev import notify_doc_rev  # 지연 import(순환 방지). 새 개정 알림 `SY-DOC-REV`(7.10절)

    notify_doc_rev(s, kind, doc, rev)
    for hook in ON_REV_EFFECTIVE:
        hook(s, kind, doc, rev)


def rev_approve(doc_kind: str, rev_seq: int, who: Who, *, today: date | None = None, session: Session | None = None):
    """[승인]. 표준류는 `검토`, 도면은 `작성`에서만. 기능권한(작업표준서 `MD.DOC.APPROVE.WI`, 검사기준서
    `MD.DOC.APPROVE.IS`, 도면 `MD.DWG.APPROVE`)이 있고 작성자(도면은 등록자)와 다른 사람만 한다(네 눈).
    시행일 ≤ 오늘이면 바로 `유효`, 미래면 `승인`으로 두고 `doc_effective_due`(MD.DOC.EFFECTIVE)가 시행일에 유효로 바꾼다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    rev = get_rev(s, kind, rev_seq)
    if not has_func(who, APPROVE_FUNC[kind], session=s):
        raise Forbidden(f"승인 권한({APPROVE_FUNC[kind]})이 없습니다.")
    _require_status(s, rev, "작성" if kind == KIND_DWG else "검토", "승인")
    user = _actor_user(who, s)
    author = rev.registered_by if kind == KIND_DWG else rev.drafted_by
    if user is not None and user == author:
        raise Forbidden("작성자와 승인자는 달라야 합니다.")
    doc = get_doc(s, kind, rev)
    doc_seq = doc.dwg_seq if kind == KIND_DWG else doc.doc_seq
    if kind == KIND_DWG and not _body_files(s, rev.attach_group_seq):
        raise Invalid("도면 파일을 올려야 승인할 수 있습니다.")
    check_rev_grade(s, kind, doc_seq, rev)
    now = clock.now()
    rev.approved_by, rev.approved_at = user, now
    if kind != KIND_DWG:
        rev.reviewed_by, rev.reviewed_at = user, now  # 검토 단계의 확인은 승인자가 겸한다(01 12절)
    today = today or clock.today()
    if rev.effective_from <= today:
        _make_effective(s, kind, doc, rev, now)
    else:
        rev.status = _st("승인", s)
    s.flush()
    return rev


def doc_effective_due(today: date | None = None, *, session: Session | None = None) -> list[tuple[str, int]]:
    """`MD.DOC.EFFECTIVE`(매일 00:05): 시행일이 된 `승인` 개정을 `유효`로. [(문서종류, 개정 키)]를 돌려준다."""
    s = _s(session)
    today = today or clock.today()
    now = clock.now()
    out: list[tuple[str, int]] = []
    approved = _st("승인", s)
    for rev in s.scalars(select(MdStdDocRev).where(MdStdDocRev.status == approved, MdStdDocRev.effective_from <= today)
                         .order_by(MdStdDocRev.effective_from, MdStdDocRev.doc_rev_seq)):
        doc = s.get(MdStdDoc, rev.doc_seq)
        _make_effective(s, code_name(doc.doc_kind, session=s), doc, rev, now)
        out.append((code_name(doc.doc_kind, session=s), rev.doc_rev_seq))
    for rev in s.scalars(select(MdDrawingRev).where(MdDrawingRev.status == approved, MdDrawingRev.effective_from <= today)
                         .order_by(MdDrawingRev.effective_from, MdDrawingRev.dwg_rev_seq)):
        _make_effective(s, KIND_DWG, s.get(MdDrawing, rev.dwg_seq), rev, now)
        out.append((KIND_DWG, rev.dwg_rev_seq))
    s.flush()
    return out


def doc_obsolete(doc_kind: str, doc_seq: int, who: Who, *, session: Session | None = None) -> None:
    """[폐지]: 문서(도면) 전체를 폐지한다. 유효·승인·진행 중 개정이 모두 `폐지`가 되고 `current_rev_seq`가 비며 `use_yn`이 꺼진다.
    승인 권한이 있어야 한다. 유효 개정이 있는 문서는 삭제하지 않고 이 처리로 끝낸다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    if not has_func(who, APPROVE_FUNC[kind], session=s):
        raise Forbidden(f"폐지 권한({APPROVE_FUNC[kind]})이 없습니다.")
    doc = s.get(MdDrawing if kind == KIND_DWG else MdStdDoc, doc_seq)
    if doc is None:
        raise NotFound("없는 문서입니다.")
    model = _rev_model(kind)
    fk = model.dwg_seq if kind == KIND_DWG else model.doc_seq
    now, dead = clock.now(), _st("폐지", s)
    for rev in s.scalars(select(model).where(fk == doc_seq)):
        if rev.status != dead:
            rev.status, rev.obsoleted_at = dead, now
    doc.current_rev_seq = None
    doc.use_yn = False
    s.flush()


def doc_delete(doc_kind: str, doc_seq: int, *, session: Session | None = None) -> None:
    """삭제는 승인된 적이 없는 문서만(개정이 모두 작성·검토). 유효 개정이 있었던 문서는 [폐지]한다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    model = _rev_model(kind)
    fk = model.dwg_seq if kind == KIND_DWG else model.doc_seq
    doc = s.get(MdDrawing if kind == KIND_DWG else MdStdDoc, doc_seq)
    if doc is None:
        raise NotFound("없는 문서입니다.")
    revs = list(s.scalars(select(model).where(fk == doc_seq)))
    ok = {_st("작성", s), _st("검토", s)}
    if doc.current_rev_seq or any(r.status not in ok for r in revs):
        raise Conflict("승인된 적이 있는 문서는 삭제하지 않고 [폐지]합니다.")
    for r in revs:
        for f in att.attach_list(r.attach_group_seq, session=s):
            att.attach_delete(r.attach_group_seq, f["serl"], "개정 삭제", session=s)
        extra = getattr(r, "extract_attach_group_seq", None)
        for f in (att.attach_list(extra, session=s) if extra else []):
            att.attach_delete(extra, f["serl"], "개정 삭제", session=s)
        s.delete(r)
    if kind == KIND_DWG:
        for it in s.scalars(select(MdDrawingItem).where(MdDrawingItem.dwg_seq == doc_seq)):
            s.delete(it)
    else:
        for sc in s.scalars(select(MdStdDocScope).where(MdStdDocScope.doc_seq == doc_seq)):
            s.delete(sc)
    s.flush()
    s.delete(doc)
    s.flush()


def rev_set_extract(rev_seq: int, file_name: str, data: bytes, extract_grade: Any, *,
                    session: Session | None = None) -> int:
    """작업표준서의 발췌본 파일을 올린다(`작성` 개정만). 발췌본 묶음의 키를 돌려준다. 등급은 본문 등급 이하."""
    s = _s(session)
    rev = get_rev(s, KIND_WI, rev_seq)
    _require_status(s, rev, "작성", "발췌본을 바꿀")
    grade = att._grade_code(extract_grade, s)
    if grade is None or grade_level(grade, session=s) > grade_level(rev.sec_grade, session=s):
        raise Invalid("발췌본 등급은 본문 등급 이하여야 합니다.")
    res = att.attach_put(rev.extract_attach_group_seq, [(file_name, data)], grade, rev.data_origin, "01",
                         "md_std_doc_rev", rev_seq, session=s)
    rev.extract_attach_group_seq = res[0]
    rev.extract_grade = grade
    s.flush()
    return res[0]


def rev_extract_from_body(rev_seq: int, serl: int, extract_grade: Any, *, session: Session | None = None) -> int:
    """본문 묶음에 올린 파일 하나를 발췌본으로 옮긴다(01-19 [발췌본 지정]).

    공용 화면 틀의 첨부 탭은 머리의 `attach_group_seq`(본문) 하나만 올릴 수 있어서, 발췌본은 먼저 본문 묶음에 올린 뒤 이 처리로
    발췌본 묶음(등급 = 발췌본 등급)에 복사하고 본문 묶음에서는 삭제 표시한다."""
    s = _s(session)
    rev = get_rev(s, KIND_WI, rev_seq)
    _require_status(s, rev, "작성", "발췌본을 지정")
    f = s.get(SyAttachFile, (rev.attach_group_seq, serl))
    if f is None or f.is_deleted:
        raise NotFound("본문 묶음에 그 순번의 파일이 없습니다.")
    _, data = attachmod.read_file(rev.attach_group_seq, serl, session=s)
    gseq = rev_set_extract(rev_seq, f.file_name, data, extract_grade, session=s)
    att.attach_delete(rev.attach_group_seq, serl, "발췌본으로 옮김", session=s)
    return gseq


# ================================================================ 찾기와 읽기 (9.5절)


class _Pick(NamedTuple):
    kind: str
    doc: Any
    rev: Any


def _pick_row(s: Session, kind: str, doc, rev) -> dict:
    if kind == KIND_DWG:
        return {"rev_seq": rev.dwg_rev_seq, "doc_kind": kind, "doc_seq": doc.dwg_seq, "doc_no": doc.drawing_no,
                "rev_no": rev.rev_no, "title": doc.title, "sec_grade": rev.sec_grade, "has_extract": False,
                "effective_from": rev.effective_from, "attach_group_seq": rev.attach_group_seq,
                "extract_attach_group_seq": None, "extract_grade": None, "sheet_count": rev.sheet_count}
    has_ex = bool(rev.extract_attach_group_seq and rev.extract_grade and kind == KIND_WI
                  and _body_files(s, rev.extract_attach_group_seq))
    return {"rev_seq": rev.doc_rev_seq, "doc_kind": kind, "doc_seq": doc.doc_seq, "doc_no": doc.doc_no,
            "rev_no": rev.rev_no, "title": doc.title, "sec_grade": rev.sec_grade, "has_extract": has_ex,
            "effective_from": rev.effective_from, "attach_group_seq": rev.attach_group_seq,
            "extract_attach_group_seq": rev.extract_attach_group_seq, "extract_grade": rev.extract_grade,
            "sheet_count": None}


def _effective_rev(s: Session, kind: str, doc, today: date):
    if not doc.current_rev_seq or not doc.use_yn:
        return None
    rev = s.get(_rev_model(kind), doc.current_rev_seq)
    if rev is None or _st_name(rev.status, s) != "유효" or rev.effective_from > today:
        return None
    return rev


def doc_for_pop(item_seq: int | None, proc_seq: int | None, wc_seq: int | None, doc_kind: str,
                routing_seq: int | None = None, *, today: date | None = None, session: Session | None = None) -> list[dict]:
    """지금 쓸 문서 고르기(7.10절 "문서 찾기"). `[{rev_seq, doc_no, rev_no, title, sec_grade, has_extract, …}]`.

    표준류: 그 종류의 유효 문서 중 적용 범위의 공정이 같은 것이 후보다. 범위의 칸에 값이 있는데 다르면 뺀다. 점수는 품목 같음 4,
    공정흐름유형 같음 2, 워크센터 같음 1이고 가장 높은 점수의 문서를 모두 돌려준다(같은 점수 여럿이면 모두).
    부른 쪽이 값을 주지 않은 칸(None)은 모르는 값이라 빼지도 점수를 주지도 않는다.
    도면: `md_drawing_item`으로 품목의 유효 도면을 돌려준다(공정·워크센터는 보지 않는다).
    """
    s = _s(session)
    kind = kind_name(doc_kind, s)
    today = today or clock.today()
    out: list[dict] = []
    if kind == KIND_DWG:
        if item_seq is None:
            return []
        for dwg in s.scalars(select(MdDrawing).join(MdDrawingItem, MdDrawingItem.dwg_seq == MdDrawing.dwg_seq)
                             .where(MdDrawingItem.item_seq == item_seq).order_by(MdDrawing.drawing_no)):
            rev = _effective_rev(s, kind, dwg, today)
            if rev is not None:
                out.append(_pick_row(s, kind, dwg, rev))
        return out
    best, picks = -1, []
    for doc in s.scalars(select(MdStdDoc).where(MdStdDoc.doc_kind == code("1509", kind, session=s),
                                                MdStdDoc.use_yn == True).order_by(MdStdDoc.doc_no)):  # noqa: E712
        rev = _effective_rev(s, kind, doc, today)
        if rev is None:
            continue
        doc_best = -1
        for sc in s.scalars(select(MdStdDocScope).where(MdStdDocScope.doc_seq == doc.doc_seq)):
            if proc_seq is None or sc.proc_seq != proc_seq:
                continue
            score, ok = 0, True
            for have, want, pts in ((sc.item_seq, item_seq, 4), (sc.routing_seq, routing_seq, 2), (sc.wc_seq, wc_seq, 1)):
                if have is None or want is None:
                    continue
                if have == want:
                    score += pts
                else:
                    ok = False
                    break
            if ok:
                doc_best = max(doc_best, score)
        if doc_best < 0:
            continue
        if doc_best > best:
            best, picks = doc_best, []
        if doc_best == best:
            picks.append((doc, rev))
    return [_pick_row(s, kind, d, r) for d, r in picks]


def doc_open_url(doc_kind: str, rev_seq: int, ctx: Any = None, *, session: Session | None = None) -> str:
    """P01-04 문서 뷰어 주소. 맥락(작업지시번호·검사번호 등)은 열람 기록의 `맥락`이 된다."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    get_rev(s, kind, rev_seq)
    return f"/pop/#/P01-04?kind={quote(kind)}&rev={rev_seq}&ctx={quote(att._fmt_ctx(ctx) or '')}"


def doc_list(doc_kind: str, item_seq: int | None = None, proc_seq: int | None = None, at: date | datetime | None = None,
             *, session: Session | None = None) -> list[dict]:
    """그날 유효했던 개정 목록(06 데이터북). `at`을 주지 않으면 오늘. 유효였던 기간 = 시행일 ≤ 그날 < 폐지 일시의 날짜.
    `[{rev_seq, doc_kind, doc_no, rev_no, title, attach_group_seq, effective_from, sec_grade, status}]`."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    if isinstance(at, datetime):
        at = at.date()
    at = at or clock.today()
    live = [_st("유효", s), _st("폐지", s)]
    out: list[dict] = []

    def was_effective(rev) -> bool:
        return rev.effective_from <= at and (rev.obsoleted_at is None or rev.obsoleted_at.date() > at)

    if kind == KIND_DWG:
        q = select(MdDrawingRev, MdDrawing).join(MdDrawing, MdDrawing.dwg_seq == MdDrawingRev.dwg_seq) \
            .where(MdDrawingRev.status.in_(live)).order_by(MdDrawing.drawing_no, MdDrawingRev.dwg_rev_seq)
        for rev, dwg in s.execute(q):
            if not was_effective(rev):
                continue
            if item_seq is not None and s.get(MdDrawingItem, (dwg.dwg_seq, item_seq)) is None:
                continue
            out.append({**_pick_row(s, kind, dwg, rev), "status": _st_name(rev.status, s)})
        return out
    q = select(MdStdDocRev, MdStdDoc).join(MdStdDoc, MdStdDoc.doc_seq == MdStdDocRev.doc_seq) \
        .where(MdStdDoc.doc_kind == code("1509", kind, session=s), MdStdDocRev.status.in_(live)) \
        .order_by(MdStdDoc.doc_no, MdStdDocRev.doc_rev_seq)
    for rev, doc in s.execute(q):
        if not was_effective(rev):
            continue
        if proc_seq is not None or item_seq is not None:
            scopes = list(s.scalars(select(MdStdDocScope).where(MdStdDocScope.doc_seq == doc.doc_seq)))
            if not any((proc_seq is None or sc.proc_seq == proc_seq)
                       and (item_seq is None or sc.item_seq is None or sc.item_seq == item_seq) for sc in scopes):
                continue
        out.append({**_pick_row(s, kind, doc, rev), "status": _st_name(rev.status, s)})
    return out


def doc_rev_get(doc_kind: str, rev_seq: int, *, session: Session | None = None) -> dict:
    """개정 행(등급·첨부 묶음·시행일 …)을 dict로."""
    s = _s(session)
    kind = kind_name(doc_kind, s)
    rev = get_rev(s, kind, rev_seq)
    doc = get_doc(s, kind, rev)
    row = _pick_row(s, kind, doc, rev)
    row.update(status=_st_name(rev.status, s), data_origin=rev.data_origin, approved_by=rev.approved_by,
               approved_at=rev.approved_at, obsoleted_at=rev.obsoleted_at, title=doc.title)
    return row


# ================================================================ P01-04 문서 뷰어의 서버 처리 (5.38절, 7.10절)


def _main_file(s: Session, group_seq: int | None) -> SyAttachFile | None:
    for f in _body_files(s, group_seq):
        if doc_render.is_renderable(f.file_name) and not f.fetch_status == "대기":
            return f
    return None


def _file_pages(s: Session, f: SyAttachFile | None) -> int:
    if f is None:
        return 0
    if f.page_count is None:
        _, data = attachmod.read_file(f.attach_group_seq, f.serl, session=s)
        f.page_count = doc_render.page_count(data, f.file_name)
    return f.page_count or 0


def _log_denied_once(s: Session, who: Who, term_seq: int | None, kind: str, rev_seq: int, table: str, f: SyAttachFile | None,
                     grade: str, reason: str, ctx: Any, group_seq: int) -> None:
    """뷰어 목록은 거부 문서를 한 줄로 보이므로 목록을 만들 때 거부를 기록한다. 같은 사람·단말·문서의 거부는 10분에 한 번."""
    user_seq, wseq = att._actor(who, s)
    since = clock.now()
    recent = s.scalars(select(SyDocViewLog.view_seq).where(
        SyDocViewLog.doc_table == table, SyDocViewLog.doc_rev_seq == rev_seq, SyDocViewLog.worker_seq == wseq,
        SyDocViewLog.result == code("1513", "거부", session=s), SyDocViewLog.viewed_at >= since - timedelta(minutes=10),
        SyDocViewLog.term_seq == term_seq if term_seq is not None else SyDocViewLog.term_seq.is_(None)).limit(1)).first()
    if recent is not None:
        return
    att.write_view_log(s, who=who, channel=att.CH_POP, group_seq=f.attach_group_seq if f else group_seq,
                       serl=f.serl if f else 0, sec_grade=grade, result="거부", doc_kind=kind, doc_table=table,
                       doc_rev_seq=rev_seq, term_seq=term_seq, deny_reason=reason, ctx_ref=ctx)


def doc_viewer_list(item_seq: int | None, proc_seq: int | None, wc_seq: int | None, doc_kind: str | None, who: Who, *,
                    routing_seq: int | None = None, term_seq: int | None = None, ctx: Any = None,
                    channel: str = att.CH_POP, session: Session | None = None) -> list[dict]:
    """P01-04 문서 목록(`GET /api/v1/pop/docs`의 `docs`). 맥락에 맞는 문서마다 열람 판정(`can_view_doc`)을 붙인다.

    `doc_kind`가 비면 세 종류 모두. 원소: `{rev_seq, doc_kind, doc_no, title, rev, effective_date, sec_grade(이름),
    page_count, sheets?(도면), view_result: 허용·발췌본·거부, reason?, watermark?}`. 거부는 이때 기록한다(10분에 한 번).
    """
    s = _s(session)
    kinds = [kind_name(doc_kind, s)] if doc_kind else list(ALL_KINDS)
    out: list[dict] = []
    for kind in kinds:
        for p in doc_for_pop(item_seq, proc_seq, wc_seq, kind, routing_seq, session=s):
            dv = can_view_doc(who, p["sec_grade"], channel, kind, p["extract_grade"] if p["has_extract"] else None,
                              session=s)
            body = _main_file(s, p["attach_group_seq"])
            ex_file = _main_file(s, p["extract_attach_group_seq"]) if dv.result == "발췌본" else None
            pages = _file_pages(s, ex_file if dv.result == "발췌본" else body)
            row: dict[str, Any] = {
                "rev_seq": p["rev_seq"], "doc_kind": kind, "doc_no": p["doc_no"], "title": p["title"], "rev": p["rev_no"],
                "effective_date": p["effective_from"].isoformat(), "sec_grade": code_name(p["sec_grade"], session=s),
                "page_count": pages, "view_result": dv.result}
            if kind == KIND_DWG and pages > 1:
                row["sheets"] = [str(i) for i in range(1, pages + 1)]
            if dv.reason:
                row["reason"] = dv.reason
            if dv.watermark:
                row["watermark"] = att.watermark_text(who, channel, term_seq, session=s)
            if dv.result == "거부":
                _log_denied_once(s, who, term_seq, kind, p["rev_seq"], REV_TABLE[kind], body, p["sec_grade"],
                                 dv.reason or "열람 등급 초과", ctx, p["attach_group_seq"])
            out.append(row)
    return out


class DocPage(NamedTuple):
    png: bytes
    page_count: int
    result: str  # 허용 · 발췌본
    watermark: str | None


def doc_page_image(doc_kind: str, rev_seq: int, page: int, who: Who, *, sheet: str | None = None,
                   term_seq: int | None = None, ctx: Any = None, confirm_token: str | None = None,
                   channel: str = att.CH_POP, session: Session | None = None) -> DocPage:
    """P01-04의 쪽 이미지(`GET /api/v1/pop/docs/{rev_seq}/pages/{쪽}`). PNG, 워터마크를 덮음. 응답 쪽이 `Cache-Control: no-store`를 붙인다.

    판정은 `can_view_doc`: 허용이면 본문, 발췌본이면 `confirm_token`(반장 확인 토큰)을 `EXTRACT_TOKEN_VERIFIER`로 검사해
    맞아야 발췌본을 그린다(워터마크에 작업자와 반장 사번). 거부거나 토큰이 없으면 403(거부는 기록한다). 첫 쪽에서 열람 기록
    한 줄(`보기`·`발췌본보기`), 다른 쪽은 그 기록의 "본 쪽"을 갱신한다. `sheet`가 숫자면 도면의 시트(= 그 쪽)를 고른다.
    """
    s = _s(session)
    kind = kind_name(doc_kind, s)
    rev = get_rev(s, kind, rev_seq)
    doc = get_doc(s, kind, rev)
    row = _pick_row(s, kind, doc, rev)
    dv = can_view_doc(who, rev.sec_grade, channel, kind, row["extract_grade"] if row["has_extract"] else None, session=s)
    table = REV_TABLE[kind]
    wseq = worker_seq_of(who) or 0
    foreman: int | None = None
    if dv.result == "허용":
        f = _main_file(s, rev.attach_group_seq)
        group_for_log = rev.attach_group_seq
    elif dv.result == "발췌본":
        if EXTRACT_TOKEN_VERIFIER is not None and confirm_token:
            foreman = EXTRACT_TOKEN_VERIFIER(confirm_token, rev_seq, wseq)
        if foreman is None:
            att.write_view_log(s, who=who, channel=channel, group_seq=rev.attach_group_seq, serl=0,
                               sec_grade=rev.sec_grade, result="거부", doc_kind=kind, doc_table=table,
                               doc_rev_seq=rev_seq, term_seq=term_seq, deny_reason="반장 확인이 필요합니다.", ctx_ref=ctx)
            raise Forbidden("발췌본은 반장 확인 뒤에 볼 수 있습니다.")
        f = _main_file(s, rev.extract_attach_group_seq)
        group_for_log = rev.extract_attach_group_seq
    else:
        f = _main_file(s, rev.attach_group_seq)
        att.write_view_log(s, who=who, channel=channel, group_seq=rev.attach_group_seq, serl=f.serl if f else 0,
                           sec_grade=rev.sec_grade, result="거부", doc_kind=kind, doc_table=table, doc_rev_seq=rev_seq,
                           term_seq=term_seq, deny_reason=dv.reason or "열람 등급 초과", ctx_ref=ctx)
        raise Forbidden(dv.reason or "열람 등급 초과")
    if f is None:
        raise NotFound("볼 수 있는 파일이 없습니다.")
    wm = None
    if dv.watermark:
        extra = None
        if foreman is not None:
            fw = s.get(MdWorker, foreman)
            extra = f"확인 {fw.emp_no if fw else foreman}"
        wm = att.watermark_text(who, channel, term_seq, extra=extra, session=s)
    eff_page = page
    if sheet and str(sheet).isdigit():
        eff_page = int(sheet) + page - 1
    _, data = attachmod.read_file(f.attach_group_seq, f.serl, session=s)
    try:
        png, total = doc_render.render_page(data, f.file_name, eff_page, env_int("doc.render_dpi", 150, session=s), wm)
    except IndexError as e:
        raise NotFound(str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise Invalid(f"문서를 그리지 못했습니다: {e}") from None
    result_name = "발췌본보기" if dv.result == "발췌본" else "보기"
    if eff_page == 1 or not att.touch_pages_viewed(s, who=who, group_seq=f.attach_group_seq, serl=f.serl, page=eff_page,
                                                   result=result_name):
        att.write_view_log(s, who=who, channel=channel, group_seq=f.attach_group_seq, serl=f.serl,
                           sec_grade=(rev.extract_grade if dv.result == "발췌본" else rev.sec_grade), result=result_name,
                           doc_kind=kind, doc_table=table, doc_rev_seq=rev_seq, term_seq=term_seq, watermark=wm,
                           foreman_worker_seq=foreman, ctx_ref=ctx, pages_viewed=str(eff_page))
    return DocPage(png, total, dv.result, wm)
