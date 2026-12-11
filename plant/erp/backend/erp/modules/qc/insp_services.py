"""검사의뢰조회·수입검사입력·최종검사관리가 같이 쓰는 도우미 (ERP 04 5.5.1~5.5.3절, 6.5절).

- `req_rows`: 검사의뢰를 화면 행(원천번호·거래처·품명·Lot·프로젝트 표시 칸 포함)으로 바꾼다.
- 검사 문서(수입검사·최종검사)는 머리 테이블이 없다. 머리 값은 같은 `insp_no`의 행에 함께 두고 문서 키 `insp_seq`는 새 문서마다 최대 + 1이다.
- `item_results`는 검사항목 탭의 측정값 JSON이다: `[{"insp_item_cd", "result_value", "item_judge"(판정 이름)}]`.
- 검사 문서의 머리 `특이사항`은 6.5절에 칸이 없어 그 문서 행의 `remark`(비고)가 비어 있는 행에 같이 남긴다(설계서에 없어 정한 것).
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from plant_common import attach as attachmod
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid

from ...lookups import fill_help, register_lookup
from ..da.models import DaItem
from ..lg.models import LgLot
from .models import QcInspItem, QcInspReq

Q5 = Decimal("0.00001")


def d5(v) -> Decimal:
    return Decimal(str(v if v is not None else 0)).quantize(Q5, rounding=ROUND_HALF_UP)


def qstr(v) -> str:
    return format(Decimal(str(v or 0)).normalize(), "f")


register_lookup("qc_insp_req", QcInspReq, "insp_req_seq", "insp_req_no", "insp_req_no", code_suffix="_no")


def next_insp_seq(s: Session, model) -> int:
    return int(s.scalar(select(func.max(model.insp_seq))) or 0) + 1


def rest_qty(req: QcInspReq) -> Decimal:
    return d5(req.req_qty) - d5(req.insp_qty)


# ---------------------------------------------------------------- 프로젝트 데이터 권한 (7.1절, 8.3절)

def doc_forbidden_msg() -> str:
    return "권한이 없는 프로젝트의 행이 있는 문서입니다."


def assert_insp_doc_access(s: Session, user, model, insp_seq: int) -> None:
    """검사 문서(수입검사·최종검사)의 행 전부 중 권한 없는 프로젝트의 검사의뢰가 하나라도 있으면 `Forbidden`(키로 머리를 읽을 때)."""
    from ..pj import services as pj

    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return
    n = s.scalar(select(func.count()).select_from(model).join(QcInspReq, QcInspReq.insp_req_seq == model.insp_req_seq).where(
        model.insp_seq == insp_seq, QcInspReq.pjt_seq.is_not(None), QcInspReq.pjt_seq.not_in(ok or [-1])))
    if n:
        raise Forbidden(doc_forbidden_msg())


def insp_doc_visible(s: Session, user, model):
    """키 없는 조회(가장 최근 문서)가 권한 없는 프로젝트의 행이 든 문서를 고르지 않게 하는 조건. 모두 볼 수 있으면 `None`."""
    from sqlalchemy.orm import aliased

    from ..pj import services as pj

    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    m2 = aliased(model)
    return ~exists().where(m2.insp_seq == model.insp_seq, m2.insp_req_seq == QcInspReq.insp_req_seq,
                           QcInspReq.pjt_seq.is_not(None), QcInspReq.pjt_seq.not_in(ok or [-1]))


# ---------------------------------------------------------------- Lot의 성적서 첨부 (수입검사입력의 행 첨부, 6.6절 `lg_lot.attach_group_seq`)

def lot_incoming_reqs(s: Session, lot_seq: int) -> list[QcInspReq]:
    """그 Lot가 들어 있는 수입검사 의뢰(납품 행 원천)."""
    return list(s.scalars(select(QcInspReq).where(QcInspReq.lot_seq == lot_seq, QcInspReq.insp_kind == code("6031", "수입검사", session=s),
                                                  QcInspReq.src_kind == "PUDELV")))


def lot_inspected(s: Session, reqs: list[QcInspReq]) -> bool:
    """그 의뢰들 가운데 수입검사가 확정(저장)된 것이 있는가."""
    from .models import QcIncomingInsp

    return s.scalars(select(QcIncomingInsp.insp_seq).where(QcIncomingInsp.insp_req_seq.in_([r.insp_req_seq for r in reqs] or [-1])).limit(1)).first() is not None


def lot_grade_floor(s: Session, lot_seq: int) -> int:
    """성적서 파일 등급의 하한 = 그 Lot의 수입검사 의뢰가 속한 프로젝트와 품목의 등급 중 높은 쪽(개요 4.6절). 값이 없으면 1(공개)."""
    from ..pj.models import PjProject

    reqs = lot_incoming_reqs(s, lot_seq)
    grades = [1]
    for it in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.item_seq for r in reqs} or [-1]))):
        grades.append(int(it.sec_grade or 1))
    for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({r.pjt_seq for r in reqs if r.pjt_seq} or [-1]))):
        grades.append(int(p.sec_grade or 1))
    return max(grades)


# ---------------------------------------------------------------- 검사의뢰 → 화면 행

def req_rows(s: Session, reqs: list[QcInspReq]) -> list[dict]:
    """검사의뢰마다 표시 칸을 채운 행. 칸: 의뢰 칸 + `rest_qty`, `src_no`(납품번호-행 또는 실적번호), 거래처·품목·Lot·프로젝트 표시 칸, 최종검사면 `wo_seq`·`wo_no`·`result_no`."""
    from ..pd.models import PdWorkorder, PdWorkResult
    from ..pd.req_services import fill_project_cols
    from ..pu.models import PuDelv

    rows = [{c: getattr(r, c) for c in ("insp_req_seq", "insp_req_no", "req_date", "insp_kind", "src_kind", "src_seq", "src_serl",
                                        "cust_seq", "item_seq", "req_qty", "insp_qty", "lot_seq", "pjt_seq", "unit_seq", "insp_status",
                                        "biz_unit_seq")} for r in reqs]
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in rows} or [-1])))}
    lots = {x.lot_seq: x for x in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({r["lot_seq"] for r in rows} - {None} or [-1])))}
    delvs = {d.delv_seq: d.delv_no for d in s.scalars(select(PuDelv).where(
        PuDelv.delv_seq.in_({r["src_seq"] for r in rows if r["src_kind"] == "PUDELV"} or [-1])))}
    results = {x.result_seq: x for x in s.scalars(select(PdWorkResult).where(
        PdWorkResult.result_seq.in_({r["src_seq"] for r in rows if r["src_kind"] == "PDRES"} or [-1])))}
    wos = {}
    if results:
        wos = {w.wo_seq: w for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_({x.wo_seq for x in results.values()})))}
    for r in rows:
        it = items.get(r["item_seq"])
        r["item_no"], r["item_nm"], r["spec"] = (it.item_no, it.item_name, it.spec) if it else (None, None, None)
        lot = lots.get(r["lot_seq"])
        r["lot_no"], r["heat_no"], r["mill_cert_no"] = (lot.lot_no, lot.heat_no, lot.mill_cert_no) if lot else (None, None, None)
        r["attach_group_seq"] = lot.attach_group_seq if lot else None
        r["mtr_file_count"] = len(attachmod.list_files(lot.attach_group_seq, session=s)) if lot else 0
        r["rest_qty"] = d5(r["req_qty"]) - d5(r["insp_qty"])
        r["wo_seq"] = r["wo_no"] = r["result_no"] = None
        if r["src_kind"] == "PUDELV":
            r["src_no"] = f"{delvs.get(r['src_seq'], r['src_seq'])}-{r['src_serl']}"
        else:
            res = results.get(r["src_seq"])
            r["src_no"] = r["result_no"] = res.result_no if res else None
            if res is not None:
                r["wo_seq"] = res.wo_seq
                r["wo_no"] = wos[res.wo_seq].wo_no if res.wo_seq in wos else None
    fill_help(s, rows, "cust_seq", "cust")
    fill_project_cols(s, rows)
    return rows


# ---------------------------------------------------------------- 검사항목 탭 (item_results)

def parse_results(text: str | None) -> list[dict]:
    if not text:
        return []
    try:
        v = json.loads(text)
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def results_rows(s: Session, insp_req_seq: int | None, text: str | None) -> list[dict]:
    """검사항목 탭 행(검사의뢰 하나의 측정값). 기준값은 검사항목 기준정보에서 읽는다."""
    out = []
    items = {i.insp_item_cd: i for i in s.scalars(select(QcInspItem))}
    for e in parse_results(text):
        it = items.get(e.get("insp_item_cd"))
        if it is None:
            continue
        out.append({"insp_req_seq": insp_req_seq, "insp_item_seq": it.insp_item_seq, "insp_item_cd": it.insp_item_cd,
                    "insp_item_nm": it.insp_item_name, "std_value": it.std_value, "result_value": e.get("result_value"),
                    "item_judge": code("6034", e["item_judge"], session=s) if e.get("item_judge") else None})
    return out


def results_by_req(s: Session, rows: list[dict], req_seqs: set[int], kind_flag: str, errs: Errors) -> dict[int, str]:
    """저장 요청의 검사항목 탭 행을 검사의뢰마다 JSON으로 만든다. 같은 의뢰의 같은 검사항목은 한 번만, 그 검사종류가 체크된 사용 중 검사항목만."""
    out: dict[int, list[dict]] = {}
    seen: set[tuple] = set()
    for i, row in enumerate(rows):
        if row.get("_state") == "D":
            continue
        req_seq = row.get("insp_req_seq")
        if req_seq not in req_seqs:
            errs.add("results", i, "insp_req_seq", "이 문서의 검사의뢰가 아닙니다. 위 시트에 있는 검사의뢰번호를 고르십시오.")
            continue
        it = s.get(QcInspItem, row.get("insp_item_seq")) if row.get("insp_item_seq") else None
        if it is None:
            errs.add("results", i, "insp_item_seq", "없는 검사항목입니다.")
            continue
        if not getattr(it, kind_flag) or not it.use_yn:
            errs.add("results", i, "insp_item_seq", f"검사항목 {it.insp_item_cd}은(는) 이 검사종류로 쓸 수 없습니다.")
            continue
        if (req_seq, it.insp_item_seq) in seen:
            errs.add("results", i, "insp_item_seq", f"검사항목 {it.insp_item_cd}이(가) 같은 검사의뢰에 두 번 있습니다.")
            continue
        seen.add((req_seq, it.insp_item_seq))
        if row.get("item_judge") and code_name(row["item_judge"], session=s) is None:
            errs.add("results", i, "item_judge", "없는 판정입니다.")
            continue
        out.setdefault(req_seq, []).append({"insp_item_cd": it.insp_item_cd, "result_value": row.get("result_value") or None,
                                            "item_judge": code_name(row.get("item_judge"), session=s)})
    return {k: json.dumps(v, ensure_ascii=False) for k, v in out.items()}


# ---------------------------------------------------------------- 저장 규칙 (수입검사·최종검사 공통)

def check_qty_and_judge(s: Session, row: dict, i: int, req: QcInspReq, errs: Errors) -> tuple[Decimal, Decimal, Decimal]:
    """검사수량 = 합격수량 + 불합격수량, 판정과 수량의 일치, 검사수량 ≤ 의뢰의 남은 수량(6.5절 의뢰수량·검사수량 누계)."""
    insp, ok_q, fail_q = (d5(row.get(k)) for k in ("insp_qty", "pass_qty", "fail_qty"))
    if insp <= 0:
        errs.add("items", i, "insp_qty", "검사수량은 0보다 커야 합니다.")
    if ok_q < 0 or fail_q < 0:
        errs.add("items", i, "pass_qty", "합격수량·불합격수량은 0 이상이어야 합니다.")
    if ok_q + fail_q != insp:
        errs.add("items", i, "pass_qty", f"합격수량({qstr(ok_q)}) + 불합격수량({qstr(fail_q)})이 검사수량({qstr(insp)})과 같아야 합니다.")
    if insp > rest_qty(req):
        errs.add("items", i, "insp_qty", f"검사수량이 검사의뢰 {req.insp_req_no}의 남은 수량({qstr(rest_qty(req))})을 넘습니다.")
    judge = code_name(row.get("judge"), session=s)
    if judge not in ("합격", "불합격"):
        errs.add("items", i, "judge", "판정은 합격 또는 불합격으로 고르십시오(보류는 MES 검사항목 판정에만 쓴다).")
    elif judge == "합격" and fail_q > 0:
        errs.add("items", i, "judge", "판정이 합격이면 불합격수량이 0이어야 합니다.")
    elif judge == "불합격" and fail_q <= 0:
        errs.add("items", i, "judge", "판정이 불합격이면 불합격수량이 있어야 합니다.")
    return insp, ok_q, fail_q


def refresh_req_after_insp(s: Session, req: QcInspReq, insp_added: Decimal, judge_names: list[str]) -> None:
    """검사한 수량을 의뢰의 검사수량(누계)에 더하고 검사구분을 정한다: 이번 판정에 불합격이 있으면 불합격, 아니면 합격(6.5절 `insp_status`)."""
    req.insp_qty = d5(req.insp_qty) + insp_added
    if req.insp_status == code("6030", "불합격", session=s) or "불합격" in judge_names:
        req.insp_status = code("6030", "불합격", session=s)
    else:
        req.insp_status = code("6030", "합격", session=s)


def common_remark(docs: list) -> str | None:
    """머리 `특이사항`으로 보일 값: 문서의 모든 행이 같은 비고를 가졌을 때만 그 값(머리 특이사항을 비고가 빈 행에 남기므로)."""
    vals = {d.remark for d in docs}
    return vals.pop() if len(vals) == 1 else None


def lock_msg() -> str:
    return "검사는 저장이 곧 확정이라 확정 뒤에는 고치거나 지울 수 없습니다. 확정 취소는 2차입니다(ERP 04 11절)."


def assert_new_doc_only(head: dict, sheets: dict) -> None:
    """저장 요청이 기존 문서를 고치거나 행을 고치·지우려 하면 막는다(저장 = 확정)."""
    if head.get("insp_seq"):
        raise Conflict(lock_msg())
    for r in sheets.get("items", []):
        if r.get("_state") in ("U", "D"):
            raise Conflict(lock_msg())


def new_row_check(rows: list[dict]) -> list[dict]:
    new = [r for r in rows if r.get("_state") == "A"]
    if not new:
        raise Invalid("저장할 검사 행이 없습니다.")
    return new


# ---------------------------------------------------------------- 최종검사의 "공정검사" 탭 (7.7절)

def proc_rows(s: Session, wo_seqs: list[int]) -> list[dict]:
    """작업지시마다 그 생산계획의 공정별 공정검사 최종판정(읽기). 키 (wo_seq, proc_seq). 프로젝트 품목이 아니면 없다."""
    from ..pd.models import PdProc, PdWorkorder
    from .services import open_ncr_blockers

    out, seen_plan = [], set()
    for wo_seq in wo_seqs:
        wo = s.get(PdWorkorder, wo_seq)
        if wo is None or wo.plan_seq in seen_plan:
            continue
        seen_plan.add(wo.plan_seq)
        b = open_ncr_blockers(s, wo_seq=wo_seq)
        for proc_seq, judge in b.proc_judges.items():
            p = s.get(PdProc, proc_seq)
            own = s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == wo.plan_seq, PdWorkorder.proc_seq == proc_seq)
                            .order_by(PdWorkorder.step_no, PdWorkorder.wo_seq)).first()  # 그 공정의 작업지시(재작업 작업지시가 뒤에 있어도 처음 것)
            out.append({"wo_seq": own.wo_seq, "wo_no": own.wo_no, "proc_seq": proc_seq, "proc_cd": p.proc_cd, "proc_nm": p.proc_name, "judge_nm": judge})
    return out
