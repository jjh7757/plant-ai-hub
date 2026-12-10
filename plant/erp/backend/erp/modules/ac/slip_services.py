"""전표 처리의 본문 (ERP 05 3.5·4.3·4.4·7.1~7.5절).

`services.py`의 계약 함수(`create_auto_slip`·`delete_auto_slip`·`approve_slip`·`cancel_slip_approval`)와 전표 화면
(`slip_screen.py`, `screens/FrmWACSlip*.py`)이 같은 규칙을 쓰도록 여기에 모았다. 다른 모듈은 이 파일을 부르지 않고
`services.py`를 부른다.

| 하는 일 | 함수 | 설계서 |
|---|---|---|
| 자동전표계정설정으로 분개 만들기 | `build_draft` | 4.4, 7.2, 5.13 |
| 원가항목 → 프로젝트·호기 열, 코스트센터 맞추기 | `normalize_row` | 7.3 |
| 저장 검사 | `validate_rows` | 7.1, 7.4 승인 검사 |
| 마감 통제 | `ensure_open` | 7.5 |
| 채번·저장 | `write_slip` | 4.6 |
| 승인·승인취소·삭제 | `approve`, `cancel_approval`, `delete_reason`, `remove_slip` | 4.3, 4.4, 5.18, 7.4 |

설계서가 정하지 않아 정한 분개 규칙(모두 [자체], 05 설계서 12절 후보):
- 금액원천 값이 0이거나 없으면 그 행에서 분개 행을 만들지 않는다. 음수면 반대 차대로 옮긴다(차액 같은 값).
- `settle_kind`는 대변 쪽 정산계정(`RECV_ACCT`·`ADVANCE_ACCT`·`PROG_RECV_ACCT`를 고르는 환경설정 행)을 바꾼다.
  세금계산서청구(7.2절 11번)의 정산계정과, 입금(7.2절 4번)의 "세금계산서 없는 선수 입금"(`settle_kind="ADVANCE_ACCT"`)에 쓴다.
  입금 행에 반제 대상(`clear_slip_seq`)도 `settle_kind`도 없으면 외상매출금 대변의 "미지정 반제"다(7.6절).
- 반제 대상은 반제 대상 행과 계정이 같은 분개 행에만 붙인다(입금의 외상매출금 대변).
- 품목자산분류 처리계정인데 행에 품목이 없으면 부르는 쪽이 준 `acct_seq`를 쓴다. 둘 다 없으면 `Invalid`.
- 적요형식의 낱말: `{원천일}`(회계일 `YYYY-MM-DD`), `{거래처}`(거래처명), `{프로젝트번호}`, `{호기}`(호기품명). 그 밖의 낱말은
  `summary_vars`에서 찾고 없으면 지운다. 다 지워져 비면 전표유형 이름을 적요로 쓴다(7.1절 적요 필수).
- 관리항목값: 행의 `mgmt_values[n]`(그 계정의 관리항목 n번) → `summary_vars[관리항목 이름]`(예 `세금계산서번호`) → 값원천이 거래처면
  거래처코드 순으로 채운다.
- 집계단위: 행별 = 원천 행마다 한 행, 건별 = (계정·차대·거래처·원가항목·코스트센터·증빙)이 같은 원천 행을 한 행으로,
  거래처별 = (계정·차대·거래처)가 같은 원천 행을 한 행으로 합친다. 합친 행의 적요·관리항목은 첫 원천 행의 것이다.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from datetime import date, datetime
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.settings import env_bool
from plant_common.web.principal import Principal

from ..da.models import DaCust, DaItem, DaItemAsset, DaSlipUnit
from ..hr.models import HrEmp
from ..sy.models import SyMinorCode, SyUser
from .constants import CFG_KINDS
from .models import AcAccount, AcAutoSlipAcct, AcBizClose, AcClose, AcMgmtItem, AcSlip, AcSlipRow, AcSlipType
from .services import (AutoSlipLine, AutoSlipRequest, SlipDraft, SlipHeadDraft, SlipRowDraft, get_cfg_acct)

SETTLE_KINDS = ("RECV_ACCT", "ADVANCE_ACCT", "PROG_RECV_ACCT")
DOC_KIND = "Slip"  # 전자결재문서설정의 문서 종류(9절)
SUPER_ACTION = "AC.SUPERUSER"

# 원천 종류 → (원천 머리 테이블, 키 칸, 번호 칸). 전표입력 [원천정보] 탭의 원천번호와 원천문서 열기에 쓴다. [자체]
ORIGIN_DOCS: dict[str, tuple[str, str, str | None]] = {
    "PJCOST": ("pj_cost", "cost_seq", "cost_no"),
    "SLINV": ("sl_pjt_invoice", "inv_seq", "inv_no"),
    "SLTAXBILL": ("sl_pjt_tax_bill", "bill_seq", "bill_no"),
    "SLRECEIPT": ("sl_pjt_receipt", "rcpt_seq", "rcpt_no"),
    "SLPROGSAL": ("sl_pjt_progress_sales", "prog_sales_seq", None),
    "PUSETTLE": ("pu_settle", "settle_seq", "settle_no"),
    "OSSETTLE": ("os_settle", "settle_seq", "settle_no"),
    "SLSERVICE": ("sl_service", "service_seq", "service_no"),
    "COETC": ("lg_etc_inout", "etc_seq", "etc_no"),  # 06 결산의 기타입출고전표(원천 키 = 04 기타입출고 머리)
}
# `COCLOSE`는 위 표로 풀 수 없다: 원천 키가 `결산실행 × 10 + 구분번호`라 `origin_view`가 따로 푼다.


# ---------------------------------------------------------------- 조회 도우미


def slip_type_by_name(s: Session, name: str) -> AcSlipType:
    t = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == name)).first()
    if t is None:
        raise NotFound(f"전표유형 '{name}'이 없습니다.")
    return t


def slip_type_of(s: Session, slip: AcSlip) -> AcSlipType:
    t = s.get(AcSlipType, slip.slip_type_seq)
    if t is None:
        raise NotFound("전표유형이 없습니다.")
    return t


def method_name(t: AcSlipType) -> str:
    return code_name(t.journal_method) or ""


def slip_rows(s: Session, slip_seq: int) -> list[AcSlipRow]:
    return list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip_seq).order_by(AcSlipRow.serl)))


def default_slip_unit(s: Session, acc_unit_seq: int) -> int:
    su = s.scalars(select(DaSlipUnit).where(DaSlipUnit.acc_unit_seq == acc_unit_seq).order_by(DaSlipUnit.slip_unit_seq)).first()
    if su is None:
        raise NotFound("회계단위의 전표관리단위가 없습니다.")
    return su.slip_unit_seq


def appr_display(slip: AcSlip, t: AcSlipType) -> str | None:
    """`전자결재진행상태` 칸(4.3절, 연동 계약 5.1절): 결재연동이 아닌 유형은 빈칸."""
    if not t.need_appr:
        return None
    name = code_name(slip.appr_status) or "상신전"
    if name in ("결재중", "보류"):
        return "전자결재진행중"
    if name == "결재완료":
        return "전자결재진행완료"
    return "전자결재진행전"


def user_name(s: Session, user_seq: int | None) -> str | None:
    if not user_seq:
        return None
    u = s.get(SyUser, user_seq)
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id


def origin_view(s: Session, origin_kind: str | None, origin_seq: int | None) -> dict | None:
    """원천 키가 문서 키 그대로가 아닌 원천의 표시와 Jump: `{"no": 원천번호, "open": {"program_id", "key"}}`. 그런 원천이 아니면 `None`.

    - `COCLOSE`(06 결산 전표, 5.14절): `origin_seq // 10`이 결산 실행, 끝자리가 전표처리구분이다. 원천번호는 "원가연월 + 전표유형"
      (예 `2026-12 프로젝트원가전표`), Jump는 프로젝트원가결산전표처리(`FrmWCOCloseSlip`)를 그 회계단위·원가연월·전표처리구분으로 연다
      (조회조건만 있는 화면이라 `key`가 조회조건이 된다). 맞는 결산 실행이 없으면 `open`이 `None`이고 번호는 키 그대로다.
    """
    if origin_kind != "COCLOSE" or origin_seq is None:
        return None
    from ..co import close_slip as cs

    try:
        run, kind = cs.decode(s, int(origin_seq))
    except Conflict:  # 맞는 결산 실행이 없다
        return {"no": str(origin_seq), "open": None}
    ym = run.yyyymm
    return {"no": f"{ym[:4]}-{ym[4:]} {kind.slip_type}",
            "open": {"program_id": "FrmWCOCloseSlip", "key": {"acc_unit_seq": run.acc_unit_seq, "yyyymm": ym, "slip_kind": kind.name}}}


def origin_no(s: Session, origin_kind: str | None, origin_seq: int | None) -> str | None:
    """원천 문서의 번호(읽기만). 번호 칸을 모르면 키를 그대로 보인다."""
    if not origin_kind or origin_seq is None:
        return None
    view = origin_view(s, origin_kind, origin_seq)
    if view is not None:
        return view["no"]
    spec = ORIGIN_DOCS.get(origin_kind)
    if spec is None or spec[2] is None:
        return str(origin_seq)
    from ...db import Base

    table = Base.metadata.tables.get(spec[0])
    if table is None:
        return str(origin_seq)
    no = s.execute(select(table.c[spec[2]]).where(table.c[spec[1]] == origin_seq)).scalar()
    return str(no) if no is not None else str(origin_seq)


# ---------------------------------------------------------------- 회계SuperUser (7.5절, 5.20절 ④)


def is_super(s: Session, user: Principal | None) -> bool:
    """회계SuperUser 특별 권한(`AC.SUPERUSER`)이 있고 환경설정 `AC_SUPER_EDIT`이 켜져 있으면 참."""
    if user is None:
        return False
    if not env_bool("AC_SUPER_EDIT", True, session=s):
        return False
    from ..sy.services import action_allowed

    return action_allowed(s, user, SUPER_ACTION)


def is_super_user(s: Session, user_seq: int | None) -> bool:
    if not user_seq:
        return False
    u = s.get(SyUser, user_seq)
    if u is None:
        return False
    from ..sy.services import is_admin_user, user_group_seqs

    p = Principal(user_seq=u.user_seq, user_id=u.user_id, company_seq=u.company_seq, emp_seq=u.emp_seq,
                  is_admin=is_admin_user(s, u.user_seq), group_seqs=tuple(user_group_seqs(s, u.user_seq)))
    return is_super(s, p)


# ---------------------------------------------------------------- 마감 통제 (7.5절)


def _ym_text(d: date) -> str:
    return f"{d.year}년 {d.month:02d}월"


def ensure_open(s: Session, t: AcSlipType, acc_unit_seq: int, acct_date: date, *, op: str, has_cost: bool,
                super_user: bool) -> None:
    """7.5절 마감 통제. `op`: `write`(신규·수정·삭제), `approve`(승인), `cancel`(승인취소). 막히면 `Conflict`.

    - 회계SuperUser 월마감: 모든 변경을 막는다(예외 없음).
    - 원가마감(06 `co_close`): 결산전표 유형의 변경을 막는다.
    - 전표입력 월마감: 신규·수정·삭제(예외: 결산전표 유형, 회계SuperUser).
    - 전표승인 월마감: 승인·승인취소(예외: 결산전표 유형, 회계SuperUser).
    - 업무마감(회계비용전표): 비용구분이 있는 계정을 쓰는 전표의 신규·수정·삭제·승인취소(예외: 결산전표 유형).
    04 `lg_close`(물류)는 전표를 막지 않으므로 읽지 않는다.
    """
    ym = acct_date.strftime("%Y%m")
    close = s.get(AcClose, (acc_unit_seq, ym))
    when = _ym_text(acct_date)
    if close is not None and close.super_closed:
        raise Conflict(f"{when}은 회계SuperUser 월마감이 끝나 전표를 바꿀 수 없습니다.")
    if t.is_close_slip:
        from ..co.services import is_cost_closed

        if is_cost_closed(s, yyyymm=ym, acc_unit_seq=acc_unit_seq):
            raise Conflict(f"{when}은 원가마감이 끝나 결산전표를 바꿀 수 없습니다.")
    if op == "write" and close is not None and close.input_closed and not t.is_close_slip and not super_user:
        raise Conflict(f"{when}은 전표입력 월마감이 끝나 전표를 입력·수정·삭제할 수 없습니다.")
    if op in ("approve", "cancel") and close is not None and close.approve_closed and not t.is_close_slip and not super_user:
        raise Conflict(f"{when}은 전표승인 월마감이 끝나 승인·승인취소할 수 없습니다.")
    if op in ("write", "cancel") and has_cost and not t.is_close_slip:
        b = s.get(AcBizClose, (acc_unit_seq, ym, "ACCEXP"))
        if b is not None and b.is_closed:
            raise Conflict(f"{when}은 회계비용전표마감이 끝나 비용 계정이 든 전표를 바꿀 수 없습니다.")


def has_cost_account(s: Session, rows: list[Any]) -> bool:
    for r in rows:
        a = s.get(AcAccount, r.acct_seq) if r.acct_seq else None
        if a is not None and a.cost_type:
            return True
    return False


# ---------------------------------------------------------------- 7.3 원가항목과 프로젝트·호기 열


def _kind(cd: str | None) -> str | None:
    return code_name(cd) if cd else None


def normalize_row(s: Session, row: Any, notices: list[str]) -> None:
    """7.3절: 원가항목에서 `pjt_seq`·`unit_seq`를 채우고, 원가항목이 프로젝트·호기인 비용 행의 코스트센터를 활동센터로 맞춘다.

    `row`는 `SlipRowDraft` 또는 `AcSlipRow`(칸 이름이 같다). 바꾼 것은 `notices`에 적는다.
    """
    from ..co.models import CoCostCenter
    from ..co.services import find_cost_center
    from ..pj.models import PjUnit

    kind = _kind(row.cost_item_kind)
    if kind == "호기":
        u = s.get(PjUnit, row.cost_item_seq) if row.cost_item_seq else None
        row.unit_seq = u.unit_seq if u else None
        row.pjt_seq = u.pjt_seq if u else None
    elif kind == "프로젝트":
        row.pjt_seq, row.unit_seq = row.cost_item_seq, None
    elif kind == "품목":
        row.pjt_seq, row.unit_seq = None, None
    else:
        row.cost_item_kind, row.cost_item_seq, row.unit_seq = None, None, None
        cc = s.get(CoCostCenter, row.cc_seq) if row.cc_seq else None
        row.pjt_seq = cc.src_pjt_seq if cc is not None and cc.src_pjt_seq else None
    acct = s.get(AcAccount, row.acct_seq) if row.acct_seq else None
    if kind in ("프로젝트", "호기") and row.pjt_seq and acct is not None and acct.cost_type:
        found = find_cost_center(s, "프로젝트", row.pjt_seq)
        if found is not None and found["cc_seq"] != row.cc_seq:
            if row.cc_seq:
                notices.append(f"행 {row.serl:03d}: 원가항목이 프로젝트·호기인 비용 행이라 코스트센터를 프로젝트 활동센터로 바꿨습니다.")
            row.cc_seq = found["cc_seq"]


# ---------------------------------------------------------------- 7.1 저장 검사, 7.4 승인 검사


def mgmt_value(row: Any, n: int) -> str | None:
    if isinstance(row, AcSlipRow):
        return getattr(row, f"mgmt{n}_value")
    return (row.mgmt_values or {}).get(n)


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def validate_rows(s: Session, t: AcSlipType, rows: list[Any], *, by_appr: bool = False, user: Principal | None = None,
                  index_of=None, block: str = "rows") -> Errors:
    """7.1절 저장 검사(+ `by_appr`면 7.4절 승인 검사)의 오류를 모은다. 마감(7.1절 "마감")은 `ensure_open`이 따로 본다.

    `index_of(i, row)`: 오류의 `row`(요청의 행 순서). 기본은 목록 순서.
    """
    from ..pj.models import PjUnit
    from ..pj.services import validate_project_ref

    errs = Errors()
    idx = index_of or (lambda i, r: i)
    if not rows:
        errs.add(block, None, None, "전표 행이 없습니다.")
        return errs
    dr_sum = cr_sum = 0
    trading = code("1104", "거래중", session=s)
    for i, row in enumerate(rows):
        r = idx(i, row)
        no = f"행 {int(row.serl or 0):03d}"
        acct = s.get(AcAccount, row.acct_seq) if row.acct_seq else None
        if acct is None:
            errs.add(block, r, "acct_seq", f"{no}: 계정과목이 없습니다.")
            continue
        dr, cr = int(row.dr_amt or 0), int(row.cr_amt or 0)
        if dr < 0 or cr < 0 or (dr == 0) == (cr == 0):
            errs.add(block, r, "dr_amt", f"{no}: 차변금액과 대변금액 중 하나에만 0보다 큰 금액을 넣으십시오.")
        dr_sum += max(dr, 0)
        cr_sum += max(cr, 0)
        if _blank(row.summary):
            errs.add(block, r, "summary", f"{no}: 적요를 넣으십시오.")
        if acct.need_cust and not row.cust_seq:
            errs.add(block, r, "cust_seq", f"{no}: 계정 {acct.acct_name}은 거래처가 필수입니다.")
        if acct.need_cc and not row.cc_seq:
            errs.add(block, r, "cc_seq", f"{no}: 계정 {acct.acct_name}은 코스트센터가 필수입니다.")
        if acct.need_evidence and not row.evidence_cd:
            errs.add(block, r, "evidence_cd", f"{no}: 계정 {acct.acct_name}은 증빙이 필수입니다.")
        for n in range(1, 5):
            item_seq = getattr(acct, f"mgmt{n}_seq")
            if item_seq and getattr(acct, f"mgmt{n}_req"):
                v = mgmt_value(row, n) or (row.acct_sub_seq if n == 1 else None)
                if _blank(v):
                    item = s.get(AcMgmtItem, item_seq)
                    errs.add(block, r, "mgmt", f"{no}: 계정 {acct.acct_name}의 관리항목 {item.mgmt_name if item else n}이(가) 필수입니다.")
        if not acct.is_postable and not t.is_close_slip:
            errs.add(block, r, "acct_seq", f"{no}: 계정 {acct.acct_name}은 기표할 수 없습니다(결산전표 유형만 씁니다).")
        kind = _kind(row.cost_item_kind)
        if kind and not row.cost_item_seq:
            errs.add(block, r, "cost_item_seq", f"{no}: 원가항목값을 넣으십시오.")
        elif kind == "호기":
            u = s.get(PjUnit, row.cost_item_seq)
            if u is None:
                errs.add(block, r, "cost_item_seq", f"{no}: 원가항목값의 호기가 없습니다.")
            else:
                try:
                    validate_project_ref(s, u.pjt_seq, unit_seq=u.unit_seq, user=user, new_input=False)
                except AppError as e:
                    errs.add(block, r, "cost_item_seq", f"{no}: {e.message}")
        elif kind == "프로젝트":
            try:
                validate_project_ref(s, row.cost_item_seq, user=user, new_input=False)
            except AppError as e:
                errs.add(block, r, "cost_item_seq", f"{no}: {e.message}")
        elif kind == "품목" and s.get(DaItem, row.cost_item_seq) is None:
            errs.add(block, r, "cost_item_seq", f"{no}: 원가항목값의 품목이 없습니다.")
        if by_appr:  # 7.4절 승인 검사
            if not acct.use_yn:
                errs.add(block, r, "acct_seq", f"행 {int(row.serl):03d}의 계정과목 {acct.acct_name}이 사용 중지 상태입니다.")
            c = s.get(DaCust, row.cust_seq) if row.cust_seq else None
            if c is not None and c.trade_status != trading:
                errs.add(block, r, "cust_seq", f"행 {int(row.serl):03d}의 거래처 {c.cust_name}이 거래중지 상태입니다.")
    if dr_sum != cr_sum:
        errs.add(block, None, "dr_amt", f"차변 합계 {dr_sum:,}원과 대변 합계 {cr_sum:,}원이 같지 않습니다.")
    return errs


# ---------------------------------------------------------------- 4.4·7.2 자동전표 분개


def _amount(line: AutoSlipLine, src: str) -> int:
    a = line.amounts or {}
    if src == "TOTAL":
        if a.get("TOTAL") is not None:
            return int(a["TOTAL"])
        return int(a.get("SUPPLY") or 0) + int(a.get("VAT") or 0)
    return int(a.get(src) or 0)


def _resolve_acct(s: Session, req: AutoSlipRequest, t: AcSlipType, cr: AcAutoSlipAcct, line: AutoSlipLine,
                  li: int, errs: Errors) -> int | None:
    rule = cr.acct_rule
    if rule == "FIXED":
        if not cr.acct_seq:
            errs.add("lines", li, "acct_seq", f"자동전표계정설정 {cr.serl}행에 고정계정이 없습니다.")
        return cr.acct_seq
    if rule == "ITEMASSET":
        if line.item_seq:
            item = s.get(DaItem, line.item_seq)
            asset = s.get(DaItemAsset, item.asset_seq) if item is not None and item.asset_seq else None
            acct = getattr(asset, f"{cr.cfg_kind}_seq", None) if asset is not None else None
            if acct:
                return acct
            name = asset.asset_name if asset is not None else "(없음)"
            errs.add("lines", li, "item_seq", f"품목자산분류 {name}에 처리계정({cr.cfg_kind})이 없습니다.")
            return None
        if line.acct_seq:
            return line.acct_seq
        errs.add("lines", li, "item_seq", "품목자산분류 처리계정을 정할 품목이 없습니다.")
        return None
    if rule == "RECVKIND":
        m = s.get(SyMinorCode, line.recv_kind) if line.recv_kind else None
        if m is None or not m.attr1:
            errs.add("lines", li, "recv_kind", "입금구분에 계정과목이 없습니다.")
            return None
        return int(m.attr1)
    if rule == "COSTITEM":
        if not line.acct_seq:
            errs.add("lines", li, "acct_seq", "비용항목 계정이 없습니다(부르는 쪽이 행의 계정을 주어야 합니다).")
        return line.acct_seq
    if rule == "CONFIG":
        kind = cr.cfg_kind or ""
        if line.settle_kind and cr.dr_cr == "C" and kind in SETTLE_KINDS:
            if line.settle_kind not in SETTLE_KINDS:
                errs.add("lines", li, "settle_kind", f"정산계정 구분 {line.settle_kind}을 알 수 없습니다.")
                return None
            kind = line.settle_kind
        acct = get_cfg_acct(s, req.acc_unit_seq, kind, t.slip_type_seq)
        if not acct:
            errs.add("lines", li, "acct_seq", f"자동전표환경설정에 {CFG_KINDS.get(kind, kind)} 계정이 없습니다.")
        return acct
    errs.add("lines", li, "acct_seq", f"계정결정방식 {rule}을 알 수 없습니다.")
    return None


def _cc(s: Session, src: str | None, line: AutoSlipLine) -> tuple[int | None, int | None]:
    """(코스트센터, 귀속부서)."""
    from ..co.services import find_cost_center

    if src == "PJTCC" and line.pjt_seq:
        f = find_cost_center(s, "프로젝트", line.pjt_seq)
        return (f["cc_seq"] if f else None), None
    if src == "USEDEPT" and line.use_dept_seq:
        f = find_cost_center(s, "부서", line.use_dept_seq)
        return (f["cc_seq"] if f else None), line.use_dept_seq
    if src == "ORIGIN":
        return line.cc_seq, None
    return None, None


def _cost_item(s: Session, src: str | None, line: AutoSlipLine) -> tuple[str | None, int | None]:
    if src == "UNIT" and line.unit_seq:
        return code("3004", "호기", session=s), line.unit_seq
    if src in ("UNIT", "PROJECT") and line.pjt_seq:
        return code("3004", "프로젝트", session=s), line.pjt_seq
    return None, None


_WORD = re.compile(r"\{([^}]*)\}")


def _summary(s: Session, fmt: str | None, req: AutoSlipRequest, line: AutoSlipLine, t: AcSlipType) -> str:
    from ..pj.models import PjUnit
    from ..pj.services import current_project

    vals: dict[str, str] = {"원천일": req.acct_date.strftime("%Y-%m-%d")}
    if line.cust_seq:
        c = s.get(DaCust, line.cust_seq)
        vals["거래처"] = c.cust_name if c else ""
    if line.pjt_seq:
        p = current_project(s, line.pjt_seq)
        vals["프로젝트번호"] = p.pjt_no if p else ""
    if line.unit_seq:
        u = s.get(PjUnit, line.unit_seq)
        vals["호기"] = (u.unit_name or u.unit_no or "") if u else ""
    vals.update({k: str(v) for k, v in (line.summary_vars or {}).items() if v is not None})
    text = _WORD.sub(lambda m: vals.get(m.group(1), ""), fmt or "")
    text = re.sub(r"\s+", " ", text).strip()
    return (text or t.slip_type_name)[:200]


def _mgmt_values(s: Session, acct: AcAccount | None, line: AutoSlipLine, cust_seq: int | None) -> dict[int, str]:
    out: dict[int, str] = {}
    if acct is None:
        return out
    for n in range(1, 5):
        item_seq = getattr(acct, f"mgmt{n}_seq")
        if not item_seq:
            continue
        v = (line.mgmt_values or {}).get(n)
        if v is None:
            item = s.get(AcMgmtItem, item_seq)
            if item is not None:
                v = (line.summary_vars or {}).get(item.mgmt_name)
                if v is None and item.value_source == "CUST" and cust_seq:
                    c = s.get(DaCust, cust_seq)
                    v = c.cust_cd if c else None
        if v is not None:
            out[n] = str(v)[:100]
    return out


def build_draft(s: Session, req: AutoSlipRequest, t: AcSlipType, *, slip_unit_seq: int, dept_seq: int | None,
                emp_seq: int | None) -> SlipDraft:
    """자동전표계정설정(`ac_auto_slip_acct`)과 자동전표환경설정으로 분개를 만든다(4.4·7.2절). 저장하지 않는다.

    계정을 정하지 못하면 `Invalid`(`errors[].block = "lines"`, `row` = 원천 행 순서).
    """
    cfg_rows = list(s.scalars(select(AcAutoSlipAcct).where(AcAutoSlipAcct.slip_type_seq == t.slip_type_seq)
                              .order_by(AcAutoSlipAcct.serl)))
    if not cfg_rows:
        raise Invalid(f"전표유형 {t.slip_type_name}의 자동전표계정설정이 없습니다.")
    errs = Errors()
    out: list[SlipRowDraft] = []
    for cr in cfg_rows:
        groups: OrderedDict[tuple, SlipRowDraft] = OrderedDict()
        for li, line in enumerate(req.lines):
            amt = _amount(line, cr.amt_source)
            if not amt:
                continue
            acct_seq = _resolve_acct(s, req, t, cr, line, li, errs)
            if acct_seq is None:
                continue
            side = cr.dr_cr
            if amt < 0:
                side, amt = ("C" if side == "D" else "D"), -amt
            cust = line.cust_seq if cr.cust_source == "ORIGIN" else None
            evid = line.evidence_cd if cr.evidence_source == "ORIGIN" else None
            cc, own_dept = _cc(s, cr.cc_source, line)
            ck, cseq = _cost_item(s, cr.cost_item_source, line)
            group = cr.group_rule or "ROW"
            if group == "CUST":
                key: tuple = (acct_seq, side, cust)
            elif group == "CASE":
                key = (acct_seq, side, cust, ck, cseq, cc, evid)
            else:
                key = ("ROW", li)
            clear = (None, None)
            if line.clear_slip_seq:
                target = s.get(AcSlipRow, (line.clear_slip_seq, line.clear_serl))
                if target is None:
                    errs.add("lines", li, "clear_slip_seq", "반제 대상 전표 행이 없습니다.")
                elif target.acct_seq == acct_seq:
                    clear = (line.clear_slip_seq, line.clear_serl)
            row = groups.get(key)
            if row is None:
                acct = s.get(AcAccount, acct_seq)
                row = SlipRowDraft(serl=0, acct_seq=acct_seq, summary=_summary(s, cr.summary_fmt, req, line, t),
                                   evidence_cd=evid, own_dept_seq=own_dept, cc_seq=cc, cost_item_kind=ck, cost_item_seq=cseq,
                                   cust_seq=cust, mgmt_values=_mgmt_values(s, acct, line, cust), origin_kind=req.origin_kind,
                                   origin_seq=req.origin_seq, origin_serl=line.origin_serl,
                                   clear_slip_seq=clear[0], clear_serl=clear[1])
                groups[key] = row
            else:
                if row.origin_serl != line.origin_serl:
                    row.origin_serl = None
                if (row.clear_slip_seq, row.clear_serl) != clear:
                    row.clear_slip_seq, row.clear_serl = None, None
            if side == "D":
                row.dr_amt += amt
            else:
                row.cr_amt += amt
        for row in groups.values():  # 같은 열쇠에서 차변·대변이 함께 생기지 않는다(차대가 열쇠에 있다)
            out.append(row)
    errs.raise_if_any("자동전표계정설정으로 분개를 만들지 못했습니다: " + (errs.items[0].message if errs else ""))
    notices: list[str] = []
    for i, row in enumerate(out, start=1):
        row.serl = i
        normalize_row(s, row, notices)
    head = SlipHeadDraft(slip_type_seq=t.slip_type_seq, acc_unit_seq=req.acc_unit_seq, slip_unit_seq=slip_unit_seq,
                         acct_date=req.acct_date, biz_unit_seq=req.biz_unit_seq, dept_seq=dept_seq, emp_seq=emp_seq,
                         remark=req.remark, origin_kind=req.origin_kind, origin_seq=req.origin_seq,
                         close_run_seq=req.close_run_seq)
    return SlipDraft(head=head, rows=out, notices=notices)


def amount_signature(rows: list[Any]) -> list[tuple[int, int, int]]:
    """계정금액 변경불가(5.16절) 비교용: (계정, 차변, 대변)의 정렬된 목록."""
    return sorted((int(r.acct_seq or 0), int(r.dr_amt or 0), int(r.cr_amt or 0)) for r in rows)


# ---------------------------------------------------------------- 채번·저장 (4.6절)


def row_values(s: Session, r: SlipRowDraft) -> dict:
    acct = s.get(AcAccount, r.acct_seq)
    vals = dict(serl=r.serl, acct_seq=r.acct_seq, cost_type=acct.cost_type if acct else None, acct_sub_seq=r.acct_sub_seq,
                dr_amt=int(r.dr_amt or 0), cr_amt=int(r.cr_amt or 0), summary=r.summary, evidence_cd=r.evidence_cd,
                own_dept_seq=r.own_dept_seq, cc_seq=r.cc_seq, cost_item_kind=r.cost_item_kind, cost_item_seq=r.cost_item_seq,
                pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, cust_seq=r.cust_seq, origin_kind=r.origin_kind, origin_seq=r.origin_seq,
                origin_serl=r.origin_serl, clear_slip_seq=r.clear_slip_seq, clear_serl=r.clear_serl)
    for n in range(1, 5):
        vals[f"mgmt{n}_value"] = (r.mgmt_values or {}).get(n)
    return vals


def new_slip_no(s: Session, acct_date: date, acc_unit_seq: int, slip_unit_seq: int) -> str:
    no = next_no("AC_SLIP", acct_date, c=acc_unit_seq, d=slip_unit_seq, session=s)
    if no is None:
        raise Conflict("전표번호 자동생성이 꺼져 있습니다(업무별외부키생성정의등록의 전표마스터번호를 확인하십시오).")
    return no


def write_slip(s: Session, head: SlipHeadDraft, rows: list[SlipRowDraft], t: AcSlipType) -> AcSlip:
    """새 전표를 채번해 저장한다(`ac_slip`·`ac_slip_row`). 검사는 부른 쪽이 먼저 한다."""
    slip = AcSlip(slip_no=new_slip_no(s, head.acct_date, head.acc_unit_seq, head.slip_unit_seq), acc_unit_seq=head.acc_unit_seq,
                  slip_unit_seq=head.slip_unit_seq, slip_type_seq=t.slip_type_seq, acct_date=head.acct_date,
                  biz_unit_seq=head.biz_unit_seq, dept_seq=head.dept_seq, emp_seq=head.emp_seq, remark=head.remark,
                  dr_total=sum(int(r.dr_amt or 0) for r in rows), cr_total=sum(int(r.cr_amt or 0) for r in rows),
                  is_approved=False, appr_status=code("1008", "상신전", session=s) if t.need_appr else None,
                  origin_kind=head.origin_kind, origin_seq=head.origin_seq, close_run_seq=head.close_run_seq)
    s.add(slip)
    s.flush()
    for r in rows:
        s.add(AcSlipRow(slip_seq=slip.slip_seq, **row_values(s, r)))
    s.flush()
    return slip


def refresh_totals(s: Session, slip: AcSlip) -> list[AcSlipRow]:
    rows = slip_rows(s, slip.slip_seq)
    slip.dr_total = sum(int(r.dr_amt or 0) for r in rows)
    slip.cr_total = sum(int(r.cr_amt or 0) for r in rows)
    return rows


# ---------------------------------------------------------------- 승인·승인취소 (4.3·5.18·7.4절)


def approve(s: Session, slip: AcSlip, t: AcSlipType, *, user_seq: int | None, approve_date: date | None, by_appr: bool,
            super_user: bool | None = None, user: Principal | None = None) -> None:
    if slip.is_approved:
        raise Conflict(f"전표 {slip.slip_no}는 이미 승인되었습니다.")
    if t.need_appr and not by_appr:
        raise Conflict(f"전표 {slip.slip_no}는 결재연동 유형이라 결재 완료로만 승인됩니다.")
    st = code_name(slip.appr_status) if slip.appr_status else None
    if not by_appr and st in ("결재중", "보류"):
        raise Conflict(f"전표 {slip.slip_no}는 결재 중입니다.")
    rows = slip_rows(s, slip.slip_seq)
    sup = is_super_user(s, user_seq) if super_user is None else super_user
    ensure_open(s, t, slip.acc_unit_seq, slip.acct_date, op="approve", has_cost=has_cost_account(s, rows), super_user=sup)
    errs = validate_rows(s, t, rows, by_appr=by_appr, user=user)
    if errs:
        raise Invalid(errs.items[0].message, errs.items)
    # 5.18절 ②: 승인일이 아니라 회계일로 회계전표번호를 매긴다
    no = next_no("AC_SLIP_APPR", slip.acct_date, c=slip.acc_unit_seq, d=slip.slip_unit_seq, session=s)
    if no is None:
        raise Conflict("회계전표번호 자동생성이 꺼져 있습니다(업무별외부키생성정의등록의 전표승인번호를 확인하십시오).")
    now = clock.now()
    slip.is_approved = True
    slip.approved_by = user_seq
    slip.approved_at = datetime.combine(approve_date, now.time()).replace(microsecond=0) if approve_date else now.replace(microsecond=0)
    slip.acct_slip_no = no
    s.flush()


def cancel_approval(s: Session, slip: AcSlip, t: AcSlipType, *, user_seq: int | None, super_user: bool | None = None) -> None:
    if not slip.is_approved:
        raise Conflict(f"전표 {slip.slip_no}는 승인되지 않았습니다.")
    if code_name(slip.appr_status) == "결재완료":
        raise Conflict(f"전표 {slip.slip_no}는 결재로 승인되어 승인취소할 수 없습니다. 고치려면 반대 전표를 새로 만드십시오.")
    rows = slip_rows(s, slip.slip_seq)
    sup = is_super_user(s, user_seq) if super_user is None else super_user
    ensure_open(s, t, slip.acc_unit_seq, slip.acct_date, op="cancel", has_cost=has_cost_account(s, rows), super_user=sup)
    # 회계전표번호는 비우고 다시 쓰지 않는다(채번 일련번호는 줄이지 않는다, 5.18절 ③)
    slip.is_approved = False
    slip.approved_by = None
    slip.approved_at = None
    slip.acct_slip_no = None
    s.flush()


# ---------------------------------------------------------------- 삭제 (4.4절)


def edit_lock_reason(s: Session, slip: AcSlip) -> str | None:
    """승인·결재 상태 때문에 고치거나 지울 수 없는 이유(4.3절 표, 7.4절 결재 중 잠금, 01 4.6절 작성중 잠금)."""
    if slip.is_approved:
        return "승인된 전표입니다. 승인취소 뒤에 고치거나 지우십시오."
    st = code_name(slip.appr_status) if slip.appr_status else None
    if st in ("결재중", "보류"):
        return "결재 중인 전표입니다."
    from ..sy.appr import assert_editable

    try:
        assert_editable(DOC_KIND, slip.slip_seq, slip.appr_status, session=s)
    except Conflict as e:
        return e.message
    return None


def delete_reason(s: Session, slip: AcSlip, t: AcSlipType, *, super_user: bool) -> str | None:
    reason = edit_lock_reason(s, slip)
    if reason:
        return reason
    rows = slip_rows(s, slip.slip_seq)
    try:
        ensure_open(s, t, slip.acc_unit_seq, slip.acct_date, op="write", has_cost=has_cost_account(s, rows), super_user=super_user)
    except Conflict as e:
        return e.message
    # [자체] 다른 전표(입금 등)가 이 전표의 행을 반제했으면 지우지 않는다(반제 대상이 사라지지 않게, 7.6절)
    if s.scalar(select(exists().where(AcSlipRow.clear_slip_seq == slip.slip_seq, AcSlipRow.slip_seq != slip.slip_seq))):
        return "다른 전표가 이 전표의 행을 반제했습니다. 그 전표를 먼저 지우십시오."
    return None


def remove_slip(s: Session, slip: AcSlip) -> None:
    for r in slip_rows(s, slip.slip_seq):
        s.delete(r)
    s.flush()
    s.delete(slip)
    s.flush()
