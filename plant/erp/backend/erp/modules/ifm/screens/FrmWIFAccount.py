"""연동계정등록 (ERP 01 5.56절) — 입력 화면(시트만) + 인증키 버튼.

- 시트: 상대시스템★, 연동방향★, 계정ID★, 인증키(끝 4자리, 회색), 상대주소(보냄이면 ★), 허용인터페이스★, 유효시작일·종료일,
  사용여부, 발급자·발급일시·최종사용일시(회색).
- 버튼 [인증키발급](받음 행. 키가 있으면 재발급, 겹침 시간 0~60분), [인증키입력](보냄 행), [키폐기].
  키 저장·겹침·폐기는 `plant_common.integration.accounts`가 한다. 여기서 다시 만들지 않는다.
- **비밀**: 인증키 원문은 [인증키발급]의 응답에서 한 번만 나간다. 조회 응답은 `key_hint`(끝 4자리)만 낸다 — 해시·암호문 칸은
  화면 정의에 없고 조회도 이름을 골라 내므로 나갈 길이 없다. 변경 이력은 모델의 `__change_log_exclude__`가 해시·암호문을 뺀다.
  키 발급·재발급·입력·폐기는 계정 변경 기록(`sy_account_change_log`)에 남긴다(7.8절). 기록의 내용에도 키는 넣지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, FieldError, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.screen import Action, ChangeLog, F, Option, Screen, ScreenContext, Sheet, save_rows, screen

from ...sy.models import SyUser
from ...sy.services import account_log
from ..models import IfAccount
from ..services import INTERFACE_NAMES, clear_expired_prev, normalize_allowed_if

COLS = [
    F("acct_seq", "연동계정", "int", hidden=True),
    F("peer_system", "상대시스템", "code", major="1024", required=True, key_edit=True, width=90),
    F("direction", "연동방향", "code", major="1025", required=True, key_edit=True, width=80),
    F("account_id", "계정ID", required=True, key_edit=True, width=130),
    F("key_hint", "인증키(끝 4자리)", readonly=True, width=100),
    F("base_url", "상대주소", width=200),
    # 여러 개 고르기(규격 2.6절). 선택지는 연동 계약 4절의 인터페이스 목록
    F("allowed_if", "허용인터페이스", "multi", required=True, width=280,
      options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
    F("valid_from", "유효시작일", "date", width=100),
    F("valid_to", "유효종료일", "date", width=100),
    F("use_yn", "사용여부", "check", default=True, width=70),
    F("issued_by_nm", "발급자", readonly=True, width=90),
    F("issued_at", "발급일시", "datetime", readonly=True, width=140),
    F("last_used_at", "최종사용일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 조회가 내는 칸: 화면 정의의 칸 이름뿐이다(key_hash·key_enc·prev_key_enc는 어디에도 없다).
SAFE_FIELDS = [c.name for c in COLS if c.name not in ("issued_by_nm",)] + ["issued_by"]


@screen("FrmWIFAccount")
class AccountScreen(Screen):
    name = "연동계정등록"
    kind = "입력"
    cond = [F("peer_system", "상대시스템", "code", major="1024")]
    sheets = [Sheet(id="sheet1", label="연동 계정", key=["acct_seq"], columns=COLS)]
    # 계정 값의 변경 기록. 키 칸(해시·암호문)은 모델이 이미 뺀다.
    change_log = ChangeLog(tables=["if_account"], key="acct_seq")
    actions = [
        Action(id="issue_key", label="인증키발급", need="rw", scope="rows",
               ask="인증키를 새로 만듭니다. 이미 키가 있으면 재발급이고, 겹침 시간 동안 옛 키도 받습니다.",
               params=[F("overlap_min", "겹침 시간(분, 0~60)", "int", default=10)]),
        Action(id="input_key", label="인증키입력", need="rw", scope="rows",
               params=[F("auth_key", "인증키", "password", required=True)]),
        Action(id="revoke_key", label="키폐기", need="rw", scope="rows",
               ask="인증키를 폐기합니다. 이 계정으로는 더 연동할 수 없습니다. 계속하시겠습니까?"),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(IfAccount).order_by(IfAccount.peer_system, IfAccount.direction, IfAccount.account_id)
        if cond.get("peer_system"):
            q = q.where(IfAccount.peer_system == cond["peer_system"])
        accts = list(ctx.session.scalars(q))
        users = {u.user_seq: u.user_id for u in ctx.session.scalars(
            select(SyUser).where(SyUser.user_seq.in_({a.issued_by for a in accts if a.issued_by} or [-1])))}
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

        def peer_of(row: dict) -> tuple[str | None, str | None]:
            if row.get("_state") == "U":
                obj = s.get(IfAccount, row.get("acct_seq"))
                if obj is not None:  # 상대시스템·방향은 새 행에서만 정한다(key_edit)
                    return code_name(obj.peer_system), code_name(obj.direction)
            return code_name(row.get("peer_system")), code_name(row.get("direction"))

        def validate(row: dict, i: int, errs: Errors) -> None:
            peer, direction = peer_of(row)
            if row.get("_state") == "A" and row.get("account_id"):
                if s.scalars(select(IfAccount).where(IfAccount.account_id == row["account_id"])).first() is not None:
                    errs.add("sheet1", i, "account_id", f"계정ID {row['account_id']}가 이미 있습니다.")
            if direction == "보냄":
                if not (row.get("base_url") or "").strip():
                    errs.add("sheet1", i, "base_url", "보냄 계정은 상대주소가 필수입니다.")
            if (row.get("base_url") or "").strip() and not row["base_url"].strip().lower().startswith(("http://", "https://")):
                errs.add("sheet1", i, "base_url", "상대주소는 http:// 또는 https://로 시작해야 합니다.")
            norm, err = normalize_allowed_if(row.get("allowed_if"), peer)
            if err:
                errs.add("sheet1", i, "allowed_if", err)
            else:
                row["allowed_if"] = norm
            vf, vt = row.get("valid_from"), row.get("valid_to")
            if vf and vt and vt < vf:
                errs.add("sheet1", i, "valid_to", "유효종료일은 유효시작일보다 빠를 수 없습니다.")

        saved = save_rows(s, IfAccount, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["acct_seq"],
                          validate=validate)
        for a in saved:
            clear_expired_prev(a)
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
            raise Conflict("인증키발급은 받음 계정만 합니다. 보냄 계정은 상대가 발급한 키를 [인증키입력]으로 넣으십시오.")
        overlap = params.get("overlap_min")
        overlap = accounts.DEFAULT_OVERLAP_MIN if overlap is None else int(overlap)
        if not 0 <= overlap <= accounts.MAX_OVERLAP_MIN:
            raise Invalid(f"겹침 시간은 0~{accounts.MAX_OVERLAP_MIN}분입니다.",
                          [FieldError("params", None, "overlap_min", f"겹침 시간은 0~{accounts.MAX_OVERLAP_MIN}분입니다.")])
        clear_expired_prev(a)
        reissue = bool(a.key_enc)
        raw = accounts.issue_key(a, overlap_min=overlap if reissue else 0, by_user=ctx.user.user_seq)
        ctx.session.flush()
        account_log(ctx.session, "수정" if reissue else "생성", None,
                    {"work": "인증키재발급" if reissue else "인증키발급", "account_id": a.account_id,
                     "overlap_min": overlap if reissue else 0})
        applied = overlap if reissue else 0
        msg = "인증키를 발급했습니다. 이 키는 지금 한 번만 보입니다. 상대 시스템 관리자에게 전달하십시오."
        if reissue:
            msg = ("인증키를 재발급했습니다. 이 키는 지금 한 번만 보입니다. "
                   + (f"옛 키도 {applied}분 동안 함께 받습니다." if applied else "옛 키는 바로 버렸습니다."))
        # 원문은 show로 한 번만 보인다(규격 2.6절). result에는 넣지 않는다
        return {"message": msg,
                "show": [{"label": f"{a.account_id} 인증키", "value": raw, "copy": True}],
                "result": {"key_hint": a.key_hint, "reissued": reissue, "overlap_min": applied,
                           "prev_valid_until": a.prev_valid_until if applied else None}}

    def action_input_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if code_name(a.direction) != "보냄":
            raise Conflict("인증키입력은 보냄 계정만 합니다. 받음 계정은 [인증키발급]으로 키를 만드십시오.")
        raw = str(params.get("auth_key") or "").strip()
        if a.key_hash and accounts.same_key(a, raw):  # 대조용 해시로 같은 키인지 확인(5.56절)
            return {"message": "이미 넣은 키와 같습니다. 바꾸지 않았습니다.", "result": {"key_hint": a.key_hint, "changed": False}}
        clear_expired_prev(a)
        first = not a.key_enc
        accounts.input_key(a, raw, by_user=ctx.user.user_seq)
        ctx.session.flush()
        account_log(ctx.session, "수정", None, {"work": "인증키입력", "account_id": a.account_id, "first": first})
        return {"message": "인증키를 넣었습니다.", "result": {"key_hint": a.key_hint, "changed": True}}

    def action_revoke_key(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        a = self._one(ctx, rows)
        if not a.key_enc and not a.prev_key_enc:
            raise Conflict("폐기할 인증키가 없습니다.")
        accounts.revoke_key(a)
        ctx.session.flush()
        account_log(ctx.session, "삭제", None, {"work": "인증키폐기", "account_id": a.account_id})
        return {"message": "인증키를 폐기했습니다.", "result": {"key_hint": None}}
