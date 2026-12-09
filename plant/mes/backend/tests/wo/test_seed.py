"""02 작업지시 기준 seed 검증: 코드(3.1), 환경설정(3.2), 화면(2)·메뉴 그림(4.1), 기능 권한(8.2), 화면 예외(8.1), 배분 후보(3.3), 예약 작업(4.6)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.md.models import MdProc, MdWorkcenter
from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyFunc, SyGroupFuncAuth, SyJob, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram, SyUserGroup,
)
from mes.modules.wo.models import WoProcWc
from mes.modules.wo.seed import s400_base

FOLDER = "[MES] 현장공정"


def _exc(s, pid, group_cd):
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                             SyProgExcept.group_seq == g.group_seq)).first()
    return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)


def test_codes_2501_to_2511(db):  # 02 3.1
    with db() as s:
        majors = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("25%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in majors] == [str(n) for n in range(2501, 2512)]
        assert all(m.is_fixed and m.owner_doc == "02" and m.code_owner == "MES" for m in majors)
        n_minor = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("25%")))
        assert n_minor == sum(len(m[2]) for m in s400_base.MAJORS) == 59
        assert code("2501", "접수", session=s) == "2501001"
        assert code("2501", "취소", session=s) == "2501006"
        assert code("2502", "공정완료취소", session=s) == "2502015"  # 15개 중 끝
        assert code("2503", "같음", session=s) == "2503009"
        assert code("2504", "보류", session=s) == "2504005"
        assert code("2505", "주야", session=s) == "2505003"
        assert code("2506", "용접사", session=s) == "2506002"
        assert code("2507", "차단", session=s) == "2507003"
        assert code("2508", "자격만료", session=s) == "2508002"
        assert code("2511", "매일재확인", session=s) == "2511004"


def test_erp_codes_6011_6012_owned_by_02(db):  # 02 3.1 아래 표(ERP 수신 코드는 01 seed가 이미 넣었다)
    with db() as s:
        assert code("6011", "재작업", session=s) == "6011002"
        assert code("6012", "완료", session=s) == "6012002"


def test_env_items(db):  # 02 3.2
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_key.like("wo.%")))}
        assert set(envs) == {e[0] for e in s400_base.ENVS} and len(envs) == 7
        assert all(e.env_node == "현장공정" and e.owner_doc == "02" for e in envs.values())
        assert envs["wo.pop_lookahead_days"].env_value == "7" and envs["wo.board_days"].env_value == "14"
        assert envs["wo.dispatch_lead_days"].env_value == "3" and envs["wo.sort_gap"].env_value == "10"
        assert envs["wo.weld_proc_cds"].env_value == "P50" and envs["wo.weld_proc_cds"].value_type == "text"
        assert envs["wo.qual_warn_in_period"].value_type == "check" and envs["wo.qual_warn_in_period"].env_value == "1"
        assert envs["wo.log_years"].env_value == "10"


def test_programs_9(db):  # 02 2절: 화면 9개(1차 8, 2차 1), 모두 관리 화면
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "02"))}
        assert sorted(ps) == [f"02-0{i}" for i in range(1, 10)]
        assert [p.program_id for p in ps.values() if p.phase == 2] == ["02-09"]
        assert all(p.api_prefix == f"wo/{pid}" and p.route == f"/s/{pid}" for pid, p in ps.items())
        assert not any(p.ext_access for p in ps.values())  # 관리 화면에는 켜지 않는다(01 8.1 끝)
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        assert all(p.proc_menu_seq == folder.proc_menu_seq for p in ps.values())
        assert ps["02-02"].program_name == "작업지시배분" and ps["02-07"].program_name == "공정별배분워크센터등록"
        assert ps["02-08"].program_name == "작업지시목록"


def test_process_menu_figure(db):  # 02 4.1
    with db() as s:
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        items = {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == folder.proc_menu_seq))}
        for disp, *_ in s400_base.FIG:
            assert disp in items
        by_serl = {i.serl: i.disp_name for i in items.values()}
        first = items["ERP 작업지시 수신(IF-MES-02)"]
        assert first.elem_kind == "연결" and [by_serl[int(n)] for n in first.link_to_serl.split(",")] == ["02-01 작업지시접수"]
        assert items["용접 자격 확인(04 welder_check)"].elem_kind == "판단"
        assert items["02-02 작업지시배분"].program_seq is not None
        assert [by_serl[int(n)] for n in items["02-02 작업지시배분"].link_to_serl.split(",")] == [
            "02-03 작업지시관리", "용접 자격 확인(04 welder_check)"]


def test_funcs_and_grants(db):  # 02 8.2
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "02"))}
        assert set(fs) == {"WO.DISPATCH", "WO.ASSIGN", "WO.SEQ", "WO.PROC_WC"}
        assert all(f.func_kind == "SCR" for f in fs.values())

        def granted(fcd):
            q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
                 .where(SyGroupFuncAuth.func_seq == fs[fcd].func_seq))
            return sorted(s.scalars(q))

        assert granted("WO.DISPATCH") == ["PRODCTL"] and granted("WO.PROC_WC") == ["PRODCTL"]
        assert granted("WO.ASSIGN") == ["FOREMAN", "PRODCTL"] and granted("WO.SEQ") == ["FOREMAN", "PRODCTL"]


def test_screen_exceptions(db):  # 02 8.1
    with db() as s:
        assert _exc(s, "02-07", "PRODCTL") == (True, True, True, True)  # RW
        assert _exc(s, "02-07", "FOREMAN") == (False, True, False, False)  # 다른 그룹은 r
        assert _exc(s, "02-07", "QAMGR") == (False, True, False, False)
        assert _exc(s, "02-07", "AUDIT") is None and _exc(s, "02-07", "WORKER") is None  # 폴더 권한이 없는 그룹
        assert _exc(s, "02-06", "AUDIT") == (False, True, False, False)  # AUDIT r을 더한다
        assert _exc(s, "02-02", "FOREMAN") is None and _exc(s, "02-03", "PRODCTL") is None  # 폴더 값 그대로


def test_audit_sees_only_02_06(make_user, login_as):  # 02 8.1: AUDIT은 폴더 권한이 없지만 02-06만 읽는다
    make_user("tw_aud", ["AUDIT"])
    menu = login_as("tw_aud").get("/api/v1/mes/sy/menu").json()
    wo = {sc["program_id"]: sc for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER
          for sc in fo["children"]}
    assert wo["02-06"]["can_read"] is True and wo["02-01"]["can_read"] is False


def test_menu_api_lists_02_screens(admin):  # 02 2절. 화면이 만들어지면 implemented가 true로 바뀐다(02-04~02-07은 조회·등록 화면 에이전트가 만들었다)
    menu = admin.get("/api/v1/mes/sy/menu").json()
    folder = next(fo for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER)
    wo = {sc["program_id"]: sc for sc in folder["children"] if sc["program_id"].startswith("02-")}
    assert sorted(wo) == [f"02-0{i}" for i in range(1, 8)]  # 2차 02-09와 버튼으로 여는 출력 02-08(그림 요소 없음)은 메뉴에 없다
    assert wo["02-03"]["api_prefix"] == "wo/02-03" and wo["02-03"]["module"] == "wo"
    assert all(wo[f"02-0{i}"]["implemented"] and wo[f"02-0{i}"]["can_read"] for i in range(4, 8))  # 조회·진행조회·이력조회·배분 워크센터 등록
    assert admin.get("/api/v1/mes/wo/02-08/def").status_code == 200  # 출력 화면 02-08은 메뉴에는 없지만 화면 API는 있다
    figure = next(p for p in menu["proc_menus"] if p["id"] == "MES-WO")
    assert any(it["program_id"] == "02-02" for it in figure["items"]) and figure["links"]


def test_proc_wc_candidates(db):  # 02 3.3: 공정 × 워크센터 10행, WC151만 ERP 등록 아님
    with db() as s:
        rows = list(s.scalars(select(WoProcWc)))
        assert len(rows) == 10
        procs = {p.proc_seq: p.proc_cd for p in s.scalars(select(MdProc))}
        wcs = {w.wc_seq: w.wc_cd for w in s.scalars(select(MdWorkcenter))}
        pairs = {(procs[r.proc_seq], wcs[r.wc_seq]): r for r in rows}
        assert ("P50", "WC150") in pairs and pairs[("P50", "WC150")].is_erp
        assert ("P50", "WC151") in pairs and not pairs[("P50", "WC151")].is_erp and "오세훈" in pairs[("P50", "WC151")].reason
        assert ("P10", "WC110") in pairs and ("P90", "WC190") in pairs


def test_daily_job_registered(db):  # 02 4.6
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "WO.DAILY")).one()
        assert j.job_kind == code("1520", "매일", session=s) and (j.run_time.hour, j.run_time.minute) == (5, 20)
        assert j.prereq_tasks == "WD.QUAL.DAILY" and j.owner_doc == "02"
        nt = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one()
        assert "WO.DAILY" in nt.prereq_tasks.split(",")  # 01 seed가 이미 선행으로 넣었다
