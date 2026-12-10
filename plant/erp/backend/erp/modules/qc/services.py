"""품질(qc)이 다른 모듈에 주는 처리 — ERP 04 6.5절(검사의뢰 생성, 호기 미결 부적합 조회)과 7.6·7.7절(공정검사 최종 판정, 합격 차단 조건).

계약은 `lg/services.py`와 같은 규칙이다(세션 `s`를 받고 `commit()`하지 않으며, 업무 오류는 `Invalid`·`Conflict`로 던진다).
본문이 없는 함수는 `NotImplementedError`이고 `PENDING`에 이름이 있다.

| 처리 | 부르는 곳 |
|---|---|
| `create_insp_req` | 03 구매납품 저장(미검사 행, `PUDELV`), 04 작업실적 저장(최종검사 대상 최종 공정 실적, `PDRES`) |
| `open_ncr_of_unit` | 02 프로젝트거래명세서(S47) 저장 |
| `proc_insp_final_judge`, `open_ncr_blockers` | 04 안: 최종검사관리·생산입고입력(7.7절 차단 조건), 프로젝트공정검사결과조회 |
| `cancel_insp_req` | 04 작업실적 삭제·취소(`PDRES`), 03 납품 행 삭제(`PUDELV`) — 검사가 시작되지 않은 의뢰만 지운다 |

03의 구매입고 생성 처리를 부르는 쪽은 이 모듈의 수입검사입력(5.5.2절)이다. 그 호출은 `NEEDS.md`에 있다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.numbering import next_no

from ..da.models import DaItem
from ..pd.models import PdProc
from .models import QcInspReq, QcNcr, QcNcrRework, QcProcInsp, QcProcInspItem

PENDING: list[str] = []

_INSP_SRC = {"수입검사": "PUDELV", "최종검사": "PDRES"}  # 검사종류 → 원천 종류 (6.5절)


def _dec(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))

# 공정검사 최종 판정 값(7.6절). 사용자정의코드(6034)에는 `미완료`가 없으므로 문자 그대로 쓴다. `합격`·`불합격`은 6034의 이름이다.
JUDGE_PASS, JUDGE_FAIL, JUDGE_INCOMPLETE = "합격", "불합격", "미완료"


# ============================================================================ 검사의뢰 생성 (6.5절)

def create_insp_req(
    s: Session, *, insp_kind: str, src_kind: str, src_seq: int, src_serl: int | None = None,
    item_seq: int, req_qty: Decimal, req_date: date | None = None, biz_unit_seq: int | None = None,
    lot_seq: int | None = None, pjt_seq: int | None = None, unit_seq: int | None = None, cust_seq: int | None = None,
) -> int:
    """검사의뢰 생성 처리 (ERP 04 6.5절). 검사의뢰는 이 처리로만 만든다.

    인자:
        insp_kind: 검사종류(6031). `"수입검사"` 또는 `"최종검사"`(이름) — 코드값도 받는다.
        src_kind: `"PUDELV"`(03 `pu_delv_row`) 또는 `"PDRES"`(04 `pd_work_result`).
        src_seq, src_serl: 원천 키. `PUDELV`면 (`delv_seq`, `serl`), `PDRES`면 (`result_seq`, `None`).
        item_seq, req_qty: 품목과 의뢰수량(기준단위, `Decimal`).
        req_date: 의뢰일(없으면 오늘). biz_unit_seq: 비우면 원천 행의 사업단위.
        lot_seq, pjt_seq, unit_seq: Lot과 프로젝트·호기.
        cust_seq: 수입검사의 거래처. 비우면 원천 납품 행(03 `pu_delv`)에서 읽는다(03 테이블은 읽기만 한다).

    반환: `insp_req_seq`.

    던지는 오류:
        Invalid(422): `insp_kind`·`src_kind` 조합이 틀림(수입검사는 `PUDELV`, 최종검사는 `PDRES`), 수량이 0 이하.
        Conflict(409): 같은 원천 키의 의뢰가 이미 있고 검사가 시작됐음(`insp_status`가 미검사가 아니거나 `insp_qty > 0`). 사유를 돌려준다.

    같은 트랜잭션에서 하는 일: 채번 규칙 `QC_INSP_REQ`로 의뢰번호를 만들고 검사구분 `미검사`로 만든다. 같은 원천 키의 의뢰가 이미 있으면
    새로 만들지 않고 수량·Lot·프로젝트·호기를 고쳐 그 키를 돌려준다.
    """
    kind_name = code_name(insp_kind, session=s) if len(insp_kind) == 7 and insp_kind.isdigit() else insp_kind
    expected = _INSP_SRC.get(kind_name)
    if expected is None:
        raise Invalid(f"검사종류는 수입검사 또는 최종검사여야 합니다: {insp_kind}")
    if src_kind != expected:
        raise Invalid(f"{kind_name}의 원천 종류는 {expected}입니다: {src_kind}")
    if src_kind == "PUDELV" and src_serl is None:
        raise Invalid("납품 행의 검사의뢰는 납품 행 번호(src_serl)가 있어야 합니다.")
    if src_kind == "PDRES":
        src_serl = None
    req_qty = _dec(req_qty).quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
    if req_qty <= 0:
        raise Invalid("의뢰수량은 0보다 커야 합니다.")
    if s.get(DaItem, item_seq) is None:
        raise Invalid(f"품목을 찾을 수 없습니다: {item_seq}")

    q = select(QcInspReq).where(QcInspReq.src_kind == src_kind, QcInspReq.src_seq == src_seq)
    q = q.where(QcInspReq.src_serl.is_(None) if src_serl is None else QcInspReq.src_serl == src_serl)
    req = s.scalars(q).first()
    if req is not None:
        not_started = (req.insp_status in (None, code("6030", "미검사", session=s))) and _dec(req.insp_qty or 0) == 0
        if not not_started:
            raise Conflict(f"이미 검사가 시작된 검사의뢰({req.insp_req_no})라 고칠 수 없습니다.")
        req.req_qty, req.lot_seq, req.pjt_seq, req.unit_seq, req.item_seq = req_qty, lot_seq, pjt_seq, unit_seq, item_seq
        if cust_seq is not None:
            req.cust_seq = cust_seq
        s.flush()
        return req.insp_req_seq

    # 원천 문서에서 사업단위·거래처를 읽는다(다른 모듈 테이블은 읽기만 한다).
    src_biz, src_cust = None, None
    if src_kind == "PUDELV":
        from ..pu.models import PuDelv

        head = s.get(PuDelv, src_seq)
        if head is not None:
            src_biz, src_cust = head.biz_unit_seq, head.cust_seq
    else:
        from ..pd.models import PdWorkResult

        res = s.get(PdWorkResult, src_seq)
        if res is not None:
            src_biz = res.biz_unit_seq
    req_date = req_date or clock.today()
    no = next_no("QC_INSP_REQ", req_date, session=s)
    if no is None:
        raise Invalid("채번 규칙 QC_INSP_REQ의 자동생성이 꺼져 있어 검사의뢰번호를 만들 수 없습니다.")
    req = QcInspReq(
        insp_req_no=no, req_date=req_date, insp_kind=code("6031", kind_name, session=s), src_kind=src_kind, src_seq=src_seq,
        src_serl=src_serl, cust_seq=cust_seq if cust_seq is not None else src_cust, item_seq=item_seq, req_qty=req_qty,
        insp_qty=Decimal(0), lot_seq=lot_seq, pjt_seq=pjt_seq, unit_seq=unit_seq,
        insp_status=code("6030", "미검사", session=s), biz_unit_seq=biz_unit_seq if biz_unit_seq is not None else src_biz)
    s.add(req)
    s.flush()
    return req.insp_req_seq


# ============================================================================ 호기 미결 부적합 조회 (6.5절)

@dataclass
class OpenNcr:
    ncr_seq: int
    ncr_no: str
    issue_date: date | None
    target_desc: str | None
    disp_kind: str | None  # 처리유형 이름(재작업·보수·특채·폐기)
    status: str | None  # 상태 이름(발행·처리중·재검사대기)


@dataclass
class OpenNcrResult:
    unit_seq: int
    count: int
    items: list[OpenNcr] = field(default_factory=list)


def open_ncr_of_unit(s: Session, *, unit_seq: int) -> OpenNcrResult:
    """호기 미결 부적합 조회 처리 (ERP 04 6.5절). 02가 프로젝트거래명세서(S47)를 저장할 때 호기마다 부른다. 02는 `qc_ncr`을 직접 읽지 않는다.

    인자: `unit_seq` — 02 `pj_unit`(호기).
    반환: `OpenNcrResult` — 그 호기(`qc_ncr.unit_seq`)의 부적합 중 상태(6036)가 `종결`이 아닌 것의 건수와 목록
        (부적합번호, 발행일, 대상, 처리유형, 상태). 발행일·부적합번호 순.
    던지는 오류: 없음. 02는 이 결과를 확인 창의 경고에만 쓰고 저장을 막지 않는다.
    """
    closed = code("6036", "종결", session=s)
    rows = list(s.scalars(
        select(QcNcr).where(QcNcr.unit_seq == unit_seq, (QcNcr.status.is_(None)) | (QcNcr.status != closed))
        .order_by(QcNcr.issue_date, QcNcr.ncr_no)))
    items = [OpenNcr(r.ncr_seq, r.ncr_no, r.issue_date, r.target_desc, code_name(r.disp_kind, session=s),
                     code_name(r.status, session=s)) for r in rows]
    return OpenNcrResult(unit_seq=unit_seq, count=len(items), items=items)


# ============================================================================ 공정검사 최종 판정 (7.6절)·합격 차단 조건 (7.7절)

@dataclass
class _ProcCtx:
    """한 생산계획의 작업지시·공정검사 결과를 한 번만 읽어 공정마다 판정할 때 쓴다."""

    wo_seqs: list[int] = field(default_factory=list)
    wo_of_proc: dict[int, list[int]] = field(default_factory=dict)
    step_of_proc: dict[int, int] = field(default_factory=dict)
    results: list = field(default_factory=list)  # 그 계획의 QcProcInsp 줄
    insp_nos_of_proc: dict[int, set] = field(default_factory=dict)
    insp_nos_all: set = field(default_factory=set)
    counts: dict[int, tuple[int, int]] = field(default_factory=dict)  # proc_seq → (필수 (검사항목, 검사주체) 수, 합격 수). `_judge_proc`가 채운다


def _proc_ctx(s: Session, plan_seq: int) -> _ProcCtx:
    from ..pd.models import PdWorkorder

    pc = _ProcCtx()
    for wo in s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == plan_seq).order_by(PdWorkorder.step_no, PdWorkorder.wo_seq)):
        pc.wo_seqs.append(wo.wo_seq)
        if wo.proc_seq is not None:
            pc.wo_of_proc.setdefault(wo.proc_seq, []).append(wo.wo_seq)
            pc.step_of_proc.setdefault(wo.proc_seq, wo.step_no or 0)
    pc.results = list(s.scalars(select(QcProcInsp).where(QcProcInsp.plan_seq == plan_seq)))
    for r in pc.results:
        pc.insp_nos_all.add(r.mes_insp_no)
        if r.proc_seq is not None:
            pc.insp_nos_of_proc.setdefault(r.proc_seq, set()).add(r.mes_insp_no)
    return pc


def _rev_no(rev: str | None) -> int:
    """보수차수 `R0`, `R1` … → 정수(없으면 −1)."""
    try:
        return int(str(rev)[1:]) if rev else -1
    except ValueError:
        return -1


def _is_open_ncr(s: Session):
    return (QcNcr.status.is_(None)) | (QcNcr.status != code("6036", "종결", session=s))


def _open_ncrs(s: Session, wo_seqs: set[int], insp_nos: set[str]) -> list[QcNcr]:
    """작업지시에 걸렸거나 발견 검사번호가 그 검사인 미결(상태가 `종결`이 아닌, 비어 있어도 미결) 부적합."""
    conds = []
    if wo_seqs:
        conds.append(QcNcr.wo_seq.in_(wo_seqs))
    if insp_nos:
        conds.append(QcNcr.found_insp_no.in_(insp_nos))
    if not conds:
        return []
    return list(s.scalars(select(QcNcr).where(_is_open_ncr(s), or_(*conds)).order_by(QcNcr.issue_date, QcNcr.ncr_no)))


def _judge_proc(s: Session, plan_seq: int, proc_seq: int, pc: _ProcCtx) -> tuple[str, str]:
    """(판정, 사유). `_judge_proc_counts`의 앞 둘. 7.6절: 필수 (검사항목, 검사주체)마다 그 주체의 가장 최근 결과(보수차수 큰 것, 같으면 검사일 늦은 것)를 본다."""
    ok, fail = code("6034", "합격", session=s), code("6034", "불합격", session=s)
    required = list(s.scalars(select(QcProcInspItem).where(QcProcInspItem.proc_seq == proc_seq, QcProcInspItem.is_required == True)))  # noqa: E712
    n_fail = n_missing = n_ok = 0
    parties_of_item: dict[int, int] = {}  # 검사항목 → 필수 검사주체 수
    for e in required:
        parties_of_item[e.insp_item_seq] = parties_of_item.get(e.insp_item_seq, 0) + 1
    for e in required:
        # 검사주체가 비어 온 결과는 그 검사항목의 필수 주체가 하나뿐일 때만 그 주체의 결과로 센다(둘 이상이면 어느 주체의 것인지 알 수 없다)
        single = parties_of_item[e.insp_item_seq] == 1
        mine = [r for r in pc.results if r.proc_seq == proc_seq and r.insp_item_seq == e.insp_item_seq
                and (r.insp_party == e.insp_party or (r.insp_party is None and single))]
        if not mine:
            n_missing += 1
            continue
        last = max(mine, key=lambda r: (_rev_no(r.repair_rev), r.insp_date or date.min, r.mes_seq_no or 0, r.proc_insp_seq))
        if last.item_judge == fail:
            n_fail += 1
        elif last.item_judge != ok:  # 보류·판정 없음은 끝나지 않은 것
            n_missing += 1
        else:
            n_ok += 1
    wos = set(pc.wo_of_proc.get(proc_seq, []))
    ncrs = _open_ncrs(s, wos, pc.insp_nos_of_proc.get(proc_seq, set()))
    why = []
    if n_fail:
        why.append(f"불합격 검사항목 {n_fail}건")
    if n_missing:
        why.append(f"결과가 없거나 끝나지 않은 필수 검사항목 {n_missing}건")
    if ncrs:
        why.append("미결 부적합 " + ", ".join(n.ncr_no for n in ncrs))
    pc.counts[proc_seq] = (len(required), n_ok)
    if n_fail or ncrs:
        return JUDGE_FAIL, ", ".join(why)
    if not required:
        # 공정검사여부가 켜진 공정에 필수 검사항목이 하나도 없으면 검사 없이 합격으로 지나가지 않게 미완료로 본다(7.6절)
        proc = s.get(PdProc, proc_seq)
        if proc is not None and proc.is_proc_insp:
            return JUDGE_INCOMPLETE, "필수 검사항목이 등록되지 않았습니다."
    if n_missing:
        return JUDGE_INCOMPLETE, ", ".join(why)
    return JUDGE_PASS, ""


def proc_insp_final_judge(s: Session, *, plan_seq: int, proc_seq: int) -> str:
    """공정검사 최종 판정 (ERP 04 7.6절). 공정 단위(생산계획 × 공정)로 계산한다. 최종검사관리·생산입고입력·프로젝트공정검사결과조회가 쓴다.

    인자: `plan_seq`(`pd_plan`), `proc_seq`(`pd_proc`).
    반환: `"합격"` / `"불합격"` / `"미완료"`.
        - 그 공정의 필수 검사항목(`qc_proc_insp_item.is_required`)마다 가장 최근 결과(보수차수가 가장 큰 것, 같으면 검사일이 늦은 것)의
          항목판정을 본다. 모두 합격이면 `합격`, 하나라도 불합격이면 `불합격`, 결과가 없는 항목이 있으면 `미완료`.
        - 공정별검사항목에 정한 검사주체가 둘 이상이면 주체별 최근 결과가 모두 합격이어야 그 항목이 합격이다. 검사주체가 비어 온 결과는 그 검사항목의
          필수 주체가 하나뿐일 때만 그 주체의 결과로 센다.
        - 공정검사여부가 켜진 공정에 필수 검사항목이 하나도 없으면 `미완료`다(검사 없이 합격으로 지나가지 않게).
        - 그 공정(생산계획 × 공정)의 작업지시에 미결 부적합(상태가 `종결`이 아닌 `qc_ncr`)이 있으면 `합격`이 아니고 `불합격`이다.
          미결 부적합은 부적합의 작업지시가 그 공정의 것이거나 발견 검사번호(`found_insp_no`)가 그 공정의 검사인 것을 센다.
    던지는 오류: NotFound(404) — 계획이나 공정이 없음.
    """
    from ..pd.models import PdPlan

    if s.get(PdPlan, plan_seq) is None:
        raise NotFound(f"생산계획을 찾을 수 없습니다: {plan_seq}")
    if s.get(PdProc, proc_seq) is None:
        raise NotFound(f"공정을 찾을 수 없습니다: {proc_seq}")
    return _judge_proc(s, plan_seq, proc_seq, _proc_ctx(s, plan_seq))[0]


@dataclass
class ProdInBlockers:
    """7.7절 차단 조건 점검 결과. `blocked`가 참이면 최종검사 `합격` 저장과 생산입고 저장을 막는다."""

    blocked: bool
    reasons: list[str] = field(default_factory=list)  # 한국어 사유(공정별 판정, 미결 부적합 번호)
    proc_judges: dict[int, str] = field(default_factory=dict)  # proc_seq → 최종 판정
    open_ncr_cnt: int = 0


def open_ncr_blockers(s: Session, *, wo_seq: int) -> ProdInBlockers:
    """생산입고·최종검사 합격의 차단 조건 (ERP 04 7.7절). 프로젝트 품목만 본다(표준품은 `blocked = False`).

    인자: `wo_seq` — 입고·검사 대상 작업지시(최종 공정). 그 작업지시가 속한 생산계획 전체를 본다.
    반환: `ProdInBlockers`.
        1. 그 생산계획의 공정 중 공정검사여부가 켜진 공정의 `proc_insp_final_judge`가 `합격`이 아님.
        2. 그 작업지시들에 걸린 부적합 중 상태가 `종결`이 아닌 것이 있음.
    던지는 오류: NotFound(404) — 작업지시가 없음.
    """
    from ..pd.models import PdPlan, PdWorkorder

    wo = s.get(PdWorkorder, wo_seq)
    if wo is None:
        raise NotFound(f"작업지시를 찾을 수 없습니다: {wo_seq}")
    plan = s.get(PdPlan, wo.plan_seq) if wo.plan_seq else None
    is_project = bool(wo.pjt_seq or (plan is not None and plan.pjt_seq))
    if not is_project or plan is None:
        return ProdInBlockers(blocked=False)  # 표준품은 1, 2를 보지 않는다
    pc = _proc_ctx(s, plan.plan_seq)
    reasons: list[str] = []
    judges: dict[int, str] = {}
    for proc_seq in sorted(pc.wo_of_proc, key=lambda p: (pc.step_of_proc.get(p, 0), p)):
        proc = s.get(PdProc, proc_seq)
        if proc is None or not proc.is_proc_insp:
            continue
        j, why = _judge_proc(s, plan.plan_seq, proc_seq, pc)
        judges[proc_seq] = j
        if j != JUDGE_PASS:
            reasons.append(f"공정 {proc.proc_name}({proc.proc_cd})의 공정검사 최종판정이 {j}입니다." + (f" {why}" if why else ""))
    ncrs = _open_ncrs(s, set(pc.wo_seqs), pc.insp_nos_all)
    if ncrs:
        reasons.append("미결 부적합이 있습니다: " + ", ".join(n.ncr_no for n in ncrs))
    return ProdInBlockers(blocked=bool(reasons), reasons=reasons, proc_judges=judges, open_ncr_cnt=len(ncrs))


# ============================================================================ 폐기 기타출고 연결 (5.5.5절)

def link_scrap_etc(s: Session, *, etc_seq: int, ncr_seqs: set[int]) -> None:
    """기타출고 문서(`etc_seq`)가 가리키는 부적합들에 폐기 기타출고번호(`qc_ncr.scrap_etc_seq`)를 적고, 더는 가리키지 않는 부적합의 칸은 비운다.

    부적합의 칸은 04 품질이 쓴다(부적합은 MES가 원천이고 ERP가 채우는 칸은 이것과 `rework_wo_seq`뿐이다). 기타출고입력(`lg.etc_services.link_ncr`)이 부른다.
    던지는 오류: `Conflict`(409) — 그 부적합이 이미 다른 기타출고에 연결돼 있다(다른 문서의 연결을 덮어쓰지 않는다).
    """
    for n in s.scalars(select(QcNcr).where((QcNcr.ncr_seq.in_(ncr_seqs or [-1])) | (QcNcr.scrap_etc_seq == etc_seq))):
        if n.ncr_seq in ncr_seqs:
            if n.scrap_etc_seq not in (None, etc_seq):
                raise Conflict(f"부적합 {n.ncr_no}은(는) 이미 다른 기타출고에 연결돼 있습니다.")
            n.scrap_etc_seq = etc_seq
        elif n.scrap_etc_seq == etc_seq:
            n.scrap_etc_seq = None
    s.flush()


# ============================================================================ 검사의뢰 취소 (6.5절)

def cancel_insp_req(s: Session, *, src_kind: str, src_seq: int, src_serl: int | None = None) -> bool:
    """검사의뢰 취소 처리 (ERP 04 6.5절 보충). 원천 문서(04 작업실적 `PDRES`, 03 납품 행 `PUDELV`)를 지우거나 취소할 때 부른다.

    인자: `src_kind`(`PUDELV`·`PDRES`), `src_seq`, `src_serl`(`PDRES`는 비운다).
    반환: 검사가 시작되지 않은 의뢰를 지웠으면 `True`, 그 원천의 의뢰가 없으면 `False`.
    던지는 오류: `Conflict`(409) — 검사가 시작됐다(`insp_status`가 미검사가 아니거나 `insp_qty > 0`, 검사 기록이 걸려 있음). 사유를 돌려준다.
    같은 트랜잭션에서 하는 일: 의뢰 행만 지운다. 원천 문서 쪽 칸(`pu_delv_row.insp_req_seq`, `pd_work_result.final_insp_yn`)은 부르는 쪽이 정리한다.
    """
    if src_kind == "PDRES":
        src_serl = None
    q = select(QcInspReq).where(QcInspReq.src_kind == src_kind, QcInspReq.src_seq == src_seq)
    q = q.where(QcInspReq.src_serl.is_(None) if src_serl is None else QcInspReq.src_serl == src_serl)
    req = s.scalars(q).first()
    if req is None:
        return False
    from .models import QcFinalInsp, QcIncomingInsp

    started = (req.insp_status not in (None, code("6030", "미검사", session=s))) or _dec(req.insp_qty or 0) > 0
    used = s.scalars(select(QcIncomingInsp.insp_seq).where(QcIncomingInsp.insp_req_seq == req.insp_req_seq).limit(1)).first()         or s.scalars(select(QcFinalInsp.insp_seq).where(QcFinalInsp.insp_req_seq == req.insp_req_seq).limit(1)).first()
    if started or used is not None:
        raise Conflict(f"이미 검사가 시작된 검사의뢰({req.insp_req_no})라 취소할 수 없습니다.")
    s.delete(req)
    s.flush()
    return True


def proc_insp_summary(s: Session, *, plan_seq: int, proc_seq: int) -> dict:
    """프로젝트공정검사결과조회의 공정 한 줄: `{judge, required, passed, last_date}`. `judge`는 `proc_insp_final_judge`와 같다(7.6절).
    `required`는 필수 (검사항목, 검사주체) 수, `passed`는 그중 가장 최근 결과가 합격인 수, `last_date`는 그 공정의 가장 늦은 검사일."""
    pc = _proc_ctx(s, plan_seq)
    judge = _judge_proc(s, plan_seq, proc_seq, pc)[0]
    req, ok = pc.counts.get(proc_seq, (0, 0))
    dates = [r.insp_date for r in pc.results if r.proc_seq == proc_seq and r.insp_date]
    return {"judge": judge, "required": req, "passed": ok, "last_date": max(dates) if dates else None}


# ============================================================================ 재작업지시 연결 비우기 (5.4.8절)

def clear_rework_link(s: Session, *, wo_seqs: set[int]) -> int:
    """지워지는 재작업 작업지시(`wo_seqs`)에 이어진 부적합의 `qc_ncr.rework_wo_seq`를 비워 부적합조회의 재작업지시 Jump가 다시 열리게 한다.

    `pd`의 작업지시를 지우는 처리(재작업지시취소, MES가 받아들인 작업지시취소)가 부른다. 비운 부적합 수를 돌려준다.
    """
    if not wo_seqs:
        return 0
    from ..pd.models import PdWorkorder

    hist = list(s.scalars(select(QcNcrRework).where(QcNcrRework.wo_seq.in_(wo_seqs))))
    ncr_seqs = {h.ncr_seq for h in hist}
    for h in hist:
        s.delete(h)
    s.flush()
    n = 0
    for ncr in s.scalars(select(QcNcr).where(or_(QcNcr.rework_wo_seq.in_(wo_seqs), QcNcr.ncr_seq.in_(ncr_seqs or [-1])))):
        if ncr.rework_wo_seq not in wo_seqs and ncr.rework_wo_seq is not None:
            continue  # 가장 최근이 아닌 차수의 이력만 지워졌다
        prev = None  # 앞 차수의 재작업지시(남아 있는 것)로 되돌린다
        for r in s.scalars(select(QcNcrRework).where(QcNcrRework.ncr_seq == ncr.ncr_seq).order_by(QcNcrRework.repair_rev.desc())):
            if s.get(PdWorkorder, r.wo_seq) is not None:
                prev = r.wo_seq
                break
        ncr.rework_wo_seq = prev
        n += 1
    s.flush()
    return n


def rev_number(rev: str | None) -> int:
    """보수차수 `R0`, `R1` … → 정수. 비어 있거나 숫자가 없으면 0(MES가 보내지 않은 부적합은 0차로 본다)."""
    m = re.search(r"\d+", str(rev or ""))
    return int(m.group()) if m else 0


def rework_block_reason(s: Session, ncr: QcNcr) -> str | None:
    """부적합에 재작업지시를 새로 열 수 없는 사유(없으면 `None`). 04 5.4.8절.

    열 수 있는 때: ① 앞 재작업지시가 없다, 또는 ② 앞 재작업지시(그 차수에 만든 작업지시 모두)가 `완료`·`취소`이고, 부적합의 지금 보수차수가
    앞 재작업지시를 만들 때의 보수차수보다 크며 처리유형확정이다(MES가 재검사 불합격 뒤 다시 처리유형을 확정해 새 차수로 통지했다).
    """
    from ..pd.models import PdWorkorder

    last = None
    for r in s.scalars(select(QcNcrRework).where(QcNcrRework.ncr_seq == ncr.ncr_seq).order_by(QcNcrRework.repair_rev.desc())):
        if s.get(PdWorkorder, r.wo_seq) is not None:
            last = r
            break
    if last is None:
        if ncr.rework_wo_seq and s.get(PdWorkorder, ncr.rework_wo_seq) is not None:  # 이력이 없는 옛 연결: 앞 차수를 알 수 없어 막는다
            return f"이미 재작업지시가 있는 부적합입니다({ncr.ncr_no})."
        return None
    first = s.get(PdWorkorder, last.wo_seq)
    done = {code("6012", "완료", session=s), code("6012", "취소", session=s)}
    batch = list(s.scalars(select(PdWorkorder).where(PdWorkorder.ncr_seq == ncr.ncr_seq, PdWorkorder.wo_seq >= last.wo_seq)))
    if any(w.status not in done for w in batch):
        return f"앞 재작업지시 {first.wo_no}가 아직 끝나지 않았습니다({ncr.ncr_no})."
    cur = rev_number(ncr.repair_rev)
    if not ncr.disp_confirmed or cur <= last.repair_rev:
        return (f"앞 재작업지시 {first.wo_no} 뒤에 MES가 새 보수 차수의 처리유형확정을 보내지 않았습니다"
                f"(지금 보수 차수 {cur}, 앞 재작업지시의 보수 차수 {last.repair_rev}, {ncr.ncr_no}).")
    return None


def record_ncr_rework(s: Session, ncr: QcNcr, first_wo_seq: int) -> None:
    """부적합에서 연 재작업지시의 첫 작업지시를 이력에 한 줄 넣고 `rework_wo_seq`를 새 것으로 바꾼다(같은 차수의 낡은 줄은 대체한다)."""
    rev = rev_number(ncr.repair_rev)
    for r in s.scalars(select(QcNcrRework).where(QcNcrRework.ncr_seq == ncr.ncr_seq, QcNcrRework.repair_rev == rev)):
        s.delete(r)
    s.flush()
    s.add(QcNcrRework(ncr_seq=ncr.ncr_seq, repair_rev=rev, wo_seq=first_wo_seq))
    ncr.rework_wo_seq = first_wo_seq
    s.flush()


def item_in_use_reason(s: Session, item_seq: int) -> str | None:
    """`register_in_use_check("da_item", …)`: 품질 문서가 그 품목을 쓰면 사유, 아니면 `None`. 품목 삭제를 막는다(읽기만).

    품질의 기준정보(검사항목·공정별검사항목·불량유형)는 품목을 가리키지 않는다(검사항목·공정에 걸린다). 품목을 쓰는 것은 검사 의뢰·수입검사·최종검사다.
    """
    from .models import QcFinalInsp, QcIncomingInsp

    for col, where in ((QcInspReq.item_seq, "검사 의뢰에서"), (QcIncomingInsp.item_seq, "수입검사에서"), (QcFinalInsp.item_seq, "최종검사에서")):
        if s.scalars(select(col).where(col == item_seq).limit(1)).first() is not None:
            return f"{where} 사용 중인 품목입니다"
    return None
