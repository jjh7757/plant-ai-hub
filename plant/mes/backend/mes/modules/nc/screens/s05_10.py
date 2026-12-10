"""05-10 부적합관리 (MES 05 5.18절, 7.11~7.14절, 6.6절, 8.2절).

- 처리 화면. 왼쪽 시트 `ncrs` = 조회한 부적합, 오른쪽 = 머리(키 `ncr_seq`) + 탭 [대상]·[동의·승인]·[이력]·첨부.
- [신규](P05-07의 관리 화면 창) = 새 문서에 머리·[대상]을 넣고 [저장] → 초안(`ncr_create(…, "초안")`, 기능 `NC.DRAFT`). 05-06·05-07·03-07·04-14의
  [부적합 발행]이 맥락을 넘기려면 `open: {program_id: "05-10", key: {ncr_ctx: {…}}}`로 연다 — `query`가 그 맥락으로 새 문서(머리·대상)를 채워 준다(정함).
  조회조건 `found_insp_no`로 열면 그 검사가 발견한 부적합을 보인다(05-07 Jump).
- [저장](있는 문서) = `ncr_update`(초안·결정대기만), 삭제 = 초안만(`ncr_delete_draft`). [발행] `NC.ISSUE`, [처리유형 결정]·[종결]·[재개] `NC.DECIDE`,
  [공인검사원 회부]·[동의 기록]·[발주처 승인 기록]·[재검사 요청]·[폐기 확인] `NC.CONSENT.RECORD` — 처리가 본다.
- 쓰기(저장·삭제·처리 버튼)는 문서 공장이 쓰기 공장이고 등급이 열람 상한 이하여야 한다(`load_doc(..., write=True)`). 행은 등급으로 거르지 않는다(8.3절).
- 머리의 작업지시·발견 검사는 번호로 넣는다(정함 — 코드도움 없이). 대상 행은 구분(이름)·번호·차수·수량.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ...qi.common import user_name, worker_name
from ...md.screens._common import read_plants, write_plants
from ...qi.screens._flow_common import need_grade, read_plant
from ...wo.models import WoWorkorder
from .. import ncr_services as ns
from ..common import DISP_KINDS, NcReject, nm
from ..models import NcConsent, NcNcr, NcNcrHist
from ..services import ncr_get
from ._common import LIST_COLS, actor, base_cond, filter_ncrs, list_row, load_doc, report_url, wo_by_no

PID = "05-10"

HEAD = [
    F("ncr_seq", "부적합", "int", hidden=True),
    F("ncr_no", "부적합번호", readonly=True),
    F("issue_date", "발행일", "date", readonly=True),
    F("issued_by_nm", "발행자", readonly=True),
    F("status", "상태", "code", major="6036", readonly=True),
    F("detail_step", "세부 진행", "code", major="5515", readonly=True),
    F("wo_no", "결함을 만든 작업지시", required=True),
    F("found_wo_no", "발견한 작업지시"),
    F("found_insp_no", "발견 검사번호"),
    F("found_via", "발견경로", "code", major="5517", required=True),
    F("content", "부적합 내용", "textarea", required=True, width=2),
    F("defect_type_seq", "불량유형", "help", help="defect_type", required=True),
    F("defect_cause_seq", "불량원인", "help", help="defect_cause"),
    F("proposed_disp", "제안 처리유형", "code", major="6035"),
    F("disp_kind", "처리유형", "code", major="6035", readonly=True),
    F("repair_rev", "보수 차수", "int", readonly=True),
    F("disp_basis", "처리 근거", "textarea", readonly=True, width=2),
    F("rework_wo_no", "재작업지시번호", readonly=True),
    F("lot_no", "대상 LotNo"),
    F("qty", "대상수량", "qty"),
    F("scrap_note", "폐기 확인", readonly=True),
    F("closed_date", "종결일", "date", readonly=True),
    F("close_kind", "종결구분", "code", major="5520", readonly=True),
    F("closed_by_nm", "종결자", readonly=True),
    F("pjt_no", "프로젝트", readonly=True),
    F("unit_no", "호기", readonly=True),
    F("wbs_key", "WBS", readonly=True),
    F("sec_grade", "등급", "code", major="1511", readonly=True),
    F("attach_group_seq", "첨부", "int", hidden=True),
]
TARGET_COLS = [
    F("serl", "순번", "int", readonly=True, width=40),
    F("target_kind", "구분", "select", required=True, width=80, options=[{"value": k, "label": k} for k in ns.TARGET_KINDS]),
    F("target_no", "번호", required=True, width=140),
    F("defect_rev", "차수", "int", width=45),
    F("qty", "수량", "qty", width=60),
    F("joint_status_name", "이음 상태", readonly=True, width=70),
    F("repair_status_name", "보수 상태", readonly=True, width=70),
    F("rework_wo_no", "재작업지시", readonly=True, width=110),
    F("retest_insp_no", "재검사 검사번호", readonly=True, width=110),
    F("retest_judge_name", "재검사 판정", readonly=True, width=70),
]
CONSENT_COLS = [
    F("consent_seq", "동의", "int", hidden=True),
    F("kind", "구분", "code", major="5518", readonly=True, width=100),
    F("witness_name", "상대", readonly=True, width=90),
    F("asked_at", "회부 일시", "datetime", readonly=True, width=130),
    F("ask_method", "회부 방법", "code", major="5507", readonly=True, width=60),
    F("answer", "응답", "code", major="5519", readonly=True, width=70),
    F("answered_at", "응답 일시", "datetime", readonly=True, width=130),
    F("conditions", "조건", readonly=True, width=180),
    F("attach_group_seq", "서명본", "int", readonly=True, width=60),
    F("proxy_by_nm", "대리 기록자", readonly=True, width=80),
]
HIST_COLS = [
    F("at", "일시", "datetime", readonly=True, width=130),
    F("event", "사건", "code", major="5521", readonly=True, width=90),
    F("to_status", "상태", "code", major="6036", readonly=True, width=65),
    F("to_step", "세부 진행", "code", major="5515", readonly=True, width=85),
    F("reason", "사유·내용", readonly=True, width=220),
    F("ref_text", "참조", readonly=True, width=110),
    F("seq_no", "통지 순번", "int", readonly=True, width=60),
    F("send_state", "송신 결과", readonly=True, width=70),
    F("by_nm", "처리자", readonly=True, width=80),
    F("src", "경로", readonly=True, width=60),
]
DISP_OPTIONS = [{"value": k, "label": k} for k in DISP_KINDS]


def head_of(n: NcNcr, s) -> dict:
    g = ncr_get(n.ncr_seq, session=s)
    out = {k: g.get(k) for k in ("ncr_seq", "ncr_no", "issue_date", "status", "detail_step", "wo_no", "found_wo_no", "found_insp_no", "found_via",
                                 "content", "defect_type_seq", "defect_cause_seq", "proposed_disp", "disp_kind", "repair_rev", "disp_basis", "rework_wo_no",
                                 "lot_no", "qty", "scrap_note", "closed_date", "close_kind", "pjt_no", "unit_no", "wbs_key", "sec_grade", "attach_group_seq")}
    out.update(issued_by_nm=worker_name(n.issued_by, s), closed_by_nm=worker_name(n.closed_by, s), defect_type_cd=g["defect_type_cd"],
               defect_type_nm=g["defect_type_name"], defect_cause_cd=g["defect_cause_cd"], defect_cause_nm=g["defect_cause_name"],
               updated_at=n.updated_at)
    return out


def target_rows(n: NcNcr, s) -> list[dict]:
    from ...wd.models import WdJoint

    g = ncr_get(n.ncr_seq, session=s)
    rows = []
    for t in g["targets"]:
        j = s.get(WdJoint, t["joint_seq"]) if t["joint_seq"] else None
        rw = s.get(WoWorkorder, t["rework_wo_seq"]) if t["rework_wo_seq"] else None
        rows.append({"serl": t["serl"], "target_kind": t["target_kind_name"], "target_no": t["target_no"], "defect_rev": t["defect_rev"], "qty": t["qty"],
                     "joint_status_name": nm(j.status, s) if j else None, "repair_status_name": t["repair_status_name"],
                     "rework_wo_no": rw.erp_wo_no if rw else None, "retest_insp_no": t["retest_insp_no"], "retest_judge_name": t["retest_judge_name"]})
    return rows


def consent_rows(n: NcNcr, s) -> list[dict]:
    from ...qi.models import QiWitness

    out = []
    for c in s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq).order_by(NcConsent.consent_seq)):
        w = s.get(QiWitness, c.witness_seq)
        out.append({"consent_seq": c.consent_seq, "kind": c.kind, "witness_name": w.witness_name if w else None, "asked_at": c.asked_at,
                    "ask_method": c.ask_method, "answer": c.answer, "answered_at": c.answered_at, "conditions": c.conditions,
                    "attach_group_seq": c.attach_group_seq, "proxy_by_nm": worker_name(c.proxy_by, s)})
    return out


def hist_rows(n: NcNcr, s) -> list[dict]:
    from ...ifm.models import IfOutbox

    sent = {}
    if n.ncr_no:
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-07", IfOutbox.if_key == n.ncr_no)):
            sent[o.seq_no] = nm(o.state, s)
    return [{"at": h.at, "event": h.event, "to_status": h.to_status, "to_step": h.to_step, "reason": h.reason, "ref_text": h.ref_text, "seq_no": h.seq_no,
             "send_state": sent.get(h.seq_no) if h.seq_no else None, "by_nm": user_name(h.by_user, s) or worker_name(h.by_worker, s), "src": h.src}
            for h in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq))]


def _ctx_init(ctx: ScreenContext, c: dict) -> dict:
    """다른 화면이 넘긴 `ncr_ctx`로 새 문서를 채운다(저장 전, 키 없음)."""
    from ...qi.models import QiInsp

    s = ctx.session
    w = s.get(WoWorkorder, int(c["wo_seq"])) if c.get("wo_seq") else None
    if w is not None:
        read_plant(ctx, w.plant_seq)
        need_grade(ctx, w.sec_grade, "이 작업지시")
    fi = s.get(QiInsp, int(c["found_insp_seq"])) if c.get("found_insp_seq") else None
    if fi is not None:  # 클라이언트가 넘긴 값 — 읽기 공장·등급을 본다(8.3절)
        read_plant(ctx, fi.plant_seq)
        need_grade(ctx, fi.sec_grade, "이 검사")
    try:
        rows, wos = ns._resolve_targets(c.get("targets") or [], fi.wo_seq if fi else (w.wo_seq if w else None), s, set(read_plants(ctx)))
    except NcReject as e:
        if e.code == "forbidden":
            raise
        rows, wos = [], set()
    dw = s.get(WoWorkorder, next(iter(wos))) if len(wos) == 1 else None
    for x in (dw, s.get(WoWorkorder, fi.wo_seq) if fi else None):
        if x is not None:
            read_plant(ctx, x.plant_seq)
    head = {"ncr_seq": None, "wo_no": dw.erp_wo_no if dw else (w.erp_wo_no if w else None), "found_wo_no": (s.get(WoWorkorder, fi.wo_seq).erp_wo_no if fi else
                                                                                                         (w.erp_wo_no if w else None)),
            "found_insp_no": fi.insp_no if fi else None, "found_via": ns.cd("5517", "검사" if fi else ("자재대조" if c.get("src") == "MT_TAG" else "공정중"), s),
            "content": "", "qty": str(sum((r["qty"] for r in rows), Decimal("0")) or 1)}
    return {"head": head, "sheets": {"targets": {"rows": [{"_state": "A", "serl": i, "target_kind": r["target_kind"], "target_no": r["target_no"],
                                                          "defect_rev": r["defect_rev"], "qty": r["qty"]} for i, r in enumerate(rows, start=1)]},
                                     "consents": {"rows": []}, "hist": {"rows": []}}}


def _targets_from_sheet(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows or []:
        if r.get("_state") == "D" or not (r.get("target_no") or "").strip():
            continue
        out.append({"target_kind": r.get("target_kind"), "target_no": str(r["target_no"]).strip(), "defect_rev": r.get("defect_rev"), "qty": r.get("qty") or 1})
    return out


@screen(PID)
class NcrScreen(Screen):
    module = "nc"
    name = "부적합관리"
    kind = "처리"
    buttons = ["new", "query", "save", "delete_row", "delete"]
    cond = base_cond() + [F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("wo_no", "작업지시"), F("status", "상태", "code", major="6036"),
                          F("detail_step", "세부 진행", "code", major="5515"), F("disp_kind", "처리유형", "code", major="6035"),
                          F("open_only", "미결만", "check"), F("my_decide", "내 결정 대기", "check")]
    cond_more = [F("ncr_no", "부적합번호"), F("found_insp_no", "발견 검사번호")]
    layout = Layout(left=["ncrs"], left_width=380)
    head = Head(key=["ncr_seq"], fields=HEAD)
    tabs = [Tab(id="t_targets", label="대상", blocks=["targets"]), Tab(id="t_consents", label="동의·승인", blocks=["consents"]),
            Tab(id="t_hist", label="이력", blocks=["hist"])]
    sheets = [
        Sheet(id="ncrs", label="부적합", key=["ncr_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="targets", label="대상", key=["serl"], columns=TARGET_COLS),
        Sheet(id="consents", label="동의·승인", key=["consent_seq"], columns=CONSENT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="hist", label="이력", key=["at"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("nc_ncr", "ncr_seq")
    actions = [
        Action(id="issue", label="발행", scope="doc", action_cd="NC.ISSUE", ask="초안을 발행하시겠습니까(부적합번호를 채번하고 ERP로 보냅니다)?"),
        Action(id="decide", label="처리유형 결정", scope="doc", action_cd="NC.DECIDE",
               params=[F("disp_kind", "처리유형", "select", required=True, options=DISP_OPTIONS), F("repair_rev", "보수 차수", "int"),
                       F("defect_cause_seq", "불량원인", "help", help="defect_cause"), F("disp_basis", "처리 근거", "textarea"),
                       F("lot_no", "대상 LotNo"), F("qty", "대상수량", "qty")]),
        Action(id="refer", label="공인검사원 회부", scope="doc", action_cd="NC.CONSENT.RECORD",
               params=[F("witness_seq", "상대(외부입회자)", "help", help="qi_witness", required=True), F("asked_at", "회부 일시", "datetime"),
                       F("ask_method", "회부 방법", "code", major="5507", required=True), F("note", "회부 내용")]),
        Action(id="consent", label="동의 기록", scope="doc", action_cd="NC.CONSENT.RECORD",
               params=[F("answer", "응답", "select", required=True, options=[{"value": x, "label": x} for x in ("동의", "조건부동의", "거부")]),
                       F("answered_at", "응답 일시", "datetime"), F("conditions", "조건"), F("witness_seq", "상대(회부 기록이 없을 때)", "help", help="qi_witness"),
                       F("attach_group_seq", "서명본 묶음", "int")]),
        Action(id="owner", label="발주처 승인 기록", scope="doc", action_cd="NC.CONSENT.RECORD",
               params=[F("answer", "응답", "select", required=True, options=[{"value": x, "label": x} for x in ("동의", "조건부동의", "거부")]),
                       F("answered_at", "응답 일시", "datetime"), F("conditions", "조건"), F("witness_seq", "상대(발주처 입회자)", "help", help="qi_witness"),
                       F("attach_group_seq", "서명본 묶음", "int")]),
        Action(id="retest", label="재검사 요청", scope="doc", action_cd="NC.CONSENT.RECORD", ask="재검사를 요청하시겠습니까?"),
        Action(id="scrap", label="폐기 확인", scope="doc", action_cd="NC.CONSENT.RECORD", params=[F("scrap_note", "폐기 확인(ERP 기타출고번호)", required=True)]),
        Action(id="close", label="종결", scope="doc", action_cd="NC.DECIDE",
               params=[F("close_kind", "종결구분", "code", major="5520", required=True), F("reason", "사유(부적합아님은 필수)")]),
        Action(id="reopen", label="재개", scope="doc", action_cd="NC.DECIDE", params=[F("reason", "재개 사유", required=True)]),
        Action(id="report", label="보고서", need="read", scope="doc"),
    ]
    jumps = [Jump(id="to_list", label="부적합조회", target="05-11", **{"from": "head"}),
             Jump(id="to_joints", label="이음현황조회", target="04-11", **{"from": "targets"}),
             Jump(id="to_repairs", label="보수현황", target="04-13", **{"from": "head"}),
             Jump(id="to_wo", label="작업지시조회", target="02-04", **{"from": "head"}),
             Jump(id="to_back", label="역추적", target="06-02", **{"from": "targets"}),
             Jump(id="to_fwd", label="정추적", target="06-01", **{"from": "targets"})]

    # ---------------------------------------------------------------- 조회·저장·삭제

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and isinstance(key.get("ncr_ctx"), dict):
            return _ctx_init(ctx, key["ncr_ctx"])
        if key and key.get("ncr_seq"):
            n = load_doc(ctx, key)
            return {"head": head_of(n, s), "sheets": {"targets": {"rows": target_rows(n, s)}, "consents": {"rows": consent_rows(n, s)},
                                                      "hist": {"rows": hist_rows(n, s)}}}
        return {"head": None, "sheets": {"ncrs": {"rows": [list_row(n, s) for n in filter_ncrs(ctx, cond)]}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        data = {k: h.get(k) for k in ("content", "defect_type_seq", "defect_cause_seq", "found_via", "proposed_disp", "lot_no", "qty") if k in h}
        if h.get("attach_group_seq"):
            data["attach_group_seq"] = h["attach_group_seq"]
        if h.get("ncr_seq"):
            n = load_doc(ctx, {"ncr_seq": h["ncr_seq"]}, write=True)
            if "targets" in sheets:
                from ...qi.screens.s05_06 import merge_rows

                cur = [{**r, "target_kind": r["target_kind"]} for r in target_rows(n, s)]
                data["targets"] = _targets_from_sheet(merge_rows(cur, sheets.get("targets") or [], "serl"))
            w = s.get(WoWorkorder, n.wo_seq)
            if h.get("wo_no") and (w is None or h["wo_no"] != w.erp_wo_no):
                data["wo_seq"] = wo_by_no(ctx, h["wo_no"], "wo_no").wo_seq
            r = ns.ncr_update(n.ncr_seq, data, actor(ctx), session=s)
            return {"key": {"ncr_seq": r["ncr_seq"]}, "message": "저장했습니다." if r["changes"] else "바뀐 것이 없습니다."}
        fw = wo_by_no(ctx, h.get("found_wo_no") or h.get("wo_no"), "found_wo_no")
        from ...qi.models import QiInsp

        fi = s.scalars(select(QiInsp).where(QiInsp.insp_no == str(h["found_insp_no"]).strip())).first() if h.get("found_insp_no") else None
        if h.get("found_insp_no") and (fi is None or fi.plant_seq != (fw.plant_seq if fw else None)):
            raise NcReject("bad_value", "발견 검사번호가 없거나 다른 공장의 것입니다.", {"field": "found_insp_no"})
        dw = wo_by_no(ctx, h.get("wo_no"), "wo_no")
        if dw is not None:
            data["wo_seq"] = dw.wo_seq
        a = actor(ctx)
        c = {"channel": "관리화면", "wo_seq": fw.wo_seq if fw else None, "result_seq": None, "worker_seq": a.worker_seq, "term_seq": None,
             "user_seq": a.user_seq, "targets": _targets_from_sheet(sheets.get("targets") or []), "found_insp_seq": fi.insp_seq if fi else None,
             "src": "MANUAL", "actor": a, "plant_scope": write_plants(ctx)}  # 작업지시 칸을 비워 대상에서 공장이 정해져도 쓰기 공장을 본다
        r = ns.ncr_create(c, data, "초안", session=s)
        return {"key": {"ncr_seq": r["ncr_seq"]}, "message": "부적합 초안을 저장했습니다. [발행]으로 번호를 받습니다." if not r.get("existing")
                else "같은 검사·대상의 부적합이 이미 있어 그것을 엽니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        n = load_doc(ctx, key, write=True)
        ns.ncr_delete_draft(n.ncr_seq, actor(ctx), session=ctx.session)
        return {"message": "초안을 지웠습니다."}

    # ---------------------------------------------------------------- 처리 버튼

    def _open(self, n: NcNcr) -> dict:
        return {"program_id": PID, "key": {"ncr_seq": n.ncr_seq}}

    def _doc(self, ctx, key) -> NcNcr:
        return load_doc(ctx, key, write=True)

    def action_issue(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        r = ns.ncr_issue(n.ncr_seq, actor(ctx), session=ctx.session)
        return {"message": f"{r['ncr_no']}을(를) 발행했습니다.", "open": self._open(n)}

    def action_decide(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        r = ns.ncr_decide(n.ncr_seq, dict(params or {}), actor(ctx), session=ctx.session)
        need = r.get("consents_needed") or []
        return {"message": f"처리유형을 결정했습니다({r['status_name']} / {r['detail_step_name']})." + (f" 필요한 동의: {', '.join(need)}" if need else ""),
                "open": self._open(n)}

    def action_refer(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        ns.ncr_refer(n.ncr_seq, {**(params or {}), "kind": ns.KIND_AI if ns.step_of(n, ctx.session) == "동의대기" else (params or {}).get("kind")},
                     actor(ctx), session=ctx.session)
        return {"message": "회부를 기록했습니다.", "open": self._open(n)}

    def _consent(self, ctx, key, params, owner: bool) -> dict:
        s = ctx.session
        n = self._doc(ctx, key)
        p = dict(params or {})
        if owner:
            need = [k for k in ns.consents_needed(n, s) if k != ns.KIND_AI]
            p["kind"] = need[0] if need else ns.KIND_OWNER_SPECIAL
        else:
            p["kind"] = ns.KIND_AI
        if not p.get("attach_group_seq"):
            from ...qi.common import pending_group

            p["attach_group_seq"] = pending_group(s, "nc_consent", actor(ctx).user_seq) or pending_group(s, "nc_ncr", actor(ctx).user_seq)
        r = ns.ncr_consent(n.ncr_seq, p, actor(ctx), session=s)
        return {"message": f"{p['kind']} 응답을 기록했습니다({r['status_name']} / {r['detail_step_name']}).", "open": self._open(n)}

    def action_consent(self, ctx, key, rows, params) -> dict:
        return self._consent(ctx, key, params, owner=False)

    def action_owner(self, ctx, key, rows, params) -> dict:
        return self._consent(ctx, key, params, owner=True)

    def action_retest(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        r = ns.ncr_retest_request(n.ncr_seq, actor(ctx), session=ctx.session)
        return {"message": f"재검사대기로 바꿨습니다. 검사 요청 {r['req_no'] or '없음'}" + (" " + " ".join(r["warnings"]) if r["warnings"] else ""),
                "open": self._open(n)}

    def action_scrap(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        ns.ncr_scrap_confirm(n.ncr_seq, (params or {}).get("scrap_note"), actor(ctx), session=ctx.session)
        return {"message": "폐기 확인을 기록했습니다. [종결]하십시오.", "open": self._open(n)}

    def action_close(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        p = params or {}
        r = ns.ncr_close(n.ncr_seq, p.get("close_kind"), p.get("reason"), actor(ctx), session=ctx.session)
        return {"message": f"{r['ncr_no'] or '초안'}을(를) 종결했습니다.", "open": self._open(n)}

    def action_reopen(self, ctx, key, rows, params) -> dict:
        n = self._doc(ctx, key)
        r = ns.ncr_reopen(n.ncr_seq, (params or {}).get("reason"), actor(ctx), session=ctx.session)
        return {"message": f"{r['ncr_no']}을(를) 재개했습니다." + (" " + " ".join(r["warnings"]) if r["warnings"] else ""), "open": self._open(n)}

    def action_report(self, ctx, key, rows, params) -> dict:
        n = load_doc(ctx, key)
        if not n.ncr_no:
            raise NcReject("bad_state", "발행 전(초안) 부적합은 보고서를 출력하지 않습니다.")
        return {"message": "부적합보고서를 엽니다.", "open_url": report_url(n.ncr_seq)}

    # ---------------------------------------------------------------- Jump

    def jump_to_list(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"program_id": "05-11", "cond": {"ncr_no": h.get("ncr_no")}}

    def jump_to_joints(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "04-11", "cond": {"joint_no": r.get("target_no") if r.get("target_kind") == "이음" else None}}

    def jump_to_repairs(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"program_id": "04-13", "cond": {"ncr_no": h.get("ncr_no")}}

    def jump_to_wo(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"program_id": "02-04", "cond": {"wo_no": h.get("wo_no")}}

    def jump_to_back(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "06-02", "cond": {"start_kind": r.get("target_kind"), "start_no": r.get("target_no")}}

    def jump_to_fwd(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "06-01", "cond": {"start_kind": r.get("target_kind"), "start_no": r.get("target_no")}}
