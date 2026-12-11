"""02 9.1 IF-PMS-04 WBS 가져오기 요청 응답 `GET /if/v1/pms/projects/{프로젝트번호}/wbs`.

ERP `wbs_services.pull_wbs`가 읽는 모양: `{erp_pjt_no, baseline_no, tasks: [{task_key, parent_key, wbs_no, task_name, task_type, task_flag, plan_from,
plan_to, plan_days, weight, plan_mh, erp_unit_no, dept_cd}]}`(통지 `POST /if/v1/erp/pms-wbs`와 같은 본문). 기준선이 없으면 404 `no_baseline`.
서명한 `GET`(본문 자리에 빈 문자열)으로 부른다. 서명이 없거나 틀리면 거절한다.
"""

import uuid
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.pj import baseline, edit, lock
from pms.modules.sy.models import IfAccount, IfLog

from .pjkit import by_name, edit_project, srow, trow

D = date
TASK_KEYS = {"task_key", "parent_key", "wbs_no", "task_name", "task_type", "task_flag", "plan_from", "plan_to", "plan_days", "weight", "plan_mh",
             "erp_unit_no", "dept_cd"}


@pytest.fixture()
def key(db):
    with db() as s:
        return accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())


def get(client, raw, no, *, request_id=None, sign=True, path=None):
    url = path or f"/if/v1/pms/projects/{no}/wbs"
    headers = sign_headers("erp-to-pms", derive_sign_key(raw), b"", method="GET", url=url, request_id=request_id) if sign else {}
    return client.get(url, headers=headers)


def _wbs(db, make_user, no, *, baselines=1):
    pm = make_user("iwpm" + no[-1], ["PM"], name="시험PM")
    with db() as s:
        p, r = edit_project(s, no, pm)
        rows = [srow(s, "제작"),
                trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10), task_flag="주요"),
                trow("b", "나", "제작", D(2027, 1, 11), D(2027, 1, 15)),
                trow("g", "게이트", "제작", D(2027, 1, 16), D(2027, 1, 16), is_milestone=True, task_flag="Key")]
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=[{"pred": "a", "succ": "b"}, {"pred": "b", "succ": "g"}], user_seq=pm, session_id="W1")
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm, description="초기 계획")
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        if baselines > 1:  # 지금 계획의 `나`를 5일 늘리고 변경계획으로 저장한다
            by_name(s, p.pjt_seq)["나"].plan_to = D(2027, 1, 20)
            baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd="기타", reason_text="일정 조정", user_seq=pm)
        return p.pjt_seq


def test_get_wbs_returns_latest_baseline_in_erp_body_shape(client, key, db, make_user):
    """# 02 9.1 WBS 내보내기: 가장 최근 기준선을 IF-PMS-04 본문과 같은 모양으로. 프로젝트번호·기준 계획 번호·작업 키 목록(STAGE의 상위 키는 비운다, PROJECT 행은 없다)."""
    _wbs(db, make_user, "TSTW-001")
    r = get(client, key, "TSTW-001")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["erp_pjt_no"] == "TSTW-001" and j["baseline_no"] == "BL00"
    tasks = j["tasks"]
    assert len(tasks) == 5 - 1 and all(set(t) == TASK_KEYS for t in tasks)  # STAGE 1 + 작업 3 (PROJECT 행 제외)
    stage = next(t for t in tasks if t["task_type"] == "STAGE")
    assert stage["parent_key"] is None and stage["task_name"] == "제작" and stage["plan_from"] == "2027-01-01" and stage["plan_to"] == "2027-01-16"
    leaf = next(t for t in tasks if t["task_name"] == "가")
    assert (leaf["parent_key"], leaf["task_type"], leaf["task_flag"], leaf["plan_days"], leaf["weight"], leaf["plan_mh"]) == (
        stage["task_key"], "TASK", "주요", 10, 10, None)
    assert stage["weight"] == 10 + 5 + 0  # 요약 행은 하위 말단 기간의 합
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04").order_by(IfLog.log_seq.desc())).first()
        assert lg.http_status == 200 and lg.if_key == "TSTW-001"


def test_get_wbs_serves_the_most_recent_baseline_after_a_change_plan(client, key, db, make_user):
    """# 02 9.1: 변경계획을 저장하면 그 기준선(`BL01`)이 가장 최근이다. 지금 계획(저장하지 않은 편집)이 아니라 기준선 값을 준다."""
    _wbs(db, make_user, "TSTW-002", baselines=2)
    j = get(client, key, "TSTW-002").json()
    assert j["baseline_no"] == "BL01"
    assert next(t for t in j["tasks"] if t["task_name"] == "나")["plan_to"] == "2027-01-20"


def test_get_wbs_without_baseline_is_404_no_baseline(client, key, db, make_user):
    """# 02 9.1: 기준선이 없으면 404 `no_baseline`(ERP `pull_wbs`는 404를 "기준 계획이 없다"로 읽는다)."""
    pm = make_user("iwpm9", ["PM"])
    with db() as s:
        edit_project(s, "TSTW-003", pm)
    r = get(client, key, "TSTW-003")
    assert r.status_code == 404 and r.json()["code"] == "no_baseline" and r.json()["result"] == "error"


def test_get_wbs_unknown_project_is_404(client, key):
    r = get(client, key, "NOPE-000")
    assert r.status_code == 404 and r.json()["code"] == "project_not_found"


def test_get_wbs_requires_a_valid_signature_and_a_fresh_request_id(client, key, db, make_user):
    """# 연동 계약 6 인증: 서명이 없거나 틀리면 401(GET도 같은 검사), 같은 요청 ID를 다시 쓰면 409. 사람 계정 세션으로는 부를 수 없다."""
    _wbs(db, make_user, "TSTW-004")
    assert get(client, key, "TSTW-004", sign=False).status_code == 401
    assert get(client, "wrong-key-0123456789abcdefghij", "TSTW-004").status_code == 401
    rid = str(uuid.uuid4())
    assert get(client, key, "TSTW-004", request_id=rid).status_code == 200
    assert get(client, key, "TSTW-004", request_id=rid).status_code == 409
    assert client.get("/if/v1/pms/projects/TSTW-004/wbs", headers={"X-IF-Account": "pmsadmin"}).status_code == 401


def test_get_wbs_account_must_be_allowed_for_if_pms_04(client, key, db, make_user):
    """# 연동 계약 6 권한: 연동 계정은 허용 인터페이스만 부른다. 허용 목록에서 IF-PMS-04를 빼면 403."""
    _wbs(db, make_user, "TSTW-005")
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        a.allowed_if = "IF-PMS-02,IF-PMS-03"
    assert get(client, key, "TSTW-005").status_code == 403
