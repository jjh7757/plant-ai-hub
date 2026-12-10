"""02 6절 테이블 22개, 3.1~3.4절 기준 seed 대조, 유일 색인."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plant_common.codes import code

from pms.modules.pj.models import (
    PjProject, PjProgram, PjTeam, PjType, WbBaseline, WbStage, WbTask, WbTemplate, WbTemplateDep, WbTemplateTask, WbTypeStage,
)
from pms.modules.pj.seed import s240_template as tmpl_seed
from pms.modules.sy.models import NtRule, SyCode, SyCodeMajor, SyConfig

PJ_TABLES = {
    "pj_type", "pj_project", "pj_team", "pj_team_role", "pj_pl_scope", "pj_status_hist", "pj_history", "pj_erp_event",
    "pj_edit_lock", "pj_program",
}
WB_TABLES = {
    "wb_stage", "wb_type_stage", "wb_template", "wb_template_task", "wb_template_dep", "wb_task", "wb_dep", "wb_task_assign",
    "wb_baseline", "wb_baseline_task", "wb_snapshot", "wb_snapshot_task",
}


def _count(s, model):
    return s.scalar(select(func.count()).select_from(model))


# ---------------------------------------------------------------- 6 데이터 모델


def test_6_tables_22(app):
    from pms.db import Base

    names = set(Base.metadata.tables)
    assert PJ_TABLES <= names and WB_TABLES <= names
    assert len({n for n in names if n.startswith(("pj_", "wb_"))}) == 22 == len(PJ_TABLES) + len(WB_TABLES)


def test_6_audit_columns_and_no_company_columns(app):
    from pms.db import Base

    for n in PJ_TABLES | WB_TABLES:
        cols = Base.metadata.tables[n].columns.keys()
        assert {"created_by", "created_at", "updated_by", "updated_at"} <= set(cols), n
        assert "company_seq" not in cols and "biz_unit_seq" not in cols, n


def test_6_code_columns_are_foreign_keys_to_sy_code(app):
    from pms.db import Base

    t = Base.metadata.tables["pj_project"]
    for c in ("kind_cd", "mgmt_status_cd", "status_cd", "sec_grade_cd", "data_origin_cd"):
        assert {fk.target_fullname for fk in t.columns[c].foreign_keys} == {"sy_code.code_cd"}, c
    # 다른 모듈의 테이블을 가리키는 칸은 외래 키가 없다
    for c in ("pm_user_seq", "resp_dept_seq", "pending_catchup_seq"):
        assert not t.columns[c].foreign_keys, c
    assert not Base.metadata.tables["wb_task"].columns["unit_seq"].foreign_keys


# ---------------------------------------------------------------- 3.1 코드


def test_3_1_codes(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.between("2001", "2999")))}
        assert sorted(majors) == [f"20{n:02d}" for n in range(1, 17)]
        assert all(m.owner_doc == "02" for m in majors.values())
        assert majors["2001"].fixed_yn and majors["2001"].system_yn
        assert not majors["2006"].fixed_yn and not majors["2006"].system_yn  # 공정 구분은 코드 관리에서 고친다(개요 4.1절)

        def names(major):
            return [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))]

        assert names("2001") == ["시작전", "진행중", "지연", "종료", "홀드"]
        assert names("2002") == ["진행", "홀드", "종료"]
        assert names("2003") == ["국내 수주", "해외 수주", "자체 투자"]
        assert names("2004") == ["PROJECT", "STAGE", "모듈", "TASK"]
        assert names("2005") == ["주요", "Key"]
        assert names("2006") == ["설계", "구매", "조립", "용접", "검사", "출하", "기타"]
        assert names("2007") == ["FS", "SS", "FF", "SF"]
        assert names("2009")[-1] == "다시 만들기 전" and len(names("2009")) == 5
        assert len(names("2010")) == 8 and len(names("2013")) == 8 and len(names("2014")) == 6
        assert names("2016") == ["전체", "내 작업", "지연 작업", "크리티컬", "주요·Key", "마일스톤"]
        assert code("2001", "홀드", session=s) == "2001005"
        assert code("2004", "TASK", session=s) == "2004004"


# ---------------------------------------------------------------- 3.2 설정·알림 규칙


def test_3_2_config_keys(db):
    with db() as s:
        rows = {c.config_key: c for c in s.scalars(select(SyConfig).where(SyConfig.owner_doc == "02"))}
        assert set(rows) == {"PJ_LOCK_IDLE_MIN", "PJ_AUTO_SCHEDULE_DEFAULT", "PJ_CRITICAL_FLOAT", "PJ_WBS_MAX_DEPTH",
                             "PJ_UNIT_NAME_FMT", "PJ_BASELINE0_LOCK", "PJ_MH_PER_DAY"}
        assert rows["PJ_LOCK_IDLE_MIN"].value_text == "60"
        assert rows["PJ_AUTO_SCHEDULE_DEFAULT"].value_type == "예아니오" and rows["PJ_AUTO_SCHEDULE_DEFAULT"].value_text == "1"
        assert rows["PJ_CRITICAL_FLOAT"].value_text == "0"
        assert rows["PJ_WBS_MAX_DEPTH"].value_text == "6"
        assert rows["PJ_UNIT_NAME_FMT"].value_text == "[{n}호기] {작업명}"
        assert rows["PJ_BASELINE0_LOCK"].value_text == "실적 승인 뒤"
        assert rows["PJ_MH_PER_DAY"].value_text == "8"


def test_3_2_config_read_by_config_function(db):
    from pms.modules.sy.services import config

    with db() as s:
        assert config("PJ_MH_PER_DAY") == 8
        assert config("PJ_AUTO_SCHEDULE_DEFAULT") is True
        assert config("PJ_UNIT_NAME_FMT") == "[{n}호기] {작업명}"


def test_3_2_notify_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.rule_cd.like("PJ-%")))}
        assert set(rules) == {"PJ-NEW", "PJ-TEAM-ADD", "PJ-ERP-CHANGE", "PJ-BL-SAVED", "PJ-PMO-CLEARED", "PJ-TYPE-NEW", "PJ-LOCK-FORCED"}
        assert all(r.owner_doc == "02" and r.timing_cd == code("1101", "즉시", session=s) for r in rules.values())
        assert all(r.title_tpl and r.line_tpl and r.link_tpl for r in rules.values())
        assert "WBS를 만들어 주세요" in rules["PJ-NEW"].line_tpl


def test_4_9_jobs_already_seeded_by_01(db):
    from pms.modules.sy.models import SyJob

    with db() as s:
        for task in ("PJ.FORECAST", "PJ.STATUS"):
            assert _count_where(s, SyJob, SyJob.task_name == task) == 1


def _count_where(s, model, cond):
    return s.scalar(select(func.count()).select_from(model).where(cond))


# ---------------------------------------------------------------- 3.3 표준 STAGE


def test_3_3_standard_stages(db):
    with db() as s:
        rows = list(s.scalars(select(WbStage).order_by(WbStage.stage_order)))
        assert [(r.stage_order, r.stage_name, r.gate_code, r.gate_name) for r in rows] == [
            (1, "착수", "GR1", "착수 검토"), (2, "설계", "GR2", "설계 검토"), (3, "조달", "GR3", "조달 점검"),
            (4, "제작", "GR4", "제작 점검"), (5, "검사·시험", "GR5", "출하 전 검사"), (6, "출하·납품", "GR6", "납품 확인"),
            (7, "설치·시운전 지원", "GR7", "인수")]
        assert all(r.use_yn for r in rows)
        assert "사업관리" in rows[0].description and "품질" in rows[4].description


def test_3_3_types_and_type_stages(db):
    with db() as s:
        hrsg = s.scalars(select(PjType).where(PjType.type_name == "HRSG 제작(납품기준)")).one()
        assert hrsg.use_yn and hrsg.kind_cd == code("2003", "국내 수주", session=s) and hrsg.default_tmpl_seq
        names = [n for (n,) in s.execute(select(WbStage.stage_name).join(WbTypeStage, WbTypeStage.stage_seq == WbStage.stage_seq)
                                         .where(WbTypeStage.type_seq == hrsg.type_seq).order_by(WbStage.stage_order))]
        assert names == ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]
        boiler = s.scalars(select(PjType).where(PjType.type_name == "보일러 제작(설치감독 포함)")).one()
        assert _count_where(s, WbTypeStage, WbTypeStage.type_seq == boiler.type_seq) == 7 and not boiler.use_yn
        own = s.scalars(select(PjType).where(PjType.type_name == "자체 투자")).one()
        assert _count_where(s, WbTypeStage, WbTypeStage.type_seq == own.type_seq) == 0


# ---------------------------------------------------------------- 3.4 표준 WBS 템플릿


def _tmpl(s):
    return s.scalars(select(WbTemplate).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)")).one()


def test_3_4_template_counts(db):
    with db() as s:
        t = _tmpl(s)
        assert t.ver == 1 and t.status_cd == code("2011", "사용", session=s)
        assert (t.task_count, t.expand_count) == (47, 22)
        assert _count_where(s, WbTemplateTask, WbTemplateTask.tmpl_seq == t.tmpl_seq) == 47
        assert _count_where(s, WbTemplateDep, WbTemplateDep.tmpl_seq == t.tmpl_seq) == 55
        # 펼침 없는 행 25 + 펼침 행 22(켠 행 10 + 모듈 하위 12)
        assert _count_where(s, WbTemplateTask, (WbTemplateTask.tmpl_seq == t.tmpl_seq) & WbTemplateTask.unit_expand_yn.is_(True)) == 10


def test_3_4_template_stages_and_key_tasks(db):
    with db() as s:
        t = _tmpl(s)
        rows = list(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == t.tmpl_seq).order_by(WbTemplateTask.tt_seq)))
        by_name = {r.task_name: r for r in rows}
        stages = [r for r in rows if r.task_type_cd == code("2004", "STAGE", session=s)]
        assert len(stages) == 6 and all(r.parent_tt_seq is None and r.stage_seq for r in stages)
        stage_name = {st.stage_seq: st.stage_name for st in s.scalars(select(WbStage))}
        assert [stage_name[r.stage_seq] for r in stages] == ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]
        key = code("2005", "Key", session=s)
        assert [r.task_name for r in rows if r.task_flag_cd == key] == [
            "착수 검토(GR1)", "설계 검토(GR2)", "조달 점검(GR3)", "제작 점검(GR4)", "출하 전 검사(GR5)", "납품 확인(GR6)"]
        assert sum(1 for r in rows if r.task_flag_cd == code("2005", "주요", session=s)) == 11
        # 기간 0 = 마일스톤. 45 출하는 공정 구분 출하 + 마일스톤 + 호기 펼침
        ship = by_name["출하"]
        assert ship.is_milestone and ship.unit_expand_yn and ship.proc_cd == code("2006", "출하", session=s)
        assert sum(1 for r in rows if r.is_milestone) == sum(1 for r in rows if r.plan_days == 0) == 10
        assert by_name["착수 회의(Kick-off)"].offset_days == 0 and by_name["착수 회의(Kick-off)"].plan_days == 3
        mod = by_name["중압 모듈"]
        assert mod.task_type_cd == code("2004", "모듈", session=s) and mod.unit_expand_yn
        assert by_name["중압 모듈 용접"].parent_tt_seq == mod.tt_seq and by_name["중압 모듈 용접"].plan_days == 57
        assert by_name["드럼 제작"].parent_tt_seq == by_name["제작"].tt_seq


def test_3_4_template_dependencies(db):
    with db() as s:
        t = _tmpl(s)
        names = {r.tt_seq: r.task_name for r in s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == t.tmpl_seq))}
        deps = {(names[d.pred_tt_seq], names[d.succ_tt_seq]): d.lag_days for d in s.scalars(
            select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == t.tmpl_seq))}
        fs = code("2007", "FS", session=s)
        assert all(d.dep_type_cd == fs for d in s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == t.tmpl_seq)))
        assert deps[("승인도면 작성·제출", "발주처 도면 승인")] == 21  # 9+21
        assert deps[("튜브·핀튜브 발주", "튜브·핀튜브 입고")] == 60
        assert deps[("가공품(헤더 노즐) 발주", "가공품 입고")] == 45
        assert deps[("가공품 입고", "고압 모듈 조립 (헤더 취부)")] == 3
        assert deps[("고압 모듈 용접", "고압 모듈 비파괴검사(RT)")] == 2
        assert deps[("중압 모듈 용접", "중압 모듈 비파괴검사(RT)")] == 2 and deps[("저압 튜브 벤딩·핀 가공", "저압 모듈 용접")] == 0
        assert deps[("가공품 입고", "저압 모듈 조립 (헤더 취부)")] == 3
        assert {p for (p, q) in deps if q == "제작 점검(GR4)"} == {
            "고압 모듈 비파괴검사(RT)", "중압 모듈 비파괴검사(RT)", "저압 모듈 비파괴검사(RT)", "드럼 제작"}
        assert {p for (p, q) in deps if q == "수압시험"} == {
            "고압 모듈 비파괴검사(RT)", "중압 모듈 비파괴검사(RT)", "저압 모듈 비파괴검사(RT)", "드럼 제작"}
        assert deps[("드럼 제작", "수압시험")] == 2
        assert {p for (p, q) in deps if q == "조달 점검(GR3)"} == {"튜브·핀튜브 입고", "가공품 입고"}
        assert not [q for (p, q) in deps if q == "착수 회의(Kick-off)"]


def test_3_4_deliv_kind_link_without_dv_kind_table(db):
    # 04의 dv_kind가 없거나 아직 비어 있으면 연결하지 않고 0을 돌려준다(멱등). 이름 표는 남아 있다.
    assert tmpl_seed.DELIV_BY_TASK_NAME["고압 모듈 용접"] == "용접 기록"
    assert tmpl_seed.DELIV_BY_TASK_NAME["착수 회의(Kick-off)"] == "회의록"
    with db() as s:
        from sqlalchemy import inspect

        if not inspect(s.get_bind()).has_table("dv_kind"):
            assert tmpl_seed.link_template_deliv_kinds(s) == 0


def test_seed_is_idempotent(db):
    with db() as s:
        tmpl_seed.run(s)
        from pms.modules.pj.seed import s230_stages, s220_rules

        s230_stages.run(s)
        s220_rules.run(s)
        assert _count(s, WbStage) == 7 and _count(s, WbTemplate) == 1 and _count(s, WbTemplateTask) == 47
        assert _count_where(s, NtRule, NtRule.rule_cd.like("PJ-%")) == 7


# ---------------------------------------------------------------- 6 유일 색인


def _project(s, no="T-0001", **kw):
    base = dict(pjt_guid=f"g-{no}", erp_pjt_no=no, pjt_name="시험 프로젝트", kind_cd=code("2003", "국내 수주", session=s),
                mgmt_status_cd=code("2002", "진행", session=s), status_cd=code("2001", "시작전", session=s),
                sec_grade_cd=code("1008", "사내", session=s), data_origin_cd=code("1009", "자사", session=s))
    base.update(kw)
    p = PjProject(**base)
    s.add(p)
    s.flush()
    return p


def test_6_unique_erp_pjt_no(db):
    with db() as s:
        _project(s, "TST-U1")
        with pytest.raises(IntegrityError):
            _project(s, "TST-U1", pjt_guid="g-other")
        s.rollback()


def test_6_unique_team_member_and_baseline_no_and_stage_name(db):
    with db() as s:
        p = _project(s, "TST-U2")
        s.add(PjTeam(pjt_seq=p.pjt_seq, user_seq=900001, source_cd="화면"))
        s.flush()
        s.add(PjTeam(pjt_seq=p.pjt_seq, user_seq=900001, source_cd="화면"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        s.add(WbStage(stage_order=99, stage_name="착수", gate_code="GR99", gate_name="x"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        s.add(WbStage(stage_order=99, stage_name="시험 단계", gate_code="GR1", gate_name="x"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        p = _project(s, "TST-U3")
        mk = dict(pjt_seq=p.pjt_seq, bl_no="BL00", bl_kind_cd=code("2008", "초기계획", session=s), bl_name="초기계획", saved_by=1)
        from datetime import datetime

        s.add(WbBaseline(saved_at=datetime(2027, 1, 1), **mk))
        s.flush()
        s.add(WbBaseline(saved_at=datetime(2027, 1, 2), **mk))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_6_unique_task_key_template_version_and_erp_type(db):
    with db() as s:
        p = _project(s, "TST-U4")
        t = dict(pjt_seq=p.pjt_seq, sort_no=1, depth=0, task_type_cd=code("2004", "PROJECT", session=s), task_key="k-1")
        s.add(WbTask(**t))
        s.flush()
        s.add(WbTask(**{**t, "sort_no": 2}))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        base = _tmpl(s)
        s.add(WbTemplate(tmpl_name=base.tmpl_name, ver=1, type_seq=base.type_seq, status_cd=base.status_cd))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        # 값이 있는 erp_type_cd는 유일, 비어 있으면 여럿 가능(SQLite에서는 NULL 중복 허용)
        s.add(PjType(type_name="시험유형1", erp_type_cd="TST-T"))
        s.add(PjType(type_name="시험유형2", erp_type_cd=None))
        s.add(PjType(type_name="시험유형3", erp_type_cd=None))
        s.flush()
        s.add(PjType(type_name="시험유형4", erp_type_cd="TST-T"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        s.add(PjProgram(program_name="시험 프로그램"))
        s.flush()
        s.add(PjProgram(program_name="시험 프로그램"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
