"""05-11 부적합조회 (MES 05 5.19절 — B-3-5 nonconformance log).

- 조회 화면(시트 하나). 행을 두 번 누르면 05-10을 그 부적합으로 연다. [보고서](고른 행) = 05-12 출력 주소. 행은 등급으로 거르지 않는다(8.3절).
- `경과일` = 발행일부터 오늘까지, `동의 상태` = 지금 결정에 필요한 동의 구분별 마지막 응답(없으면 "필요 없음"), `ERP 송신 결과` = 마지막 통지 순번의 01 대기열 상태.
- ☐경과 `nc.aged_days` 이상 = `NC-AGED`와 같은 대상.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ...md.models import MdDefectCause, MdDefectType, MdProc
from ...wo.models import WoWorkorder
from .. import ncr_services as ns
from ..common import NcReject, nm, today
from ..models import NcNcr
from ._common import base_cond, filter_ncrs, read_plant, report_url

PID = "05-11"

COLS = [
    F("ncr_seq", "부적합", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True, width=110),
    F("issue_date", "발행일", "date", readonly=True, width=85),
    F("days", "경과일", "int", readonly=True, width=50),
    F("pjt_no", "프로젝트", readonly=True, width=110),
    F("unit_no", "호기", readonly=True, width=120),
    F("wo_no", "작업지시", readonly=True, width=100),
    F("proc_cd", "공정", readonly=True, width=50),
    F("target_text", "대상", readonly=True, width=170),
    F("qty", "대상수량", "qty", readonly=True, width=60),
    F("defect_type_nm", "불량유형", readonly=True, width=80),
    F("defect_cause_nm", "불량원인", readonly=True, width=80),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True, width=60),
    F("repair_rev", "보수 차수", "int", readonly=True, width=50),
    F("status", "상태", "code", major="6036", readonly=True, width=65),
    F("detail_step", "세부 진행", "code", major="5515", readonly=True, width=85),
    F("consent_text", "동의 상태", readonly=True, width=150),
    F("rework_wo_no", "재작업지시", readonly=True, width=100),
    F("retest_text", "재검사 판정", readonly=True, width=90),
    F("closed_date", "종결일", "date", readonly=True, width=85),
    F("send_state", "ERP 송신 결과", readonly=True, width=80),
]


def row_of(n: NcNcr, s) -> dict:
    from ...ifm.models import IfOutbox

    w = s.get(WoWorkorder, n.wo_seq)
    rw = s.get(WoWorkorder, n.rework_wo_seq) if n.rework_wo_seq else None
    p = s.get(MdProc, n.proc_seq)
    dt = s.get(MdDefectType, n.defect_type_seq)
    dc = s.get(MdDefectCause, n.defect_cause_seq) if n.defect_cause_seq else None
    need = ns.consents_needed(n, s)
    parts = []
    for k in need:
        rows = ns._consent_rows(n, k, s)
        parts.append(f"{k} {nm(rows[0].answer, s) if rows else '미회부'}")
    judges = [nm(t.retest_judge, s) for t in ns.targets_of(n, s) if t.retest_judge]
    ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-07", IfOutbox.if_key == n.ncr_no).order_by(IfOutbox.outbox_seq.desc())).first() \
        if n.ncr_no else None
    return {"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "days": (today() - n.issue_date).days if n.issue_date else None,
            "pjt_no": n.pjt_no, "unit_no": n.unit_no, "wo_no": w.erp_wo_no if w else None, "proc_cd": p.proc_cd if p else None,
            "target_text": n.target_text, "qty": n.qty, "defect_type_nm": dt.defect_type_name if dt else None,
            "defect_cause_nm": dc.defect_cause_name if dc else None, "disp_kind": n.disp_kind, "repair_rev": n.repair_rev, "status": n.status,
            "detail_step": n.detail_step, "consent_text": ", ".join(parts) if parts else ("필요 없음" if n.disp_kind else None),
            "rework_wo_no": rw.erp_wo_no if rw else None, "retest_text": ", ".join(judges) or None, "closed_date": n.closed_date,
            "send_state": f"{n.last_seq_no} {nm(ob.state, s)}" if ob is not None else None}


@screen(PID)
class NcrListScreen(Screen):
    module = "nc"
    name = "부적합조회"
    kind = "조회"
    buttons = ["query"]
    cond = base_cond() + [F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("plan_no", "생산계획"), F("item_no", "품목"),
                          F("disp_kind", "처리유형", "code", major="6035"), F("status", "상태", "code", major="6036"),
                          F("detail_step", "세부 진행", "code", major="5515"), F("open_only", "미결만", "check"), F("aged_only", "경과 nc.aged_days 이상", "check")]
    cond_more = [F("defect_type_seq", "불량유형", "help", help="defect_type"), F("defect_cause_seq", "불량원인", "help", help="defect_cause"),
                 F("stamp_no", "용접사(스탬프)"), F("ncr_no", "부적합번호"), F("wo_no", "작업지시")]
    sheets = [Sheet(id="rows", label="부적합", key=["ncr_seq"], columns=COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="to_ncr")]
    actions = [Action(id="report", label="보고서", need="read", scope="rows")]
    jumps = [Jump(id="to_ncr", label="부적합관리", target="05-10", **{"from": "rows"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        return {"head": None, "sheets": {"rows": {"rows": [row_of(n, s) for n in filter_ncrs(ctx, cond)]}}}

    def action_report(self, ctx, key, rows, params) -> dict:
        r = (rows or [{}])[0]
        n = ctx.session.get(NcNcr, int(r.get("ncr_seq") or 0))
        if n is None:
            raise NcReject("not_found", "부적합을 고르십시오.")
        read_plant(ctx, n.plant_seq)
        if not n.ncr_no:
            raise NcReject("bad_state", "발행 전(초안) 부적합은 보고서를 출력하지 않습니다.")
        return {"message": "부적합보고서를 엽니다.", "open_url": report_url(n.ncr_seq)}

    def jump_to_ncr(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "05-10", "key": {"ncr_seq": r.get("ncr_seq")}}
