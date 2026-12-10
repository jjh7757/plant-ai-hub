"""01의 설정 화면 묶음(01-02 내 프로필, 01-06 권한그룹 관리, 01-07 메뉴 관리, 01-08 코드 관리, 01-16 시스템 설정)이 같이 쓰는 처리.

| 처리 | 쓰는 곳 |
|---|---|
| `menu_tree(s)` | 메뉴를 트리 순서(1단계 > 2단계)로 돌려준다. 01-06 `메뉴 권한` 탭과 01-07이 같은 자료를 본다 |
| `set_menu_auth(s, group, menu, granted)` | 메뉴 권한 한 칸을 바꾼다. 5.7절 규칙 2·3·4와 감사 기록(`메뉴권한변경`)을 여기서 지킨다 |
| `notify_admin_change_text(s, change, target_label, actor_name)` | 관리자 권한 변경 알림 `SY-ADMIN-CHANGE`(5.6절 규칙 3·4, 8.6절). 구성원 변경은 `org_sync.notify_admin_change`가 한다 |
| `next_minor_no(s, major_cd)` | 소분류 다음 번호. 끝 3자리 `999`(기타)는 건너뛰고 999를 뺀 가장 큰 번호 + 1 (5.8절 규칙 3) |
| `config_cell(row)`, `SECRET_MASK` | 시스템 설정 값 칸의 셀 종류·선택지·보이는 값(5.16절) |
| `send_test_mail(s, to_addr, to_name)` | `SMTP 시험` 버튼 |
| `list_prefs`, `save_prefs` | 내 프로필의 알림 수신 설정. 알림 엔진(`notify.py`)의 `list_user_prefs`·`save_user_prefs`를 늦게 import해 부른다 |

화면 코드는 `commit()` 하지 않는다. 비밀번호·비밀 설정값은 응답·기록 어디에도 넣지 않는다.
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.errors import Conflict, Invalid, NotFound

from .models import NtRule, SyCode, SyConfig, SyMenu, SyMenuAuth, SyRoleGroup
from .services import audit, config, group_members, nt_put

INDENT = "　"  # 들여쓰기(전각 공백: 화면에서 줄어들지 않는다)

# 담당 문서(01~06)의 이름. 화면의 `담당 문서` 조회조건·표에 쓴다
DOC_NAMES = {"01": "기본관리", "02": "프로젝트와일정", "03": "실적과지연", "04": "게이트와품질", "05": "제조확장", "06": "자원비용과현황"}


def doc_label(owner_doc: str | None) -> str:
    if not owner_doc:
        return ""
    return f"{owner_doc} {DOC_NAMES[owner_doc]}" if owner_doc in DOC_NAMES else owner_doc


def doc_options() -> list[dict]:
    return [{"value": cd, "label": f"{cd} {nm}"} for cd, nm in DOC_NAMES.items()]


# ---------------------------------------------------------------- 메뉴 트리와 메뉴 권한 (5.6·5.7절)


def menu_tree(s: Session) -> list[tuple[SyMenu, int]]:
    """`(메뉴, 단계)` 목록. 1단계(`up_menu_seq` 없음)를 `sort_no` 순으로 놓고 그 아래에 하위 메뉴를 `sort_no` 순으로 놓는다."""
    menus = list(s.scalars(select(SyMenu).order_by(SyMenu.sort_no, SyMenu.menu_seq)))
    kids: dict[int | None, list[SyMenu]] = {}
    for m in menus:
        kids.setdefault(m.up_menu_seq, []).append(m)
    out: list[tuple[SyMenu, int]] = []

    def walk(m: SyMenu, level: int) -> None:
        out.append((m, level))
        for c in kids.get(m.menu_seq, []):
            walk(c, level + 1)

    for top in kids.get(None, []):
        walk(top, 1)
    return out


def granted_pairs(s: Session) -> set[tuple[int, int]]:
    """`(menu_seq, group_seq)` 메뉴 권한 전부."""
    return {(a.menu_seq, a.group_seq) for a in s.scalars(select(SyMenuAuth))}


def menu_is_settings(s: Session, menu: SyMenu) -> bool:
    """`설정`(1단계 `SET`) 아래 메뉴인가(5.7절 규칙 2)."""
    if menu.up_menu_seq is None:
        return False
    parent = s.get(SyMenu, menu.up_menu_seq)
    return parent is not None and parent.menu_cd == "SET"


def check_cell_state(s: Session, group: SyRoleGroup, menu: SyMenu) -> bool | None:
    """그 그룹 열의 그 메뉴 칸이 고칠 수 없는 칸이면 늘 값(참·거짓)을, 고칠 수 있으면 None. 화면이 값을 채울 때도 쓴다."""
    if menu.up_menu_seq is None:
        return None  # 1단계 행에는 체크 칸이 없다 — 호출하는 쪽이 따로 거른다
    if group.group_cd == "SYSADMIN" and menu_is_settings(s, menu):
        return True  # 규칙 2: 늘 체크, 풀 수 없다
    if group.group_cd == "PARTNER" and not menu.partner_ok_yn:
        return False  # 규칙 3: 협력업체에 줄 수 없는 메뉴
    return None


def set_menu_auth(s: Session, group: SyRoleGroup, menu: SyMenu, granted: bool) -> bool:
    """메뉴 권한 한 칸을 `granted`로 바꾼다. 바뀌었으면 True(감사 기록 `메뉴권한변경`). 규칙을 어기면 `Conflict`.

    - 1단계 메뉴에는 체크가 없다(규칙 4).
    - `SYSADMIN`은 `설정` 아래 메뉴를 늘 가진다(규칙 2). `PARTNER`는 `partner_ok_yn` 메뉴만 가진다(규칙 3).
    """
    label = f"{menu.menu_cd} / {group.group_cd}"
    if menu.up_menu_seq is None:
        raise Conflict(f"'{menu.menu_name}'은(는) 1단계 메뉴라 권한을 줄 수 없습니다. 하위 메뉴에 주십시오.")
    fixed = check_cell_state(s, group, menu)
    cur = s.get(SyMenuAuth, (menu.menu_seq, group.group_seq))
    if fixed is True and not granted:
        raise Conflict(f"'{group.group_name}' 그룹의 설정 메뉴 권한({menu.menu_name})은 풀 수 없습니다.")
    if fixed is False and granted:
        raise Conflict(f"'{menu.menu_name}'은(는) 협력업체에 줄 수 있는 메뉴가 아닙니다.")
    if granted and cur is None:
        s.add(SyMenuAuth(menu_seq=menu.menu_seq, group_seq=group.group_seq))
        s.flush()
        audit("메뉴권한변경", "sy_menu_auth", menu.menu_seq, label, {"granted": False}, {"granted": True}, session=s)
        return True
    if not granted and cur is not None:
        s.delete(cur)
        s.flush()
        audit("메뉴권한변경", "sy_menu_auth", menu.menu_seq, label, {"granted": True}, {"granted": False}, session=s)
        return True
    return False


def notify_admin_change_text(s: Session, change: str, target_label: str, actor_name: str | None = None) -> None:
    """관리자 권한 변경을 보안감사 그룹에 알린다(`SY-ADMIN-CHANGE`, 8.6절). 구성원 변경이 아닌 속성 변경(대외비 엑셀 허용·전사 범위)용이다."""
    from plant_common import context as ctxmod

    actor = actor_name or ctxmod.current().actor_label or "시스템"
    nt_put("SY-ADMIN-CHANGE", group_members("AUDIT", session=s), {"ref_table": "sy_role_group"},
           {"actor_name": actor, "change": change, "target_label": target_label}, dedup_key=None, session=s)


# ---------------------------------------------------------------- 코드 번호 (5.8절 규칙 3)

OTHER_NO = 999  # 끝 3자리 999는 `기타` 자리다
MAX_MINOR_NO = 998


def next_minor_no(s: Session, major_cd: str) -> int:
    """그 대분류의 다음 소분류 번호(끝 3자리). `999`를 뺀 가장 큰 번호 + 1이다. 998을 넘으면 `Conflict`."""
    last = s.scalar(select(func.max(SyCode.code_cd)).where(SyCode.major_cd == major_cd, SyCode.code_cd != f"{major_cd}{OTHER_NO}"))
    nxt = (int(last[4:]) if last else 0) + 1
    if nxt > MAX_MINOR_NO:
        raise Conflict(f"소분류는 {MAX_MINOR_NO}개까지입니다(끝 번호 {OTHER_NO}은 기타 자리). 쓰지 않는 코드는 사용을 끄십시오.")
    return nxt


# ---------------------------------------------------------------- 시스템 설정 (5.16절)

SECRET_MASK = "●●●●●●●●"  # 비밀 설정을 새로 넣지 않으면 이 값이 그대로 돌아온다
WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
BLANK_OK = ("01.nt.smtp_",)  # 설치 때 비워 두는 SMTP 항목은 지울 수 있다
CHOICES = {"01.nt.weekly_day": WEEKDAYS}  # 글 형식이지만 고를 수 있는 값이 정해진 항목

GROUP_ORDER = ["일반", "로그인·비밀번호", "조직·사용자", "알림·메일", "엑셀 다운로드", "연동", "기록 보관"]


def group_sort_key(name: str) -> tuple[int, str]:
    return (GROUP_ORDER.index(name), "") if name in GROUP_ORDER else (len(GROUP_ORDER), name)


def config_cell(row: SyConfig) -> dict[str, Any]:
    """설정 한 줄의 값 칸: `cell_type`(`check`·`int`·`text`·`select`), `cell_options`, 보이는 `value`(문자열)."""
    t = row.value_type
    if t == "비밀":
        return {"cell_type": "text", "cell_options": None, "value": SECRET_MASK if row.value_enc else ""}
    v = row.value_text if row.value_text is not None else ""
    if t == "예아니오":
        return {"cell_type": "check", "cell_options": None, "value": "1" if v == "1" else "0"}
    if t == "숫자":
        return {"cell_type": "int", "cell_options": None, "value": v}
    if row.config_key in CHOICES:
        return {"cell_type": "select", "cell_options": [{"value": x, "label": x} for x in CHOICES[row.config_key]], "value": v}
    return {"cell_type": "text", "cell_options": None, "value": v}


def check_config_value(row: SyConfig, value: Any) -> None:
    """`set_config`가 보지 않는 설정 검사. 비워도 되는 항목이 아닌데 비었거나 고를 값이 아니면 `Invalid`."""
    blank = value is None or str(value).strip() == ""
    if blank and row.value_type in ("숫자", "시각") and not row.config_key.startswith(BLANK_OK):
        raise Invalid(f"{row.config_name}: 값을 넣으십시오.")
    if not blank and row.config_key in CHOICES and str(value).strip() not in CHOICES[row.config_key]:
        raise Invalid(f"{row.config_name}: {', '.join(CHOICES[row.config_key])} 중에서 고르십시오.")


def send_test_mail(s: Session, to_addr: str, to_name: str) -> str:
    """설정값(`01.nt.smtp_*`, `01.nt.mail_from`)으로 시험 메일을 보낸다. 보낸 방식을 한 줄로 돌려준다.

    SMTP 서버가 비어 있으면 기록 메일러(`plant_common.mail`)로 보낸 것으로 처리한다(1차는 메일 서버가 없다). 실패하면 `Conflict`.
    """
    site = config("01.site.name", "PMS", session=s)
    subject = f"[{site}] SMTP 시험 메일"
    body = f"{to_name}님, 이 메일은 시스템 설정의 SMTP 시험 버튼으로 보냈습니다.\n시각: {clock.now():%Y-%m-%d %H:%M:%S}"
    host = (config("01.nt.smtp_host", "", session=s) or "").strip()
    if not host:
        mail.send(to_addr, subject, body)
        return "SMTP 서버가 설정되어 있지 않아 기록 메일러로 보낸 것으로 처리했습니다(보내지 않고 기록만 남깁니다)."
    port = int(config("01.nt.smtp_port", 25, session=s) or 25)
    user = (config("01.nt.smtp_user", "", session=s) or "").strip()
    password = config("01.nt.smtp_password", "", session=s) or ""
    sender = config("01.nt.mail_from", "pms-noreply@example.local", session=s)
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to_addr, subject
    msg.set_content(body)
    try:
        smtp = smtplib.SMTP_SSL(host, port, timeout=10) if port == 465 else smtplib.SMTP(host, port, timeout=10)
        with smtp:
            if port != 465 and smtp.has_extn("starttls"):
                smtp.starttls()
            if user:
                smtp.login(user, password)
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:  # 연결·인증·전송 실패. 비밀번호는 문구에 넣지 않는다
        raise Conflict(f"시험 메일을 보내지 못했습니다: {type(e).__name__}. 서버 주소·포트·사용자·비밀번호를 확인하십시오.") from None
    return f"{host}:{port}로 시험 메일을 보냈습니다."


# ---------------------------------------------------------------- 알림 수신 설정 (5.2절 `알림 수신` 탭)


def list_prefs(s: Session, user_seq: int) -> list[dict]:
    """`수신자가 끌 수 있음`이 켜진 규칙과 그 사람의 수신 설정(알림 엔진 `notify.list_user_prefs`). 행: `rule_seq`, `rule_name`, `owner_doc`,
    `timing_cd`, `mail_yn`, `screen_yn`(+ 규칙 자체가 쓰는 수단 `rule_mail_yn`·`rule_screen_yn`). 알림 엔진은 이 파일과 서로 import하므로 함수 안에서 불러온다."""
    from .notify import list_user_prefs

    return list_user_prefs(s, user_seq)


def save_prefs(s: Session, user_seq: int, rows: list[dict]) -> int:
    """`[{rule_seq, mail_yn, screen_yn}]`를 저장한다(`notify.save_user_prefs`). 끌 수 없는 규칙이 섞여 있으면 `Conflict`(아무것도 바꾸지 않는다)."""
    from .notify import save_user_prefs

    ids = []
    for r in rows:
        try:
            ids.append(int(r.get("rule_seq")))
        except (TypeError, ValueError):
            raise Invalid("알림 규칙을 알 수 없습니다.") from None
    rules = {r.rule_seq: r for r in s.scalars(select(NtRule).where(NtRule.rule_seq.in_(ids or [-1])))}
    for i in ids:
        r = rules.get(i)
        if r is None:
            raise NotFound("없는 알림 규칙이 있습니다. 다시 조회하십시오.")
        if not r.optout_yn or r.mandatory_yn:
            raise Conflict(f"'{r.rule_name}' 알림은 끌 수 없는 알림입니다.")
    return save_user_prefs(s, user_seq, [{"rule_seq": i, "mail_yn": bool(r.get("mail_yn")), "screen_yn": bool(r.get("screen_yn"))}
                                         for i, r in zip(ids, rows)])
