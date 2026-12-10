"""양식·본문 틀 처리 (그룹웨어 02 9.2절 "양식" 묶음, 7.1·7.2절).

세션 규약(`gw/core.py` 머리말과 같다): 모든 처리가 키워드 인자 `session=`을 받고 없으면 `current_session()`을 쓴다. 커밋하지 않는다.
03·04·02 화면은 `from gw.modules.fm.services import form_get …`로 가져온다(`gw/core.py`는 02의 것을 내보내지 않는다).

## 읽는 처리 (다른 문서가 부른다)

| 처리 | 돌려주는 것 |
|---|---|
| `form_get(form_seq \\| form_cd)` | 양식 사전(9.2절) 또는 없으면 None. `form_kind`·`edit_scope`·`doc_type`은 코드 이름, `default_grade`는 1508 코드값(+`default_grade_name`) |
| `form_list_for_draft(user_seq)` | `[{form_seq, form_name, guide_text}]` (7.1절 사용 범위) |
| `form_quick_list(user_seq)` | `[{form_seq, form_name}]` |
| `form_list(kind=None, use=None)` | `[{form_seq, form_cd, form_name, form_kind, use_yn, phase}]` (`kind`는 `일반`·`연동`, `use`는 bool) |
| `form_body_check(form_seq, body, mode)` | `{ok, errors[{part_no,key,row,message}], amount, body, erp_hash}` — `amount`는 Decimal 또는 None, `row`는 1부터 |
| `form_title_default(form_seq, ctx)` | 제목 문자열 |
| `form_no_head(form_seq, d)` | 번호 머리 |
| `form_retain_years(form_seq)` | 년(99 = 영구) |

## 저장하는 처리 (02-01·02-09 화면이 부른다. 기능 권한은 화면이 건다)

`form_save(data, *, user_seq, form_seq=None, system=False, since=None)` 양식 만들기·고치기(`form_seq`가 없으면 만든다),
`form_set_use(form_seq, use)` 사용 켜기·끄기(진행 문서·연동 작성 건 잠금), `form_delete(form_seq)`,
`form_change_no_head(form_seq, new_head, reason, *, user_seq, on=None)` 번호 머리 바꾸기(`FM.FORM.NOHEAD`),
`form_quick_set(user_seq, form_seqs)` 개인 자주 쓰는 양식, `form_usage(form_seq)` 문서 수·연동 여부,
`tpl_new_rev(tpl_cd, parts, *, user_seq, tpl_name=None, tpl_kind=None, remark=None)` 본문 틀 새 판, `tpl_get(tpl_seq \\| tpl_cd, rev=None)`, `tpl_list(kind=None)`.

직인(7.10절): `seal_can_use(form_seq, user_seq)`, `seal_stamp(doc_id, doc_no, form_seq, user_seq, pdf, reason, client_ip)` (03 `인쇄`이 부른다)와
02-02 화면이 쓰는 저장 처리 — 구현은 `fm/seal.py`이고 이 파일 맨 아래에서 다시 내보낸다.

다른 문서의 처리(03 `ap_form_doc_counts`, 04 `ex_form_open_drafts`·`ex_is_erp_form`)는 직접 import하지 않고 **등록한다**:
`register_form_usage_check("doc_counts" | "open_drafts" | "is_erp", fn)` — `fn(form_seq)`를 03·04가 자기 모듈을 불러올 때 등록한다.
등록되지 않은 동안은 문서 0건·작성 건 0건·ERP 아님으로 본다(03·04가 아직 없는 단계의 자리).

## 본문 JSON의 꼴 (7.2절)

```
{"tpl_cd": "TPL_APPR", "tpl_rev": 1, "parts": [
  {"part_no": 1, "kind": "머리표", "src": "입력", "items": [{"key": "exec_date", "label": "집행 예정일", "value": "2027-01-25"}]},
  {"part_no": 2, "kind": "명세표", "src": "입력", "cols": [{"key": "amount", "label": "금액", "type": "금액", "sum": true}],
   "rows": [{"item": "용접 보호구", "qty": 40, "unit_price": 35000, "amount": 1400000}], "total": {"amount": 1400000}},
  {"part_no": 3, "kind": "자유 본문", "src": "입력", "html": "<p>…</p>"}]}
```
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..al.models import AlFinalRegRow, AlLineRule
from ..og.services import dept_chain, dept_get, emp_get, emp_of_user
from ..sy.models import SyCode, SyCodeMajor
from ..sy.services import code, code_list, code_name, env, env_int
from .body import CalcError, Checker, amount_of, calc_names, erp_hash
from .models import FmBodyField, FmBodyPart, FmBodyTpl, FmForm, FmFormScope, FmNoHeadHist, FmSeal, FmUserQuickForm

KIND_GENERAL, KIND_ERP = "일반", "연동"
MODES = ("임시저장", "상신")
FORM_CD_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,19}$")
FIELD_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,29}$")
TITLE_PLACEHOLDERS = {"form_name", "dept_name", "yyyymmdd", "erp_title"}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 다른 문서 처리 등록 자리 (7.1절)

_USAGE: dict[str, Callable[[int], Any]] = {}


def register_form_usage_check(kind: str, fn: Callable[[int], Any] | None) -> None:
    """`doc_counts`(03 `ap_form_doc_counts` → {open, total}), `open_drafts`(04 `ex_form_open_drafts` → {drafts}),
    `is_erp`(04 `ex_is_erp_form` → {is_erp, doc_kind_cd, map_use}). `fn=None`이면 등록을 지운다(시험용)."""
    if kind not in ("doc_counts", "open_drafts", "is_erp"):
        raise ValueError(f"등록 종류는 doc_counts·open_drafts·is_erp입니다: {kind}")
    if fn is None:
        _USAGE.pop(kind, None)
    else:
        _USAGE[kind] = fn


def form_usage(form_seq: int) -> dict:
    """`{open, total, drafts, is_erp, doc_kind_cd, map_use}`. 등록이 없으면 0·거짓·None."""
    c = _USAGE["doc_counts"](form_seq) if "doc_counts" in _USAGE else {}
    d = _USAGE["open_drafts"](form_seq) if "open_drafts" in _USAGE else {}
    e = _USAGE["is_erp"](form_seq) if "is_erp" in _USAGE else {}
    return {"open": int(c.get("open", 0)), "total": int(c.get("total", 0)), "drafts": int(d.get("drafts", 0)),
            "is_erp": bool(e.get("is_erp", False)), "doc_kind_cd": e.get("doc_kind_cd"), "map_use": e.get("map_use")}


# ================================================================ 읽기 도우미


def _find(s: Session, ref: int | str) -> FmForm | None:
    if isinstance(ref, bool):
        return None
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        return s.get(FmForm, int(ref))
    return s.scalars(select(FmForm).where(FmForm.form_cd == ref)).first()


def _must(s: Session, form_seq: int) -> FmForm:
    f = _find(s, form_seq)
    if f is None:
        raise NotFound("양식을 찾을 수 없습니다.")
    return f


def _tpl_dict(s: Session, t: FmBodyTpl) -> dict:
    parts = s.scalars(select(FmBodyPart).where(FmBodyPart.tpl_seq == t.tpl_seq).order_by(FmBodyPart.part_no)).all()
    fields = s.scalars(select(FmBodyField).where(FmBodyField.tpl_seq == t.tpl_seq)
                       .order_by(FmBodyField.part_no, FmBodyField.field_no)).all()
    by_part: dict[int, list[dict]] = {}
    for f in fields:
        by_part.setdefault(f.part_no, []).append({
            "field_no": f.field_no, "key": f.field_key, "label": f.label, "type": code_name(f.field_type, session=s),
            "required": bool(f.required_yn), "max_len": f.max_len, "decimals": f.decimals, "code_major": f.code_major,
            "sum": bool(f.sum_yn), "calc_expr": f.calc_expr, "amount": bool(f.amount_yn), "width": f.width,
            "default_value": f.default_value, "help_text": f.help_text})
    return {"tpl_seq": t.tpl_seq, "tpl_cd": t.tpl_cd, "tpl_rev": t.tpl_rev, "tpl_name": t.tpl_name,
            "tpl_kind": code_name(t.tpl_kind, session=s), "current": bool(t.current_yn), "use_yn": bool(t.use_yn),
            "remark": t.remark,
            "parts": [{"part_no": p.part_no, "kind": code_name(p.part_kind, session=s), "title": p.part_title, "src": p.src,
                       "required": bool(p.required_yn), "head_cols": p.head_cols, "row_min": p.row_min, "row_max": p.row_max,
                       "sum": bool(p.sum_yn), "help_text": p.help_text, "fields": by_part.get(p.part_no, [])}
                      for p in parts]}


def _form_retain(s: Session, f: FmForm) -> int:
    return f.retain_years if f.retain_years is not None else env_int("sy.doc_retain_years", 10, session=s)


def form_get(form: int | str, *, session: Session | None = None) -> dict | None:
    """양식 한 건(9.2절). 양식이 없으면 None. `form`은 `form_seq`(int) 또는 `form_cd`(str)."""
    s = _s(session)
    f = _find(s, form)
    if f is None:
        return None
    t = s.get(FmBodyTpl, f.tpl_seq)
    seal = s.get(FmSeal, f.seal_seq) if f.seal_seq else None
    return {
        "form_seq": f.form_seq, "form_cd": f.form_cd, "form_name": f.form_name,
        "form_kind": code_name(f.form_kind, session=s), "form_kind_cd": f.form_kind,
        "doc_type": code_name(f.doc_type, session=s), "use_yn": bool(f.use_yn), "phase": f.phase,
        "no_head": f.no_head, "default_grade": f.default_grade, "default_grade_name": code_name(f.default_grade, session=s),
        "retain_years": _form_retain(s, f), "title_tpl": f.title_tpl, "title_editable": bool(f.title_editable),
        "edit_scope": code_name(f.edit_scope, session=s), "amount_src": f.amount_src, "allow_copy": bool(f.allow_copy),
        "guide_text": f.guide_text, "draft_all": bool(f.draft_all), "quick_yn": bool(f.quick_yn), "quick_order": f.quick_order,
        "sort_order": f.sort_order, "remark": f.remark,
        "seal": {"seal_seq": seal.seal_seq, "seal_name": seal.seal_name} if seal else None,
        "tpl": _tpl_dict(s, t) if t else None,
    }


def _emp_dept(s: Session, user_seq: int) -> tuple[str | None, list[str]]:
    emp_no = emp_of_user(user_seq, session=s)
    e = emp_get(emp_no, session=s) if emp_no else None
    if e is None or not e["dept_cd"]:
        return None, []
    return e["dept_cd"], [c["dept_cd"] for c in dept_chain(e["dept_cd"], session=s)]


def _drafts_of(s: Session, user_seq: int) -> list[FmForm]:
    """7.1절 사용 범위: 일반 · 사용 · (전사 또는 기안자의 소속 부서가 범위 안)."""
    dept, chain = _emp_dept(s, user_seq)
    if dept is None:
        return []
    scope: dict[int, list[FmFormScope]] = {}
    for r in s.scalars(select(FmFormScope)):
        scope.setdefault(r.form_seq, []).append(r)
    out = []
    q = (select(FmForm).where(FmForm.form_kind == code("2501", KIND_GENERAL, session=s), FmForm.use_yn == True)  # noqa: E712
         .order_by(FmForm.sort_order, FmForm.form_seq))
    for f in s.scalars(q):
        if f.draft_all or any(r.dept_cd == dept or (r.include_sub and r.dept_cd in chain) for r in scope.get(f.form_seq, [])):
            out.append(f)
    return out


def form_list_for_draft(user_seq: int, *, session: Session | None = None) -> list[dict]:
    s = _s(session)
    return [{"form_seq": f.form_seq, "form_name": f.form_name, "guide_text": f.guide_text} for f in _drafts_of(s, user_seq)]


def form_quick_list(user_seq: int, *, session: Session | None = None) -> list[dict]:
    """개인 설정이 있으면 그것, 없으면 전사 `quick_yn` 양식(7.1절). 사용 범위 밖·사용 안 함은 뺀다."""
    s = _s(session)
    allowed = {f.form_seq: f for f in _drafts_of(s, user_seq)}
    mine = s.scalars(select(FmUserQuickForm).where(FmUserQuickForm.user_seq == user_seq)
                     .order_by(FmUserQuickForm.sort_order, FmUserQuickForm.form_seq)).all()
    if mine:
        seqs = [r.form_seq for r in mine]
    else:
        seqs = [f.form_seq for f in sorted((f for f in allowed.values() if f.quick_yn),
                                           key=lambda f: (f.quick_order if f.quick_order is not None else 999, f.form_seq))]
    cap = env_int("fm.quick_max", 8, session=s)
    return [{"form_seq": q, "form_name": allowed[q].form_name} for q in seqs if q in allowed][:cap]


def form_list(kind: str | None = None, use: bool | None = None, *, session: Session | None = None) -> list[dict]:
    s = _s(session)
    q = select(FmForm).order_by(FmForm.sort_order, FmForm.form_seq)
    if kind is not None:
        q = q.where(FmForm.form_kind == (kind if re.fullmatch(r"\d{7}", kind) else code("2501", kind, session=s)))
    if use is not None:
        q = q.where(FmForm.use_yn == bool(use))
    return [{"form_seq": f.form_seq, "form_cd": f.form_cd, "form_name": f.form_name,
             "form_kind": code_name(f.form_kind, session=s), "use_yn": bool(f.use_yn), "phase": f.phase}
            for f in s.scalars(q)]


def form_title_default(form_seq: int, ctx: dict | None = None, *, session: Session | None = None) -> str:
    """제목 틀을 채운다(3.3절). 연동은 ERP 제목 그대로(`ctx['erp_title']`)."""
    s = _s(session)
    f = _must(s, form_seq)
    ctx = ctx or {}
    if f.form_kind == code("2501", KIND_ERP, session=s):
        t = ctx.get("erp_title")
        if not t:
            raise Invalid("연동 양식의 제목은 ERP가 보낸 제목이 필요합니다.")
        return str(t)
    d = ctx.get("d") or clock.today()
    d = d.date() if isinstance(d, datetime) else d
    values = {"form_name": f.form_name, "dept_name": ctx.get("dept_name") or "", "yyyymmdd": d.strftime("%Y%m%d"),
              "erp_title": ctx.get("erp_title") or ""}
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), f.title_tpl)


def form_no_head(form_seq: int, d: date | datetime | None = None, *, session: Session | None = None) -> str:
    """`d`가 든 이력 행의 번호 머리(완료일 기준, 6.2절). 이력의 맨 처음보다 이르면 맨 처음 머리를 돌려준다."""
    s = _s(session)
    f = _must(s, form_seq)
    d = d.date() if isinstance(d, datetime) else (d or clock.today())
    rows = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == f.form_seq)
                     .order_by(FmNoHeadHist.valid_from, FmNoHeadHist.hist_seq)).all()
    if not rows:
        return f.no_head
    for r in reversed(rows):
        if r.valid_from <= d and (r.valid_to is None or d <= r.valid_to):
            return r.no_head
    return rows[0].no_head if d < rows[0].valid_from else rows[-1].no_head


def form_retain_years(form_seq: int, *, session: Session | None = None) -> int:
    s = _s(session)
    return _form_retain(s, _must(s, form_seq))


# ================================================================ 본문 검사 (7.2절)


def _tpl_for_body(s: Session, f: FmForm, body: dict) -> tuple[dict | None, str | None]:
    """본문의 `tpl_cd`·`tpl_rev`가 양식의 틀(또는 옛 판)이면 그 판의 정의를 돌려준다."""
    cur = s.get(FmBodyTpl, f.tpl_seq)
    if cur is None:
        return None, "양식의 본문 틀이 없습니다."
    if body.get("tpl_cd") not in (None, cur.tpl_cd):
        return None, f"본문의 틀 '{body.get('tpl_cd')}'은(는) 이 양식의 틀({cur.tpl_cd})이 아닙니다."
    rev = body.get("tpl_rev")
    if rev in (None, cur.tpl_rev):
        return _tpl_dict(s, cur), None
    if isinstance(rev, int) and not isinstance(rev, bool) and 1 <= rev < cur.tpl_rev:
        old = s.scalars(select(FmBodyTpl).where(FmBodyTpl.tpl_cd == cur.tpl_cd, FmBodyTpl.tpl_rev == rev)).first()
        if old is not None:
            return _tpl_dict(s, old), None
    return None, f"본문의 틀 판({rev})이 맞지 않습니다. 지금 판은 {cur.tpl_rev}입니다."


def form_body_check(form_seq: int, body: Any, mode: str = "상신", *, session: Session | None = None) -> dict:
    """7.2절. `mode`는 `임시저장`(필수 검사 생략)·`상신`. `{ok, errors, amount, body, erp_hash}`."""
    s = _s(session)
    if mode not in MODES:
        raise Invalid("mode는 임시저장 또는 상신입니다.")
    f = _must(s, form_seq)

    def fail(msg: str) -> dict:
        return {"ok": False, "errors": [{"part_no": None, "key": None, "row": None, "message": msg}], "amount": None,
                "body": None, "erp_hash": None}

    if not isinstance(body, dict) or not isinstance(body.get("parts"), list):
        return fail("본문은 parts 목록이 있는 JSON이어야 합니다.")
    tpl, why = _tpl_for_body(s, f, body)
    if tpl is None:
        return fail(why or "본문 틀을 알 수 없습니다.")

    def code_ok(major: str, v: str) -> str | None:
        for c in code_list(major, session=s):
            if v in (c["code"], c["name"]):
                return c["code"]
        return None

    ck = Checker(tpl, mode, html_max_kb=env_int("fm.body_html_max_kb", 200, session=s),
                 spec_row_max=env_int("fm.spec_row_max", 100, session=s), code_ok=code_ok,
                 emp_ok=lambda no: emp_get(no, session=s) is not None, dept_ok=lambda cd: dept_get(cd, session=s) is not None)
    out = ck.run(body)
    amount = amount_of(f.amount_src, out)
    if amount is not None and amount < 0:
        ck.err(None, None, None, "결재 금액은 음수일 수 없습니다.")
    return {"ok": not ck.errors, "errors": ck.errors, "amount": amount, "body": out, "erp_hash": erp_hash(out)}


# ================================================================ 본문 틀 (6.3절)


def tpl_get(ref: int | str, rev: int | None = None, *, session: Session | None = None) -> dict | None:
    """`tpl_seq`(int) 또는 `tpl_cd`(str, `rev`가 없으면 지금 판)로 틀 한 건. 없으면 None."""
    s = _s(session)
    if isinstance(ref, int):
        t = s.get(FmBodyTpl, ref)
    else:
        q = select(FmBodyTpl).where(FmBodyTpl.tpl_cd == ref)
        q = q.where(FmBodyTpl.tpl_rev == rev) if rev is not None else q.where(FmBodyTpl.current_yn == True)  # noqa: E712
        t = s.scalars(q).first()
    return _tpl_dict(s, t) if t else None


def tpl_list(kind: str | None = None, *, session: Session | None = None) -> list[dict]:
    """틀 코드마다 지금 판 하나. `[{tpl_seq, tpl_cd, tpl_rev, tpl_name, tpl_kind, use_yn, revs}]`."""
    s = _s(session)
    q = select(FmBodyTpl).where(FmBodyTpl.current_yn == True).order_by(FmBodyTpl.tpl_seq)  # noqa: E712
    if kind:
        q = q.where(FmBodyTpl.tpl_kind == code("2501", kind, session=s))
    return [{"tpl_seq": t.tpl_seq, "tpl_cd": t.tpl_cd, "tpl_rev": t.tpl_rev, "tpl_name": t.tpl_name,
             "tpl_kind": code_name(t.tpl_kind, session=s), "use_yn": bool(t.use_yn), "remark": t.remark,
             "revs": s.scalar(select(func.count()).select_from(FmBodyTpl).where(FmBodyTpl.tpl_cd == t.tpl_cd))}
            for t in s.scalars(q)]


NUMERIC = ("숫자", "금액")


def _check_tpl_spec(s: Session, kind_name: str, parts: list[dict]) -> None:
    """7.2절·6.3절: 조각·칸 정의의 모양과 "처리가 지키는" 유일 규칙(칸 키는 조각 안에서, 결재 금액 칸은 틀 안에서 하나)."""
    if not parts:
        raise Invalid("본문 틀에는 조각이 하나 이상 있어야 합니다.")
    if len(parts) > 20:
        raise Invalid("본문 틀의 조각은 20개까지입니다.")
    spec_max = env_int("fm.spec_row_max", 100, session=s)
    types = {c["name"] for c in code_list("2504", session=s)}
    kinds = {c["name"] for c in code_list("2503", session=s)}
    amount_fields = 0
    for no, p in enumerate(parts, start=1):
        kind, src = p.get("kind"), p.get("src") or ("입력" if kind_name == KIND_GENERAL else "ERP")
        if kind not in kinds:
            raise Invalid(f"조각 {no}의 종류 '{kind}'을(를) 알 수 없습니다(머리표·명세표·자유 본문).")
        if src not in ("입력", "ERP"):
            raise Invalid(f"조각 {no}의 원천은 입력 또는 ERP입니다.")
        if kind_name == KIND_GENERAL and src != "입력":
            raise Invalid("일반 양식의 본문 틀은 입력 조각만 가질 수 있습니다.")
        if kind_name == KIND_ERP and (src != "ERP" or kind == "자유 본문"):
            raise Invalid("연동 양식의 본문 틀은 ERP 머리표·명세표 조각만 가질 수 있습니다.")
        if len(p.get("title") or "") > 50:
            raise Invalid(f"조각 {no}의 제목은 50자까지입니다.")
        fields = p.get("fields") or []
        if src == "ERP" or kind == "자유 본문":
            if fields:
                raise Invalid(f"조각 {no}({kind}, {src})에는 입력 칸을 둘 수 없습니다.")
            continue
        if not fields:
            raise Invalid(f"조각 {no}({kind})에는 입력 칸이 하나 이상 있어야 합니다.")
        if kind == "명세표":
            rmax = p.get("row_max") or spec_max
            rmin = p.get("row_min") if p.get("row_min") is not None else 1
            if rmax > spec_max:
                raise Invalid(f"조각 {no}의 최대 행({rmax})은 환경설정 fm.spec_row_max({spec_max})를 넘을 수 없습니다.")
            if rmin < 0 or rmin > rmax:
                raise Invalid(f"조각 {no}의 행 수 범위가 맞지 않습니다.")
        keys: set[str] = set()
        for fno, f in enumerate(fields, start=1):
            key = f.get("key") or ""
            if not FIELD_KEY_RE.match(key):
                raise Invalid(f"조각 {no}의 칸 키 '{key}'은(는) 영문으로 시작하는 영문·숫자·_ 30자 이내여야 합니다.")
            if key in keys:
                raise Invalid(f"조각 {no}에 칸 키 '{key}'이(가) 두 번 있습니다(칸 키는 조각 안에서 유일).")
            keys.add(key)
            if not f.get("label") or len(f["label"]) > 30:
                raise Invalid(f"조각 {no}의 칸 '{key}'의 이름은 1~30자입니다.")
            if f.get("type") not in types:
                raise Invalid(f"조각 {no}의 칸 '{key}'의 형식 '{f.get('type')}'을(를) 알 수 없습니다.")
            if f["type"] == "코드":
                cm = f.get("code_major")
                if not cm or s.get(SyCodeMajor, cm) is None:
                    raise Invalid(f"조각 {no}의 칸 '{key}'은(는) 코드 대분류가 필요합니다.")
            if f.get("sum") and (kind != "명세표" or f["type"] not in NUMERIC):
                raise Invalid(f"칸 '{key}': 합계는 명세표의 숫자·금액 칸에만 둘 수 있습니다.")
            if f.get("calc_expr") and (kind != "명세표" or f["type"] not in NUMERIC):
                raise Invalid(f"칸 '{key}': 계산식은 명세표의 숫자·금액 칸에만 둘 수 있습니다.")
            if f.get("amount"):
                amount_fields += 1
                if f["type"] not in NUMERIC or (kind == "명세표" and not f.get("sum")):
                    raise Invalid(f"칸 '{key}': 결재 금액 칸은 숫자·금액 칸이고, 명세표에서는 합계 칸이어야 합니다.")
        for f in fields:
            if f.get("calc_expr"):
                try:
                    names = calc_names(f["calc_expr"])
                except CalcError as e:
                    raise Invalid(f"칸 '{f['key']}'의 계산식: {e}") from None
                if f["key"] in names or not names <= keys:
                    raise Invalid(f"칸 '{f['key']}'의 계산식은 같은 조각의 다른 칸 키만 쓸 수 있습니다.")
    if amount_fields > 1:
        raise Invalid("결재 금액 칸은 본문 틀 안에서 하나만 둘 수 있습니다.")


def _check_amount_src(amount_src: str | None, tpl: dict, kind_name: str) -> None:
    """양식의 `amount_src`가 틀의 칸을 가리키는지(7.1절 결재 금액)."""
    if amount_src is None:
        return
    if kind_name == KIND_ERP:
        if amount_src != "erp":
            raise Invalid("연동 양식의 결재 금액 칸은 erp입니다.")
        return
    m = re.match(r"^body:(\d+):([A-Za-z0-9_]+)(:sum)?$", amount_src)
    if not m:
        raise Invalid("결재 금액 칸은 body:{조각}:{칸 키}:sum 또는 body:{조각}:{칸 키} 꼴이어야 합니다.")
    part = next((p for p in tpl["parts"] if p["part_no"] == int(m.group(1))), None)
    fld = next((f for f in (part["fields"] if part else []) if f["key"] == m.group(2)), None)
    if part is None or fld is None or fld["type"] not in NUMERIC:
        raise Invalid(f"결재 금액 칸 '{amount_src}'이(가) 본문 틀의 숫자·금액 칸이 아닙니다.")
    if m.group(3):
        if part["kind"] != "명세표" or not fld["sum"]:
            raise Invalid(f"결재 금액 칸 '{amount_src}': 명세표의 합계 칸이어야 합니다.")
    elif part["kind"] != "머리표":
        raise Invalid(f"결재 금액 칸 '{amount_src}': 머리표의 칸이어야 합니다.")


def tpl_new_rev(tpl_cd: str, parts: list[dict], *, user_seq: int | None = None, tpl_name: str | None = None,
                tpl_kind: str | None = None, remark: str | None = None, session: Session | None = None) -> dict:
    """본문 틀의 새 판(6.3절 "판마다 한 행"). 처음이면 판 1. 지금 판을 `current_yn` 0으로 내리고 새 판을 1로 올리며,
    그 틀을 쓰는 양식의 `tpl_seq`를 새 판으로 옮긴다("지금 판은 같은 `tpl_cd`에서 하나"를 이 처리가 지킨다).
    `parts` 한 조각: `{kind, title?, src?, required?, head_cols?, row_min?, row_max?, sum?, help_text?, fields:[{key, label, type,
    required?, max_len?, decimals?, code_major?, sum?, calc_expr?, amount?, width?, default_value?, help_text?}]}`. 조각 번호는 순서.
    양식의 `amount_src`가 새 판에서 깨지면 Conflict. 돌려주는 값은 `tpl_get` 모양."""
    s = _s(session)
    if not re.match(r"^[A-Z][A-Z0-9_]{1,29}$", tpl_cd or ""):
        raise Invalid("틀 코드는 영문 대문자로 시작하는 영문 대문자·숫자·_ 2~30자입니다.")
    cur = s.scalars(select(FmBodyTpl).where(FmBodyTpl.tpl_cd == tpl_cd, FmBodyTpl.current_yn == True)).first()  # noqa: E712
    if cur is None:
        if not tpl_kind or not tpl_name:
            raise Invalid("새 본문 틀은 종류와 이름이 필요합니다.")
        kind_name = tpl_kind
    else:
        kind_name = code_name(cur.tpl_kind, session=s)
        if tpl_kind and tpl_kind != kind_name:
            raise Conflict("본문 틀의 종류는 바꿀 수 없습니다.")
    name = tpl_name or cur.tpl_name
    if not name or len(name) > 50:
        raise Invalid("틀 이름은 1~50자입니다.")
    _check_tpl_spec(s, kind_name, parts)
    rev = (s.scalar(select(func.max(FmBodyTpl.tpl_rev)).where(FmBodyTpl.tpl_cd == tpl_cd)) or 0) + 1
    # 이 틀을 쓰는 양식의 결재 금액 칸이 새 판에서도 맞아야 한다
    draft_tpl = _spec_as_tpl(parts)
    users = s.scalars(select(FmForm).join(FmBodyTpl, FmBodyTpl.tpl_seq == FmForm.tpl_seq).where(FmBodyTpl.tpl_cd == tpl_cd)).all()
    for f in users:
        try:
            _check_amount_src(f.amount_src, draft_tpl, kind_name)
        except Invalid as e:
            raise Conflict(f"양식 '{f.form_name}'의 결재 금액 칸이 새 판에서 맞지 않습니다: {e.message}") from None
    if cur is not None:
        cur.current_yn = False
        s.flush()
    t = FmBodyTpl(tpl_cd=tpl_cd, tpl_rev=rev, tpl_name=name, tpl_kind=code("2501", kind_name, session=s), current_yn=True,
                  use_yn=True, remark=remark if remark is not None else (cur.remark if cur else None))
    s.add(t)
    s.flush()
    for pno, p in enumerate(parts, start=1):
        kind = p["kind"]
        src = p.get("src") or ("입력" if kind_name == KIND_GENERAL else "ERP")
        is_spec_in = kind == "명세표" and src == "입력"
        s.add(FmBodyPart(
            tpl_seq=t.tpl_seq, part_no=pno, part_kind=code("2503", kind, session=s), part_title=p.get("title"), src=src,
            required_yn=bool(p.get("required")), head_cols=(p.get("head_cols") or 2) if kind == "머리표" and src == "입력" else None,
            row_min=(p.get("row_min") if p.get("row_min") is not None else 1) if is_spec_in else None,
            row_max=(p.get("row_max") or env_int("fm.spec_row_max", 100, session=s)) if is_spec_in else None,
            sum_yn=bool(p.get("sum")) if kind == "명세표" else False, help_text=p.get("help_text")))
        for fno, f in enumerate(p.get("fields") or [], start=1):
            s.add(FmBodyField(
                tpl_seq=t.tpl_seq, part_no=pno, field_no=fno, field_key=f["key"], label=f["label"],
                field_type=code("2504", f["type"], session=s), required_yn=bool(f.get("required")), max_len=f.get("max_len"),
                decimals=f.get("decimals"), code_major=f.get("code_major"), sum_yn=bool(f.get("sum")),
                calc_expr=f.get("calc_expr"), amount_yn=bool(f.get("amount")), width=f.get("width"),
                default_value=f.get("default_value"), help_text=f.get("help_text")))
    s.flush()
    for f in users:
        f.tpl_seq = t.tpl_seq  # fm_form.tpl_seq는 지금 판을 가리킨다
    s.flush()
    return tpl_get(t.tpl_seq, session=s)  # type: ignore[return-value]


def _spec_as_tpl(parts: list[dict]) -> dict:
    return {"parts": [{"part_no": i, "kind": p["kind"], "fields": [
        {"key": f["key"], "type": f["type"], "sum": bool(f.get("sum"))} for f in (p.get("fields") or [])]}
        for i, p in enumerate(parts, start=1)]}


# ================================================================ 양식 저장 (7.1절)


def _head_taken(s: Session, head: str, *, except_form: int | None = None) -> bool:
    """지금 머리와 이력의 머리 모두에서 유일(7.1절 번호 머리 '유일')."""
    q1 = select(FmForm.form_seq).where(FmForm.no_head == head)
    q2 = select(FmNoHeadHist.hist_seq).where(FmNoHeadHist.no_head == head)
    if except_form is not None:
        q1, q2 = q1.where(FmForm.form_seq != except_form), q2.where(FmNoHeadHist.form_seq != except_form)
    return s.scalars(q1).first() is not None or s.scalars(q2).first() is not None


def _check_head_format(s: Session, head: str) -> None:
    pattern = env("fm.no_head_pattern", r"^[A-Z0-9]{2,10}$", session=s)
    if not isinstance(head, str) or not re.match(pattern, head):
        raise Invalid("번호 머리는 영문 대문자·숫자 2~10자여야 합니다.")


def _grade_code(s: Session, v: Any) -> str:
    if isinstance(v, str) and re.fullmatch(r"\d{7}", v):
        if code_name(v, session=s) is None or not v.startswith("1508"):
            raise Invalid("기본 등급을 알 수 없습니다.")
        return v
    try:
        return code("1508", str(v), session=s)
    except LookupError:
        raise Invalid("기본 등급을 알 수 없습니다.") from None


def _check_title_tpl(t: str, kind_name: str) -> None:
    if not t or len(t) > 200:
        raise Invalid("제목 틀은 1~200자입니다.")
    bad = set(re.findall(r"\{(\w+)\}", t)) - TITLE_PLACEHOLDERS
    if bad:
        raise Invalid(f"제목 틀에 쓸 수 없는 자리표시자가 있습니다: {', '.join(sorted(bad))}")
    if kind_name == KIND_ERP and "{erp_title}" not in t:
        raise Invalid("연동 양식의 제목 틀에는 {erp_title}이 있어야 합니다.")


def _set_scope(s: Session, form_seq: int, scope: Iterable[dict] | None) -> None:
    s.execute(delete(FmFormScope).where(FmFormScope.form_seq == form_seq))
    s.flush()
    seen: set[str] = set()
    for r in scope or []:
        cd = r.get("dept_cd")
        if not cd or dept_get(cd, session=s) is None:
            raise Invalid(f"사용 범위의 부서 '{cd}'을(를) 찾을 수 없습니다.")
        if cd in seen:
            raise Invalid(f"사용 범위에 부서 '{cd}'이(가) 두 번 있습니다.")
        seen.add(cd)
        s.add(FmFormScope(form_seq=form_seq, dept_cd=cd, include_sub=bool(r.get("include_sub"))))
    s.flush()


def form_save(data: dict, *, user_seq: int, form_seq: int | None = None, system: bool = False, since: date | None = None,
              session: Session | None = None) -> dict:
    """양식 만들기(`form_seq` 없음)·고치기(7.1절).

    `data`: `form_cd`(만들 때만), `form_name`, `form_kind`(`일반`·`연동`, 만들 때만), `tpl_cd`, `no_head`(만들 때만. 바꾸려면
    `form_change_no_head`), `default_grade`, `retain_years`, `title_tpl`, `title_editable`, `edit_scope`(고정·더하기만·자유),
    `amount_src`, `allow_copy`, `draft_all`, `scope[{dept_cd, include_sub}]`, `quick_yn`, `quick_order`, `guide_text`, `seal_seq`,
    `sort_order`, `remark`, `phase`, `use_yn`.
    화면에서는 일반 양식만 만든다(`system=False`면 연동 양식은 Forbidden). seed가 `system=True`로 연동 양식을 넣는다.
    만들 때 번호 머리 이력의 첫 행이 생긴다(`since`가 시작일, 기본 오늘). 돌려주는 값은 `form_get` 모양."""
    s = _s(session)
    creating = form_seq is None
    f = None if creating else _must(s, form_seq)  # type: ignore[arg-type]
    d = dict(data)

    if creating:
        for k in ("form_cd", "form_name", "form_kind", "tpl_cd", "no_head", "title_tpl", "edit_scope"):
            if not d.get(k):
                raise Invalid(f"{k}은(는) 필수입니다.")
        kind_name = d["form_kind"]
        if kind_name not in (KIND_GENERAL, KIND_ERP):
            raise Invalid("양식 종류는 일반 또는 연동입니다.")
        if kind_name == KIND_ERP and not system:
            raise Forbidden("연동 양식은 화면에서 만들 수 없습니다.")
        if not FORM_CD_RE.match(d["form_cd"]):
            raise Invalid("양식코드는 영문 대문자로 시작하는 영문 대문자·숫자·_ 2~20자입니다.")
        if s.scalars(select(FmForm.form_seq).where(FmForm.form_cd == d["form_cd"])).first() is not None:
            raise Conflict(f"양식코드 '{d['form_cd']}'은(는) 이미 있습니다.")
        _check_head_format(s, d["no_head"])
        if _head_taken(s, d["no_head"]):
            raise Conflict(f"번호 머리 '{d['no_head']}'은(는) 다른 양식이 쓰고 있거나 쓴 적이 있습니다.")
    else:
        kind_name = code_name(f.form_kind, session=s)  # type: ignore[union-attr]
        for k, cur in (("form_cd", f.form_cd), ("form_kind", kind_name), ("no_head", f.no_head)):  # type: ignore[union-attr]
            if k in d and d[k] != cur:
                msg = {"form_cd": "양식코드는 저장 뒤 바꿀 수 없습니다.", "form_kind": "양식 종류는 저장 뒤 바꿀 수 없습니다.",
                       "no_head": "번호 머리는 [번호 머리 바꾸기]로만 바꿉니다."}[k]
                raise Conflict(msg)

    name = d.get("form_name", f.form_name if f else None)
    if not name or len(name) > 50:
        raise Invalid("양식 이름은 1~50자입니다.")
    if kind_name == KIND_ERP and not name.endswith("(연동)"):
        raise Invalid("연동 양식의 이름은 '(연동)'으로 끝나야 합니다.")
    if kind_name == KIND_GENERAL and name.endswith("(연동)"):
        raise Invalid("일반 양식의 이름은 '(연동)'으로 끝날 수 없습니다.")

    # 본문 틀: 같은 양식종류의 틀만
    tpl_cd = d.get("tpl_cd")
    if tpl_cd is None:
        tpl = s.get(FmBodyTpl, f.tpl_seq)  # type: ignore[union-attr]
    else:
        tpl = s.scalars(select(FmBodyTpl).where(FmBodyTpl.tpl_cd == tpl_cd, FmBodyTpl.current_yn == True)).first()  # noqa: E712
        if tpl is None:
            raise Invalid(f"본문 틀 '{tpl_cd}'을(를) 찾을 수 없습니다.")
    if code_name(tpl.tpl_kind, session=s) != kind_name:
        raise Invalid("양식과 같은 종류의 본문 틀만 고를 수 있습니다.")
    tpl_def = _tpl_dict(s, tpl)

    title_tpl = d.get("title_tpl", f.title_tpl if f else None)
    _check_title_tpl(title_tpl, kind_name)
    scope_name = d.get("edit_scope") or code_name(f.edit_scope, session=s)  # type: ignore[union-attr]
    try:
        edit_scope = code("2505", scope_name, session=s)
    except LookupError:
        raise Invalid("결재선 수정 범위는 고정·더하기만·자유입니다.") from None
    amount_src = d["amount_src"] if "amount_src" in d else (f.amount_src if f else None)
    _check_amount_src(amount_src, tpl_def, kind_name)

    ry = d["retain_years"] if "retain_years" in d else (f.retain_years if f else None)
    if ry is not None:
        floor = env_int("sy.doc_retain_years", 10, session=s)
        if isinstance(ry, bool) or not isinstance(ry, int) or ry < 1 or ry > 99:
            raise Invalid("보존 연한은 1~99(99 = 영구)입니다.")
        if ry != 99 and ry < floor:
            raise Invalid(f"보존 연한은 환경설정 sy.doc_retain_years({floor}년)보다 짧게 둘 수 없습니다.")

    seal_seq = d["seal_seq"] if "seal_seq" in d else (f.seal_seq if f else None)
    if seal_seq is not None:
        if kind_name == KIND_ERP:
            raise Invalid("직인은 일반 양식만 둘 수 있습니다.")
        if s.get(FmSeal, seal_seq) is None:
            raise Invalid("직인을 찾을 수 없습니다.")

    erp = kind_name == KIND_ERP
    vals = dict(
        form_name=name, tpl_seq=tpl.tpl_seq,
        default_grade=_grade_code(s, d["default_grade"]) if "default_grade" in d or creating else f.default_grade,  # type: ignore[union-attr]
        retain_years=ry, title_tpl=title_tpl, title_editable=False if erp else bool(d.get("title_editable", f.title_editable if f else True)),
        edit_scope=edit_scope, amount_src=amount_src,
        allow_copy=False if erp else bool(d.get("allow_copy", f.allow_copy if f else True)),
        draft_all=bool(d.get("draft_all", f.draft_all if f else True)),
        quick_yn=bool(d.get("quick_yn", f.quick_yn if f else False)),
        quick_order=d["quick_order"] if "quick_order" in d else (f.quick_order if f else None),
        guide_text=d["guide_text"] if "guide_text" in d else (f.guide_text if f else None),
        seal_seq=seal_seq, phase=d.get("phase", f.phase if f else 1),
        sort_order=d.get("sort_order", f.sort_order if f else (s.scalar(select(func.max(FmForm.sort_order))) or 0) + 10),
        remark=d["remark"] if "remark" in d else (f.remark if f else None))
    if vals["phase"] not in (1, 2):
        raise Invalid("차수는 1 또는 2입니다.")
    if vals["guide_text"] and len(vals["guide_text"]) > 1000:
        raise Invalid("작성 안내는 1000자까지입니다.")

    if creating:
        f = FmForm(form_cd=d["form_cd"], form_kind=code("2501", kind_name, session=s), doc_type=code("2502", "BASIC", session=s),
                   use_yn=bool(d.get("use_yn", True)), no_head=d["no_head"], **vals)
        s.add(f)
        s.flush()
        s.add(FmNoHeadHist(form_seq=f.form_seq, no_head=f.no_head, valid_from=since or clock.today(), valid_to=None,
                           reason="양식 만들기", changed_by=user_seq))
    else:
        for k, v in vals.items():
            setattr(f, k, v)
    s.flush()
    if "scope" in d or creating:
        _set_scope(s, f.form_seq, d.get("scope"))
    if not creating and "use_yn" in d and bool(d["use_yn"]) != bool(f.use_yn):
        form_set_use(f.form_seq, bool(d["use_yn"]), session=s)
    return form_get(f.form_seq, session=s)  # type: ignore[return-value]


def form_set_use(form_seq: int, use: bool, *, session: Session | None = None) -> dict:
    """사용 켜기·끄기(7.1절 사용 여부). 끌 때: 진행 중 문서(03 `open`)가 있으면, 연동은 열린 작성 건(04 `drafts`)이 있어도 Conflict."""
    s = _s(session)
    f = _must(s, form_seq)
    use = bool(use)
    if not use and f.use_yn:
        u = form_usage(f.form_seq)
        if u["open"] > 0:
            raise Conflict(f"진행 중인 문서가 {u['open']}건 있어 '사용 안 함'으로 바꿀 수 없습니다.")
        if f.form_kind == code("2501", KIND_ERP, session=s) and u["drafts"] > 0:
            raise Conflict(f"열려 있는 연동 작성 건이 {u['drafts']}건 있어 '사용 안 함'으로 바꿀 수 없습니다.")
    f.use_yn = use
    s.flush()
    return form_get(f.form_seq, session=s)  # type: ignore[return-value]


def form_delete(form_seq: int, *, session: Session | None = None) -> None:
    """지우기(7.1절): 일반 양식이면서 문서가 한 번도 없을 때만. 연동 양식은 지우지 않는다. 결재선 규칙·전결 규정 행이 가리키면 Conflict."""
    s = _s(session)
    f = _must(s, form_seq)
    if f.form_kind == code("2501", KIND_ERP, session=s):
        raise Conflict("연동 양식은 지울 수 없습니다. '사용 안 함'으로 둡니다.")
    u = form_usage(f.form_seq)
    if u["total"] > 0:
        raise Conflict(f"문서가 {u['total']}건 있는 양식은 지울 수 없습니다. '사용 안 함'으로 둡니다.")
    if s.scalars(select(AlLineRule.rule_seq).where(AlLineRule.form_seq == f.form_seq)).first() is not None or \
            s.scalars(select(AlFinalRegRow.reg_seq).where(AlFinalRegRow.form_seq == f.form_seq)).first() is not None:
        raise Conflict("결재선 규칙이나 전결 규정이 이 양식을 쓰고 있어 지울 수 없습니다.")
    for model in (FmFormScope, FmUserQuickForm, FmNoHeadHist):
        s.execute(delete(model).where(model.form_seq == f.form_seq))
    s.flush()
    s.delete(f)
    s.flush()


def form_change_no_head(form_seq: int, new_head: str, reason: str, *, user_seq: int, on: date | None = None,
                        session: Session | None = None) -> dict:
    """번호 머리 바꾸기(7.1절, 기능권한 `FM.FORM.NOHEAD`는 화면이 건다). 지금 이력 행의 종료일 = 어제, 새 행 시작일 = 오늘.
    오늘부터 완료되는 문서가 새 머리를 받는다. 새 머리는 지금 머리·이력과 겹치지 않아야 한다. 하루에 한 번만 바꿀 수 있다."""
    s = _s(session)
    f = _must(s, form_seq)
    if not reason or not str(reason).strip():
        raise Invalid("번호 머리를 바꾸는 사유를 적어야 합니다.")
    if len(reason) > 200:
        raise Invalid("사유는 200자까지입니다.")
    _check_head_format(s, new_head)
    if new_head == f.no_head:
        raise Invalid("지금 번호 머리와 같습니다.")
    if _head_taken(s, new_head):
        raise Conflict(f"번호 머리 '{new_head}'은(는) 이미 쓰고 있거나 쓴 적이 있어 쓸 수 없습니다.")
    today = on or clock.today()
    cur = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == f.form_seq, FmNoHeadHist.valid_to == None)  # noqa: E711
                    .order_by(FmNoHeadHist.hist_seq.desc())).first()
    if cur is not None:
        if cur.valid_from >= today:
            raise Conflict("번호 머리는 하루에 한 번만 바꿀 수 있습니다.")
        cur.valid_to = date.fromordinal(today.toordinal() - 1)
    s.add(FmNoHeadHist(form_seq=f.form_seq, no_head=new_head, valid_from=today, valid_to=None, reason=reason.strip(),
                       changed_by=user_seq))
    f.no_head = new_head
    s.flush()
    return form_get(f.form_seq, session=s)  # type: ignore[return-value]


def form_quick_set(user_seq: int, form_seqs: list[int], *, session: Session | None = None) -> list[dict]:
    """개인 자주 쓰는 양식 저장(6.2절): 사람마다 `fm.quick_max`개까지, 사용 범위 안의 사용 중인 양식만."""
    s = _s(session)
    cap = env_int("fm.quick_max", 8, session=s)
    seqs = list(dict.fromkeys(form_seqs))
    if len(seqs) > cap:
        raise Invalid(f"자주 쓰는 양식은 {cap}개까지입니다.")
    allowed = {f.form_seq for f in _drafts_of(s, user_seq)}
    for q in seqs:
        if q not in allowed:
            raise Invalid("사용할 수 없는 양식은 자주 쓰는 양식에 넣을 수 없습니다.")
    s.execute(delete(FmUserQuickForm).where(FmUserQuickForm.user_seq == user_seq))
    s.flush()
    for i, q in enumerate(seqs, start=1):
        s.add(FmUserQuickForm(user_seq=user_seq, form_seq=q, sort_order=i))
    s.flush()
    return form_quick_list(user_seq, session=s)


# ================================================================ 직인 (7.10절, 구현은 `seal.py`)

from .seal import (  # noqa: E402,F401
    seal_can_use, seal_grant_add, seal_grant_revoke, seal_grant_update, seal_replace_image, seal_save, seal_set_forms, seal_set_use,
    seal_stage_image, seal_stamp,
)
