"""01-06 내 정보 API (그룹웨어 01 5.6절, 9.5절 `/api/v1/gw/me/…`, 백엔드-약속.md 5.3절).

| 주소 (`/api/v1/gw/me`) | 탭 | 응답·요청 |
|---|---|---|
| `GET ` | [기본]·[2단계 인증]·머리 띠 | `{user, label, absence, mfa}` |
| `GET prefs` | [알림 수신 설정] | `{rules: [규칙 한 줄]}` |
| `PUT prefs` | 〃 | `{items: [{rule_cd, screen?, mail?}]}` → `{updated, rules}` |
| `GET shortcuts` | [바로가기] | `{system, selected, available}` |
| `PUT shortcuts` | 〃 | `{shortcut_seqs: [붙일 선택 링크, 순서대로]}` → `{selected, available}` |
| `POST shortcuts/{seq}` · `DELETE shortcuts/{seq}` | 〃, 대시보드의 `+` | 선택 링크 하나를 붙이기(맨 뒤)·떼기 → `{selected, available}` |
| `GET logins` | [내 로그인 기록] | `{rows: [{login_at, client_ip, result, logout_at, logout_kind}]}` 최근 20건 |

[비밀번호 변경]은 이미 있는 `POST /api/v1/gw/auth/password`를 쓴다(5.6절. 규칙 안내는 `GET auth/password-rules`).

- 로그인한 재직 내부사원 모두가 부른다(01-06은 `all_staff` 화면). **본인 것만** 보이고 고쳐진다 — 사번·사용자는 세션에서 얻고 요청 본문의 사용자 값은 받지 않는다.
- 상태를 바꾸는 요청(PUT·POST·DELETE)은 `X-CSRF-Token`이 있어야 한다(없으면 403). 조회·저장은 프로그램 사용 기록에 남는다(7.16절).
- 알림 수신 설정은 `nt_user_pref`(행이 없으면 구성표대로)이고 알림 엔진이 읽는 방식과 같다(`nt.services.channels`): **필수 규칙**과 `수신자가 끌 수
  있음`이 꺼진 규칙은 끌 수 없다(끄려 하면 422). 두 채널이 모두 켜지면 행을 지운다(구성표대로).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy import delete, select

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.errors import Errors, Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..nt.models import NtRule, NtRuleRole, NtUserPref
from ..og.models import OgEmp
from ..og.services import emp_get, emp_label
from .login import mfa_required
from .models import SyLoginLog, SyShortcut, SyUser, SyUserShortcut
from .services import code, code_name, login_policy, member_groups, program_by_id, prog_use_log, screen_auth

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
GROUP_ROLES = {"결재관리자": "APPRADMIN", "시스템관리자": "SYSADMIN", "보안감사": "AUDIT"}  # 1525 역할 가운데 그룹 구성원만 받는 것
LOGIN_ROWS = 20  # 5.6절 [내 로그인 기록] 최근 20건


class EmpScreenApi:
    """사원 화면 API의 공통 틀: 세션(의존성이 한다) → 화면 권한 → 프로그램 사용 기록 → 요청 하나 = 트랜잭션 하나(예외면 되돌림).
    03의 `Api`(`ap/api_common.py`)와 같은 방식이다. 01이 03의 파일에 기대지 않으려고 따로 둔다."""

    def __init__(self, database):
        self.database = database

    def run(self, user: Principal, program_id: str, fn: Callable[[Any], Any], *, action: str = "조회", rw: bool = False,
            summary: str = "", count: int = 1):
        with self.database.session() as s:
            prog = program_by_id(s, program_id)
            with ctxmod.use(program_id=program_id, program_seq=prog.program_seq if prog else None, user_seq=user.user_seq,
                            company_seq=user.company_seq, actor_kind="user", actor_label=user.user_name or user.user_id):
                auth = screen_auth(s, user, program_id)
                if not (auth.can_rw if rw else auth.can_read):
                    raise Forbidden("이 화면을 쓸 수 있는 권한이 없습니다.")
                out = fn(s)
                if prog is not None:
                    prog_use_log(s, program_seq=prog.program_seq, action=action, user_seq=user.user_seq, row_count=count,
                                 params_summary=summary)
                return out


def no_store(response: Response) -> None:
    for k, v in NO_STORE.items():
        response.headers[k] = v


def me_emp(s, user: Principal) -> OgEmp:
    """로그인한 사람의 사원. 사원이 없는 계정(설치 계정)은 화면 권한에서 이미 막혔다."""
    u = s.get(SyUser, user.user_seq)
    e = s.get(OgEmp, u.emp_seq) if u is not None and u.emp_seq else None
    if e is None:
        raise Forbidden("사원 정보가 없는 계정입니다.")
    return e


# ================================================================ [기본]·[2단계 인증]·부재 배지


def absence_badge(s, emp_no: str) -> dict | None:
    """머리 띠 부재 배지 "부재 중 01-15 ~ 01-19 · 대결 조현우". 판정은 02의 `absence_of`가 하고 01은 자리만 준다(5.6절).
    02를 직접 import하면 순환이 생길 수 있어 함수 안에서 늦게 가져온다."""
    from ..al.services import absence_of

    a = absence_of(emp_no, clock.today(), session=s)
    if a is None:
        return None
    who = (emp_get(a["delegate_emp_no"], session=s) or {}).get("name") if a.get("delegate_emp_no") else None
    text = f"부재 중 {a['from_date'].strftime('%m-%d')} ~ {a['to_date'].strftime('%m-%d')} · " + (f"대결 {who}" if who else "대결자 없음")
    return {"text": text, "absence_seq": a["absence_seq"], "from_date": a["from_date"], "to_date": a["to_date"],
            "delegate_emp_no": a["delegate_emp_no"]}


def profile(s, user: Principal) -> dict:
    u = s.get(SyUser, user.user_seq)
    e = me_emp(s, user)
    info = emp_get(e.emp_no, session=s) or {}
    pol = login_policy(s)
    method = (pol.mfa_methods or "").split(",")[0].strip()
    return {
        "user": {"user_id": u.user_id, "emp_no": e.emp_no, "name": e.emp_name, "name_en": e.emp_name_en, "dept_cd": e.dept_cd,
                 "dept_name": info.get("dept_name"), "work_dept_cd": e.work_dept_cd, "work_dept_name": info.get("work_dept_name"),
                 "grade": (info.get("grade") or {}).get("name"), "duty": (info.get("duty") or {}).get("name"), "email": e.email,
                 "office_tel": e.office_tel},
        "label": emp_label(e.emp_no, "short", session=s),
        "absence": absence_badge(s, e.emp_no),
        "mfa": {"required": bool(mfa_required(s, u)), "method": code_name(method, session=s) if method else "E-mail",
                "sent_to": mail.mask_email(e.email)},
    }


# ================================================================ [알림 수신 설정]


def _possible_role_codes(s, u: SyUser) -> set[str]:
    """이 사람이 받을 수 있는 수신 역할(1525). 문서 관계의 역할은 누구나, 관리 그룹의 역할은 그 그룹 구성원만."""
    groups = {g.group_cd for g in member_groups(s, u)}
    out = set()
    for name in ("본인", "기안자", "결재자", "협조자", "수신자", "열람자", "원결재자", "대결자", "결재관리자", "시스템관리자", "보안감사"):
        if name in GROUP_ROLES and GROUP_ROLES[name] not in groups:
            continue
        out.add(code("1525", name, session=s))
    return out


def pref_rules(s, user_seq: int) -> list[dict]:
    """[알림 수신 설정]의 줄: 이 사람이 받을 수 있는 규칙마다 화면·메일의 지금 값. `locked`는 회색(끌 수 없음)이다."""
    u = s.get(SyUser, user_seq)
    roles = _possible_role_codes(s, u)
    prefs = {p.rule_seq: p for p in s.scalars(select(NtUserPref).where(NtUserPref.user_seq == user_seq))}
    out = []
    for rule in s.scalars(select(NtRule).order_by(NtRule.owner_doc, NtRule.rule_cd)):
        rr = [r for r in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == rule.rule_seq)) if r.role_cd in roles]
        screen_ok = bool(rule.screen_yn and any(r.screen_yn for r in rr))
        mail_ok = bool(rule.mail_yn and any(r.mail_yn for r in rr))
        if not (screen_ok or mail_ok):
            continue
        locked = bool(rule.mandatory_yn or not rule.optout_yn)
        p = prefs.get(rule.rule_seq)
        out.append({"rule_seq": rule.rule_seq, "rule_cd": rule.rule_cd, "rule_name": rule.rule_name, "owner_doc": rule.owner_doc,
                    "importance": code_name(rule.importance, session=s), "timing": code_name(rule.timing, session=s),
                    "screen_available": screen_ok, "mail_available": mail_ok, "mandatory": bool(rule.mandatory_yn), "locked": locked,
                    "locked_reason": "필수 알림이라 끌 수 없습니다." if rule.mandatory_yn else
                    ("수신자가 끌 수 없는 알림입니다." if not rule.optout_yn else None),
                    "screen": screen_ok and (True if locked or p is None else bool(p.screen_yn)),
                    "mail": mail_ok and (True if locked or p is None else bool(p.mail_yn))})
    return out


def save_prefs(s, user_seq: int, items: Any) -> int:
    """`[{rule_cd, screen?, mail?}]`를 저장한다. 못 끄는 규칙을 끄려 하면 422(`items` 행·칸). 바뀐 규칙 수."""
    if not isinstance(items, list):
        raise Invalid("items는 목록이어야 합니다.")
    shown = {r["rule_cd"]: r for r in pref_rules(s, user_seq)}
    errs = Errors()
    plan: list[tuple[int, bool, bool]] = []
    for i, it in enumerate(items):
        rc = (it or {}).get("rule_cd") if isinstance(it, dict) else None
        r = shown.get(rc)
        if r is None:
            errs.add("items", i, "rule_cd", f"받을 수 있는 알림 규칙이 아닙니다: {rc}")
            continue
        want = {"screen": it.get("screen"), "mail": it.get("mail")}
        bad = False
        for ch in ("screen", "mail"):
            if want[ch] is not None and not isinstance(want[ch], bool):
                errs.add("items", i, ch, "켜기·끄기는 true/false로 넣습니다.")
                bad = True
            elif r["locked"] and want[ch] is False and r[f"{ch}_available"]:
                errs.add("items", i, ch, f"'{r['rule_name']}': {r['locked_reason']}")
                bad = True
        if bad:
            continue
        if r["locked"]:
            continue  # 켜 두는 것은 그대로(행을 만들지 않는다)
        scr = bool(want["screen"]) if want["screen"] is not None and r["screen_available"] else (r["screen"] or not r["screen_available"])
        mal = bool(want["mail"]) if want["mail"] is not None and r["mail_available"] else (r["mail"] or not r["mail_available"])
        plan.append((r["rule_seq"], scr, mal))
    errs.raise_if_any()
    n = 0
    for rule_seq, scr, mal in plan:
        p = s.get(NtUserPref, (user_seq, rule_seq))
        if scr and mal:  # 둘 다 켜면 구성표대로 — 행을 지운다
            if p is not None:
                s.execute(delete(NtUserPref).where(NtUserPref.user_seq == user_seq, NtUserPref.rule_seq == rule_seq))
                n += 1
            continue
        if p is None:
            s.add(NtUserPref(user_seq=user_seq, rule_seq=rule_seq, screen_yn=scr, mail_yn=mal))
            n += 1
        elif (bool(p.screen_yn), bool(p.mail_yn)) != (scr, mal):
            p.screen_yn, p.mail_yn = scr, mal
            n += 1
    s.flush()
    return n


# ================================================================ [바로가기]


def _link(r: SyShortcut, order: int | None = None) -> dict:
    return {"shortcut_seq": r.shortcut_seq, "label": r.label, "url": r.url, "new_tab": bool(r.new_tab_yn), "sort_order": r.sort_order if order is None else order}


def system_links(s) -> list[SyShortcut]:
    """모든 사원의 카드에 나오는 시스템 링크(사용 중인 것, 순서대로)."""
    return list(s.scalars(select(SyShortcut).where(SyShortcut.kind == code("1527", "시스템", session=s), SyShortcut.use_yn == True)  # noqa: E712
                          .order_by(SyShortcut.sort_order, SyShortcut.shortcut_seq)))


def selected_links(s, user_seq: int) -> list[SyShortcut]:
    """이 사람이 붙인 선택 링크(사용 중인 것만, 붙인 순서대로)."""
    q = (select(SyShortcut).join(SyUserShortcut, SyUserShortcut.shortcut_seq == SyShortcut.shortcut_seq)
         .where(SyUserShortcut.user_seq == user_seq, SyShortcut.kind == code("1527", "선택", session=s), SyShortcut.use_yn == True)  # noqa: E712
         .order_by(SyUserShortcut.sort_order, SyShortcut.shortcut_seq))
    return list(s.scalars(q))


def shortcut_state(s, user_seq: int) -> dict:
    sel = selected_links(s, user_seq)
    have = {r.shortcut_seq for r in sel}
    avail = [r for r in s.scalars(select(SyShortcut).where(SyShortcut.kind == code("1527", "선택", session=s), SyShortcut.use_yn == True)  # noqa: E712
                                  .order_by(SyShortcut.sort_order, SyShortcut.shortcut_seq)) if r.shortcut_seq not in have]
    return {"system": [_link(r) for r in system_links(s)], "selected": [_link(r, i + 1) for i, r in enumerate(sel)],
            "available": [_link(r) for r in avail]}


def _pickable(s, seq: Any) -> SyShortcut:
    r = s.get(SyShortcut, int(seq)) if isinstance(seq, int) or (isinstance(seq, str) and seq.isdigit()) else None
    if r is None or not r.use_yn:
        raise NotFound("붙일 수 있는 바로가기가 아닙니다.")
    if r.kind != code("1527", "선택", session=s):
        raise Invalid("시스템 링크는 모든 사원의 카드에 나옵니다. 붙이거나 뗄 수 있는 것은 선택 링크뿐입니다.")
    return r


def set_selected(s, user_seq: int, seqs: list) -> None:
    """붙인 선택 링크를 `seqs` 순서대로 바꾼다. 사원은 관리자가 등록한 선택 링크만 붙일 수 있다(3.6절)."""
    if not isinstance(seqs, list):
        raise Invalid("shortcut_seqs는 목록이어야 합니다.")
    ordered = []
    for q in seqs:
        r = _pickable(s, q)
        if r.shortcut_seq not in ordered:
            ordered.append(r.shortcut_seq)
    s.execute(delete(SyUserShortcut).where(SyUserShortcut.user_seq == user_seq))
    s.flush()
    for i, seq in enumerate(ordered, start=1):
        s.add(SyUserShortcut(user_seq=user_seq, shortcut_seq=seq, sort_order=i))
    s.flush()


def attach_one(s, user_seq: int, seq: Any) -> None:
    r = _pickable(s, seq)
    if s.get(SyUserShortcut, (user_seq, r.shortcut_seq)) is not None:
        return
    last = max([x for x in s.scalars(select(SyUserShortcut.sort_order).where(SyUserShortcut.user_seq == user_seq))] + [0])
    s.add(SyUserShortcut(user_seq=user_seq, shortcut_seq=r.shortcut_seq, sort_order=last + 1))
    s.flush()


def detach_one(s, user_seq: int, seq: int) -> None:
    row = s.get(SyUserShortcut, (user_seq, seq))
    if row is None:
        raise NotFound("붙인 바로가기가 아닙니다.")
    s.delete(row)
    s.flush()


# ================================================================ 라우터


def build_me_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/me", tags=["me"])
    user_dep = sa.dependency()
    api = EmpScreenApi(database)
    PID = "01-06"

    @r.get("", summary="내 정보: 기본·2단계 인증·부재 배지 (01-06)")
    def me(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, PID, lambda s: profile(s, user), summary="내 정보")

    @r.get("/prefs", summary="알림 수신 설정 (01-06 [알림 수신 설정])")
    def prefs(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, PID, lambda s: {"rules": pref_rules(s, user.user_seq)}, summary="알림 수신 설정")

    @r.put("/prefs", summary="알림 수신 설정 저장 (필수 규칙은 끌 수 없다)")
    def put_prefs(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def fn(s):
            n = save_prefs(s, user.user_seq, body.get("items"))
            return {"updated": n, "rules": pref_rules(s, user.user_seq)}

        return api.run(user, PID, fn, action="저장", rw=True, summary="알림 수신 설정")

    @r.get("/shortcuts", summary="바로가기: 시스템 링크, 내가 붙인 선택 링크, 붙일 수 있는 선택 링크")
    def shortcuts(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, PID, lambda s: shortcut_state(s, user.user_seq), summary="바로가기")

    @r.put("/shortcuts", summary="붙인 선택 링크를 순서대로 바꾼다")
    def put_shortcuts(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
        def fn(s):
            if body.get("shortcut_seqs") is None:
                raise Invalid("shortcut_seqs를 넣으십시오(붙일 선택 링크의 번호 목록, 비우려면 빈 목록).")
            set_selected(s, user.user_seq, body["shortcut_seqs"])
            return shortcut_state(s, user.user_seq)

        return api.run(user, PID, fn, action="저장", rw=True, summary="바로가기 바꾸기")

    @r.post("/shortcuts/{shortcut_seq}", summary="선택 링크 하나 붙이기(대시보드의 +)")
    def attach(shortcut_seq: int, user: Principal = Depends(user_dep)):
        def fn(s):
            attach_one(s, user.user_seq, shortcut_seq)
            return shortcut_state(s, user.user_seq)

        return api.run(user, PID, fn, action="저장", rw=True, summary="바로가기 붙이기")

    @r.delete("/shortcuts/{shortcut_seq}", summary="선택 링크 하나 떼기")
    def detach(shortcut_seq: int, user: Principal = Depends(user_dep)):
        def fn(s):
            detach_one(s, user.user_seq, shortcut_seq)
            return shortcut_state(s, user.user_seq)

        return api.run(user, PID, fn, action="저장", rw=True, summary="바로가기 떼기")

    @r.get("/logins", summary="내 로그인 기록 최근 20건 (01-06 [내 로그인 기록])")
    def logins(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)

        def fn(s):
            q = (select(SyLoginLog).where(SyLoginLog.user_seq == user.user_seq)
                 .order_by(SyLoginLog.login_at.desc(), SyLoginLog.log_seq.desc()).limit(LOGIN_ROWS))
            rows = [{"login_at": x.login_at, "client_ip": x.client_ip, "result": code_name(x.result, session=s), "logout_at": x.logout_at,
                     "logout_kind": code_name(x.logout_kind, session=s) if x.logout_kind else None} for x in s.scalars(q)]
            return {"rows": rows}

        return api.run(user, PID, fn, summary="내 로그인 기록")

    return r
