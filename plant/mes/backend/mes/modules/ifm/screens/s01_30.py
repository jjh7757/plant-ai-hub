"""01-30 연동계정등록 (MES 01 5.30절) — 입력 화면(시트만) + 인증키 버튼.

- 시트: 상대시스템★(ERP), 연동방향★(받음·보냄), 계정ID★, 인증키(끝 4자리, 회색), 상대 주소(보냄일 때★), 허용 인터페이스★
  (여러 개), 유효시작일, 유효종료일, 사용여부, 발급자·발급일시·최종사용일시(회색).
- [인증키발급](받음: 새 키를 만들어 한 번만 보인다. 키가 있으면 재발급이고 겹침 0~60분, 기본 10분. 0이면 옛 키를 바로 버린다),
  [인증키입력](보냄: ERP가 발급한 키), [키폐기]. 키 저장·겹침·폐기는 공용 `plant_common.integration.accounts`가 한다.
- **비밀**: 원문은 [인증키발급] 응답의 `show`로 한 번만 나간다. 조회는 `key_hint`만 낸다(해시·암호문 칸은 정의에 없다).
  계정 행의 추가·수정·삭제와 키 발급·입력·폐기는 계정 변경 기록(`sy_account_change_log`, 대상 `연동계정`, 처리유형
  `생성`·`수정`·`삭제`·`연동키발급`·`연동키폐기`)에 남긴다. 기록 내용에 키는 넣지 않는다.
- 상대 주소가 비어 있는 보냄 행은 환경설정 `if.erp_base_url`로 채운다(그것도 없으면 422).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, FieldError, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, save_rows, screen

from ...sy.models import SyUser
from ...sy.services import account_log, env
from ..models import IfAccount
from ..services import INTERFACE_NAMES

TARGET = "연동계정"
COLS = [
    F("acct_seq", "연동계정", "int", hidden=True),
    F("peer_system", "상대시스템", "code", major="1518", required=True, key_edit=True, width=80),
    F("direction", "연동방향", "code", major="1517", required=True, key_edit=True, width=80),
    F("account_id", "계정ID", required=True, key_edit=True, width=130),
    F("key_hint", "인증키", readonly=True, width=80),
    F("base_url", "상대 주소", width=200),
    F("allowed_if", "허용 인터페이스", "multi", required=True, width=300,
      options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
    F("valid_from", "유효시작일", "date", width=100),
    F("valid_to", "유효종료일", "date", width=100),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("issued_by_nm", "발급자", readonly=True, width=90),
    F("issued_at", "발급일시", "datetime", readonly=True, width=140),
    F("last_used_at", "최종사용일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
SAFE_FIELDS = [c.name for c in COLS if c.name != "issued_by_nm"]
TRACKED = ("peer_system", "direction", "account_id", "base_url", "allowed_if", "valid_from", "valid_to", "use_yn")


def _clear_expired_prev(a: IfAccount) -> None:
    """겹침 시간이 끝난 옛 키를 비운다(다음 키 조작 때)."""
    if a.prev_key_enc is not None and a.prev_valid_until is not None and clock.now() > a.prev_valid_until:
        a.prev_key_enc = None
        a.prev_valid_until = None


@screen("01-30")
class IfAccountScreen(Screen):
    module = "if"
    name = "연동계정등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]  # 시트만 있는 화면: 신규(머리)·삭제(문서)는 없다
    cond = [F("peer_system", "상대시스템", "code", major="1518")]
    sheets = [Sheet(id="sheet1", label="연동 계정", key=["acct_seq"], columns=COLS)]
    actions = [
        Action(id="issue_key", label="인증키발급", need="rw", scope="rows",
               ask="받음 계정의 인증키를 새로 만듭니다. 키가 있으면 재발급이고, 겹침 시간 동안 옛 키도 받습니다.",
               params=[F("overlap_min", "겹침 시간(분, 0~60)", "int", default=10)]),
        Action(id="input_key", label="인증키입력", need="rw", scope="rows",
               params=[F("auth_key", "인증키", "password", required=True)]),
        Action(id="revoke_key", label="키폐기", need="rw", scope="rows",
               ask="인증키를 폐기합니다. 이 계정으로는 더 연동할 수 없습니다. 계속하시겠습니까?"),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(IfAccount).order_by(IfAccount.peer_system, IfAccount.direction, IfAccount.account_id)
        if cond.get("peer_system"):
            q = q.where(IfAccount.peer_system == cond["peer_system"])
        accts = list(s.scalars(q))
        ids = {a.issued_by for a in accts if a.issued_by}
        users = {u.user_seq: u.user_id for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids or [-1])))}
        rows = []
        for a in accts:
            d = {n: getattr(a, n, None) for n in SAFE_FIELDS}
            d["issued_by_nm"] = users.get(a.issued_by)
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        default_url = (env("if.erp_base_url", "", session=s) or "").strip()

        def direction_of(row: dict) -> str | None:
            if row.get("_state") == "U":
                obj = s.get(IfAccount, row.get("acct_seq"))
                if obj is not None:  # 방향은 새 행에서만 정한다(key_edit)
                    return code_name(obj.direction)
            return code_name(row.get("direction"))

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A" and row.get("account_id"):
                if s.scalars(select(IfAccount).where(IfAccount.account_id == row["account_id"])).first() is not None:
                    errs.add("sheet1", i, "account_id", f"계정ID {row['account_id']}가 이미 있습니다.")
            url = (row.get("base_url") or "").strip()
            if direction_of(row) == "보냄" and not url:
                if default_url:
                    row["base_url"] = url = default_url
                else:
                    errs.add("sheet1", i, "base_url", "보냄 계정은 상대 주소가 필수입니다.")
            if url and not url.lower().startswith(("http://", "https://")):
                errs.add("sheet1", i, "base_url", "상대 주소는 http:// 또는 https://로 시작해야 합니다.")
            if not (row.get("allowed_if") or "").strip():
                errs.add("sheet1", i, "allowed_if", "허용 인터페이스를 하나 이상 고르십시오.")
            vf, vt = row.get("valid_from"), row.get("valid_to")
            if vf and vt and vt < vf:
                errs.add("sheet1", i, "valid_to", "유효종료일은 유효시작일보다 빠를 수 없습니다.")

        before: dict[int, dict] = {}
        for row in rows:
            if row.get("_state") in ("U", "D") and row.get("acct_seq"):
                obj = s.get(IfAccount, int(row["acct_seq"]))
                if obj is not None:
                    before[obj.acct_seq] = {f: getattr(obj, f) for f in TRACKED}

        def before_delete(obj: IfAccount, i: int) -> None:
            account_log(s, "삭제", TARGET, obj.acct_seq, {"account_id": obj.account_id})

        saved = save_rows(s, IfAccount, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["acct_seq"],
                          validate=validate, before_delete=before_delete)
        for a in saved:
            _clear_expired_prev(a)
            old = before.get(a.acct_seq)
            if old is None:
                account_log(s, "생성", TARGET, a.acct_seq,
                            {f: [None, getattr(a, f)] for f in TRACKED if getattr(a, f) not in (None, "")})
            else:
                diff = {f: [old[f], getattr(a, f)] for f in TRACKED if old[f] != getattr(a, f)}
                if diff:
                    account_log(s, "수정", TARGET, a.acct_seq, {"account_id": a.account_id, **diff})
        s.flush()
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}

    # ------------------------------------------------------------ 인증키 버튼
    def _one(self, ctx: ScreenContext, rows: list[dict]) -> IfAccount:
        if len(rows) != 1:
            raise Invalid("계정 한 행을 고르십시오.")
        a = ctx.session.get(IfAccount, int(rows[0].get("acct_seq") or 0))
        if a is None:
            raise NotFound("이미 지워진 계정입니다. 다시 조회하십시오.")
        return a

    def action_issue_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if code_name(a.direction) != "받음":
            raise Conflict("인증키발급은 받음 계정만 합니다. 보냄 계정은 ERP가 발급한 키를 [인증키입력]으로 넣으십시오.")
        overlap = params.get("overlap_min")
        overlap = accounts.DEFAULT_OVERLAP_MIN if overlap is None else int(overlap)
        if not 0 <= overlap <= accounts.MAX_OVERLAP_MIN:
            msg = f"겹침 시간은 0~{accounts.MAX_OVERLAP_MIN}분입니다."
            raise Invalid(msg, [FieldError("params", None, "overlap_min", msg)])
        _clear_expired_prev(a)
        reissue = bool(a.key_enc)
        applied = overlap if reissue else 0
        raw = accounts.issue_key(a, overlap_min=applied, by_user=ctx.user.user_seq)
        ctx.session.flush()
        account_log(ctx.session, "연동키발급", TARGET, a.acct_seq,
                    {"account_id": a.account_id, "work": "재발급" if reissue else "발급", "overlap_min": applied})
        msg = "인증키를 발급했습니다. 이 키는 지금 한 번만 보입니다. ERP 관리자에게 전달하십시오."
        if reissue:
            msg = ("인증키를 재발급했습니다. 이 키는 지금 한 번만 보입니다. "
                   + (f"옛 키도 {applied}분 동안 함께 받습니다." if applied else "옛 키는 바로 버렸습니다."))
        return {"message": msg,
                "show": [{"label": f"{a.account_id} 인증키", "value": raw, "copy": True}],
                "result": {"key_hint": a.key_hint, "reissued": reissue, "overlap_min": applied,
                           "prev_valid_until": a.prev_valid_until if applied else None}}

    def action_input_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if code_name(a.direction) != "보냄":
            raise Conflict("인증키입력은 보냄 계정만 합니다. 받음 계정은 [인증키발급]으로 키를 만드십시오.")
        raw = str(params.get("auth_key") or "").strip()
        if len(raw) < 16:
            raise Invalid("인증키가 너무 짧습니다.", [FieldError("params", None, "auth_key", "인증키가 너무 짧습니다.")])
        if a.key_hash and accounts.same_key(a, raw):  # 대조용 해시로 같은 키인지 확인(5.30절)
            return {"message": "이미 넣은 키와 같습니다. 바꾸지 않았습니다.", "result": {"key_hint": a.key_hint, "changed": False}}
        _clear_expired_prev(a)
        accounts.input_key(a, raw, by_user=ctx.user.user_seq)
        ctx.session.flush()
        account_log(ctx.session, "연동키발급", TARGET, a.acct_seq, {"account_id": a.account_id, "work": "인증키입력"})
        return {"message": "인증키를 넣었습니다.", "result": {"key_hint": a.key_hint, "changed": True}}

    def action_revoke_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if not a.key_enc and not a.prev_key_enc:
            raise Conflict("폐기할 인증키가 없습니다.")
        accounts.revoke_key(a)
        ctx.session.flush()
        account_log(ctx.session, "연동키폐기", TARGET, a.acct_seq, {"account_id": a.account_id})
        return {"message": "인증키를 폐기했습니다.", "result": {"key_hint": None}}
