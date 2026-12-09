"""프로젝트구매납기정보등록 (ERP 03 5.10절, 7.7절) — 협력사 납기정보와 지연사유를 입력하는 화면.

위 시트(발주 행)에서 변경납품예정일·변경사유·협력사회신일·지연사유를 입력해 저장하고, 위 시트의 행을 고르면(`select_query`) 아래 시트에 그 행의 변경 이력이 나온다.

규칙(5.10절):
- 변경납품예정일이 현재 값과 다르면 `pu_po_row.due_date`가 바뀌고 `pu_po_due_hist`에 한 줄이 쌓인다(변경사유 필수). 최초납품예정일은 그대로다.
- 지연사유(또는 협력사회신일)만 넣으면 납품예정일은 그대로 두고 이력에 사유만 남긴다(변경전 = 변경후). 이때 변경사유를 비우면 `기타`로 남긴다.
  지연사유는 화면에 이미 적힌 최근 값과 같으면 새로 넣은 것으로 보지 않는다.
- 이력은 지우거나 고칠 수 없다(이 화면에는 그런 길이 없고, 시트도 읽기 전용이다).
- 납품이 끝난(`완료`) 행과 중단된 행은 바꿀 수 없다.
- 프로젝트 행은 프로젝트 데이터 권한이 있어야 보이고 고칠 수 있다(8.1절).
- [이력조회]: 고른 행의 이력을 처리 응답(`result.rows`)으로도 돌려준다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Errors, Forbidden
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...da.models import DaItem
from ...hr.models import HrEmp
from ...pj import services as pj
from ...sy.models import SyUser
from .. import po_services as pos
from ..models import PuPo, PuPoDueHist, PuPoRow
from ..req_services import DOC_PJT, fill_item_rows, project_visible

LIST_COLS = [
    F("po_seq", "구매발주", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("po_no", "발주번호", readonly=True, width=170),
    F("po_date", "발주일", "date", readonly=True, width=100),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, hidden=True),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("po_qty", "발주수량", "qty", readonly=True, width=100),
    F("undelv_qty", "미납수량", "qty", readonly=True, width=100),
    F("orig_due_date", "최초납품예정일", "date", readonly=True, width=110),
    F("due_date", "현재납품예정일", "date", readonly=True, width=110),
    F("new_due_date", "변경납품예정일", "date", width=110),
    F("chg_reason", "변경사유", "code", major="5009", width=130),
    F("vendor_reply_date", "협력사회신일", "date", width=110),
    F("delay_reason", "지연사유", width=200),
    F("delay_days", "지연일수", "int", readonly=True, width=70),
    F("chg_count", "변경횟수", "int", readonly=True, width=70),
    F("is_locked", "잠김", "check", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("po_seq", "구매발주", "int", hidden=True),
    F("po_serl", "순번", "int", hidden=True),
    F("chg_no", "변경순번", "int", readonly=True, width=70),
    F("before_due_date", "변경전 납품예정일", "date", readonly=True, width=120),
    F("after_due_date", "변경후 납품예정일", "date", readonly=True, width=120),
    F("chg_reason", "변경사유", "code", major="5009", readonly=True, width=130),
    F("vendor_reply_date", "협력사회신일", "date", readonly=True, width=110),
    F("delay_reason", "지연사유", readonly=True, width=200),
    F("created_by_nm", "입력자", readonly=True, width=100),
    F("created_at", "입력일시", "datetime", readonly=True, width=150),
]


def _hist_rows(s, po_seq: int, serl: int) -> list[dict]:
    hs = list(s.scalars(select(PuPoDueHist).where(PuPoDueHist.po_seq == po_seq, PuPoDueHist.po_serl == serl).order_by(PuPoDueHist.chg_no)))
    who = {}
    ids = {h.created_by for h in hs if h.created_by}
    if ids:
        for u, e in s.execute(select(SyUser, HrEmp).outerjoin(HrEmp, HrEmp.emp_seq == SyUser.emp_seq).where(SyUser.user_seq.in_(ids))):
            who[u.user_seq] = e.emp_name if e else u.user_id
    return [{**{c.name: getattr(h, c.name, None) for c in HIST_COLS if c.name != "created_by_nm"}, "created_by_nm": who.get(h.created_by)}
            for h in hs]


@screen("FrmWPUPjtDue")
class PjtDueScreen(Screen):
    name = "프로젝트구매납기정보등록"
    kind = "입력"
    buttons = ["query", "save"]  # 5.10절 버튼: 조회, 저장, 이력조회(처리 버튼)
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("po_date_from", "발주일(부터)", "date"),
        F("po_date_to", "발주일(까지)", "date"),
        F("due_from", "납품예정일(부터)", "date"),
        F("due_to", "납품예정일(까지)", "date"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("po_no", "발주번호"),
        F("emp_seq", "발주담당자", "help", help="emp"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("late_only", "지연만", "check"),
    ]
    actions = [Action(id="history", label="이력조회", need="read", scope="rows")]
    sheets = [
        Sheet(id="list", label="발주 행", key=["po_seq", "serl"], columns=LIST_COLS, row_add=False, row_delete=False, select_query=True),
        Sheet(id="hist", label="납기 변경 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("po_seq"):  # 위 시트의 행을 골랐다: 아래 시트(이력)만 다시 준다
            r = s.get(PuPoRow, (int(key["po_seq"]), int(key["serl"])))
            if r is not None and r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            return {"head": None, "sheets": {"hist": {"rows": _hist_rows(s, int(key["po_seq"]), int(key["serl"])) if r else []}}}
        q = (select(PuPoRow, PuPo, DaItem).join(PuPo, PuPo.po_seq == PuPoRow.po_seq).join(DaItem, DaItem.item_seq == PuPoRow.item_seq)
             .where(PuPo.doc_kind == DOC_PJT, PuPo.biz_unit_seq == cond["biz_unit_seq"]).order_by(PuPo.po_date, PuPo.po_no, PuPoRow.serl))
        for f, col in (("cust_seq", PuPo.cust_seq), ("emp_seq", PuPo.emp_seq), ("pjt_seq", PuPoRow.pjt_seq), ("unit_seq", PuPoRow.unit_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        for f, col, op in (("po_date_from", PuPo.po_date, ">="), ("po_date_to", PuPo.po_date, "<="),
                           ("due_from", PuPoRow.due_date, ">="), ("due_to", PuPoRow.due_date, "<=")):
            if cond.get(f):
                q = q.where(col >= cond[f] if op == ">=" else col <= cond[f])
        if cond.get("po_no"):
            q = q.where(PuPo.po_no.contains(cond["po_no"]))
        if (vis := project_visible(s, ctx.user, PuPoRow.pjt_seq)) is not None:
            q = q.where(vis)
        today = clock.today()
        done = code("5006", "완료", session=s)
        rows = []
        for r, po, it in s.execute(q):
            delay = pos.delay_days(r, today, pos.last_delv_date(s, r.po_seq, r.serl))
            if cond.get("late_only") and delay <= 0:
                continue
            d = {c.name: getattr(r, c.name, None) for c in LIST_COLS}
            d.update({"po_no": po.po_no, "po_date": po.po_date, "cust_seq": po.cust_seq, "item_no": it.item_no, "undelv_qty": pos.open_delv_qty(r),
                      "new_due_date": None, "chg_reason": None, "vendor_reply_date": None, "delay_days": delay,
                      "chg_count": pos.due_change_count(s, r.po_seq, r.serl),
                      "is_locked": bool(r.is_stopped or r.delv_progress == done)})
            rows.append(d)
        fill_item_rows(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}, "hist": {"rows": []}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        done = code("5006", "완료", session=s)
        n = 0
        for i, row in enumerate(sheets.get("list", [])):
            st = row.get("_state")
            if st in ("A", "D"):
                raise Forbidden("이 화면에서는 행을 더하거나 지울 수 없습니다. 납기 정보만 입력합니다.")
            if st != "U":
                continue
            r = s.get(PuPoRow, (row.get("po_seq"), row.get("serl")))
            if r is None:
                errs.add("list", i, "new_due_date", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            po = s.get(PuPo, r.po_seq)
            new_due = row.get("new_due_date")
            reply = row.get("vendor_reply_date")
            reason_text = (row.get("delay_reason") or "").strip() or None
            due_changed = new_due is not None and new_due != r.due_date
            text_changed = reason_text is not None and reason_text != (r.delay_reason or None)
            if not (due_changed or text_changed or reply is not None):
                continue  # 입력한 것이 없다
            check_updated_at(r, row.get("updated_at"))
            if r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if r.is_stopped or r.delv_progress == done:
                errs.add("list", i, "new_due_date", "완료·중단된 발주 행은 바꿀 수 없습니다.")
                continue
            if r.pjt_seq:
                pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=ctx.user, new_input=False)
            reason = row.get("chg_reason")
            if due_changed and not reason:
                errs.add("list", i, "chg_reason", "납품예정일을 바꾸려면 변경사유를 고르십시오.")
                continue
            before = r.due_date
            if due_changed:
                r.due_date = new_due
            if text_changed:
                r.delay_reason = reason_text
            pos.record_due_change(s, po, r, before=before, after=r.due_date, reason=reason or code("5009", "기타", session=s),
                                  entry=pos.ENTRY_DUE, reply_date=reply, delay_reason=reason_text)
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- 처리 ----------
    def action_history(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        picked = [x for x in rows if x.get("po_seq") and x.get("serl")]
        out = []
        for x in picked[:1]:
            r = s.get(PuPoRow, (int(x["po_seq"]), int(x["serl"])))
            if r is not None and r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            out = _hist_rows(s, int(x["po_seq"]), int(x["serl"])) if r else []
        return {"message": f"이력 {len(out)}건", "result": {"rows": out}}

