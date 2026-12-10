"""시험용 PmsScreen. 메뉴 `TST01`~`TST04`는 테스트가 `add_test_menus`로 만든다(실제 메뉴와 겹치지 않게).

| 화면 | menu_cd | in_menu | 쓰임 |
|---|---|---|---|
| `T9-01` | `TST01` | O | 잎 하나인 메뉴. 건수 배지 둘(`@code:` 풀이 확인) |
| `T9-02` | `("TST02", "TST03")` | O | 메뉴 둘에서 열리는 화면 |
| `T9-03` | `TST02` | O | `TST02`가 화면 둘이라 폴더가 된다 |
| `T9-04` | `TST04` | X | 팝업처럼 메뉴에 잎으로 보이지 않는 화면 |
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.screen import F, Sheet, screen

from pms.modules.sy.models import SyUser
from pms.modules.sy.seed.s120_menus import add_menu, grant_menu
from pms.screenbase import Badge, PmsScreen

_COLS = [F("user_seq", "사용자", "int"), F("login_id", "사용자ID")]


def _sheet():
    return [Sheet(id="s1", label="목록", key=["user_seq"], columns=list(_COLS), editable=False, row_add=False,
                  row_delete=False)]


@screen("T9-01")
class TstOne(PmsScreen):
    module = "sy"
    menu_cd = "TST01"
    in_menu = True
    menu_label = "시험 화면 하나"
    name = "시험 화면"
    kind = "조회"
    badges = [Badge("active", "사용", {"acct_status_cd": "@code:1006:사용", "q": "x"}), Badge("all", "전체", {})]
    cond = [F("q", "검색어")]
    sheets = _sheet()

    def query(self, ctx, cond, key):
        like = f"%{cond.get('q') or ''}%"
        users = ctx.session.scalars(select(SyUser).where(SyUser.login_id.like(like)).order_by(SyUser.user_seq)).all()
        total = ctx.session.scalar(select(func.count()).select_from(SyUser))
        return {"head": None, "sheets": {"s1": {"rows": [{"user_seq": u.user_seq, "login_id": u.login_id} for u in users]}},
                "badges": {"active": len([u for u in users if u.login_id]), "all": total}}


@screen("T9-02")
class TstTwo(PmsScreen):
    module = "sy"
    menu_cd = ("TST02", "TST03")
    in_menu = True
    name = "시험 둘 A"
    kind = "조회"
    sheets = _sheet()

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {"s1": {"rows": []}}}


@screen("T9-03")
class TstThree(PmsScreen):
    module = "sy"
    menu_cd = "TST02"
    in_menu = True
    menu_label = "시험 둘 B"
    name = "시험 둘 B 화면"
    kind = "조회"
    sheets = _sheet()

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {"s1": {"rows": []}}}


@screen("T9-04")
class TstPopup(PmsScreen):
    module = "sy"
    menu_cd = "TST04"
    name = "시험 팝업"
    kind = "조회"
    sheets = _sheet()

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {"s1": {"rows": []}}}


def add_test_menus(s, *, tst01=("GENERAL",), tst02=("GENERAL",), tst03=("PM",), tst04=("GENERAL",)) -> None:
    """1단계 `TST`(좌측 메뉴) 아래에 2단계 TST01~TST04를 만들고 권한을 준다."""
    add_menu(s, "TST", "시험", "좌측 메뉴", sort_no=999)
    for i, (cd, name, groups) in enumerate([("TST01", "시험 메뉴 하나", tst01), ("TST02", "시험 메뉴 폴더", tst02),
                                            ("TST03", "시험 메뉴 셋", tst03), ("TST04", "시험 메뉴 팝업", tst04)], start=1):
        add_menu(s, cd, name, "좌측 메뉴", parent="TST", screen_id=None, owner_doc="01", sort_no=i)
        for g in groups:
            grant_menu(s, g, cd)
