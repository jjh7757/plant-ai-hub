"""01 7.1절 화면·기능 권한, 7.2절 데이터 권한(공장·등급·문서 열람), 메뉴 API, 코드·코드도움 API, 계정 처리(9.5절)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.screen import Action, F, Screen, screen
from plant_common.web import Principal

from mes import core
from mes.modules.sy.models import SyProcMenuItem, SyProgExcept, SyProgram, SyUser
from mes.modules.sy.seed.s110_menus import add_program, proc_menu
from mes.modules.sy.seed.s120_groups import add_data_auth, add_func, add_group, grant_except
from mes.modules.sy.services import screen_auth

# ---------------------------------------------------------------- 시험용 화면(공용 라우터의 권한 경로를 보려고)

TEST_PID = "T9-01"


@screen(TEST_PID)
class _TestScreen(Screen):
    module = "sy"
    name = "시험화면"
    kind = "조회"
    cond = [F("q", "검색")]
    actions = [Action(id="enroll", label="시험처리", need="read", scope="none", action_cd="SY.TERM.ENROLL")]

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {}}

    def action_enroll(self, ctx, key, rows, params):
        return {"message": "ok"}


def _place_in_figure(s, p: SyProgram, menu: str) -> None:
    """화면을 그 폴더의 프로세스 메뉴 그림 요소로 놓는다(메뉴에는 그림에 놓인 화면만 나온다)."""
    m = proc_menu(s, menu)
    serl = (s.scalar(select(func.max(SyProcMenuItem.serl)).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq)) or 0) + 1
    s.add(SyProcMenuItem(proc_menu_seq=m.proc_menu_seq, serl=serl, disp_name=p.program_name, elem_kind="화면",
                         program_seq=p.program_seq, pos_x=0, pos_y=0, sort_order=serl))
    s.flush()


def _test_program(db, menu="[MES] 현장공정", *, placed=True):
    with db() as s:
        p = add_program(s, TEST_PID, "시험화면", menu, "조회", 1, module="sy", owner_doc="01")
        if placed:
            _place_in_figure(s, p, menu)


def _who(db, user_id) -> Principal:
    """그 사용자로 로그인했을 때의 Principal(권한 처리에 넘기는 값)."""
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq, is_admin=bool(u.is_super))


def _auth(db, user_id, pid):
    p = _who(db, user_id)
    with db() as s:
        a = screen_auth(s, p, pid)
        return (a.can_rw, a.can_read, a.can_excel, a.can_print)


# ---------------------------------------------------------------- 7.1 화면 권한


def test_71_step1_super_has_all(db):  # 01 7.1 1
    assert _auth(db, "mesadmin", "01-09") == (True, True, True, True)


def test_71_step2_external_locked_even_with_user_except(db, make_user):  # 01 7.1 2: 외부직원 + ext_access 꺼짐 → 잠김
    u = make_user("text", ["WORKER"], ext=True)
    with db() as s:
        grant_except(s, "01-15", "RW", worker_seq=u.worker_seq)
    assert _auth(db, "text", "01-15") == (False, False, False, False)


def test_71_step2_external_drops_groups_without_allow_ext(db, make_worker):  # 01 7.1 2: 외부직원 허용 꺼진 그룹 제외
    w = make_worker("TX001", ext=True, groups=["WORKER", "FOREMAN"])
    with db():
        assert core.has_func(w, "POP.LOGIN") is True  # WORKER(허용)
        assert core.has_func(w, "POP.DOC.EXTRACT") is False  # FOREMAN(허용 안 함) 몫은 빠진다
    w2 = make_worker("TX002", ext=False, groups=["FOREMAN"])
    with db():
        assert core.has_func(w2, "POP.DOC.EXTRACT") is True


def test_71_step3_user_except_wins(db, make_user):  # 01 7.1 3: 사용자 예외가 있으면 그 값이 결과
    u = make_user("tue", ["VIEWER"])
    assert _auth(db, "tue", "01-15")[1] is True
    with db() as s:
        grant_except(s, "01-15", "-", worker_seq=u.worker_seq)
        grant_except(s, "01-09", "RW", worker_seq=u.worker_seq)
    assert _auth(db, "tue", "01-15") == (False, False, False, False)
    assert _auth(db, "tue", "01-09") == (True, True, True, True)


def test_71_step4_group_except_then_menu(db, make_user):  # 01 7.1 4: 그룹 예외 → 폴더 권한 → 없음
    make_user("tpc", ["PRODCTL"])
    assert _auth(db, "tpc", "01-09") == (False, False, False, False)  # 그룹 예외(모두 끔)
    assert _auth(db, "tpc", "01-02") == (True, True, True, True)  # 그룹 예외 RW
    assert _auth(db, "tpc", "01-15") == (False, True, True, False)  # 폴더 R
    assert _auth(db, "tpc", "01-31") == (False, True, False, False)  # 연동관리 r
    make_user("twk", ["WORKER"])
    assert _auth(db, "twk", "01-15") == (False, False, False, False)  # 둘 다 없음


def test_71_step5_or_and_rw_implies_read(db, make_user):  # 01 7.1 5: 그룹 값을 칸마다 OR, 읽고쓰기면 읽기
    make_user("tor", ["QAMGR", "VIEWER"])
    assert _auth(db, "tor", "01-21") == (False, True, False, False)  # QAMGR r + VIEWER 끔
    assert _auth(db, "tor", "01-19") == (True, True, True, True)  # QAMGR RW
    u = make_user("trw", ["VIEWER"])
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "01-15")).one()
        s.add(SyProgExcept(program_seq=p.program_seq, worker_seq=u.worker_seq, can_rw=True, can_read=False,
                           can_excel=False, can_print=False))
    assert _auth(db, "trw", "01-15")[:2] == (True, True)


def test_71_menuless_screen_open_to_all(db, make_user):  # 01 12: 메뉴 밖 화면(01-23 알림함)
    make_user("tnt", ["WORKER"])
    assert _auth(db, "tnt", "01-23")[:2] == (True, True)


def test_71_menuless_other_screen_locked(db, make_user):  # 01 7.1·12: 메뉴 없는 시험 화면은 허용 목록(01-23)에 없으면 잠긴다
    make_user("tnt2", ["WORKER"])
    make_user("tnt3", ["VIEWER"])
    with db() as s:
        add_program(s, "T9-77", "메뉴밖시험화면", None, "조회", 1, module="sy", owner_doc="01")
    assert _auth(db, "tnt2", "T9-77") == (False, False, False, False)
    assert _auth(db, "tnt3", "T9-77") == (False, False, False, False)
    assert _auth(db, "mesadmin", "T9-77") == (True, True, True, True)


def test_71_func_rules(db, make_user):  # 01 7.1 기능 권한: 사용여부 꺼짐 → 화면 권한만, 없는 기능 → 거짓
    u = make_user("tfn", ["VIEWER"])
    with db() as s:
        assert core.has_func(u.worker_seq, "SY.TERM.ENROLL") is False
        f = add_func(s, "TS.FUNC.OFF", "시험기능", "SCR", "01", use_yn=False)
        assert f.use_yn is False
        assert core.has_func(u.worker_seq, "TS.FUNC.OFF") is True
        assert core.has_func(u.worker_seq, "TS.NO.SUCH") is False
    admin = _who(db, "mesadmin")
    with db():
        assert core.has_func(admin, "TS.NO.SUCH") is True  # 설치 관리자(7.1 1)


def test_71_screen_api_uses_provider(db, make_user, login_as, admin):  # 01 7.1 @screen: 읽기 없으면 403, 기능 없으면 403
    _test_program(db)
    make_user("tsa", ["VIEWER"])  # 현장공정 r
    make_user("tsw", ["WORKER"])
    assert login_as("tsw").get(f"/api/v1/mes/sy/{TEST_PID}/def").status_code == 403
    c = login_as("tsa")
    r = c.get(f"/api/v1/mes/sy/{TEST_PID}/def")
    assert r.status_code == 200 and r.json()["auth"]["can_rw"] is False
    assert [a["id"] for a in r.json()["def"]["actions"]] == []  # 기능 없는 버튼은 정의에서 빠진다
    assert c.post(f"/api/v1/mes/sy/{TEST_PID}/actions/enroll", json={}).status_code == 403
    assert admin.post(f"/api/v1/mes/sy/{TEST_PID}/actions/enroll", json={}).status_code == 200
    from mes.modules.sy.models import SyProgUseLog

    with db() as s:  # 7.15 프로그램 사용 기록
        assert s.scalars(select(SyProgUseLog)).first() is not None


# ---------------------------------------------------------------- 7.2 공장 범위


def test_72_plant_step3_own_plant_read_only(db, make_worker, make_plant):  # 01 7.2 공장 3
    make_plant("TP2")
    with db() as s:  # seed 그룹에는 모두 P1 읽기·쓰기 행이 붙으므로, 공장 행이 없는 시험용 그룹으로 본다
        add_group(s, "TGF3", "시험그룹(공장 행 없음)")
    w = make_worker("TF001", plant="TP1", groups=["TGF3"])
    with db() as s:
        tp1 = core.data_scope(w, "공장")["read"]
        from mes.modules.md.models import MdWorker

        assert tp1 == [s.get(MdWorker, w).plant_seq]
        assert core.data_scope(w, "공장")["write"] == []


def test_72_plant_step2_groups_null_is_all(db, make_worker, make_plant):  # 01 7.2 공장 2: 그룹 행 합침, NULL은 모든 공장
    p2 = make_plant("TP2")
    with db() as s:  # seed 그룹(VIEWER 등)은 P1 쓰기 행도 가지므로, 전체 읽기 행만 가진 시험용 그룹으로 본다
        add_group(s, "TGV2", "시험그룹(전체 읽기)")
        add_data_auth(s, "공장", group_cd="TGV2", plant_seq=None, read=True)
    w = make_worker("TV001", plant="TP1", groups=["TGV2"])
    with db():
        sc = core.data_scope(w, "공장")
        assert p2 in sc["read"] and len(sc["read"]) >= 2 and sc["write"] == []


def test_72_plant_step1_worker_rows_only(db, make_worker, make_plant):  # 01 7.2 공장 1: 작업자 행이 있으면 그것만
    p2 = make_plant("TP2")
    w = make_worker("TV002", plant="TP1", groups=["VIEWER"])
    with db() as s:
        add_data_auth(s, "공장", worker_seq=w, plant_seq=p2, read=True, write=True)
        assert core.data_scope(w, "공장") == {"read": [p2], "write": [p2]}


def test_72_super_all_plants(db, make_plant):  # 01 12: 설치 관리자는 모든 공장
    p = make_plant("TP1")
    with db():
        sc = core.data_scope(_who(db, "mesadmin"), "공장")
        assert p in sc["read"] and p in sc["write"]


# ---------------------------------------------------------------- 7.2 등급 상한


def test_72_grade_steps(db, make_worker):  # 01 7.2 등급 1~4
    internal = make_worker("TG001", groups=["VIEWER"])
    ext = make_worker("TG002", ext=True, groups=["WORKER"])
    qa = make_worker("TG003", groups=["QAMGR", "VIEWER"])
    with db() as s:
        g = lambda n: core.code("1511", n)  # noqa: E731
        assert core.grade_ceiling(internal) == g("대외비")  # 3 내부 기본
        assert core.grade_ceiling(ext) == g("사내")  # 3 외부 기본
        assert core.grade_ceiling(qa) == g("통제기술")  # 2 그룹 행 중 가장 높은 값
        add_data_auth(s, "등급", worker_seq=qa, max_grade="공개")
        assert core.grade_ceiling(qa) == g("공개")  # 1 작업자 행이 앞선다
        add_data_auth(s, "등급", worker_seq=ext, max_grade="통제기술")
        assert core.grade_ceiling(ext) == g("사내")  # 4 외부직원은 doc.ext_max_grade를 넘지 않는다
        assert core.data_scope(internal, "등급") == g("대외비")
        assert core.grade_ceiling(_who(db, "mesadmin")) == g("통제기술")


# ---------------------------------------------------------------- 7.2 문서 열람 판정 (표의 줄마다)


def _v(db, who, grade, ch, kind=None, extract=None):
    with db():
        return core.can_view_doc(who, grade, ch, kind, extract).to_json()


def test_72_view_row1_public(db, make_worker):  # 줄 1: 공개 → 허용, 워터마크 없음, 내려받기·인쇄는 관리 화면만
    w = make_worker("TD001", groups=["VIEWER"])
    assert _v(db, w, "공개", "관리화면") == {"result": "허용", "watermark": False, "download": True, "print": True,
                                          "reason": None}
    r = _v(db, w, "공개", "POP")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("허용", False, False, False)


def test_72_view_row2_pop_within_ceiling(db, make_worker):  # 줄 2: 등급 ≤ 상한, POP → 워터마크, 내려받기·인쇄 없음
    w = make_worker("TD002", groups=["WORKER"])
    r = _v(db, w, "대외비", "POP")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("허용", True, False, False)


def test_72_view_row3_admin_below_block(db, make_worker):  # 줄 3: 관리 화면, 등급 < 대외비 → 내려받기, 출력 권한이면 인쇄
    w = make_worker("TD003", groups=["VIEWER"])
    r = _v(db, w, "사내", "관리화면")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("허용", False, True, True)


def test_72_view_row4_admin_secret(db, make_worker):  # 줄 4: 관리 화면, 등급 ≥ 대외비 → 워터마크, 내려받기·인쇄 없음
    w = make_worker("TD004", groups=["QAMGR"])
    r = _v(db, w, "통제기술", "관리화면")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("허용", True, False, False)


def test_72_view_row5_extract(db, make_worker):  # 줄 5: 등급 > 상한, 작업표준서, 발췌본 ≤ 상한, POP → 발췌본(반장 확인)
    ext = make_worker("TD005", ext=True, groups=["WORKER"])  # 상한 사내
    r = _v(db, ext, "대외비", "POP", "작업표준서", "사내")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("발췌본", True, False, False)
    with db():
        r2 = core.can_view_doc(ext, core.code("1511", "대외비"), core.code("1514", "POP"), core.code("1509", "작업표준서"),
                               core.code("1511", "공개"))
        assert r2.result == "발췌본"  # 코드로 넘겨도 같다


def test_72_view_empty_grade_is_highest(db, make_worker):  # 7.2: 등급이 비었거나 모르는 코드면 통제기술로 본다(닫는 쪽)
    w = make_worker("TD007", groups=["VIEWER"])  # 열람 상한 사내
    for g in (None, "", "알수없는등급", "9999999"):
        r = _v(db, w, g, "관리화면")
        assert r["result"] == "거부", g
    ext = make_worker("TD008", ext=True, groups=["WORKER"])
    assert _v(db, ext, None, "POP")["result"] == "거부"
    q = make_worker("TD009", groups=["QAMGR"])  # 상한 통제기술: 허용이지만 워터마크 있고 내려받기·인쇄 없음
    r = _v(db, q, None, "관리화면")
    assert (r["result"], r["watermark"], r["download"], r["print"]) == ("허용", True, False, False)


def test_72_view_row6_denied(db, make_worker):  # 줄 6: 그 밖 → 거부("열람 등급 초과")
    ext = make_worker("TD006", ext=True, groups=["WORKER"])
    assert _v(db, ext, "대외비", "관리화면", "작업표준서", "사내")["result"] == "거부"  # 관리 화면이면 발췌본 없음
    assert _v(db, ext, "대외비", "POP", "도면", "사내")["result"] == "거부"  # 작업표준서만
    assert _v(db, ext, "대외비", "POP", "작업표준서", None)["result"] == "거부"  # 발췌본 없음
    r = _v(db, ext, "통제기술", "POP", "작업표준서", "대외비")  # 발췌본 등급도 상한 초과
    assert r["result"] == "거부" and r["reason"] == "열람 등급 초과"


# ---------------------------------------------------------------- 9.5 계정 처리


def test_95_system_user_and_user_of_worker(db, make_user, make_worker):  # 01 9.5
    u = make_user("tuw", ["INSPECTOR"])
    w = make_worker("TNOACC", groups=["INSPECTOR"])
    with db() as s:
        assert core.system_user("SYSTEM") == s.scalar(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM"))
        assert core.system_user("SYSTEM-ERP") != core.system_user("SYSTEM")
        assert core.user_of_worker(u.worker_seq) == u.user_seq
        assert core.user_of_worker(w) is None


def test_95_group_members(db, make_user, make_plant):  # 01 9.5: 로그인 가능한 계정만, 공장을 읽을 수 있는 사람만
    p2 = make_plant("TP2")
    with db() as s:  # seed의 INSPECTOR에는 시연 구성원이 있으므로 시험용 그룹으로 센다(공장 행이 없어 자기 공장만 읽는다)
        add_group(s, "TGM", "시험그룹(구성원)")
    a = make_user("tgm1", ["TGM"], plant="TP1")
    make_user("tgm2", ["TGM"], plant="TP1", status="영구중지")
    c = make_user("tgm3", ["TGM"], plant="TP2")
    with db():
        members = core.group_members("TGM")
        assert a.user_seq in members and c.user_seq in members and len(members) == 2
        assert core.group_members("TGM", p2) == [c.user_seq]


# ---------------------------------------------------------------- 메뉴 API (9.4절)


def _screens(menu_json) -> dict[str, dict]:
    out = {}
    for main in menu_json["menu"]:
        for folder in main["children"]:
            for sc in folder["children"]:
                out[sc["program_id"]] = {**sc, "folder": folder["name"]}
    return out


def test_menu_admin(admin):  # 01 2절: 메뉴 밖·2차·POP 화면은 넣지 않는다
    r = admin.get("/api/v1/mes/sy/menu")
    assert r.status_code == 200
    data = r.json()
    sc = _screens(data)
    assert data["menu"][0]["id"] == "MES"
    assert sc["01-07"]["api_prefix"] == "sy/01-07" and sc["01-07"]["module"] == "sy"
    assert sc["01-02"]["api_prefix"] == "md/01-02" and sc["01-32"]["folder"] == "[MES] 연동관리"
    assert sc["01-07"]["implemented"] is True  # @screen 등록됨
    assert not ({"01-01", "01-23", "01-27", "01-28", "01-29", "P01-01"} & set(sc))
    assert len([p for p in sc if p.startswith("01-")]) == 38 - 2 - 3 - 4
    figs = {p["id"]: p for p in data["proc_menus"]}
    bas = figs["MES-BAS"]
    assert bas["items"][0]["kind"] == "연결" and len([lk for lk in bas["links"] if lk["from"] == 1]) == 7


def test_menu_unregistered_screen_not_implemented(db, admin):  # 01 2절: @screen이 없는 화면은 implemented false
    with db() as s:
        p = add_program(s, "T9-02", "미등록시험화면", "[MES] 현장공정", "조회", 1, module="sy", owner_doc="01")
        _place_in_figure(s, p, "[MES] 현장공정")
    sc = _screens(admin.get("/api/v1/mes/sy/menu").json())
    assert sc["T9-02"]["implemented"] is False


def test_menu_locks_and_hides(make_user, login_as):  # 01 7.1 표: 읽기 없으면 자물쇠, 권한 없는 폴더는 빠짐
    make_user("tmv", ["VIEWER"])
    sc = _screens(login_as("tmv").get("/api/v1/mes/sy/menu").json())
    assert sc["01-15"]["can_read"] is True and sc["01-07"]["can_read"] is False
    assert not any(v["folder"] == "[MES] 연동관리" for v in sc.values())
    make_user("tmw", ["WORKER"])
    assert login_as("tmw").get("/api/v1/mes/sy/menu").json()["menu"] == []  # POP만


def test_menu_implemented_screen(db, admin):  # 메뉴 노드의 implemented
    _test_program(db)
    sc = _screens(admin.get("/api/v1/mes/sy/menu").json())
    assert sc[TEST_PID]["implemented"] is True and sc[TEST_PID]["folder"] == "[MES] 현장공정"


# ---------------------------------------------------------------- 코드·코드도움 API


def test_codes_api(admin):  # 백엔드 약속 1절 GET sy/codes/{대분류}
    rows = admin.get("/api/v1/mes/sy/codes/1505").json()
    assert [r["name"] for r in rows] == ["등록대기", "사용", "정지", "폐기"] and rows[0]["code"] == "1505001"


def test_codehelp_plant_read_scope(make_user, login_as, make_plant, db):  # 01 7.2: 코드도움은 읽기 공장만
    make_plant("TP2")
    with db() as s:  # seed 그룹은 모두 P1 행을 가지므로 공장 행이 없는 시험용 그룹으로 본다
        add_group(s, "TGC", "시험그룹(공장 행 없음)")
    make_user("tcf", ["TGC"], plant="TP1")  # 공장 행 없음 → 자기 공장만
    make_user("tcv", ["VIEWER"], plant="TP1")  # 전체 읽기
    r = login_as("tcf").get("/api/v1/mes/sy/codehelp/plant").json()
    assert [x["plant_cd"] for x in r["rows"]] == ["TP1"] and r["value"] == "plant_seq"
    codes = [x["plant_cd"] for x in login_as("tcv").get("/api/v1/mes/sy/codehelp/plant").json()["rows"]]
    assert {"TP1", "TP2"} <= set(codes)


def test_codehelp_worker_and_crew(make_user, make_worker, login_as, db, make_plant):  # 코드도움 worker·crew
    make_user("tch", ["VIEWER"], plant="TP1")
    make_worker("TW901", plant="TP1", name="시험작업자")
    make_worker("TW902", plant="TP1", work_status="퇴직")
    c = login_as("tch")
    rows = c.get("/api/v1/mes/sy/codehelp/worker", params={"q": "TW9"}).json()["rows"]
    assert [r["worker_no"] for r in rows] == ["TW901"] and rows[0]["worker_nm"] == "시험작업자"
    import json

    tp1 = make_plant("TP1")
    ctx = {"ctx": json.dumps({"plant_seq": tp1})}
    assert c.get("/api/v1/mes/sy/codehelp/crew", params=ctx).json()["rows"] == []  # 시험용 공장 TP1에는 작업반이 없다
    with db() as s:
        from mes.modules.md.models import MdCrew

        s.add(MdCrew(plant_seq=tp1, wc_seq=1, crew_cd="TCREW", crew_name="시험작업반", input_kind=core.code("1533", "작업지시"),
                     output_kind=core.code("1534", "단품")))
    rows = c.get("/api/v1/mes/sy/codehelp/crew", params=ctx).json()["rows"]
    assert [r["crew_cd"] for r in rows] == ["TCREW"]
