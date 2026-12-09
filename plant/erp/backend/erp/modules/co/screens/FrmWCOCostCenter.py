"""코스트센터등록 (ERP 06 5.3절, 3.3절, 4.5절) — 시트만 있는 입력 화면. 원가 담당이 분류·비용구분 등을 고치는 곳이다.

- 코스트센터는 원천(부서·WorkCenter·프로젝트)에서 `co.services.cost_center_process`로 만들어지고 바뀐다. 이 화면이 직접 만드는 것은
  유형 `수기입력`뿐이다.
- 규칙(5.3절)
  ① 유형이 부서·WorkCenter·프로젝트인 행은 이름·원천·사업단위·책임부서를 고칠 수 없다(원천이 정한다). 분류·비용구분·책임자·비고·사용여부만 고친다.
     원천 저장이 분류·비용구분·책임자를 덮어쓰지 않는 것은 `services.cost_center_process`(변경)가 지킨다(4.5절 "변경").
  ② 전표·원가 집계·배부에 쓰인 코스트센터는 지우지 못하고 사용중지로 바꾼다. 원천이 있는 행은 화면에서 지우지 않는다(원천이 지울 때 06 처리가 한다).
  ③ 프로젝트 활동센터를 완료·중단 때 사용중지로 바꾸는 것은 결산 단계(다음 묶음)가 한다.
- 4.5절 "마감": 원가 마감된 달에 쓰인 코스트센터의 분류는 바꿀 수 없다(`services.cost_center_class_locked`).
- 코스트센터코드는 설계서 5.3절 시트에 없지만 6.2절의 고유 키라 열로 둔다. 비워 두면 `CC00001` 꼴로 붙인다 [자체].
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import or_, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from erp.modules.da.models import DaBizUnit, DaDept
from erp.modules.pd.models import PdWorkcenter
from erp.modules.pj.models import PjProject

from ....lookups import fill_help
from .. import services
from ..master_services import SOURCE_KINDS, acc_unit_of_biz_unit, cost_center_in_use, next_cc_code
from ..models import CoCostCenter

COLS = [
    F("cc_seq", "코스트센터", "int", hidden=True),
    F("cc_code", "코스트센터코드", key_edit=True, width=100),
    F("cc_name", "코스트센터명", required=True, width=160),
    F("cc_class", "코스트센터분류", "code", major="8001", required=True, width=110),
    F("resp_emp_seq", "책임자", "help", help="emp", width=110),
    F("resp_dept_seq", "책임부서", "help", help="dept", width=130),
    F("cost_type", "비용구분", "code", major="3001", required=True, width=70),
    F("remark", "비고", width=160),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, width=120),
    F("acc_unit_seq", "회계단위", "help", help="acc_unit", readonly=True, width=110),
    F("cc_kind", "코스트센터유형", "code", major="8002", readonly=True, width=100),
    F("src_nm", "원천", readonly=True, width=140),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 원천이 정하는 칸(①): 원천이 있는 행에서 값이 달라지면 거절한다
SOURCE_LOCKED = {"cc_name": "코스트센터명", "biz_unit_seq": "사업단위", "resp_dept_seq": "책임부서"}


def _source_names(s) -> dict[tuple[str, int], str]:
    out: dict[tuple[str, int], str] = {}
    for seq, name in s.execute(select(DaDept.dept_seq, DaDept.dept_name)):
        out[("부서", seq)] = name
    for seq, name in s.execute(select(PdWorkcenter.wc_seq, PdWorkcenter.wc_name)):
        out[("WorkCenter", seq)] = name
    for seq, no in s.execute(select(PjProject.pjt_seq, PjProject.pjt_no).where(PjProject.is_current == True)):  # noqa: E712
        out[("프로젝트", seq)] = no
    return out


def _source_of(cc: CoCostCenter) -> tuple[str, int] | None:
    if cc.src_dept_seq:
        return "부서", cc.src_dept_seq
    if cc.src_wc_seq:
        return "WorkCenter", cc.src_wc_seq
    if cc.src_pjt_seq:
        return "프로젝트", cc.src_pjt_seq
    return None


@screen("FrmWCOCostCenter")
class CostCenterScreen(Screen):
    name = "코스트센터등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    cond = [
        F("cc_text", "코스트센터"),
        F("cc_class", "코스트센터분류", "code", major="8001"),
        F("cc_kind", "코스트센터유형", "code", major="8002"),
        F("cost_type", "비용구분", "code", major="3001"),
        F("resp_emp_seq", "책임자", "help", help="emp"),
        F("reg_from", "등록일(부터)", "date"),
        F("reg_to", "등록일(까지)", "date"),
    ]
    sheets = [Sheet(id="sheet1", label="코스트센터", key=["cc_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["co_cost_center"], key="cc_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(CoCostCenter).order_by(CoCostCenter.cc_code)
        if cond.get("cc_text"):
            t = cond["cc_text"].strip()
            q = q.where(or_(CoCostCenter.cc_code.contains(t), CoCostCenter.cc_name.contains(t)))
        for f in ("cc_class", "cc_kind", "cost_type", "resp_emp_seq"):
            if cond.get(f):
                q = q.where(getattr(CoCostCenter, f) == cond[f])
        if cond.get("reg_from"):
            q = q.where(CoCostCenter.created_at >= datetime.combine(cond["reg_from"], time.min))
        if cond.get("reg_to"):
            q = q.where(CoCostCenter.created_at <= datetime.combine(cond["reg_to"], time.max))
        names = _source_names(s)
        rows = []
        for cc in s.scalars(q):
            r = {c.name: getattr(cc, c.name, None) for c in COLS if c.name != "src_nm"}
            src = _source_of(cc)
            r["src_nm"] = f"{src[0]} {names.get(src, '')}".strip() if src else None
            rows.append(r)
        for f, kind in (("resp_emp_seq", "emp"), ("resp_dept_seq", "dept"), ("biz_unit_seq", "biz_unit"), ("acc_unit_seq", "acc_unit")):
            fill_help(s, rows, f, kind)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        manual = code("8002", "수기입력", session=s)
        src_codes = {code("8002", k, session=s) for k in SOURCE_KINDS}
        errs = Errors()
        deleted = deactivated = 0
        cur: dict[int, CoCostCenter] = {}
        for i, row in enumerate(rows):
            cc = s.get(CoCostCenter, row.get("cc_seq")) if row.get("_state") in ("U", "D") and row.get("cc_seq") else None
            if cc is not None:
                cur[i] = cc
            elif row.get("_state") in ("U", "D"):
                errs.add("sheet1", i, "cc_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
        errs.raise_if_any()

        # 지우기: 원천이 있으면 거절, 쓰인 코스트센터는 사용중지로(규칙 ②)
        for i, row in enumerate(rows):
            if row.get("_state") != "D":
                continue
            cc = cur[i]
            if cc.cc_kind in src_codes:
                errs.add("sheet1", i, "cc_seq", f"{cc.cc_name}은(는) 원천({_source_of(cc)[0]})이 있는 코스트센터라 화면에서 지우지 못합니다. 사용여부를 끄십시오.")
            elif cost_center_in_use(s, cc.cc_seq):
                cc.use_yn = False
                deactivated += 1
            else:
                s.delete(cc)
                deleted += 1
        # 규칙 ①: 원천이 정하는 칸이 달라졌으면 거절한다
        for i, row in enumerate(rows):
            cc = cur.get(i)
            if row.get("_state") == "U" and cc.cc_kind in src_codes:
                for f, label in SOURCE_LOCKED.items():
                    if row.get(f) != getattr(cc, f):
                        errs.add("sheet1", i, f, f"{label}은(는) 원천({_source_of(cc)[0]})이 정하는 값이라 고칠 수 없습니다.")
        errs.raise_if_any()

        def validate(row: dict, i: int, e: Errors) -> None:
            if row.get("_state") == "A":
                cd = (row.get("cc_code") or "").strip()
                if cd and s.scalars(select(CoCostCenter.cc_seq).where(CoCostCenter.cc_code == cd)).first() is not None:
                    e.add("sheet1", i, "cc_code", f"코스트센터코드 {cd}이(가) 이미 있습니다.")
            cc = cur.get(i)
            if cc is None or cc.cc_kind not in src_codes:
                bu = s.get(DaBizUnit, row.get("biz_unit_seq")) if row.get("biz_unit_seq") else None
                if row.get("biz_unit_seq") and (bu is None or not bu.acc_unit_seq):
                    e.add("sheet1", i, "biz_unit_seq", "회계단위가 정해지지 않은 사업단위입니다.")
            if cc is not None and row.get("cc_class") != cc.cc_class and services.cost_center_class_locked(s, cc.cc_seq):
                raise Conflict(f"{cc.cc_name}은(는) 원가 마감된 달에 쓰여 코스트센터분류를 바꿀 수 없습니다.")

        def after_apply(cc: CoCostCenter, row: dict, i: int) -> None:
            if row.get("_state") == "A":
                cc.cc_kind = manual
                cc.cc_code = (row.get("cc_code") or "").strip() or next_cc_code(s)
                s.add(cc)  # 같은 저장 안의 다음 새 행이 번호를 겹쳐 받지 않게 먼저 올린다
                s.flush()
            if cc.cc_kind not in src_codes:
                cc.acc_unit_seq = acc_unit_of_biz_unit(s, cc.biz_unit_seq)

        # 원천이 정하는 칸은 apply가 건드리지 않게 뺀다. 지운 행은 상태를 비워 행 번호를 유지한다
        passed = []
        for i, r in enumerate(rows):
            if r.get("_state") == "D":
                r = {**r, "_state": None}
            elif cur.get(i) is not None and cur[i].cc_kind in src_codes:
                r = {k: v for k, v in r.items() if k not in SOURCE_LOCKED}
            passed.append(r)
        saved = save_rows(s, CoCostCenter, passed, parent={}, fields=COLS, block="sheet1", serl=None, key=["cc_seq"],
                          validate=validate, after_apply=after_apply)
        s.flush()
        parts = [f"저장했습니다({len(saved)}건)."]
        if deleted:
            parts.append(f"지운 것 {deleted}건.")
        if deactivated:
            parts.append(f"쓰인 코스트센터 {deactivated}건은 지우지 않고 사용중지로 바꿨습니다.")
        return {"key": None, "message": " ".join(parts)}
