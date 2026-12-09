"""05-14 교정기록 (MES 05 5.22절, 6.7절 `cl_calib`·`cl_calib_point`, 7.16절, 8.1~8.3절).

- 입력 화면. 왼쪽 시트 `calibs` = 조건에 맞는 교정 기록 목록, 오른쪽 = 머리(교정 기록 한 건) + 시트 `points`(측정점) + 첨부파일관리(교정 성적서).
- 저장 규칙(5.22절, 7.16절): 승인 전 기록만 고칠 수 있다(409). 차기 교정일을 비우면 교정일 + 주기 − 1일. 성적서번호·성적서 파일 필수, 교정일은 오늘 이후가 아니다.
  측정점의 오차(= 지시값 − 기준값)와 판정(|오차| ≤ 허용 오차면 합격)은 서버가 계산하고, 교정 판정이 `합격`인데 불합격인 측정점이 있으면 422.
  시트는 바뀐 행만 오므로 화면이 기존 측정점에 바뀐 행을 합쳐 통째로 다시 쓴다.
- [승인]·[반려]: 기능 `CL.CALIB.APPROVE`(입력한 사람은 승인하지 못한다, 403). 승인하면 계측기의 마지막 교정·차기 교정일·유효상태가 바뀌고 교정 이탈·불합격이면 영향 조사와 `CL-OOT`가 따라온다(7.16절).
- 권한: 화면 읽고쓰기 + 기능 `CL.CALIB.RECORD`(저장·삭제) + 쓰기 공장(계측기의 공장).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...sy.admin_services import user_names
from .. import calib_services as cs
from ..models import ClCalib, ClCalibPoint, ClGauge
from ._common import gauge_cond, need_read_plant, need_write_plant, plant_cond, require_func

PID = "05-14"
FUNC_RECORD, FUNC_APPROVE = "CL.CALIB.RECORD", "CL.CALIB.APPROVE"
AS_FOUND = [{"value": "1", "label": "정상"}, {"value": "0", "label": "이탈"}]

HEAD_FIELDS = [
    F("calib_seq", "교정 기록", "int", hidden=True),
    F("attach_group_seq", "교정 성적서", "int", hidden=True),
    F("gauge_seq", "계측기", "help", help="cl_gauge", required=True, key_edit=True),
    F("calib_date", "교정일", "date", required=True),
    F("due_date", "차기 교정일", "date"),
    F("lab_kind", "교정기관구분", "code", major="5529", required=True),
    F("lab_name", "교정기관명"),
    F("cert_no", "성적서번호", required=True),
    F("as_found_ok", "교정 전 판정(이탈 여부)", "select", options=AS_FOUND, default="1"),
    F("judge", "교정 판정", "code", major="5527", required=True),
    F("adjust_note", "조정 내용", "textarea"),
    F("entered_by_nm", "입력자", readonly=True),
    F("approval_state", "승인 상태", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일시", "datetime", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
POINT_COLS = [
    F("serl", "순번", "int", hidden=True),
    F("point_text", "측정점", required=True, width=120),
    F("ref_value", "기준값", "qty", required=True, width=100),
    F("read_value", "지시값", "qty", required=True, width=100),
    F("error_value", "오차", "qty", readonly=True, width=100),
    F("tolerance", "허용 오차", "qty", required=True, width=100),
    F("judge", "판정", "code", major="6034", readonly=True, width=80),
]
CALIB_COLS = [
    F("calib_seq", "교정 기록", "int", hidden=True),
    F("gauge_no", "계측기번호", readonly=True, width=100),
    F("gauge_name", "이름", readonly=True, width=130),
    F("calib_date", "교정일", "date", readonly=True, width=90),
    F("due_date", "차기 교정일", "date", readonly=True, width=90),
    F("judge", "교정 판정", "code", major="5527", readonly=True, width=80),
    F("approval_state", "승인 상태", readonly=True, width=70),
    F("cert_no", "성적서번호", readonly=True, width=110),
]
HEAD_APPLY = ("calib_date", "due_date", "lab_kind", "lab_name", "cert_no", "as_found_ok", "judge", "adjust_note")


def approval_state(c: ClCalib) -> str:
    if c.approved_by is not None:
        return "승인"
    return "반려" if (c.adjust_note or "").startswith("[반려]") else "미승인"


def _points(s, calib_seq: int) -> list[dict]:
    return [{"serl": p.serl, "point_text": p.point_text, "ref_value": p.ref_value, "read_value": p.read_value,
             "error_value": p.error_value, "tolerance": p.tolerance, "judge": p.judge}
            for p in s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == calib_seq).order_by(ClCalibPoint.serl))]


@screen(PID)
class CalibScreen(Screen):
    module = "cl"
    name = "교정기록"
    kind = "처리"
    buttons = ["new", "query", "save", "delete_row", "delete"]
    cond = [
        plant_cond(required=True),
        F("calib_date_from", "교정일(부터)", "date"),
        F("calib_date_to", "교정일(까지)", "date"),
        F("gauge_no", "계측기번호"),
        F("gauge_kind", "종류", "code", major="5525"),
        F("judge", "교정판정", "code", major="5527"),
        F("approved", "승인 상태", "select", options=[{"value": "Y", "label": "승인"}, {"value": "N", "label": "미승인"}]),
    ]
    layout = Layout(left=["calibs"], left_width=470)
    head = Head(key=["calib_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="points", label="측정점", blocks=["points"])]
    sheets = [
        Sheet(id="calibs", label="교정 기록", key=["calib_seq"], columns=CALIB_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="points", label="측정점", key=["serl"], columns=POINT_COLS),
    ]
    attach = True
    attach_source = ("cl_calib", "calib_seq")
    actions = [
        Action(id="approve", label="승인", scope="doc", action_cd=FUNC_APPROVE, ask="이 교정 기록을 승인하시겠습니까? 승인하면 고칠 수 없습니다."),
        Action(id="reject", label="반려", scope="doc", action_cd=FUNC_APPROVE, params=[F("reason", "반려 사유", required=True)]),
    ]
    jumps = [
        Jump(id="to_gauge", label="계측기등록", target="05-13", **{"from": "head"}),
        Jump(id="to_status", label="계측기교정현황", target="05-15", **{"from": "head"}),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("calib_seq"):
            c = s.get(ClCalib, int(key["calib_seq"]))
            if c is None:
                raise NotFound("교정 기록이 없습니다. 다시 조회하십시오.")
            g = s.get(ClGauge, c.gauge_seq)
            need_read_plant(ctx, g.plant_seq)
            return {"head": self._head(s, c), "sheets": {"points": {"rows": _points(s, c.calib_seq)}}}
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        q = (select(ClCalib, ClGauge).join(ClGauge, ClGauge.gauge_seq == ClCalib.gauge_seq).where(ClGauge.plant_seq == plant)
             .order_by(ClCalib.calib_date.desc(), ClCalib.calib_seq.desc()))
        if cond.get("calib_date_from"):
            q = q.where(ClCalib.calib_date >= cond["calib_date_from"])
        if cond.get("calib_date_to"):
            q = q.where(ClCalib.calib_date <= cond["calib_date_to"])
        if cond.get("gauge_no"):
            q = q.where(ClGauge.gauge_no.contains(cond["gauge_no"].strip()))
        if cond.get("gauge_kind"):
            q = q.where(ClGauge.gauge_kind == cond["gauge_kind"])
        if cond.get("judge"):
            q = q.where(ClCalib.judge == cond["judge"])
        if cond.get("approved") == "Y":
            q = q.where(ClCalib.approved_by.is_not(None))
        elif cond.get("approved") == "N":
            q = q.where(ClCalib.approved_by.is_(None))
        rows = [{"calib_seq": c.calib_seq, "gauge_no": g.gauge_no, "gauge_name": g.gauge_name, "calib_date": c.calib_date,
                 "due_date": c.due_date, "judge": c.judge, "approval_state": approval_state(c), "cert_no": c.cert_no}
                for c, g in s.execute(q)]
        return {"head": None, "sheets": {"calibs": {"rows": rows}}}

    def _head(self, s, c: ClCalib) -> dict:
        names = user_names(s, {c.entered_by, c.approved_by})
        h = {"calib_seq": c.calib_seq, "attach_group_seq": c.attach_group_seq or None, "gauge_seq": c.gauge_seq,
             "calib_date": c.calib_date, "due_date": c.due_date, "lab_kind": c.lab_kind, "lab_name": c.lab_name, "cert_no": c.cert_no,
             "as_found_ok": "1" if c.as_found_ok else "0", "judge": c.judge, "adjust_note": c.adjust_note,
             "entered_by_nm": names.get(c.entered_by), "approval_state": approval_state(c), "approved_by_nm": names.get(c.approved_by),
             "approved_at": c.approved_at, "updated_at": c.updated_at}
        fill_help(s, [h], "gauge_seq", "cl_gauge")
        return h

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        require_func(ctx, FUNC_RECORD, "교정 기록을 저장할")
        errs = Errors()
        ops = [r for r in sheets.get("points", []) if r.get("_state") in ("A", "U", "D")]
        c = None
        if head.get("calib_seq"):
            c = s.get(ClCalib, int(head["calib_seq"]))
            if c is None:
                raise NotFound("이미 지워졌거나 없는 교정 기록입니다. 다시 조회하십시오.")
            g = s.get(ClGauge, c.gauge_seq)
            need_write_plant(ctx, g.plant_seq)
            check_updated_at(c, head.get("updated_at"))
        else:
            g = s.get(ClGauge, int(head["gauge_seq"])) if head.get("gauge_seq") else None
            if g is None:
                errs.add("head", None, "gauge_seq", "없는 계측기입니다.")
                errs.raise_if_any()
            need_write_plant(ctx, g.plant_seq)
        points = self._merge_points(s, c, ops)
        data = {k: head.get(k) for k in HEAD_APPLY}
        for k in ("lab_name", "adjust_note", "due_date"):
            data[k] = data[k] or None
        c = cs.calib_save(g.gauge_seq, c.calib_seq if c else None, data, points, attach_group_seq=head.get("attach_group_seq") or None,
                          entered_by=ctx.user.user_seq, session=s)
        return {"key": {"calib_seq": c.calib_seq}, "message": f"저장했습니다. 성적서번호 {c.cert_no}"}

    @staticmethod
    def _merge_points(s, c: ClCalib | None, ops: list[dict]) -> list[dict]:
        """기존 측정점에 바뀐 행(A·U·D)을 합쳐 통째로 쓸 목록을 만든다. 오류 행 번호는 요청의 행 순서다."""
        cur = {p["serl"]: dict(p) for p in (_points(s, c.calib_seq) if c else [])}
        new_rows: list[dict] = []
        for r in ops:
            st = r["_state"]
            if st == "A":
                new_rows.append(r)
            elif st == "D":
                cur.pop(r.get("serl"), None)
            elif r.get("serl") in cur:
                cur[r["serl"]] = {**cur[r["serl"]], **{k: r.get(k) for k in ("point_text", "ref_value", "read_value", "tolerance")}}
        return [*cur.values(), *new_rows]

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        require_func(ctx, FUNC_RECORD, "교정 기록을 지울")
        c = s.get(ClCalib, int(key["calib_seq"])) if key.get("calib_seq") else None
        if c is None:
            raise NotFound("이미 지워졌거나 없는 교정 기록입니다.")
        need_write_plant(ctx, s.get(ClGauge, c.gauge_seq).plant_seq)
        cs.calib_delete(c.calib_seq, session=s)
        return {"message": "교정 기록을 삭제했습니다."}

    # ---------- 처리 버튼 ----------
    def _calib(self, ctx: ScreenContext, key: dict | None) -> ClCalib:
        c = ctx.session.get(ClCalib, int((key or {}).get("calib_seq") or 0))
        if c is None:
            raise NotFound("교정 기록을 먼저 고르십시오.")
        need_write_plant(ctx, ctx.session.get(ClGauge, c.gauge_seq).plant_seq)
        return c

    def action_approve(self, ctx, key, rows, params) -> dict:
        c = self._calib(ctx, key)
        res = cs.calib_approve(c.calib_seq, by=ctx.user.user_seq, session=ctx.session)
        msg = f"승인했습니다. 계측기 {res['gauge_no']} 유효상태 {res['state']}."
        if res["oot_seqs"]:
            msg += f" 영향 조사 {len(res['oot_seqs'])}건을 만들었습니다(계측기교정현황에서 조사 기록)."
        return {"message": msg, "open": {"program_id": PID, "key": {"calib_seq": c.calib_seq}}}

    def action_reject(self, ctx, key, rows, params) -> dict:
        c = self._calib(ctx, key)
        cs.calib_reject(c.calib_seq, params["reason"], session=ctx.session)
        return {"message": "반려했습니다. 입력자가 고쳐 다시 승인을 받아야 합니다.", "open": {"program_id": PID, "key": {"calib_seq": c.calib_seq}}}

    # ---------- Jump ----------
    def _gauge_of(self, ctx: ScreenContext, rows: list[dict]) -> ClGauge:
        if not rows or not rows[0].get("gauge_seq"):
            raise Invalid("계측기를 먼저 고르십시오.")
        g = ctx.session.get(ClGauge, int(rows[0]["gauge_seq"]))
        if g is None:
            raise NotFound("없는 계측기입니다.")
        need_read_plant(ctx, g.plant_seq)
        return g

    def jump_to_gauge(self, ctx, rows) -> dict:
        return {"cond": gauge_cond(ctx, self._gauge_of(ctx, rows))}

    def jump_to_status(self, ctx, rows) -> dict:
        return {"cond": gauge_cond(ctx, self._gauge_of(ctx, rows))}
