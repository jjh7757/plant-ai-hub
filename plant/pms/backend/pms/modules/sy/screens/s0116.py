"""01-16 시스템 설정 (설계서 01 5.16절, 3.5절, 6.4절) — 왼쪽 묶음 + 오른쪽 설정 표.

- 왼쪽 시트 `groups`(`select_query`): 설정 묶음(`config_group`) 목록. 일반·로그인·비밀번호·조직·사용자·알림·메일·엑셀 다운로드·연동·기록 보관 순,
  그 밖의 묶음(02~06 문서가 넣은 키)은 그 뒤에 이름 순이다. 행을 고르면 `key={config_group}`으로 오른쪽 `configs`만 준다.
- 오른쪽 시트 `configs`: 설정명·키(회색)·값·형식(회색)·설명(회색)·최종 수정자(회색)·최종 수정일시(회색). **값 칸의 셀은 형식에 따라 다르다**
  (`type_from` = `cell_type`: 숫자 `int`, 글 `text`, 시각 `text`, 예아니오 `check`("1"/"0"), 비밀 `text`). 값은 늘 문자열로 오간다.
- 비밀(`01.nt.smtp_password`): 값이 있으면 `SECRET_MASK`(●●●●●●●●)로 보이고 **새로 넣을 때만 바뀐다**. 마스크 그대로이거나 비우고 저장하면 바꾸지 않는다.
  새 값은 응답·감사 기록 어디에도 나가지 않는다(감사 기록에는 `변경됨`만).
- 저장: 값 검사(숫자 범위·시각 형식·예아니오)는 `services.set_config`가 한다. 바뀐 설정마다 감사 기록 `시스템설정변경`(키가 대상, 변경 전·후 값. 비밀은 `변경됨`).
  바꾼 값은 다음 요청부터 적용된다(`config()`가 요청마다 DB를 읽는다). 비밀번호 정책은 다음 비밀번호 변경부터 적용된다.
- 버튼 `SMTP 시험`: 저장된 설정값으로 누른 사람의 이메일에 시험 메일을 보낸다. SMTP 서버(`01.nt.smtp_host`)가 비어 있으면 기록 메일러로 보낸 것으로 답한다.
- 시스템 관리자(`SYSADMIN`)만 연다(메뉴 `SET13`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, FieldError, Invalid, NotFound
from plant_common.screen import Action, F, Layout, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..admin import SECRET_MASK, check_config_value, config_cell, group_sort_key, send_test_mail
from ..models import SyConfig, SyUser
from ..services import audit, set_config

GROUP_COLS = [
    F("config_group", "묶음", readonly=True, width=200),
    F("cnt", "설정 수", "int", readonly=True, width=70),
]
CONFIG_COLS = [
    F("config_key", "키", readonly=True, width=190),
    F("config_name", "설정명", readonly=True, width=230),
    F("value", "값", type_from="cell_type", options_from="cell_options", width=220),
    F("value_type", "형식", readonly=True, width=70),
    F("description", "설명", readonly=True, width=300),
    F("updated_by_nm", "최종 수정자", readonly=True, width=90),
    F("updated_at", "최종 수정일시", "datetime", readonly=True, width=140),
    F("cell_type", "셀 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
]


@screen("01-16")
class ConfigScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET13"
    in_menu = True
    name = "시스템 설정"
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["groups"], left_width=240)
    sheets = [
        Sheet(id="groups", label="묶음", key=["config_group"], columns=GROUP_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="configs", label="설정", key=["config_key"], columns=CONFIG_COLS, editable=True, row_add=False, row_delete=False),
    ]
    actions = [Action(id="smtp_test", label="SMTP 시험", need="rw", scope="none")]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            counts: dict[str, int] = {}
            for g in s.scalars(select(SyConfig.config_group)):
                counts[g] = counts.get(g, 0) + 1
            rows = [{"config_group": g, "cnt": counts[g]} for g in sorted(counts, key=group_sort_key)]
            return {"head": None, "sheets": {"groups": {"rows": rows}}}
        group = str(key.get("config_group") or "")
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser))}
        rows = []
        for c in s.scalars(select(SyConfig).where(SyConfig.config_group == group).order_by(SyConfig.config_key)):
            cell = config_cell(c)
            rows.append({"config_key": c.config_key, "config_name": c.config_name, "value": cell["value"], "value_type": c.value_type,
                         "description": c.description, "updated_by_nm": names.get(c.updated_by) if c.updated_by else None,
                         "updated_at": c.updated_at, "cell_type": cell["cell_type"], "cell_options": cell["cell_options"]})
        return {"head": None, "sheets": {"configs": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changed = 0
        for i, r in enumerate(sheets.get("configs", [])):
            if r.get("_state") != "U":
                continue
            row = s.get(SyConfig, str(r.get("config_key") or ""))
            if row is None:
                raise NotFound("없는 설정 키가 있습니다. 다시 조회하십시오.")
            new = r.get("value")
            if row.value_type == "비밀":
                if new is None or str(new).strip() == "" or new == SECRET_MASK:
                    continue  # 새로 넣을 때만 바꾼다
                set_config(row.config_key, new, session=s)
                s.flush()
                audit("시스템설정변경", "sy_config", None, row.config_key, {"value": "변경됨"}, {"value": "변경됨"}, session=s)
                changed += 1
                continue
            before = config_cell(row)["value"]
            try:
                check_config_value(row, new)
                if before == ("" if new is None else str(new)):
                    continue
                set_config(row.config_key, new, session=s)
            except Invalid as e:
                errs.add("configs", i, "value", e.message)
                continue
            s.flush()
            audit("시스템설정변경", "sy_config", None, row.config_key, {"value": before}, {"value": config_cell(row)["value"]}, session=s)
            changed += 1
        errs.raise_if_any()
        group = None
        for r in sheets.get("configs", []):
            row = s.get(SyConfig, str(r.get("config_key") or ""))
            if row is not None:
                group = row.config_group
                break
        return {"key": {"config_group": group} if group else None,
                "message": f"저장했습니다. {changed}건 바꿨습니다." if changed else "바뀐 내용이 없습니다."}

    # ---------- SMTP 시험 ----------
    def action_smtp_test(self, ctx: ScreenContext, key, rows, params) -> dict:
        u = ctx.session.get(SyUser, ctx.user.user_seq)
        if not (u.email or "").strip():
            raise Invalid("내 이메일이 비어 있어 시험 메일을 보낼 곳이 없습니다.", [FieldError("params", None, "email", "이메일이 없습니다.")])
        how = send_test_mail(ctx.session, u.email.strip(), u.user_name)
        return {"message": f"{how} (받는 사람: {u.email.strip()})"}
