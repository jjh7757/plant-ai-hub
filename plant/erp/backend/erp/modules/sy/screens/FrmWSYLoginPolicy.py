"""사용자로그인정책 (ERP 01 5.33절, 4.4·7.4절) — 법인에 한 줄. 머리만 있는 화면이다.

칸의 뜻과 단위는 `sy/login.py`·`plant_common.security.check_password`가 읽는 대로다:
- 비밀번호 최소 자리수(1~64: 비밀번호는 64자 이하만 받으므로 더 크면 아무도 못 정한다), 같은 문자 반복 제한(0 = 제한 없음, 아니면 2 이상),
  유효일수(0 = 만료 없음), 실패허용 횟수(1 이상), 재사용 제한(0 = 없음).
- 세션종료·화면잠금 기준시간은 분, 휴면처리 기간은 일. 모두 1 이상.
- 2단계 인증: 허용 수단은 `mfa_methods`(1004 코드, 쉼표)에 담는다. 1차는 E-mail만 구현한다(2.3절)라 SMS·알림톡은 저장을 거절한다.
- 바꾼 값은 다음 비밀번호 변경·다음 로그인부터 적용된다(5.33절): 로그인과 세션 확인이 저장된 정책을 그때그때 읽는다.
- 하한·상한: 비밀번호 최소 자리수 8~64, 실패허용 횟수 3~10, 세션종료 기준시간 5~480분, 인증번호 유효시간 1~10분(관리자 그룹이 정책을 무력화하지 못하게). 법인 키는 요청 값으로 바뀌지 않는다.
- 값이 바뀐 칸은 데이터 변경 기록(`sy_login_policy`)에 남긴다(IT통제 8.4절).
"""

from __future__ import annotations

from plant_common.audit import log_change
from plant_common.codes import code
from plant_common.errors import Errors
from plant_common.screen import ChangeLog, F, Head, Screen, ScreenContext, apply, check_updated_at, screen

from ..models import SyLoginPolicy
from ..services import login_policy

MFA_TARGETS = [("all", "전체"), ("ext_admin", "외부사원과 Administrator 구성원"), ("listed", "지정 사용자")]

HEAD = [
    F("company_seq", "법인", "int", hidden=True),
    F("pw_min_len", "비밀번호 최소 자리수", "int", required=True),
    F("pw_repeat_limit", "같은 문자 반복 제한", "int", required=True),
    F("req_digit", "필수: 숫자", "check"),
    F("req_upper", "필수: 대문자", "check"),
    F("req_lower", "필수: 소문자", "check"),
    F("req_special", "필수: 특수문자", "check"),
    F("pw_valid_days", "비밀번호 유효일수", "int", required=True),
    F("fail_limit", "비밀번호 실패허용 횟수", "int", required=True),
    F("reuse_limit", "최근 n회 이내 사용한 비밀번호 재사용 제한", "int", required=True),
    F("session_timeout_min", "세션종료 기준시간(분)", "int", required=True),
    F("lock_screen_min", "화면잠금 기준시간(분)", "int", required=True),
    F("dormant_days", "휴면처리 기간(일)", "int", required=True),
    F("mfa_use", "2단계 인증 사용", "check"),
    F("mfa_target", "대상", "select", options=[{"value": v, "label": n} for v, n in MFA_TARGETS]),
    F("mfa_email", "허용 수단: E-mail", "check"),
    F("mfa_sms", "허용 수단: SMS", "check"),
    F("mfa_talk", "허용 수단: 알림톡", "check"),
    F("mfa_code_valid_min", "인증번호 유효시간(분)", "int"),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# (칸, 최소, 최대). 하한·상한은 관리자 그룹이 정책을 무력화하지 못하게 둔 값이다(비밀번호 8자 이상, 실패 3~10회, 세션 5~480분, 인증번호 1~10분)
RANGES = [
    ("pw_min_len", 8, 64), ("pw_valid_days", 0, 9999), ("fail_limit", 3, 10), ("reuse_limit", 0, 99),
    ("session_timeout_min", 5, 480), ("lock_screen_min", 1, 1440), ("dormant_days", 1, 3650), ("mfa_code_valid_min", 1, 10),
]
VIRTUAL = {"mfa_email": "E-mail", "mfa_sms": "SMS", "mfa_talk": "알림톡"}


def _head(p: SyLoginPolicy, company_seq: int) -> dict:
    d = {f.name: getattr(p, f.name, None) for f in HEAD if f.name not in VIRTUAL}
    d["company_seq"] = company_seq
    have = {x for x in (p.mfa_methods or "").split(",") if x}
    for name, kind in VIRTUAL.items():
        d[name] = code("1004", kind) in have
    return d


@screen("FrmWSYLoginPolicy")
class LoginPolicyScreen(Screen):
    name = "사용자로그인정책"
    kind = "입력"
    buttons = ["query", "save"]  # 법인에 한 줄이라 신규·삭제가 없다(5.33절 버튼: 조회, 저장)
    head = Head(key=["company_seq"], fields=HEAD)
    change_log = ChangeLog(tables=["sy_login_policy"], key="company_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        p = login_policy(ctx.session, ctx.user.company_seq)
        return {"head": _head(p, ctx.user.company_seq), "sheets": {}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        company = ctx.user.company_seq
        p = s.get(SyLoginPolicy, company)
        errs = Errors()
        for name, lo, hi in RANGES:
            v = head.get(name)
            if v is not None and not lo <= v <= hi:
                label = next(f.label for f in HEAD if f.name == name)
                errs.add("head", None, name, f"{label}은(는) {lo}~{hi} 사이여야 합니다.")
        rep = head.get("pw_repeat_limit")
        if rep is not None and rep != 0 and not 2 <= rep <= 64:
            errs.add("head", None, "pw_repeat_limit", "같은 문자 반복 제한은 0(제한 없음) 또는 2~64입니다.")
        methods = [k for k, kind in VIRTUAL.items() if head.get(k)]
        if head.get("mfa_sms") or head.get("mfa_talk"):
            errs.add("head", None, "mfa_sms" if head.get("mfa_sms") else "mfa_talk",
                     "2단계 인증 수단은 1차에 E-mail만 구현했습니다(SMS·알림톡은 코드값만 있습니다).")
        if head.get("mfa_use"):
            if head.get("mfa_target") not in {v for v, _ in MFA_TARGETS}:
                errs.add("head", None, "mfa_target", "2단계 인증 대상을 고르십시오.")
            if not methods:
                errs.add("head", None, "mfa_email", "2단계 인증을 쓰려면 허용 수단을 하나 이상 고르십시오.")
            if head.get("mfa_code_valid_min") is None:
                errs.add("head", None, "mfa_code_valid_min", "인증번호 유효시간은 1~10분입니다.")
        errs.raise_if_any()
        if p is None:
            p = SyLoginPolicy(company_seq=company)
            s.add(p)
        else:
            check_updated_at(p, head.get("updated_at"))
        before = _head(p, company)
        apply(p, head, [f for f in HEAD if f.name not in VIRTUAL and f.name != "company_seq"], is_new=False)  # 법인 키는 요청 값으로 바꾸지 않는다
        if head.get("mfa_use"):
            p.mfa_methods = ",".join(code("1004", VIRTUAL[k]) for k in methods)
        s.flush()
        after = _head(p, company)
        diff = {k: [before[k], after[k]] for k in after if k != "updated_at" and before.get(k) != after.get(k)}
        if diff:
            log_change("sy_login_policy", company, "수정", diff, session=s)
        return {"key": {"company_seq": company}, "message": "저장했습니다. 바꾼 값은 다음 로그인부터 적용됩니다." if diff else "바뀐 내용이 없습니다."}
