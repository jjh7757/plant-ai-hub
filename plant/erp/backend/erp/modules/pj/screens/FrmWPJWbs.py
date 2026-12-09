"""프로젝트WBS등록 (ERP 02 5.3절 S25, 6.4절, 9절 IF-PMS-04) — PMS에서 받은 WBS를 읽기 전용으로 보여 주는 화면. [WBS가져오기]만 쓴다.

- 신규·저장·행삭제는 없다(WBS의 원천은 PMS). 버튼은 [조회]와 [WBS가져오기], Jump [프로젝트WBS진척보고등록].
- [WBS가져오기]는 PMS의 가장 최근 기준선을 `GET /if/v1/pms/projects/{프로젝트번호}/wbs`로 받아 덮어쓴다. PMS가 기준 계획을 저장할 때 보내는 통지도
  같은 처리를 한다(`interfaces/pms_wbs.py`). 지운 작업은 ERP 문서가 가리키면 삭제됨 표시만 한다. 처리는 `wbs_services`.
- 화면 틀에 트리가 없어 설계서의 "오른쪽 트리"는 시트 하나로 옮겼다 [자체]: 작업순서(`1`, `1.1`, `1.1.1`) 순서로 늘어놓고 WBS명 앞에 레벨만큼 들여쓴다.
  "선택 노드를 머리 WBS명에 보인다"는 만들지 않았다(시트에서 고른 행이 곧 선택 노드다).
- 머리의 최근 수신일시·PMS 기준계획 번호는 받은 줄에서, "마지막 가져오기 결과"는 변경 기록(`WBS가져오기`)에서 읽는다.
- 조회조건 `pjt_seq`(프로젝트조회·프로젝트입력의 Jump가 보낸다). 프로젝트 데이터 권한(8.3절)이 없으면 403.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from .. import project_services as ps
from .. import services as pj
from .. import wbs_services as ws
from ..models import PjProject, PjWbs

INDENT = "　"
HEAD = [
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True),
    F("pjt_no", "프로젝트번호", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("plan_period", "계획기간", readonly=True),
    F("recv_at", "최근 수신일시", "datetime", readonly=True),
    F("baseline_no", "PMS 기준계획 번호", readonly=True),
    F("import_result", "마지막 가져오기 결과", "textarea", readonly=True, width=6),
]
COLS = [
    F("wbs_seq", "WBS", "int", hidden=True),
    F("wbs_key", "작업 키", hidden=True),
    F("wbs_order", "작업순서", readonly=True, width=90),
    F("wbs_name", "WBS명", readonly=True, width=260),
    F("task_type", "작업유형", readonly=True, width=70),
    F("task_flag", "작업종류", readonly=True, width=70),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=140),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("plan_days", "일정소요일수", "int", readonly=True, width=80),
    F("weight", "실적가중치", "price", readonly=True, width=80),
    F("plan_mh", "계획공수(ManDay)", "qty", readonly=True, width=100),
    F("dept_seq", "책임부서", "help", help="dept", readonly=True, width=120),
    F("is_deleted", "삭제됨", "check", readonly=True, width=60),
]


@screen("FrmWPJWbs")
class WbsScreen(Screen):
    name = "프로젝트WBS등록"
    kind = "입력"
    buttons = ["query"]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt")]
    head = Head(key=["pjt_seq"], fields=HEAD)
    actions = [Action(id="import", label="WBS가져오기", need="rw", scope="doc", send=["cond", "head"],
                      ask="PMS의 가장 최근 기준 계획을 받아 이 프로젝트의 WBS를 덮어씁니다. 계속하시겠습니까?")]
    jumps = [Jump(id="to_progress", label="프로젝트WBS진척보고등록", target="FrmWPJProgress", **{"from": "head"})]
    sheets = [Sheet(id="wbs", label="WBS", key=["wbs_key"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = int((key or {}).get("pjt_seq") or cond.get("pjt_seq") or 0)
        if not seq:
            return {"head": None, "sheets": {"wbs": {"rows": []}}}
        p = ps.get_current(s, seq, ctx.user)
        return {"head": self._head(s, p), "sheets": {"wbs": {"rows": self._rows(s, p.pjt_seq)}}}

    @staticmethod
    def _head(s, p: PjProject) -> dict:
        recv = s.scalar(select(func.max(PjWbs.recv_at)).where(PjWbs.pjt_seq == p.pjt_seq))
        base = s.scalars(select(PjWbs.baseline_no).where(PjWbs.pjt_seq == p.pjt_seq, PjWbs.recv_at == recv)).first() if recv else None
        period = " ~ ".join(x.isoformat() for x in (p.plan_from, p.plan_to) if x)
        head = {"pjt_seq": p.pjt_seq, "pjt_no": p.pjt_no, "type_seq": p.type_seq, "plan_period": period, "recv_at": recv,
                "baseline_no": base, "import_result": ws.import_text(ws.last_import(s, p.pjt_seq))}
        for f, k in (("pjt_seq", "pjt"), ("type_seq", "pj_type")):
            fill_help(s, [head], f, k)
        return head

    @staticmethod
    def _rows(s, pjt_seq: int) -> list[dict]:
        rows = []
        for w in ws.wbs_list(s, pjt_seq):
            r = {c.name: getattr(w, c.name, None) for c in COLS}
            r["wbs_name"] = INDENT * ws.depth_of(w) + (w.wbs_name or "")
            rows.append(r)
        for f, k in (("unit_seq", "pj_unit"), ("dept_seq", "dept")):
            fill_help(s, rows, f, k)
        return rows

    # ------------------------------------------------------------ [WBS가져오기]
    def action_import(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        seq = int(((ctx.head or {}).get("pjt_seq")) or (key or {}).get("pjt_seq") or (ctx.cond or {}).get("pjt_seq") or 0)
        if not seq:
            raise Invalid("WBS를 가져올 프로젝트를 먼저 고르십시오.")
        p = pj.validate_project_ref(s, seq, user=ctx.user, new_input=False)  # 확정 전 프로젝트는 PMS에 없다. 권한은 8.3절
        res = ws.pull_wbs(s, p.pjt_no, pjt_seq=p.pjt_seq)
        msg = f"PMS에서 WBS를 받았습니다. {res.text()}"
        if res.warnings:
            msg += " 확인할 것: " + " / ".join(res.warnings[:5]) + (" …" if len(res.warnings) > 5 else "")
        return {"message": msg, "result": {"received": res.received, "added": res.added, "changed": res.changed,
                                          "marked": res.marked, "removed": res.removed, "baseline_no": res.baseline_no,
                                          "warnings": res.warnings}}

    # ------------------------------------------------------------ Jump
    def jump_to_progress(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {"pjt_seq": r.get("pjt_seq")}} if r.get("pjt_seq") else {"cond": {}}

