"""05 검사와 부적합 기준 seed 검증: 코드(3.1·3.4), 환경설정(3.2), 화면(2)·메뉴 그림(4.1), 기능 권한(8.2), 화면 예외(8.1),
알림 규칙(7.19), ITP 템플릿(3.3), 예약 작업(4.5)."""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.nt.models import NtRule
from mes.modules.qi.models import QiItpTpl, QiItpTplAct
from mes.modules.qi.seed import s700_base
from mes.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyFunc, SyGroupFuncAuth, SyJob, SyProcMenu, SyProcMenuItem, SyProgExcept, SyProgram, SyUserGroup,
)

FOLDER = "[MES] 현장검사"


def _exc(s, pid, group_cd):
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).one()
    r = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                             SyProgExcept.group_seq == g.group_seq)).first()
    return None if r is None else (r.can_rw, r.can_read, r.can_excel, r.can_print)


def test_codes_5501_to_5533(db):  # 05 3.1 + AI 09의 5532(선판독상태)·5533(선판독엇갈림)
    with db() as s:
        majors = list(s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("55%")).order_by(SyCodeMajor.major_cd)))
        assert [m.major_cd for m in majors] == [str(n) for n in range(5501, 5534)]
        assert all(m.owner_doc == "05" and m.code_owner == "MES" for m in majors)
        fixed_off = {m.major_cd for m in majors if not m.is_fixed}
        assert fixed_off == {"5507", "5513", "5517", "5525"}  # 표에서 고정이 `—`인 것
        n_minor = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("55%")))
        assert n_minor == sum(len(m[2]) for m in s700_base.MAJORS) == 175
        assert code("5501", "작성", session=s) == "5501001" and code("5501", "폐지", session=s) == "5501007"
        assert code("5502", "A", session=s) == "5502005"
        assert code("5503", "보수(발생 시)", session=s) == "5503008"
        assert code("5504", "이음 단위", session=s) == "5504004"
        assert code("5505", "면제", session=s) == "5505007"
        assert code("5509", "취소", session=s) == "5509004"
        assert code("5514", "미판독", session=s) == "5514001"
        assert code("5515", "종결", session=s) == "5515011"
        assert code("5521", "재개", session=s) == "5521014"
        assert code("5523", "Level II", session=s) == "5523002"
        assert code("5525", "온도계", session=s) == "5525010"
        assert code("5531", "품질책임자", session=s) == "5531005"
        assert code("5532", "꺼짐", session=s) == "5532006" and code("5533", "흔적합격", session=s) == "5533002"


def test_erp_codes_6031_to_6036_not_added_by_05(db):  # 05 3.1 아래 표: ERP에서 받는 코드는 01 seed가 이미 넣었다
    with db() as s:
        assert code("6031", "공정검사", session=s) and code("6034", "불합격", session=s) and code("6036", "종결", session=s)
        owners = set(s.scalars(select(SyCodeMajor.code_owner).where(SyCodeMajor.major_cd.in_([f"603{i}" for i in range(1, 7)]))))
        assert owners == {"ERP"}  # 05 seed는 6031~6036을 다시 넣지 않는다(MES 코드가 아니다)


def test_extra_columns(db):  # 05 3.1 `5502` ERP입회구분, 3.4 `5525` 기본주기(개월)
    with db() as s:
        m = s.get(SyCodeMajor, "5502")
        assert m.attr1_name == "ERP입회구분"
        assert [s.get(SyCode, f"5502{i:03d}").attr1 for i in range(1, 6)] == ["H", "W", "SW", "R", "없음"]
        m = s.get(SyCodeMajor, "5525")
        assert m.attr1_name == "기본주기(개월)"
        cycles = [str(s.get(SyCode, f"5525{i:03d}").attr1) for i in range(1, 11)]
        assert cycles == ["6", "12", "12", "12", "12", "12", "12", "12", "12", "12"]


def test_env_items(db):  # 05 3.2
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.env_node == "현장검사"))}
        assert set(envs) == {e[0] for e in s700_base.ENVS} and len(envs) == 23
        assert all(e.owner_doc == "05" for e in envs.values())
        assert {k[:3] for k in envs} == {"qi.", "nc.", "cl."}
        assert envs["qi.notice_lead_h"].env_value == "48" and envs["qi.notice_lead_w"].env_value == "24"
        assert envs["qi.reader_level_min"].value_type == "code" and envs["qi.reader_level_min"].env_value == "5523002"
        assert envs["qi.self_check_stages"].env_value == "종물" and envs["qi.self_check_stages"].value_type == "text"
        assert envs["qi.nde_media_required"].value_type == "check" and envs["qi.nde_media_required"].env_value == "1"
        assert envs["qi.hydro_factor_default"].env_value == "1.5"
        assert envs["qi.gauge_range_min_pct"].env_value == "25" and envs["qi.gauge_range_max_pct"].env_value == "67"
        assert envs["qi.ai_rt_enabled"].value_type == "check" and envs["qi.ai_rt_enabled"].env_value == "0"  # AI 09: 기본 끔
        assert envs["qi.ai_sample_pct"].value_type == "number" and envs["qi.ai_sample_pct"].env_value == "10"
        assert envs["nc.ai_consent_kinds"].env_value == "보수,특채" and envs["nc.owner_approval_kinds"].env_value == "특채"
        assert envs["nc.aged_days"].env_value == "14" and envs["cl.block_expired"].env_value == "1"


def test_programs_20_and_ids(db):  # 05 2절: 관리 화면 20(1차 18, 2차 2), POP 8
    with db() as s:
        ps = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.owner_doc == "05"))}
        admin = sorted(k for k in ps if not k.startswith("P"))
        assert admin == [f"05-{i:02d}" for i in range(1, 21)]
        assert sorted(k for k in ps if k.startswith("P")) == [f"P05-0{i}" for i in range(1, 9)]
        assert sorted(k for k, p in ps.items() if p.phase == 2) == ["05-19", "05-20"]
        for pid in admin:  # 주소 약칭(9.3절)
            module = "nc" if pid in ("05-10", "05-11", "05-12") else "cl" if pid in ("05-13", "05-14", "05-15") else "qi"
            assert ps[pid].api_prefix == f"{module}/{pid}" and ps[pid].route == f"/s/{pid}", pid
            assert not ps[pid].ext_access  # 관리 화면에는 켜지 않는다(01 8.1절 끝)
        assert all(ps[k].ext_access and ps[k].route == "/pop" and ps[k].api_prefix is None and ps[k].proc_menu_seq is None
                   for k in ps if k.startswith("P"))
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        in_folder = {k for k, p in ps.items() if p.proc_menu_seq == folder.proc_menu_seq}
        assert in_folder == {f"05-{i:02d}" for i in range(1, 20)}  # 05-20은 외부 주소라 폴더가 없다
        assert ps["05-01"].program_name == "ITP템플릿등록" and ps["05-10"].program_name == "부적합관리"
        assert ps["05-15"].program_name == "계측기교정현황" and ps["05-18"].program_name == "외부입회자등록"
        assert ps["05-18"].screen_kind == code("1528", "설정", session=s)
        assert ps["05-09"].screen_kind == code("1528", "조회", session=s)
        assert ps["05-12"].screen_kind == code("1528", "조회", session=s)  # 출력 → 조회
        assert ps["05-01"].screen_kind == code("1528", "처리", session=s)


def test_process_menu_figure(db):  # 05 4.1
    with db() as s:
        folder = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == FOLDER)).one()
        items = {i.disp_name: i for i in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == folder.proc_menu_seq))}
        for disp, *_ in s700_base.FIG:
            assert disp in items
        assert len(items) == len(s700_base.FIG) == 41
        by_serl = {i.serl: i.disp_name for i in items.values()}

        def links(name):
            return [by_serl[int(n)] for n in items[name].link_to_serl.split(",")]

        assert links("작업지시 수신(02)") == ["05-02 ITP관리"]
        assert links("05-02 ITP관리") == ["05-03 공정이동표"]
        assert links("CL.CALIB.DAILY 05:10") == ["05-14 교정기록"]
        assert links("P05-01 품질검사 패널 QI_POINT") == ["P05-02 검사 요청", "P05-03 자주·순회검사 입력"]
        assert links("검사 확정") == ["joint_set_inspected(04)", "P05-07 부적합 발행", "05-10 부적합관리"]
        assert items["검사 확정"].elem_kind == "판단" and items["P05-04 비파괴검사 패널 QI_NDE"].elem_kind == "화면"
        assert items["P05-04 비파괴검사 패널 QI_NDE"].program_seq is not None


def test_funcs_and_grants(db):  # 05 8.2
    with db() as s:
        fs = {f.func_cd: f for f in s.scalars(select(SyFunc).where(SyFunc.owner_doc == "05"))}
        assert len(fs) == 23 and {f.func_cd for f in fs.values() if f.func_kind == "POP"} == {"QI.SELF", "QI.NDE.SHOOT", "NC.DRAFT"}
        assert set(fs) == {f[0] for f in s700_base.FUNCS}
        assert {"QI.ITP.EDIT", "QI.HYDRO", "NC.DECIDE", "CL.OOT", "CL.CALIB.APPROVE", "QI.TRV.CONFIRM"} <= set(fs)

        def granted(fcd):
            q = (select(SyUserGroup.group_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq)
                 .where(SyGroupFuncAuth.func_seq == fs[fcd].func_seq))
            return sorted(s.scalars(q))

        assert granted("QI.ITP.EDIT") == ["INSPECTOR", "QAMGR"] and granted("QI.ITP.APPROVE") == ["QAMGR"]
        assert granted("QI.REQ") == ["FOREMAN", "INSPECTOR", "WORKER"] and granted("QI.REQ.ACCEPT") == ["INSPECTOR"]
        assert granted("QI.NDE.READ") == ["INSPECTOR"] and granted("QI.NDE.SHOOT") == ["INSPECTOR", "WORKER"]
        assert granted("QI.HYDRO") == ["FOREMAN", "INSPECTOR", "QAMGR"]
        assert granted("NC.DRAFT") == ["FOREMAN", "INSPECTOR", "QAMGR", "WORKER"] and granted("NC.ISSUE") == ["INSPECTOR", "QAMGR"]
        assert granted("NC.DECIDE") == ["QAMGR"] and granted("CL.OOT") == ["QAMGR"]
        assert granted("CL.GAUGE.EDIT") == ["INSPECTOR", "QAMGR"]
        # 협력사 촬영원(WORKER)은 판독·입회 기록 기능이 없다(8.2절 끝)
        assert "WORKER" not in granted("QI.NDE.READ") and "WORKER" not in granted("QI.WITNESS.PROXY")


def test_screen_exceptions(db):  # 05 8.1
    with db() as s:
        n = s.scalar(select(func.count()).select_from(SyProgExcept).join(SyProgram, SyProgram.program_seq == SyProgExcept.program_seq)
                     .where(SyProgram.owner_doc == "05"))
        assert n == 12
        assert _exc(s, "05-01", "INSPECTOR") == (False, True, True, False)  # RW → R
        assert _exc(s, "05-16", "INSPECTOR") == (False, True, True, False)
        assert _exc(s, "05-03", "FOREMAN") == (False, True, True, False)  # r → R
        assert _exc(s, "05-04", "FOREMAN") == (True, True, True, True)  # r → RW
        assert _exc(s, "05-14", "FOREMAN") == (False, True, True, False)
        assert _exc(s, "05-18", "VIEWER") == (False, False, False, False)  # —
        assert _exc(s, "05-02", "INSPECTOR") is None and _exc(s, "05-06", "FOREMAN") is None  # 폴더 값 그대로


def test_worker_group_sees_no_05_screens(make_user, login_as):  # 05 8.1: 폴더 권한 WORKER —, VIEWER r이지만 05-18은 —
    make_user("tq_view", ["VIEWER"])
    menu = login_as("tq_view").get("/api/v1/mes/sy/menu").json()
    sc = {x["program_id"]: x for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER for x in fo["children"]}
    assert sc["05-09"]["can_read"] is True and sc["05-18"]["can_read"] is False


def test_alert_rules_24(db):  # 05 7.19 + AI 09 5.4절의 QI-AI-MISS
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "05"))}
        assert len(rules) == 24 and set(rules) == {r[0] for r in s700_base.RULES}
        assert sum(r.startswith("QI-") for r in rules) == 12 and sum(r.startswith("NC-") for r in rules) == 9
        assert sum(r.startswith("CL-") for r in rules) == 3
        daily = {k for k, r in rules.items() if r.extractor}
        assert daily == {"QI-NOTICE-DUE", "QI-HOLD-WAIT", "QI-CERT-SOON", "QI-ITP-MISSING", "NC-DECIDE-DUE", "NC-AGED", "CL-DUE"}
        assert {k for k, r in rules.items() if r.timing == code("1522", "일일", session=s)} == daily - {"QI-NOTICE-DUE"}
        assert {k for k, r in rules.items() if r.mandatory_yn} == {
            "QI-NOTICE-DUE", "QI-HOLD-WAIT", "QI-REJECT", "QI-AI-MISS", "NC-ISSUED", "NC-DECIDED", "CL-BLOCKED", "CL-OOT"}
        r = rules["NC-ISSUED"]
        assert r.importance == code("1523", "높음", session=s) and r.mail_yn and r.screen_yn and not r.pop_yn
        assert r.mail_group == code("1524", "단독", session=s) and "{ncr_no}" in r.line_tpl and "{ncr_no}" in r.param_desc
        r = rules["QI-REQ-NEW"]
        assert r.screen_yn and r.pop_yn and not r.mail_yn and r.recipient_desc == "검사원, 검사실 작업반"
        assert rules["CL-BLOCKED"].pop_yn and rules["QI-CERT-SOON"].mail_group == code("1524", "일일 알림 메일", session=s)


def test_itp_templates(db):  # 05 3.3
    with db() as s:
        tpls = {t.tpl_cd: t for t in s.scalars(select(QiItpTpl))}
        assert {k: (t.rev_no, t.routing_cds) for k, t in tpls.items()} == {
            "ITPT-CWELD": (1, "CWELD"), "ITPT-HWELD": (0, "HWELD"), "ITPT-MODULE": (2, "MODULE")}
        acts = {k: list(s.scalars(select(QiItpTplAct).where(QiItpTplAct.tpl_seq == t.tpl_seq).order_by(QiItpTplAct.sort_no)))
                for k, t in tpls.items()}
        assert [a.sort_no for a in acts["ITPT-CWELD"]] == [10, 20, 30, 40, 50, 60, 70]
        assert [a.sort_no for a in acts["ITPT-MODULE"]] == [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110]
        a20 = acts["ITPT-CWELD"][1]
        assert a20.act_name == "마킹 이기 확인" and a20.pt_self == code("5502", "H", session=s) and a20.pt_ai == code("5502", "SW", session=s)
        assert a20.pt_owner is None and a20.block_target == code("5504", "이음 단위", session=s) and a20.insp_item_seq is not None
        a30 = acts["ITPT-CWELD"][2]
        assert a30.insp_item_seq is None and a30.pt_owner == code("5502", "A", session=s)  # 서류검토는 검사항목 없음
        a60 = acts["ITPT-CWELD"][5]
        assert a60.act_kind == code("5503", "비파괴검사", session=s) and a60.proc_cd == "P70"
        a80 = acts["ITPT-MODULE"][7]
        assert a80.act_name == "수압시험" and a80.pt_owner == code("5502", "W", session=s) and a80.pt_ai == code("5502", "H", session=s)


def test_jobs_registered(db):  # 05 4.5
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "CL.CALIB.DAILY")).one()
        assert (j.run_time.hour, j.run_time.minute) == (5, 10) and j.prereq_tasks == "SY.MD.CHECK" and j.owner_doc == "05"
        j = s.scalars(select(SyJob).where(SyJob.task_name == "QI.DAILY")).one()
        assert (j.run_time.hour, j.run_time.minute) == (5, 15) and j.prereq_tasks == "CL.CALIB.DAILY"
        j = s.scalars(select(SyJob).where(SyJob.task_name == "NC.WATCH")).one()
        assert j.job_kind == code("1520", "간격", session=s) and j.interval_min == 10 and j.prereq_tasks is None
        nt = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one()
        assert "QI.DAILY" in nt.prereq_tasks.split(",") and "CL.CALIB.DAILY" in nt.prereq_tasks.split(",")


def test_numbering_rules_from_01(db):  # 05 3.6: 01 seed에 이미 있다
    from mes.modules.sy.models import SyExtKeyRule as SyNumRule

    with db() as s:
        got = {r.rule_cd: r.pattern for r in s.scalars(select(SyNumRule).where(SyNumRule.rule_cd.in_(["QI_INSP", "NC_NCR", "QI_ITP", "QI_REQ"])))}
        assert got == {"QI_INSP": "QI-(A)-(B)", "NC_NCR": "NCR-(A)-(B)", "QI_ITP": "ITP-(P)", "QI_REQ": "QR(A)(B)"}


def test_panels_from_03(db):  # 05 3.5: 03 seed가 넣은 공정별 패널 맵
    from mes.modules.md.models import MdProc
    from mes.modules.pp.models import PpPanelMap

    with db() as s:
        procs = {p.proc_seq: p.proc_cd for p in s.scalars(select(MdProc))}
        got = {(procs[r.proc_seq], r.panel_cd) for r in s.scalars(select(PpPanelMap))}
        assert {("P70", "QI_NDE"), ("P80", "QI_HYDRO"), ("P10", "QI_POINT"), ("P90", "QI_POINT")} <= got


def test_menu_api_lists_05_screens(admin):  # 05 2절. 화면이 만들어지면 implemented가 true로 바뀐다(그때 이 시험을 고친다)
    menu = admin.get("/api/v1/mes/sy/menu").json()
    folder = next(fo for main in menu["menu"] for fo in main["children"] if fo["name"] == FOLDER)
    qi = {sc["program_id"]: sc for sc in folder["children"] if sc["program_id"].startswith("05-")}
    assert sorted(qi) == [f"05-{i:02d}" for i in range(1, 19)]  # 2차 05-19는 메뉴에 없다
    assert qi["05-10"]["api_prefix"] == "nc/05-10" and qi["05-10"]["module"] == "nc"
    assert qi["05-14"]["api_prefix"] == "cl/05-14" and qi["05-02"]["module"] == "qi"
    mine = {"05-01", "05-13", "05-14", "05-15", "05-16", "05-18"}  # 기준 쪽 화면(만들어진 것). 나머지는 뒤 에이전트가 만든다
    assert all(qi[pid]["implemented"] is True for pid in mine)
    figure = next(p for p in menu["proc_menus"] if p["id"] == "MES-QI")
    assert any(it["program_id"] == "05-02" for it in figure["items"]) and figure["links"]
