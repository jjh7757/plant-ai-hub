"""업무 메뉴는 폴더의 프로세스 메뉴 그림 요소에 놓인 화면만 보인다(01 12절).

02-08 작업지시목록처럼 다른 화면의 버튼으로 여는 출력 화면은 권한을 폴더에서 받으려고 폴더에 속하지만 그림 요소가 없다.
그런 화면은 메뉴에 나오지 않고, 권한 판정과 화면 API는 폴더 권한 그대로다.
"""

from __future__ import annotations

from sqlalchemy import select

from mes.modules.sy.models import SyProcMenuItem, SyProgram, SyUser
from mes.modules.sy.services import screen_auth
from plant_common.web import Principal


def _menu_ids(client) -> set[str]:
    data = client.get("/api/v1/mes/sy/menu").json()
    return {sc["program_id"] for main in data["menu"] for fo in main["children"] for sc in fo["children"]}


def test_button_screen_not_in_menu_but_in_folder(db, admin):
    ids = _menu_ids(admin)
    assert "02-08" not in ids and "02-04" in ids  # 02-08은 02-03·02-04의 버튼, 02-04는 보통 화면
    with db() as s:
        p08 = s.scalars(select(SyProgram).where(SyProgram.program_id == "02-08")).one()
        assert p08.proc_menu_seq is not None and p08.phase == 1  # 폴더에 속한다(권한을 폴더에서 받는다)
        placed = {i.program_seq for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == p08.proc_menu_seq))}
        assert p08.program_seq not in placed


def test_hidden_screen_keeps_folder_read_auth(make_user, login_as, db):
    make_user("tmh", ["VIEWER"])  # 현장공정 읽기 이상
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "tmh")).one()
        pr = Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq, is_admin=False)
        assert screen_auth(s, pr, "02-08").can_read is True  # 메뉴에 없어도 폴더 읽기 권한을 받는다
        assert screen_auth(s, pr, "02-04").can_read is True
    ids = _menu_ids(login_as("tmh"))
    assert "02-08" not in ids and "02-04" in ids


def test_menu_screens_all_have_figure_element(db, admin):
    """메뉴에 나오는 모든 화면은 자기 폴더의 그림 요소로 놓여 있다."""
    data = admin.get("/api/v1/mes/sy/menu").json()
    figs = {f["id"]: {it["program_id"] for it in f["items"] if it["program_id"]} for f in data["proc_menus"]}
    for main in data["menu"]:
        for fo in main["children"]:
            for sc in fo["children"]:
                assert sc["program_id"] in figs[fo["id"]], (fo["id"], sc["program_id"])
