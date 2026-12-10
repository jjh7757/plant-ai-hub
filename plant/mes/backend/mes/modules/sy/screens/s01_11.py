"""01-11 사용자로그인정책 (MES 01 5.11절, 7.3절) — 한 줄이다. 머리만 있는 설정 화면.

- 머리 세 구역은 탭의 `head_fields`로 놓는다: [비밀번호], [세션], [POP].
- 비밀번호·세션 칸은 `sy_login_policy`의 칸이다. 바꾼 값은 다음 비밀번호 변경·로그인부터 쓴다(로그인과 세션 확인이 저장된 정책을 읽는다).
- [POP]의 자동 로그아웃(분)·PIN 자리수는 환경설정(`pop.idle_logout_min`, `pop.pin_len`)의 값이다. 여기서 바꾸면 그 환경설정 값이
  바뀐다(값의 검사는 01-14와 같다). PIN 실패 허용(`pop.pin_fail_limit`)은 회색이고 01-14의 POP 노드에서 고친다.
- 바뀐 칸은 데이터 변경 기록(`sy_login_policy`, 환경설정 칸은 `sy_env`의 자동 기록)에 남는다.
- 값의 범위(구현이 정한 것, 12절): 최소 자리수 1~64, 같은 문자 반복 제한 0(제한 없음) 또는 2~64, 유효일수 0~9999(0 = 만료 없음),
  실패허용 1~99, 재사용 제한 0~99, 세션·화면잠금 1~1440분, 휴면 1~3650일. ERP 01 5.33절과 같다.
- 2단계 인증은 2차다(5.11절). 이 화면에 없다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.audit import log_change
from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Head, Screen, ScreenContext, Tab, apply, check_updated_at, screen

from ..admin_services import ENV_RANGES, normalize_env_value
from ..models import SyEnv, SyLoginPolicy
from ..services import login_policy

PID = "01-11"
POP_KEYS = {"pop_idle_logout_min": "pop.idle_logout_min", "pop_pin_len": "pop.pin_len",
            "pop_pin_fail_limit": "pop.pin_fail_limit"}

PW_FIELDS = [
    F("pw_min_len", "비밀번호 최소 자리수", "int", required=True),
    F("pw_repeat_limit", "같은 문자 반복 제한", "int", required=True),
    F("req_digit", "필수: 숫자", "check"),
    F("req_upper", "필수: 대문자", "check"),
    F("req_lower", "필수: 소문자", "check"),
    F("req_special", "필수: 특수문자", "check"),
    F("pw_valid_days", "비밀번호 유효일수", "int", required=True),
    F("fail_limit", "실패허용 횟수", "int", required=True),
    F("reuse_limit", "최근 n회 재사용 제한", "int", required=True),
]
SESSION_FIELDS = [
    F("session_timeout_min", "세션종료 기준시간(분)", "int", required=True),
    F("lock_screen_min", "화면잠금 기준시간(분)", "int", required=True),
    F("dormant_days", "휴면처리 기간(일)", "int", required=True),
]
POP_FIELDS = [
    F("pop_idle_logout_min", "자동 로그아웃(분)", "int"),
    F("pop_pin_len", "PIN 자리수", "int"),
    F("pop_pin_fail_limit", "PIN 실패 허용", "int", readonly=True),
]
HEAD_FIELDS = [F("policy_seq", "정책", "int", hidden=True), *PW_FIELDS, *SESSION_FIELDS, *POP_FIELDS,
               F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True)]
# (칸, 최소, 최대)
RANGES = [("pw_min_len", 1, 64), ("pw_valid_days", 0, 9999), ("fail_limit", 1, 99), ("reuse_limit", 0, 99),
          ("session_timeout_min", 1, 1440), ("lock_screen_min", 1, 1440), ("dormant_days", 1, 3650)]
POLICY_FIELDS = [f for f in PW_FIELDS + SESSION_FIELDS]


def _env_value(s, key: str) -> int | None:
    e = s.scalars(select(SyEnv).where(SyEnv.env_key == key)).first()
    try:
        return int(e.env_value) if e is not None and (e.env_value or "").strip() else None
    except ValueError:
        return None


def _head(s, p: SyLoginPolicy) -> dict:
    d = {f.name: getattr(p, f.name, None) for f in HEAD_FIELDS if f.name not in POP_KEYS}
    d["policy_seq"] = 1
    for name, key in POP_KEYS.items():
        d[name] = _env_value(s, key)
    return d


@screen(PID)
class LoginPolicyScreen(Screen):
    module = "sy"
    name = "사용자로그인정책"
    kind = "설정"
    buttons = ["query", "save"]
    head = Head(key=["policy_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="pw", label="비밀번호", blocks=[], head_fields=[f.name for f in PW_FIELDS]),
        Tab(id="session", label="세션", blocks=[], head_fields=[f.name for f in SESSION_FIELDS]),
        Tab(id="pop", label="POP", blocks=[], head_fields=[f.name for f in POP_FIELDS]),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        return {"head": _head(s, login_policy(s)), "sheets": {}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        errs = Errors()
        for name, lo, hi in RANGES:
            v = head.get(name)
            if v is not None and not lo <= v <= hi:
                label = next(f.label for f in HEAD_FIELDS if f.name == name)
                errs.add("head", None, name, f"{label}은(는) {lo}~{hi} 사이여야 합니다.")
        rep = head.get("pw_repeat_limit")
        if rep is not None and rep != 0 and not 2 <= rep <= 64:
            errs.add("head", None, "pw_repeat_limit", "같은 문자 반복 제한은 0(제한 없음) 또는 2~64입니다.")
        pop_new: dict[str, str] = {}
        for name in ("pop_idle_logout_min", "pop_pin_len"):
            if head.get(name) is None:
                continue
            e = s.scalars(select(SyEnv).where(SyEnv.env_key == POP_KEYS[name])).first()
            if e is None:
                errs.add("head", None, name, "이 값을 담는 환경설정 항목(01-14 POP)이 없습니다.")
                continue
            try:
                pop_new[name] = normalize_env_value(e, head[name])
            except ValueError as ex:
                label = next(f.label for f in HEAD_FIELDS if f.name == name)
                errs.add("head", None, name, f"{label}: {ex}")
        errs.raise_if_any()
        p = s.get(SyLoginPolicy, 1)
        if p is None:
            p = SyLoginPolicy(policy_seq=1)
            s.add(p)
        else:
            check_updated_at(p, head.get("updated_at"))
        before = _head(s, p)
        apply(p, head, POLICY_FIELDS, is_new=False)
        for name, val in pop_new.items():
            e = s.scalars(select(SyEnv).where(SyEnv.env_key == POP_KEYS[name])).first()
            e.env_value = val  # sy_env의 변경 이력이 자동으로 남긴다
        s.flush()
        after = _head(s, p)
        diff = {k: [before[k], after[k]] for k in after if k in {f.name for f in POLICY_FIELDS} and before.get(k) != after.get(k)}
        if diff:
            log_change("sy_login_policy", 1, "수정", diff, session=s)
        changed = bool(diff or any(before[k] != after[k] for k in pop_new))
        return {"key": {"policy_seq": 1},
                "message": ("저장했습니다. 바꾼 값은 다음 비밀번호 변경·로그인부터 적용됩니다." if changed else "바뀐 내용이 없습니다.")}


_ = (Invalid, ENV_RANGES)
