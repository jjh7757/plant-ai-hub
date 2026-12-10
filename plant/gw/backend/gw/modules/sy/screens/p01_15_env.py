"""01-15 환경설정 (그룹웨어 01 5.15절, 3.4절) — 왼쪽 노드 트리 + 오른쪽 값 시트인 설정 화면(견본: ERP 환경설정).

- 왼쪽 트리 `node`: 운영공통·계정·조직도·대시보드·첨부·알림·연동·양식·결재선(02)·결재문서(03)·ERP 연동(04). 노드는 `sy_env.env_node`의 값이고
  항목이 없는 노드도 트리에는 보인다. 목록에 없는 새 노드는 뒤에 붙는다.
- 오른쪽 시트 `env`: 환경설정명·설명·최종 수정자·일시는 회색이고 값만 고친다. 값 칸은 항목 형식(체크·숫자·글·코드·시각·비밀)에 맞는 입력 칸이다
  (규격 2.6절 `type_from`). 항목은 코드가 읽는 키라 더하거나 지울 수 없다(409).
- 값은 `sys_services.normalize_env`가 형식과 범위를 검사하고(틀리면 422 `env_value`), 저장은 `env_set`이 한다.
- 비밀 값(`secret`)은 가림 글자(`********`)로만 보이고 암호문도 내보내지 않는다. 가림 글자 그대로 오면 바꾸지 않고, 새 글자를 넣으면 암호화해 저장한다.
  변경 기록에는 "변경됨"만 남는다(`install_secret_redaction`).
- [SMTP 시험]: 누른 사람의 이메일로 시험 메일을 한 통 보낸다. 1차에는 메일 서버가 없어 메일러는 기록 메일러이고, `nt.smtp_enabled`가 꺼져 있으면
  상태가 `기록만`이다(7.12절). 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, ChangeLog, F, Layout, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...og.models import OgEmp
from ..models import SyEnv, SyUser
from ..services import code_name, env_set
from ..sys_services import ENV_NODES, SECRET_MASK, env_cell, env_display, normalize_env

NODE_COLS = [
    F("node_path", "노드경로", hidden=True),
    F("node_name", "환경설정 트리", readonly=True, width=240),
]
ENV_COLS = [
    F("env_seq", "환경설정", "int", hidden=True),
    F("env_name", "환경설정명", readonly=True, width=260),
    # 행마다 종류가 다른 값 칸(규격 2.6절): 종류는 cell_type, 선택지는 cell_options
    F("env_value", "환경설정값", width=220, type_from="cell_type", options_from="cell_options"),
    F("description", "설명", readonly=True, width=300),
    F("updated_by_nm", "최종 수정자", readonly=True, width=90),
    F("updated_at", "최종 수정일시", "datetime", readonly=True, width=140),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("value_type", "형식", hidden=True, readonly=True),
    F("env_key", "키", hidden=True, readonly=True),
]


def node_rows(s) -> list[dict]:
    """왼쪽 트리: 5.15절의 노드 순서, 그 밖의 노드는 뒤에."""
    have = list(dict.fromkeys(s.scalars(select(SyEnv.env_node).order_by(SyEnv.env_seq))))
    names = ENV_NODES + [n for n in have if n not in ENV_NODES]
    return [{"node_path": n, "node_name": n} for n in names]


def _who(s, seq: int | None, cache: dict) -> str | None:
    if seq is None:
        return None
    if seq not in cache:
        u = s.get(SyUser, seq)
        e = s.get(OgEmp, u.emp_seq) if u and u.emp_seq else None
        cache[seq] = e.emp_name if e else (u.user_id if u else None)
    return cache[seq]


@screen("01-15")
class EnvScreen(Screen):
    module = "sy"
    name = "환경설정"
    kind = "설정"
    buttons = ["query", "save"]
    layout = Layout(left=["node"], left_width=240)
    change_log = ChangeLog(tables=["sy_env"], key="env_seq")
    sheets = [
        Sheet(id="node", label="환경설정 트리", key=["node_path"], columns=NODE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="env", label="환경설정", key=["env_seq"], columns=ENV_COLS, row_add=False, row_delete=False),
    ]
    actions = [Action(id="smtp_test", label="SMTP 시험", need="rw", scope="none",
                      ask="저장된 설정으로 내 이메일 주소에 시험 메일을 보냅니다. 계속하시겠습니까?")]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        nodes = node_rows(s)
        if not key:
            return {"head": None, "sheets": {"node": {"rows": nodes}}}
        path = str(key.get("node_path") or "")
        if not any(n["node_path"] == path for n in nodes):
            raise NotFound("없는 노드입니다.")
        who: dict = {}
        rows = []
        for e in s.scalars(select(SyEnv).where(SyEnv.env_node == path).order_by(SyEnv.sort_order, SyEnv.env_seq)):
            cell, opts = env_cell(s, e)
            rows.append({"env_seq": e.env_seq, "env_name": e.env_name, "env_value": env_display(e), "description": e.description,
                         "updated_by_nm": _who(s, e.updated_by, who), "updated_at": e.updated_at, "cell_type": cell,
                         "cell_options": opts, "value_type": e.value_type, "env_key": e.env_key})
        return {"head": None, "sheets": {"env": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        changed = 0
        for i, r in enumerate(sheets.get("env", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("환경설정 항목은 화면에서 더하거나 지울 수 없습니다. 값만 고칩니다.")
            if st != "U":
                continue
            e = s.get(SyEnv, r.get("env_seq"))
            if e is None:
                errs.add("env", i, "env_seq", "없는 환경설정입니다. 다시 조회하십시오.")
                continue
            check_updated_at(e, r.get("updated_at"))
            raw = r.get("env_value")
            if e.value_type == "secret" and (raw is None or raw == SECRET_MASK):
                continue  # 가림 글자 그대로면 바꾸지 않는다("새로 넣을 때만 바뀐다")
            try:
                new = normalize_env(e, raw, session=s)
            except ValueError as ex:
                errs.add("env", i, "env_value", f"{e.env_name}: {ex}")
                continue
            if e.value_type == "secret" or new != (e.env_value or ""):
                try:
                    env_set(e.env_key, new, session=s)
                except Invalid as ex:  # env_set의 형식 검사에 한 번 더 걸리면(이중 장치)
                    errs.add("env", i, "env_value", ex.message)
                    continue
                changed += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({changed}건)." if changed else "바뀐 내용이 없습니다."}

    # ------------------------------------------------------------ SMTP 시험
    def action_smtp_test(self, ctx: ScreenContext, key, rows, params) -> dict:
        from ...nt.mailing import send_secret_mail
        from ...nt.models import NtMail
        from ..services import env

        s = ctx.session
        u = s.get(SyUser, ctx.user.user_seq)
        e = s.get(OgEmp, u.emp_seq) if u is not None and u.emp_seq else None
        to = (e.email or "").strip() if e is not None else ""
        if not to:
            raise Conflict("시험 메일을 받을 이메일 주소가 없습니다(내 사원 정보에 이메일이 있어야 합니다).")
        company = env("sy.company_name", "그룹웨어", session=s) or "그룹웨어"
        host = env("nt.smtp_host", "", session=s) or "(미설정)"
        mail_seq = send_secret_mail("SY-SMTP-TEST", u.user_seq, to, f"[{company}] SMTP 시험 메일",
                                    f"SMTP 시험 메일입니다. 이 메일이 보이면 설정이 맞는 것입니다.\n서버: {host}", session=s)
        m = s.get(NtMail, mail_seq)
        status = code_name(m.status, session=s) if m else "알 수 없음"
        msg = f"시험 메일을 보냈습니다(상태: {status})."
        if status == "기록만":
            msg += " 메일 발송 사용이 꺼져 있거나 1차에는 메일 서버가 없어 기록만 남겼습니다."
        return {"message": msg, "result": {"status": status}}
