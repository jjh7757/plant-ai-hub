"""05-03 공정이동표 (MES 05 5.11절, 6.3절 `qi_trv`·`qi_trv_sign`, 7.17절, 8.1~8.3절).

- 처리 화면. 머리 = 생산계획의 이동표(ITP와 1:1, 키 `itp_seq`), 시트 `steps` = 단계 × 활동(`trv_services.trv_grid`), 탭 [부적합] = 그 생산계획의 부적합.
  조회조건 `생산계획번호`★로 한 건을 연다(☐확인 전만이면 확인완료 이동표는 열지 않는다).
- 자동 칸은 기록에서 읽는다(7.17절). [서명](검사원·품질책임자 칸)·[대리 서명](공인검사원·발주처 칸)은 고른 행 하나에, 기록이 없는 칸만. 대리 서명의 서명본은
  첨부파일관리 탭(`attach_source` = `qi_trv_sign`)에 먼저 올린다(머리 `attach_group_seq`, 서명할 때 그 서명 행에 붙는다 — 정함).
- [이동표 확인]·[확인 취소]·[서명]·[대리 서명]은 `QI.TRV.CONFIRM`(품질책임자). [출력]은 `GET /api/v1/mes/qi/travelers/{itp_seq}/print`(출력 권한).
- 8.1절 화면 예외: FOREMAN R, PRODCTL R(현장에 출력해 둔다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...nc.models import NcNcr
from ...wo.models import WoPlan, WoWorkorder
from .. import trv_services as tv
from ..common import actor_of_screen
from ..itp_services import itp_of_plan
from ..models import QiItp
from ._common import plant_cond
from ._flow_common import cond_plant, need_grade, write_plant

PID = "05-03"

HEAD_FIELDS = [
    F("itp_seq", "ITP", "int", hidden=True),
    F("itp_no", "ITP번호", readonly=True),
    F("rev_no", "Rev", "int", readonly=True),
    F("erp_plan_no", "생산계획번호", readonly=True),
    F("item_no", "품번", readonly=True),
    F("item_name", "품명", readonly=True, width=2),
    F("unit_name", "호기품명", readonly=True, width=2),
    F("drawing_no", "도면번호", readonly=True),
    F("prod_lot_no", "생산 LotNo", readonly=True),
    F("pjt_name", "프로젝트명", readonly=True, width=2),
    F("cust_name", "매출처명", readonly=True),
    F("trv_status", "이동표 상태", readonly=True),
    F("confirmed_by_nm", "확인자", readonly=True),
    F("confirmed_at", "확인일", "datetime", readonly=True),
    F("attach_group_seq", "서명본", "int", hidden=True),
]
STEP_COLS = [
    F("act_seq", "활동", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("row_no", "순서", "int", readonly=True, width=45),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("proc_text", "공정", readonly=True, width=90),
    F("wc_text", "워크센터·작업반", readonly=True, width=110),
    F("start_at", "작업 시작", "datetime", readonly=True, width=130),
    F("proc_done_at", "공정완료", "datetime", readonly=True, width=130),
    F("act_text", "활동", readonly=True, width=160),
    F("pt_self_text", "자체", readonly=True, width=150),
    F("pt_ai_text", "공인검사원", readonly=True, width=150),
    F("pt_owner_text", "발주처", readonly=True, width=150),
    F("sign_worker_text", "작업자", readonly=True, width=120),
    F("sign_inspector_text", "검사원", readonly=True, width=120),
    F("sign_ai_text", "공인검사원 서명", readonly=True, width=150),
    F("sign_owner_text", "발주처 서명", readonly=True, width=150),
    F("sign_qa_text", "품질책임자", readonly=True, width=120),
]
NCR_COLS = [
    F("ncr_no", "부적합번호", readonly=True, width=120),
    F("target_text", "대상", readonly=True, width=200),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True, width=80),
    F("status", "상태", "code", major="6036", readonly=True, width=80),
    F("rework_wo_no", "재작업지시", readonly=True, width=110),
]


def _sign_text(c: dict | None) -> str | None:
    if not c:
        return None
    d = c.get("date")
    return f"{c.get('text') or ''} {d.isoformat() if hasattr(d, 'isoformat') else (d or '')}".strip()


def _pt_text(r: dict, col: str) -> str | None:
    parts = [r.get(f"{col}_kind"), r.get(f"{col}_status"), r.get(f"{col}_insp_no")]
    return " ".join(x for x in parts if x) or None


@screen(PID)
class TrvScreen(Screen):
    module = "qi"
    name = "공정이동표"
    kind = "처리"
    buttons = ["query"]
    cond = [
        plant_cond(),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("erp_plan_no", "생산계획번호", required=True),
        F("unconfirmed_only", "확인 전만", "check"),
    ]
    head = Head(key=["itp_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="steps", label="단계", blocks=["steps"]), Tab(id="ncrs", label="부적합", blocks=["ncrs"])]
    sheets = [
        Sheet(id="steps", label="단계", key=["act_seq", "wo_seq"], columns=STEP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="ncrs", label="부적합", key=["ncr_no"], columns=NCR_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_trv_sign", "sign_seq")
    actions = [
        Action(id="sign", label="서명", scope="rows", action_cd=tv.FUNC,
               params=[F("sign_col", "서명칸", "select", required=True, options=[{"value": "검사원", "label": "검사원"},
                                                                              {"value": "품질책임자", "label": "품질책임자"}]),
                       F("sign_date", "일자", "date", default="today")]),
        Action(id="proxy_sign", label="대리 서명", scope="rows", action_cd=tv.FUNC,
               params=[F("sign_col", "서명칸", "select", required=True, options=[{"value": "공인검사원", "label": "공인검사원"},
                                                                              {"value": "발주처", "label": "발주처"}]),
                       F("witness_seq", "입회자", "help", help="qi_witness", required=True), F("sign_date", "일자", "date", required=True)]),
        Action(id="confirm", label="이동표 확인", scope="doc", action_cd=tv.FUNC, ask="이동표를 확인하고 출력본을 만듭니다. 계속할까요?"),
        Action(id="unconfirm", label="확인 취소", scope="doc", action_cd=tv.FUNC, ask="이동표 확인을 취소하시겠습니까?"),
        Action(id="print", label="출력", scope="doc", need="read"),
    ]
    jumps = [Jump(id="to_itp", label="ITP관리", target="05-02", **{"from": "head"}),
             Jump(id="to_wo", label="작업지시진행조회", target="02-05", **{"from": "head"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        itp = None
        if key and key.get("itp_seq"):
            itp = s.get(QiItp, int(key["itp_seq"]))
            if itp is None:
                raise NotFound("ITP가 없습니다. 다시 조회하십시오.")
            cond_plant(ctx, {"plant_seq": itp.plant_seq})
            need_grade(ctx, itp.sec_grade, "이 ITP")
        else:
            plants = cond_plant(ctx, cond)
            no = (cond.get("erp_plan_no") or "").strip()
            if not no:
                from plant_common.errors import FieldError

                raise Invalid("생산계획번호를 넣으십시오.", [FieldError("cond", None, "erp_plan_no", "필수 항목입니다.")])
            plan = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == no, WoPlan.plant_seq.in_(plants))).first()
            itp = itp_of_plan(plan.plan_seq, s) if plan else None
            if itp is not None:
                need_grade(ctx, itp.sec_grade, "이 ITP")
        empty = {"head": None, "sheets": {"steps": {"rows": []}, "ncrs": {"rows": []}}}
        if itp is None:
            return empty
        g = tv.trv_grid(itp.itp_seq, session=s)
        if cond.get("unconfirmed_only") in (True, 1, "1", "true") and g["head"]["trv_status"] == "확인완료" and not (key and key.get("itp_seq")):
            return empty
        h = {f.name: g["head"].get(f.name) for f in HEAD_FIELDS}
        rows = []
        for r in g["rows"]:
            rows.append({"act_seq": r["act_seq"], "wo_seq": r["wo_seq"], "row_no": r["row_no"],
                         "erp_wo_no": (r["erp_wo_no"] or "") + (" (재작업)" if r["is_rework"] else "") or None,
                         "proc_text": " ".join(x for x in (r["proc_cd"], r["proc_name"]) if x) or None,
                         "wc_text": " / ".join(x for x in (r["wc_cd"], r["crew_cd"]) if x) or None, "start_at": r["start_at"],
                         "proc_done_at": r["proc_done_at"], "act_text": f"{r['act_no']} {r['act_name']}",
                         "pt_self_text": _pt_text(r, "pt_self"), "pt_ai_text": _pt_text(r, "pt_ai"), "pt_owner_text": _pt_text(r, "pt_owner"),
                         "sign_worker_text": _sign_text(r["sign_worker"]), "sign_inspector_text": _sign_text(r["sign_inspector"]),
                         "sign_ai_text": _sign_text(r["sign_ai"]), "sign_owner_text": _sign_text(r["sign_owner"]),
                         "sign_qa_text": _sign_text(r["sign_qa"])})
        wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == itp.plan_seq))}
        ncrs = [{"ncr_no": n.ncr_no, "target_text": n.target_text, "disp_kind": n.disp_kind, "status": n.status,
                 "rework_wo_no": wos.get(n.rework_wo_seq) if n.rework_wo_seq else None}
                for n in s.scalars(select(NcNcr).where(NcNcr.wo_seq.in_(list(wos) or [-1]), NcNcr.ncr_no.is_not(None)).order_by(NcNcr.ncr_no))]
        return {"head": h, "sheets": {"steps": {"rows": rows}, "ncrs": {"rows": ncrs}}}

    def _itp(self, ctx, key) -> QiItp:
        itp = ctx.session.get(QiItp, int((key or {}).get("itp_seq") or 0))
        if itp is None:
            raise NotFound("이동표를 먼저 조회하십시오.")
        write_plant(ctx, itp.plant_seq, "처리")
        need_grade(ctx, itp.sec_grade, "이 ITP")
        return itp

    def _row(self, rows) -> dict:
        if not rows or len(rows) != 1:
            raise Invalid("서명할 행을 하나 고르십시오.")
        return rows[0]

    def _open(self, itp: QiItp, msg: str) -> dict:
        return {"message": msg, "open": {"program_id": PID, "key": {"itp_seq": itp.itp_seq}}}

    def action_sign(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        r = self._row(rows)
        p = params or {}
        tv.trv_sign(itp.itp_seq, int(r["act_seq"]), int(r["wo_seq"]) if r.get("wo_seq") else None, p.get("sign_col"), actor=actor_of_screen(ctx),
                    sign_date=p.get("sign_date"), session=ctx.session)
        return self._open(itp, f"{p.get('sign_col')} 칸에 서명했습니다.")

    def action_proxy_sign(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        r = self._row(rows)
        p = params or {}
        tv.trv_sign(itp.itp_seq, int(r["act_seq"]), int(r["wo_seq"]) if r.get("wo_seq") else None, p.get("sign_col"), actor=actor_of_screen(ctx),
                    sign_date=p.get("sign_date"), witness_seq=p.get("witness_seq"), attach_group_seq=(key or {}).get("attach_group_seq"),
                    session=ctx.session)
        return self._open(itp, f"{p.get('sign_col')} 칸에 대리 서명했습니다.")

    def action_confirm(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        tv.trv_confirm(itp.itp_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return self._open(itp, "이동표를 확인했습니다(출력본을 첨부에 두었습니다).")

    def action_unconfirm(self, ctx, key, rows, params) -> dict:
        itp = self._itp(ctx, key)
        tv.trv_unconfirm(itp.itp_seq, actor=actor_of_screen(ctx), session=ctx.session)
        return self._open(itp, "이동표 확인을 취소했습니다.")

    def action_print(self, ctx, key, rows, params) -> dict:
        itp = ctx.session.get(QiItp, int((key or {}).get("itp_seq") or 0))
        if itp is None:
            raise NotFound("이동표를 먼저 조회하십시오.")
        need_grade(ctx, itp.sec_grade, "이 ITP")
        return {"message": f"공정 이동표 {itp.itp_no} Rev.{itp.rev_no}", "open_url": f"/api/v1/mes/qi/travelers/{itp.itp_seq}/print"}

    def jump_to_itp(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        itp = ctx.session.get(QiItp, int(h.get("itp_seq") or 0))
        if itp is None:
            raise Invalid("이동표를 먼저 조회하십시오.")
        return {"key": {"plan_seq": itp.plan_seq}}

    def jump_to_wo(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        itp = ctx.session.get(QiItp, int(h.get("itp_seq") or 0))
        if itp is None:
            raise Invalid("이동표를 먼저 조회하십시오.")
        plan = ctx.session.get(WoPlan, itp.plan_seq)
        return {"cond": {"plant_seq": itp.plant_seq, "erp_plan_no": plan.erp_plan_no if plan else None}}
