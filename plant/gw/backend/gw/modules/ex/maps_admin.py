"""04-01 ERP연동문서매핑과 04-02 전표필드연동정의의 읽기·저장 처리 (그룹웨어 04 5.1·5.2절, 7.1절, 8.2절).

화면 파일(`screens/p04_01_map.py`·`p04_02_fields.py`)은 이 처리를 부르기만 한다. 권한은 화면 권한 위에 처리 안에서 한 번 더 본다(8.2절):
기능 권한 `EX.MAP.EDIT` + 결재관리자(`in_group(user, 'APPRADMIN')`, 2단계 인증 세션 포함). 저장은 커밋하지 않는다(화면 틀이 한다).
매핑·필드 정의의 변경 전후는 모델의 `__change_log__`(= 01 `@audited`)가 데이터 변경 기록에 남긴다.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Errors, Forbidden, Invalid, NotFound
from plant_common.screen import check_updated_at

from gw.core import has_func, in_group

from ..fm.services import form_get, form_list
from ..nt.models import NtRule, NtRuleRole
from ..og.services import emp_get
from .mapping import map_by_seq, spec_setup
from .models import ExDocMap, ExDraft, ExDraftReject, ExLink, ExMapField
from .util import ST_DOING

KEY_RE = re.compile(r"^[a-z0-9_]{1,30}$")
KIND_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")
FIELD_TYPES = ("글", "긴 글", "숫자", "금액", "날짜")  # 02 2504 중 5.2절이 허용하는 것
PARTS = ("머리표", "명세표", "처리결과")
SEND_COOP = {"보냄": True, "보내지 않음": False}
PM_VALUES = ("필수", "조건", "없음")
ALERT_RULES = ("EX-SUBMIT-REJECTED", "EX-CONFIRM-FAIL", "EX-CONFIRM-CANCEL", "EX-MAP-MISMATCH", "EX-DAILY-CHECK")
REQUIRED_ASK = ("필수 필드를 더하면 ERP가 그 키를 보내기 전까지 IF-GW-02가 422 본문형식으로 거절됩니다. ERP 쪽 출력 메서드를 먼저 고쳤는지 확인하고 "
                "'필수 필드 추가 확인'을 켠 뒤 다시 저장하십시오.")


def need_edit(s: Session, user: Any) -> None:
    """8.2절: 기능 권한 `EX.MAP.EDIT`이 있어도 결재관리자(2단계 인증 세션)가 아니면 바꾸지 못한다."""
    if not has_func(user, "EX.MAP.EDIT", session=s):
        raise Forbidden("연동 문서 매핑·필드 정의를 저장할 권한(EX.MAP.EDIT)이 없습니다.")
    if not in_group(user, "APPRADMIN", session=s):
        raise Forbidden("결재관리자(2단계 인증을 마친 세션)만 매핑과 필드 정의를 바꿀 수 있습니다.")


def _emp_name(s: Session, user_seq: int | None) -> str | None:
    if not user_seq:
        return None
    from ..og.services import emp_of_user

    emp = emp_of_user(user_seq, session=s)
    return (emp_get(emp, session=s) or {}).get("name") if emp else None


# ---------------------------------------------------------------- 04-01 읽기


def map_counts(s: Session, doc_kind_cd: str) -> tuple[int, int]:
    """(`작성중` 작성 건 수, `진행` 연동 문서 수) — 사용 끄기 잠금(7.1절)과 시트의 회색 칸."""
    drafts = s.scalar(select(func.count()).select_from(ExDraft).where(
        ExDraft.doc_kind_cd == doc_kind_cd, ExDraft.status == code("4501", ST_DOING, session=s))) or 0
    running = s.scalar(select(func.count()).select_from(ExLink).where(
        ExLink.doc_kind_cd == doc_kind_cd, ExLink.link_state == code("4508", "진행", session=s))) or 0
    return int(drafts), int(running)


def amount_key_choices(s: Session, map_seq: int) -> list[str]:
    """결재 금액 칸으로 고를 수 있는 키: 그 문서 종류의 머리표 필드 중 형식이 `금액`(5.1절 시트 [매핑])."""
    return [f"{f['key']}" for f in _defs(s, map_seq, "머리표") if f["type"] == "금액"]


def _defs(s: Session, map_seq: int, part: str) -> list[dict]:
    from .mapping import map_fields

    return map_fields(map_seq, part, session=s)


def map_rows(s: Session, cond: dict) -> list[dict]:
    q = select(ExDocMap).order_by(ExDocMap.sort_order, ExDocMap.map_seq)
    out = []
    for m in s.scalars(q):
        if cond.get("use") == "사용" and not m.use_yn:
            continue
        if cond.get("use") == "사용 안 함" and m.use_yn:
            continue
        if cond.get("phase") not in (None, "") and m.phase != int(cond["phase"]):
            continue
        d = map_by_seq(m.map_seq, session=s) or {}
        form = form_get(m.form_seq, session=s) or {}
        drafts, running = map_counts(s, m.doc_kind_cd)
        out.append({"map_seq": m.map_seq, "sort_order": m.sort_order, "doc_kind_cd": m.doc_kind_cd, "doc_kind_name": m.doc_kind_name,
                    "form_seq": m.form_seq, "form_cd": d.get("form_cd"), "form_nm": form.get("form_name"), "title_tpl": m.title_tpl,
                    "amount_key": m.amount_key, "send_coop_mode": "보냄" if m.send_coop_yn else "보내지 않음", "comment_mode": m.comment_mode,
                    "pm_required": m.pm_required, "erp_confirm_name": m.erp_confirm_name, "use_yn": bool(m.use_yn), "phase": m.phase,
                    "draft_cnt": drafts, "running_cnt": running, "updated_by_nm": _emp_name(s, m.updated_by or m.created_by),
                    "updated_at": m.updated_at})
    return out


def pair_rows(s: Session, at: datetime | None = None) -> list[dict]:
    """탭 [짝 점검]의 문서 종류별 줄(5.1절, 7.1절): 기대값, ERP가 보낸 마지막 값과 일치 여부, 최근 30일 IF-GW-02 받음·거절 건수."""
    at = at or clock.now()
    since = at - timedelta(days=30)
    out = []
    for m in s.scalars(select(ExDocMap).order_by(ExDocMap.sort_order, ExDocMap.map_seq)):
        d = map_by_seq(m.map_seq, session=s) or {}
        if m.erp_seen_at is None:
            state = "받은 적 없음"
        else:
            ok = ((not m.erp_seen_form_cd or m.erp_seen_form_cd == d.get("form_cd"))
                  and (not m.erp_expect_use_yn or ((not m.erp_seen_confirm_name or m.erp_seen_confirm_name == m.erp_confirm_name)
                                                   and (not m.erp_seen_kind_name or m.erp_seen_kind_name == m.doc_kind_name))))
            state = "일치" if ok else "불일치"
        recv = s.scalar(select(func.count()).select_from(ExDraft).where(ExDraft.doc_kind_cd == m.doc_kind_cd, ExDraft.received_at >= since)) or 0
        rej = s.scalar(select(func.count()).select_from(ExDraftReject).where(ExDraftReject.doc_kind_cd == m.doc_kind_cd,
                                                                             ExDraftReject.received_at >= since)) or 0
        out.append({"map_seq": m.map_seq, "doc_kind_cd": m.doc_kind_cd, "doc_kind_name": m.doc_kind_name,
                    "expect_name": m.doc_kind_name, "expect_confirm_name": m.erp_confirm_name, "expect_form_cd": d.get("form_cd"),
                    "expect_use": bool(m.erp_expect_use_yn), "seen_form_cd": m.erp_seen_form_cd, "seen_kind_name": m.erp_seen_kind_name,
                    "seen_confirm_name": m.erp_seen_confirm_name, "seen_at": m.erp_seen_at, "state": state, "recv_30d": int(recv),
                    "rej_30d": int(rej)})
    return out


def orphan_rows(s: Session, at: datetime | None = None) -> list[dict]:
    """탭 [짝 점검]의 둘째 표: 매핑 없는 연동 양식(7.1절 "연동 양식만"), 매핑이 없어 거절한 문서 종류(`ex_draft_reject`의 `문서종류없음`)."""
    at = at or clock.now()
    out = []
    used = {m.form_seq for m in s.scalars(select(ExDocMap))}
    for f in form_list(kind="연동", use=None, session=s):
        if f["form_seq"] not in used:
            out.append({"kind": "매핑 없는 연동 양식", "ref": f["form_cd"], "name": f["form_name"], "cnt": None, "last_at": None})
    rej = code("4509", "문서종류없음", session=s)
    known = {m.doc_kind_cd for m in s.scalars(select(ExDocMap))}
    for kind, n, last in s.execute(select(ExDraftReject.doc_kind_cd, func.count(), func.max(ExDraftReject.received_at)).where(
            ExDraftReject.reason_cd == rej).group_by(ExDraftReject.doc_kind_cd).order_by(ExDraftReject.doc_kind_cd)):
        if kind not in known:
            out.append({"kind": "매핑 없이 거절한 문서 종류", "ref": kind, "name": None, "cnt": int(n), "last_at": last})
    return out


# ---------------------------------------------------------------- 04-01 저장 (7.1절)


def map_save(s: Session, user: Any, rows: list[dict]) -> int:
    """시트 [매핑]의 바뀐 행(`A`·`U`) 저장. 행은 지우지 않는다. 바꾼 행 수를 돌려준다."""
    need_edit(s, user)
    errs = Errors()
    n = 0
    all_maps = list(s.scalars(select(ExDocMap)))
    forms = {f["form_seq"]: f for f in form_list(kind="연동", use=None, session=s)}
    for i, row in enumerate(rows):
        st = row.get("_state")
        if st == "D":
            errs.add("maps", i, None, "매핑 행은 지우지 않습니다(옛 결재 문서가 이 행을 가리킵니다). 쓰지 않으려면 '사용'을 끄십시오.")
            continue
        if st not in ("A", "U"):
            continue
        m = s.get(ExDocMap, int(row["map_seq"])) if st == "U" and row.get("map_seq") else None
        if st == "U" and m is None:
            errs.add("maps", i, None, "이미 없는 행입니다. 다시 조회하십시오.")
            continue
        before = len(errs.items)
        kind = (row.get("doc_kind_cd") or "").strip()
        if m is None:
            if not KIND_RE.match(kind):
                errs.add("maps", i, "doc_kind_cd", "문서 종류 코드는 영문·숫자·_ 30자 안이어야 합니다.")
            elif any(x.doc_kind_cd == kind for x in all_maps):
                errs.add("maps", i, "doc_kind_cd", f"문서 종류 코드 {kind}는 이미 있습니다.")
        else:
            check_updated_at(m, row.get("updated_at"))
            if kind and kind != m.doc_kind_cd:  # 저장 뒤 바꿀 수 없다(ERP 결재문서번호와 같은 규칙)
                errs.add("maps", i, "doc_kind_cd", "문서 종류 코드는 저장한 뒤 바꿀 수 없습니다.")
        name = (row.get("doc_kind_name") or "").strip()
        if not name:
            errs.add("maps", i, "doc_kind_name", "문서 종류 이름을 입력하십시오.")
        form_seq = int(row["form_seq"]) if str(row.get("form_seq") or "").isdigit() else None
        if form_seq is None or form_seq not in forms:
            errs.add("maps", i, "form_seq", "연동 양식(양식종류 `연동`)만 고를 수 있습니다.")
        elif any(x.form_seq == form_seq and x is not m for x in all_maps):
            errs.add("maps", i, "form_seq", "이 양식은 이미 다른 문서 종류가 쓰고 있습니다(양식 하나에 문서 종류 하나).")
        tpl = (row.get("title_tpl") or "").strip()
        if not tpl:
            errs.add("maps", i, "title_tpl", "제목 틀을 입력하십시오.")
        mode = row.get("comment_mode")
        if mode in (None, ""):
            mode = m.comment_mode if m else code("4510", "보냄", session=s)
        elif code_name(mode, session=s) is None or not str(mode).startswith("4510"):
            errs.add("maps", i, "comment_mode", "의견 전달 값이 틀립니다.")
        coop = row.get("send_coop_mode")
        if coop in (None, ""):
            coop = "보냄" if (m is None or m.send_coop_yn) else "보내지 않음"
        if coop not in SEND_COOP:
            errs.add("maps", i, "send_coop_mode", "협조 이벤트는 보냄·보내지 않음 중 하나입니다.")
        pm = row.get("pm_required") or (m.pm_required if m else "필수")
        if pm not in PM_VALUES:
            errs.add("maps", i, "pm_required", "프로젝트 PM 필수는 필수·조건·없음 중 하나입니다.")
        amount_key = (row.get("amount_key") or "").strip()
        want_use = bool(row.get("use_yn")) if m is not None else False
        if m is None and row.get("use_yn"):
            errs.add("maps", i, "use_yn", "새 행은 필드 정의(04-02)를 마친 뒤 켜십시오.")
        if amount_key and m is not None:
            choices = amount_key_choices(s, m.map_seq)
            if amount_key not in choices:
                errs.add("maps", i, "amount_key", "결재 금액 칸은 04-02에 정의된 머리표 칸 중 형식이 `금액`인 키여야 합니다"
                         + (f"(고를 수 있는 값: {', '.join(choices)})." if choices else "(정의된 금액 칸이 없습니다)."))
        if want_use:
            if not amount_key:
                errs.add("maps", i, "amount_key", "사용하려면 결재 금액 칸이 있어야 합니다.")
            if form_seq in forms and not (form_get(form_seq, session=s) or {}).get("use_yn"):
                errs.add("maps", i, "use_yn", "연동 양식이 `사용 안 함`이라 켤 수 없습니다(02-01에서 먼저 다시 사용).")
        if m is not None and m.use_yn and not want_use:  # 7.1절 "사용 끄기"
            drafts, running = map_counts(s, m.doc_kind_cd)
            if drafts or running:
                errs.add("maps", i, "use_yn", f"작성중 작성 건 {drafts}건, 진행 중 문서 {running}건이 있어 끌 수 없습니다. 모두 끝난 뒤 끄십시오.")
        if len(errs.items) > before:
            continue
        if m is None:
            order = int(row["sort_order"]) if str(row.get("sort_order") or "").isdigit() else (max([x.sort_order for x in all_maps] or [0]) + 1)
            m = ExDocMap(doc_kind_cd=kind, doc_kind_name=name, form_seq=form_seq, title_tpl=tpl, amount_key=amount_key,
                         send_coop_yn=SEND_COOP[coop], comment_mode=mode, pm_required=pm,
                         erp_confirm_name=(row.get("erp_confirm_name") or "").strip() or None, erp_expect_use_yn=False, use_yn=False,
                         phase=1, sort_order=order)
            s.add(m)
            all_maps.append(m)
        else:
            m.doc_kind_name, m.form_seq, m.title_tpl, m.amount_key = name, form_seq, tpl, amount_key
            m.send_coop_yn, m.comment_mode, m.pm_required = SEND_COOP[coop], mode, pm
            m.erp_confirm_name = (row.get("erp_confirm_name") or "").strip() or None
            if str(row.get("sort_order") or "").isdigit():
                m.sort_order = int(row["sort_order"])
            m.use_yn = want_use
        n += 1
    errs.raise_if_any()
    s.flush()
    return n


# ---------------------------------------------------------------- 04-02 읽기


def field_rows(s: Session, map_seq: int, part: str) -> list[dict]:
    pc = code("4503", part, session=s)
    out = []
    for r in s.scalars(select(ExMapField).where(ExMapField.map_seq == map_seq, ExMapField.part_kind == pc, ExMapField.field_no > 0)
                       .order_by(ExMapField.field_no)):
        out.append({"field_no": r.field_no, "field_key": r.field_key, "label": r.label, "field_type": code_name(r.field_type, session=s),
                    "required_yn": bool(r.required_yn), "sum_yn": bool(r.sum_yn), "role_cd": r.role_cd, "width": r.width,
                    "show_doc_yn": bool(r.show_doc_yn), "show_list_yn": bool(r.show_list_yn), "ever_received_yn": bool(r.ever_received_yn),
                    "updated_at": r.updated_at})
    return out


def alert_rows(s: Session) -> list[dict]:
    """탭 [예외 알림]: 이 문서 종류에 걸리는 `EX-` 규칙의 이름·수신 역할·화면·메일(켜고 끄기는 01-17)."""
    out = []
    for cd in ALERT_RULES:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == cd)).first()
        if r is None:
            continue
        roles = [code_name(x.role_cd, session=s) for x in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == r.rule_seq))]
        out.append({"rule_cd": r.rule_cd, "rule_name": r.rule_name, "roles": ", ".join(x for x in roles if x) or r.recipient_desc,
                    "screen_yn": bool(r.screen_yn), "mail_yn": bool(r.mail_yn), "use_yn": bool(r.use_yn)})
    return out


# ---------------------------------------------------------------- 04-02 저장 (5.2절 규칙)


def fields_save(s: Session, user: Any, map_seq: int, spec_head: dict | None, parts: dict[str, list[dict]], *, confirm_required: bool = False) -> int:
    """세 조각의 바뀐 행과 명세표 설정 줄을 저장한다. 규칙: ① 키는 영문 소문자·숫자·_ 30자, 조각 안 유일, 받은 적 있는 키는 지우지 못함
    ② 역할 `결재금액`은 머리표에 하나, 형식 `금액`, 04-01의 결재 금액 칸과 같음 ③ 필수 필드를 더하면 확인이 있어야 함 ④ `EX.MAP.EDIT` + 결재관리자."""
    need_edit(s, user)
    m = s.get(ExDocMap, map_seq)
    if m is None:
        raise NotFound("문서 종류 행이 없습니다.")
    errs = Errors()
    changed = 0
    ask_required = False
    for part in PARTS:
        rows = parts.get(part) or []
        pc = code("4503", part, session=s)
        existing = {r.field_key: r for r in s.scalars(select(ExMapField).where(ExMapField.map_seq == map_seq, ExMapField.part_kind == pc,
                                                                               ExMapField.field_no > 0).order_by(ExMapField.field_no))}
        order_of = {k: float(r.field_no) for k, r in existing.items()}
        touched = False
        for i, row in enumerate(rows):
            st = row.get("_state")
            if st not in ("A", "U", "D"):
                continue
            key = (row.get("field_key") or "").strip()
            if st == "D":
                r = existing.get(key)
                if r is None:
                    continue
                if r.ever_received_yn:
                    errs.add(part, i, "field_key", f"'{key}'는 ERP가 이미 보낸 키라 지울 수 없습니다(옛 문서 본문이 이 키를 담고 있습니다).")
                    continue
                s.delete(r)
                existing.pop(key)
                order_of.pop(key, None)
                touched = True
                changed += 1
                continue
            label = (row.get("label") or "").strip()
            typ = row.get("field_type")
            if isinstance(typ, str) and typ.startswith("2504"):
                typ = code_name(typ, session=s)
            role = row.get("role_cd") or code("4504", "없음", session=s)
            if st == "A":
                if not KEY_RE.match(key):
                    errs.add(part, i, "field_key", "키는 영문 소문자·숫자·_ 30자 안이어야 합니다.")
                    continue
                if key in existing:
                    errs.add(part, i, "field_key", f"키 '{key}'가 이 조각에 두 번 있습니다.")
                    continue
            else:
                if key not in existing:
                    errs.add(part, i, "field_key", "키를 바꿀 수 없습니다(이미 받은 키는 옛 문서 본문이 담고 있습니다).")
                    continue
            if not label:
                errs.add(part, i, "label", "이름을 입력하십시오.")
                continue
            if typ not in FIELD_TYPES:
                errs.add(part, i, "field_type", f"형식은 {'·'.join(FIELD_TYPES)} 중 하나입니다.")
                continue
            if code_name(role, session=s) is None or not str(role).startswith("4504"):
                errs.add(part, i, "role_cd", "역할 값이 틀립니다.")
                continue
            if code_name(role, session=s) == "결재금액" and part != "머리표":
                errs.add(part, i, "role_cd", "역할 `결재금액`은 머리표에만 둘 수 있습니다.")
                continue
            req = bool(row.get("required_yn"))
            raw_no = row.get("field_no")
            order = float(raw_no) if raw_no is not None and str(raw_no).replace(".", "", 1).isdigit() else (max(order_of.values() or [0]) + 1)
            if st == "A":
                ask_required |= req
                s.add(ExMapField(map_seq=map_seq, part_kind=pc, field_no=5000 + len(existing), field_key=key, label=label[:30], field_type=code("2504", typ, session=s),
                                 required_yn=req, sum_yn=bool(row.get("sum_yn")) if part == "명세표" else False, role_cd=role,
                                 width=int(row["width"]) if part == "명세표" and str(row.get("width") or "").isdigit() else None,
                                 show_doc_yn=bool(row.get("show_doc_yn")) if part == "처리결과" else False,
                                 show_list_yn=bool(row.get("show_list_yn")) if part == "처리결과" else False, ever_received_yn=False))
                # 새 행의 임시 순번은 아래 재번호에서 정한다
                existing[key] = None  # type: ignore[assignment]
                order_of[key] = order + 0.5
            else:
                r = existing[key]
                check_updated_at(r, row.get("updated_at"))
                ask_required |= (req and not r.required_yn)
                r.label, r.field_type, r.required_yn, r.role_cd = label[:30], code("2504", typ, session=s), req, role
                if part == "명세표":
                    r.sum_yn = bool(row.get("sum_yn"))
                    r.width = int(row["width"]) if str(row.get("width") or "").isdigit() else None
                if part == "처리결과":
                    r.show_doc_yn, r.show_list_yn = bool(row.get("show_doc_yn")), bool(row.get("show_list_yn"))
                order_of[key] = order
            touched = True
            changed += 1
        if touched:
            s.flush()
            _renumber(s, map_seq, pc, order_of)
    if ask_required and not confirm_required:
        errs.add("head", None, "confirm_required", REQUIRED_ASK)
    spec_changed = _save_spec(s, m, spec_head, errs)
    changed += spec_changed
    errs.raise_if_any()
    s.flush()
    _check_amount_rule(s, m, errs)
    errs.raise_if_any()
    # 처리결과 조각의 "03-02 목록에 씀"은 하나만
    pc = code("4503", "처리결과", session=s)
    if (s.scalar(select(func.count()).select_from(ExMapField).where(ExMapField.map_seq == map_seq, ExMapField.part_kind == pc,
                                                                    ExMapField.show_list_yn.is_(True))) or 0) > 1:
        raise Invalid("03-02 목록의 ERP 표시에 쓰는 처리 결과 필드는 하나만 고를 수 있습니다.")
    return changed


def _renumber(s: Session, map_seq: int, pc: str, order_of: dict[str, float]) -> None:
    """요청한 순서(같으면 옛 순서)대로 1부터 다시 번호를 매긴다. 번호가 키(map, 조각, 번호)의 일부라 겹치지 않게 큰 수로 한 번 옮긴 뒤 정한다."""
    rows = {r.field_key: r for r in s.scalars(select(ExMapField).where(ExMapField.map_seq == map_seq, ExMapField.part_kind == pc,
                                                                      ExMapField.field_key != "_spec"))}
    final = sorted(rows, key=lambda k: (order_of.get(k, 10 ** 6), rows[k].field_no, k))
    if [rows[k].field_no for k in final] == list(range(1, len(final) + 1)):
        return
    for i, k in enumerate(final):
        rows[k].field_no = 10000 + i
    s.flush()
    for no, k in enumerate(final, start=1):
        rows[k].field_no = no
    s.flush()


def _save_spec(s: Session, m: ExDocMap, spec_head: dict | None, errs: Errors) -> int:
    """명세표 설정 줄(`field_no` 0): 합계 행 있음(`sum_yn`)과 행 수 최대(`width`, ≤ `ex.spec_row_max`)."""
    if not spec_head or ("spec_has_total" not in spec_head and "spec_row_max" not in spec_head):
        return 0
    from ..sy.services import env_int

    pc = code("4503", "명세표", session=s)
    r = s.get(ExMapField, (m.map_seq, pc, 0))
    has_total = bool(spec_head.get("spec_has_total"))
    row_max = spec_head.get("spec_row_max")
    cap = env_int("ex.spec_row_max", 500, session=s)
    if row_max not in (None, ""):
        if not str(row_max).isdigit() or not (1 <= int(row_max) <= cap):
            errs.add("head", None, "spec_row_max", f"행 수 최대는 1~{cap} 사이여야 합니다(환경설정 ex.spec_row_max).")
            return 0
        row_max = int(row_max)
    else:
        row_max = None
    if r is None:
        s.add(ExMapField(map_seq=m.map_seq, part_kind=pc, field_no=0, field_key="_spec", label="명세표 설정", field_type=code("2504", "글", session=s),
                         required_yn=False, sum_yn=has_total, role_cd=code("4504", "없음", session=s), width=row_max, show_doc_yn=False,
                         show_list_yn=False, ever_received_yn=False))
        return 1
    if r.sum_yn == has_total and r.width == row_max:
        return 0
    if spec_head.get("updated_at"):
        check_updated_at(r, spec_head["updated_at"])
    r.sum_yn, r.width = has_total, row_max
    return 1


def _check_amount_rule(s: Session, m: ExDocMap, errs: Errors) -> None:
    """규칙 ②: 역할 `결재금액`은 머리표에 하나이고 형식이 `금액`이며 04-01의 결재 금액 칸과 같아야 한다."""
    heads = [f for f in _defs(s, m.map_seq, "머리표") if f["role"] == "결재금액"]
    if len(heads) > 1:
        errs.add("머리표", None, "role_cd", "역할 `결재금액`은 머리표에 하나만 둘 수 있습니다.")
    elif heads:
        if heads[0]["type"] != "금액":
            errs.add("머리표", None, "field_type", "역할 `결재금액` 칸의 형식은 `금액`이어야 합니다.")
        if m.amount_key and heads[0]["key"] != m.amount_key:
            errs.add("머리표", None, "role_cd", f"결재금액 역할의 칸({heads[0]['key']})이 04-01의 결재 금액 칸({m.amount_key})과 다릅니다.")
    elif m.amount_key:
        errs.add("머리표", None, "role_cd", f"04-01의 결재 금액 칸({m.amount_key})에 역할 `결재금액`을 주십시오.")


# ---------------------------------------------------------------- 04-02 [미리보기]·[ERP 견본과 견주기]


def _sample(typ: str, label: str, n: int = 1) -> Any:
    return {"숫자": n, "금액": 1000000 * n, "날짜": date(2026, 10, 18).isoformat()}.get(typ, f"〈{label}〉")


def preview(s: Session, map_seq: int) -> dict:
    """견본 본문으로 03-04 "상신내용"(머리표·명세표)과 "ERP 처리 결과"를 그려 본다."""
    m = map_by_seq(map_seq, session=s)
    if m is None:
        raise NotFound("문서 종류 행이 없습니다.")
    head = [{"key": f["key"], "label": f["label"], "value": _sample(f["type"], f["label"])} for f in _defs(s, map_seq, "머리표")]
    cols = _defs(s, map_seq, "명세표")
    setup = spec_setup(map_seq, session=s)
    rows = [{f["key"]: _sample(f["type"], f["label"], n) for f in cols} for n in (1, 2)] if cols else []
    total = {f["key"]: sum(r[f["key"]] for r in rows) for f in cols if f["sum"] and rows} if setup["has_total"] else {}
    result = [{"label": f["label"], "value": _sample(f["type"], f["label"])} for f in _defs(s, map_seq, "처리결과") if f["show_doc"]]
    return {"doc_kind_cd": m["doc_kind_cd"], "head": head, "spec": {"cols": [{"key": f["key"], "label": f["label"], "type": f["type"]} for f in cols],
                                                                    "rows": rows, "total": total}, "erp_result": result}


def compare_with_erp(s: Session, map_seq: int) -> dict:
    """마지막으로 받은 IF-GW-02 본문의 키 목록과 이 정의를 견준다(5.2절). 본문 사본은 만료·취소 뒤 7일이 지나면 비워진다(상신된 작성 건의 사본은 남는다)."""
    m = map_by_seq(map_seq, session=s)
    if m is None:
        raise NotFound("문서 종류 행이 없습니다.")
    d = s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == m["doc_kind_cd"], ExDraft.body_json.is_not(None))
                  .order_by(ExDraft.received_at.desc(), ExDraft.draft_seq.desc())).first()
    if d is None:
        return {"doc_kind_cd": m["doc_kind_cd"], "received": False, "message": "받은 적 있는 본문이 없습니다."}
    body = json.loads(d.body_json)
    got_head, got_spec = set(), set()
    for p in body.get("parts") or []:
        if p.get("kind") == "머리표":
            got_head = {i["key"] for i in p.get("items") or []}
        elif p.get("kind") == "명세표":
            got_spec = {c["key"] for c in p.get("cols") or []}
    out = {"doc_kind_cd": m["doc_kind_cd"], "received": True, "draft_no": d.draft_no, "received_at": d.received_at}
    for part, got in (("머리표", got_head), ("명세표", got_spec)):
        keys = {f["key"] for f in _defs(s, map_seq, part)}
        out[part] = {"missing_in_erp": sorted(keys - got), "not_defined": sorted(got - keys)}
    return out
