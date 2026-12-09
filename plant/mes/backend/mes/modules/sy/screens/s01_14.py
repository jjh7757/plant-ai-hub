"""01-14 환경설정 (MES 01 5.14절, 3.4절) — 왼쪽 노드 목록 + 오른쪽 값 시트인 설정 화면.

- 왼쪽 시트 `node`(`select_query`): 노드. 행을 고르면 `key={node_path}`, `from="node"`로 그 노드의 항목(`env`)을 준다.
  노드는 3.4절의 열두 개(운영공통, POP, 문서, 첨부, 알림, 연동, 기록 보관, 현장공정, POP실적·자재, 용접, 현장검사, 추적·데이터북)이고
  항목이 없어도 보인다. 다른 문서가 더한 노드는 뒤에 붙는다.
- 오른쪽 값 칸은 항목 형식(`value_type`)에 맞는 입력 칸이다(화면 정의 규격 2.6절 `type_from`·`options_from`): 체크 → 체크 상자,
  코드 → 같은 대분류의 선택, 선택지가 등록된 글 → 선택, 그 밖(숫자·시각·글·비밀) → 입력 칸. 값은 항목 형식에 맞아야 저장된다.
- 비밀 값(`secret`)은 조회 응답에 내보내지 않는다(설정되어 있으면 가림 글자만). 비워 두거나 가림 글자 그대로 저장하면 바뀌지 않고,
  새 값을 넣으면 암호화해 저장한다. 데이터 변경 기록에는 원문 대신 "변경됨"만 남긴다(`admin_services.set_env_secret`).
- 항목은 코드가 읽는 키라서 화면에서 더하거나 지울 수 없다(값만 고친다). 값의 변경은 데이터 변경 기록(`sy_env`의 자동 기록)에 남는다.
- [SMTP 시험]: 저장된 SMTP 설정(`nt.smtp_*`, `nt.mail_from`)으로 누른 사람의 이메일(작업자 이메일)에 시험 메일을 보낸다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, F, Layout, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...md.models import MdWorker
from ..admin_services import SECRET_MASK, env_cell, normalize_env_value, secret_is_set, send_smtp_test, set_env_secret
from .. import env_choices  # noqa: F401  선택형 키의 선택지 등록(import만으로 등록된다)
from ..models import SyEnv
from ._common import fill_audit

PID = "01-14"
NODES = ["운영공통", "POP", "문서", "첨부", "알림", "연동", "기록 보관", "현장공정", "POP실적·자재", "용접", "현장검사", "추적·데이터북"]

NODE_COLS = [
    F("node_path", "노드경로", hidden=True),
    F("node_name", "노드", readonly=True, width=220),
]
ENV_COLS = [
    F("env_seq", "환경설정", "int", hidden=True),
    F("env_name", "환경설정명", readonly=True, width=260),
    # 행마다 형식이 다른 값 칸(규격 2.6절): 종류는 cell_type, select의 선택지는 cell_options
    F("env_value", "환경설정값", width=220, type_from="cell_type", options_from="cell_options"),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("description", "설명", readonly=True, width=300),
    F("updated_by_nm", "최종 수정자", readonly=True, width=90),
    F("updated_at", "최종 수정일시", "datetime", readonly=True, width=140),
]


def _nodes(s) -> list[str]:
    found = [n for n in s.scalars(select(SyEnv.env_node).distinct())]
    return NODES + sorted(n for n in found if n not in NODES)


@screen(PID)
class EnvScreen(Screen):
    module = "sy"
    name = "환경설정"
    kind = "설정"
    buttons = ["query", "save"]
    actions = [Action(id="smtp_test", label="SMTP 시험", need="rw", scope="none",
                      ask="저장된 SMTP 설정으로 내 이메일에 시험 메일을 보냅니다. 계속하시겠습니까?")]
    layout = Layout(left=["node"], left_width=240)
    sheets = [
        Sheet(id="node", label="노드", key=["node_path"], columns=NODE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="env", label="환경설정", key=["env_seq"], columns=ENV_COLS, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"node": {"rows": [{"node_path": n, "node_name": n} for n in _nodes(s)]}}}
        node = str(key.get("node_path") or "")
        if node not in _nodes(s):
            raise NotFound("없는 노드입니다.")
        envs = list(s.scalars(select(SyEnv).where(SyEnv.env_node == node).order_by(SyEnv.sort_order, SyEnv.env_seq)))
        rows = []
        for e in envs:
            cell, opts = env_cell(s, e)
            value = (SECRET_MASK if secret_is_set(e) else "") if e.value_type == "secret" else e.env_value  # 비밀 값은 내보내지 않는다
            rows.append({"env_seq": e.env_seq, "env_name": e.env_name, "env_value": value, "cell_type": cell,
                         "cell_options": opts, "description": e.description})
        fill_audit(s, rows, envs)
        return {"head": None, "sheets": {"env": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("env", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("환경설정 항목은 화면에서 더하거나 지울 수 없습니다. 값만 고칩니다.")
            if st != "U":
                continue
            e = s.get(SyEnv, r.get("env_seq")) if r.get("env_seq") else None
            if e is None:
                errs.add("env", i, "env_seq", "없는 환경설정입니다. 다시 조회하십시오.")
                continue
            check_updated_at(e, r.get("updated_at"))
            if e.value_type == "secret":
                raw = r.get("env_value")
                if raw is None or str(raw).strip() in ("", SECRET_MASK):
                    continue  # 새로 넣을 때만 바뀐다
                if len(str(raw)) > 200:
                    errs.add("env", i, "env_value", f"{e.env_name}: 200자까지 넣을 수 있습니다.")
                    continue
                set_env_secret(s, e, str(raw))
                n += 1
                continue
            try:
                new = normalize_env_value(e, r.get("env_value"))
            except ValueError as ex:
                errs.add("env", i, "env_value", f"{e.env_name}: {ex}")
                continue
            if new != (e.env_value or ""):
                e.env_value = new
                n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- [SMTP 시험] ----------
    def action_smtp_test(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        w = s.get(MdWorker, ctx.user.emp_seq) if ctx.user.emp_seq else None
        if w is None or not (w.email or "").strip():
            raise Invalid("시험 메일을 받을 이메일이 없습니다. 작업자의 이메일을 먼저 넣으십시오.")
        return {"message": send_smtp_test(s, w.email.strip())}
