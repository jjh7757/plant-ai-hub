"""구매환경설정 (ERP 03 5.2절, 3.3절) — 값을 고치는 설정 화면.

- 조회: 3.3절의 키(`PU_…` 9개)만 보여 준다. 환경설정 값은 01의 `sy_env`(법인 전체 값)이라 조회조건의 사업단위는 화면의 첫 칸 관례로
  두었을 뿐 값을 가르지 않는다[자체]. 기본값 열은 3.3절의 기본값(seed가 넣은 값)이다.
- 저장: 값만 고친다(항목을 더하거나 지우지 않는다). 형식 검사는 01 환경설정(5.29절)과 같다(`normalize_env_value`).
  변경 이력은 `sy_env`의 변경 이력에 남는다. 쓰기 권한은 구매팀장(사용자 예외권한, 8.1절)만 갖는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Forbidden
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...hr.models import HrEmp
from ...sy.config_services import env_cell, normalize_env_value, register_env_choices
from ...sy.models import SyEnv, SyUser
from ..doc_common import KRW_MODES
from ..seed.s632_pu_env_jobs import ENV, NODE

DEFAULTS = {key: default for key, _name, _vt, default, _desc in ENV}  # 3.3절의 키와 기본값
register_env_choices("PU_KRW_ROUND", KRW_MODES)  # 절사 / 반올림 / 올림

COLS = [
    F("env_seq", "환경설정", "int", hidden=True),
    F("env_node", "구분", readonly=True, width=90),
    F("env_key", "설정키", readonly=True, width=190),
    F("env_name", "설정명", readonly=True, width=260),
    F("env_value", "설정값", width=160, type_from="cell_type", options_from="cell_options"),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("default_value", "기본값", readonly=True, width=90),
    F("description", "설명", readonly=True, width=300),
    F("updated_by_nm", "변경자", readonly=True, width=90),
    F("updated_at", "변경일시", "datetime", readonly=True, width=150),
]


@screen("FrmWPUEnv")
class EnvScreen(Screen):
    name = "구매환경설정"
    kind = "설정"
    buttons = ["query", "save"]
    cond = [F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit")]
    sheets = [Sheet(id="env", label="구매환경설정", key=["env_seq"], columns=COLS, row_add=False, row_delete=False)]
    change_log = ChangeLog(tables=["sy_env"], key="env_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_key.in_(list(DEFAULTS))))}
        rows = []
        for k, _name, _vt, _default, _desc in ENV:
            e = envs.get(k)
            if e is None:
                continue
            r = {c.name: getattr(e, c.name, None) for c in COLS}
            r["env_node"] = NODE
            r["cell_type"], r["cell_options"] = env_cell(s, e)
            r["default_value"] = DEFAULTS[k]
            r["updated_by_nm"] = _user_name(s, e.updated_by)
            rows.append(r)
        return {"head": None, "sheets": {"env": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changed = 0
        for i, r in enumerate(sheets.get("env", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Forbidden("구매환경설정 항목은 화면에서 더하거나 지울 수 없습니다. 값만 고칩니다.")
            if st != "U":
                continue
            e = s.get(SyEnv, r.get("env_seq"))
            if e is None or e.env_key not in DEFAULTS:
                errs.add("env", i, "env_seq", "구매환경설정 항목이 아닙니다. 다시 조회하십시오.")
                continue
            check_updated_at(e, r.get("updated_at"))
            try:
                new = normalize_env_value(e, r.get("env_value"))
            except ValueError as ex:
                errs.add("env", i, "env_value", f"{e.env_name}: {ex}")
                continue
            if new != (e.env_value or ""):
                e.env_value = new
                changed += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({changed}건)." if changed else "바뀐 내용이 없습니다."}


def _user_name(s, user_seq: int | None) -> str | None:
    u = s.get(SyUser, user_seq) if user_seq else None
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id
