"""작업실적입력 (ERP 04 5.4.1절, 7.5·7.8절, 4.2절) — 머리 + 위 시트(실적) + 아래 탭(자재·작업자).

- 머리(사업단위*·생산부서·작업일*·워크센터)는 조회조건이면서 새 행의 기본값이다("워크센터항목은 조회용으로만 사용된다"). 조회조건에도 같은 칸이 있다.
  작업지시조회의 [작업실적] Jump가 `init`으로 머리와 시트 `sheet1` 새 행(작업지시번호·제품·공정 등)을 채워 연다.
- 위 시트의 한 줄은 `pd_work_result`. 행을 고르면 그 실적의 자재(`mat`)·작업자(`labor`) 탭만 다시 읽는다(`select_query`).
- **MES 실적(원천 MES)은 이 화면에서 고치거나 지울 수 없다**(서버가 거절한다. 고칠 일은 MES에서 같은 실적번호로 다시 보낸다). 수동 입력(원천 ERP)은
  환경설정 `PD_RESULT_MANUAL`이 켜져 있고 Action권한 `PD.RESULT.MANUAL`(작업실적 수동입력)이 있을 때만 저장·삭제한다(위 시트와 작업자 탭).
- 생산수량 = 양품수량 + 불량수량(서버가 다시 계산). 작업공수 = 작업자 탭의 합, 없으면 작업시간(분) × 작업인원 ÷ 60.
  마감월(05 `생산실적마감`)·프로젝트마감 달의 입력·수정·삭제와 중단 중인 작업지시의 입력은 막는다.
- 저장·삭제 뒤: 작업지시의 양품 누계·공정 완료·완료 판정(7.8절), 최종 공정 실적의 입고대기 표시·최종검사 의뢰·자동입고(7.5절), IF-PMS-06(7.12절).
- 자재 탭 버튼(고른 행의 `result_seq`로 그 실적을 안다. 위 시트나 아래 시트 어느 쪽에서 골라도 된다):
  [소요자재조회](표준품: 제품별공정별소요자재로 새 행) · [투입처리](표준품: 현장창고 출고 수불 `생산투입` `PDMAT`) · [투입취소] · [건별투입자재삭제] ·
  [출고자재가져오기](프로젝트 작업지시: 02 프로젝트자재출고 행을 투입 기록으로. 수불은 만들지 않는다, 4.2절).
  MES가 보낸 투입 행(원천 MES)은 고치거나 지울 수 없다. 프로젝트 작업지시의 자재 행은 [출고자재가져오기]로만 더한다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import AppError, Conflict, Errors, Forbidden, Invalid
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, screen
from plant_common.settings import env_bool

from ....lookups import fill_help
from ...pj import services as pj
from ...sy.services import action_allowed
from .. import req_services
from .. import result_services as rs
from ..models import PdMatInput, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult

MANUAL_ACTION = "PD.RESULT.MANUAL"

HEAD_COLS = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit", width=100),
    F("prod_dept_seq", "생산부서", "help", help="dept", width=120),
    F("work_date", "작업일", "date", required=True, default="today", width=100),
    F("wc_seq", "워크센터", "help", help="wc", width=130),
]
WO_MAP = {"pd_wo_seq": "wo_seq", "pd_wo_cd": "wo_cd", "pd_wo_nm": "wo_nm", "wc_seq": "wc_seq", "wc_cd": "wc_cd", "wc_nm": "wc_nm",
          "proc_seq": "proc_seq", "proc_cd": "proc_cd", "proc_nm": "proc_nm", "routing_seq": "routing_seq", "routing_cd": "routing_cd",
          "routing_nm": "routing_nm", "item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec", "wo_qty": "wo_qty",
          "pjt_seq": "pjt_seq", "pjt_cd": "pjt_cd", "unit_seq": "unit_seq", "unit_nm": "unit_nm", "wbs_key": "wbs_key", "wbs_name": "wbs_name"}

RES_COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("wo_seq", "작업지시번호", "help", help="pd_wo", required=True, key_edit=True, width=130, help_map=WO_MAP),
    F("wc_seq", "워크센터", "help", help="wc", width=120),
    F("item_nm", "제품명", readonly=True, width=160),
    F("item_no", "제품번호", readonly=True, width=120),
    F("spec", "제품규격", readonly=True, width=120),
    F("routing_seq", "공정차수", "help", help="routing", readonly=True, width=110),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("proc_item_nm", "공정품명", readonly=True, width=120),
    F("proc_item_no", "공정품번호", readonly=True, width=110),
    F("wo_qty", "작업지시수량", "qty", readonly=True, width=90),
    F("prod_qty", "생산수량", "qty", readonly=True, width=90),
    F("good_qty", "양품수량", "qty", required=True, width=90),
    F("bad_qty", "불량수량", "qty", width=90),
    F("start_at", "작업시작시간", "datetime", width=140),
    F("end_at", "작업종료시간", "datetime", width=140),
    F("work_min", "작업시간(분)", "int", width=90),
    F("worker_cnt", "작업인원", "int", width=70),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("rep_emp_seq", "대표작업자", "help", help="emp", width=110),
    F("lot_no", "LotNo", width=130),
    F("valid_date", "유효일", "date", width=100),
    F("result_no", "실적번호", readonly=True, width=130),
    F("source", "원천", "code", major="6013", readonly=True, width=60),
    F("is_proc_done", "공정완료", "check", width=70),
    F("defect_type_seq", "불량유형", "help", help="defect_type", width=110),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=120),
    F("in_status", "입고상태", "code", major="6015", readonly=True, width=80),
    F("pjt_seq", "프로젝트", "int", hidden=True, readonly=True),
    F("unit_seq", "호기", "int", hidden=True, readonly=True),
    F("wbs_key", "WBS키", hidden=True, readonly=True),
    F("item_seq", "제품", "int", hidden=True, readonly=True),
    F("result_dept_seq", "생산부서", "int", hidden=True, readonly=True),
    F("work_date", "작업일", "date", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
EDIT_COLS = ("wc_seq", "good_qty", "bad_qty", "start_at", "end_at", "work_min", "worker_cnt", "rep_emp_seq", "lot_no", "valid_date",
             "is_proc_done", "defect_type_seq")

MAT_COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("mat_item_seq", "자재명", "help", help="item", required=True, width=170),
    F("spec", "자재규격", readonly=True, width=120),
    F("unit_cd", "단위", "help", help="unit", required=True, width=80,
      help_map={"unit_seq": "unit_cd", "unit_cd": "unit_cd_cd", "unit_nm": "unit_cd_nm"}),
    F("req_qty", "소요수량", "qty", width=90),
    F("input_qty", "투입수량", "qty", width=90),
    F("lot_seq", "LotNo", "help", help="lot", width=130),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("field_wh_seq", "현장(출고)창고", "help", help="wh", required=True, width=120),
    F("remark", "비고", width=160),
    F("source", "원천", "code", major="6013", readonly=True, width=60),
    F("ledger_yn", "투입처리", "check", readonly=True, width=70),
    F("out_kind", "출고연결", readonly=True, width=70),
    F("out_seq", "출고", "int", hidden=True),
    F("out_serl", "출고행", "int", hidden=True),
]
MAT_EDIT = ("mat_item_seq", "unit_cd", "req_qty", "input_qty", "lot_seq", "field_wh_seq", "remark")

LABOR_COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("emp_seq", "사번", "help", help="emp", required=True, key_edit=True, width=110),
    F("work_min", "작업시간(분)", "int", width=100),
    F("labor_hr", "작업공수", "qty", width=100),
]


@screen("FrmWPDWorkResult")
class WorkResultScreen(Screen):
    name = "작업실적입력"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
        F("prod_dept_seq", "생산부서", "help", help="dept"),
        F("work_date", "작업일", "date", default="today"),
        F("wc_seq", "워크센터", "help", help="wc"),
    ]
    head = Head(key=["biz_unit_seq", "work_date"], fields=HEAD_COLS)
    sheets = [
        Sheet(id="sheet1", label="작업실적", key=["result_seq"], columns=RES_COLS, select_query=True),
        Sheet(id="mat", label="자재", key=["result_seq", "serl"], columns=MAT_COLS),
        Sheet(id="labor", label="작업자", key=["result_seq", "emp_seq"], columns=LABOR_COLS),
    ]
    tabs = [Tab(id="mat", label="자재", blocks=["mat"]), Tab(id="labor", label="작업자", blocks=["labor"])]
    actions = [
        Action(id="calc_mat", label="소요자재조회", scope="rows"),
        Action(id="input_mat", label="투입처리", scope="rows", ask="고른 자재 행을 투입처리하시겠습니까? 현장창고에서 출고됩니다(표준품)."),
        Action(id="cancel_input", label="투입취소", scope="rows", ask="고른 자재 행의 투입을 취소하시겠습니까?"),
        Action(id="delete_mat", label="건별투입자재삭제", scope="rows", ask="고른 자재 행을 지우시겠습니까?"),
        Action(id="get_out", label="출고자재가져오기", scope="rows"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("result_seq"):  # 위 시트에서 행을 골랐다: 아래 탭만
            res = self._result(s, ctx, int(key["result_seq"]))
            return {"head": None, "sheets": {"mat": {"rows": self._mat_rows(s, res)}, "labor": {"rows": self._labor_rows(s, res)}}}
        q = select(PdWorkResult).where(PdWorkResult.is_canceled == False).order_by(PdWorkResult.work_date, PdWorkResult.result_no)  # noqa: E712
        for f, col in (("biz_unit_seq", PdWorkResult.biz_unit_seq), ("prod_dept_seq", PdWorkResult.result_dept_seq),
                       ("work_date", PdWorkResult.work_date), ("wc_seq", PdWorkResult.wc_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if (vis := req_services.project_visible(s, ctx.user, PdWorkResult.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(r, c.name, None) for c in RES_COLS if hasattr(r, c.name)} for r in s.scalars(q)]
        rs.fill_result_rows(s, rows)
        head = {f.name: cond.get(f.name) for f in HEAD_COLS}
        fill_help(s, [head], "biz_unit_seq", "biz_unit")
        fill_help(s, [head], "prod_dept_seq", "dept")
        fill_help(s, [head], "wc_seq", "wc")
        return {"head": head, "sheets": {"sheet1": {"rows": rows}, "mat": {"rows": []}, "labor": {"rows": []}}}

    def _result(self, s, ctx: ScreenContext, result_seq: int) -> PdWorkResult:
        res = s.get(PdWorkResult, result_seq)
        if res is None:
            raise Conflict("이미 지워졌거나 없는 실적입니다. 다시 조회하십시오.")
        if res.pjt_seq and not pj.has_project_access(s, res.pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        return res

    @staticmethod
    def _mat_rows(s, res: PdWorkResult) -> list[dict]:
        rows = [{c.name: getattr(m, c.name, None) for c in MAT_COLS if hasattr(m, c.name)}
                for m in s.scalars(select(PdMatInput).where(PdMatInput.result_seq == res.result_seq).order_by(PdMatInput.serl))]
        return rs.fill_mat_rows(s, rows)

    @staticmethod
    def _labor_rows(s, res: PdWorkResult) -> list[dict]:
        rows = [{c.name: getattr(m, c.name, None) for c in LABOR_COLS if hasattr(m, c.name)}
                for m in s.scalars(select(PdWorkLabor).where(PdWorkLabor.result_seq == res.result_seq).order_by(PdWorkLabor.emp_seq))]
        return rs.fill_labor_rows(s, rows)

    # ---------- 저장 ----------
    @staticmethod
    def _require_manual(ctx: ScreenContext) -> None:
        """수동 입력 허용 환경설정과 기능권한(8.2절)."""
        if not env_bool("PD_RESULT_MANUAL", True, session=ctx.session):
            raise Conflict("작업실적 수동입력이 허용되지 않습니다(환경설정 작업실적 수동입력 허용).")
        if not action_allowed(ctx.session, ctx.user, MANUAL_ACTION):
            raise Forbidden("작업실적 수동입력 기능권한이 없습니다.")

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("sheet1", []) if r.get("_state") in ("A", "U", "D")]
        labors = [r for r in sheets.get("labor", []) if r.get("_state") in ("A", "U", "D")]
        mats = [r for r in sheets.get("mat", []) if r.get("_state") in ("A", "U", "D")]
        if not (rows or labors or mats):
            return {"key": None, "message": "저장할 변경이 없습니다."}
        if rows or labors:
            self._require_manual(ctx)
        warnings: list[str] = []
        touched: dict[int, PdWorkorder] = {}
        counts = {"A": 0, "U": 0, "D": 0}
        errs = Errors()
        if any(r["_state"] == "A" for r in rows) and not head:
            errs.add("head", None, "work_date", "새 실적은 머리(사업단위·작업일)가 있어야 저장할 수 있습니다.")
        errs.raise_if_any()
        for i, r in enumerate(rows):
            self._save_result_row(ctx, head or {}, r, i, errs, warnings, touched, counts)
        errs.raise_if_any()
        s.flush()
        for r in labors:
            self._save_labor_row(ctx, r, labors.index(r), errs)
        for r in mats:
            self._save_mat_row(ctx, r, mats.index(r), errs)
        errs.raise_if_any()
        for res_seq in {r.get("result_seq") for r in labors + mats if r.get("result_seq")}:
            res = s.get(PdWorkResult, res_seq)
            if res is not None:
                rs.recompute_labor(s, res)
        msg = f"저장했습니다. 실적 {counts['A']}건 추가·{counts['U']}건 수정·{counts['D']}건 삭제"
        if warnings:
            msg += " (" + "; ".join(warnings) + ")"
        return {"key": None, "message": msg}

    def _save_result_row(self, ctx, head: dict, row: dict, i: int, errs: Errors, warnings: list[str], touched: dict, counts: dict) -> None:
        s = ctx.session
        state = row["_state"]
        if state == "A":
            wo = s.get(PdWorkorder, row["wo_seq"]) if row.get("wo_seq") else None
            if wo is None:
                errs.add("sheet1", i, "wo_seq", "작업지시를 찾을 수 없습니다.")
                return
            d = row.get("work_date") or head.get("work_date")
            if not isinstance(d, date) or not head.get("biz_unit_seq"):
                errs.add("head", None, "work_date", "작업일과 사업단위가 필요합니다.")
                return
            if wo.biz_unit_seq and head.get("biz_unit_seq") and wo.biz_unit_seq != head["biz_unit_seq"]:
                errs.add("sheet1", i, "wo_seq", "머리의 사업단위와 작업지시의 사업단위가 다릅니다.")
                return
            if wo.is_stopped:
                errs.add("sheet1", i, "wo_seq", f"중단 중인 작업지시입니다({wo.wo_no}).")
                return
            if not self._guard(s, ctx, wo.biz_unit_seq, wo, d, i, errs):
                return
            if not self._check_values(row, i, errs) or not self._check_wc(s, wo, row.get("wc_seq"), i, errs):
                return
            res = PdWorkResult(result_no=rs.new_result_no(s, d), source=code("6013", "ERP", session=s), work_date=d, wo_seq=wo.wo_seq,
                               item_seq=wo.item_seq, proc_seq=wo.proc_seq, wc_seq=wo.wc_seq, biz_unit_seq=wo.biz_unit_seq,
                               result_dept_seq=head.get("prod_dept_seq") or wo.prod_dept_seq, pjt_seq=wo.pjt_seq, unit_seq=wo.unit_seq,
                               wbs_key=wo.wbs_key, in_qty=Decimal(0), final_insp_yn=False, is_canceled=False, is_proc_done=False)
            apply(res, row, RES_COLS, is_new=True)
            res.work_date = d
            res.wc_seq = res.wc_seq or wo.wc_seq
            self._derive(res, wo)
            s.add(res)
            s.flush()
            counts["A"] += 1
        else:
            res = s.get(PdWorkResult, row.get("result_seq"))
            if res is None:
                errs.add("sheet1", i, "result_seq", "이미 지워졌거나 없는 실적입니다. 다시 조회하십시오.")
                return
            wo = s.get(PdWorkorder, res.wo_seq)
            if rs.is_mes(s, res):
                raise Conflict(f"MES에서 받은 실적({res.result_no})은 이 화면에서 {'지울' if state == 'D' else '고칠'} 수 없습니다. "
                               "MES에서 고쳐 같은 실적번호로 다시 보냅니다.")
            if res.is_canceled:
                raise Conflict(f"취소된 실적입니다({res.result_no}).")
            if not self._guard(s, ctx, res.biz_unit_seq, wo, res.work_date, i, errs):
                return
            if state == "U":
                check_updated_at(res, row.get("updated_at"))
                if not self._check_values(row, i, errs):
                    return
                if row.get("wc_seq") and row["wc_seq"] != res.wc_seq and not self._check_wc(s, wo, row["wc_seq"], i, errs):
                    return
                apply(res, row, [f for f in RES_COLS if f.name in EDIT_COLS], is_new=False)
                if Decimal(str(res.in_qty or 0)) > Decimal(str(res.good_qty or 0)):
                    errs.add("sheet1", i, "good_qty", f"이미 생산입고한 수량({rs.qstr(res.in_qty)})보다 작게 고칠 수 없습니다.")
                    return
                self._derive(res, wo)
                counts["U"] += 1
            else:
                if Decimal(str(res.in_qty or 0)) > 0 or rs.prod_in_rows_of(s, res.result_seq):
                    raise Conflict(f"생산입고가 있는 실적은 지울 수 없습니다({res.result_no}). 생산입고를 먼저 지우십시오.")
                # 최종검사 의뢰는 04 취소 처리로 지운다. 검사가 시작된 의뢰면 Conflict로 삭제가 막힌다(6.5절)
                rs.revert_result(s, res, warnings)
                s.delete(res)
                s.flush()
                if wo is not None:
                    touched[wo.wo_seq] = wo
                    rs.refresh_workorder(s, wo)
                counts["D"] += 1
                return
        if wo is not None:
            touched[wo.wo_seq] = wo
            rs.apply_result_effects(s, res, wo, warnings)

    def _guard(self, s, ctx, biz_unit_seq, wo, d: date, i: int, errs: Errors) -> bool:
        """마감월(05 생산실적마감)과 프로젝트(권한·호기·프로젝트마감)를 본다. 막히면 행 오류로 모은다."""
        try:
            rs.assert_production_open(s, biz_unit_seq, d)
            if wo is not None and wo.pjt_seq:
                pj.validate_project_ref(s, wo.pjt_seq, unit_seq=wo.unit_seq, user=ctx.user, ref_date=d, new_input=False, check_close=True)
        except AppError as e:
            errs.add("sheet1", i, "wo_seq", str(e))
            return False
        return True

    @staticmethod
    def _check_values(row: dict, i: int, errs: Errors) -> bool:
        ok = True
        for f in ("good_qty", "bad_qty"):
            if row.get(f) is not None and row[f] < 0:
                errs.add("sheet1", i, f, "수량은 0 이상이어야 합니다.")
                ok = False
        for f in ("work_min", "worker_cnt"):
            if row.get(f) is not None and row[f] < 0:
                errs.add("sheet1", i, f, "0 이상이어야 합니다.")
                ok = False
        if row.get("start_at") and row.get("end_at") and row["end_at"] < row["start_at"]:
            errs.add("sheet1", i, "end_at", "작업종료시간은 시작시간보다 빠를 수 없습니다.")
            ok = False
        return ok

    @staticmethod
    def _check_wc(s, wo: PdWorkorder | None, wc_seq, i: int, errs: Errors) -> bool:
        """행의 워크센터(실제 작업한 워크센터)는 있고 사용 중이며 작업지시의 사업단위(생산사업장) 것이어야 한다. 비어 있으면 작업지시의 워크센터를 쓴다."""
        if not wc_seq:
            return True
        wc = s.get(PdWorkcenter, wc_seq)
        if wc is None:
            errs.add("sheet1", i, "wc_seq", "워크센터를 찾을 수 없습니다.")
        elif not wc.use_yn:
            errs.add("sheet1", i, "wc_seq", f"사용하지 않는 워크센터입니다({wc.wc_cd}).")
        elif wo is not None and wc.biz_unit_seq and wo.biz_unit_seq and wc.biz_unit_seq != wo.biz_unit_seq:
            errs.add("sheet1", i, "wc_seq", f"작업지시의 사업단위와 다른 사업단위의 워크센터입니다({wc.wc_cd}).")
        else:
            return True
        return False

    @staticmethod
    def _derive(res: PdWorkResult, wo: PdWorkorder | None) -> None:
        """서버가 정하는 값: 생산수량 = 양품 + 불량, 작업시간(분)(시작·종료가 있고 비어 있으면), 생산 Lot 기본값 `작업지시번호-01`(4.5절, 최종 공정만)."""
        res.good_qty = rs.d5(res.good_qty)
        res.bad_qty = rs.d5(res.bad_qty)
        res.prod_qty = res.good_qty + res.bad_qty
        if res.work_min is None and res.start_at and res.end_at:
            res.work_min = int((res.end_at - res.start_at).total_seconds() // 60)
        if not res.lot_no and wo is not None and wo.is_last_proc:
            res.lot_no = f"{wo.wo_no}-01"

    # ---------- 작업자 탭 저장 ----------
    def _own_result(self, ctx, row: dict, block: str, i: int, errs: Errors) -> PdWorkResult | None:
        s = ctx.session
        res = s.get(PdWorkResult, row.get("result_seq")) if row.get("result_seq") else None
        if res is None:
            errs.add(block, i, "result_seq", "실적을 먼저 저장하고 고른 뒤에 입력하십시오.")
            return None
        if res.pjt_seq and not pj.has_project_access(s, res.pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        if res.is_canceled:
            raise Conflict(f"취소된 실적입니다({res.result_no}).")
        return res

    def _save_labor_row(self, ctx, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        res = self._own_result(ctx, row, "labor", i, errs)
        if res is None:
            return
        if rs.is_mes(s, res):
            raise Conflict(f"MES에서 받은 실적({res.result_no})의 작업자는 이 화면에서 고칠 수 없습니다.")
        if not self._guard(s, ctx, res.biz_unit_seq, s.get(PdWorkorder, res.wo_seq), res.work_date, i, errs):
            return
        state = row["_state"]
        if state == "A":
            if not row.get("emp_seq"):
                return
            if s.get(PdWorkLabor, (res.result_seq, row["emp_seq"])) is not None:
                errs.add("labor", i, "emp_seq", "이미 있는 작업자입니다.")
                return
            lb = PdWorkLabor(result_seq=res.result_seq, emp_seq=row["emp_seq"])
            s.add(lb)
        else:
            lb = s.get(PdWorkLabor, (res.result_seq, row.get("emp_seq")))
            if lb is None:
                errs.add("labor", i, "emp_seq", "이미 지워졌거나 없는 작업자입니다. 다시 조회하십시오.")
                return
            if state == "D":
                s.delete(lb)
                s.flush()
                return
        wm = row.get("work_min")
        if (wm is not None and wm < 0) or (row.get("labor_hr") is not None and row["labor_hr"] < 0):
            errs.add("labor", i, "work_min", "0 이상이어야 합니다.")
            return
        lb.work_min = wm if wm is not None else lb.work_min
        lb.labor_hr = (rs.d5(row["labor_hr"]) if row.get("labor_hr") is not None
                       else (rs.d5(Decimal(lb.work_min or 0) / Decimal(60))))
        lb.wo_seq, lb.wc_seq, lb.work_date, lb.biz_unit_seq = res.wo_seq, res.wc_seq, res.work_date, res.biz_unit_seq
        lb.pjt_seq, lb.unit_seq, lb.wbs_key = res.pjt_seq, res.unit_seq, res.wbs_key
        s.flush()

    # ---------- 자재 탭 저장 ----------
    def _save_mat_row(self, ctx, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        res = self._own_result(ctx, row, "mat", i, errs)
        if res is None:
            return
        wo = s.get(PdWorkorder, res.wo_seq)
        if not self._guard(s, ctx, res.biz_unit_seq, wo, res.work_date, i, errs):
            return
        state = row["_state"]
        if state == "A":
            out = None
            if wo is not None and wo.pjt_seq:
                if not (row.get("out_seq") and row.get("out_serl")):
                    errs.add("mat", i, "mat_item_seq", "프로젝트 작업지시의 자재는 [출고자재가져오기]로만 더합니다(4.2절).")
                    return
                out = self._out_row(s, wo, row.get("out_seq"), row.get("out_serl"))  # 서버가 그 작업지시의 출고 행에서 다시 찾는다
                if out is None:
                    errs.add("mat", i, "mat_item_seq", "이 작업지시의 출고 행이 아닙니다. [출고자재가져오기]로 가져온 행만 저장할 수 있습니다(4.2절).")
                    return
            if not self._check_mat(row, i, errs):
                return
            m = PdMatInput(result_seq=res.result_seq, serl=rs.next_input_serl(s, res.result_seq), source=code("6013", "ERP", session=s),
                           ledger_yn=False, biz_unit_seq=res.biz_unit_seq, input_qty=Decimal(0))
            apply(m, row, [f for f in MAT_COLS if f.name in MAT_EDIT], is_new=True)
            if out is not None:  # 품목·단위·Lot은 출고 행의 값이고 수량은 출고수량을 넘지 못한다
                self._take_out_values(m, out)
                if not self._check_out_qty(m, out, i, errs):
                    return
                m.out_kind, m.out_seq, m.out_serl = "PJOUT", out.out_seq, out.serl
            s.add(m)
            s.flush()
            return
        m = s.get(PdMatInput, (res.result_seq, row.get("serl")))
        if m is None:
            errs.add("mat", i, "serl", "이미 지워졌거나 없는 자재 행입니다. 다시 조회하십시오.")
            return
        if m.source == code("6013", "MES", session=s):
            raise Conflict("MES에서 받은 투입은 이 화면에서 고치거나 지울 수 없습니다. MES에서 투입수량 0으로 정정합니다.")
        if state == "D":
            rs.delete_input(s, res, m)
            return
        if m.ledger_yn:  # 투입처리한 행은 비고만(수량·Lot을 바꾸려면 투입취소 먼저)
            m.remark = row.get("remark", m.remark)
            return
        if not self._check_mat(row, i, errs):
            return
        apply(m, row, [f for f in MAT_COLS if f.name in MAT_EDIT], is_new=False)
        if wo is not None and wo.pjt_seq and m.out_seq and m.out_serl:  # 출고에 이어진 행은 품목·단위·Lot을 바꾸지 못하고 수량은 출고수량 이하
            out = self._out_row(s, wo, m.out_seq, m.out_serl)
            if out is None:
                errs.add("mat", i, "mat_item_seq", "이어진 출고 행이 이 작업지시의 것이 아닙니다.")
                return
            self._take_out_values(m, out)
            if not self._check_out_qty(m, out, i, errs):
                return
        s.flush()

    @staticmethod
    def _out_row(s, wo: PdWorkorder, out_seq, out_serl):
        """그 작업지시에 출고된 자재 행(`out_rows_for_workorder`) 가운데 (출고, 행)이 같은 것. 없으면 `None`."""
        for _head, r in rs.out_rows_for_workorder(s, wo):
            if r.out_seq == int(out_seq) and r.serl == int(out_serl):
                return r
        return None

    @staticmethod
    def _take_out_values(m: PdMatInput, out) -> None:
        m.mat_item_seq, m.lot_seq = out.item_seq, out.lot_seq
        m.unit_cd = out.base_unit_seq or out.qty_unit_seq
        m.field_wh_seq = m.field_wh_seq or out.wh_seq

    @staticmethod
    def _check_out_qty(m: PdMatInput, out, i: int, errs: Errors) -> bool:
        cap = rs.d5(out.base_qty if out.base_qty is not None else out.qty)
        if m.input_qty is not None and rs.d5(m.input_qty) > cap:
            errs.add("mat", i, "input_qty", f"투입수량이 출고수량({rs.qstr(cap)})을 넘습니다.")
            return False
        return True

    @staticmethod
    def _check_mat(row: dict, i: int, errs: Errors) -> bool:
        for f in ("input_qty", "req_qty"):
            if row.get(f) is not None and row[f] < 0:
                errs.add("mat", i, f, "수량은 0 이상이어야 합니다.")
                return False
        return True

    # ---------- 자재 버튼 ----------
    def _picked_results(self, ctx: ScreenContext, rows: list[dict]) -> list[tuple[PdWorkResult, PdWorkorder]]:
        s = ctx.session
        if not rows:
            raise Invalid("실적 또는 자재 행을 먼저 고르십시오.")
        out, seen = [], set()
        for r in rows:
            if not r.get("result_seq"):
                raise Conflict("저장하지 않은 실적입니다. 먼저 저장한 뒤 다시 고르십시오.")
            if r["result_seq"] in seen:
                continue
            seen.add(r["result_seq"])
            res = self._result(s, ctx, int(r["result_seq"]))
            if res.is_canceled:
                raise Conflict(f"취소된 실적입니다({res.result_no}).")
            out.append((res, s.get(PdWorkorder, res.wo_seq)))
        return out

    def action_calc_mat(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        new_rows = []
        for res, wo in self._picked_results(ctx, rows):
            rs.assert_production_open(s, res.biz_unit_seq, res.work_date)
            new_rows += rs.standard_requirements(s, res, wo)
        rs.fill_mat_rows(s, new_rows)
        return {"message": f"소요자재 {len(new_rows)}건을 가져왔습니다. 투입수량·Lot·창고를 확인하고 [투입처리]를 누르십시오.", "rows": {"mat": new_rows}}

    def action_get_out(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        new_rows = []
        for res, wo in self._picked_results(ctx, rows):
            if not wo.pjt_seq:
                raise Conflict("프로젝트 작업지시가 아닙니다. 표준품은 [소요자재조회]를 쓰십시오.")
            rs.assert_production_open(s, res.biz_unit_seq, res.work_date)
            new_rows += rs.import_out_rows(s, res, wo)
        rs.fill_mat_rows(s, new_rows)
        return {"message": f"출고된 자재 {len(new_rows)}건을 가져왔습니다. 저장하면 투입 기록이 됩니다(수불은 다시 일으키지 않습니다).",
                "rows": {"mat": new_rows}}

    def _each_mat(self, ctx: ScreenContext, rows: list[dict], fn, label: str, *, create: bool = False) -> dict:
        """고른 자재 행마다 따로 처리한다(행마다 savepoint). 못 한 행은 사유를 모은다."""
        s = ctx.session
        if not rows:
            raise Invalid("자재 행을 먼저 고르십시오.")
        done, failed = 0, []
        for r in rows:
            name = r.get("mat_item_nm") or r.get("mat_item_no") or r.get("serl") or "?"
            try:
                with s.begin_nested():
                    res = self._result(s, ctx, int(r["result_seq"])) if r.get("result_seq") else None
                    if res is None:
                        raise Conflict("저장하지 않은 실적의 자재입니다. 실적을 먼저 저장하십시오.")
                    wo = s.get(PdWorkorder, res.wo_seq)
                    rs.assert_production_open(s, res.biz_unit_seq, res.work_date)
                    m = s.get(PdMatInput, (res.result_seq, r["serl"])) if r.get("serl") else None
                    if m is None and not create:
                        raise Conflict("저장하지 않은 자재 행입니다.")
                    if m is not None and m.source == code("6013", "MES", session=s):
                        raise Conflict("MES에서 받은 투입은 이 화면에서 처리할 수 없습니다.")
                    fn(res, wo, m, r)
                done += 1
            except AppError as e:
                failed.append(f"{name}: {e}")
        msg = f"{label}: {done}건 처리"
        if failed:
            msg += f", {len(failed)}건 못 했습니다(" + "; ".join(failed) + ")"
        return {"message": msg, "result": {"done": done, "failed": failed}}

    def action_input_mat(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session

        def one(res, wo, m, r):
            if m is None:  # 소요자재조회로 가져온 저장 전 행: 지금 만든다
                if wo.pjt_seq:
                    raise Conflict("프로젝트 작업지시의 투입은 수불이 없습니다(4.2절).")
                m = PdMatInput(result_seq=res.result_seq, serl=rs.next_input_serl(s, res.result_seq), source=code("6013", "ERP", session=s),
                               biz_unit_seq=res.biz_unit_seq, ledger_yn=False, input_qty=Decimal(0))
                s.add(m)
            for f in MAT_EDIT:
                if f in r and r[f] is not None:
                    setattr(m, f, r[f])
            if not m.mat_item_seq or not m.unit_cd:
                raise Invalid("자재와 단위가 필요합니다.")
            s.flush()
            rs.post_input(s, res, wo, m)

        return self._each_mat(ctx, rows, one, "투입처리", create=True)

    def action_cancel_input(self, ctx: ScreenContext, key, rows, params) -> dict:
        def one(res, wo, m, r):
            if wo is not None and wo.pjt_seq:
                raise Conflict("프로젝트 작업지시의 투입은 수불이 없어 취소할 것이 없습니다. [건별투입자재삭제]를 쓰십시오.")
            rs.cancel_input(ctx.session, m)

        return self._each_mat(ctx, rows, one, "투입취소")

    def action_delete_mat(self, ctx: ScreenContext, key, rows, params) -> dict:
        return self._each_mat(ctx, rows, lambda res, wo, m, r: rs.delete_input(ctx.session, res, m), "건별투입자재삭제")
