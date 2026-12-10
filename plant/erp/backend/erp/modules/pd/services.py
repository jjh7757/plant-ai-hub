"""생산(pd)이 다른 모듈에 주는 처리 — ERP 04 5.1.3절(품목별공정흐름유형 붙이기), 7.2절(재료자원 진행수량 조회).

계약은 `lg/services.py`와 같은 규칙이다(세션 `s`를 받고 `commit()`하지 않으며, 업무 오류는 `Invalid`·`Conflict`로 던진다).
본문이 없는 함수는 `NotImplementedError`이고 `PENDING`에 이름이 있다.

| 처리 | 부르는 곳 |
|---|---|
| `attach_item_routing` | 02 S33 프로젝트재료자원등록 저장(조달구분 사내제작인 비표준품을 만들 때) |
| `req_progress_qty` | 02 재료자원 진행수량 갱신 처리(03·04의 조회 처리로 다시 센다) |
| `create_prod_in` | 04 안: 작업실적 저장의 자동입고(7.5절), 최종검사 합격의 자동입고(7.7절), 생산입고입력 |

생산 마스터(공정·워크센터 등)의 변경을 MES로 내리는 일(IF-MES-01)과 06의 코스트센터 처리를 부르는 일은 화면 저장에서 한다(NEEDS.md).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound

from .models import PdItemRouting, PdReqRow, PdRoutingType

PENDING: list[str] = []


# ============================================================================ 품목별공정흐름유형 붙이기 (5.1.3절)

def attach_item_routing(s: Session, *, item_seq: int, routing_seq: int) -> int | None:
    """품목별공정흐름유형 붙이기 처리 (ERP 04 5.1.3절). 02가 사내제작 품목을 자동 생성할 때 같은 트랜잭션에서 부른다.

    인자:
        item_seq: 01 `da_item`.
        routing_seq: `pd_routing_type`(유형 + 차수 한 줄). 02의 품목생성기본값 `pj_item_default.routing_seq`를 그대로 넘긴다.
            기본 공정흐름유형이 비어 있으면 02는 이 처리를 부르지 않는다.

    반환: 새로 만든 `pd_item_routing.item_routing_seq`. 그 품목에 같은 유형·차수가 이미 있으면 아무것도 하지 않고 `None`.

    던지는 오류: NotFound(404) — `routing_seq`가 없음. Invalid(422) — 사용여부가 꺼진 유형·차수.

    같은 트랜잭션에서 하는 일: 같은 (품목, 유형·차수)가 없으면 `pd_item_routing` 행을 만들고, 그 품목에 기본 유형이 아직 없으면
    이 행을 기본(`is_default`)으로 둔다. 만든 행은 품목별공정흐름유형등록에서 보이고 IF-MES-01 `item-routings`로 같은 트랜잭션에서
    대기열에 쌓는다(호출한 쪽이 따로 쌓을 필요가 없다).
    """
    routing = s.get(PdRoutingType, routing_seq)
    if routing is None:
        raise NotFound("공정흐름유형·차수가 없습니다.")
    if not routing.use_yn:
        raise Invalid("사용하지 않는 공정흐름유형·차수입니다.")
    exists = s.scalars(select(PdItemRouting.item_routing_seq).where(
        PdItemRouting.item_seq == item_seq, PdItemRouting.routing_seq == routing_seq)).first()
    if exists is not None:
        return None
    has_default = s.scalars(select(PdItemRouting.item_routing_seq).where(
        PdItemRouting.item_seq == item_seq, PdItemRouting.is_default == True)).first() is not None  # noqa: E712
    row = PdItemRouting(item_seq=item_seq, routing_seq=routing_seq, is_default=not has_default)
    s.add(row)
    s.flush()
    from .interfaces.master import enqueue_item_routing

    enqueue_item_routing(s, row)  # 3.4절 "저장할 때 IF-MES-01 즉시 송신": 만든 행을 같은 트랜잭션에서 대기열에 쌓는다
    return row.item_routing_seq


# ============================================================================ 재료자원 진행수량 조회 (7.2절)

@dataclass
class ReqProgress:
    """재료자원 행 하나의 생산의뢰 단계 수량. `by_unit`의 키는 호기(`unit_seq`), 호기 공통은 0."""

    pjt_seq: int
    bom_serl: int
    total: Decimal = Decimal(0)
    by_unit: dict[int, Decimal] = field(default_factory=dict)


def req_progress_qty(s: Session, *, pjt_seq: int, bom_serl: int) -> ReqProgress:
    """재료자원 진행수량 조회 처리 (ERP 04 7.2절). 02가 재료자원 행의 진행수량을 셀 때 부른다.

    인자: `pjt_seq`, `bom_serl`(02 `pj_bom.serl`). 원천은 `from_kind = 'PJBOM'`, `from_seq = pjt_seq`, `from_serl = bom_serl`인
    생산의뢰 행이다.
    반환: `ReqProgress` — 의뢰수량의 합에서 중단된 행(진행상태 `중단`)의 잔량(의뢰수량 − 계획수량)을 뺀 값, 호기별(`unit_seq`,
    호기 공통은 0)로도 같다. 삭제된 의뢰 행은 이미 없으므로 세지 않는다. 의뢰가 없으면 합 0, `by_unit` 빈 사전.
    던지는 오류: 없음.
    """
    stopped = code("6016", "중단", session=s)
    out = ReqProgress(pjt_seq=pjt_seq, bom_serl=bom_serl)
    rows = s.execute(select(PdReqRow.unit_seq, PdReqRow.req_qty, PdReqRow.plan_qty, PdReqRow.progress).where(
        PdReqRow.from_kind == "PJBOM", PdReqRow.from_seq == pjt_seq, PdReqRow.from_serl == bom_serl))
    for unit_seq, req_qty, plan_qty, progress in rows:
        qty = Decimal(req_qty or 0)
        if progress == stopped:
            qty -= max(Decimal(req_qty or 0) - Decimal(plan_qty or 0), Decimal(0))
        key = unit_seq or 0
        out.by_unit[key] = out.by_unit.get(key, Decimal(0)) + qty
        out.total += qty
    return out


def req_progress_total(s: Session, pjt_seq: int, serl: int) -> Decimal:
    """`req_progress_qty`의 합계 하나. 02의 등록 자리 `register_bom_progress_source(fn(s, pjt_seq, serl) -> Decimal)`에 그대로 등록하는 모양이다
    (`codehelps/extension_points.py`가 가져올 때 한 번 등록한다)."""
    return req_progress_qty(s, pjt_seq=pjt_seq, bom_serl=serl).total


# ============================================================================ 생산입고 생성 (5.4.10절, 7.5·7.7절 — 04 안)

def create_prod_in(
    s: Session, *, result_seq: int, in_qty: Decimal, in_date: date | None = None, wh_seq: int | None = None,
    is_auto: bool = True, final_insp_seq: int | None = None,
) -> tuple[int, int]:
    """생산입고 생성 처리 (ERP 04 5.4.10절, 7.5·7.7절). 작업실적 저장의 자동입고, 최종검사 합격의 자동입고, 생산입고입력이 같이 쓴다.

    인자:
        result_seq: 최종 공정 작업실적(`pd_work_result`). 재작업 작업지시의 실적은 입고 대상이 아니다.
        in_qty: 입고수량(기준단위). 실적별 입고 누계는 양품수량(검사품은 합격수량)을 넘을 수 없다.
        in_date: 입고일(없으면 오늘). wh_seq: 없으면 생산사업장별생산품목의 생산입고기본창고.
        is_auto: 자동입고 여부(머리의 `is_auto`).
        final_insp_seq: 최종검사로 합격해 입고하면 그 `qc_final_insp.insp_seq`.

    반환: (`prod_in_seq`, `serl`).

    던지는 오류:
        Invalid(422): 수량 초과·창고 없음·재작업 실적.
        Conflict(409): 7.7절 차단 조건(공정검사 최종 판정이 합격이 아님, 미결 부적합), 수불마감된 달.
        (수불 기록의 오류 — 마감·마이너스 아님 — 는 `lg.services.record_ledger`의 것이 그대로 올라온다.)

    같은 트랜잭션에서 하는 일: 채번 규칙 `PD_PROD_IN`으로 생산입고 머리·명세를 만들고, `lg.services.register_lot`로 생산 Lot
    (`pd_work_result.lot_no`)을 등록하고, `record_ledger`로 원장 `생산입고`(원천 `PDIN`)를 쓴다. 프로젝트 행은 프로젝트·호기 축의
    프로젝트 재고로 들어가고 사내제작 품목이므로 금액 없는 수량 수불이다(평가대상은 품목에서 읽는다). 실적의 `in_qty`·`in_status`와
    작업지시의 완료 조건(7.8절)을 갱신한다.

    본문은 `prodin_services.create`다(생산입고입력 화면의 저장과 같은 `add_row`를 쓴다). 실패하면 이 호출이 쓴 것은 savepoint로 되돌아간다.
    """
    from . import prodin_services

    return prodin_services.create(s, result_seq=result_seq, in_qty=in_qty, in_date=in_date, wh_seq=wh_seq, is_auto=is_auto,
                                  final_insp_seq=final_insp_seq)


# ============================================================================ 등록형 확장점이 쓰는 검사 (ERP 01 da.services에 등록, 6절 표)

def wh_in_use_reason(s: Session, wh_seq: int) -> str | None:
    """`register_in_use_check("da_wh", …)`: 생산 문서가 쓰는 창고면 사유, 아니면 `None`. 생산입고 명세·워크센터 현장창고·생산사업장별생산품목의
    입고창고·자재투입의 현장창고·제품별공정별소요자재의 출고창고를 본다."""
    from .models import PdItemProcMat, PdMatInput, PdProdInRow, PdSiteItem, PdWorkcenter

    checks = [
        (PdProdInRow.wh_seq, "생산입고 문서가 쓰는 창고"), (PdWorkcenter.field_wh_seq, "워크센터의 현장창고로 쓰는 창고"),
        (PdSiteItem.in_wh_seq, "생산입고기본창고로 쓰는 창고"), (PdMatInput.field_wh_seq, "자재투입 문서가 쓰는 창고"),
        (PdItemProcMat.out_wh_seq, "소요자재 출고창고로 쓰는 창고"),
    ]
    for col, reason in checks:
        if s.scalars(select(col).where(col == wh_seq).limit(1)).first() is not None:
            return reason
    return None


def item_unit_use_reason(s: Session, item_seq: int, unit_seq: int) -> str | None:
    """`register_item_unit_use_check`: 생산 문서가 그 품목의 그 단위를 쓰면 사유(환산값 변경을 막는다), 아니면 `None`.

    생산 문서의 단위 칸 `unit_cd`는 칸 이름만 그대로이고 값은 01 `da_unit.unit_seq`(int)다. 키로 바로 비교한다.
    """
    from .models import PdBom, PdItemProcMat, PdMatInput

    checks = [
        (PdReqRow.item_seq, PdReqRow.unit_cd, "생산의뢰가 쓴 단위"),
        (PdItemProcMat.mat_item_seq, PdItemProcMat.unit_cd, "제품별공정별소요자재가 쓴 단위"),
        (PdBom.child_item_seq, PdBom.unit_cd, "BOM이 쓴 단위"),
        (PdMatInput.mat_item_seq, PdMatInput.unit_cd, "자재투입이 쓴 단위"),
    ]
    for item_col, unit_col, reason in checks:
        if s.scalars(select(item_col).where(item_col == item_seq, unit_col == unit_seq).limit(1)).first() is not None:
            return reason
    return None



# ============================================================================ 기준정보 화면 도우미 (ERP 04 5.1·5.2절)

# 04 안(pd_·qc_·lg_) 테이블 이름 → 사람이 읽는 이름. 모르는 테이블은 이름 그대로 보인다.
_USE_LABELS = {
    "pd_routing_step": "공정흐름유형의 공정 순서", "pd_item_routing": "품목별공정흐름유형", "pd_item_proc_wc": "제품별공정별워크센터",
    "pd_item_proc_mat": "제품별공정별소요자재", "pd_site_item": "생산사업장별생산품목", "pd_plan": "생산계획",
    "pd_workorder": "작업지시", "pd_work_result": "작업실적", "pd_work_labor": "작업 노무실적", "pd_mat_input": "자재투입",
    "qc_proc_insp_item": "공정별검사항목", "qc_proc_insp": "공정검사 결과", "qc_defect_type": "불량유형", "qc_ncr": "부적합",
    "qc_insp_req": "검사의뢰", "qc_incoming_insp": "수입검사", "qc_final_insp": "최종검사",
}


def used_in(s: Session, column: str, value: int, *, exclude: tuple[str, ...] = (), only: tuple[str, ...] | None = None) -> str | None:
    """04 안(`pd_`·`qc_`·`lg_` 접두) 테이블 가운데 `column` 칸이 `value`인 행이 있는 첫 테이블의 이름을 돌려준다(없으면 `None`).

    다른 문서가 쓰는 기준정보의 삭제를 막는 검사다(5.1절 규칙). 04 안의 테이블은 직접 읽는다. 테이블이 늘어도 칸 이름(`proc_seq`,
    `routing_seq`, `wc_seq`, `insp_item_seq` …)이 같으면 따로 고치지 않아도 걸린다. `exclude`는 기준 테이블 자신과 같이 지워지는 하위 테이블,
    `only`는 이 테이블들만 본다.
    """
    from sqlalchemy import func

    from ...db import Base

    for t in Base.metadata.sorted_tables:
        if not t.name.startswith(("pd_", "qc_", "lg_")) or column not in t.c or t.name in exclude:
            continue
        pk = [c.name for c in t.primary_key.columns]
        if pk == [column]:  # 그 칸이 하나뿐인 키인 테이블은 기준 테이블 자신이다
            continue
        if only is not None and t.name not in only:
            continue
        if s.scalar(select(func.count()).select_from(t).where(t.c[column] == value)):
            return _USE_LABELS.get(t.name, t.name)
    return None


def next_routing_rev(s: Session, routing_cd: str) -> str:
    """차수등록(5.1.2절): 그 유형코드의 가장 큰 차수 + 1을 두 자리로. 99를 넘으면 `Invalid`."""
    revs = [int(r) for r in s.scalars(select(PdRoutingType.routing_rev).where(PdRoutingType.routing_cd == routing_cd))
            if str(r).isdigit()]
    nxt = (max(revs) if revs else 0) + 1
    if nxt > 99:
        raise Invalid("공정흐름차수는 99까지입니다.")
    return f"{nxt:02d}"


def sync_workcenter_cost_center(s: Session, wc, before: dict | None) -> None:
    """워크센터 저장 뒤 06의 코스트센터 처리를 부른다(5.1.5절, 06 4.5절, `NEEDS.md` 14~16번). 같은 트랜잭션이다.

    `before`: 저장 전 값 `{"name", "dept", "biz_unit", "use_yn"}`(새 워크센터면 `None`). 04는 06의 테이블에 직접 쓰지 않는다.
    - 첫 저장(또는 코스트센터가 아직 없는 옛 행): 생성 처리 → `wc.cc_seq`.
    - 이름·생산부서(책임부서)·사업단위가 바뀜: 변경 처리.
    - 사용여부를 끔: 사용중지 처리. 다시 켬: 변경 처리(사용 켬).
    """
    from ..co.services import create_cost_center, stop_cost_center, update_cost_center

    kw = {"name": wc.wc_name, "biz_unit_seq": wc.biz_unit_seq, "resp_dept_seq": wc.prod_dept_seq}
    if before is None or wc.cc_seq is None:
        wc.cc_seq = create_cost_center(s, "WorkCenter", wc.wc_seq, code_value=wc.wc_cd, **kw)
        if not wc.use_yn and wc.cc_seq is not None:
            stop_cost_center(s, "WorkCenter", wc.wc_seq)
        return
    changed = (before["name"] != wc.wc_name or before["dept"] != wc.prod_dept_seq or before["biz_unit"] != wc.biz_unit_seq)
    if wc.use_yn and not before["use_yn"]:
        update_cost_center(s, "WorkCenter", wc.wc_seq, use_yn=True, **kw)
    elif changed:
        update_cost_center(s, "WorkCenter", wc.wc_seq, **kw)
    if not wc.use_yn and before["use_yn"]:
        stop_cost_center(s, "WorkCenter", wc.wc_seq)


def delete_workcenter_cost_center(s: Session, wc) -> str | None:
    """워크센터 삭제 때 06의 코스트센터 삭제 처리(5.1.5절, `NEEDS.md` 17번). `"삭제"`·`"사용중지"`(쓰인 코스트센터)·`None`(없음)."""
    from ..co.services import delete_cost_center

    return delete_cost_center(s, "WorkCenter", wc.wc_seq)


def item_routing_used_in(s: Session, item_seq: int, routing_seq: int) -> str | None:
    """품목에 붙은 (유형·차수)를 쓰는 04 문서(생산계획·작업지시·제품별공정별워크센터·소요자재·생산사업장별생산품목)의 이름, 없으면 `None`.

    품목별공정흐름유형등록의 삭제·유형 바꾸기를 막는다(5.1.3절). 칸 `item_seq`와 `routing_seq`를 함께 가진 04 테이블을 본다.
    """
    from sqlalchemy import func

    from ...db import Base

    for t in Base.metadata.sorted_tables:
        if (not t.name.startswith(("pd_", "qc_", "lg_")) or t.name == "pd_item_routing"
                or "item_seq" not in t.c or "routing_seq" not in t.c):
            continue
        if s.scalar(select(func.count()).select_from(t).where(t.c.item_seq == item_seq, t.c.routing_seq == routing_seq)):
            return _USE_LABELS.get(t.name, t.name)
    return None


def item_in_use_reason(s: Session, item_seq: int) -> str | None:
    """`register_in_use_check("da_item", …)`: 생산 문서·기준정보가 그 품목을 쓰면 어느 표가 쓰는지 사유, 아니면 `None`. 품목 삭제를 막는다(읽기만)."""
    from .models import (
        PdBom, PdItemProcMat, PdItemProcWc, PdMatInput, PdPlan, PdProdInRow, PdSiteItem, PdWorkorder, PdWorkResult,
    )

    checks = [
        (PdBom.parent_item_seq, "생산 BOM의 부모 품목으로"), (PdBom.child_item_seq, "생산 BOM의 자식 품목으로"),
        (PdItemRouting.item_seq, "품목별공정흐름유형에서"), (PdItemProcMat.item_seq, "제품별공정별소요자재의 제품으로"),
        (PdItemProcMat.mat_item_seq, "제품별공정별소요자재의 자재로"), (PdItemProcWc.item_seq, "제품별공정별워크센터에서"),
        (PdSiteItem.item_seq, "생산사업장별생산품목에서"), (PdReqRow.item_seq, "생산의뢰에서"), (PdPlan.item_seq, "생산계획에서"),
        (PdWorkorder.item_seq, "작업지시에서"), (PdWorkResult.item_seq, "작업실적에서"), (PdMatInput.mat_item_seq, "자재투입에서"),
        (PdProdInRow.item_seq, "생산입고에서"),
    ]
    for col, where in checks:
        if s.scalars(select(col).where(col == item_seq).limit(1)).first() is not None:
            return f"{where} 사용 중인 품목입니다"
    return None


def unit_in_use_reason(s: Session, unit_seq: int) -> str | None:
    """`register_in_use_check("da_unit", …)`: 생산 문서가 단위를 `unit_cd`(값은 `da_unit.unit_seq`)로 쓰면 사유, 아니면 `None`."""
    from .models import PdBom, PdItemProcMat, PdMatInput

    checks = [(PdReqRow.unit_cd, "생산의뢰"), (PdItemProcMat.unit_cd, "제품별공정별소요자재"), (PdBom.unit_cd, "생산 BOM"), (PdMatInput.unit_cd, "자재투입")]
    for col, where in checks:
        if s.scalars(select(col).where(col == unit_seq).limit(1)).first() is not None:
            return f"{where}에서 사용 중인 단위입니다"
    return None
