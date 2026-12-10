"""01 7.5 IF-GW-01 행 반영 규칙: 순서 거르기, 덮어쓰기, 삭제, 부모 없음(보류), 코드 저장, 오류 행, 경고."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name

from gw.modules.og.models import OgBizUnit, OgDept, OgEmp
from gw.modules.sy.models import SyCode, SyCodeMajor


def _get(db, model, col, val):
    with db() as s:
        row = s.scalars(select(model).where(col == val)).first()
        if row is not None:
            s.expunge(row)
        return row


# ---------------------------------------------------------------- 순서·덮어쓰기

def test_biz_unit_order_filter_7_5(apply, row_bu, db):  # 7.5 "순서": changed_at ≤ 저장된 erp_changed_at이면 건너뜀
    assert apply("biz-units", row_bu("TB9", "시험A")).status == "반영"
    same = apply("biz-units", row_bu("TB9", "시험B"))  # 같은 changed_at
    assert (same.status, same.reason) == ("건너뜀", "순서가 지난 행(changed_at)")
    assert apply("biz-units", row_bu("TB9", "시험C", changed_at="2027-01-03T00:00:00")).status == "건너뜀"  # 더 옛 것
    assert _get(db, OgBizUnit, OgBizUnit.biz_unit_cd, "TB9").biz_unit_name == "시험A"
    assert apply("biz-units", row_bu("TB9", "시험D", changed_at="2027-01-05T00:00:00")).status == "반영"  # 더 새 것
    assert _get(db, OgBizUnit, OgBizUnit.biz_unit_cd, "TB9").biz_unit_name == "시험D"


def test_dept_overwrite_keeps_gw_hide_7_5(apply, row_dept, db):  # 7.5 "덮어쓰기": 그룹웨어 칸(조직도에서 숨김)은 그대로
    assert apply("depts", row_dept("TD9", "시험부서")).status == "반영"
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "TD9")).one().gw_hide_yn = True
    r = apply("depts", row_dept("TD9", "이름 바뀜", changed_at="2027-01-05T00:00:00"))
    assert r.status == "반영" and not r.created
    d = _get(db, OgDept, OgDept.dept_cd, "TD9")
    assert d.dept_name == "이름 바뀜" and d.gw_hide_yn is True  # ERP 칸만 덮어썼다
    assert d.erp_changed_at.isoformat() == "2027-01-05T00:00:00" and d.if_request_id == "REQ-1"


def test_dept_start_date_alias_9_4(apply, row_dept, db):  # 9.4는 시작일, ERP 본문은 begin_date: 둘 다 받는다
    row = row_dept("TD8", "시험부서", begin=None, start_date="2021-05-01")
    assert apply("depts", row).status == "반영"
    assert str(_get(db, OgDept, OgDept.dept_cd, "TD8").start_date) == "2021-05-01"


# ---------------------------------------------------------------- 부모 없음 -> 보류

def test_dept_without_biz_unit_is_held_7_5(apply, row_dept, db):  # 7.5 "부모 없음": 그 행만 보류, 사유 `기준정보 대기 {묶음} {키}`
    r = apply("depts", row_dept("TD7", bu="NOPE"))
    assert (r.status, r.reason) == ("보류", "기준정보 대기 사업단위 NOPE")
    assert _get(db, OgDept, OgDept.dept_cd, "TD7") is None


def test_emp_without_dept_is_held_7_5(apply, row_emp, db):  # 7.5 묶음별 처리: 사원의 부모는 부서(부서코드)
    r = apply("employees", row_emp("T10001", dept="NOPE"))
    assert (r.status, r.reason) == ("보류", "기준정보 대기 부서 NOPE")
    assert _get(db, OgEmp, OgEmp.emp_no, "T10001") is None


def test_external_emp_parent_is_work_dept_7_5(apply, row_emp):  # 부서코드가 비면 근무부서가 부모
    ext = dict(dept=None, work_dept="NOPE", kind="외부사원", employ="소속외근로자", grade=None, duty=None)
    r = apply("employees", row_emp("X990001", **ext))
    assert (r.status, r.reason) == ("보류", "기준정보 대기 부서 NOPE")
    assert apply("employees", row_emp("X990001", **{**ext, "work_dept": "D630"})).status == "반영"


def test_held_row_released_when_parent_arrives_7_5(apply, row_dept, row_bu, db):  # 같은 요청 안에서 부모가 앞이면 바로 처리, 다시 오면 반영
    assert apply("depts", row_dept("TD6", bu="TB6")).status == "보류"
    assert apply("biz-units", row_bu("TB6")).status == "반영"
    r = apply("depts", row_dept("TD6", bu="TB6"))  # 보류 풀기 뒤 다시 처리(같은 changed_at이어도 저장된 적이 없으므로 반영)
    assert r.status == "반영" and r.release_reason == "기준정보 대기 부서 TD6"
    assert apply("depts", row_dept("TD6", bu="TB6")).status == "건너뜀"


def test_same_request_parent_first_7_5(db, row_bu, row_dept):  # 같은 트랜잭션 안에서 부모를 먼저 반영하면 자식이 바로 반영된다
    from gw.modules.og import services as og

    with db() as s:
        a = og.apply_row("biz-units", row_bu("TB5"), "R", session=s)
        b = og.apply_row("depts", row_dept("TD5", bu="TB5"), "R", session=s)
        c = og.apply_row("employees", {}, "R", session=s)
    assert (a.status, b.status, c.status) == ("반영", "반영", "오류")


# ---------------------------------------------------------------- 삭제

def test_deleted_flag_sets_erp_deleted_7_5(apply, row_dept, db):  # 7.5 "삭제": 지우지 않고 erp_deleted 1
    apply("depts", row_dept("TD4"))
    r = apply("depts", {"dept_cd": "TD4", "deleted": True, "changed_at": "2027-01-06T00:00:00"})
    assert r.status == "반영"
    d = _get(db, OgDept, OgDept.dept_cd, "TD4")
    assert d is not None and d.erp_deleted is True
    again = apply("depts", {"dept_cd": "TD4", "deleted": True, "changed_at": "2027-01-06T00:00:00"})
    assert again.status == "건너뜀"  # 같은 changed_at
    assert apply("depts", {"dept_cd": "NOPE9", "deleted": True, "changed_at": "2027-01-06T00:00:00"}).status == "건너뜀"


def test_later_normal_row_undeletes_7_5(apply, row_dept, db):  # 더 새 정상 행이 오면 다시 쓴다
    apply("depts", row_dept("TD3"))
    apply("depts", {"dept_cd": "TD3", "deleted": True, "changed_at": "2027-01-06T00:00:00"})
    assert apply("depts", row_dept("TD3", changed_at="2027-01-07T00:00:00")).status == "반영"
    assert _get(db, OgDept, OgDept.dept_cd, "TD3").erp_deleted is False


# ---------------------------------------------------------------- 코드

def test_emp_codes_created_and_renamed_7_5(apply, row_emp, db):  # 7.5 "코드": ERP 행이 없으면 만들고(대분류도) 이름이 다르면 고친다
    row = row_emp("T10010")
    row["grade"] = {"code": "2004099", "name": "신입직급"}  # 새 코드
    assert apply("employees", row).status == "반영"
    with db() as s:
        c = s.get(SyCode, "2004099")
        assert (c.code_name, c.major_cd, c.erp_changed_at.isoformat(), c.if_request_id) == ("신입직급", "2004",
                                                                                          "2027-01-04T10:00:00", "REQ-1")
        assert code_name(s.scalars(select(OgEmp).where(OgEmp.emp_no == "T10010")).one().grade_cd, session=s) == "신입직급"
    row["grade"] = {"code": "2004099", "name": "수습직급"}  # 이름이 달라지면 고친다
    assert apply("employees", {**row, "changed_at": "2027-01-05T00:00:00"}).status == "반영"
    with db() as s:
        assert s.get(SyCode, "2004099").code_name == "수습직급"


def test_new_erp_major_created_7_5(apply, row_emp, db):  # 대분류가 없으면 code_owner ERP로 만든다(기존 대분류를 지우고 시험)
    row = row_emp("T10011", job=None) | {"job": {"code": "2006008", "name": "용접"}}
    with db() as s:
        for c in s.scalars(select(SyCode).where(SyCode.major_cd == "2006")):
            s.delete(c)
        s.delete(s.get(SyCodeMajor, "2006"))
    r = apply("employees", row)
    assert r.status == "반영"
    with db() as s:
        m = s.get(SyCodeMajor, "2006")
        assert m.code_owner == "ERP" and s.get(SyCode, "2006008").code_name == "용접"


def test_code_major_clash_with_gw_rejected_7_5(apply, row_emp, db):  # 대분류가 그룹웨어 대분류와 겹치면 그 행을 거절
    row = row_emp("T10012")
    row["emp_kind"] = {"code": "1501001", "name": "영구사용"}
    r = apply("employees", row)
    assert r.status == "오류" and "대분류" in r.reason
    row = row_emp("T10012")
    row["duty"] = {"code": "1501001", "name": "영구사용"}  # 직책 칸에 그룹웨어 코드를 넣어도 거절
    assert apply("employees", row).status == "오류"
    with db() as s:
        assert s.scalars(select(OgEmp).where(OgEmp.emp_no == "T10012")).first() is None


# ---------------------------------------------------------------- 형식이 틀린 행

def test_bad_rows_are_errors_not_exceptions_7_5(apply, row_emp, row_dept, row_bu):  # 7.5 "응답": 형식이 틀린 행은 errors에 넣고 나머지는 처리
    assert apply("biz-units", {"biz_unit_name": "이름만", "changed_at": "2027-01-04T00:00:00"}).status == "오류"
    assert apply("biz-units", row_bu("TB4", changed_at="어제")).status == "오류"
    assert apply("depts", row_dept("TD2", begin="날짜아님")).status == "오류"
    assert apply("employees", row_emp("T10020", name=None)).status == "오류"
    assert apply("employees", row_emp("T10021", status=None)).status == "오류"  # 재직구분 필수
    assert apply("employees", row_emp("T10022", join_date="2027-13-45")).status == "오류"
    r = apply("employees", row_emp("T10023", grade="대리") | {"grade": {"code": "2005001", "name": "팀원"}})
    assert r.status == "오류" and "2004" in r.reason  # 직급 칸에 다른 대분류 코드


def test_row_key_names_are_erp_keys_9_4(apply, row_emp, db):  # 입력 키는 ERP 본문 그대로(소속업체명은 cust_name)
    ext = dict(dept=None, work_dept="D630", kind="외부사원", employ="소속외근로자", grade=None, duty=None, cust_name="시험업체(주)")
    assert apply("employees", row_emp("X990002", **ext)).status == "반영"
    assert _get(db, OgEmp, OgEmp.emp_no, "X990002").ext_company_name == "시험업체(주)"


# ---------------------------------------------------------------- 경고

def test_dept_warnings_7_5(apply, row_dept, row_emp):  # 7.5 묶음별 처리의 경고
    r = apply("depts", row_dept("TD1X", up="NOPE-UP", head="NOBODY"))
    assert r.status == "반영"
    assert any("상위부서 없음" in w for w in r.warnings) and any("부서장 사원 없음" in w for w in r.warnings)
    apply("depts", row_dept("TD1Y"))
    apply("employees", row_emp("T10030", dept="TD1Y"))
    ended = apply("depts", row_dept("TD1Y", end="2020-12-31", changed_at="2027-01-05T00:00:00"))
    assert any("재직 사원 1명" in w for w in ended.warnings)  # 종료된 부서의 재직 사원 수


def test_email_change_warns_7_5(apply, row_emp):  # 이메일이 바뀌면 경고(2단계 인증 주소가 바뀌므로)
    apply("employees", row_emp("T10040"))
    r = apply("employees", row_emp("T10040", email="new@example.local", changed_at="2027-01-05T00:00:00"))
    assert r.status == "반영" and any("이메일이 바뀌었습니다" in w for w in r.warnings)
