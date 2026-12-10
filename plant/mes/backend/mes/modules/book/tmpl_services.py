"""06 데이터북 템플릿 — MES 06 5.7절(06-07), 3.3절 견본, 4.3절·7.8절, 6.4절 `db_tmpl`·`db_tmpl_sec`, 8.2절 기능 권한.

화면 06-07이 쓰고, 뒤의 데이터북 조립(06-08, 7.8절)이 `tmpl_for`·`tmpl_get`으로 유효 템플릿과 목차 행을 가져간다. 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 커밋하지 않는다). 거절은 `plant_common.errors`의 `Invalid`(422)·`Conflict`(409)·`Forbidden`(403)·`NotFound`(404)다.
이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 개정 흐름(개정상태 01 `1510`)

5.7절 화면에는 [검토 요청]이 없다. 작성 → [승인](`DB.TMPL.APPROVE`, 작성한 사람 아님) 유효 → [개정] 새 Rev 작성(앞 Rev는 계속 유효) → 새 Rev 승인 때 앞 Rev가 폐지.
(`검토`·`승인` 코드값은 쓰지 않는다. 승인은 곧바로 `유효`다.) [폐지]는 템플릿코드의 모든 개정을 `폐지`로. **작성이 아닌 개정은 고칠 수 없다**(규칙 ⑤와 7.8절:
이미 만든 데이터북은 만든 때의 Rev를 그대로 쓰므로 유효 개정을 고치면 안 된다). 그 개정을 쓰는 데이터북이 하나라도 있으면 상태와 무관하게 고칠 수도 지울 수도 없다.

## 목차 행 규칙(5.7절 시트·규칙 ③④, 3.1절 코드 6511·6513, 6.4절, 7.10절)

| 규칙 | 오류가 나는 칸 |
|---|---|
| 순번(`sec_no`)은 숫자 1~4자리(한 자리는 앞에 0을 붙여 `01` 꼴로 맞춘다), 한 템플릿 안에서 유일 | `sec_no` |
| 목차 항목 이름·요구(`6511`)·수집원천(`6513`) 필수 | `sec_name`·`req_kind`·`src_kind` |
| 해당없음 자동 판정(`na_rule`)은 `NA_RULES` 중 하나. `공정없음`은 수집 조건에 공정코드(`P90`)가 있어야 한다(7.10절 "수집 조건의 공정") | `na_rule`·`src_filter` |
| 순번 `01`은 `시스템생성` 표지·목차로 고정(요구 `필수`, 판정 `없음`)이고 반드시 있다(5.7절 규칙 ③) | `sec_no`·`src_kind`·`req_kind`·`na_rule` |
| 출력 순서(`print_order`)는 0 이상의 정수(비우면 순번 × 10) | `print_order` |

## 머리 규칙

템플릿 이름·시행일 필수, `Rev ≥ 1`은 개정 사유 필수(5.7절 머리 `★`). 적용 규칙(`apply_pjt_prefix`, 쉼표로 여럿)은 **다른 템플릿코드의 유효 개정**의 적용 규칙과
겹치면 저장·승인을 막는다(규칙 ④; 한쪽 머리가 다른 쪽 머리로 시작해도 겹친다).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound

from ..sy.services import Who, code, code_name, env, has_func
from .models import DbBook, DbTmpl, DbTmplSec

EDIT_FUNC, APPROVE_FUNC = "DB.TMPL.EDIT", "DB.TMPL.APPROVE"
NA_RULES = ("없음", "이음없음", "보수없음", "PWHT없음", "부적합없음", "원자재없음", "재료패스없음", "공정없음")  # 6.4절
HEAD_FIELDS = ("tmpl_name", "apply_pjt_prefix", "effective_date", "rev_reason", "remark")
SEC_FIELDS = ("sec_no", "sec_name", "req_kind", "src_kind", "src_filter", "na_rule", "guide_text", "print_order")
COVER_NO = "01"  # 시스템생성 표지·목차(5.7절 규칙 ③)


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _user() -> int | None:
    return ctxmod.current().user_seq


def _uid(who: Who, by: int | None) -> int | None:
    if by is not None:
        return by
    return getattr(who, "user_seq", None) if who is not None and not isinstance(who, int) else _user()


def status_name(t: DbTmpl, s: Session) -> str:
    return code_name(t.rev_status, session=s) or ""


def split_prefixes(text: str | None) -> list[str]:
    return [x.strip() for x in (text or "").replace(";", ",").split(",") if x.strip()]


def _need_func(who: Who, func_cd: str, s: Session, what: str) -> None:
    if who is not None and not has_func(who, func_cd, session=s):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


# ================================================================ 읽기 (06-08이 쓴다)


def secs_of(tmpl_seq: int, s: Session) -> list[DbTmplSec]:
    """목차 행을 순번 순으로."""
    return list(s.scalars(select(DbTmplSec).where(DbTmplSec.tmpl_seq == tmpl_seq).order_by(DbTmplSec.sec_no)))


def books_using(tmpl_seq: int, s: Session) -> int:
    """이 개정(`tmpl_seq`)으로 만든 데이터북 수(무효 포함: 기록이 남아 있다)."""
    return s.scalar(select(func.count()).select_from(DbBook).where(DbBook.tmpl_seq == tmpl_seq)) or 0


def _sec_dict(x: DbTmplSec, s: Session) -> dict:
    return {"sec_no": x.sec_no, "sec_name": x.sec_name, "req_kind": x.req_kind, "req_kind_name": code_name(x.req_kind, session=s),
            "src_kind": x.src_kind, "src_kind_name": code_name(x.src_kind, session=s), "src_filter": x.src_filter, "na_rule": x.na_rule,
            "guide_text": x.guide_text, "print_order": x.print_order}


def _tmpl_dict(t: DbTmpl, s: Session) -> dict:
    return {"tmpl_seq": t.tmpl_seq, "tmpl_cd": t.tmpl_cd, "rev_no": t.rev_no, "tmpl_name": t.tmpl_name, "rev_status": t.rev_status,
            "rev_status_name": status_name(t, s), "apply_pjt_prefix": t.apply_pjt_prefix, "effective_date": t.effective_date,
            "approved_by": t.approved_by, "approved_at": t.approved_at, "rev_reason": t.rev_reason, "remark": t.remark,
            "secs": [_sec_dict(x, s) for x in secs_of(t.tmpl_seq, s)]}


def tmpl_get(tmpl_seq: int, *, session: Session | None = None) -> dict | None:
    """개정 하나(상태와 무관, 이미 만든 데이터북이 가리키는 옛 Rev도)의 머리와 목차 행. 없으면 `None`.

    돌려주는 것: `tmpl_seq, tmpl_cd, rev_no, tmpl_name, rev_status, rev_status_name, apply_pjt_prefix, effective_date, approved_by(사용자 키),
    approved_at, rev_reason, remark, secs`. `secs`는 순번 순이고 행마다 `sec_no, sec_name, req_kind(코드값)·req_kind_name, src_kind·src_kind_name,
    src_filter, na_rule, guide_text, print_order`다."""
    s = _s(session)
    t = s.get(DbTmpl, tmpl_seq)
    return _tmpl_dict(t, s) if t is not None else None


def _valid_revs(s: Session) -> list[DbTmpl]:
    return list(s.scalars(select(DbTmpl).where(DbTmpl.rev_status == code("1510", "유효", session=s)).order_by(DbTmpl.tmpl_cd)))


def tmpl_for(tmpl_cd: str | None = None, at: date | None = None, *, pjt_no: str | None = None, session: Session | None = None) -> dict | None:
    """유효 템플릿의 머리와 목차 행(`tmpl_get`과 같은 모양). 없으면 `None`. 7.8절 "템플릿 고르기".

    - `tmpl_cd`를 주면 그 코드의 유효 개정.
    - 안 주면: `pjt_no`가 있고 유효 템플릿의 적용 규칙(머리)에 맞으면 그 템플릿(여럿이면 머리가 가장 긴 것), 아니면 환경설정 `db.default_tmpl`의 유효 개정.
    - `at`을 주면 시행일이 그 날짜 이하인 것만(안 주면 시행일을 보지 않는다 — 승인으로 앞 Rev가 폐지되므로 시행일 전의 새 Rev만 남을 수 있다)."""
    s = _s(session)
    revs = _valid_revs(s)
    if at is not None:
        revs = [r for r in revs if r.effective_date <= at]
    pick: DbTmpl | None = None
    if tmpl_cd:
        pick = next((r for r in revs if r.tmpl_cd == tmpl_cd), None)
    else:
        if pjt_no:
            best = 0
            for r in revs:
                for p in split_prefixes(r.apply_pjt_prefix):
                    if pjt_no.startswith(p) and len(p) > best:
                        best, pick = len(p), r
        if pick is None:
            dflt = (env("db.default_tmpl", None, session=s) or "").strip()
            pick = next((r for r in revs if r.tmpl_cd == dflt), None) if dflt else None
    return _tmpl_dict(pick, s) if pick is not None else None


# ================================================================ 검사


def _prefix_clash(s: Session, tmpl_cd: str, prefixes: list[str]) -> str | None:
    """다른 템플릿코드의 유효 개정과 적용 규칙이 겹치면 그 코드를 돌려준다(5.7절 규칙 ④)."""
    if not prefixes:
        return None
    for r in _valid_revs(s):
        if r.tmpl_cd == tmpl_cd:
            continue
        for q in split_prefixes(r.apply_pjt_prefix):
            if any(p.startswith(q) or q.startswith(p) for p in prefixes):
                return r.tmpl_cd
    return None


def _check_head(s: Session, h: dict, rev_no: int, tmpl_cd: str, errs: Errors) -> None:
    if not (h.get("tmpl_name") or "").strip():
        errs.add("head", None, "tmpl_name", "템플릿 이름은 필수 항목입니다.")
    elif len(h["tmpl_name"].strip()) > 100:
        errs.add("head", None, "tmpl_name", "템플릿 이름은 100자까지입니다.")
    if not h.get("effective_date"):
        errs.add("head", None, "effective_date", "시행일은 필수 항목입니다.")
    if rev_no >= 1 and not (h.get("rev_reason") or "").strip():
        errs.add("head", None, "rev_reason", "개정 사유는 Rev.1부터 필수 항목입니다.")
    if len(h.get("rev_reason") or "") > 500:
        errs.add("head", None, "rev_reason", "개정 사유는 500자까지입니다.")
    pre = (h.get("apply_pjt_prefix") or "")
    if len(pre) > 200:
        errs.add("head", None, "apply_pjt_prefix", "적용 규칙은 200자까지입니다.")
    clash = _prefix_clash(s, tmpl_cd, split_prefixes(pre))
    if clash:
        errs.add("head", None, "apply_pjt_prefix", f"적용 규칙이 유효 템플릿 {clash}의 적용 규칙과 겹칩니다.")


def _norm_no(v: Any) -> str | None:
    t = str(v).strip() if v is not None else ""
    if not t.isdigit() or len(t) > 4 or int(t) < 1:
        return None
    return t.zfill(2)


def _check_sec(s: Session, a: dict, errs: Errors, row: int | None, block: str = "secs") -> None:
    if _norm_no(a.get("sec_no")) is None:
        errs.add(block, row, "sec_no", "순번은 1~4자리 숫자여야 합니다(예: 01).")
    if not (a.get("sec_name") or "").strip():
        errs.add(block, row, "sec_name", "목차 항목 이름은 필수 항목입니다.")
    elif len(a["sec_name"].strip()) > 100:
        errs.add(block, row, "sec_name", "목차 항목 이름은 100자까지입니다.")
    for col, major, label in (("req_kind", "6511", "요구"), ("src_kind", "6513", "수집원천")):
        v = a.get(col)
        if not v or not str(v).startswith(major) or code_name(v, session=s) is None:
            errs.add(block, row, col, f"{label}이(가) 올바르지 않습니다.")
    na = a.get("na_rule") or "없음"
    if na not in NA_RULES:
        errs.add(block, row, "na_rule", f"해당없음 자동 판정은 {', '.join(NA_RULES)} 중 하나여야 합니다.")
    if na == "공정없음" and not (a.get("src_filter") or "").strip():
        errs.add(block, row, "src_filter", "'공정없음' 판정은 수집 조건에 공정코드(예 P90)가 있어야 합니다.")
    if len(a.get("src_filter") or "") > 100:
        errs.add(block, row, "src_filter", "수집 조건은 100자까지입니다.")
    if len(a.get("guide_text") or "") > 200:
        errs.add(block, row, "guide_text", "안내 글은 200자까지입니다.")
    po = a.get("print_order")
    if po not in (None, ""):
        try:
            bad = int(po) < 0
        except (TypeError, ValueError):
            bad = True
        if bad:
            errs.add(block, row, "print_order", "출력 순서는 0 이상의 정수여야 합니다.")


def _check_cover(s: Session, secs: list[dict], errs: Errors, *, need_cover: bool) -> None:
    """순번 01 = 시스템생성 표지·목차(규칙 ③). 저장 중에는 01 행이 있을 때만 모양을 보고, 승인 때는 01 행이 있어야 한다."""
    cover = next((a for a in secs if _norm_no(a.get("sec_no")) == COVER_NO), None)
    if cover is None:
        if need_cover:
            errs.add("secs", None, "sec_no", "순번 01(시스템생성 표지·목차)이 있어야 합니다.")
        return
    if not cover.get("src_kind") or code_name(cover["src_kind"], session=s) != "시스템생성":
        errs.add("secs", cover.get("_row"), "src_kind", "순번 01은 수집원천 '시스템생성'으로 고정입니다.")
    if cover.get("req_kind") and code_name(cover["req_kind"], session=s) != "필수":
        errs.add("secs", cover.get("_row"), "req_kind", "순번 01(표지·목차)의 요구는 '필수'로 고정입니다.")
    if (cover.get("na_rule") or "없음") != "없음":
        errs.add("secs", cover.get("_row"), "na_rule", "순번 01(표지·목차)에는 해당없음 자동 판정을 둘 수 없습니다.")


def _norm_sec(a: dict) -> dict:
    out = {k: a.get(k) for k in SEC_FIELDS}
    out["sec_no"] = _norm_no(a.get("sec_no")) or str(a.get("sec_no") or "").strip()
    for k in ("sec_name", "src_filter", "guide_text"):
        out[k] = (out.get(k) or "").strip() or None
    out["na_rule"] = (out.get("na_rule") or "").strip() or "없음"
    out["print_order"] = int(out["print_order"]) if out.get("print_order") not in (None, "") else (int(out["sec_no"]) * 10 if out["sec_no"].isdigit() else 0)
    out["req_kind"] = out.get("req_kind") or None
    out["src_kind"] = out.get("src_kind") or None
    return out


def _sec_row(x: DbTmplSec) -> dict:
    return {k: getattr(x, k) for k in SEC_FIELDS}


def validate_all(s: Session, t: DbTmpl) -> None:
    """승인 때 저장된 템플릿 전체를 다시 검사한다(그 사이 다른 템플릿이 유효가 되어 적용 규칙이 겹칠 수 있다)."""
    errs = Errors()
    _check_head(s, {k: getattr(t, k) for k in HEAD_FIELDS}, t.rev_no, t.tmpl_cd, errs)
    secs = [_sec_row(x) for x in secs_of(t.tmpl_seq, s)]
    for i, a in enumerate(secs):
        _check_sec(s, a, errs, i)
    _check_cover(s, secs, errs, need_cover=True)
    errs.raise_if_any()


# ================================================================ 저장


def _editable(t: DbTmpl, s: Session) -> None:
    st = status_name(t, s)
    if books_using(t.tmpl_seq, s):
        raise Conflict("이 개정으로 만든 데이터북이 있어 고칠 수 없습니다. [개정]으로 새 Rev를 만드십시오.")
    if st != "작성":
        raise Conflict(f"'{st}' 상태의 템플릿은 고칠 수 없습니다. [개정]으로 새 Rev를 만드십시오." if st == "유효" else
                       f"'{st}' 상태의 템플릿은 고칠 수 없습니다(작성 상태만 고칠 수 있습니다).")


def tmpl_save(tmpl_seq: int | None, head: dict, sec_ops: list[dict] | None = None, *, tmpl_cd: str | None = None,
              session: Session | None = None) -> DbTmpl:
    """템플릿 저장(5.7절). `tmpl_seq` 없음 = 새 템플릿(`tmpl_cd` 필수, Rev 0, 작성). 있으면 `작성` 개정만 고친다(409).

    `head`: `HEAD_FIELDS`. `sec_ops`: 목차 행의 바뀐 것 — `_state` `A`(새 행) | `U`(`sec_no`로 찾는다. 순번은 바꾸지 못한다) | `D`(`sec_no`), 칸은 `SEC_FIELDS`.
    바뀐 행은 기존 행에 합쳐 전체를 검사한다. 오류 행 번호는 `sec_ops`의 순서다(기존 행만의 문제는 `row` 없이 낸다)."""
    s = _s(session)
    ops = [o for o in (sec_ops or []) if o.get("_state") in ("A", "U", "D")]
    if tmpl_seq:
        t = s.get(DbTmpl, tmpl_seq)
        if t is None:
            raise NotFound("이미 지워졌거나 없는 템플릿입니다. 다시 조회하십시오.")
        _editable(t, s)
        merged = {k: head.get(k, getattr(t, k)) for k in HEAD_FIELDS}
        cd, rev = t.tmpl_cd, t.rev_no
    else:
        t = None
        cd = (tmpl_cd or "").strip()
        if not cd:
            raise Invalid("템플릿 코드는 필수 항목입니다.", [])
        if len(cd) > 20:
            raise Invalid("템플릿 코드는 20자까지입니다.", [])
        merged = {k: head.get(k) for k in HEAD_FIELDS}
        rev = 0
    errs = Errors()
    _check_head(s, merged, rev, cd, errs)
    existing = {x.sec_no: _sec_row(x) for x in secs_of(t.tmpl_seq, s)} if t else {}
    final: dict[str, tuple[int | None, dict]] = {k: (None, v) for k, v in existing.items()}  # 순번 → (op 행 번호, 값)
    for i, o in enumerate(ops):
        st = o["_state"]
        no = _norm_no(o.get("sec_no"))
        if st == "A":
            n = _norm_sec(o)
            if no is not None and no in final:
                errs.add("secs", i, "sec_no", f"순번 {no}이(가) 겹칩니다.")
            elif no is not None:
                final[no] = (i, n)
            else:
                _check_sec(s, n, errs, i)  # 순번 오류를 낸다
        elif no is None or no not in existing:
            errs.add("secs", i, "sec_no", "이미 지워졌거나 없는 목차 행입니다. 다시 조회하십시오.")
        elif st == "D":
            final.pop(no, None)
        else:
            final[no] = (i, _norm_sec({**existing[no], **{k: o.get(k) for k in SEC_FIELDS if k in o and k != "sec_no"}, "sec_no": no}))
    check_rows = []
    for key, (i, a) in final.items():
        if i is not None:
            _check_sec(s, a, errs, i)
        check_rows.append({**a, "_row": i})
    _check_cover(s, check_rows, errs, need_cover=False)
    errs.raise_if_any()
    if t is None:
        if s.scalars(select(DbTmpl.tmpl_seq).where(DbTmpl.tmpl_cd == cd)).first() is not None:
            raise Conflict(f"이미 있는 템플릿 코드입니다: {cd}")
        t = DbTmpl(tmpl_cd=cd, rev_no=0, rev_status=code("1510", "작성", session=s), tmpl_name="", effective_date=merged["effective_date"])
        s.add(t)
    t.tmpl_name = merged["tmpl_name"].strip()
    t.apply_pjt_prefix = ",".join(split_prefixes(merged.get("apply_pjt_prefix"))) or None
    t.effective_date = merged["effective_date"]
    for k in ("rev_reason", "remark"):
        setattr(t, k, (merged.get(k) or "").strip() or None)
    s.flush()
    for o in ops:  # 지우기 먼저, 그다음 고치기·넣기
        if o["_state"] == "D" and (_norm_no(o.get("sec_no")) or "") in existing:
            s.delete(s.get(DbTmplSec, (t.tmpl_seq, _norm_no(o["sec_no"]))))
    s.flush()
    for no, (i, a) in final.items():
        if i is None:
            continue
        row = s.get(DbTmplSec, (t.tmpl_seq, no))
        if row is None:
            s.add(DbTmplSec(tmpl_seq=t.tmpl_seq, **a))
        else:
            for k in SEC_FIELDS:
                setattr(row, k, a[k])
        s.flush()
    return t


def tmpl_delete(tmpl_seq: int, *, session: Session | None = None) -> None:
    """작성 중인 개정을 지운다(목차 행도). 작성이 아니거나 그 개정으로 만든 데이터북이 있으면 409. 화면에는 버튼이 없다(5.7절)."""
    s = _s(session)
    t = s.get(DbTmpl, tmpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _editable(t, s)
    for x in secs_of(tmpl_seq, s):
        s.delete(x)
    s.flush()
    s.delete(t)
    s.flush()


# ================================================================ 개정 흐름


def tmpl_approve(tmpl_seq: int, who: Who = None, *, by: int | None = None, session: Session | None = None) -> DbTmpl:
    """[승인]: `작성` → `유효`. 기능 `DB.TMPL.APPROVE`, 작성한 사람은 승인하지 못한다(403, 규칙 ②). 전체를 다시 검사한다.
    같은 템플릿코드의 앞 유효 개정은 같은 트랜잭션에서 `폐지`한다(규칙 ①). 이미 만든 데이터북은 건드리지 않는다(규칙 ⑤)."""
    s = _s(session)
    t = s.get(DbTmpl, tmpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _need_func(who, APPROVE_FUNC, s, "승인")
    if status_name(t, s) != "작성":
        raise Conflict(f"'작성' 상태의 템플릿만 승인할 수 있습니다(지금 {status_name(t, s)}).")
    user = _uid(who, by)
    if user and user == t.created_by:
        raise Forbidden("작성한 사람은 승인할 수 없습니다.")
    validate_all(s, t)
    valid, dead = code("1510", "유효", session=s), code("1510", "폐지", session=s)
    for old in s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == t.tmpl_cd, DbTmpl.rev_status == valid, DbTmpl.tmpl_seq != t.tmpl_seq)):
        old.rev_status = dead
    t.rev_status = valid
    t.approved_by, t.approved_at = user or 0, clock.now()
    s.flush()
    return t


def tmpl_revise(tmpl_seq: int, rev_reason: str, *, session: Session | None = None) -> DbTmpl:
    """[개정]: 유효 개정을 복사해 새 Rev(앞 Rev + 1, `작성`)를 만든다. 앞 Rev는 새 Rev가 승인될 때까지 유효하다.
    개정 사유 필수(422). 유효가 아닌 개정(409)이나 진행 중인 개정(작성)이 이미 있으면(409) 만들 수 없다."""
    s = _s(session)
    src = s.get(DbTmpl, tmpl_seq)
    if src is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    if status_name(src, s) != "유효":
        raise Conflict("유효한 개정에서만 새 Rev를 만들 수 있습니다.")
    if not (rev_reason or "").strip():
        raise Invalid("개정 사유를 적으십시오.", [])
    if s.scalars(select(DbTmpl.tmpl_seq).where(DbTmpl.tmpl_cd == src.tmpl_cd, DbTmpl.rev_status == code("1510", "작성", session=s))).first() is not None:
        raise Conflict("진행 중인 개정이 있습니다. 끝낸 뒤 새 Rev를 만드십시오.")
    top = max(s.scalars(select(DbTmpl.rev_no).where(DbTmpl.tmpl_cd == src.tmpl_cd)))
    new = DbTmpl(tmpl_cd=src.tmpl_cd, tmpl_name=src.tmpl_name, rev_no=top + 1, rev_status=code("1510", "작성", session=s),
                 apply_pjt_prefix=src.apply_pjt_prefix, effective_date=max(src.effective_date, clock.now().date()),
                 rev_reason=rev_reason.strip()[:500], remark=src.remark)
    s.add(new)
    s.flush()
    _copy_secs(s, src.tmpl_seq, new.tmpl_seq)
    return new


def _copy_secs(s: Session, src_seq: int, dst_seq: int) -> None:
    for x in secs_of(src_seq, s):
        s.add(DbTmplSec(tmpl_seq=dst_seq, **_sec_row(x)))
    s.flush()


def tmpl_copy(tmpl_seq: int, new_cd: str, new_name: str | None = None, *, session: Session | None = None) -> DbTmpl:
    """[복사]: 목차 행까지 새 템플릿 코드의 Rev 0(`작성`)으로 복사한다. 적용 규칙은 복사하지 않는다(규칙 ④: 유효 템플릿과 겹치지 않게 사람이 넣는다).
    이미 있는 코드는 409."""
    s = _s(session)
    src = s.get(DbTmpl, tmpl_seq)
    if src is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    cd = (new_cd or "").strip()
    if not cd or len(cd) > 20:
        raise Invalid("새 템플릿 코드를 20자 이내로 넣으십시오.", [])
    if s.scalars(select(DbTmpl.tmpl_seq).where(DbTmpl.tmpl_cd == cd)).first() is not None:
        raise Conflict(f"이미 있는 템플릿 코드입니다: {cd}")
    new = DbTmpl(tmpl_cd=cd, tmpl_name=(new_name or src.tmpl_name).strip(), rev_no=0, rev_status=code("1510", "작성", session=s),
                 apply_pjt_prefix=None, effective_date=max(src.effective_date, clock.now().date()), remark=src.remark)
    s.add(new)
    s.flush()
    _copy_secs(s, src.tmpl_seq, new.tmpl_seq)
    return new


def tmpl_retire(tmpl_seq: int, who: Who = None, *, session: Session | None = None) -> int:
    """[폐지]: 그 템플릿 코드의 모든 개정을 `폐지`로. 유효 개정이 없으면(409) 할 수 없다. 이미 만든 데이터북은 그대로다(옛 Rev를 계속 쓴다).
    폐지한 개정 수. 기능 `DB.TMPL.APPROVE`. 환경설정 `db.default_tmpl`이 가리키는 템플릿은 폐지하지 못한다(409. 기본이 없어지면 조립이 템플릿을 못 고른다)."""
    s = _s(session)
    t = s.get(DbTmpl, tmpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _need_func(who, APPROVE_FUNC, s, "폐지")
    valid, dead = code("1510", "유효", session=s), code("1510", "폐지", session=s)
    revs = list(s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd == t.tmpl_cd)))
    if not any(r.rev_status == valid for r in revs):
        raise Conflict("유효한 개정이 없는 템플릿은 폐지할 수 없습니다.")
    if (env("db.default_tmpl", None, session=s) or "").strip() == t.tmpl_cd:
        raise Conflict("기본 데이터북 템플릿(db.default_tmpl)은 폐지할 수 없습니다. 환경설정을 먼저 바꾸십시오.")
    n = 0
    for r in revs:
        if r.rev_status != dead:
            r.rev_status = dead
            n += 1
    s.flush()
    return n
