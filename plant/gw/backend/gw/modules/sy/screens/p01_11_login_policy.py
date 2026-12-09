"""01-11 사용자로그인정책 (그룹웨어 01 5.11절, 7.3·7.12절) — 설정 화면(조회·저장), 머리만 있고 한 줄이다.

- 머리를 탭 셋에 나눠 놓는다(규격 2.6절 `head_fields`): [비밀번호] [세션] [2단계 인증]. 변경 사유(`change_reason`)는 저장 때만 쓰는 칸이다.
- 값의 범위는 서버가 검사한다(`admin_services.POLICY_RANGES`, 설계서가 비운 세부). 약하게 바꾸면 사유가 필요하고 `SY-POLICY-CHANGE`를 보안감사에 보낸다.
- 바뀐 값은 다음 비밀번호 변경·다음 로그인부터 적용된다. 기능권한 `SY.POLICY.EDIT`가 있어야 저장한다(8.2절). 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from plant_common.errors import Forbidden, NotFound
from plant_common.screen import F, Head, Option, Screen, ScreenContext, Tab, check_updated_at, screen

from .. import admin_services as adm
from ..models import SyLoginPolicy
from ..services import has_func

R = adm.POLICY_RANGES
FIELDS = [
    F("policy_seq", "정책", "int", hidden=True),
    F("pw_min_len", R["pw_min_len"][0], "int", required=True),
    F("pw_repeat_limit", "같은 문자 반복 제한", "int", required=True),
    F("req_digit", "필수 숫자", "check"),
    F("req_upper", "필수 대문자", "check"),
    F("req_lower", "필수 소문자", "check"),
    F("req_special", "필수 특수문자", "check"),
    F("pw_valid_days", R["pw_valid_days"][0], "int", required=True),
    F("fail_limit", R["fail_limit"][0], "int", required=True),
    F("reuse_limit", "최근 n회 이내 사용한 비밀번호 재사용 제한", "int", required=True),
    F("session_timeout_min", R["session_timeout_min"][0], "int", required=True),
    F("lock_screen_min", R["lock_screen_min"][0], "int", required=True),
    F("dormant_days", R["dormant_days"][0], "int", required=True),
    F("mfa_use", "2단계 인증 사용", "check"),
    F("mfa_target", "대상", "select", options=[Option(value=k, label=v) for k, v in adm.MFA_TARGET_NAME.items()]),
    F("mfa_methods", "허용 수단", "multi", major="1505"),
    F("mfa_code_len", R["mfa_code_len"][0], "int"),
    F("mfa_code_valid_min", R["mfa_code_valid_min"][0], "int"),
    F("mfa_fail_limit", R["mfa_fail_limit"][0], "int"),
    F("change_reason", "변경 사유", "textarea"),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("01-11")
class LoginPolicyScreen(Screen):
    module = "sy"
    name = "사용자로그인정책"
    kind = "설정"
    head = Head(key=["policy_seq"], fields=FIELDS)
    tabs = [
        Tab(id="pw", label="비밀번호", blocks=[], head_fields=["pw_min_len", "pw_repeat_limit", "req_digit", "req_upper", "req_lower",
                                                              "req_special", "pw_valid_days", "fail_limit", "reuse_limit"]),
        Tab(id="session", label="세션", blocks=[], head_fields=["session_timeout_min", "lock_screen_min", "dormant_days"]),
        Tab(id="mfa", label="2단계 인증", blocks=[], head_fields=["mfa_use", "mfa_target", "mfa_methods", "mfa_code_len",
                                                                 "mfa_code_valid_min", "mfa_fail_limit", "change_reason"]),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        p = ctx.session.get(SyLoginPolicy, 1)
        if p is None:
            raise NotFound("로그인 정책이 없습니다(seed).")
        head = {c.name: getattr(p, c.name, None) for c in FIELDS if c.name not in ("change_reason",)}
        head["change_reason"] = None
        return {"head": head, "sheets": {}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "SY.POLICY.EDIT", session=s):
            raise Forbidden("로그인 정책을 바꿀 권한(SY.POLICY.EDIT)이 없습니다.")
        head = head or {}
        p = s.get(SyLoginPolicy, 1)
        check_updated_at(p, head.get("updated_at"))
        res = adm.save_login_policy(s, head, head.get("change_reason"))
        msg = f"저장했습니다({len(res['changed'])}건). 바뀐 값은 다음 비밀번호 변경·다음 로그인부터 적용됩니다."
        if res["weakened"]:
            msg += " 정책을 약하게 바꾼 것을 보안감사에 알렸습니다."
        return {"key": {"policy_seq": 1}, "message": msg}
