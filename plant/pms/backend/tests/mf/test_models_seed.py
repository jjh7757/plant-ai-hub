"""05 제조확장: 테이블 12개(6.14절)와 기준 seed 대조(3.1·3.2절, 7.8절, 01 4.7·7.8절)."""

from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plant_common.codes import code, code_name

from pms.modules.mf.models import (
    MfDelivItem, MfMat, MfMatAlert, MfModule, MfNcr, MfShipment, MfUnit,
)
from pms.modules.sy.models import NtRule, SyCode, SyCodeMajor, SyConfig, SyJob

MF_TABLES = {
    "mf_unit", "mf_unit_hist", "mf_deliv_item", "mf_module", "mf_insp", "mf_ncr", "mf_ncr_log", "mf_mat", "mf_mat_due_hist",
    "mf_mat_link", "mf_mat_alert", "mf_shipment",
}


def test_12_tables(app):
    from pms.db import Base

    assert {t for t in Base.metadata.tables if t.startswith("mf_")} == MF_TABLES  # 05 6.14절


# ---------------------------------------------------------------- 3.1 코드


def test_3_1_majors_and_values(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("5%")))}
        assert sorted(majors) == [f"500{i}" for i in range(1, 10)]
        assert all(m.owner_doc == "05" for m in majors.values())
        assert not majors["5001"].fixed_yn and majors["5008"].fixed_yn and majors["5008"].system_yn
        assert majors["5006"].ext_source == "ERP 7010"

        def names(major):
            return [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))]

        assert names("5001") == ["압력부 모듈(하프)", "헤더·연결관", "드럼", "덕트·케이싱", "연돌·댐퍼", "배관·밸브", "철구조물", "기타"]
        assert code("5001", "기타") == "5001099"
        assert names("5002") == ["합격", "불합격", "보류"]
        assert names("5003") == ["재작업", "보수", "특채", "폐기"]
        assert names("5004") == ["발행", "처리중", "재검사대기", "종결"]
        assert names("5005") == ["요청 전", "요청", "품의", "발주", "납품", "입고"]
        assert names("5006") == ["전용자재", "공용자재", "외주제작", "사내제작"]
        assert names("5007") == ["납품 지연", "작업 계획 초과", "제작 영향", "미발주"]
        assert names("5008") == ["예정", "주의", "위험", "지연", "준수", "지연납품"]
        assert names("5009") == ["출고", "출고취소"]

        def num(major, name):
            return s.get(SyCode, code(major, name)).num_val

        assert num("5002", "불합격") == 1 and num("5002", "합격") == 0                    # 불합격 여부
        assert num("5003", "재작업") == 1 and num("5003", "특채") == 0                    # 재작업 동반 여부
        assert num("5004", "종결") == 0 and num("5004", "발행") == 1                      # 미결 여부
        assert [num("5005", n) for n in ["요청 전", "입고"]] == [1, 6]                    # 순서
        assert num("5007", "제작 영향") == 2 and num("5007", "미발주") == 1               # 심한 정도(7.5절)
        assert num("5008", "준수") == 1 and num("5008", "위험") == 0                      # 끝난 판정
        assert num("5009", "출고") == 1 and num("5009", "출고취소") == -1                 # 부호
        assert code_name("5008003") == "위험"


# ---------------------------------------------------------------- 3.2 설정


def test_3_2_config_keys(db):
    from pms.modules.sy import services as sy

    with db() as s:
        rows = {r.config_key: r for r in s.scalars(select(SyConfig).where(SyConfig.config_key.like("MF\\_%", escape="\\")))}
        assert set(rows) == {"MF_OTD_TARGET", "MF_OTD_BASE", "MF_DUE_WARN_DAYS", "MF_DUE_WARN_WINDOW", "MF_DUE_SOON_DAYS",
                             "MF_NOPO_WARN_DAYS", "MF_NCR_ISSUE_AUTO", "MF_MODULE_NO_FMT"}
        assert all(r.owner_doc == "05" for r in rows.values())
        assert sy.config("MF_OTD_TARGET", session=s) == 85
        assert sy.config("MF_OTD_BASE", session=s) == "현재"
        assert sy.config("MF_DUE_WARN_DAYS", session=s) == 14 and sy.config("MF_DUE_WARN_WINDOW", session=s) == 90
        assert sy.config_list("MF_DUE_SOON_DAYS", session=s) == ["30", "7"]
        assert sy.config("MF_NOPO_WARN_DAYS", session=s) == 30
        assert sy.config("MF_NCR_ISSUE_AUTO", session=s) is True
        assert sy.config("MF_MODULE_NO_FMT", session=s) == "MOD-{nn}"


# ---------------------------------------------------------------- 7.8 알림 규칙, 01 4.7·7.8절 대조


def test_7_8_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "05"))}
        assert set(rules) == {"MF-01", "MF-02", "MF-03", "MF-04", "MF-05", "MF-06"}

        def row(cd):
            r = rules[cd]
            return (code_name(r.timing_cd), code_name(r.mail_group_cd), r.mail_yn, r.screen_yn, r.extractor)

        # MF-01은 화면 즉시·메일 다음 배치 = 메일 묶음 `일일 알림 메일`(01 4.7절 마지막 문단)
        assert row("MF-01") == ("즉시", "일일 알림 메일", True, True, None)
        assert row("MF-02") == ("일일", "일일 알림 메일", True, False, "mf_extract_mat_alert")      # 메일(하루 한 번 묶음)
        assert row("MF-03") == ("즉시", "일일 알림 메일", True, True, None)                          # 메일, 화면 알림. 배치가 nt_put
        assert row("MF-04") == ("일일", "일일 알림 메일", True, False, "mf_extract_due_soon")
        assert row("MF-05") == ("즉시", "일일 알림 메일", False, True, None)                        # 화면 알림
        assert row("MF-06") == ("즉시", "일일 알림 메일", False, True, None)
        assert all(r.phase == 1 and r.use_yn and not r.mandatory_yn for r in rules.values())
        # 일일 규칙만 추출 처리 이름이 있다
        assert all((r.extractor is not None) == (code_name(r.timing_cd) == "일일") for r in rules.values())
        assert "{ncr_no}" in rules["MF-01"].line_tpl and "NCR:" in rules["MF-01"].param_desc


def test_mf_daily_job_is_01s_only(db):
    with db() as s:
        jobs = s.scalars(select(SyJob).where(SyJob.task_name == "MF.DAILY")).all()
        assert len(jobs) == 1 and jobs[0].owner_doc == "05"  # 05 seed는 다시 넣지 않는다


def test_rule_codes_unique(db):
    with db() as s:
        assert s.execute(select(NtRule.rule_cd, func.count()).group_by(NtRule.rule_cd).having(func.count() > 1)).all() == []


# ---------------------------------------------------------------- 유일 색인


def _unit(**kw):
    base = dict(pjt_seq=1, erp_unit_no="P-01", sec_grade=code("1008", "사내"), data_origin=code("1009", "자사"))
    base.update(kw)
    return MfUnit(**base)


def test_unique_unit_per_project(db):
    with db() as s:
        s.add(_unit())
        s.flush()
        s.add(_unit(pjt_seq=2))  # 다른 프로젝트는 같은 호기번호 가능
        s.flush()
        s.add(_unit())
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_unique_module_task_and_number(db):
    with db() as s:
        u = _unit()
        s.add(u)
        s.flush()
        s.add(MfModule(pjt_seq=1, task_seq=1, task_key="k1", unit_seq=u.unit_seq, module_no="MOD-01"))
        s.flush()
        s.add(MfModule(pjt_seq=1, task_seq=2, task_key="k2", unit_seq=u.unit_seq, module_no="MOD-01"))  # 호기 안 번호 유일
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_unique_ncr_mat_shipment_alert(db):
    grade, origin = code("1008", "사내"), code("1009", "자사")
    with db() as s:
        s.add(MfNcr(pjt_seq=1, ncr_no="N1", sec_grade=grade, data_origin=origin))
        s.flush()
        s.add(MfNcr(pjt_seq=1, ncr_no="N1", sec_grade=grade, data_origin=origin))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        m = MfMat(pjt_seq=1, erp_bom_serl=5, erp_unit_no="", sec_grade=grade)
        s.add(m)
        s.flush()
        s.add(MfMat(pjt_seq=1, erp_bom_serl=5, erp_unit_no="P-01", sec_grade=grade))  # 호기가 다르면 다른 줄
        s.flush()
        s.add(MfMat(pjt_seq=1, erp_bom_serl=5, erp_unit_no="", sec_grade=grade))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        kw = dict(pjt_seq=1, inv_no="INV1", inv_serl=1, seq_no=1, ship_kind_cd=code("5009", "출고"))
        s.add(MfShipment(**kw))
        s.flush()
        s.add(MfShipment(**kw))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        m = MfMat(pjt_seq=1, erp_bom_serl=9, erp_unit_no="", sec_grade=grade)
        s.add(m)
        s.flush()
        a = dict(mat_seq=m.mat_seq, alert_kind_cd=code("5007", "납품 지연"), opened_at=date(2027, 1, 1))
        s.add(MfMatAlert(**a))
        s.flush()
        s.add(MfMatAlert(**{**a, "opened_at": date(2027, 1, 2)}))  # 풀렸다 다시 잡히면 새 줄
        s.flush()
        s.add(MfMatAlert(**a))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_unique_deliv_item_serl(db):
    with db() as s:
        s.add(MfDelivItem(pjt_seq=777771, erp_serl=1))
        s.flush()
        s.add(MfDelivItem(pjt_seq=777771, erp_serl=1))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
