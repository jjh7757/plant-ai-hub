"""01-19 연동계정등록 (그룹웨어 01 5.19절) — 입력 화면(시트만 + [키 이력] 탭) + 인증키 버튼.

- 시트: 상대시스템★, 연동방향★, 계정ID★, 인증키(끝 4자리), 키 상태, 상대주소(보냄이면 ★), 허용 인터페이스★, 유효시작일·종료일,
  사용여부, 발급자·발급일시·최종사용일시·옛 키 겹침 끝(회색). 계정 행의 값만 저장한다(키 칸은 버튼으로만 바뀐다).
- 버튼 [인증키발급](받음 행), [재발급](받음 행, 겹침 시간 0~60분), [인증키입력](보냄 행), [키폐기]. 기능권한 `IF.KEY.MANAGE`가 있어야
  보이고 서버도 거절한다(7.14절). 누르기 전에 [인증번호받기]로 받은 2단계 인증번호(재확인)와 사유가 있어야 한다.
  [인증번호받기]는 5.19절 표에 없는 버튼이다: 재확인 인증번호를 메일로 보내는 데 필요하다(고른 방식은 구현 보고서).
- 키 원문은 [인증키발급]·[재발급] 응답의 `show`로 한 번만 나간다. 조회 응답에는 끝 4자리뿐이다(해시·암호문 칸은 정의에 없다).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Errors, Invalid
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ...sy.models import SyUser
from ...sy.services import account_log, env_int
from .. import keys
from ..models import IfAccount, IfKeyHistory
from ..services import INTERFACE_NAMES

GW_IF = list(INTERFACE_NAMES)

COLS = [
    F("acct_seq", "연동계정", "int", hidden=True),
    F("peer_system", "상대시스템", "code", major="1516", required=True, key_edit=True, width=90),
    F("direction", "연동방향", "code", major="1515", required=True, key_edit=True, width=80),
    F("account_id", "계정ID", required=True, key_edit=True, width=130),
    F("key_hint", "인증키", readonly=True, width=70),
    F("key_status", "키 상태", readonly=True, width=70),
    F("base_url", "상대주소", width=200),
    F("allowed_if", "허용 인터페이스", "multi", required=True, width=260,
      options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
    F("valid_from", "유효시작일", "date", width=100),
    F("valid_to", "유효종료일", "date", width=100),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("issued_by_nm", "발급자", readonly=True, width=90),
    F("issued_at", "발급일시", "datetime", readonly=True, width=140),
    F("last_used_at", "최종사용일시", "datetime", readonly=True, width=140),
    F("prev_valid_until", "옛 키 겹침 끝", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 조회가 내는 칸: 정의에 있는 칸뿐이다(key_hash·sig_key_enc·key_enc·prev_*_enc는 어디에도 없다)
SAFE_FIELDS = [c.name for c in COLS if c.name != "issued_by_nm"] + ["issued_by"]

HIST_COLS = [
    F("hist_seq", "이력", "int", hidden=True),
    F("op_at", "일시", "datetime", readonly=True, width=140),
    F("op_kind", "조작", "code", major="1530", readonly=True, width=70),
    F("key_hint", "끝 4자리", readonly=True, width=70),
    F("op_by_nm", "한 사람", readonly=True, width=100),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("reason", "사유", readonly=True, width=260),
    F("overlap_min", "겹침(분)", "int", readonly=True, width=70),
]

REASON = F("reason", "사유", required=True)
MFA = F("mfa_code", "2단계 인증번호", "password", required=True)
KEY_ACTION = dict(need="rw", scope="rows", action_cd="IF.KEY.MANAGE")


@screen("01-19")
class AccountScreen(Screen):
    module = "if"
    name = "연동계정등록"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [
        F("peer_system", "상대시스템", "code", major="1516"),
        F("direction", "연동방향", "code", major="1515"),
        F("with_revoked", "폐기 포함", "check"),
    ]
    tabs = [Tab(id="t_acct", label="연동 계정", blocks=["sheet1"]), Tab(id="t_hist", label="키 이력", blocks=["history"])]
    sheets = [
        Sheet(id="sheet1", label="연동 계정", key=["acct_seq"], columns=COLS, row_delete=False, select_query=True),
        Sheet(id="history", label="키 이력", key=["hist_seq"], columns=HIST_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="send_code", label="인증번호받기", need="rw", scope="none", action_cd="IF.KEY.MANAGE",
               ask="인증키 조작 전 확인용 2단계 인증번호를 내 메일로 보냅니다."),
        Action(id="issue_key", label="인증키발급", ask="받음 계정의 인증키를 만듭니다. 키는 지금 한 번만 보입니다.",
               params=[REASON, MFA], **KEY_ACTION),
        Action(id="reissue_key", label="재발급",
               ask="새 키를 만듭니다. 겹침 시간 동안은 옛 키로 서명한 요청도 받고, 0분이면 옛 키를 바로 버립니다.",
               params=[F("overlap_min", "겹침 시간(분, 0~60)", "int", default=keys.DEFAULT_OVERLAP_MIN), REASON, MFA],
               **KEY_ACTION),
        Action(id="input_key", label="인증키입력", params=[F("auth_key", "인증키", "password", required=True), REASON, MFA],
               **KEY_ACTION),
        Action(id="revoke_key", label="키폐기", ask="인증키를 폐기합니다. 이 계정의 받는 호출은 401이 되고 보내는 건은 실패로 멈춥니다. 계속하시겠습니까?",
               params=[REASON, MFA], **KEY_ACTION),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:  # 계정 행을 고르면 그 계정의 키 이력만(위 시트 → 아래 시트)
            q = select(IfKeyHistory).where(IfKeyHistory.acct_seq == int(key.get("acct_seq") or 0)).order_by(
                IfKeyHistory.op_at.desc(), IfKeyHistory.hist_seq.desc())
            hist = list(s.scalars(q))
            users = self._users(s, {h.op_by for h in hist if h.op_by})
            rows = [{**{c.name: getattr(h, c.name, None) for c in HIST_COLS if c.name != "op_by_nm"},
                     "op_by_nm": users.get(h.op_by, "SYSTEM" if h.op_by is None else None)} for h in hist]
            return {"head": None, "sheets": {"history": {"rows": rows}}}
        q = select(IfAccount).order_by(IfAccount.peer_system, IfAccount.direction, IfAccount.account_id)
        for f in ("peer_system", "direction"):
            if cond.get(f):
                q = q.where(getattr(IfAccount, f) == cond[f])
        if not cond.get("with_revoked"):
            q = q.where(IfAccount.key_status != "폐기")
        accts = list(s.scalars(q))
        users = self._users(s, {a.issued_by for a in accts if a.issued_by})
        rows = []
        for a in accts:
            d = {n: getattr(a, n, None) for n in SAFE_FIELDS}
            d["issued_by_nm"] = users.get(a.issued_by)
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}, "history": {"rows": []}}}

    @staticmethod
    def _users(s, seqs: set) -> dict:
        if not seqs:
            return {}
        return {u.user_seq: u.user_id for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(seqs)))}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        days = env_int("if.key_valid_days", 365, session=s)

        def kinds(row: dict) -> tuple[str | None, str | None]:
            if row.get("_state") == "U":
                obj = s.get(IfAccount, row.get("acct_seq"))
                if obj is not None:  # 상대시스템·방향은 새 행에서만 정한다(key_edit)
                    return code_name(obj.peer_system), code_name(obj.direction)
            return code_name(row.get("peer_system")), code_name(row.get("direction"))

        def validate(row: dict, i: int, errs: Errors) -> None:
            _, direction = kinds(row)
            if row.get("_state") == "A" and row.get("account_id"):
                if s.scalars(select(IfAccount).where(IfAccount.account_id == row["account_id"])).first() is not None:
                    errs.add("sheet1", i, "account_id", f"계정ID {row['account_id']}가 이미 있습니다.")
            url = (row.get("base_url") or "").strip()
            if direction == "보냄" and not url:
                errs.add("sheet1", i, "base_url", "보냄 계정은 상대주소가 필수입니다.")
            if url and not url.lower().startswith(("http://", "https://")):
                errs.add("sheet1", i, "base_url", "상대주소는 http:// 또는 https://로 시작해야 합니다.")
            items = [x.strip().upper() for x in (row.get("allowed_if") or "").split(",") if x.strip()]
            bad = [x for x in items if x not in GW_IF]
            if bad:
                errs.add("sheet1", i, "allowed_if", f"그룹웨어의 인터페이스가 아닙니다: {', '.join(bad)}")
            elif not items:
                errs.add("sheet1", i, "allowed_if", "허용 인터페이스는 하나 이상 있어야 합니다.")
            else:
                row["allowed_if"] = ",".join(dict.fromkeys(items))
            if row.get("_state") == "A":  # 유효기간 기본값: 오늘부터 `if.key_valid_days`일(3.4절)
                row["valid_from"] = row.get("valid_from") or clock.today()
                row["valid_to"] = row.get("valid_to") or clock.today() + timedelta(days=days)
            vf, vt = row.get("valid_from"), row.get("valid_to")
            if vf and vt and vt < vf:
                errs.add("sheet1", i, "valid_to", "유효종료일은 유효시작일보다 빠를 수 없습니다.")

        saved = save_rows(s, IfAccount, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["acct_seq"],
                          validate=validate)
        by = {r["acct_seq"]: r for r in rows if r.get("_state") == "U"}
        for a in saved:
            a.key_status = a.key_status or "없음"
            account_log(s, "수정" if a.acct_seq in by else "생성", a.acct_seq,
                        {"work": "연동계정저장", "account_id": a.account_id, "use_yn": a.use_yn,
                         "allowed_if": a.allowed_if, "valid_to": a.valid_to}, target_kind="연동계정")
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}

    # ------------------------------------------------------------ 인증키 버튼 (7.14절)
    def _one(self, ctx: ScreenContext, rows: list[dict]) -> IfAccount:
        if len(rows) != 1:
            raise Invalid("계정 한 행을 고르십시오.")
        return keys.get_account(ctx.session, rows[0].get("acct_seq"))

    def _reconfirm(self, ctx: ScreenContext, params: dict) -> None:
        keys.reconfirm_verify(ctx.session, ctx.user, params.get("mfa_code"))

    def action_send_code(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        sent_to = keys.reconfirm_send(ctx.session, ctx.user)
        return {"message": f"인증번호를 {sent_to}로 보냈습니다. 유효 시간 안에 입력하십시오.", "result": {"sent_to": sent_to}}

    def action_issue_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        self._reconfirm(ctx, params)
        raw = keys.issue_key(ctx.session, a, by_user=ctx.user.user_seq, reason=params.get("reason"))
        return {"message": "인증키를 발급했습니다. 이 키는 지금 한 번만 보입니다. ERP `연동계정등록`의 보냄 행 "
                           f"`{a.account_id}`에 [인증키입력]으로 넣으세요.",
                "show": [{"label": f"{a.account_id} 인증키", "value": raw, "copy": True}],
                "result": {"key_hint": a.key_hint, "key_status": a.key_status}}

    def action_reissue_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        self._reconfirm(ctx, params)
        ov = params.get("overlap_min")
        raw = keys.reissue_key(ctx.session, a, by_user=ctx.user.user_seq, reason=params.get("reason"),
                               overlap_min=None if ov is None else int(ov))
        applied = keys.DEFAULT_OVERLAP_MIN if ov is None else int(ov)
        tail = f"옛 키도 {applied}분 동안 함께 받습니다." if applied else "옛 키는 바로 버렸습니다."
        return {"message": f"인증키를 재발급했습니다. 이 키는 지금 한 번만 보입니다. {tail}",
                "show": [{"label": f"{a.account_id} 인증키", "value": raw, "copy": True}],
                "result": {"key_hint": a.key_hint, "key_status": a.key_status, "overlap_min": applied,
                           "prev_valid_until": a.prev_valid_until}}

    def action_input_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        self._reconfirm(ctx, params)
        changed = keys.input_key(ctx.session, a, params.get("auth_key"), by_user=ctx.user.user_seq, reason=params.get("reason"))
        if not changed:
            return {"message": "이미 넣은 키와 같습니다. 바꾸지 않았습니다.", "result": {"key_hint": a.key_hint, "changed": False}}
        return {"message": "인증키를 넣었습니다.", "result": {"key_hint": a.key_hint, "changed": True}}

    def action_revoke_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        self._reconfirm(ctx, params)
        keys.revoke_key(ctx.session, a, by_user=ctx.user.user_seq, reason=params.get("reason"))
        return {"message": "인증키를 폐기했습니다.", "result": {"key_status": a.key_status}}

