"""03 POP 실적·자재 기준 seed 검증: 코드(3.1), 환경설정(3.2), 화면(2)·메뉴 그림(4.1), 기능 권한(8.2), 화면 예외(8.1), 공정별 패널(3.3), 예약 작업(4.8)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.md.models import MdPlant, MdProc
from mes.modules.pp.models import PpPanelMap
from mes.modules.pp.seed import s500_base
from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyFunc, SyGroupFuncAuth, SyJob, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram, SyUserGroup,
)

WO_FOLDER, MAT_FOLDER = "[MES] 현장공정", "[MES] 자재식별"


def _exc(s, pid, group_cd):
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                             SyProgExcept.group_seq == g.group_seq)).first()
    return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)


def test_codes_3501_to_3518(db):  # 03 3.1
    with db() as s:
        majors = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("35%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in majors] == [str(n) for n in range(3501, 3519)]
        assert all(m.owner_doc == "03" and m.code_owner == "MES" for m in majors)
        fixed = {m.major_cd for m in majors if not m.is_fixed}
        assert fixed == {"3504", "3506", "3513"}  # 고정이 아닌 대분류(소분류를 화면에서 더할 수 있다)
        n_minor = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("35%")))
        assert n_minor == sum(len(m[2]) for m in s500_base.MAJORS) == 90
        assert code("3501", "작업중", session=s) == "3501001" and code("3501", "취소", session=s) == "3501003"
        assert code("3502", "강제종료", session=s) == "3502003"
        assert code("3503", "호출취소", session=s) == "3503023"  # 23개 중 끝
        assert code("3503", "공정완료취소", session=s) == "3503017"
        assert code("3504", "검사대기", session=s) == "3504002"
        assert code("3505", "품질", session=s) == "3505002"
        assert code("3508", "품질검사", session=s) == "3508002"
        assert code("3509", "출고취소", session=s) == "3509004"
        assert code("3511", "불일치", session=s) == "3511003"
        assert code("3514", "분할", session=s) == "3514004"
        assert code("3517", "상위투입", session=s) == "3517003"
        assert code("3518", "사내제작품", session=s) == "3518002"


def test_extra_columns_call_kind(db):  # 03 3.1: 3504 `권하는 호출구분`, 3506 `호출구분`(추가 열, 코드 3505)
    with db() as s:
        m4, m6 = s.get(SyCodeMajor, "3504"), s.get(SyCodeMajor, "3506")
        assert (m4.attr1_name, m4.attr1_type, m4.attr1_ref) == ("권하는 호출구분", "code", "3505")
        assert (m6.attr1_name, m6.attr1_type, m6.attr1_ref) == ("호출구분", "code", "3505")
        assert s.get(SyCode, "3504002").attr1 == "3505002"  # 검사대기 → 품질(7.5절 예)
        assert s.get(SyCode, "3504001").attr1 is None
        assert s.get(SyCode, "3506005").attr1 == "3505002"  # 검사 요청 → 품질


def test_env_items(db):  # 03 3.2
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where((SyEnv.env_key.like("pp.%")) | (SyEnv.env_key.like("mt.%"))))}
        assert set(envs) == {e[0] for e in s500_base.ENVS} and len(envs) == 17
        assert all(e.env_node == "POP실적·자재" and e.owner_doc == "03" for e in envs.values())
        assert envs["pp.refresh_sec"].env_value == "30" and envs["pp.auto_close_grace_min"].env_value == "60"
        assert envs["pp.open_max_hours"].env_value == "12" and envs["pp.start_cancel_min"].env_value == "30"
        assert envs["pp.self_edit_days"].env_value == "0" and envs["pp.call_escalate_min"].env_value == "15"
        assert envs["pp.call_quality_crew"].env_value == "WC170-A"
        assert (envs["pp.labor_over_ratio"].env_value, envs["pp.labor_under_ratio"].env_value) == ("1.2", "0.5")
        assert envs["mt.verify_before_input"].value_type == "check" and envs["mt.verify_before_input"].env_value == "1"
        assert envs["mt.other_wo_input"].env_value == "경고" and envs["mt.recv_wait_hours"].env_value == "24"
        assert envs["mt.cut_kerf_mm"].env_value == "3" and envs["mt.label_size"].env_value == "100x50"


def test_programs_23(db):  # 03 2절: 화면 23개(1차 22, 2차 1). 관리 12, POP 11
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "03"))}
        assert len(ps) == 23
        admin_ids = sorted(p for p in ps if not p.startswith("P"))
        assert admin_ids == [f"03-{i:02d}" for i in range(1, 13)]
        assert sorted(p for p in ps if p.startswith("P")) == [f"P03-{i:02d}" for i in range(1, 12)]
        assert [p.program_id for p in ps.values() if p.phase == 2] == ["03-05"]
        for pid in ("03-01", "03-02", "03-03", "03-04", "03-05", "03-12"):  # module pp
            assert ps[pid].api_prefix == f"pp/{pid}"
        for pid in ("03-06", "03-07", "03-08", "03-09", "03-10", "03-11"):  # module mt
            assert ps[pid].api_prefix == f"mt/{pid}"
        folders = {m.proc_menu_seq: m.proc_menu_name for m in s.scalars(select(SyProcMenu))}
        assert folders[ps["03-03"].proc_menu_seq] == WO_FOLDER and folders[ps["03-12"].proc_menu_seq] == WO_FOLDER
        assert folders[ps["03-06"].proc_menu_seq] == MAT_FOLDER and folders[ps["03-10"].proc_menu_seq] == MAT_FOLDER
        pop = [p for pid, p in ps.items() if pid.startswith("P")]
        assert all(p.ext_access and p.api_prefix is None and p.proc_menu_seq is None for p in pop)  # 01 8.1 끝
        assert not any(p.ext_access for pid, p in ps.items() if not pid.startswith("P"))
        assert ps["P03-01"].program_name == "POP 메인" and ps["03-12"].program_name == "공정별패널등록"


def test_process_menu_figures(db):  # 03 4.1
    with db() as s:
        def items(folder):
            m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == folder)).one()
            return {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq))}

        wo, mat = items(WO_FOLDER), items(MAT_FOLDER)
        for disp, *_ in s500_base.FIG_WO:
            assert disp in wo
        for disp, *_ in s500_base.FIG_MAT:
            assert disp in mat
        assert "02-03 작업지시관리" in wo  # 02가 놓은 앞부분과 한 그림
        by_serl = {i.serl: n for n, i in wo.items()}
        assert "P03-01 POP 메인" in [by_serl[int(n)] for n in wo["02-03 작업지시관리"].link_to_serl.split(",")]
        assert len(wo["02-03 작업지시관리"].link_to_serl.split(",")) == 1  # 한 번만 더한다
        assert mat["용해번호 대조"].elem_kind == "판단"
        assert mat["ERP 프로젝트자재출고(IF-MES-09)"].elem_kind == "연결"


def test_funcs_18_and_grants(db):  # 03 8.2
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "03"))}
        assert len(fs) == 18
        assert {c for c, f in fs.items() if f.func_kind == "SCR"} == {"PP.EDIT.ADMIN", "MT.MISMATCH.RELEASE", "MT.TAG.VOID",
                                                                      "MT.PIECE.SCRAP", "MT.LOT.SPLIT", "PP.PANEL.SET"}

        def granted(fcd):
            q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
                 .where(SyGroupFuncAuth.func_seq == fs[fcd].func_seq))
            return sorted(s.scalars(q))

        assert granted("PP.WORK") == ["FOREMAN", "INSPECTOR", "WORKER"]
        assert granted("PP.PROC_DONE") == ["FOREMAN", "INSPECTOR"]  # 작업자에게는 주지 않는다(8.2절)
        assert granted("PP.EDIT.CREW") == ["FOREMAN"]
        assert granted("PP.CONFIRM") == ["FOREMAN", "PRODCTL"]
        assert granted("MT.MISMATCH.RELEASE") == ["QAMGR"]
        assert granted("MT.TAG.VOID") == ["PRODCTL", "QAMGR"]
        assert granted("MT.LOT.SPLIT") == ["PRODCTL"] and granted("PP.PANEL.SET") == ["SYSADMIN"]


def test_screen_exceptions(db):  # 03 8.1
    with db() as s:
        assert _exc(s, "03-04", "INSPECTOR") == (True, True, True, True)
        for pid in ("03-07", "03-08"):
            assert _exc(s, pid, "INSPECTOR") == (True, True, True, True) and _exc(s, pid, "QAMGR") == (True, True, True, True)
        assert _exc(s, "03-02", "AUDIT") == (False, True, False, False)
        assert _exc(s, "03-12", "SYSADMIN") == (True, True, True, True)
        assert _exc(s, "03-12", "PRODCTL") == (False, True, False, False)  # 다른 그룹은 r
        assert _exc(s, "03-03", "QAMGR") == (False, True, False, False)
        assert _exc(s, "03-03", "PRODCTL") is None and _exc(s, "03-03", "FOREMAN") is None  # 폴더 값
        assert _exc(s, "03-01", "INSPECTOR") is None and _exc(s, "03-10", "QAMGR") is None


def test_menu_api_lists_03_screens_not_implemented(admin):  # 03 2절. 화면이 만들어지면 implemented가 true로 바뀐다(그때 이 시험을 고친다)
    menu = admin.get("/api/v1/mes/sy/menu").json()
    folders = {fo["name"]: fo for main in menu["menu"] for fo in main["children"]}
    wo = {sc["program_id"]: sc for sc in folders[WO_FOLDER]["children"] if sc["program_id"].startswith("03-")}
    mat = {sc["program_id"]: sc for sc in folders[MAT_FOLDER]["children"] if sc["program_id"].startswith("03-")}
    assert sorted(wo) == ["03-01", "03-02", "03-03", "03-04", "03-12"]  # 2차 03-05는 메뉴에 없다
    assert sorted(mat) == [f"03-{i:02d}" for i in range(6, 12)]
    assert wo["03-12"]["api_prefix"] == "pp/03-12" and mat["03-07"]["api_prefix"] == "mt/03-07"
    assert mat["03-07"]["module"] == "mt"
    assert not any(p.startswith("P03") for p in {**wo, **mat})  # POP 화면은 관리 화면 메뉴에 없다
    ids = {it["program_id"] for pm in menu["proc_menus"] for it in pm["items"]}
    assert {"P03-01", "03-06", "P03-10"} <= ids


def test_panel_map_3_3(db):  # 03 3.3: 공정마다 ⑦ QI_POINT, ⑥은 P10·P50·P60·P70·P80만
    with db() as s:
        plant = s.scalars(select(MdPlant).where(MdPlant.use_yn == True).order_by(MdPlant.plant_seq)).first()  # noqa: E712
        procs = {p.proc_seq: p.proc_cd for p in s.scalars(select(MdProc))}
        slot6, slot7 = code("3508", "작업조건", session=s), code("3508", "품질검사", session=s)
        rows = list(s.scalars(select(PpPanelMap).where(PpPanelMap.plant_seq == plant.plant_seq)))
        work = {procs[r.proc_seq]: (r.panel_cd, r.owner_doc) for r in rows if r.slot == slot6}
        assert work == {"P10": ("PP_CUT", "03"), "P50": ("WD_WELD", "04"), "P60": ("HT_PWHT", "04"),
                        "P70": ("QI_NDE", "05"), "P80": ("QI_HYDRO", "05")}
        quality = {procs[r.proc_seq]: r.panel_cd for r in rows if r.slot == slot7}
        assert len(quality) == 9 and set(quality.values()) == {"QI_POINT"}


def test_jobs_registered(db):  # 03 4.8
    with db() as s:
        a = s.scalars(select(SyJob).where(SyJob.task_name == "PP.OPEN.CLOSE")).one()
        b = s.scalars(select(SyJob).where(SyJob.task_name == "PP.WATCH")).one()
        assert a.job_kind == b.job_kind == code("1520", "간격", session=s)
        assert (a.interval_min, b.interval_min) == (10, 1) and a.prereq_tasks is None and b.prereq_tasks is None
        assert a.owner_doc == b.owner_doc == "03"


def test_numbering_rules_exist_in_01_seed(db):  # 03 3.4: 채번 규칙 4개는 01 seed에 이미 있다
    from mes.modules.sy.models import SyExtKeyRule

    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(SyExtKeyRule))}
        assert rules["PP_RESULT"].pattern == "WR(A)(B)" and rules["MT_IDTAG"].pattern == "MI(A)(B)"
        assert rules["MT_PIECE"].pattern == "(P)-(B)" and rules["MT_PROD_LOT"].pattern == "(P)-(B)"
        assert all(rules[c].owner_doc == "03" for c in ("PP_RESULT", "MT_IDTAG", "MT_PIECE", "MT_PROD_LOT"))
