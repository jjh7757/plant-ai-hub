"""05-07 조달 현황·05-11(프로젝트 안)·05-08이 같이 쓰는 목록·열·처리 (설계서 05 5.7·5.8·5.11절).

- `MAT_COLS`: 5.7절 표의 열 이름 그대로. 받은 값은 모두 읽기 전용(고치는 것은 작업 연결과 경고 확인뿐).
- `mat_list`: 조회조건(프로젝트·호기·조달구분·진행 단계·품목·구매거래처·현재 납품예정일(기간)·연결 작업·경고만·미연결만·입고 완료 숨기기(기본 켬)·ERP에서 없어진 행 보기)과
  건수 배지(경고 / 주의 / 확인함 / 정상 / 미연결 / 전체). 배지 건수는 경고 상태·경고만·미연결만 조건을 뺀 나머지 조건에 맞는 줄 수다.
- `MatActionsMixin`: `작업 연결`(고른 줄들을 같은 작업으로)·`연결 풀기`·`경고 확인`(메모 필수). 줄마다 `MF_LINK` + 행 조건(`can_link_mat`)을 서버가 판정한다(403).
"""

from __future__ import annotations

from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, F, Option, ScreenContext, Sheet

from ..sy.access import visible_projects
from . import mat as mat_mod
from . import mat_alert
from .common import TaskIndex
from .models import MfMat, MfMatLink

ALERT_STATES = [Option(value="2", label="경고"), Option(value="1", label="주의"), Option(value="9", label="확인함"), Option(value="0", label="정상")]

MAT_COLS = [
    F("mat_seq", "자재", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("unit_seq", "호기", "int", hidden=True),
    F("alert_level", "경고 상태", "int", hidden=True), F("proc_task_seq", "조달 작업 키", "int", hidden=True), F("use_task_seq", "소요 작업 키", "int", hidden=True),
    F("alert_text", "경고", readonly=True, width=120), F("pjt_name", "프로젝트", readonly=True, width=140), F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("unit_text", "호기(설비)", readonly=True, width=70), F("supply_kind", "조달구분", readonly=True, width=70), F("item_no", "품번", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=170), F("spec", "규격", readonly=True, width=100), F("qty_unit", "단위", readonly=True, width=50),
    F("need_qty", "필요수량", "qty", readonly=True, width=80), F("stage_bar", "진행 단계", readonly=True, width=300),
    F("req_qty", "요청", "qty", readonly=True, width=70), F("appr_qty", "품의", "qty", readonly=True, width=70), F("po_qty", "발주", "qty", readonly=True, width=70),
    F("dlv_qty", "납품", "qty", readonly=True, width=70), F("in_qty", "입고", "qty", readonly=True, width=70),
    F("last_po_no", "최근 발주번호", readonly=True, width=110), F("vendor_name", "구매거래처", readonly=True, width=120),
    F("orig_due_date", "최초 납품예정일", "date", readonly=True, width=100), F("cur_due_date", "현재 납품예정일", "date", readonly=True, width=100),
    F("due_shift_days", "납기 변경일수", "int", readonly=True, width=80), F("erp_delay_days", "지연 일수(ERP)", "int", readonly=True, width=80),
    F("proc_text", "조달 작업", readonly=True, width=220), F("plan_over_days", "계획 초과 일수", "int", readonly=True, width=80),
    F("use_text", "소요 작업", readonly=True, width=240), F("impact_days", "제작 영향 일수", "int", readonly=True, width=80),
    F("overrun_text", "연결된 Over-run", readonly=True, width=130), F("recv_at", "최근 수신일", "datetime", readonly=True, width=140),
]
COND = [
    F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="unit", help_ctx=["pjt_seq"]),
    F("supply_kind_cd", "조달구분", "code", major="5006"), F("stage_cd", "진행 단계", "code", major="5005"), F("item_q", "품목(품번·품명)"),
    F("vendor_q", "구매거래처"), F("due_from", "현재 납품예정일", "date"), F("due_to", "현재 납품예정일", "date"),
    F("link_task_seq", "연결 작업", "help", help="mf_task", help_ctx=["pjt_seq"]), F("alert_only", "경고만(주의 포함)", "check"), F("unlinked_only", "미연결만", "check"),
    F("hide_done", "입고 완료 숨기기", "check", default=True), F("show_gone", "ERP에서 없어진 행 보기", "check"),
    F("alert_level", "경고 상태", "select", options=ALERT_STATES, hidden=True),
]
LINK_PARAMS = [F("proc_task_seq", "조달 작업", "help", help="mat_proc_task", help_ctx=["pjt_seq"]), F("use_task_seq", "소요 작업", "help", help="mat_use_task", help_ctx=["pjt_seq"])]
ACK_PARAMS = [F("memo", "확인 메모", "textarea", required=True)]


def _truthy(v) -> bool:
    return v not in (None, "", False, 0, "0", "false", "False")


def _int(v):
    return int(v) if v not in (None, "") else None


def mat_list(s, user_seq: int, cond: dict) -> tuple[list[dict], dict]:
    """5.7절 목록과 배지. 보이는 프로젝트(`visible_projects`)만, 조건에 프로젝트가 있으면 그 프로젝트만(부른 화면이 그 프로젝트의 `MF_VIEW`를 판정한다)."""
    ids = [int(cond["pjt_seq"])] if cond.get("pjt_seq") else list(s.scalars(visible_projects(s, user_seq)))
    mats = mat_mod.select_mats(s, pjt_seqs=ids, include_gone=_truthy(cond.get("show_gone")), unit_seq=_int(cond.get("unit_seq")))
    rows = mat_mod.mat_rows(s, mats)
    link_key = None
    if cond.get("link_task_seq"):
        from ..pj.models import WbTask

        t = s.get(WbTask, int(cond["link_task_seq"]))
        link_key = t.task_key if t is not None else "-"
    q, vq = (cond.get("item_q") or "").strip().casefold(), (cond.get("vendor_q") or "").strip().casefold()

    def base(r: dict) -> bool:
        if cond.get("supply_kind_cd") and r["supply_kind_cd"] != cond["supply_kind_cd"]:
            return False
        if cond.get("stage_cd") and r["stage_cd"] != cond["stage_cd"]:
            return False
        if q and q not in f"{r['item_no'] or ''} {r['item_name'] or ''}".casefold():
            return False
        if vq and vq not in (r["vendor_name"] or "").casefold():
            return False
        if cond.get("due_from") and not (r["cur_due_date"] and r["cur_due_date"] >= cond["due_from"]):
            return False
        if cond.get("due_to") and not (r["cur_due_date"] and r["cur_due_date"] <= cond["due_to"]):
            return False
        if link_key is not None and link_key not in (r["proc_task_key"], r["use_task_key"]):
            return False
        if _truthy(cond.get("hide_done")) and r["need_qty"] is not None and (r["in_qty"] or 0) >= r["need_qty"]:
            return False
        return True

    rows = [r for r in rows if base(r)]
    badges = {"alert": sum(1 for r in rows if r["alert_level"] == 2), "caution": sum(1 for r in rows if r["alert_level"] == 1),
              "acked": sum(1 for r in rows if r["alert_level"] == 9), "normal": sum(1 for r in rows if r["alert_level"] == 0),
              "unlinked": sum(1 for r in rows if not r["linked"]), "all": len(rows)}
    if cond.get("alert_level") not in (None, ""):
        rows = [r for r in rows if str(r["alert_level"]) == str(cond["alert_level"])]
    if _truthy(cond.get("alert_only")):
        rows = [r for r in rows if r["alert_level"] in (1, 2)]
    if _truthy(cond.get("unlinked_only")):
        rows = [r for r in rows if not r["linked"]]
    return rows, badges


def sheet(sheet_id: str = "mats", **kw) -> Sheet:
    return Sheet(id=sheet_id, label="자재 조달 현황", key=["mat_seq"], columns=MAT_COLS, editable=False, row_add=False, row_delete=False, **kw)


def actions() -> list[Action]:
    return [Action(id="link", label="작업 연결", need="rw", scope="rows", params=LINK_PARAMS),
            Action(id="unlink", label="연결 풀기", need="rw", scope="rows", ask="고른 자재의 작업 연결을 풀겠습니까?"),
            Action(id="ack", label="경고 확인", need="rw", scope="rows", params=ACK_PARAMS)]


def _picked(s, rows: list[dict]) -> list[MfMat]:
    out = []
    for r in rows:
        if r.get("mat_seq") is None:
            continue
        m = s.get(MfMat, int(r["mat_seq"]))
        if m is None:
            raise Invalid("자재를 찾을 수 없습니다.")
        out.append(m)
    if not out:
        raise Invalid("자재 줄을 고르십시오.")
    return out


class MatActionsMixin:
    """`작업 연결`·`연결 풀기`·`경고 확인`. 줄마다 그 프로젝트의 `MF_LINK` + 행 조건을 서버가 본다(하나라도 안 되면 전체가 되돌려진다)."""

    def action_link(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        mats = _picked(s, rows)
        proc_seq, use_seq = _int(params.get("proc_task_seq")), _int(params.get("use_task_seq"))
        if proc_seq is None and use_seq is None:
            raise Invalid("조달 작업이나 소요 작업을 하나 이상 고르십시오.")
        n = 0
        for m in mats:
            mat_mod.require_link_mat(s, ctx.user.user_seq, m.pjt_seq)
            idx = TaskIndex(s, [m.pjt_seq])
            cur = s.get(MfMatLink, m.mat_seq)
            keys = {}
            for label, seq, old in (("조달 작업", proc_seq, cur.proc_task_key if cur else None), ("소요 작업", use_seq, cur.use_task_key if cur else None)):
                if seq is None:
                    keys[label] = old                       # 비워 둔 쪽은 지금 연결을 유지한다
                    continue
                t = idx.by_seq.get(seq)
                if t is None:
                    raise Invalid(f"{label}이(가) 그 자재의 프로젝트 작업이 아닙니다.")
                keys[label] = t.task_key
            mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=keys["조달 작업"], use_task_key=keys["소요 작업"], user_seq=ctx.user.user_seq)
            n += 1
        return {"message": f"{n}건을 작업에 연결했습니다.", "result": {"mat_seqs": [m.mat_seq for m in mats]}}

    def action_unlink(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        mats = _picked(s, rows)
        for m in mats:
            mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=None, use_task_key=None, user_seq=ctx.user.user_seq)
        return {"message": f"{len(mats)}건의 연결을 풀었습니다.", "result": {"mat_seqs": [m.mat_seq for m in mats]}}

    def action_ack(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        mats = _picked(s, rows)
        memo = (params.get("memo") or "").strip()
        if not memo:
            raise Invalid("확인 메모를 입력하십시오.", [])
        done, skipped = [], []
        for m in mats:
            mat_mod.require_link_mat(s, ctx.user.user_seq, m.pjt_seq)
            try:
                mat_alert.ack(s, mat_seq=m.mat_seq, memo=memo, user_seq=ctx.user.user_seq)
                done.append(m.mat_seq)
            except Conflict:
                skipped.append(m.mat_seq)
        if not done:
            raise Conflict("확인할 열린 경고가 있는 줄을 고르십시오.")
        return {"message": f"{len(done)}건의 경고를 확인했습니다." + (f" 경고가 없는 {len(skipped)}건은 건너뛰었습니다." if skipped else ""),
                "result": {"mat_seqs": done, "skipped": skipped}}

    def jump_open_mat(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("mat_seq"):
            raise Invalid("자재 줄을 고르십시오.")
        m = ctx.session.get(MfMat, int(rows[0]["mat_seq"]))
        if m is None:
            raise Invalid("자재를 찾을 수 없습니다.")
        self.require_project(ctx, m.pjt_seq, "MF_VIEW")  # type: ignore[attr-defined]
        return {"program_id": "05-08", "key": {"mat_seq": m.mat_seq}}
