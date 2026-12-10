"""01-14 연동 계정 (설계서 01 5.14절, 7.9절). 설정 > 연동 관리, 메뉴 `SET11`. 처리 화면(표는 읽기 전용).

- 열: 상대시스템, 연동방향, 계정ID, 인증키(끝 4자리), 상대 주소, 허용 인터페이스, 유효기간, 사용, 발급자, 발급일시, 최종사용일시.
- 버튼: `인증키 발급`(받음 행. 키가 있으면 재발급이라 겹침 시간 0~60분, 기본 10분. 새 키는 `show`로 한 번만 보인다),
  `인증키 입력`(보냄 행: ERP가 발급한 키. 입력 칸은 password라 응답·기록에 나가지 않는다), `키 폐기`.
- 키 저장·겹침·폐기는 공용 `plant_common.integration.accounts`가 한다. 화면·감사 기록 어디에도 인증키 원문·해시·암호문을 넣지 않는다.
- 감사 기록: 발급(재발급·입력 포함)은 `연동키발급`, 폐기는 `연동키폐기`. 버튼은 `SYSADMIN`만(서버도 한 번 더 검사).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.screen import Action, F, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..access import in_group
from ..models import IfAccount, SyUser
from ..services import audit
from .s0113 import SYSADMIN_ONLY

COLS = [
    F("acct_seq", "연동 계정", "int", hidden=True),
    F("peer_system_cd", "상대시스템", "code", major="1201", readonly=True, width=90),
    F("direction_cd", "연동방향", "code", major="1202", readonly=True, width=80),
    F("account_id", "계정ID", readonly=True, width=130),
    F("key_hint", "인증키(끝 4자리)", readonly=True, width=110),
    F("base_url", "상대 주소", readonly=True, width=200),
    F("allowed_if", "허용 인터페이스", readonly=True, width=280),
    F("valid_from", "유효시작일", "date", readonly=True, width=100),
    F("valid_to", "유효종료일", "date", readonly=True, width=100),
    F("use_yn", "사용", "check", readonly=True, width=60),
    F("issued_by_nm", "발급자", readonly=True, width=90),
    F("issued_at", "발급일시", "datetime", readonly=True, width=140),
    F("last_used_at", "최종사용일시", "datetime", readonly=True, width=140),
]
SAFE_FIELDS = [c.name for c in COLS if c.name != "issued_by_nm"]  # key_hash·key_enc·prev_key_enc는 어디에도 나가지 않는다


@screen("01-14")
class AccountScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET11"
    in_menu = True
    menu_label = "연동 계정"
    name = "연동 계정"
    kind = "처리"
    sheets = [Sheet(id="sheet1", label="연동 계정", key=["acct_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]
    actions = [
        Action(id="issue_key", label="인증키 발급", need="rw", scope="rows", action_cd=SYSADMIN_ONLY,
               ask="인증키를 새로 만듭니다. 이미 키가 있으면 재발급이고, 겹침 시간 동안 옛 키도 받습니다.",
               params=[F("overlap_min", "겹침 시간(분, 0~60)", "int", default=accounts.DEFAULT_OVERLAP_MIN)]),
        Action(id="input_key", label="인증키 입력", need="rw", scope="rows", action_cd=SYSADMIN_ONLY,
               params=[F("auth_key", "인증키", "password", required=True)]),
        Action(id="revoke_key", label="키 폐기", need="rw", scope="rows", action_cd=SYSADMIN_ONLY,
               ask="인증키를 폐기합니다. 이 계정으로는 더 연동할 수 없습니다. 계속하시겠습니까?"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        accts = list(ctx.session.scalars(select(IfAccount).order_by(IfAccount.direction_cd, IfAccount.account_id)))
        users = {u.user_seq: u.user_name for u in ctx.session.scalars(
            select(SyUser).where(SyUser.user_seq.in_({a.issued_by for a in accts if a.issued_by} or [-1])))}
        rows = []
        for a in accts:
            d = {n: getattr(a, n, None) for n in SAFE_FIELDS}
            d["issued_by_nm"] = users.get(a.issued_by)
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def _one(self, ctx: ScreenContext, rows: list[dict]) -> IfAccount:
        if not in_group(ctx.session, ctx.user.user_seq, "SYSADMIN"):
            raise Forbidden("시스템 관리자만 할 수 있습니다.")
        if len(rows) != 1:
            raise Invalid("계정 한 행을 고르십시오.")
        a = ctx.session.get(IfAccount, int(rows[0].get("acct_seq") or 0))
        if a is None:
            raise NotFound("이미 지워진 계정입니다. 다시 조회하십시오.")
        return a

    def action_issue_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if code_name(a.direction_cd) != "받음":
            raise Conflict("인증키 발급은 받음 계정만 합니다. 보냄 계정은 ERP가 발급한 키를 `인증키 입력`으로 넣으십시오.")
        overlap = params.get("overlap_min")
        overlap = accounts.DEFAULT_OVERLAP_MIN if overlap is None else int(overlap)
        if not 0 <= overlap <= accounts.MAX_OVERLAP_MIN:
            raise Invalid(f"겹침 시간은 0~{accounts.MAX_OVERLAP_MIN}분입니다.",
                          [FieldError("params", None, "overlap_min", f"겹침 시간은 0~{accounts.MAX_OVERLAP_MIN}분입니다.")])
        reissue = bool(a.key_enc)
        applied = overlap if reissue else 0
        raw = accounts.issue_key(a, overlap_min=applied, by_user=ctx.user.user_seq)
        ctx.session.flush()
        audit("연동키발급", "if_account", a.acct_seq, a.account_id,
              after={"work": "재발급" if reissue else "발급", "key_hint": a.key_hint, "overlap_min": applied}, session=ctx.session)
        msg = "인증키를 발급했습니다. 이 키는 지금 한 번만 보입니다. 상대 시스템 관리자에게 전달하십시오."
        if reissue:
            msg = ("인증키를 재발급했습니다. 이 키는 지금 한 번만 보입니다. "
                   + (f"옛 키도 {applied}분 동안 함께 받습니다." if applied else "옛 키는 바로 버렸습니다."))
        # 원문은 `show`로 한 번만 나간다(화면 규격 2.6절). `result`에는 넣지 않는다
        return {"message": msg, "show": [{"label": f"{a.account_id} 인증키", "value": raw, "copy": True}],
                "result": {"key_hint": a.key_hint, "reissued": reissue, "overlap_min": applied,
                           "prev_valid_until": a.prev_valid_until if applied else None}}

    def action_input_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if code_name(a.direction_cd) != "보냄":
            raise Conflict("인증키 입력은 보냄 계정만 합니다. 받음 계정은 `인증키 발급`으로 키를 만드십시오.")
        raw = str(params.get("auth_key") or "").strip()
        if a.key_hash and accounts.same_key(a, raw):  # 대조용 해시로 같은 키인지 확인(5.14절)
            return {"message": "이미 넣은 키와 같습니다. 바꾸지 않았습니다.", "result": {"key_hint": a.key_hint, "changed": False}}
        first = not a.key_enc
        accounts.input_key(a, raw, by_user=ctx.user.user_seq)
        ctx.session.flush()
        audit("연동키발급", "if_account", a.acct_seq, a.account_id,
              after={"work": "입력" if first else "다시 입력", "key_hint": a.key_hint}, session=ctx.session)
        return {"message": "인증키를 넣었습니다.", "result": {"key_hint": a.key_hint, "changed": True}}

    def action_revoke_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if not a.key_enc and not a.prev_key_enc:
            raise Conflict("폐기할 인증키가 없습니다.")
        hint = a.key_hint
        accounts.revoke_key(a)
        ctx.session.flush()
        audit("연동키폐기", "if_account", a.acct_seq, a.account_id, before={"key_hint": hint}, session=ctx.session)
        return {"message": "인증키를 폐기했습니다.", "result": {"key_hint": None}}
