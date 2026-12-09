"""04 게이트와 품질의 테이블(6절)·기준 seed(3.1·3.2·3.3·3.5·3.6·7.12절) 대조와 유일 색인."""

from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plant_common.codes import code

from pms.modules.gr.models import DvKind, GrCheckTmpl, GrGate, IsIssue
from pms.modules.sy.models import NtRule, SyCode, SyCodeMajor, SyConfig

TABLES = {
    "gr_check_tmpl", "gr_gate", "gr_review", "gr_check", "gr_condition", "gr_gate_hist",  # 게이트 6
    "is_issue", "is_hist",  # 이슈 2
    "rk_risk", "rk_risk_hist",  # 리스크 2
    "dv_kind", "dv_doc", "dv_file", "dv_file_ver", "dv_acl", "dv_comment", "dv_download_log",  # 산출물·첨부 7
}


def test_6_17_tables(app):
    from pms.db import Base

    mine = {t for t in Base.metadata.tables if t.split("_")[0] in ("gr", "is", "rk", "dv")}
    assert mine == TABLES
    # 공통 컬럼: 내려받기 기록만 없다(6.5절)
    for name in TABLES:
        cols = set(Base.metadata.tables[name].columns.keys())
        assert ("created_by" in cols) == (name != "dv_download_log"), name
        assert "company_seq" not in cols and "biz_unit_seq" not in cols


def test_6_code_columns_point_to_sy_code(app):
    from pms.db import Base

    t = Base.metadata.tables
    for tbl, col in [("gr_gate", "status_cd"), ("is_issue", "src_cd"), ("dv_file", "owner_kind_cd"), ("rk_risk", "class_cd")]:
        assert [fk.target_fullname for fk in t[tbl].c[col].foreign_keys] == ["sy_code.code_cd"]
    # 다른 모듈의 표를 가리키는 칸에는 외래 키를 걸지 않는다
    for tbl, col in [("gr_gate", "pjt_seq"), ("gr_gate", "stage_seq"), ("is_issue", "task_seq"), ("is_issue", "unit_seq"),
                     ("gr_check", "task_seq"), ("dv_doc", "task_seq"), ("rk_risk", "owner_user_seq")]:
        assert not t[tbl].c[col].foreign_keys, (tbl, col)


# ---------------------------------------------------------------- 3.1 코드


def test_3_1_majors(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("4%")))}
        assert sorted(majors) == ["4001", "4002", "4003", "4004", "4005", "4006", "4011", "4012", "4013", "4014",
                                  "4021", "4022", "4023", "4024", "4031", "4032"]
        assert all(m.owner_doc == "04" for m in majors.values())
        # 고칠 수 있나: 아니오 = 고정+시스템, 이름만 = 고정, 추가 가능 = 둘 다 아님
        addable = {k for k, m in majors.items() if not m.fixed_yn}
        assert addable == {"4012", "4021", "4023"}
        name_only = {k for k, m in majors.items() if m.fixed_yn and not m.system_yn}
        assert name_only == {"4004", "4031"}

        def names(major):
            return [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))]

        assert names("4001") == ["대기", "진행", "통과", "조건부통과", "반려", "스킵"]
        assert names("4002") == ["요청", "회수", "통과", "조건부통과", "반려"]
        assert names("4003") == ["Pass", "Partial", "Fail", "미점검"]
        assert names("4004") == ["일정", "품질", "원가", "산출물", "이슈·리스크"]
        assert names("4006") == ["미이행", "이행보고", "확인", "기한경과"]
        assert names("4011") == ["오픈", "진행", "조치완료", "종료", "취소", "홀드"]
        assert names("4012") == ["일정 지연", "품질 문제", "고객 변심", "기준 이견", "자료 지연", "기타 사유"]
        assert names("4031") == ["미평가", "적합", "보완필요", "부적합"]
        assert len(names("4032")) == 10
        assert code("4001", "조건부통과", session=s) == "4001004"


def test_3_1_abbreviations_and_values(db):
    with db() as s:
        ext = {c.code_name: c.ext_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd.in_(["4013", "4014"])))}
        assert ext["긴급"] == "H" and ext["중요"] == "M" and ext["일반"] == "L"
        assert {ext[n] for n in ("직접 등록", "작업 지연", "게이트 지연", "조건 기한경과", "NCR", "리스크 전환")} == {
            "MANUAL", "WK_DELAY", "GR_DELAY", "GR_COND", "NCR", "RISK"}
        num = {c.code_name: c.num_val for c in s.scalars(select(SyCode).where(SyCode.major_cd == "4022"))}
        assert num == {"상": 3, "중": 2, "하": 1}


# ---------------------------------------------------------------- 3.2 설정


def test_3_2_config_keys(db):
    from pms.modules.sy.services import config

    keys = ["rk.attention_score", "gr.due_soon_days", "gr.delay_issue_auto", "is.delay_high_days", "gr.cond_notice_days", "is.want_days",
            "is.blocker_clear_status", "is.ncr_gr_blocker", "dv.store_root", "dv.file_max_mb", "dv.allow_ext", "dv.bulk_max_cnt",
            "dv.bulk_max_gb", "dv.download_log_years"]
    with db() as s:
        rows = {c.config_key: c for c in s.scalars(select(SyConfig).where(SyConfig.owner_doc == "04"))}
        assert sorted(rows) == sorted(keys)
        assert config("rk.attention_score", session=s) == 6
        assert config("gr.due_soon_days", session=s) == 7
        assert config("gr.delay_issue_auto", session=s) is True
        assert config("is.delay_high_days", session=s) == 14
        assert config("is.want_days", session=s) == 7
        assert config("is.ncr_gr_blocker", session=s) is True
        assert config("is.blocker_clear_status", session=s) == "종료,취소"
        assert config("dv.store_root", None, session=s) is None  # 비워 둔다 → DATA_DIR/files
        assert config("dv.file_max_mb", session=s) == 200
        assert (config("dv.bulk_max_cnt", session=s), config("dv.bulk_max_gb", session=s), config("dv.download_log_years", session=s)) == (200, 2, 5)
        assert "dwg" in config("dv.allow_ext", session=s).split(",")


# ---------------------------------------------------------------- 3.3 게이트 점검 기준


def test_3_3_check_tmpl_items(db):
    expect_per_gate = {"GR1": 5, "GR2": 6, "GR3": 5, "GR4": 4, "GR5": 4, "GR6": 3, "GR7": 2}
    with db() as s:
        rows = list(s.scalars(select(GrCheckTmpl).order_by(GrCheckTmpl.tmpl_seq)))
        assert len(rows) == sum(expect_per_gate.values()) == 29
        assert sum(1 for r in rows if r.is_required) == 24
        assert all(r.is_used for r in rows)
        by_name = {r.item_name: r for r in rows}
        assert by_name["미결 부적합"].ref_src == "NCR" and by_name["미결 부적합"].is_required
        assert by_name["구매 집행률"].ref_src == "COST" and not by_name["구매 집행률"].is_required
        assert by_name["장납기 자재 구매 착수"].ref_src == "PROC"
        assert by_name["착수 리스크 식별"].area_cd == code("4004", "이슈·리스크", session=s)
        assert by_name["승인도면 발주처 승인"].area_cd == code("4004", "산출물", session=s)
        # 02 표준 STAGE가 있으면 게이트 코드별로 STAGE를 찾아 채웠다
        from sqlalchemy import text

        stages = dict(s.execute(text("select gate_code, stage_seq from wb_stage")).all())
        if stages:
            per = {}
            for r in rows:
                per[r.stage_seq] = per.get(r.stage_seq, 0) + 1
            assert {stages[g]: n for g, n in expect_per_gate.items() if g in stages} == {k: per.get(k) for k in [stages[g] for g in expect_per_gate if g in stages]}
        else:
            assert all(r.stage_seq is None for r in rows)


# ---------------------------------------------------------------- 3.5·3.6 산출물 종류


def test_3_6_dv_kinds(db):
    with db() as s:
        kinds = {k.kind_name: k for k in s.scalars(select(DvKind))}
        assert len(kinds) == 24
        assert sum(1 for k in kinds.values() if k.need_eval) == 14
        lic = kinds["라이선서 설계 기준서"]
        assert lic.def_sec_grade == code("1008", "통제기술", session=s) and lic.def_data_origin == code("1009", "라이선서 제공", session=s)
        assert kinds["계약 기술 사양서"].def_sec_grade == code("1008", "대외비", session=s)
        assert kinds["인수증"].def_data_origin == code("1009", "발주처 제공", session=s)
        assert kinds["데이터북"].need_eval and kinds["회의록"].stage_seq is None and not kinds["회의록"].need_eval
        assert {"게이트 심사 보고서", "회의록", "기타", "착수 검토 보고서", "설계 검토 보고서"} <= set(kinds)
        assert all(k.is_used for k in kinds.values())


# ---------------------------------------------------------------- 7.12 알림 규칙


def test_7_12_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "04"))}
        assert sorted(rules) == ["DV-01", "DV-02", "GR-01", "GR-02", "GR-03", "GR-04", "GR-05", "IS-01", "IS-02", "IS-03", "IS-04", "IS-05",
                                 "RK-01", "RK-02"]
        daily = code("1101", "일일", session=s)
        assert {k for k, r in rules.items() if r.timing_cd == daily} == {"GR-03", "GR-04", "GR-05", "IS-03", "RK-02"}
        assert all(r.extractor for k, r in rules.items() if r.timing_cd == daily)
        assert not any(r.extractor for k, r in rules.items() if r.timing_cd != daily)
        assert {k for k, r in rules.items() if r.mandatory_yn} == {"GR-01", "IS-05"}
        assert all(r.mail_group_cd == code("1103", "일일 알림 메일", session=s) for r in rules.values())
        assert rules["IS-02"].importance_cd == code("1102", "긴급", session=s)
        assert all(r.title_tpl and r.line_tpl and r.link_tpl for r in rules.values())


# ---------------------------------------------------------------- 유일 색인


def _gate(s, pjt, stage, void=False):
    return GrGate(pjt_seq=pjt, stage_seq=stage, gate_no=stage, gate_code=f"GR{stage}", gate_name="시험",
                  status_cd=code("4001", "대기", session=s), is_void=void)


def test_6_unique_gate_per_stage_excluding_void(db):
    with db() as s:
        s.add(_gate(s, 9001, 1))
        s.flush()
        s.add(_gate(s, 9001, 1, void=True))  # 무효 행은 같은 STAGE가 있어도 된다
        s.add(_gate(s, 9001, 2))
        s.add(_gate(s, 9002, 1))
        s.flush()
        s.add(_gate(s, 9001, 1))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def _issue(s, pjt, no, **kw):
    base = dict(pjt_seq=pjt, issue_no=no, type_cd=code("4012", "일정 지연", session=s), severity_cd=code("4013", "중요", session=s),
                title="시험", raised_by=1, raised_on=date(2027, 1, 5), status_cd=code("4011", "오픈", session=s),
                src_cd=code("4014", "직접 등록", session=s), sec_grade=code("1008", "사내", session=s),
                data_origin=code("1009", "자사", session=s))
    base.update(kw)
    return IsIssue(**base)


def test_6_unique_issue_no_per_project(db):
    with db() as s:
        s.add(_issue(s, 9001, 1))
        s.add(_issue(s, 9002, 1))
        s.flush()
        s.add(_issue(s, 9001, 1))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_6_unique_kind_name(db):
    with db() as s:
        s.add(DvKind(kind_name="회의록", def_sec_grade=code("1008", "사내", session=s), def_data_origin=code("1009", "자사", session=s)))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
