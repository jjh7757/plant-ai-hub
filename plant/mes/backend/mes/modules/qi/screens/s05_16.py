"""05-16 검사원자격등록 (MES 05 5.24절, 6.5절 `qi_inspector_cert`, 7.8절, 8.1~8.3절).

- 처리 화면. 왼쪽 시트 `workers` = 자격이 있는 작업자 목록, 오른쪽 = 머리(작업자) + 시트 `cert`(자격: 사람 × 방법 × 레벨) + 첨부파일관리(증빙).
- 증빙 첨부 묶음은 사람마다 하나를 그 사람의 자격 행이 함께 쓴다(`cert_services` 머리말). 방법·레벨은 저장한 뒤 바꾸지 못한다(새 레벨은 새 행).
- 규칙: 같은 사람·방법에 유효 기간이 겹치는 행은 레벨이 다를 때만, 상태는 서버가 판정(정지는 [정지]·[정지 해제]만). 기능 `QI.CERT.EDIT`(품질책임자).
- 시력 검사일은 개인 정보라 이 화면에서만 보인다(8.3절). 5.24절의 시트 `비고`는 6.5절 테이블에 칸이 없어 만들지 않았다(12절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...md.models import MdCust, MdWorker
from ...sy.services import code
from .. import cert_services as cs
from ..models import QiInspectorCert
from ._common import need_read_plant, need_write_plant, plant_cond, plant_value, require_func, truth

PID = "05-16"
FUNC = "QI.CERT.EDIT"

HEAD_FIELDS = [
    F("attach_group_seq", "증빙", "int", hidden=True),
    F("worker_seq", "작업자", "help", help="worker", required=True, key_edit=True),
    F("worker_no", "사번", readonly=True),
    F("worker_nm", "성명", readonly=True),
    F("cust_nm", "소속업체", readonly=True),
]
WORKER_COLS = [
    F("worker_seq", "작업자", "int", hidden=True),
    F("worker_no", "사번", readonly=True, width=90),
    F("worker_nm", "성명", readonly=True, width=90),
    F("cust_nm", "소속업체", readonly=True, width=120),
    F("cert_count", "자격 수", "int", readonly=True, width=60),
    F("worst_state", "상태", readonly=True, width=70),
]
CERT_COLS = [
    F("cert_seq", "자격", "int", hidden=True),
    F("insp_item_seq", "방법", "help", help="qi_insp_item", required=True, key_edit=True, width=130),
    F("level", "레벨", "code", major="5523", required=True, key_edit=True, width=90),
    F("cert_no", "인증번호", required=True, width=110),
    F("cert_basis", "인증 근거", width=140),
    F("issuer", "발급기관", width=110),
    F("valid_from", "유효 시작", "date", required=True, width=95),
    F("valid_to", "유효 끝", "date", required=True, width=95),
    F("eye_exam_date", "근거리 시력 검사일", "date", required=True, width=110),
    F("eye_next_date", "다음 시력 검사일", "date", width=110),
    F("state", "자격 상태", "code", major="5524", readonly=True, width=80),
    F("stop_reason", "정지 사유", readonly=True, width=140),
]
STATE_ORDER = ("정지", "만료", "만료임박", "유효")  # 가장 나쁜 상태를 목록에 보인다


@screen(PID)
class CertScreen(Screen):
    module = "qi"
    name = "검사원자격등록"
    kind = "처리"
    buttons = ["new", "query", "save"]
    cond = [
        plant_cond(required=True),
        F("worker_seq", "작업자", "help", help="worker"),
        F("org_kind", "소속", "select", options=[{"value": "own", "label": "자사"}, {"value": "partner", "label": "협력사"}]),
        F("insp_item_seq", "방법", "help", help="qi_insp_item"),
        F("level", "레벨", "code", major="5523"),
        F("state", "자격 상태", "code", major="5524"),
        F("soon", "만료임박", "check"),
    ]
    layout = Layout(left=["workers"], left_width=380)
    head = Head(key=["worker_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="cert", label="자격", blocks=["cert"])]
    sheets = [
        Sheet(id="workers", label="검사원", key=["worker_seq"], columns=WORKER_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="cert", label="자격", key=["cert_seq"], columns=CERT_COLS, row_delete=False),
    ]
    attach = True
    attach_source = ("qi_inspector_cert", "cert_seq")
    actions = [
        Action(id="stop", label="정지", scope="rows", action_cd=FUNC, params=[F("reason", "정지 사유", required=True)]),
        Action(id="resume", label="정지 해제", scope="rows", action_cd=FUNC),
    ]
    jumps = [Jump(id="to_worker", label="작업자등록", target="01-05", **{"from": "head"})]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("worker_seq"):
            w = s.get(MdWorker, int(key["worker_seq"]))
            if w is None:
                raise NotFound("작업자가 없습니다. 다시 조회하십시오.")
            if w.plant_seq is not None:
                need_read_plant(ctx, w.plant_seq)
            return {"head": self._head(s, w), "sheets": {"cert": {"rows": self._certs(s, w.worker_seq)}}}
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        cq = select(QiInspectorCert)
        if cond.get("insp_item_seq"):
            cq = cq.where(QiInspectorCert.insp_item_seq == cond["insp_item_seq"])
        if cond.get("level"):
            cq = cq.where(QiInspectorCert.level == cond["level"])
        if cond.get("state"):
            cq = cq.where(QiInspectorCert.state == cond["state"])
        if truth(cond.get("soon")):
            cq = cq.where(QiInspectorCert.state == code("5524", "만료임박", session=s))
        by: dict[int, list[QiInspectorCert]] = {}
        for c in s.scalars(cq):
            by.setdefault(c.worker_seq, []).append(c)
        wq = select(MdWorker).where(MdWorker.plant_seq == plant, MdWorker.worker_seq.in_(list(by) or [-1])).order_by(MdWorker.emp_no)
        if cond.get("worker_seq"):
            wq = wq.where(MdWorker.worker_seq == cond["worker_seq"])
        if cond.get("org_kind") == "own":
            wq = wq.where(MdWorker.cust_seq.is_(None))
        elif cond.get("org_kind") == "partner":
            wq = wq.where(MdWorker.cust_seq.is_not(None))
        custs = {c.cust_seq: c.cust_name for c in s.scalars(select(MdCust))}
        rows = []
        for w in s.scalars(wq):
            names = {code_name(c.state, session=s) for c in by[w.worker_seq]}
            rows.append({"worker_seq": w.worker_seq, "worker_no": w.emp_no, "worker_nm": w.worker_name, "cust_nm": custs.get(w.cust_seq),
                         "cert_count": len(by[w.worker_seq]), "worst_state": next((n for n in STATE_ORDER if n in names), None)})
        return {"head": None, "sheets": {"workers": {"rows": rows}}}

    def _head(self, s, w: MdWorker) -> dict:
        cust = s.get(MdCust, w.cust_seq) if w.cust_seq else None
        return {"attach_group_seq": cs.worker_cert_group(w.worker_seq, session=s), "worker_seq": w.worker_seq, "worker_no": w.emp_no,
                "worker_nm": w.worker_name, "cust_nm": cust.cust_name if cust else None}

    def _certs(self, s, worker_seq: int) -> list[dict]:
        rows = [{c.name: getattr(x, c.name, None) for c in CERT_COLS} for x in s.scalars(
            select(QiInspectorCert).where(QiInspectorCert.worker_seq == worker_seq).order_by(QiInspectorCert.insp_item_seq,
                                                                                            QiInspectorCert.valid_from))]
        return fill_help(s, rows, "insp_item_seq", "qi_insp_item")

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        require_func(ctx, FUNC, "검사원 자격을 저장할")
        w = s.get(MdWorker, int(head["worker_seq"])) if head.get("worker_seq") else None
        if w is None:
            raise Invalid("작업자를 고르십시오.", [])
        if w.plant_seq is not None:
            need_write_plant(ctx, w.plant_seq)
        rows = [r for r in sheets.get("cert", []) if r.get("_state") in ("A", "U")]
        cs.cert_save(w.worker_seq, rows, attach_group_seq=head.get("attach_group_seq") or None, session=s)
        return {"key": {"worker_seq": w.worker_seq}, "message": f"저장했습니다({len(rows)}건)."}

    # ---------- 처리 버튼 ----------
    def _certs_of(self, ctx: ScreenContext, rows: list[dict]) -> list[QiInspectorCert]:
        if not rows:
            raise Invalid("자격 행을 고르십시오.")
        out = []
        for r in rows:
            c = ctx.session.get(QiInspectorCert, r.get("cert_seq")) if r.get("cert_seq") else None
            if c is None:
                raise NotFound("이미 지워졌거나 없는 자격입니다. 다시 조회하십시오.")
            w = ctx.session.get(MdWorker, c.worker_seq)
            if w is not None and w.plant_seq is not None:
                need_write_plant(ctx, w.plant_seq)
            out.append(c)
        return out

    def action_stop(self, ctx, key, rows, params) -> dict:
        cs_ = self._certs_of(ctx, rows)
        for c in cs_:
            cs.cert_stop(c.cert_seq, params["reason"], session=ctx.session)
        return {"message": f"{len(cs_)}건을 정지했습니다.", "open": {"program_id": PID, "key": {"worker_seq": cs_[0].worker_seq}}}

    def action_resume(self, ctx, key, rows, params) -> dict:
        cs_ = self._certs_of(ctx, rows)
        for c in cs_:
            cs.cert_resume(c.cert_seq, session=ctx.session)
        return {"message": f"{len(cs_)}건의 정지를 풀었습니다.", "open": {"program_id": PID, "key": {"worker_seq": cs_[0].worker_seq}}}

    # ---------- Jump ----------
    def jump_to_worker(self, ctx, rows) -> dict:
        w = ctx.session.get(MdWorker, int(rows[0]["worker_seq"])) if rows and rows[0].get("worker_seq") else None
        if w is None:
            raise Invalid("작업자를 먼저 고르십시오.")
        c = {"worker": w.emp_no}
        if w.plant_seq:
            c.update(plant_value(ctx, w.plant_seq))
        return {"cond": c}
