"""워크센터등록 (ERP 04 5.1.5절) — 시트만 있는 입력 화면.

- 시트: 워크센터코드*, 워크센터명*, 워크센터구분*(사내생산·사내외주), 생산부서*, 외주거래처(사내외주일 때), 현장창고, 코스트센터(자동),
  1일 가용시간, 사용여부. 사업단위는 생산부서의 사업단위를 따라 서버가 채운다(IF-MES-01 워크센터 행에 싣는다).
- 규칙(5.1.5절): 코스트센터는 06의 처리를 불러 만든다. 첫 저장은 생성, 이름·생산부서가 바뀌면 변경, 사용여부를 끄면 사용중지, 다시 켜면
  변경(사용 켬), 지우면 삭제(`pd.services.sync_workcenter_cost_center`·`delete_workcenter_cost_center`, 원천 종류 `WorkCenter`).
  04는 06의 테이블에 쓰지 않고 돌려받은 `cc_seq`만 `pd_workcenter.cc_seq`에 둔다.
- 사내외주 워크센터는 외주거래처가 필수이고, 사내생산이면 외주거래처를 비운다. 현장창고는 창고종류가 `현장창고`인 창고만 고른다.
  작업지시·작업실적·제품별공정별워크센터 등이 쓰는 워크센터는 지우지 않고 사용여부를 끈다(삭제 거절).
- 저장하면 IF-MES-01 `workcenters`(사업단위코드 포함)를 쌓는다. 지운 것은 보낸 적이 있을 때만 `deleted`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...co.models import CoCostCenter
from ...da.models import DaDept, DaWh
from ..interfaces.master import enqueue_deleted, enqueue_workcenter
from ..models import PdWorkcenter
from ..services import delete_workcenter_cost_center, sync_workcenter_cost_center, used_in

COLS = [
    F("wc_seq", "워크센터", "int", hidden=True),
    F("wc_cd", "워크센터코드", required=True, key_edit=True, width=100),
    F("wc_name", "워크센터명", required=True, width=160),
    F("wc_kind", "워크센터구분", "code", major="6010", required=True, width=100),
    F("prod_dept_seq", "생산부서", "help", help="dept", required=True, width=140),
    F("os_cust_seq", "외주거래처", "help", help="cust", width=140),
    F("field_wh_seq", "현장창고", "help", help="pd_wh", width=130),
    F("cc_seq", "코스트센터", "int", hidden=True, readonly=True),
    F("cc_cd", "코스트센터", readonly=True, width=90),
    F("cc_nm", "코스트센터명", readonly=True, width=140),
    F("day_capa_min", "1일 가용시간(분)", "int", width=100),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPDWorkcenter")
class WorkcenterScreen(Screen):
    name = "워크센터등록"
    kind = "입력"
    cond = [F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
            F("prod_dept_seq", "생산부서", "help", help="dept"),
            F("wc_kind", "워크센터구분", "code", major="6010"),
            F("use_yn", "사용여부", "select", options=[{"value": "1", "label": "사용"}, {"value": "0", "label": "미사용"}])]
    sheets = [Sheet(id="sheet1", label="워크센터", key=["wc_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pd_workcenter"], key="wc_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(PdWorkcenter).order_by(PdWorkcenter.wc_cd)
        if cond.get("biz_unit_seq"):
            q = q.where(PdWorkcenter.biz_unit_seq == cond["biz_unit_seq"])
        if cond.get("prod_dept_seq"):
            q = q.where(PdWorkcenter.prod_dept_seq == cond["prod_dept_seq"])
        if cond.get("wc_kind"):
            q = q.where(PdWorkcenter.wc_kind == cond["wc_kind"])
        if cond.get("use_yn") not in (None, ""):
            q = q.where(PdWorkcenter.use_yn == (str(cond["use_yn"]) in ("1", "True", "true")))
        rows = [{c.name: getattr(w, c.name, None) for c in COLS if c.name not in ("cc_cd", "cc_nm")} for w in s.scalars(q)]
        ccs = {c.cc_seq: c for c in s.scalars(select(CoCostCenter).where(CoCostCenter.src_wc_seq.is_not(None)))}
        for r in rows:
            cc = ccs.get(r["cc_seq"])
            r["cc_cd"], r["cc_nm"] = (cc.cc_code, cc.cc_name) if cc else (None, None)
        fill_help(s, rows, "prod_dept_seq", "dept")
        fill_help(s, rows, "os_cust_seq", "cust")
        fill_help(s, rows, "field_wh_seq", "pd_wh")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        outsource = code("6010", "사내외주", session=s)
        field_wh_type = code("1111", "현장창고", session=s)
        before: dict[int, dict] = {}
        seen: set[str] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            cur = s.get(PdWorkcenter, row.get("wc_seq")) if row.get("_state") == "U" else None
            if cur is not None:
                before[cur.wc_seq] = {"name": cur.wc_name, "dept": cur.prod_dept_seq, "biz_unit": cur.biz_unit_seq, "use_yn": bool(cur.use_yn)}
            if row.get("_state") == "A" and row.get("wc_cd"):
                cd = str(row["wc_cd"]).strip()
                if cd in seen or s.scalars(select(PdWorkcenter.wc_seq).where(PdWorkcenter.wc_cd == cd)).first() is not None:
                    errs.add("sheet1", i, "wc_cd", f"워크센터코드 {cd}가 이미 있습니다.")
                seen.add(cd)
            dept = s.get(DaDept, row.get("prod_dept_seq")) if row.get("prod_dept_seq") else None
            if row.get("prod_dept_seq") and (dept is None or dept.biz_unit_seq is None):
                errs.add("sheet1", i, "prod_dept_seq", "생산부서가 없거나 사업단위가 정해지지 않은 부서입니다.")
            if row.get("wc_kind") == outsource and not row.get("os_cust_seq"):
                errs.add("sheet1", i, "os_cust_seq", "사내외주 워크센터는 외주거래처가 필수입니다.")
            if row.get("field_wh_seq"):
                wh = s.get(DaWh, row["field_wh_seq"])
                if wh is None or wh.wh_type != field_wh_type:
                    errs.add("sheet1", i, "field_wh_seq", "현장창고는 창고종류가 현장창고인 창고만 고를 수 있습니다.")

        def after_apply(wc: PdWorkcenter, row: dict, i: int) -> None:
            dept = s.get(DaDept, wc.prod_dept_seq)
            wc.biz_unit_seq = dept.biz_unit_seq
            if wc.wc_kind != outsource:
                wc.os_cust_seq = None  # 외주거래처는 사내외주일 때만

        def before_delete(wc: PdWorkcenter, i: int) -> None:
            used = used_in(s, "wc_seq", wc.wc_seq)
            if used:
                raise Conflict(f"워크센터 {wc.wc_cd}은(는) {used}에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            enqueue_deleted(s, "workcenters", wc.wc_cd, {"wc_cd": wc.wc_cd}, src=("pd_workcenter", wc.wc_seq))
            delete_workcenter_cost_center(s, wc)

        saved = save_rows(s, PdWorkcenter, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["wc_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        for wc in saved:
            sync_workcenter_cost_center(s, wc, before.get(wc.wc_seq))
        s.flush()
        for wc in saved:
            enqueue_workcenter(s, wc)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
