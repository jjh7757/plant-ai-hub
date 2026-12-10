"""03 자재(mt)가 다른 문서에 주는 처리 — MES 03 9.9절 "다른 문서에 주는 처리" 중 `mt_*`·`prod_lot_of`.
실적 쪽(`result_exists`, `pp_*`, `@pop_panel`)은 `mes/modules/pp/services.py`가 준다. 9.9절 표가 원본이다.

04·05·06과 02는 `from mes.modules.mt.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- `int | str`인 인자는 `int`면 키, `str`이면 번호로 찾는다. 찾지 못하면 예외 없이 `None`.
- 묶음을 돌려주는 처리는 dict(목록이면 dict의 list), 키 이름은 6절 컬럼 이름이다. 설계서가 키 이름을 정하지 않아 이 파일이 정한 것은
  docstring에 "(정함)"이라고 적었다. 코드 칸은 7자리 코드값을 담고 이름은 `…_name` 키를 더한다.
- 거절은 `MtReject(code, message)` 예외로 낸다(`mt_input_add`).

## 상태

| 처리 | 상태 |
|---|---|
| `mt_piece_get`, `mt_tag_get`, `prod_lot_of`(`create=False`) | 구현함 |
| `mt_scan_resolve` | 구현함(`mt/` 03 자재 앞부분 묶음) |
| `prod_lot_of(create=True)`, `mt_lineage_input`, `mt_input_add` | 구현함(2026-12-09, 03 실적 묶음. 투입 본문은 `mt/input_services.py`) |
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..md.models import MdItem
from ..pp.models import PpResult
from ..sy import services as _sy
from ..wo.models import WoPlan, WoWorkorder
from .models import MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot

__all__ = ["MtReject", "mt_piece_get", "mt_tag_get", "mt_lineage_input", "mt_input_add", "prod_lot_of", "mt_scan_resolve"]


class MtReject(Exception):
    """자재투입의 거절(`mt_input_add`, 7.16절). `code` = 거절 코드(용접재료 식별표는 `consumable`, 나머지는 7.16절), `message` = 사람이 읽을 문장,
    `detail` = 덧붙는 값. (정함)"""

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def _find(s: Session, model, pk_name: str, no_name: str, key: int | str | None):
    if key is None or isinstance(key, bool):
        return None
    if isinstance(key, int):
        return s.get(model, key)
    return s.scalars(select(model).where(getattr(model, no_name) == key)).first()


# ================================================================ 조회 (구현함)


def mt_piece_get(piece_seq: int | str, *, session: Session | None = None) -> dict | None:
    """피스 하나(9.9절 `mt_piece_get(piece_seq | piece_no)`). `int` = `piece_seq`, `str` = 피스 번호. 없으면 None.

    출력(dict). 키는 6절 컬럼 이름. `mt_piece`의 모든 컬럼(`piece_seq`, `piece_no`, `status`, `is_remnant`(잔재), `item_seq`, `lot_no`, `heat_no`
    (용해번호), `tag_seq`, `parent_piece_seq`, `length_mm`, `qty`, `unit_cd`, `pjt_no`, `unit_no` …) + (정함)
    - `status_name`, `item_no`, `item_name`
    - `tag_no`(식별표 번호), `mill_cert_no`(자재성적서번호, 식별표 값), `attach_group_seq`(성적서 첨부 묶음, 출고 통지 값)
    - `parent_chain`: 원 피스 사슬 `[피스 번호]` — 바로 위 피스부터 처음 피스까지. 원 피스가 없으면 빈 목록
    - `transfer`: 이기 {`method`(3513), `method_name`, `mark`(표시), `verified`(확인 여부: 확인 시각이 있으면 참), `verified_by`, `verified_at`}
    - `input`: 지금 `투입` 상태인 투입 {`input_seq`, `wo_seq`, `erp_wo_no`, `result_seq`, `result_no`} 또는 None

    부르는 문서: 04 이음의 모재 A·B, 06 계보.
    """
    s = _s(session)
    p = _find(s, MtPiece, "piece_seq", "piece_no", piece_seq)
    if p is None:
        return None
    out = _row(p)
    item, tag = s.get(MdItem, p.item_seq), s.get(MtIdtag, p.tag_seq)
    issue = s.get(MtIssue, tag.issue_seq) if tag else None
    chain, seen, cur = [], {p.piece_seq}, p
    while cur.parent_piece_seq and cur.parent_piece_seq not in seen:
        seen.add(cur.parent_piece_seq)
        cur = s.get(MtPiece, cur.parent_piece_seq)
        if cur is None:
            break
        chain.append(cur.piece_no)
    inp = s.scalars(select(MtInput).where(MtInput.piece_seq == p.piece_seq, MtInput.status == _sy.code("3516", "투입", session=s))
                    .order_by(MtInput.input_seq.desc())).first()
    input_info = None
    if inp is not None:
        wo, res = s.get(WoWorkorder, inp.wo_seq), s.get(PpResult, inp.result_seq)
        input_info = {"input_seq": inp.input_seq, "wo_seq": inp.wo_seq, "erp_wo_no": wo.erp_wo_no if wo else None,
                      "result_seq": inp.result_seq, "result_no": res.result_no if res else None}
    out.update(
        status_name=_name(p.status, s), item_no=item.item_no if item else None, item_name=item.item_name if item else None,
        tag_no=tag.tag_no if tag else None, mill_cert_no=tag.mill_cert_no if tag else None,
        attach_group_seq=issue.attach_group_seq if issue else None, parent_chain=chain,
        transfer={"method": p.transfer_method, "method_name": _name(p.transfer_method, s), "mark": p.transfer_mark,
                  "verified": p.verified_at is not None, "verified_by": p.verified_by, "verified_at": p.verified_at},
        input=input_info,
    )
    return out


def mt_tag_get(tag_seq: int | str, *, session: Session | None = None) -> dict | None:
    """자재식별표 하나(9.9절 `mt_tag_get(tag_seq | tag_no)`). `int` = `tag_seq`, `str` = 식별표 번호. 없으면 None.

    출력(dict): `mt_idtag`의 모든 컬럼(`tag_seq`, `tag_no`, `status`, `item_seq`, `lot_no`, `heat_no`, `mill_cert_no`, `qty`, `used_qty`, `remain_qty` …) +
    (정함)
    - `status_name`, `item_no`, `item_name`
    - `verify`: 대조 {`erp_heat_no`(ERP 값 = 식별표의 `heat_no`), `stamp_heat_no`(실물 각인), `cert_heat_no`(성적서), `result`(3512), `result_name`,
      `verified_by`, `verified_at`}
    - `issue`: 출고 통지 {`issue_seq`, `erp_out_no`, `erp_out_serl`(출고번호·행), `recv_status`, `recv_status_name`, `mill_cert_no`, `attach_group_seq`
      (성적서 첨부 묶음), `file_count`}

    부르는 문서: 04 이음의 모재(식별표)·용접재료 불출·건조, 05 ITP의 자재 성적서 포인트·부적합 대상 확인, 06 데이터북 자재 목록.
    """
    s = _s(session)
    t = _find(s, MtIdtag, "tag_seq", "tag_no", tag_seq)
    if t is None:
        return None
    out = _row(t)
    item, issue = s.get(MdItem, t.item_seq), s.get(MtIssue, t.issue_seq)
    out.update(
        status_name=_name(t.status, s), item_no=item.item_no if item else None, item_name=item.item_name if item else None,
        verify={"erp_heat_no": t.heat_no, "stamp_heat_no": t.stamp_heat_no, "cert_heat_no": t.cert_heat_no,
                "result": t.verify_result, "result_name": _name(t.verify_result, s), "verified_by": t.verified_by,
                "verified_at": t.verified_at},
        issue=({"issue_seq": issue.issue_seq, "erp_out_no": issue.erp_out_no, "erp_out_serl": issue.erp_out_serl,
                "recv_status": issue.recv_status, "recv_status_name": _name(issue.recv_status, s),
                "mill_cert_no": issue.mill_cert_no, "attach_group_seq": issue.attach_group_seq,
                "file_count": issue.file_count} if issue else None),
    )
    return out


def prod_lot_of(plan_seq: int, create: bool = False, *, session: Session | None = None) -> dict:
    """생산 Lot(9.9절 `prod_lot_of(plan_seq, create=False)`, 7.17절). 계획마다 기본 Lot 하나(`-01`).

    출력: `{prod_lot_seq: int | None, lot_no: str, pending: bool}`.

    - 기본 Lot이 있으면 `{prod_lot_seq, lot_no, pending: False}`.
    - 없고 `create`가 거짓이면 **채번하지 않고** 예정 번호 `{생산계획번호}-01`과 `pending = True`(`prod_lot_seq`는 None).
    - 없고 `create`가 참이면 01 `next_no('MT_PROD_LOT', 부모 = 생산계획번호)`로 만든다: 공장·품목·수량(계획수량)은 생산계획에서, 기본 Lot,
      상태 `생산중`, 마지막 공정 작업지시는 그 계획의 최종공정 작업지시(있으면).
    - 생산계획(`wo_plan`)이 없으면 `LookupError`.

    부르는 문서: 02 POP 목록·⑤ LOT NO, 04 이음의 모재(생산 Lot), 05 공정 이동표 머리·부적합 대상 확인,
    06 데이터북. 03의 실적 시작(7.2절 6번)이 `create=True`로 부른다.
    """
    s = _s(session)
    plan = s.get(WoPlan, plan_seq)
    if plan is None:
        raise LookupError(f"생산계획 {plan_seq}이 없습니다.")
    lot = s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == plan_seq, MtProdLot.is_default == True)  # noqa: E712
                    .order_by(MtProdLot.prod_lot_seq)).first()
    if lot is not None:
        return {"prod_lot_seq": lot.prod_lot_seq, "lot_no": lot.lot_no, "pending": False}
    if create:
        lot_no = _sy.next_no("MT_PROD_LOT", None, parent=plan.erp_plan_no, session=s)
        last = s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq == plan_seq, WoWorkorder.is_last_proc == True,  # noqa: E712
                                                          WoWorkorder.orig_wo_seq.is_(None)).order_by(WoWorkorder.wo_seq)).first()
        lot = MtProdLot(lot_no=lot_no, plant_seq=plan.plant_seq, plan_seq=plan.plan_seq, item_seq=plan.item_seq, qty=plan.plan_qty,
                        is_default=True, status=_sy.code("3517", "생산중", session=s), last_wo_seq=last)
        s.add(lot)
        s.flush()
        return {"prod_lot_seq": lot.prod_lot_seq, "lot_no": lot.lot_no, "pending": False}
    return {"prod_lot_seq": None, "lot_no": f"{plan.erp_plan_no}-01", "pending": True}


# ================================================================ 투입 (본문은 input_services)


def mt_lineage_input(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """작업지시에 투입된 자재 계보(9.9절 `mt_lineage_input(wo_seq)`). **취소된 투입도 넣는다**(상태로 가린다). 투입 일시 순.

    출력: 목록의 dict, 키(정함): `input_seq`, `result_no`, `input_kind`(3515)·`input_kind_name`, `tag_no`(식별표 번호), `piece_no`(피스 번호),
    `prod_lot_no`(생산 LotNo)와 `prod_lot_plan_no`(그 생산계획번호), `item_no`·`item_name`(품목), `lot_no`, `heat_no`(용해번호),
    `mill_cert_no`(자재성적서번호), `attach_group_seq`(성적서 첨부 묶음), `qty`, `unit_cd`, `input_at`, `status`·`status_name`(3516).

    부르는 문서: 06 계보 색인, 03-10. 근거: 03 9.9절, 6.7절.
    """
    from . import input_services as mi

    return mi.lineage(wo_seq, session=session)


def mt_input_add(result_seq: int, src: dict, qty: Any, ctx: dict, *, session: Session | None = None) -> int:
    """자재투입(9.9절 `mt_input_add(result_seq, src, qty, ctx)`, 7.16절).

    - `src` = {`piece_seq` | `tag_seq` | `prod_lot_seq`}(셋 중 하나). `qty` = 투입 수량(기준단위). 피스는 그 피스 전부, 생산 Lot은 Lot 수량 전부라
      `qty`를 보지 않는다(None 가능). 식별표는 0 < `qty` ≤ 남은 수량.
    - `ctx` = 작업자·단말(정함): `worker_seq`, `term_seq`, 선택 `confirm_other_wo`(다른 작업지시로 출고된 같은 프로젝트·호기 자재의 경고를 확인함).
    - 출력: `input_seq`(int). 피스 → `투입`, 식별표 사용 수량 +(0이면 `사용완료`), 생산 Lot → `상위투입`. 작업이력 `투입`. 실적이 이미 종료됐으면
      IF-MES-06을 바로 쌓는다(작업중이면 종료 때).
    - 거절: `MtReject(code)` 예외(코드 목록은 `mt/input_services.py` 머리말). **용접재료 식별표(04 `wd_consumable`의 품목)는 `consumable`**,
      열린 실적이 아니면 `no_open_result`, 정지 중이면 `paused`, 다른 프로젝트·호기는 `other_project`, 다른 작업지시 출고는 `other_wo`
      (`detail.confirmable`이 참이면 `ctx.confirm_other_wo`로 다시 부른다). 커밋하지 않는다.

    부르는 문서: 04 용접 패널(모재 피스·식별표·생산 Lot을 그 자리에서 투입), 03 P03-07.
    """
    from . import input_services as mi

    return mi.input_add(result_seq, src, qty, ctx, session=session)


_PIECE_RE = re.compile(r"^MI\d{12}-\d{2}$")
_TAG_RE = re.compile(r"^MI\d{12}$")


def mt_scan_resolve(code: str, *, session: Session | None = None) -> dict | None:
    """QR·바코드 글을 대상으로 푼다(9.9절 `mt_scan_resolve(code)`). 9.10절 `GET /api/v1/pop/mt/scan`과 같은 규칙이다.

    출력: `{kind: "식별표" | "피스" | "생산Lot", seq: int, no: str}` 또는 None. 이음 꼬리표는 04 형식이므로 None이다.

    규칙(정함): 앞뒤 공백을 떼고 식별표·피스 번호는 대소문자를 가리지 않는다.
    ① `MI` + 12자리 + `-` + 2자리 → 피스 번호 ② `MI` + 12자리 → 식별표 번호 ③ 그 밖은 생산 LotNo(`{생산계획번호}-{2자리}`)와 같은 글이면 생산Lot.
    글 모양이 맞아도 그 번호가 DB에 없으면 None이다(없는 번호를 있는 것처럼 돌려주지 않는다).

    부르는 문서: 06 P06-01 `LOT-추적`의 스캔, 03 P03-07·P03-09·P03-10.
    """
    s = _s(session)
    text = (code or "").strip()
    if not text or len(text) > 60:
        return None
    up = text.upper()
    if _PIECE_RE.match(up):
        seq = s.scalar(select(MtPiece.piece_seq).where(MtPiece.piece_no == up))
        return {"kind": "피스", "seq": seq, "no": up} if seq is not None else None
    if _TAG_RE.match(up):
        seq = s.scalar(select(MtIdtag.tag_seq).where(MtIdtag.tag_no == up))
        return {"kind": "식별표", "seq": seq, "no": up} if seq is not None else None
    row = s.execute(select(MtProdLot.prod_lot_seq, MtProdLot.lot_no).where(MtProdLot.lot_no == text)).first()
    return {"kind": "생산Lot", "seq": row[0], "no": row[1]} if row is not None else None
