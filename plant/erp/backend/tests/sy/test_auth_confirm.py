"""ERP 01 7.1절 화면 권한 판정, 3.7절 Action권한, 7.3절 확정권한, 메뉴."""

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden
from plant_common.web import Principal

from erp.modules.sy.seed.s120_menus import PROC_MENUS as ERP01_PROC_MENUS
from erp.modules.sy.models import (
    SyAction, SyActionAuth, SyConfirmAuth, SyConfirmUse, SyProgram, SyUser, SyUserGroup, SyUserProgExcept,
)
from erp.modules.sy.services import check_confirm


def _def(c, prefix):
    return c.get(f"{prefix}/def")


def test_menu_auth_by_group(make_user, login_as):
    # 8.1 seed: 구매/수입 = [기본] 거래처정보 RW, 인사 = 권한 없음
    make_user("buyer", ["구매/수입"])
    make_user("hrman", ["인사"])
    b = login_as("buyer")
    d = _def(b, "/api/v1/da/FrmWDACust").json()
    assert d["auth"]["can_rw"] is True and "save" in d["def"]["buttons"]
    h = login_as("hrman")
    r = _def(h, "/api/v1/da/FrmWDACust")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert h.post("/api/v1/da/FrmWDACust/query", json={"cond": {}}).status_code == 403


def test_read_only_group_hides_write(make_user, login_as):
    # 생산 = [기본] 거래처정보 R: 저장 버튼이 빠지고 저장 API는 403
    make_user("prod", ["생산"])
    c = login_as("prod")
    d = _def(c, "/api/v1/da/FrmWDACust").json()
    assert d["auth"] == {"can_read": True, "can_rw": False, "can_excel": True, "can_print": False, "can_amount": True}
    assert d["def"]["buttons"] == ["query"]
    assert c.post("/api/v1/da/FrmWDACust/save", json={"head": {}, "sheets": {}}).status_code == 403


def test_groups_or_and_user_exception(make_user, login_as, db):
    uid = make_user("multi", ["생산", "구매/수입"])  # R + RW → RW (칸마다 OR)
    assert _def(login_as("multi"), "/api/v1/da/FrmWDACust").json()["auth"]["can_rw"] is True
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWDACust")).one()
        s.add(SyUserProgExcept(user_seq=uid, program_seq=p.program_seq, can_rw=False, can_read=True))
    # 사용자 예외가 있으면 그 값이 결과
    assert _def(login_as("multi"), "/api/v1/da/FrmWDACust").json()["auth"]["can_rw"] is False


def test_admin_only_screens_for_manager_group(make_user, app, db):
    # 8.1: 관리자 그룹은 OPR-001 R이지만 권한 화면은 Administrator만 (그룹 예외)
    from erp.modules.sy.services import screen_auth

    uid = make_user("mgr", ["관리자"])
    with db() as s:
        p = Principal(user_seq=uid, user_id="mgr", group_seqs=tuple(
            g.group_seq for g in s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "관리자"))))
        assert screen_auth(s, p, "FrmWSYUser").can_read is True
        assert screen_auth(s, p, "FrmWSYUser").can_rw is False
        assert screen_auth(s, p, "FrmWSYUserPw").can_rw is True  # 예외 seed
        assert screen_auth(s, p, "FrmWSYGroupMenuAuth").can_read is False


def test_external_user_locked_out(make_user, login_as):
    # 7.1 6단계: 외부접근 권한이 꺼진 화면은 외부사원에게 잠긴다
    make_user("ext1", ["구매/수입"], ext=True)
    c = login_as("ext1")  # 외부사원은 2단계 인증 대상(ext_admin)
    assert _def(c, "/api/v1/da/FrmWDACust").status_code == 403


def test_action_auth_hides_button(make_user, login_as, db):
    # 3.7 IF.OUTBOX.RESEND: 그룹 관리자에게만. 회계는 연동관리 R이라 rw 버튼 자체가 없다
    make_user("mgr", ["관리자"])
    acts = [a["id"] for a in _def(login_as("mgr"), "/api/v1/if/FrmWIFOutbox").json()["def"]["actions"]]
    assert acts == ["resend", "hold", "cancel", "body"]
    with db() as s:
        a = s.scalars(select(SyAction).where(SyAction.action_cd == "IF.OUTBOX.RESEND")).one()
        for row in s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq)):
            s.delete(row)
    c = login_as("mgr")
    assert [a["id"] for a in _def(c, "/api/v1/if/FrmWIFOutbox").json()["def"]["actions"]] == ["body"]
    r = c.post("/api/v1/if/FrmWIFOutbox/actions/resend", json={"rows": [{"outbox_seq": 1}]})
    assert r.status_code == 403


def test_menu_tree(admin, make_user, login_as):
    m = admin.get("/api/v1/sy/menu").json()
    names = [n["name"] for n in m["menu"]]
    assert names[:2] == ["운영/기본", "인사"]
    first_menu = m["menu"][0]["children"][0]
    screen = first_menu["children"][0]
    assert {"id", "name", "program_id", "api_prefix", "module", "can_read"} <= set(screen)
    assert all(s["program_id"] != "FrmWSYOrgChart" for n in m["menu"] for pm in n["children"] for s in pm["children"])  # 2차 숨김
    assert any(pm["id"] == "INT-001" for pm in m["proc_menus"])
    make_user("buyer", ["구매/수입"])
    m2 = login_as("buyer").get("/api/v1/sy/menu").json()
    ids = [pm["id"] for n in m2["menu"] for pm in n["children"]]
    own = {pm[0] for pm in ERP01_PROC_MENUS}  # 다른 모듈이 자기 프로세스 메뉴를 이 그룹에 더해도 ERP 01 메뉴는 권한 받은 것만 보인다
    assert sorted(i for i in ids if i in own) == ["BAS-001", "BAS-002", "LGS-001"]  # 권한을 받은 프로세스 메뉴만


# ---------------------------------------------------------------- 7.3 확정권한


def _p(s, user_id):
    u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
    from erp.modules.sy.services import is_admin_user, user_group_seqs

    return Principal(user_seq=u.user_seq, user_id=user_id, is_admin=is_admin_user(s, u.user_seq),
                     group_seqs=tuple(user_group_seqs(s, u.user_seq)))


def test_check_confirm(make_user, db):
    make_user("pm", ["프로젝트"])
    with db() as s:
        p = _p(s, "pm")
        # 3: 권한 행이 없으면 403
        with pytest.raises(Forbidden):
            check_confirm("프로젝트", p, session=s)
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "프로젝트")).one()
        s.add(SyConfirmAuth(confirm_target=code("1020", "프로젝트"), group_seq=g.group_seq, can_confirm=True, can_cancel=False))
        s.flush()
        check_confirm("프로젝트", p, session=s)
        with pytest.raises(Forbidden):
            check_confirm("프로젝트", p, cancel=True, session=s)
        # 1: 확정기능사용여부가 꺼진 업무(구매요청)는 확정 화면을 쓰지 않는다
        with pytest.raises(Conflict):
            check_confirm("구매요청", p, session=s)
        # 2: 결재 연동이 사용인 업무(프로젝트실행예산 ↔ PjtBudget)는 확정 버튼이 막힌다. 확정취소는 3을 따른다
        s.add(SyConfirmAuth(confirm_target=code("1020", "프로젝트실행예산"), user_seq=p.user_seq, can_confirm=True,
                            can_cancel=True))
        s.flush()
        with pytest.raises(Conflict):
            check_confirm("프로젝트실행예산", p, session=s)
        check_confirm("프로젝트실행예산", p, cancel=True, session=s)
        # Administrator는 3단계 통과
        check_confirm("프로젝트", _p(s, "admin"), session=s)
        assert s.get(SyConfirmUse, code("1020", "구매요청")).use_yn is False
