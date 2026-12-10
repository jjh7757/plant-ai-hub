"""거래처등록 (ERP 01 5.52절) — 견본: 머리 + 탭 + 시트 입력 화면.

- 조회: `key`가 있으면 그 거래처, 없으면 조건에 맞는 첫 거래처를 머리로 낸다. 탭의 시트 둘(거래처종류·담당자).
- 저장: 머리 전체 + 바뀐 시트 행. 한 트랜잭션. 머리의 `updated_at`으로 낙관적 잠금(409).
- 규칙(5.52절, 7.6절): 거래처코드는 채번(`DA_CUST`), 국내 거래처는 사업자번호 필수·검증번호 확인,
  같은 사업자번호는 환경설정(`DA_CUST_BIZNO_DUP_ALLOW`)에 따라 막거나 경고, 생략어(1113)·공백을 뺀 이름이 같으면 경고,
  거래처종류가 하나 이상, 다른 문서가 쓴 거래처는 삭제 불가, IF-MES-01 대상이면 대기열에 쌓음.
- 탭 [승인정보]는 2차라 만들지 않았다.
"""

from __future__ import annotations

import re

from sqlalchemy import delete, func, select

from plant_common.codes import code, codes_of
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, save_rows, screen,
)
from plant_common.settings import env_bool

from ....lookups import fill_help
from ...hr.models import HrEmp
from ...ifm.interfaces.master import enqueue_master
from ..models import DaCust, DaCustKind, DaCustPerson, DaWh
from ..services import in_use_reason, is_mes_target_cust, mes_cust_row

HEAD = [
    F("cust_seq", "거래처", "int", hidden=True),
    F("cust_cd", "거래처코드", readonly=True, width=2),
    F("cust_name", "거래처명", required=True, width=4),
    F("cust_short", "거래처약명"),
    F("cust_name_en", "영문명", width=4),
    F("biz_reg_no", "사업자번호"),
    F("corp_reg_no", "법인번호"),
    F("ceo_name", "대표자"),
    F("biz_type", "업태"),
    F("biz_item", "종목"),
    F("domestic_kind", "국내외구분", "code", major="1103", required=True),
    F("country", "국가"),
    F("currency", "기본통화"),
    F("cust_class", "거래처분류", "code", major="1102"),
    F("trade_status", "거래상태", "code", major="1104", required=True),
    # help_map 없음: 기본 채움(규격 2.5절)으로 charge_dept_cd·charge_dept_nm, charge_emp_no·charge_emp_nm이 채워진다
    F("charge_dept_seq", "담당부서", "help", help="dept"),
    F("charge_emp_seq", "담당자", "help", help="emp", help_ctx=["charge_dept_seq"]),
    F("address", "주소", width=6),
    F("tel", "전화"),
    F("fax", "팩스"),
    F("email", "대표이메일", width=3),
    F("remark", "비고", "textarea", width=6),
    F("updated_by_nm", "최종작업자", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
KIND_COLS = [
    F("cust_seq", "거래처", "int", hidden=True),
    F("cust_kind", "거래처종류", "code", major="1101", required=True, key_edit=True),
    F("remark", "비고", width=240),
]
PERSON_COLS = [
    F("cust_seq", "거래처", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("person_name", "담당자명", required=True),
    F("dept_name", "부서"),
    F("position", "직위"),
    F("tel", "전화"),
    F("mobile", "휴대전화"),
    F("email", "이메일", width=180),
    F("is_main", "대표여부", "check"),
    F("use_yn", "사용여부", "check", default=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

_BIZ_W = [1, 3, 7, 1, 3, 7, 1, 3, 5]


def valid_biz_reg_no(no: str) -> bool:
    """사업자등록번호 10자리 검증번호."""
    if not re.fullmatch(r"\d{10}", no or ""):
        return False
    d = [int(c) for c in no]
    total = sum(a * b for a, b in zip(d[:9], _BIZ_W)) + (d[8] * 5) // 10
    return (10 - total % 10) % 10 == d[9]


def name_key(s, name: str) -> str:
    """생략어(1113)와 공백을 뺀 이름(7.6절)."""
    out = name or ""
    for c in sorted(codes_of("1113", session=s, only_used=True), key=lambda c: -len(c["name"])):
        out = out.replace(c["name"], "")
    return re.sub(r"\s+", "", out).lower()


@screen("FrmWDACust")
class CustScreen(Screen):
    name = "거래처등록"
    kind = "입력"
    # 5.52절 버튼 줄에는 행삭제가 없지만 탭 시트의 행을 지울 수단이 필요해 입력 화면 기본 버튼을 그대로 쓴다.
    # 변경내역 버튼은 buttons가 아니라 정의 항목 change_log로 단다(규격 2.5절).
    jumps = [Jump(id="to_list", label="거래처조회", target="FrmWDACustList", **{"from": "head"})]
    # 변경내역 버튼(5.52절): 머리와 두 탭 시트의 변경 기록을 거래처 키로 본다
    change_log = ChangeLog(tables=["da_cust", "da_cust_kind", "da_cust_person"], key="cust_seq")
    cond = [F("cust_name", "거래처명"), F("biz_reg_no", "사업자번호")]
    head = Head(key=["cust_seq"], fields=HEAD)
    tabs = [Tab(id="kind", label="거래처종류", blocks=["kind"]), Tab(id="person", label="담당자", blocks=["person"])]
    sheets = [
        Sheet(id="kind", label="거래처종류", key=["cust_seq", "cust_kind"], columns=KIND_COLS),
        Sheet(id="person", label="담당자", key=["cust_seq", "serl"], columns=PERSON_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        c = None
        if key and key.get("cust_seq"):
            c = s.get(DaCust, int(key["cust_seq"]))
        else:
            q = select(DaCust).order_by(DaCust.cust_cd)
            if cond.get("cust_name"):
                q = q.where(DaCust.cust_name.contains(cond["cust_name"]))
            if cond.get("biz_reg_no"):
                q = q.where(DaCust.biz_reg_no == cond["biz_reg_no"].replace("-", ""))
            c = s.scalars(q.limit(1)).first()
        if c is None:
            return {"head": None, "sheets": {"kind": {"rows": []}, "person": {"rows": []}}}
        head = {f.name: getattr(c, f.name, None) for f in HEAD}
        fill_help(s, [head], "charge_dept_seq", "dept")
        fill_help(s, [head], "charge_emp_seq", "emp")
        head["updated_by_nm"] = _user_name(s, c.updated_by)
        kinds = [{f.name: getattr(k, f.name) for f in KIND_COLS}
                 for k in s.scalars(select(DaCustKind).where(DaCustKind.cust_seq == c.cust_seq).order_by(DaCustKind.cust_kind))]
        persons = [{f.name: getattr(p, f.name) for f in PERSON_COLS}
                   for p in s.scalars(select(DaCustPerson).where(DaCustPerson.cust_seq == c.cust_seq).order_by(DaCustPerson.serl))]
        return {"head": head, "sheets": {"kind": {"rows": kinds}, "person": {"rows": persons}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        is_new = not head.get("cust_seq")
        c = DaCust() if is_new else s.get(DaCust, int(head["cust_seq"]))
        if c is None:
            raise NotFound("거래처가 없습니다. 다시 조회하십시오.")
        check_updated_at(c, head.get("updated_at"))
        if head.get("biz_reg_no"):
            head["biz_reg_no"] = head["biz_reg_no"].replace("-", "").strip()
        errs = Errors()
        warnings: list[str] = []
        self._check_head(s, c, head, errs, warnings)
        errs.raise_if_any()
        apply(c, head, HEAD, is_new=is_new)
        c.name_key = name_key(s, c.cust_name)
        if is_new:
            no = next_no("DA_CUST", session=s)
            if no is None:  # 자동생성이 꺼진 규칙: 사람이 넣은 코드의 중복만 검사한다(7.5절)
                no = (head.get("cust_cd") or "").strip()
                e = Errors()
                if not no:
                    e.add("head", None, "cust_cd", "거래처코드 자동 생성이 꺼져 있습니다. 거래처코드를 입력하십시오.")
                elif s.scalars(select(DaCust.cust_seq).where(DaCust.cust_cd == no)).first():
                    e.add("head", None, "cust_cd", f"거래처코드 {no}가 이미 있습니다.")
                e.raise_if_any()
            c.cust_cd = no
            s.add(c)
            s.flush()
        save_rows(s, DaCustKind, sheets.get("kind", []), parent={"cust_seq": c.cust_seq}, fields=KIND_COLS,
                  block="kind", serl=None, key=["cust_kind"],
                  validate=lambda row, i, e: self._dup_kind(s, c, row, i, e))
        save_rows(s, DaCustPerson, sheets.get("person", []), parent={"cust_seq": c.cust_seq}, fields=PERSON_COLS,
                  block="person")
        if not s.scalar(select(func.count()).select_from(DaCustKind).where(DaCustKind.cust_seq == c.cust_seq)):
            e = Errors()
            e.add("kind", None, "cust_kind", "거래처종류가 하나 이상 있어야 합니다.")
            e.raise_if_any()
        s.flush()
        if is_mes_target_cust(s, c):
            enqueue_master("IF-MES-01", "customers", c.cust_cd, mes_cust_row(s, c), src=("da_cust", c.cust_seq))
        msg = "저장했습니다."
        if warnings:
            msg += " 확인: " + " / ".join(warnings)
        return {"key": {"cust_seq": c.cust_seq}, "message": msg}

    def _check_head(self, s, c: DaCust, head: dict, errs: Errors, warnings: list[str]) -> None:
        no = head.get("biz_reg_no")
        if head.get("domestic_kind") == code("1103", "국내"):
            if not no:
                errs.add("head", None, "biz_reg_no", "국내 거래처는 사업자번호가 필수입니다.")
            elif not valid_biz_reg_no(no):
                errs.add("head", None, "biz_reg_no", "사업자번호의 검증번호가 맞지 않습니다.")
        if no:
            q = select(DaCust).where(DaCust.biz_reg_no == no)
            if c.cust_seq:
                q = q.where(DaCust.cust_seq != c.cust_seq)
            other = s.scalars(q.limit(1)).first()
            if other is not None:
                msg = f"같은 사업자번호의 거래처가 있습니다({other.cust_cd} {other.cust_name})."
                if env_bool("DA_CUST_BIZNO_DUP_ALLOW", False, session=s):
                    warnings.append(msg)
                else:
                    errs.add("head", None, "biz_reg_no", msg)
        if head.get("cust_name"):
            nk = name_key(s, head["cust_name"])
            q = select(DaCust).where(DaCust.name_key == nk)
            if c.cust_seq:
                q = q.where(DaCust.cust_seq != c.cust_seq)
            other = s.scalars(q.limit(1)).first()
            if other is not None:
                warnings.append(f"이름이 같은 거래처가 있습니다({other.cust_cd} {other.cust_name}).")

    @staticmethod
    def _dup_kind(s, c: DaCust, row: dict, i: int, errs: Errors) -> None:
        if row.get("_state") == "A" and s.get(DaCustKind, (c.cust_seq, row.get("cust_kind"))) is not None:
            errs.add("kind", i, "cust_kind", "이미 있는 거래처종류입니다.")

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        c = s.get(DaCust, int(key["cust_seq"]))
        if c is None:
            raise NotFound("거래처가 없습니다.")
        reason = None
        if s.scalars(select(HrEmp.emp_seq).where(HrEmp.cust_seq == c.cust_seq).limit(1)).first():
            reason = "외부직원의 소속업체입니다"
        elif s.scalars(select(DaWh.wh_seq).where(DaWh.cust_seq == c.cust_seq).limit(1)).first():
            reason = "외주처 창고의 거래처입니다"
        else:
            reason = in_use_reason(s, "da_cust", c.cust_seq)
        if reason:
            raise Conflict(f"거래처 {c.cust_cd}는 지울 수 없습니다: {reason}. 거래상태를 거래중지로 바꾸십시오.")
        for child in s.scalars(select(DaCustKind).where(DaCustKind.cust_seq == c.cust_seq)):
            s.delete(child)
        for child in s.scalars(select(DaCustPerson).where(DaCustPerson.cust_seq == c.cust_seq)):
            s.delete(child)
        s.flush()
        s.delete(c)
        return {"message": f"거래처 {c.cust_cd}를 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_list(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """거래처조회를 그 거래처명으로 조회해 연다(응답 ③, 규격 2.6절). 머리가 비어 있으면 조건 없이."""
        name = (rows[0].get("cust_name") if rows else None) or None
        return {"cond": {"cust_name": name} if name else {}}


def _user_name(s, user_seq: int | None) -> str | None:
    if not user_seq:
        return None
    from ...sy.models import SyUser

    u = s.get(SyUser, user_seq)
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id


_ = delete
