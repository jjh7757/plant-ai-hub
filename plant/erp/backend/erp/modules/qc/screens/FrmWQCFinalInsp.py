"""최종검사관리 (ERP 04 5.5.3절, 6.5절 `qc_final_insp`, 7.7절) — 머리 + 검사 시트 + 아래 탭 "검사항목"·"공정검사".

- 구성은 수입검사입력과 같다: 저장이 곧 검사 확정이고 확정 뒤에는 고치거나 지울 수 없다(확정 취소는 1차에 없다).
- **합격 저장 조건(7.7절)**: 합격수량이 있는 행은 최종검사 합격 판정 기능권한(`QC.FINAL.PASS`, 8.2절)이 있어야 하고, 프로젝트 품목은 `qc.services.open_ncr_blockers`가 막지 않아야 한다
  (공정검사여부가 켜진 공정의 공정검사 최종판정이 모두 합격이고 미결 부적합이 없다). 막히면 409로 사유를 돌려주고 저장하지 않는다. 불합격수량은 작업실적불량수량조회로 넘어가 재작업 대상이 된다.
  저장 시점의 공정검사 최종판정과 미결 부적합 수는 `proc_insp_judge`·`open_ncr_cnt`에 남긴다(판정 `미완료`는 6034 코드가 없어 비워 둔다. 프로젝트 품목이고 비어 있으면 `미완료`).
- **자동입고(7.5·7.7절)**: 합격수량이 있고 환경설정 `PD_AUTO_IN`·생산사업장별생산품목의 자동입고여부·실적 워크센터가 사내생산이면 같은 트랜잭션에서
  `pd.services.create_prod_in(result_seq, in_qty=합격수량, in_date=검사일, is_auto=True, final_insp_seq=insp_seq)`를 부르고 만든 생산입고(`prod_in_seq`, `serl`)를 남긴다.
  그 처리가 업무 사유(`Conflict`·`Invalid`: 마감·창고 없음)로 막히면 입고대기로 두고 경고 메시지만 돌려준다(검사 저장은 유지).
  입고를 자동으로 하지 않는 조건이면 생산입고입력에서 입고한다(검사구분 합격).
- 검사항목 탭(검사종류 최종검사 항목)은 수입검사입력과 같다. 공정검사 탭은 그 작업지시가 속한 생산계획의 공정별 공정검사 최종판정(읽기)이다. 새 문서에서는 Jump로 연 행만 채워진다.
- 설계서에 없어 정한 것은 수입검사입력과 같다(`insp_services.py` 머리말).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid
from plant_common.numbering import next_no
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, Tab, screen
from plant_common.settings import env_bool

from ....lookups import fill_help
from ...lg.models import LgLot
from ...pd import services as pd_services
from ...pd.models import PdWorkcenter, PdWorkorder, PdWorkResult
from ...pd.req_services import project_visible
from ...pd.result_services import site_item
from ...sy.services import action_allowed
from .. import insp_services as isv
from ..codehelps.insp_req import final_extras
from ..models import QcFinalInsp, QcInspReq
from ..services import open_ncr_blockers

PASS_ACTION = "QC.FINAL.PASS"
HEAD = [
    F("insp_seq", "최종검사", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("insp_date", "검사일", "date", required=True, default="today"),
    F("insp_no", "최종검사번호", key_edit=True),
    F("insp_dept_seq", "검사부서", "help", help="dept", required=True, default="my_dept"),
    F("inspector_seq", "검사자", "help", help="emp", required=True, default="my_emp", help_ctx=["insp_dept_seq"]),
    F("remark", "특이사항", "textarea", width=6),
]
HELP_MAP = {k: k for k in ("insp_req_seq", "insp_req_no", "item_seq", "item_no", "item_nm", "req_qty", "lot_seq", "lot_no", "wo_seq", "wo_no", "result_no",
                           "proc_insp_judge", "proc_insp_judge_nm", "open_ncr_cnt", "pjt_seq", "pjt_cd", "pjt_nm", "unit_seq", "unit_nm")}
ITEM_COLS = [
    F("insp_req_seq", "검사의뢰번호", "help", help="qc_insp_req", required=True, key_edit=True, help_ctx=["biz_unit_seq"],
      help_params={"insp_kind": "최종검사"}, help_map=HELP_MAP, width=130),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("result_no", "실적번호", readonly=True, width=130),
    F("item_nm", "품명", readonly=True, width=170),
    F("item_no", "품번", readonly=True, width=120),
    F("req_qty", "의뢰수량", "qty", readonly=True, width=90),
    F("insp_qty", "검사수량", "qty", required=True, width=90),
    F("pass_qty", "합격수량", "qty", required=True, width=90),
    F("fail_qty", "불합격수량", "qty", width=90),
    F("judge", "판정", "code", major="6034", required=True, width=80),
    F("proc_insp_judge_nm", "공정검사최종판정", readonly=True, width=110),
    F("open_ncr_cnt", "미결부적합수", "int", readonly=True, width=90),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("defect_type_seq", "불량유형", "help", help="defect_type", width=110),
    F("defect_cause_seq", "불량원인", "help", help="defect_cause", width=110),
    F("remark", "비고", width=160),
    F("serl", "순번", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("result_seq", "실적", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("proc_insp_judge", "공정검사최종판정 코드", hidden=True),
    F("prod_in_seq", "생산입고", "int", hidden=True, readonly=True),
    F("prod_in_serl", "생산입고 행", "int", hidden=True, readonly=True),
]
RESULT_COLS = [
    F("insp_req_seq", "검사의뢰번호", "help", help="qc_insp_req", required=True, key_edit=True, help_ctx=["biz_unit_seq"],
      help_params={"insp_kind": "최종검사"}, help_map={"insp_req_seq": "insp_req_seq", "insp_req_no": "insp_req_no"}, width=130),
    F("insp_item_seq", "검사항목", "help", help="insp_item", required=True, key_edit=True, help_params={"insp_kind": "최종검사"},
      help_map={"insp_item_seq": "insp_item_seq", "insp_item_cd": "insp_item_cd", "insp_item_nm": "insp_item_nm", "std_value": "std_value"}, width=170),
    F("std_value", "기준값", readonly=True, width=100),
    F("result_value", "측정값", width=100),
    F("item_judge", "항목판정", "code", major="6034", width=90),
]
PROC_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("proc_seq", "공정", "int", hidden=True),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("proc_cd", "공정코드", readonly=True, width=90),
    F("proc_nm", "공정", readonly=True, width=150),
    F("judge_nm", "공정검사최종판정", readonly=True, width=120),
]


@screen("FrmWQCFinalInsp")
class FinalInspScreen(Screen):
    name = "최종검사관리"
    kind = "입력"
    cond = [F("insp_no", "최종검사번호"), F("insp_date_from", "검사일(부터)", "date"), F("insp_date_to", "검사일(까지)", "date"),
            F("insp_req_no", "검사의뢰번호")]
    head = Head(key=["insp_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="최종검사", key=["insp_seq", "serl"], columns=ITEM_COLS),
              Sheet(id="results", label="검사항목", key=["insp_req_seq", "insp_item_seq"], columns=RESULT_COLS),
              Sheet(id="procs", label="공정검사", key=["wo_seq", "proc_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False)]
    tabs = [Tab(id="results", label="검사항목", blocks=["results"]), Tab(id="procs", label="공정검사", blocks=["procs"])]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        empty = {"head": None, "sheets": {"items": {"rows": []}, "results": {"rows": []}, "procs": {"rows": []}}}
        if key and key.get("insp_seq"):
            first = s.scalars(select(QcFinalInsp).where(QcFinalInsp.insp_seq == int(key["insp_seq"]))).first()
            if first is not None:
                isv.assert_insp_doc_access(s, ctx.user, QcFinalInsp, first.insp_seq)  # 7.1 권한 없는 행이 있으면 머리째 막는다
        else:
            q = select(QcFinalInsp).order_by(QcFinalInsp.insp_date.desc(), QcFinalInsp.insp_seq.desc(), QcFinalInsp.serl)
            if cond.get("insp_no"):
                q = q.where(QcFinalInsp.insp_no == str(cond["insp_no"]).strip())
            if cond.get("insp_date_from"):
                q = q.where(QcFinalInsp.insp_date >= cond["insp_date_from"])
            if cond.get("insp_date_to"):
                q = q.where(QcFinalInsp.insp_date <= cond["insp_date_to"])
            if cond.get("insp_req_no"):
                q = q.where(QcFinalInsp.insp_req_seq.in_(select(QcInspReq.insp_req_seq).where(QcInspReq.insp_req_no == cond["insp_req_no"].strip())))
            if (dv := isv.insp_doc_visible(s, ctx.user, QcFinalInsp)) is not None:
                q = q.where(dv)
            first = s.scalars(q.limit(1)).first()
        if first is None:
            return empty
        docs = list(s.scalars(select(QcFinalInsp).where(QcFinalInsp.insp_seq == first.insp_seq).order_by(QcFinalInsp.serl)))
        if (vis := project_visible(s, ctx.user, QcFinalInsp.pjt_seq)) is not None:
            ok = set(s.scalars(select(QcFinalInsp.serl).where(vis, QcFinalInsp.insp_seq == first.insp_seq)))
            docs = [d for d in docs if d.serl in ok]
        head = {f.name: getattr(first, f.name, None) for f in HEAD}
        head["remark"] = isv.common_remark(docs)
        for f, k in (("biz_unit_seq", "biz_unit"), ("insp_dept_seq", "dept"), ("inspector_seq", "emp")):
            fill_help(s, [head], f, k)
        reqs = list(s.scalars(select(QcInspReq).where(QcInspReq.insp_req_seq.in_({d.insp_req_seq for d in docs} - {None} or [-1]))))
        disp = {r["insp_req_seq"]: r for r in isv.req_rows(s, reqs)}
        rows, results = [], []
        for d in docs:
            row = {c.name: getattr(d, c.name, None) for c in ITEM_COLS}
            r = disp.get(d.insp_req_seq, {})
            for k in ("item_nm", "item_no", "req_qty", "lot_no", "wo_no", "result_no", "insp_req_no", "pjt_cd", "pjt_nm", "unit_nm"):
                row[k] = r.get(k)
            # 저장 시점의 값을 보인다. 프로젝트 품목에서 비어 있으면 미완료다
            row["proc_insp_judge_nm"] = code_name(d.proc_insp_judge, session=s) or ("미완료" if d.pjt_seq else None)
            rows.append(row)
            results += isv.results_rows(s, d.insp_req_seq, d.item_results)
        fill_help(s, rows, "defect_type_seq", "defect_type")
        fill_help(s, rows, "defect_cause_seq", "defect_cause")
        return {"head": head, "sheets": {"items": {"rows": rows}, "results": {"rows": results},
                                         "procs": {"rows": isv.proc_rows(s, [d.wo_seq for d in docs if d.wo_seq])}}}

    # ------------------------------------------------------------ 저장 = 검사 확정
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        isv.assert_new_doc_only(head, sheets)
        rows = isv.new_row_check([dict(r) for r in sheets.get("items", [])])
        res_rows = [dict(r) for r in sheets.get("results", [])]
        errs = Errors()
        reqs: dict[int, QcInspReq] = {}
        seen_req: set[int] = set()
        for i, row in enumerate(rows):
            req = s.get(QcInspReq, row.get("insp_req_seq")) if row.get("insp_req_seq") else None
            if req is None:
                errs.add("items", i, "insp_req_seq", "없는 검사의뢰입니다.")
                continue
            if req.insp_kind != code("6031", "최종검사", session=s) or req.src_kind != "PDRES":
                errs.add("items", i, "insp_req_seq", f"검사의뢰 {req.insp_req_no}은(는) 최종검사 의뢰가 아닙니다.")
                continue
            if req.biz_unit_seq != head.get("biz_unit_seq"):
                errs.add("items", i, "insp_req_seq", f"검사의뢰 {req.insp_req_no}의 사업단위가 머리의 사업단위와 다릅니다.")
            if req.insp_req_seq in seen_req:
                errs.add("items", i, "insp_req_seq", "같은 검사의뢰가 이 문서에 두 번 있습니다.")
            seen_req.add(req.insp_req_seq)
            reqs[i] = req
        errs.raise_if_any()
        if head.get("insp_date") and any(r.req_date and head["insp_date"] < r.req_date for r in reqs.values()):
            errs.add("head", None, "insp_date", "검사일은 검사의뢰일보다 앞설 수 없습니다.")
        if (vis := project_visible(s, ctx.user, QcInspReq.pjt_seq)) is not None:
            ok = set(s.scalars(select(QcInspReq.insp_req_seq).where(vis, QcInspReq.insp_req_seq.in_(list(seen_req)))))
            for i, r in reqs.items():
                if r.insp_req_seq not in ok:
                    errs.add("items", i, "insp_req_seq", "프로젝트 권한이 없는 검사의뢰입니다.")
        qtys: dict[int, tuple] = {}
        extras: dict[int, dict] = {}
        for i, row in enumerate(rows):
            req = reqs[i]
            qtys[i] = isv.check_qty_and_judge(s, row, i, req, errs)
            res = s.get(PdWorkResult, req.src_seq)
            if res is None or res.is_canceled:
                errs.add("items", i, "insp_req_seq", f"검사의뢰 {req.insp_req_no}의 작업실적이 없거나 취소됐습니다.")
                continue
            extras[i] = {"res": res, "wo": s.get(PdWorkorder, res.wo_seq)}
        results = isv.results_by_req(s, res_rows, seen_req, "is_final", errs)
        errs.raise_if_any()

        # 7.7절 합격 저장 조건
        passing = [i for i in range(len(rows)) if qtys[i][1] > 0]
        if passing and not action_allowed(s, ctx.user, PASS_ACTION):
            raise Forbidden("최종검사 합격 판정 기능권한이 없습니다(합격수량이 있는 행은 품질관리의 검사원 자격 사원만 저장할 수 있습니다).")
        blocks: dict[int, object] = {}
        for i in range(len(rows)):
            wo = extras[i]["wo"]
            blocks[i] = open_ncr_blockers(s, wo_seq=wo.wo_seq)
        for i in passing:
            b = blocks[i]
            if b.blocked:
                errs.add("items", i, "pass_qty", "합격으로 저장할 수 없습니다(7.7절): " + " ".join(b.reasons))
        if errs.items:
            raise Conflict("공정검사 최종판정이 합격이 아니거나 미결 부적합이 있어 합격으로 저장할 수 없습니다. " + " / ".join(e.message for e in errs.items))

        no = next_no("QC_FINAL", head["insp_date"], session=s)
        if no is None:
            no = (head.get("insp_no") or "").strip()
            if not no:
                errs.add("head", None, "insp_no", "최종검사번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
            elif s.scalars(select(QcFinalInsp.insp_seq).where(QcFinalInsp.insp_no == no).limit(1)).first() is not None:
                errs.add("head", None, "insp_no", f"최종검사번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
        insp_seq = isv.next_insp_seq(s, QcFinalInsp)
        warnings: list[str] = []
        for i, row in enumerate(rows):
            req, (insp, ok_q, fail_q) = reqs[i], qtys[i]
            res, wo = extras[i]["res"], extras[i]["wo"]
            b = blocks[i]
            judge_extra = {"proc_insp_judge": None}
            tmp = {"wo_seq": wo.wo_seq, "pjt_seq": wo.pjt_seq or req.pjt_seq}
            final_extras(s, [tmp])
            judge_extra["proc_insp_judge"] = tmp["proc_insp_judge"]
            obj = QcFinalInsp(
                insp_seq=insp_seq, serl=i + 1, insp_no=no, insp_date=head["insp_date"], insp_dept_seq=head["insp_dept_seq"],
                inspector_seq=head["inspector_seq"], insp_req_seq=req.insp_req_seq, wo_seq=wo.wo_seq, result_seq=res.result_seq,
                item_seq=req.item_seq, insp_qty=insp, pass_qty=ok_q, fail_qty=fail_q, judge=row["judge"],
                proc_insp_judge=judge_extra["proc_insp_judge"], open_ncr_cnt=b.open_ncr_cnt, lot_seq=req.lot_seq, pjt_seq=req.pjt_seq,
                unit_seq=req.unit_seq, defect_type_seq=row.get("defect_type_seq") or None, defect_cause_seq=row.get("defect_cause_seq") or None,
                item_results=results.get(req.insp_req_seq), remark=row.get("remark") or head.get("remark") or None,
                biz_unit_seq=head["biz_unit_seq"])
            s.add(obj)
            s.flush()
            isv.refresh_req_after_insp(s, req, insp, [code_name(row["judge"], session=s)])
            if ok_q > 0:
                self._auto_in(s, obj, res, wo, ok_q, head["insp_date"], warnings)
        s.flush()
        msg = f"저장했습니다(검사 확정). 최종검사번호 {no}"
        return {"key": {"insp_seq": insp_seq}, "message": msg + ("".join(f"\n{w}" for w in warnings))}

    @staticmethod
    def _auto_in(s, obj: QcFinalInsp, res: PdWorkResult, wo: PdWorkorder, ok_q, in_date, warnings: list[str]) -> None:
        """합격수량의 자동입고(7.5절 자동입고 조건 중 `최종검사 합격`). 조건이 안 맞으면 입고대기로 두고 생산입고입력에서 입고한다."""
        site = site_item(s, res.biz_unit_seq, res.item_seq)
        wc = s.get(PdWorkcenter, res.wc_seq) if res.wc_seq else None
        if not (site and site.is_auto_in and env_bool("PD_AUTO_IN", True, session=s) and wc is not None and wc.wc_kind == code("6010", "사내생산", session=s)):
            return
        try:
            with s.begin_nested():
                prod_in_seq, serl = pd_services.create_prod_in(s, result_seq=res.result_seq, in_qty=ok_q, in_date=in_date, is_auto=True,
                                                               final_insp_seq=obj.insp_seq)
        except (Conflict, Invalid) as e:
            warnings.append(f"자동입고를 하지 못해 입고대기로 둡니다({res.result_no}): {e}")
            return
        obj.prod_in_seq, obj.prod_in_serl = prod_in_seq, serl
        s.refresh(res)

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        raise Conflict(isv.lock_msg())
