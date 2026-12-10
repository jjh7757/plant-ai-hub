"""전결 규정과 `can_final_approve`, 규정 개정 (그룹웨어 02 7.5절, 4.4절, 5.4절).

- 판 고르기 `reg_for(d)`: 적용 시작일이 `d` 이하인 확정 판 중 가장 늦은 것. 한 번 확정됐다가 다음 판에 `대체됨`이 된 판도 그 날짜에는
  확정이었으므로 같이 본다(설계서가 `대체됨` 판의 지난 날짜를 비워 둔 곳. 읽는 쪽 `can_final_approve`는 판 번호로 직접 읽는다).
- 판정은 순수하다: 같은 입력과 같은 DB 상태면 같은 답. 결과를 캐시하지 않는다.
- 개정: `reg_new_draft`(새 판 만들기) → `reg_save`(고치기) → `reg_confirm`(확정) / `reg_unconfirm` / `reg_delete_draft` / `reg_compare`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..fm.models import FmForm
from ..og.services import emp_get, emp_of_user
from ..sy.services import env_bool, env_int, has_func
from .hooks import call_ap
from .models import AlDutyRank, AlFinalReg, AlFinalRegRow
from .notify import _notify
from .util import C, N, S, admin_recipients, day_of, dec, form_of, kind_name, uid_of, won

# ---------------------------------------------------------------- 판 고르기 (7.5절)


def _reg_by_rev(s: Session, reg_rev: int) -> AlFinalReg | None:
    return s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == reg_rev)).first()


def reg_for(d: date | datetime | None = None, *, session: Session | None = None) -> dict | None:
    """`d`에 적용되는 전결 규정 판 `{reg_rev, reg_name, effective_from, reg_seq}`. 없으면 None."""
    s = S(session)
    day = day_of(d)
    ok = [C("2512", "확정", s), C("2512", "대체됨", s)]
    r = s.scalars(select(AlFinalReg).where(AlFinalReg.status.in_(ok), AlFinalReg.effective_from <= day)
                  .order_by(AlFinalReg.effective_from.desc(), AlFinalReg.reg_rev.desc())).first()
    if r is None:
        return None
    return {"reg_rev": r.reg_rev, "reg_name": r.reg_name, "effective_from": r.effective_from, "reg_seq": r.reg_seq}


def duty_ranks(s: Session, reg_seq: int) -> dict[str, int]:
    """{직책 코드: 서열}. 판마다 가진다(3.7절)."""
    return {r.duty_cd: r.rank_no for r in s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == reg_seq))}


def emp_rank(s: Session, emp_no: str | None, ranks: dict[str, int]) -> int | None:
    """사람의 **지금** 직책 서열. 직책이 없거나 서열 표에 없으면 None(전결·대결자가 될 수 없다, 3.7절)."""
    e = emp_get(emp_no, session=s) if emp_no else None
    if e is None or not e["duty"]:
        return None
    return ranks.get(e["duty"]["cd"])


def pick_row(s: Session, reg_seq: int, form: FmForm, amount: Any) -> AlFinalRegRow | None:
    """판의 (양식) 행. `amount_src`가 없으면 `금액 없음` 행, 아니면 `금액 이상 ≤ 결재 금액 < 금액 미만`. 금액 양식인데 금액이 없으면 Invalid(03의 잘못)."""
    rows = list(s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == reg_seq, AlFinalRegRow.form_seq == form.form_seq)
                          .order_by(AlFinalRegRow.amount_from, AlFinalRegRow.row_no)))
    if form.amount_src is None:
        return next((r for r in rows if r.no_amount_yn), None)
    a = dec(amount)
    if a is None:
        raise Invalid("결재 금액이 없습니다. 금액이 있는 양식은 결재 금액이 필요합니다.")
    for r in rows:
        if r.no_amount_yn:
            continue
        lo = r.amount_from if r.amount_from is not None else Decimal(0)
        if lo <= a and (r.amount_to is None or a < r.amount_to):
            return r
    return None


def band_label(s: Session, row: AlFinalRegRow) -> str:
    """"5천만 원 이상 5억 원 미만 · 본부장 전결" 꼴(7.4절 출력)."""
    if row.no_amount_yn:
        band = "금액 없음"
    else:
        lo = row.amount_from or Decimal(0)
        if lo == 0 and row.amount_to is None:
            band = "전 구간"
        elif lo == 0:
            band = f"{won(row.amount_to)} 미만"
        elif row.amount_to is None:
            band = f"{won(lo)} 이상"
        else:
            band = f"{won(lo)} 이상 {won(row.amount_to)} 미만"
    duty = N(row.min_duty_cd, s)
    return f"{band} · " + ("전결 없음" if duty == "대표" else f"{duty} 전결")


# ---------------------------------------------------------------- can_final_approve (7.5절)


def can_final_approve(form_seq: int | str, approver_emp_no: str, amount: Any, reg_rev: int, line_kind: str = "결재",
                      drafter_emp_no: str | None = None, acting_emp_no: str | None = None,
                      on_date: date | datetime | None = None, *, session: Session | None = None) -> dict:
    """전결할 수 있나. `{ok, reason, reg_rev, row_no, min_duty, band_label}`. 위에서부터 처음 맞는 줄이 결과다.

    `form_seq`는 양식 번호나 양식코드. 직책은 **처리하는 날의** 원 결재자 직책이다. 전결 없는 구간(최소 직책 `대표`)은 직책이 대표여도
    전결이 아니라 승인으로 끝낸다(3.6절 "전결 없음"). 대결자(`acting_emp_no`)는 원 결재자의 직책으로 판정한다."""
    from .absence import delegate_of  # 지연 import: 부재 처리가 이 모듈의 서열을 쓴다

    s = S(session)
    day = day_of(on_date)
    form = form_of(s, form_seq)
    reg = _reg_by_rev(s, reg_rev)

    def res(ok: bool, reason: str | None, row: AlFinalRegRow | None = None) -> dict:
        return {"ok": ok, "reason": reason, "reg_rev": reg_rev, "row_no": row.row_no if row else None,
                "min_duty": N(row.min_duty_cd, s) if row else None, "band_label": band_label(s, row) if row else None}

    row = pick_row(s, reg.reg_seq, form, amount) if reg is not None else None
    if row is None:
        return res(False, "규정 없음")
    if kind_name(line_kind, s) != "결재":
        return res(False, "협조 칸", row)
    if drafter_emp_no and approver_emp_no == drafter_emp_no:
        return res(False, "기안자 본인", row)
    ranks = duty_ranks(s, reg.reg_seq)
    rank = emp_rank(s, approver_emp_no, ranks)
    if rank is None:
        return res(False, "직책 서열 없음", row)
    min_rank = ranks.get(row.min_duty_cd)
    if N(row.min_duty_cd, s) == "대표":
        return res(False, "전결 없는 구간", row)
    if min_rank is None or rank < min_rank:
        return res(False, "직책 부족", row)
    if acting_emp_no:
        if not row.delegate_final_yn:
            return res(False, "대결 전결 안 됨", row)
        d = delegate_of(approver_emp_no, day, None, drafter_emp_no, session=s)
        if d.get("delegate_emp_no") != acting_emp_no:
            return res(False, "대결자 아님", row)
    return res(True, None, row)


# ---------------------------------------------------------------- 개정: 읽기

def _status_name(s: Session, r: AlFinalReg) -> str:
    return N(r.status, s) or ""


def _row_dict(s: Session, r: AlFinalRegRow) -> dict:
    return {"row_no": r.row_no, "form_seq": r.form_seq, "no_amount_yn": bool(r.no_amount_yn), "amount_from": r.amount_from,
            "amount_to": r.amount_to, "min_duty_cd": r.min_duty_cd, "min_duty": N(r.min_duty_cd, s),
            "delegate_final_yn": bool(r.delegate_final_yn), "remark": r.remark}


def reg_get(reg_rev: int, *, session: Session | None = None) -> dict:
    """판 한 건(머리·행·직책 서열, 02-04 화면). 없으면 NotFound."""
    s = S(session)
    r = _reg_by_rev(s, reg_rev)
    if r is None:
        raise NotFound(f"전결 규정 {reg_rev}판이 없습니다.")
    rows = list(s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == r.reg_seq).order_by(AlFinalRegRow.row_no)))
    ranks = list(s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == r.reg_seq).order_by(AlDutyRank.rank_no)))
    brief = call_ap("ap_doc_brief", r.basis_doc_id) if r.basis_doc_id else None
    return {"reg_seq": r.reg_seq, "reg_rev": r.reg_rev, "reg_name": r.reg_name, "status": _status_name(s, r),
            "effective_from": r.effective_from, "change_reason": r.change_reason, "basis_doc_id": r.basis_doc_id,
            "basis_doc": brief, "confirmed_by": r.confirmed_by, "confirmed_at": r.confirmed_at,
            "unconfirm_reason": r.unconfirm_reason, "superseded_on": r.superseded_on,
            "rows": [_row_dict(s, x) for x in rows],
            "ranks": [{"duty_cd": k.duty_cd, "duty_name": k.duty_name, "rank_no": k.rank_no} for k in ranks]}


def reg_list(*, session: Session | None = None) -> list[dict]:
    """판 목록(판 번호 · 상태 · 적용 시작일). 오래된 판부터."""
    s = S(session)
    today = clock.today()
    cur = reg_for(today, session=s)
    return [{"reg_rev": r.reg_rev, "reg_name": r.reg_name, "status": _status_name(s, r), "effective_from": r.effective_from,
             "today_applied": bool(cur and cur["reg_rev"] == r.reg_rev)}
            for r in s.scalars(select(AlFinalReg).order_by(AlFinalReg.reg_rev))]


# ---------------------------------------------------------------- 개정: 새 판·고치기

def reg_new_draft(*, user: Any = None, session: Session | None = None) -> dict:
    """[새 판 만들기]: 지금 적용되는 판(없으면 가장 늦은 판)을 복사해 `작성중` 판을 만든다. 적용 시작일은 오늘 + 최소 일수로 채운다."""
    s = S(session)
    today = clock.today()
    base = reg_for(today, session=s)
    src = s.get(AlFinalReg, base["reg_seq"]) if base else s.scalars(select(AlFinalReg).order_by(AlFinalReg.reg_rev.desc())).first()
    rev = (s.scalar(select(func.max(AlFinalReg.reg_rev))) or 0) + 1
    new = AlFinalReg(reg_rev=rev, reg_name=src.reg_name if src else "위임전결 규정(결재 금액)", status=C("2512", "작성중", s),
                     effective_from=today + timedelta(days=env_int("al.reg_min_lead_days", 1, session=s)),
                     change_reason="", basis_doc_id=None)
    s.add(new)
    s.flush()
    if src is not None:
        for r in s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == src.reg_seq).order_by(AlFinalRegRow.row_no)):
            s.add(AlFinalRegRow(reg_seq=new.reg_seq, row_no=r.row_no, form_seq=r.form_seq, no_amount_yn=r.no_amount_yn,
                                amount_from=r.amount_from, amount_to=r.amount_to, min_duty_cd=r.min_duty_cd,
                                delegate_final_yn=r.delegate_final_yn, remark=r.remark))
        for k in s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == src.reg_seq)):
            s.add(AlDutyRank(reg_seq=new.reg_seq, duty_cd=k.duty_cd, duty_name=k.duty_name, rank_no=k.rank_no))
    s.flush()
    return reg_get(rev, session=s)


def _duty_cd(s: Session, v: Any) -> str:
    v = str(v)
    return v if len(v) == 7 and v.isdigit() else C("2005", v, s)


def reg_save(reg_rev: int, data: dict, *, user: Any = None, session: Session | None = None) -> dict:
    """작성중 판 고치기(머리·행·직책 서열). 확정 판은 고칠 수 없다(5.4절 ①). `data`의 `rows`·`ranks`를 주면 통째로 바꾼다.

    행: `{form_seq | form_cd, no_amount_yn, amount_from, amount_to, min_duty_cd | min_duty, delegate_final_yn, remark}`.
    직책 서열: `{duty_cd | duty, rank_no}`(`duty_name`은 코드 이름에서 채운다)."""
    s = S(session)
    r = _reg_by_rev(s, reg_rev)
    if r is None:
        raise NotFound(f"전결 규정 {reg_rev}판이 없습니다.")
    if N(r.status, s) != "작성중":
        raise Conflict("확정된 판은 고칠 수 없습니다. [새 판 만들기]로 새 판을 만드십시오.")
    for k in ("reg_name", "change_reason", "basis_doc_id"):
        if k in data:
            setattr(r, k, (data[k] or None) if k == "basis_doc_id" else (data[k] or ""))
    if data.get("effective_from"):
        v = data["effective_from"]
        r.effective_from = date.fromisoformat(v) if isinstance(v, str) else day_of(v)
    if "rows" in data:
        errs: list[FieldError] = []
        new_rows: list[AlFinalRegRow] = []
        for i, x in enumerate(data["rows"] or []):
            fs = x.get("form_seq") if x.get("form_seq") is not None else x.get("form_cd")
            try:
                f = form_of(s, fs)
            except NotFound:
                errs.append(FieldError("rows", i, "form_seq", "양식을 찾을 수 없습니다."))
                continue
            duty = x.get("min_duty_cd") or x.get("min_duty")
            if not duty:
                errs.append(FieldError("rows", i, "min_duty_cd", "전결 최소 직책을 고르십시오."))
                continue
            new_rows.append(AlFinalRegRow(reg_seq=r.reg_seq, row_no=i + 1, form_seq=f.form_seq, no_amount_yn=bool(x.get("no_amount_yn")),
                                          amount_from=None if x.get("no_amount_yn") else dec(x.get("amount_from")),
                                          amount_to=None if x.get("no_amount_yn") else dec(x.get("amount_to")),
                                          min_duty_cd=_duty_cd(s, duty), delegate_final_yn=bool(x.get("delegate_final_yn", True)),
                                          remark=x.get("remark")))
        if errs:  # 검사가 끝난 뒤에만 지우고 넣는다(반쯤 저장되지 않게)
            raise Invalid("행을 확인하십시오.", errs)
        s.execute(delete(AlFinalRegRow).where(AlFinalRegRow.reg_seq == r.reg_seq))
        s.flush()
        s.add_all(new_rows)
    if "ranks" in data:
        s.execute(delete(AlDutyRank).where(AlDutyRank.reg_seq == r.reg_seq))
        s.flush()
        for x in data["ranks"] or []:
            cd = _duty_cd(s, x.get("duty_cd") or x.get("duty"))
            s.add(AlDutyRank(reg_seq=r.reg_seq, duty_cd=cd, duty_name=N(cd, s) or str(x.get("duty") or cd),
                             rank_no=int(x["rank_no"])))
    s.flush()
    return reg_get(reg_rev, session=s)


def reg_delete_draft(reg_rev: int, *, user: Any = None, session: Session | None = None) -> None:
    """[작성중 판 지우기]: 행과 직책 서열까지 지운다. 작성중이 아니면 Conflict."""
    s = S(session)
    r = _reg_by_rev(s, reg_rev)
    if r is None:
        raise NotFound(f"전결 규정 {reg_rev}판이 없습니다.")
    if N(r.status, s) != "작성중":
        raise Conflict("작성중인 판만 지울 수 있습니다.")
    s.execute(delete(AlFinalRegRow).where(AlFinalRegRow.reg_seq == r.reg_seq))
    s.execute(delete(AlDutyRank).where(AlDutyRank.reg_seq == r.reg_seq))
    s.delete(r)
    s.flush()


# ---------------------------------------------------------------- 개정: 비교

def reg_compare(a: int, b: int, *, session: Session | None = None) -> list[dict]:
    """두 판의 행·직책 서열 차이(더함·뺌·바뀜). 행의 열쇠는 (양식, 금액 이상), 서열의 열쇠는 직책."""
    s = S(session)
    ra, rb = reg_get(a, session=s), reg_get(b, session=s)

    def rkey(x: dict):
        return (x["form_seq"], None if x["no_amount_yn"] else (x["amount_from"] or Decimal(0)))

    def cmp(kind: str, ka: dict, kb: dict, fields: tuple[str, ...], label) -> list[dict]:
        out = []
        for k in sorted(set(ka) | set(kb), key=str):
            if k not in ka:
                out.append({"scope": kind, "change": "더함", "key": label(k), "after": kb[k]})
            elif k not in kb:
                out.append({"scope": kind, "change": "뺌", "key": label(k), "before": ka[k]})
            else:
                diff = {f: [ka[k][f], kb[k][f]] for f in fields if ka[k][f] != kb[k][f]}
                if diff:
                    out.append({"scope": kind, "change": "바뀜", "key": label(k), "fields": diff})
        return out

    forms = {f.form_seq: f.form_name for f in s.scalars(select(FmForm))}
    out = cmp("행", {rkey(x): x for x in ra["rows"]}, {rkey(x): x for x in rb["rows"]},
              ("amount_to", "min_duty_cd", "delegate_final_yn"),
              lambda k: f"{forms.get(k[0], k[0])} {'금액 없음' if k[1] is None else k[1]}")
    out += cmp("직책 서열", {x["duty_cd"]: x for x in ra["ranks"]}, {x["duty_cd"]: x for x in rb["ranks"]}, ("rank_no",),
               lambda k: N(k, s) or k)
    return out


# ---------------------------------------------------------------- 개정: 확정·확정 취소 (7.5절 "개정", 5.4절 ②)

def _band_errors(s: Session, reg: AlFinalReg) -> list[str]:
    """양식마다 구간이 0원부터 빈틈·겹침 없이 끝까지, 금액 없는 양식은 행 하나, 사용 중 양식은 모두 행이 있음."""
    errs: list[str] = []
    rows = list(s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == reg.reg_seq)))
    by_form: dict[int, list[AlFinalRegRow]] = {}
    for r in rows:
        by_form.setdefault(r.form_seq, []).append(r)
    forms = {f.form_seq: f for f in s.scalars(select(FmForm))}
    for fs, rs in by_form.items():
        f = forms.get(fs)
        if f is None:
            errs.append(f"양식 {fs}이(가) 없습니다.")
            continue
        if f.amount_src is None:
            if len(rs) != 1 or not rs[0].no_amount_yn:
                errs.append(f"{f.form_name}: 금액 없는 양식은 '금액 없음' 행 하나만 둡니다.")
            continue
        if any(r.no_amount_yn for r in rs) or any(r.amount_from is None for r in rs):
            errs.append(f"{f.form_name}: 금액 양식은 구간 행으로 적습니다.")
            continue
        rs = sorted(rs, key=lambda r: r.amount_from)
        if rs[0].amount_from != 0:
            errs.append(f"{f.form_name}: 첫 구간은 0원부터여야 합니다.")
        for p, q in zip(rs, rs[1:]):
            if p.amount_to is None or p.amount_to > q.amount_from:
                errs.append(f"{f.form_name}: 구간이 겹칩니다.")
            elif p.amount_to < q.amount_from:
                errs.append(f"{f.form_name}: 구간에 빈틈이 있습니다.")
        if rs[-1].amount_to is not None:
            errs.append(f"{f.form_name}: 마지막 구간은 끝이 없어야 합니다(금액 미만을 비웁니다).")
        if any(r.amount_to is not None and r.amount_to <= r.amount_from for r in rs):
            errs.append(f"{f.form_name}: 금액 미만은 금액 이상보다 커야 합니다.")
    for fs, f in forms.items():
        if f.use_yn and fs not in by_form:
            errs.append(f"{f.form_name}: 사용 중인 양식인데 행이 없습니다.")
    ranks = duty_ranks(s, reg.reg_seq)
    for r in rows:
        if r.min_duty_cd not in ranks:
            errs.append(f"{N(r.min_duty_cd, s)}: 전결 최소 직책의 서열이 직책 서열 표에 없습니다.")
    return sorted(set(errs))


def _need_confirm_func(s: Session, user: Any) -> None:
    if not has_func(user, "AL.REG.CONFIRM", session=s):
        raise Forbidden("전결 규정 확정·확정 취소는 기능 권한 AL.REG.CONFIRM과 2단계 인증을 마친 세션이 필요합니다.")


def _reg_notice(s: Session, reg: AlFinalReg, what: str, changed_rows: int, confirmer: str | None) -> None:
    _notify("AL-REG-CHANGE", admin_recipients(s, audit=True), {"ref_table": "al_final_reg", "ref_key": str(reg.reg_rev)},
            {"reg_rev": reg.reg_rev, "what": what, "effective_from": reg.effective_from.isoformat(), "confirmed_by": confirmer,
             "basis_doc_id": reg.basis_doc_id, "changed_rows": changed_rows}, dedup_key=f"reg:{reg.reg_rev}:{what}:{clock.now()}",
            session=s)


def reg_confirm(reg_rev: int, *, user: Any, on_date: date | datetime | None = None, session: Session | None = None) -> dict:
    """[확정]. 기능 권한 `AL.REG.CONFIRM` + 2단계 인증 세션, 구간 검사, 적용 시작일 ≥ 오늘 + `al.reg_min_lead_days`,
    근거 결재 문서가 `완료`인 일반 양식 문서(`al.reg_need_doc`, 03 `ap_doc_brief`가 등록되어 있어야 확인된다).
    위반은 `Invalid`(문구마다 한 줄). 통과하면 판을 `확정`으로 하고 `AL-REG-CHANGE`를 보낸다."""
    s = S(session)
    _need_confirm_func(s, user)
    r = _reg_by_rev(s, reg_rev)
    if r is None:
        raise NotFound(f"전결 규정 {reg_rev}판이 없습니다.")
    if N(r.status, s) != "작성중":
        raise Conflict("작성중인 판만 확정할 수 있습니다.")
    today = day_of(on_date)
    errs = _band_errors(s, r)
    if not (r.reg_name or "").strip():
        errs.append("규정 이름을 적으십시오.")
    if not (r.change_reason or "").strip():
        errs.append("개정 사유를 적으십시오.")
    lead = env_int("al.reg_min_lead_days", 1, session=s)
    if r.effective_from < today + timedelta(days=lead):
        errs.append(f"적용 시작일은 확정일 + {lead}일 이후여야 합니다(소급 적용 불가).")
    if s.scalars(select(AlFinalReg).where(AlFinalReg.status == C("2512", "확정", s),
                                          AlFinalReg.effective_from == r.effective_from)).first() is not None:
        errs.append("같은 적용 시작일의 확정 판이 이미 있습니다.")
    if env_bool("al.reg_need_doc", True, session=s):
        if not r.basis_doc_id:
            errs.append("근거 결재 문서 ID를 넣으십시오.")
        else:
            brief = call_ap("ap_doc_brief", r.basis_doc_id)
            if not brief:
                errs.append("근거 결재 문서를 확인할 수 없습니다.")
            else:
                if kind_name(brief.get("status"), s) != "완료":
                    errs.append("근거 결재 문서가 완료 상태가 아닙니다.")
                try:
                    if N(form_of(s, brief["form_seq"]).form_kind, s) != "일반":
                        errs.append("근거 결재 문서는 일반 양식 문서여야 합니다.")
                except NotFound:
                    errs.append("근거 결재 문서의 양식을 확인할 수 없습니다.")
    if errs:
        raise Invalid(" / ".join(errs), [FieldError("head", None, None, e) for e in errs])
    prev = reg_for(today, session=s)
    changed = len(reg_compare(prev["reg_rev"], r.reg_rev, session=s)) if prev else 0
    uid = uid_of(user)
    r.status = C("2512", "확정", s)
    r.confirmed_by, r.confirmed_at, r.unconfirm_reason = uid, clock.now(), None
    s.flush()
    _reg_notice(s, r, "확정", changed, emp_of_user(uid, session=s) if uid else None)
    return reg_get(reg_rev, session=s)


def reg_unconfirm(reg_rev: int, reason: str, *, user: Any, on_date: date | datetime | None = None,
                  session: Session | None = None) -> dict:
    """[확정 취소]. 적용 시작일 전에만, 사유 필수. `작성중`으로 되돌린다(4.4절). `AL-REG-CHANGE`."""
    s = S(session)
    _need_confirm_func(s, user)
    r = _reg_by_rev(s, reg_rev)
    if r is None:
        raise NotFound(f"전결 규정 {reg_rev}판이 없습니다.")
    if N(r.status, s) != "확정":
        raise Conflict("확정된 판만 확정을 취소할 수 있습니다.")
    if r.effective_from <= day_of(on_date):
        raise Conflict("적용이 시작된 판은 확정을 취소할 수 없습니다.")
    if not (reason or "").strip():
        raise Invalid("확정 취소 사유를 적으십시오.")
    r.status = C("2512", "작성중", s)
    r.unconfirm_reason = reason.strip()
    r.confirmed_by = r.confirmed_at = None
    s.flush()
    _reg_notice(s, r, "확정 취소", 0, None)
    return reg_get(reg_rev, session=s)
