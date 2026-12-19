"""06 추적과 데이터북 기준 seed 검증: 코드(3.1), 환경설정(3.2), 화면(2)·메뉴 그림(4.1), 기능 권한(8.2), 화면 예외(8.1),
알림 규칙(7.19), 데이터북 템플릿(3.3), 예약 작업(4.6)."""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.book.models import DbTmpl, DbTmplSec
from mes.modules.nt.models import NtRule
from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyFunc, SyGroupFuncAuth, SyJob, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram, SyUserGroup,
)
from mes.modules.tr.seed import s800_base

FOLDER = "[MES] 추적·데이터북"


def _exc(s, pid, group_cd):
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                             SyProgExcept.group_seq == g.group_seq)).first()
    return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)


def test_codes_6501_to_6521(db):  # 06 3.1
    with db() as s:
        majors = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("65%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in majors] == [str(n) for n in range(6501, 6522)]
        assert all(m.owner_doc == "06" and m.code_owner == "MES" for m in majors)
        assert {m.major_cd for m in majors if not m.is_fixed} == {"6507", "6518", "6519"}  # 표에서 고정이 `—`인 것
        n_minor = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("65%")))
        assert n_minor == sum(len(m[2]) for m in s800_base.MAJORS) == 138
        assert code("6501", "프로젝트", session=s) == "6501001" and code("6501", "부적합", session=s) == "6501015"
        assert code("6502", "보수", session=s) == "6502012"
        assert code("6503", "기록", session=s) == "6503002"
        assert code("6505", "값다름", session=s) == "6505003"
        assert code("6509", "부적합발행", session=s) == "6509004"
        assert code("6510", "무효", session=s) == "6510004"
        assert code("6512", "해당없음", session=s) == "6512004"
        assert code("6513", "05교정", session=s) == "6513020" and code("6513", "사람", session=s) == "6513021"
        assert code("6514", "H포인트·입회서명본", session=s) == "6514008" and code("6514", "등급", session=s) == "6514018"
        assert code("6515", "경고", session=s) == "6515003"
        assert code("6520", "무효", session=s) == "6520014"
        assert code("6521", "원천없음", session=s) == "6521003"


def test_extra_columns(db):  # 06 3.1 6501 원천 테이블, 6502 간선분류, 6513 부르는 처리, 6514 기본 결과
    with db() as s:
        assert s.get(SyCodeMajor, "6501").attr1_name == "원천 테이블"
        assert s.get(SyCode, "6501008").attr1 == "mt_idtag" and s.get(SyCode, "6501006").attr1 == "wd_joint"
        m = s.get(SyCodeMajor, "6502")
        assert m.attr1_name == "간선분류" and m.attr1_type == "code" and m.attr1_ref == "6503"
        assert s.get(SyCode, "6502002").attr1 == code("6503", "계보", session=s)  # 출처
        assert s.get(SyCode, "6502006").attr1 == code("6503", "기록", session=s)  # 용접
        assert s.get(SyCode, "6502012").attr1 == code("6503", "기록", session=s)  # 보수
        assert s.get(SyCodeMajor, "6513").attr1_name == "부르는 처리"
        assert s.get(SyCode, "6513015").attr1 == "insp_book_items.nde_reports"
        m = s.get(SyCodeMajor, "6514")
        assert m.attr1_name == "기본 결과" and m.attr1_ref == "6515"
        assert s.get(SyCode, "6514001").attr1 == code("6515", "막음", session=s)  # 미결부적합
        assert s.get(SyCode, "6514014").attr1 == code("6515", "막음", session=s)  # 해당시목차
        assert s.get(SyCode, "6514015").attr1 == code("6515", "경고", session=s)  # 수록원천없음
        assert s.get(SyCode, "6514018").attr1 == code("6515", "경고", session=s)  # 등급


def test_env_items(db):  # 06 3.2
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_node == "추적·데이터북"))}
        assert set(envs) == {e[0] for e in s800_base.ENVS} and len(envs) == 14
        assert all(e.owner_doc == "06" for e in envs.values())
        assert {k[:3] for k in envs} == {"tr.", "db.", "rp."}
        assert envs["tr.sync_batch_rows"].env_value == "5000" and envs["tr.max_depth"].env_value == "12"
        assert envs["tr.pop_show_cert_no"].value_type == "check" and envs["tr.pop_show_cert_no"].env_value == "1"
        assert envs["db.default_tmpl"].env_value == "DBT-HRSG-UNIT" and envs["db.default_tmpl"].value_type == "text"
        assert envs["db.check_valid_min"].env_value == "60" and envs["db.retain_years"].env_value == "10"
        assert envs["db.due_warn_days"].env_value == "30" and envs["rp.keep_years"].env_value == "3"
        assert envs["rp.pass_basis"].env_value == "첫판정"


def test_programs_16_and_ids(db):  # 06 2절: 관리 화면 16(1차 14, 2차 2), POP 1
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "06"))}
        admin = sorted(k for k in ps if not k.startswith("P"))
        assert admin == [f"06-{i:02d}" for i in range(1, 17)] and sorted(k for k in ps if k.startswith("P")) == ["P06-01"]
        assert sorted(k for k, p in ps.items() if p.phase == 2) == ["06-11", "06-16"]
        for pid in admin:  # 주소 약칭(9.2절)
            n = int(pid[3:])
            module = "tr" if n <= 6 else "db" if n <= 11 or n == 16 else "rp"
            assert ps[pid].api_prefix == f"{module}/{pid}" and ps[pid].route == f"/s/{pid}", pid
            assert not ps[pid].ext_access  # 관리 화면에는 켜지 않는다(01 8.1절 끝)
        assert ps["P06-01"].ext_access and ps["P06-01"].route == "/pop" and ps["P06-01"].api_prefix is None
        assert ps["P06-01"].proc_menu_seq is None and ps["P06-01"].program_name == "LOT-추적"
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        in_folder = {k for k, p in ps.items() if p.proc_menu_seq == folder.proc_menu_seq}
        assert in_folder == {f"06-{i:02d}" for i in range(1, 16)}  # 06-16은 외부 주소라 폴더가 없다
        assert ps["06-01"].program_name == "정추적" and ps["06-08"].program_name == "데이터북조립"
        assert ps["06-15"].program_name == "현황집계기록"
        assert ps["06-07"].screen_kind == code("1528", "설정", session=s)
        assert ps["06-01"].screen_kind == code("1528", "조회", session=s)
        assert ps["06-05"].screen_kind == code("1528", "조회", session=s)  # 출력 → 조회
        assert ps["06-04"].screen_kind == code("1528", "처리", session=s)  # 입력·처리 → 처리
        assert ps["06-15"].screen_kind == code("1528", "처리", session=s)  # 조회·처리 → 처리


def test_process_menu_figure(db):  # 06 4.1
    with db() as s:
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        items = {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == folder.proc_menu_seq))}
        for disp, *_ in s800_base.FIG:
            assert disp in items
        assert len(items) == len(s800_base.FIG) == 38
        by_serl = {i.serl: i.disp_name for i in items.values()}

        def links(name):
            return [by_serl[int(n)] for n in items[name].link_to_serl.split(",")]

        assert links("TR.INDEX.SYNC 5분") == ["계보 색인 tr_node·tr_edge"]
        assert links("06-01 정추적") == ["06-03 계보도"] and links("06-02 역추적") == ["06-03 계보도"]
        assert links("06-03 계보도") == ["06-05 추적결과출력"]
        assert links("06-07 데이터북템플릿등록") == ["RP.DAILY 자동 생성 또는 [신규]"]
        assert links("점검 book_check") == ["발행(품질책임자) — 막음 0"]
        assert items["점검 book_check"].elem_kind == "판단" and items["06-08 데이터북조립"].elem_kind == "화면"
        assert items["P06-01 LOT-추적"].program_seq is not None and items["06-08 데이터북조립"].program_seq is not None


def test_funcs_and_grants(db):  # 06 8.2
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "06"))}
        assert len(fs) == 11 and set(fs) == {f[0] for f in s800_base.FUNCS}
        assert {f.func_cd for f in fs.values() if f.func_kind == "POP"} == {"TR.POP.LOOKUP"}

        def granted(fcd):
            q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
                 .where(SyGroupFuncAuth.func_seq == fs[fcd].func_seq))
            return sorted(s.scalars(q))

        assert granted("TR.CASE") == ["INSPECTOR", "QAMGR", "WELDENG"] and granted("TR.CASE.CLOSE") == ["QAMGR"]
        assert granted("TR.REINDEX") == ["QAMGR", "SYSADMIN"] and granted("TR.POP.LOOKUP") == ["FOREMAN", "INSPECTOR", "WORKER"]
        assert granted("DB.ISSUE") == ["QAMGR"] and granted("DB.SUBMIT") == ["QAMGR"]  # 발행은 품질책임자만(8.2절)
        assert granted("DB.ASSEMBLE") == ["INSPECTOR", "QAMGR"] and granted("DB.CHECK") == ["INSPECTOR", "QAMGR"]
        assert granted("DB.TMPL.APPROVE") == ["QAMGR"] and granted("RP.REBUILD") == ["PRODCTL", "SYSADMIN"]
        assert "INSPECTOR" not in granted("DB.ISSUE")  # 검사원은 발행만 하지 않는다


def test_screen_exceptions(db):  # 06 8.1
    with db() as s:
        n = s.scalar(select(func.count()).select_from(SyProgExcept).join(SyProgram, SyProgram.program_seq == SyProgExcept.program_seq)
                     .where(SyProgram.owner_doc == "06"))
        assert n == 18
        assert _exc(s, "06-04", "INSPECTOR") == (True, True, True, True)  # R → RW
        assert _exc(s, "06-04", "WELDENG") == (True, True, True, True)
        assert _exc(s, "06-06", "SYSADMIN") == (True, True, True, True)
        assert _exc(s, "06-06", "VIEWER") == (False, False, False, False)  # —
        assert _exc(s, "06-07", "INSPECTOR") == (False, True, False, False)  # R → r
        assert _exc(s, "06-09", "VIEWER") == (False, True, True, False)  # r → R
        assert _exc(s, "06-13", "FOREMAN") == (False, True, True, False)
        assert _exc(s, "06-15", "PRODCTL") == (True, True, True, True)
        assert _exc(s, "06-01", "FOREMAN") is None and _exc(s, "06-08", "QAMGR") is None  # 폴더 값 그대로


def test_viewer_cannot_open_06_06(make_user, login_as):  # 06 8.1: 폴더 VIEWER r이지만 06-06은 —
    make_user("tr_view", ["VIEWER"])
    menu = login_as("tr_view").get("/api/v1/mes/sy/menu").json()
    sc = {x["program_id"]: x for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER for x in fo["children"]}
    assert sc["06-01"]["can_read"] is True and sc["06-06"]["can_read"] is False


def test_alert_rules_9(db):  # 06 7.19
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "06"))}
        assert len(rules) == 9 and set(rules) == {r[0] for r in s800_base.RULES}
        assert sum(r.startswith("DB-") for r in rules) == 5 and sum(r.startswith("TR-") for r in rules) == 3
        assert sum(r.startswith("RP-") for r in rules) == 1
        daily = {k for k, r in rules.items() if r.timing == code("1522", "일일", session=s)}
        assert daily == {"DB-CHECK-BLOCK", "DB-DUE-UNISSUED", "DB-ISSUED-CHANGED", "TR-INDEX-DIFF", "TR-CASE-OPEN", "RP-CREW-DAY"}
        assert {k for k, r in rules.items() if r.extractor} == daily  # 일일 규칙은 추출 처리가 있다
        assert rules["DB-CHECK-BLOCK"].extractor == "db_ext_check_block" and rules["RP-CREW-DAY"].extractor == "rp_ext_crew_day"
        assert {k for k, r in rules.items() if r.mandatory_yn} == {"DB-DUE-UNISSUED", "DB-ISSUED-CHANGED"}
        r = rules["DB-DUE-UNISSUED"]
        assert r.importance == code("1523", "높음", session=s) and r.mail_yn and r.screen_yn and not r.pop_yn
        assert r.mail_group == code("1524", "일일 알림 메일", session=s) and "{book_no}" in r.line_tpl and "{book_no}" in r.param_desc
        assert r.recipient_desc == "품질책임자, 생산관리"
        r = rules["TR-INDEX-LAG"]
        assert r.mail_yn and r.mail_group == code("1524", "단독", session=s) and r.recipient_desc == "시스템관리자"
        r = rules["RP-CREW-DAY"]
        assert r.pop_yn and r.screen_yn and not r.mail_yn and r.recipient_desc == "작업반, 반장"
        assert not rules["DB-ISSUED"].mail_yn and rules["DB-ISSUED"].timing == code("1522", "즉시", session=s)


def test_databook_templates(db):  # 06 3.3
    with db() as s:
        tpls = {t.tmpl_cd: t for t in s.scalars(select(DbTmpl))}
        assert {k: (t.rev_no, t.apply_pjt_prefix) for k, t in tpls.items()} == {"DBT-HRSG-UNIT": (1, "HRS-"), "DBT-PV-UNIT": (0, None)}
        h = tpls["DBT-HRSG-UNIT"]
        assert h.effective_date == date(2026, 2, 2) and h.rev_status == code("1510", "유효", session=s)
        assert h.approved_by is not None  # 승인 강태민(md 사람 seed가 있으면)
        secs = {k: list(s.scalars(select(DbTmplSec).where(DbTmplSec.tmpl_seq == t.tmpl_seq).order_by(DbTmplSec.sec_no)))
                for k, t in tpls.items()}
        assert [x.sec_no for x in secs["DBT-HRSG-UNIT"]] == [f"{i:02d}" for i in range(1, 23)]
        assert len(secs["DBT-PV-UNIT"]) == 22
        h = {x.sec_no: x for x in secs["DBT-HRSG-UNIT"]}
        assert h["01"].sec_name == "표지·목차" and h["01"].src_kind == code("6513", "시스템생성", session=s)
        assert h["04"].src_kind == code("6513", "01도면", session=s) and h["04"].req_kind == code("6511", "필수", session=s)
        assert h["08"].na_rule == "원자재없음" and h["14"].na_rule == "PWHT없음" and h["18"].na_rule == "부적합없음"
        assert h["12"].na_rule == "재료패스없음" and h["13"].na_rule == "보수없음" and h["20"].na_rule == "공정없음"
        assert h["16"].src_filter == "P90 제외" and h["20"].src_filter == "P90" and h["20"].req_kind == code("6511", "선택", session=s)
        assert h["14"].req_kind == code("6511", "해당시필수", session=s) and h["05"].src_kind == code("6513", "사람", session=s)
        assert h["06"].src_kind == code("6513", "05ITP", session=s) and h["06"].src_filter == "함께: 05이동표"
        assert sum(x.req_kind == code("6511", "필수", session=s) for x in h.values()) == 11
        p = {x.sec_no: x for x in secs["DBT-PV-UNIT"]}
        assert "U-1 또는 U-2(Partial)" in p["02"].sec_name and "P-4" not in p["02"].sec_name
        assert p["14"].req_kind == code("6511", "필수", session=s)  # HRSG는 해당시필수
        assert all(p[k].src_kind == h[k].src_kind and p[k].na_rule == h[k].na_rule for k in h)


def test_jobs_registered(db):  # 06 4.6
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "TR.INDEX.SYNC")).one()
        assert j.job_kind == code("1520", "간격", session=s) and j.interval_min == 5 and j.prereq_tasks is None and j.owner_doc == "06"
        j = s.scalars(select(SyJob).where(SyJob.task_name == "RP.DAILY")).one()
        assert (j.run_time.hour, j.run_time.minute) == (5, 30) and j.owner_doc == "06"
        assert j.prereq_tasks.split(",") == ["WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY"]
        nt = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one()
        assert "RP.DAILY" in nt.prereq_tasks.split(",")


def test_numbering_rules_from_01(db):  # 06 3.4: 01 seed에 이미 있다
    from mes.modules.sy.models import SyExtKeyRule as SyNumRule

    with db() as s:
        got = {r.rule_cd: r.pattern for r in s.scalars(select(SyNumRule).where(SyNumRule.rule_cd.in_(["DB_BOOK", "TR_CASE"])))}
        assert got == {"DB_BOOK": "DB-(P)", "TR_CASE": "TC-(A)-(B)"}


def test_menu_api_lists_06_screens(admin):  # 06 2절. 화면이 만들어지면 implemented가 true로 바뀐다(그때 이 시험을 고친다)
    menu = admin.get("/api/v1/mes/sy/menu").json()
    folder = next(fo for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER)
    tr = {sc["program_id"]: sc for sc in folder["children"] if sc["program_id"].startswith("06-")}
    assert sorted(tr) == [f"06-{i:02d}" for i in range(1, 16) if i != 11]  # 2차 06-11은 메뉴에 없다
    assert tr["06-01"]["api_prefix"] == "tr/06-01" and tr["06-01"]["module"] == "tr"
    assert tr["06-08"]["api_prefix"] == "db/06-08" and tr["06-12"]["api_prefix"] == "rp/06-12"
    assert tr["06-07"]["implemented"] is True  # 06-07은 book/screens/s06_07.py가 만들었다. 나머지 화면은 만들 때마다 여기에 더한다
    figure = next(p for p in menu["proc_menus"] if p["id"] == "MES-TRACE")
    assert any(it["program_id"] == "06-01" for it in figure["items"]) and figure["links"]


def test_book_template_approver_is_user_key(db):  # 06 3.3: 템플릿 승인자는 작업자 키가 아니라 강태민(090014)의 사용자 키(06-07, tmpl_services)
    from mes.modules.md.models import MdWorker
    from mes.modules.sy.models import SyUser

    with db() as s:
        w = s.scalars(select(MdWorker).where(MdWorker.emp_no == "090014")).one()
        u = s.scalars(select(SyUser).where(SyUser.worker_seq == w.worker_seq)).one()
        tpls = list(s.scalars(select(DbTmpl).where(DbTmpl.tmpl_cd.in_(["DBT-HRSG-UNIT", "DBT-PV-UNIT"]))))
        assert len(tpls) == 2
        assert all(t.approved_by == u.user_seq and t.approved_at is not None for t in tpls)

