"""05-06 공정검사입력 (MES 05 5.14절, 7.5·7.6절, 6.5절 `qi_insp`·`qi_insp_item`·`qi_insp_gauge`, 8.2절).

- 처리 화면. 왼쪽 시트 `recs` = 조회한 검사 기록(검사형태 공정검사·서류검토, 입회확인 제외), 오른쪽 = 머리(키 `insp_seq`) + 탭 [검사항목]·[계측기]·[대상 기록]·첨부.
- 저장 = `insp_services.insp_save`(작성·정정중만 고침). 머리의 작업지시는 번호로, ITP 활동은 순서(`act_no`)로, 검사 요청은 요청번호로 넣는다(정함 — 코드도움 없이).
- [확정]·[정정 확정] = `insp_confirm`, [정정] = `insp_correct`(검사자 본인은 `qi.correct_days` 안, 그 밖은 `QI.CORRECT`), [취소] = `insp_cancel`(QI.CORRECT, 사유★),
  삭제 = `insp_delete`(작성만). 기능: 순회·검사원 `QI.INSPECT`, 자주 `QI.SELF`(처리가 본다).
- [성적서] → 05-17 출력 주소(`open_url`). [부적합 발행] → 05-10(부적합 에이전트의 관리 화면 창)을 이 검사의 맥락으로 연다. [입회 기록] → 05-05.
- [대상 기록] 탭: 서류검토 활동의 검토 대상(활동의 기준·절차서·합격 기준·기록 양식)과 이 작업지시의 ITP 포인트 진행을 보인다(정함 — 5.14절의 03·04 기록 링크는
  그 화면 번호를 글로 보인다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import FieldError, Invalid
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdInspItem, MdProc
from ...wo.models import WoWorkorder
from .. import insp_services as ins
from ..common import cd, nm, user_name, worker_name
from ..models import QiInsp, QiInspGauge, QiInspItem, QiItpAct, QiReq
from ._insp_common import (
    LIST_COLS, act_by_no, actor, base_cond, confirm_message, filter_insps, list_row, load_doc, report_url, req_by_no, wo_by_no,
)

PID = "05-06"
FORMS = ("공정검사", "서류검토")

HEAD = [
    F("insp_seq", "검사", "int", hidden=True),
    F("insp_no", "검사번호", readonly=True),
    F("insp_date", "검사일", "date", required=True, default="today"),
    F("wo_no", "작업지시", required=True, key_edit=True),
    F("proc_cd", "공정", readonly=True),
    F("act_no", "ITP 활동", "int"),
    F("act_name", "활동 이름", readonly=True),
    F("req_no", "검사 요청"),
    F("insp_form", "검사형태", "code", major="5512", required=True),
    F("mode", "검사방식", "code", major="5511", required=True),
    F("stage", "검사시점", "code", major="5510", required=True),
    F("insp_party", "검사주체", "code", major="6032", required=True),
    F("witness_kind", "입회구분", "code", major="6033", readonly=True),
    F("inspector_seq", "검사자", "help", help="worker", required=True),
    F("result_seq", "실적", "int"),
    F("report_no", "성적서번호"),
    F("repair_rev", "보수 차수", "int"),
    F("judge", "판정", "code", major="6034", readonly=True),
    F("status", "상태", "code", major="5509", readonly=True),
    F("sec_grade", "등급", "code", major="1511"),
    F("correct_cnt", "정정 횟수", "int", readonly=True),
    F("remark", "메모", "textarea", width=2),
    F("attach_group_seq", "첨부", "int", hidden=True),
]
ITEM_COLS = [
    F("insp_item_seq", "검사항목", "help", help="qi_insp_item", required=True, width=150),
    F("judge_kind", "판정방식", readonly=True, width=60),
    F("std_value", "기준값", readonly=True, width=70),
    F("lower_limit", "하한", "qty", readonly=True, width=60),
    F("upper_limit", "상한", "qty", readonly=True, width=60),
    F("unit_name", "단위", readonly=True, width=50),
    F("result_value", "측정값", width=80),
    F("item_judge", "항목판정", "code", major="6034", required=True, width=70),
    F("note", "메모", width=160),
]
GAUGE_COLS = [
    F("gauge_no", "계측기번호", required=True, width=110),
    F("use_role", "쓰임", width=90),
    F("valid_at_use", "gauge_valid 결과", "check", readonly=True, width=90),
    F("due_date_at_use", "차기 교정일", "date", readonly=True, width=90),
]
REF_COLS = [F("ref_kind", "구분", readonly=True, width=90), F("ref_text", "내용", readonly=True, width=420)]


def head_of(i: QiInsp, s) -> dict:
    w = s.get(WoWorkorder, i.wo_seq)
    p = s.get(MdProc, i.proc_seq)
    a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
    rq = s.get(QiReq, i.req_seq) if i.req_seq else None
    from ...md.models import MdWorker

    wk = s.get(MdWorker, i.inspector_seq) if i.inspector_seq else None
    return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_date": i.insp_date, "wo_no": w.erp_wo_no if w else None,
            "proc_cd": p.proc_cd if p else None, "act_no": a.sort_no if a else None, "act_name": a.act_name if a else None,
            "req_no": rq.req_no if rq else None, "insp_form": i.insp_form, "mode": i.mode, "stage": i.stage, "insp_party": i.insp_party,
            "witness_kind": i.witness_kind, "inspector_seq": i.inspector_seq, "inspector_no": wk.emp_no if wk else None,
            "inspector_nm": wk.worker_name if wk else None, "result_seq": i.result_seq, "report_no": i.report_no, "repair_rev": i.repair_rev,
            "judge": i.judge, "status": i.status, "sec_grade": i.sec_grade, "correct_cnt": i.correct_cnt, "remark": i.remark,
            "attach_group_seq": i.attach_group_seq, "confirmed_by_nm": user_name(i.confirmed_by, s)}


def item_rows(i: QiInsp, s) -> list[dict]:
    out = []
    for it in s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq).order_by(QiInspItem.sort_no)):
        m = s.get(MdInspItem, it.insp_item_seq)
        out.append({"insp_item_seq": it.insp_item_seq, "insp_item_cd": m.insp_item_cd if m else None, "insp_item_nm": m.insp_item_name if m else None,
                    "judge_kind": "수치" if m and m.judge_kind == "N" else "합부", "std_value": m.std_value if m else None,
                    "lower_limit": m.lower_limit if m else None, "upper_limit": m.upper_limit if m else None, "unit_name": m.unit_name if m else None,
                    "result_value": it.result_value, "item_judge": it.item_judge, "note": it.note, "sort_no": it.sort_no})
    return out


def gauge_rows(i: QiInsp, s) -> list[dict]:
    return [{"gauge_no": g.gauge_no, "use_role": g.use_role, "valid_at_use": g.valid_at_use, "due_date_at_use": g.due_date_at_use}
            for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq).order_by(QiInspGauge.gauge_seq))]


def merge_rows(cur: list[dict], rows: list[dict], key: str) -> list[dict]:
    """저장 요청의 시트는 바뀐 행만 온다(화면 정의 규격 2.0절). 지금 행에 합친다(`_state` D는 뺌)."""
    by = {str(r.get(key)): dict(r) for r in cur}
    for r in rows or []:
        k = str(r.get(key))
        if r.get("_state") == "D":
            by.pop(k, None)
        else:
            by[k] = {**by.get(k, {}), **r}
    return list(by.values())


@screen(PID)
class ProcInspScreen(Screen):
    module = "qi"
    name = "공정검사입력"
    kind = "처리"
    buttons = ["new", "query", "save", "delete_row", "delete"]
    cond = base_cond() + [
        F("proc_seq", "공정", "help", help="proc"), F("mode", "검사방식", "code", major="5511"), F("stage", "검사시점", "code", major="5510"),
        F("insp_party", "검사주체", "code", major="6032"), F("status", "상태", "code", major="5509"), F("judge", "판정", "code", major="6034"),
    ]
    layout = Layout(left=["recs"], left_width=420)
    head = Head(key=["insp_seq"], fields=HEAD)
    tabs = [Tab(id="t_items", label="검사항목", blocks=["items"]), Tab(id="t_gauges", label="계측기", blocks=["gauges"]),
            Tab(id="t_refs", label="대상 기록", blocks=["refs"])]
    sheets = [
        Sheet(id="recs", label="검사 기록", key=["insp_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="items", label="검사항목", key=["insp_item_seq"], columns=ITEM_COLS),
        Sheet(id="gauges", label="계측기", key=["gauge_no"], columns=GAUGE_COLS),
        Sheet(id="refs", label="대상 기록", key=["ref_kind"], columns=REF_COLS, editable=False, row_add=False, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_insp", "insp_seq")
    actions = [
        Action(id="confirm", label="확정", scope="doc", ask="검사 기록을 확정하시겠습니까?"),
        Action(id="correct", label="정정", scope="doc", params=[F("reason", "정정 사유")]),
        Action(id="correct_confirm", label="정정 확정", scope="doc", ask="정정한 기록을 확정하시겠습니까?"),
        Action(id="cancel", label="취소", scope="doc", action_cd="QI.CORRECT", params=[F("reason", "취소 사유", required=True)],
               ask="확정된 검사 기록을 취소하시겠습니까?"),
        Action(id="report", label="성적서", need="read", scope="doc"),
        Action(id="ncr", label="부적합 발행", scope="doc"),
        Action(id="witness", label="입회 기록", need="read", scope="doc"),
    ]
    jumps = [Jump(id="to_result", label="검사결과조회", target="05-09", **{"from": "head"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("insp_seq"):
            i = load_doc(ctx, key)
            return {"head": head_of(i, s), "sheets": {"items": {"rows": item_rows(i, s)}, "gauges": {"rows": gauge_rows(i, s)},
                                                    "refs": {"rows": self._refs(i, s)}}}
        rows = [list_row(i, s) for i in filter_insps(ctx, cond, forms=FORMS)]
        return {"head": None, "sheets": {"recs": {"rows": rows}}}

    def _refs(self, i: QiInsp, s) -> list[dict]:
        out = []
        a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
        if a is not None:
            for k, v in (("기준·절차서", a.std_ref), ("합격 기준", a.accept_text), ("기록 양식", a.record_form)):
                if v:
                    out.append({"ref_kind": k, "ref_text": v})
            if nm(a.act_kind, s) == "서류검토":
                out.append({"ref_kind": "대상 화면", "ref_text": "03-07 자재식별표 대조 · 03-10 피스 이기 · 04-01 WPS · 04-04 WPQ · 04-10 이음 일람표 · 04-14 PWHT 차지"})
        from ..point_services import insp_points_impl

        for p in insp_points_impl(i.wo_seq, s):
            if a is not None and p["act_seq"] != a.act_seq:
                continue
            for x in p["points"]:
                out.append({"ref_kind": f"포인트 {p['sort_no']}", "ref_text": f"{p['act_name']} {x.get('insp_party_name')} {x.get('point_kind_name')} "
                                                                             f"{x.get('status_name') or ''} {x.get('insp_no') or ''}".strip()})
        return out

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        h = head or {}
        cur = s.get(QiInsp, int(h["insp_seq"])) if h.get("insp_seq") else None
        if cur is not None:
            load_doc(ctx, {"insp_seq": cur.insp_seq}, write=True)
            w = s.get(WoWorkorder, cur.wo_seq)
        else:
            w = wo_by_no(ctx, h.get("wo_no"))
        data = {"wo_seq": w.wo_seq, "insp_date": h.get("insp_date"), "insp_form": h.get("insp_form"), "mode": h.get("mode"), "stage": h.get("stage"),
                "insp_party": h.get("insp_party"), "act_seq": act_by_no(ctx, w, h.get("act_no")), "inspector_seq": h.get("inspector_seq"),
                "report_no": h.get("report_no"), "repair_rev": h.get("repair_rev"), "remark": h.get("remark"), "sec_grade": h.get("sec_grade")}
        if h.get("req_no"):
            data["req_seq"] = req_by_no(ctx, h.get("req_no"), w.plant_seq)
        if h.get("result_seq") not in (None, ""):
            data["result_seq"] = h.get("result_seq")
        if h.get("attach_group_seq"):
            data["attach_group_seq"] = h["attach_group_seq"]
        if cur is not None:
            data["insp_seq"] = cur.insp_seq
        if "items" in sheets or cur is None:
            data["items"] = merge_rows(item_rows(cur, s) if cur else [], sheets.get("items", []), "insp_item_seq")
        if "gauges" in sheets:
            data["gauges"] = merge_rows(gauge_rows(cur, s) if cur else [], sheets.get("gauges", []), "gauge_no")
        out = ins.insp_save(data, actor=actor(ctx), session=s)
        msg = "저장했습니다." + (" " + " ".join(out["warnings"]) if out["warnings"] else "")
        return {"key": {"insp_seq": out["insp_seq"]}, "message": msg}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        i = load_doc(ctx, key, write=True)
        ins.insp_delete(i.insp_seq, actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no}을(를) 지웠습니다."}

    def _open(self, i: QiInsp) -> dict:
        return {"program_id": PID, "key": {"insp_seq": i.insp_seq}}

    def action_confirm(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, write=True)
        out = ins.insp_confirm(i.insp_seq, actor=actor(ctx), judge=(params or {}).get("judge"), session=ctx.session)
        return {"message": confirm_message(out), "open": self._open(i), "result": {"ncr_drafts": out["ncr_drafts"]}}

    def action_correct(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, write=True)
        ins.insp_correct(i.insp_seq, (params or {}).get("reason"), actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no} 정정을 시작했습니다. 고친 뒤 [정정 확정]을 누르십시오.", "open": self._open(i)}

    def action_correct_confirm(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, write=True)
        if nm(i.status, ctx.session) != "정정중":
            raise Invalid("정정중인 기록만 [정정 확정]합니다.", [FieldError("head", None, "status", "정정중이 아닙니다.")], code="bad_state")
        return self.action_confirm(ctx, key, rows, params)

    def action_cancel(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key, write=True)
        out = ins.insp_cancel(i.insp_seq, (params or {}).get("reason") or "", actor=actor(ctx), session=ctx.session)
        return {"message": f"{i.insp_no}을(를) 취소했습니다." + (" " + " ".join(out["warnings"]) if out["warnings"] else ""), "open": self._open(i)}

    def action_report(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key)
        return {"message": "성적서를 엽니다.", "open_url": report_url(i.insp_seq)}

    def action_ncr(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key)
        ctx_ = {"channel": "관리화면", "wo_seq": i.wo_seq, "result_seq": i.result_seq, "targets": [], "found_insp_seq": i.insp_seq, "src": "QI",
                "src_seq": i.insp_seq}
        return {"message": "부적합 발행 창을 엽니다.", "open": {"program_id": "05-10", "key": {"ncr_ctx": ctx_}}, "result": {"ncr_ctx": ctx_}}

    def action_witness(self, ctx, key, rows, params) -> dict:
        i = load_doc(ctx, key)
        return {"message": "입회기록을 엽니다.", "open": {"program_id": "05-05", "key": {}}, "result": {"link_insp_no": i.insp_no}}

    def jump_to_result(self, ctx, rows) -> dict:
        h = (rows or [{}])[0]
        return {"program_id": "05-09", "cond": {"insp_no": h.get("insp_no")}}
