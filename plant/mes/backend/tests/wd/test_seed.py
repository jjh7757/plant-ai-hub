"""04 용접관리 기준 seed 검증: 코드(3.1), 환경설정(3.2), 이음유형(3.3)·P번호(3.4), 화면(2)·메뉴 그림(4.1), 기능 권한(8.2), 화면 예외(8.1),
알림 규칙(7.17), 예약 작업(4.7), 채번(3.5)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.md.models import MdInspItem
from mes.modules.nt.models import NtRule
from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyExtKeyRule, SyFunc, SyGroupFuncAuth, SyJob, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram,
    SyUserGroup,
)
from mes.modules.wd.models import WdJointType, WdJointTypeNde, WdPnoMap
from mes.modules.wd.seed import s600_base

FOLDER = "[MES] 용접관리"
MAT = "[MES] 자재식별"


def _exc(s, pid, group_cd):
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                             SyProgExcept.group_seq == g.group_seq)).first()
    return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)


def _groups_of(s, func_cd):
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).one()
    q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
         .where(SyGroupFuncAuth.func_seq == f.func_seq))
    return set(s.scalars(q))


def test_codes_4501_to_4524(db):  # 04 3.1
    with db() as s:
        majors = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("45%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in majors] == [str(n) for n in range(4501, 4525)]
        assert all(m.owner_doc == "04" and m.code_owner == "MES" for m in majors)
        assert {m.major_cd for m in majors if not m.is_fixed} == {"4501", "4511"}  # 고정 `—`은 둘
        n_minor = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("45%")))
        assert n_minor == sum(len(m[2]) for m in s600_base.MAJORS) == 113
        assert code("4501", "GTAW", session=s) == "4501001" and code("4501", "SAW", session=s) == "4501005"
        assert code("4503", "자격없음", session=s) == "4503005"
        assert code("4504", "보수", session=s) == "4504007"
        assert code("4508", "PWHT뒤", session=s) == "4508002"
        assert code("4510", "취소", session=s) == "4510006"
        assert code("4514", "판정대기", session=s) == "4514005"
        assert code("4521", "정정", session=s) == "4521014"  # 14개 중 끝
        assert code("4523", "미완", session=s) == "4523003"
        assert code("4524", "정정", session=s) == "4524008"


def test_code_4501_abbr_extra_column(db):  # 04 3.1 추가 열 `약호`
    with db() as s:
        m = s.get(SyCodeMajor, "4501")
        assert m.attr1_name == "약호"
        assert [s.get(SyCode, f"4501{i:03d}").attr1 for i in range(1, 6)] == ["GT", "SM", "GM", "FC", "SA"]


def test_env_items(db):  # 04 3.2
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_key.like("wd.%") | SyEnv.env_key.like("ht.%")))}
        assert set(envs) == {e[0] for e in s600_base.ENVS} and len(envs) == 18
        assert all(e.env_node == "용접" and e.owner_doc == "04" for e in envs.values())
        assert envs["wd.continuity_months"].env_value == "6" and envs["wd.qual_warn_days"].env_value == "30"
        assert envs["wd.repair_max"].env_value == "2" and envs["wd.manual_log_days"].env_value == "30"
        assert envs["wd.fitup_required"].value_type == "check" and envs["wd.fitup_required"].env_value == "1"
        assert envs["wd.done_without_joints"].env_value == "0"  # 해제
        assert envs["wd.cons_exposure_hours"].env_value == "4" and envs["wd.log_years"].env_value == "10"
        assert envs["ht.tc_min"].env_value == "2" and envs["ht.judge_wait_hours"].env_value == "24"
        assert envs["ht.gauge_check"].value_type == "check"


def test_programs_28(db):  # 04 2절: 28개(1차 26, 2차 2), 관리 화면 20 + POP 8
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "04"))}
        admin = sorted(k for k in ps if not k.startswith("P"))
        pop = sorted(k for k in ps if k.startswith("P"))
        assert admin == [f"04-{i:02d}" for i in range(1, 21)] and pop == [f"P04-{i:02d}" for i in range(1, 9)]
        assert sorted(k for k, p in ps.items() if p.phase == 2) == ["04-19", "04-20"]
        for pid in admin:  # 모듈: 04-14·04-15는 ht
            mod = "ht" if pid in ("04-14", "04-15") else "wd"
            assert ps[pid].api_prefix == f"{mod}/{pid}" and ps[pid].route == f"/s/{pid}" and not ps[pid].ext_access
        assert all(ps[pid].api_prefix is None and ps[pid].route == "/pop" and ps[pid].ext_access for pid in pop)  # 외부접근 켬
        folders = {p.proc_menu_seq: s.get(SyProcMenu, p.proc_menu_seq).proc_menu_name for p in ps.values() if p.proc_menu_seq}
        by_folder = {pid: folders[ps[pid].proc_menu_seq] for pid in admin}
        assert {pid for pid, f in by_folder.items() if f == MAT} == {"04-08", "04-09"}
        assert all(f == FOLDER for pid, f in by_folder.items() if pid not in ("04-08", "04-09"))
        assert all(ps[pid].proc_menu_seq is None for pid in pop)
        assert ps["04-01"].program_name == "WPS등록" and ps["04-16"].program_name == "이음유형등록"
        assert ps["04-18"].program_name == "이음일람표출력" and ps["04-20"].program_name == "이음일람표엑셀업로드"
        assert ps["P04-01"].program_name.startswith("용접 패널") and ps["P04-08"].program_name == "내 자격"
        assert s.get(SyCode, ps["04-16"].screen_kind).code_name == "설정" and s.get(SyCode, ps["P04-02"].screen_kind).code_name == "POP"


def test_process_menu_figures(db):  # 04 4.1
    with db() as s:
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        items = {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == folder.proc_menu_seq))}
        assert len(items) == len(s600_base.FIG)
        by_serl = {i.serl: i.disp_name for i in items.values()}
        assert items["04-17 P번호대응등록"].serl < items["04-10 이음일람표"].serl  # 그림 순서
        links = [by_serl[int(n)] for n in items["04-10 이음일람표"].link_to_serl.split(",")]
        assert links == ["04-18 이음일람표출력", "P04-01 용접 패널 WD_WELD"]
        assert items["WD.QUAL.DAILY 05:10"].elem_kind == "연결" and items["04-05 용접사자격현황"].program_seq is not None
        screens = {i.program_seq for i in items.values() if i.program_seq}
        assert len(screens) == sum(1 for e in s600_base.FIG if e[2])
        # 자재식별: 03의 그림 옆에 용접재료 흐름이 붙는다(03 seed가 있으면 화살표도 이어진다)
        mat = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == MAT)).one()
        mitems = {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == mat.proc_menu_seq))}
        assert {"04-09 용접재료건조기록", "04-08 용접재료불출반납", "P04-06 용접재료 불출·반납"} <= set(mitems)
        if "03-07 자재식별표" in mitems:
            tgt = mitems["04-09 용접재료건조기록"].serl
            assert tgt in [int(n) for n in mitems["03-07 자재식별표"].link_to_serl.split(",")]


def test_func_20_and_groups(db):  # 04 8.2
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "04"))}
        assert len(fs) == 20 and set(fs) == {f[0] for f in s600_base.FUNCS}
        assert _groups_of(s, "WD.WPS.EDIT") == {"WELDENG"} and _groups_of(s, "WD.WPS.APPROVE") == {"QAMGR"}
        assert _groups_of(s, "WD.LOG.MANUAL") == {"WELDENG", "FOREMAN"}
        assert _groups_of(s, "WD.CONS.DRY") == {"FOREMAN", "WORKER", "WELDENG"}
        assert _groups_of(s, "WD.WELD.RECORD") == {"WORKER", "FOREMAN"}
        assert _groups_of(s, "WD.REPAIR.PREP") == {"FOREMAN", "INSPECTOR"}
        assert _groups_of(s, "HT.CHARGE.EDIT") == {"WELDENG", "PRODCTL", "FOREMAN"}
        assert _groups_of(s, "HT.CHARGE.JUDGE") == {"WELDENG", "QAMGR"} and _groups_of(s, "HT.LOAD") == {"FOREMAN", "WORKER"}
        assert fs["WD.FITUP.RECORD"].func_kind == "POP" and fs["WD.WPS.EDIT"].func_kind == "SCR"
        assert fs["WD.WPS.EDIT"].remark is None and fs["WD.LOG.MANUAL"].remark == "FOREMAN은 자기 작업반 명단"


def test_screen_exceptions(db):  # 04 8.1: 폴더 값은 바꾸지 않고 화면 예외만 더한다
    with db() as s:
        assert _exc(s, "04-06", "FOREMAN") == (True, True, True, True)  # RW
        assert _exc(s, "04-12", "FOREMAN") == (False, True, True, False)  # R
        assert _exc(s, "04-14", "FOREMAN") == (True, True, True, True) and _exc(s, "04-14", "PRODCTL") == (True, True, True, True)
        assert _exc(s, "04-08", "WELDENG") == (True, True, True, True) and _exc(s, "04-09", "WELDENG") == (True, True, True, True)
        assert _exc(s, "04-16", "QAMGR") == (False, True, True, False) and _exc(s, "04-17", "QAMGR") == (False, True, True, False)
        assert _exc(s, "04-01", "WELDENG") is None and _exc(s, "04-10", "FOREMAN") is None  # 폴더 값 그대로
        n = s.scalar(select(func.count()).select_from(SyProgExcept).join(SyProgram, SyProgram.program_seq == SyProgExcept.program_seq)
                     .where(SyProgram.owner_doc == "04"))
        assert n == len(s600_base.EXCEPTIONS) == 8


def test_nt_rules_15(db):  # 04 7.17
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "04"))}
        assert len(rules) == 15 and all(cd.startswith(("WD-", "HT-")) for cd in rules)
        r = rules["WD-QUAL-EXPIRED"]
        assert (r.mandatory_yn, r.screen_yn, r.pop_yn) == (True, True, True) and r.extractor == "wd_ext_qual_expired"
        assert code("1522", "일일", session=s) == r.timing and code("1523", "높음", session=s) == r.importance
        assert r.line_tpl == "{stamp} {worker_name} {process} 연속성 만료 {expire_date} — 배정·용접 불가"
        assert "{stamp} 용접사 스탬프" in r.param_desc
        c = rules["WD-QUAL-CANCELED"]
        assert code("1522", "즉시", session=s) == c.timing and c.mail_yn and not c.pop_yn and c.mandatory_yn
        assert code("1524", "단독", session=s) == c.mail_group and c.title_tpl
        b = rules["WD-WELD-BLOCKED"]
        assert not b.mail_yn and b.pop_yn and not b.mandatory_yn and b.recipient_desc == "반장, 용접관리"
        assert rules["HT-CHARGE-FAIL"].mandatory_yn and rules["HT-CHARGE-FAIL"].mail_yn
        assert rules["HT-JUDGE-WAIT"].extractor == "ht_ext_judge_wait"
        assert {cd for cd, r in rules.items() if r.extractor} == {
            "WD-QUAL-SOON", "WD-QUAL-EXPIRED", "WD-CONS-UNRETURNED", "WD-WELDMAP-MISSING", "HT-JUDGE-WAIT"}  # 일일 규칙 다섯
        assert {cd for cd, r in rules.items() if r.mandatory_yn} == {
            "WD-QUAL-EXPIRED", "WD-QUAL-CANCELED", "WD-REPAIR-LIMIT", "HT-CHARGE-FAIL"}


def test_joint_types_3_3(db):  # 04 3.3
    with db() as s:
        jts = {j.jt_abbr: j for j in s.scalars(select(WdJointType))}
        assert list(jts) == ["CW", "TH", "EP", "NZ", "FL", "LS", "CS", "NS", "AT"]  # 표 순서
        assert jts["CW"].jt_name == "원주 용접부" and jts["CW"].weld_form == "맞대기(튜브 원주)"
        assert jts["TH"].jt_name == "튜브-헤더 연결(set-on)" and jts["NS"].weld_form == "완전용입"
        insp = {i.insp_item_seq: i.insp_item_cd for i in s.scalars(select(MdInspItem))}

        def reqs(abbr):
            rows = s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == jts[abbr].jt_seq).order_by(WdJointTypeNde.sort_no))
            return [(insp[r.insp_item_seq], int(r.extent_pct), s.get(SyCode, r.stage).code_name) for r in rows]

        assert reqs("CW") == [("RT", 100, "용접뒤")] and reqs("TH") == [("PT", 10, "용접뒤")]
        assert reqs("LS") == [("RT", 100, "용접뒤"), ("UT", 100, "PWHT뒤")]
        assert reqs("NS") == [("UT", 100, "용접뒤"), ("MT", 100, "PWHT뒤")] and reqs("AT") == [("MT", 10, "용접뒤")]
        assert s.scalar(select(func.count()).select_from(WdJointTypeNde)) == 11


def test_pno_map_3_4(db):  # 04 3.4
    with db() as s:
        rows = {r.material: (r.p_no, r.group_no) for r in s.scalars(select(WdPnoMap))}
        assert rows == {"SA-210 Gr.A1": ("1", "1"), "SA-213 T22": ("5A", "1"), "SA-106 Gr.C": ("1", "2"),
                        "SA-516 Gr.70": ("1", "2"), "SA-105": ("1", "2")}


def test_numbering_and_jobs(db):  # 04 3.5, 4.7
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.owner_doc == "04"))}
        assert set(rules) == {"WD_JOINT", "HT_CHARGE"} and rules["WD_JOINT"].pattern == "(P)-(B)" and rules["WD_JOINT"].serial_len == 3
        assert rules["HT_CHARGE"].pattern == "HT-(A)-(B)" and rules["HT_CHARGE"].date_kind == "YYYY"
        jobs = {j.task_name: j for j in s.scalars(select(SyJob).where(SyJob.owner_doc == "04"))}
        assert set(jobs) == {"WD.QUAL.DAILY", "WD.WATCH"}
        q = jobs["WD.QUAL.DAILY"]
        assert q.run_time.strftime("%H:%M") == "05:10" and q.prereq_tasks == "SY.MD.CHECK" and q.job_kind == code("1520", "매일", session=s)
        w = jobs["WD.WATCH"]
        assert w.interval_min == 10 and w.job_kind == code("1520", "간격", session=s) and not w.prereq_tasks
        nt = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one()
        assert "WD.QUAL.DAILY" in nt.prereq_tasks.split(",")


def test_menu_api_lists_04_screens_not_implemented(admin):  # 04 2절. 화면이 만들어지면 implemented가 true로 바뀐다(그때 이 시험을 고친다)
    menu = admin.get("/api/v1/mes/sy/menu").json()
    found = {sc["program_id"]: sc for main in menu["menu"] for fo in main["children"] if fo["name"] in (FOLDER, MAT)
             for sc in fo["children"] if sc["program_id"].startswith("04-")}
    assert sorted(found) == [f"04-{i:02d}" for i in range(1, 19)]  # 2차 04-19·04-20은 메뉴에 없다
    assert found["04-01"]["api_prefix"] == "wd/04-01" and found["04-01"]["module"] == "wd"
    assert found["04-14"]["api_prefix"] == "ht/04-14" and found["04-14"]["module"] == "ht"
    from plant_common.screen.base import REGISTRY

    assert all(sc["implemented"] is (pid in REGISTRY) for pid, sc in found.items())  # 만들어진 화면만 true(누가 화면을 더해도 이 시험은 그대로다)
    assert all(found[pid]["implemented"] is True for pid in ("04-07", "04-08", "04-09"))  # 용접재료 화면
    assert all(found[pid]["implemented"] is True for pid in ("04-01", "04-02", "04-03", "04-16", "04-17"))  # WPS·PQR·P번호·이음유형 화면
    figure = next(p for p in menu["proc_menus"] if p["name"] == FOLDER)
    assert any(it["program_id"] == "04-10" for it in figure["items"]) and figure["links"]
