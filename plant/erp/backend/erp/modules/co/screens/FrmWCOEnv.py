"""환경설정(원가) (ERP 06 5.1절, 3.1절) — 값을 고치는 설정 화면.

- 시트: 환경설정명, 환경설정값, 설명. 3.1절의 14개 행(`co_env`, 그룹 `환경설정`)이 들어 있고 화면에서 더하거나 지우지 못한다.
  원가계산체계 값(그룹 `원가계산체계`)은 원가계산체계정의 화면이 다룬다.
- 값의 입력 형태는 행마다 다르다(규격 2.6절 `type_from`): 체크 → check, 숫자 → text(검사는 서버), 콤보 → select, 계정 → select(계정과목 이름).
- 저장: 형식 검사는 `master_services.normalize_env`(`value_type`별). 원가 재시작월은 결산 실행이 있으면 마지막 결산 뒤로만 옮길 수 있다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Forbidden
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ..master_services import ENV_GROUP, account_names, check_env_change, env_choices, normalize_env
from ..models import CoEnv

COLS = [
    F("company_seq", "법인", "int", hidden=True, readonly=True),
    F("env_key", "환경설정", hidden=True),
    F("env_name", "환경설정명", readonly=True, width=330),
    F("env_value", "환경설정값", width=170, type_from="cell_type", options_from="cell_options"),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("remark", "설명", readonly=True, width=360),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]

CELL = {"체크": "check", "숫자": "text", "콤보": "select", "계정": "select"}


def env_cell_of(s, row: CoEnv) -> tuple[str, list[dict] | None]:
    t = CELL.get(row.value_type, "text")
    if row.value_type == "콤보":
        return "select", [{"value": c, "label": c or "(없음)"} for c in env_choices(s, row.env_key)]
    if row.value_type == "계정":
        return "select", [{"value": n, "label": n} for n in account_names(s)]
    if row.env_key == "ALLOC_DECIMAL":
        return "int", None
    return t, None


@screen("FrmWCOEnv")
class EnvScreen(Screen):
    name = "환경설정(원가)"
    kind = "설정"
    buttons = ["query", "save"]
    sheets = [Sheet(id="env", label="환경설정(원가)", key=["env_key"], columns=COLS, row_add=False, row_delete=False)]
    change_log = ChangeLog(tables=["co_env"], key="company_seq")  # 변경 기록의 행 키가 `법인,환경설정키`라 법인으로 찾는다(원가계산체계 값의 변경도 함께 보인다)

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for e in s.scalars(select(CoEnv).where(CoEnv.env_group == ENV_GROUP).order_by(CoEnv.env_key)):
            r = {c.name: getattr(e, c.name, None) for c in COLS}
            r["cell_type"], r["cell_options"] = env_cell_of(s, e)
            rows.append(r)
        order = {k: i for i, k in enumerate(_ORDER)}
        rows.sort(key=lambda r: order.get(r["env_key"], 99))
        return {"head": None, "sheets": {"env": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changed = 0
        for i, r in enumerate(sheets.get("env", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Forbidden("환경설정(원가) 항목은 화면에서 더하거나 지울 수 없습니다. 값만 고칩니다.")
            if st != "U":
                continue
            e = s.get(CoEnv, (ctx.user.company_seq, r.get("env_key")))
            if e is None or e.env_group != ENV_GROUP:
                errs.add("env", i, "env_key", "환경설정(원가) 항목이 아닙니다. 다시 조회하십시오.")
                continue
            check_updated_at(e, r.get("updated_at"))
            try:
                new = normalize_env(s, e, r.get("env_value"))
            except ValueError as ex:
                errs.add("env", i, "env_value", f"{e.env_name}: {ex}")
                continue
            if new != (e.env_value or ""):
                check_env_change(s, e, new)
                e.env_value = new
                changed += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({changed}건)." if changed else "바뀐 내용이 없습니다."}


# 3.1절 표의 순서(seed가 넣은 키)
_ORDER = ["ALLOC_DECIMAL", "MFG_USE", "CC_WC_ONE_TO_N", "AUTO_BASIS", "ETC_OUT_PRICE", "ETC_SLIP_GROUP", "COGS_SLIP_BY_DEPT",
          "SGA_USE", "PJT_COST_ELEM_SPLIT", "COST_RESTART_YM", "CC_NAME_BASIS", "UNIT_ALLOC_DEFAULT", "DAILY_PROVISIONAL",
          "WIP_TRANSFER_ACCT"]
