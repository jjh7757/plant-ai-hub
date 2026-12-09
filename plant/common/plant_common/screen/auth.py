"""화면 권한의 결과와 판정 계산 (ERP 01 7.1절).

테이블을 읽는 일은 시스템이 하고(`AuthProvider`), 판정 순서는 여기 순수 함수 하나로 둔다.
MES처럼 예외 권한 표가 하나로 합쳐진 시스템도 같은 함수에 값만 모아 넘기면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy.orm import Session

from ..web.principal import Principal


@dataclass(frozen=True)
class ScreenAuth:
    can_read: bool = False
    can_rw: bool = False
    can_excel: bool = False
    can_print: bool = False
    can_amount: bool = False
    source: str = ""  # Administrator / 사용자예외 / 그룹명 … (사용자별권한조회용)

    def to_json(self) -> dict:
        return {
            "can_read": self.can_read,
            "can_rw": self.can_rw,
            "can_excel": self.can_excel,
            "can_print": self.can_print,
            "can_amount": self.can_amount,
        }

    @staticmethod
    def full(source: str = "Administrator") -> "ScreenAuth":
        return ScreenAuth(True, True, True, True, True, source)


NONE = ScreenAuth()


@dataclass
class GroupAuthInput:
    group_name: str
    # 그룹 예외 행 (rw, read, excel, print, amount). 없으면 None
    group_except: tuple[bool, bool, bool, bool, bool] | None = None
    # 그 화면을 담은 프로세스 메뉴 중 이 그룹에 부여된 것들의 세부권한
    menu_details: list[tuple[bool, bool, bool, bool, bool]] = field(default_factory=list)


def merge_screen_auth(
    *,
    is_admin: bool,
    user_except: tuple[bool, bool, bool, bool, bool] | None,
    groups: list[GroupAuthInput],
    is_ext: bool,
    ext_access: bool,
    amount_auth_yn: bool,
) -> ScreenAuth:
    """ERP 01 7.1절의 1~6단계.

    `amount_auth_yn`이 꺼진 화면은 금액 권한을 보지 않으므로 `can_amount`를 참으로 돌려준다(가리지 않음).
    """
    if is_ext and not ext_access:  # 6
        return ScreenAuth(source="외부접근 불가")
    if is_admin:  # 1
        return ScreenAuth.full()
    if user_except is not None:  # 2
        rw, rd, xl, pr, am = user_except
        source = "사용자예외"
    else:  # 3, 4
        rw = rd = xl = pr = am = False
        sources = []
        for g in groups:
            if g.group_except is not None:
                vals = [g.group_except]
                tag = f"{g.group_name}(그룹예외)"
            else:
                vals = g.menu_details
                tag = g.group_name
            got = False
            for v in vals:
                rw, rd, xl, pr, am = rw or v[0], rd or v[1], xl or v[2], pr or v[3], am or v[4]
                got = got or any(v)
            if got:
                sources.append(tag)
        source = ", ".join(sources)
    if rw:  # 5
        rd = True
    if not rd:
        return ScreenAuth(source=source)
    if not amount_auth_yn:
        am = True
    return ScreenAuth(rd, rw, xl, pr, am, source)


class AuthProvider(Protocol):
    """시스템이 구현해 `screen.configure_screens()`에 넘긴다."""

    def screen_auth(self, session: Session, user: Principal, program_id: str) -> ScreenAuth: ...

    def action_allowed(self, session: Session, user: Principal, action_cd: str) -> bool: ...

    def on_screen_event(self, session: Session, user: Principal, program_id: str, action: str, row_count: int) -> None: ...
