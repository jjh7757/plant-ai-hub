"""03-10 생산Lot조회 (MES 03 5.22절, 6.7절 `mt_prod_lot`, 7.17절, 8.2·8.3절) — 처리 화면. 위 시트 = 생산 Lot, 아래 탭 = [공정별 실적]·[투입 자재].

- 조회조건: 공장★, 생산계획번호, 생산 LotNo(`prod_lot_no`), 품명, 프로젝트, 호기, 상태(`3517`). 03-09의 [생산Lot조회] Jump가 `{plant_seq, prod_lot_no}`로 연다.
- 위 시트: 생산 LotNo, 생산계획번호, 품번, 품명, 수량, 상태, 생성일시, 마지막 공정 작업지시번호, 공정완료 실적번호, 공정완료일시, 생산입고 대상 통지(순번, 송신 상태),
  상위 투입(작업지시번호, 실적번호, 투입일시). 행을 고르면(`select_query`) 아래 탭이 그 생산계획의 것으로 바뀐다.
- [공정별 실적]: 그 생산계획의 작업지시(02 `wo_siblings`) 순서대로 실적 수·작업공수·공정완료(취소 실적은 세지 않는다).
  [투입 자재]: 그 계획의 모든 작업지시에 투입된 자재(`mt_lineage_input`, 취소된 투입은 상태로 가린다).
- 버튼: [Lot 나누기](기능 `MT.LOT.SPLIT`, 수량★·사유★. 생산중 Lot에서 떼어 `-02` 이후를 만든다 — `pp/admin_services.prod_lot_split`),
  [입고대상 다시 보내기](`MT.LOT.SPLIT`. 송신이 `실패`로 끝난 통지만 같은 키로 다시 쌓는다 — `prod_target_resend`), Jump [공정실적조회](03-01).
- 데이터 권한(8.3절): 읽기 공장, 생산계획의 등급이 조회자의 열람 상한 이하인 Lot만. 합계 줄의 `hidden_rows`가 보이지 않는 행 수다. 처리는 쓰기 공장만.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdItem
from ...pp import admin_services as adm
from ...pp.models import PpResult
from ...sy import services as _sy
from ...wo import services as wo_s
from ...wo.models import WoPlan, WoWorkorder
from .. import services as mts
from ..models import MtInput, MtProdLot
from ._common import like, need_read_plant, need_rows, need_write_plant, plant_cond, run, scope_of

LIMIT = 2000

LOT_COLS = [
    F("prod_lot_seq", "생산 Lot", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("lot_no", "생산 LotNo", readonly=True, width=140),
    F("erp_plan_no", "생산계획번호", readonly=True, width=130),
    F("item_no", "품번", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=140),
    F("qty", "수량", "qty", readonly=True, width=70),
    F("status", "상태", "code", major="3517", readonly=True, width=70),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("last_wo_no", "마지막 공정 작업지시번호", readonly=True, width=140),
    F("done_result_no", "공정완료 실적번호", readonly=True, width=140),
    F("done_at", "공정완료일시", "datetime", readonly=True, width=140),
    F("in_target_seq_no", "생산입고 대상 통지 순번", "int", readonly=True, width=110),
    F("in_target_state", "생산입고 대상 송신 상태", readonly=True, width=110),
    F("used_wo_no", "상위 투입 작업지시번호", readonly=True, width=140),
    F("used_result_no", "상위 투입 실적번호", readonly=True, width=140),
    F("used_input_at", "상위 투입일시", "datetime", readonly=True, width=140),
]
PROC_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("step_text", "순서", readonly=True, width=60),
    F("erp_wo_no", "작업지시번호", readonly=True, width=120),
    F("proc_name", "공정", readonly=True, width=100),
    F("work_kind_name", "작업구분", readonly=True, width=80),
    F("status_name", "상태", readonly=True, width=70),
    F("result_cnt", "실적 수", "int", readonly=True, width=70),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("is_proc_done", "공정완료", "check", readonly=True, width=60),
]
INPUT_COLS = [
    F("input_seq", "투입", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=120),
    F("result_no", "실적번호", readonly=True, width=130),
    F("input_kind", "투입구분", "code", major="3515", readonly=True, width=70),
    F("item_name", "자재명", readonly=True, width=140),
    F("item_no", "자재번호", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=100),
    F("mill_cert_no", "자재성적서번호", readonly=True, width=130),
    F("tag_no", "식별표", readonly=True, width=130),
    F("piece_no", "피스", readonly=True, width=150),
    F("prod_lot_no", "생산 LotNo", readonly=True, width=140),
    F("qty", "투입수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("input_at", "투입일시", "datetime", readonly=True, width=140),
    F("status", "상태", "code", major="3516", readonly=True, width=60),
]


@screen("03-10")
class ProdLotScreen(Screen):
    module = "mt"
    name = "생산Lot조회"
    kind = "처리"
    cond = [
        plant_cond(),
        F("erp_plan_no", "생산계획번호"), F("prod_lot_no", "생산 LotNo"), F("item_name", "품명"),
        F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("status", "상태", "code", major="3517"),
    ]
    sheets = [
        Sheet(id="lots", label="생산 Lot", key=["prod_lot_seq"], columns=LOT_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="procs", label="공정별 실적", key=["wo_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="inputs", label="투입 자재", key=["input_seq"], columns=INPUT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [Tab(id="procs", label="공정별 실적", blocks=["procs"]), Tab(id="inputs", label="투입 자재", blocks=["inputs"])]
    actions = [
        Action(id="split", label="Lot 나누기", need="rw", scope="rows", action_cd="MT.LOT.SPLIT",
               params=[F("qty", "나눌 수량", "qty", required=True), F("reason", "사유", "textarea", required=True)]),
        Action(id="resend", label="입고대상 다시 보내기", need="rw", scope="rows", action_cd="MT.LOT.SPLIT",
               ask="송신이 실패로 끝난 생산입고 대상 통지를 같은 키로 다시 쌓습니다. 계속할까요?"),
    ]
    jumps = [Jump(id="to_results", label="공정실적조회", target="03-01", from_="lots")]

    # ------------------------------------------------------------ 조회
    def _lot_rows(self, s, lots: list[MtProdLot]) -> list[dict]:
        from ...pp import outbound as ob
        from ...pp.screens._common import latest_send_states

        plans = {p.plan_seq: p for p in s.scalars(select(WoPlan).where(WoPlan.plan_seq.in_({x.plan_seq for x in lots} or {-1})))}
        items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({x.item_seq for x in lots} or {-1})))}
        wo_ids = {x.last_wo_seq for x in lots if x.last_wo_seq} | {x.used_wo_seq for x in lots if x.used_wo_seq}
        wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_(wo_ids or {-1})))}
        res_ids = {x.done_result_seq for x in lots if x.done_result_seq}
        results = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_(res_ids or {-1})))}
        inps = {i.input_seq: i for i in s.scalars(select(MtInput).where(MtInput.input_seq.in_({x.used_input_seq for x in lots if x.used_input_seq} or {-1})))}
        in_res = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_({i.result_seq for i in inps.values()} or {-1})))}
        sends = latest_send_states(s, ob.IF_IN, list(results.values()))
        out = []
        for x in lots:
            it, pl, inp = items.get(x.item_seq), plans.get(x.plan_seq), inps.get(x.used_input_seq) if x.used_input_seq else None
            rno = results.get(x.done_result_seq) if x.done_result_seq else None
            out.append({"prod_lot_seq": x.prod_lot_seq, "plant_seq": x.plant_seq, "lot_no": x.lot_no, "erp_plan_no": pl.erp_plan_no if pl else None,
                        "item_no": it.item_no if it else None, "item_name": it.item_name if it else None, "qty": x.qty, "status": x.status,
                        "created_at": x.created_at, "last_wo_no": wos.get(x.last_wo_seq), "done_result_no": rno, "done_at": x.done_at,
                        "in_target_seq_no": x.in_target_seq_no, "in_target_state": sends.get(rno) if rno else None, "used_wo_no": wos.get(x.used_wo_seq),
                        "used_result_no": in_res.get(inp.result_seq) if inp else None, "used_input_at": inp.input_at if inp else None})
        return out

    def _detail(self, ctx: ScreenContext, lot: MtProdLot) -> dict:
        s = ctx.session
        wos = wo_s.wo_siblings(lot.plan_seq, session=s)
        canceled = _sy.code("3501", "취소", session=s)
        procs = []
        for w in wos:
            rs_ = list(s.scalars(select(PpResult).where(PpResult.wo_seq == w["wo_seq"], PpResult.status != canceled)))
            step = w["step_no"] if w["step_no"] is not None else (f"재{w['rework_step']}" if w.get("rework_step") is not None else "")
            procs.append({"wo_seq": w["wo_seq"], "step_text": str(step), "erp_wo_no": w["erp_wo_no"], "proc_name": w["proc_name"],
                          "work_kind_name": w["work_kind_name"], "status_name": w["status_name"], "result_cnt": len(rs_),
                          "labor_hr": sum((r.labor_hr or 0 for r in rs_), 0), "is_proc_done": any(r.is_proc_done for r in rs_)})
        inputs = []
        for w in wos:
            for r in mts.mt_lineage_input(w["wo_seq"], session=s):
                inputs.append({**r, "erp_wo_no": w["erp_wo_no"]})
        return {"head": None, "sheets": {"procs": {"rows": procs}, "inputs": {"rows": inputs}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("prod_lot_seq"):
            lot = s.get(MtProdLot, int(key["prod_lot_seq"]))
            if lot is None:
                raise NotFound("없는 생산 Lot입니다. 다시 조회하십시오.")
            need_read_plant(ctx, lot.plant_seq)
            return self._detail(ctx, lot)
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        sc = scope_of(ctx)
        q = select(MtProdLot).where(MtProdLot.plant_seq == plant)
        if cond.get("erp_plan_no"):
            q = q.where(MtProdLot.plan_seq.in_(select(WoPlan.plan_seq).where(WoPlan.erp_plan_no.like(like(cond["erp_plan_no"])))))
        if cond.get("prod_lot_no"):
            q = q.where(MtProdLot.lot_no.like(like(cond["prod_lot_no"])))
        if cond.get("item_name"):
            q = q.where(MtProdLot.item_seq.in_(select(MdItem.item_seq).where(MdItem.item_name.like(like(cond["item_name"])))))
        for col in ("pjt_no", "unit_no"):
            if cond.get(col):
                q = q.where(MtProdLot.plan_seq.in_(select(WoPlan.plan_seq).where(getattr(WoPlan, col).like(like(cond[col])))))
        if cond.get("status"):
            q = q.where(MtProdLot.status == cond["status"])
        total = int(s.scalar(select(func.count()).select_from(q.subquery())) or 0)
        vis = q.where(MtProdLot.plan_seq.in_(select(WoPlan.plan_seq).where(WoPlan.sec_grade.in_(sc.grades or ["-"]))))
        hidden = total - int(s.scalar(select(func.count()).select_from(vis.subquery())) or 0)
        lots = list(s.scalars(vis.order_by(MtProdLot.lot_no).limit(LIMIT)))
        rows = self._lot_rows(s, lots)
        tot = {"lot_no": f"합계 {len(rows)}건", "qty": sum((r["qty"] for r in rows), 0), "row_count": len(rows), "hidden_rows": hidden}
        return {"head": None, "sheets": {"lots": {"rows": rows, "total": tot}, "procs": {"rows": []}, "inputs": {"rows": []}}}

    # ------------------------------------------------------------ 버튼
    def _lots(self, ctx: ScreenContext, rows: list[dict]) -> list[MtProdLot]:
        out = []
        for seq in need_rows(rows, "prod_lot_seq", "생산 Lot"):
            lot = ctx.session.get(MtProdLot, seq)
            if lot is None:
                raise NotFound("없는 생산 Lot입니다. 다시 조회하십시오.")
            need_write_plant(ctx, lot.plant_seq)
            out.append(lot)
        return out

    def action_split(self, ctx, key, rows, params) -> dict:
        lots = self._lots(ctx, rows)
        if len(lots) != 1:
            raise Invalid("나눌 생산 Lot을 하나만 고르십시오.")
        out = run(adm.prod_lot_split, lots[0].prod_lot_seq, params.get("qty"), params.get("reason"), session=ctx.session)
        return {"message": f"{out['from_lot_no']}에서 {out['qty'].normalize():f}을(를) 떼어 {out['lot_no']}을(를) 만들었습니다."}

    def action_resend(self, ctx, key, rows, params) -> dict:
        lots = self._lots(ctx, rows)
        done = []
        for lot in lots:
            out = run(adm.prod_target_resend, lot.prod_lot_seq, session=ctx.session)
            done.append(out["result_no"])
        return {"message": f"{len(done)}건의 생산입고 대상 통지를 다시 쌓았습니다({', '.join(done)})."}

    # ------------------------------------------------------------ Jump
    def jump_to_results(self, ctx, rows):
        r = next((x for x in rows if x.get("erp_plan_no")), None)
        if r is None:
            raise Invalid("생산 Lot을 먼저 고르십시오.")
        return {"program_id": "03-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_plan_no": r["erp_plan_no"]}}
