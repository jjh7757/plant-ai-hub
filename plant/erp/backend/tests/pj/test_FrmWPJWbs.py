"""프로젝트WBS등록 (ERP 02 5.3절 S25, 6.4절, 9절 IF-PMS-04). 받은 WBS를 읽기 전용으로 보여 주고 [WBS가져오기]·통지로 덮어쓴다."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from erp.modules.ifm.models import IfLog
from erp.modules.pj.models import PjAuth, PjProgressReportRow, PjUnit, PjWbs

from .pmskit import WBS_PATH, fake_pms, k, make_period, pms_in, progress_body, prow, sample_tasks, wbs_body, wbs_task  # noqa: F401
from .projectkit import make_confirmed_project

P = "/api/v1/pj/FrmWPJWbs"
PROGRESS = "/if/v1/erp/pms-progress"


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def serve(db, body, status: int = 200):
    return fake_pms(db, lambda req: httpx.Response(status, json=body))


def query(c, pjt_seq):
    r = c.post(f"{P}/query", json={"cond": {"pjt_seq": pjt_seq}})
    assert r.status_code == 200, r.text
    return r.json()


def do_import(c, pjt_seq):
    return c.post(f"{P}/actions/import", json={"key": {"pjt_seq": pjt_seq}, "send": ["cond", "head"]})


def wbs_of(db, pjt_seq):
    with db() as s:
        rows = list(s.scalars(select(PjWbs).where(PjWbs.pjt_seq == pjt_seq)))
        s.expunge_all()
        return {w.wbs_key: w for w in rows}


def test_definition_matches_design(admin):  # 5.3 S25 버튼·머리·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"]  # 신규·저장·행삭제 없음
    assert [a["id"] for a in d["actions"]] == ["import"] and [j["id"] for j in d["jumps"]] == ["to_progress"]
    assert [f["label"] for f in d["head"]["fields"]] == ["프로젝트", "프로젝트번호", "프로젝트유형", "계획기간", "최근 수신일시", "PMS 기준계획 번호",
                                                         "마지막 가져오기 결과"]
    cols = d["sheets"][0]["columns"]
    assert [c["label"] for c in cols if not c.get("hidden")] == [
        "작업순서", "WBS명", "작업유형", "작업종류", "호기번호", "계획시작일", "계획종료일", "일정소요일수", "실적가중치", "계획공수(ManDay)", "책임부서", "삭제됨"]
    assert all(c["readonly"] for c in cols if not c.get("hidden"))  # 모든 열이 회색이다
    assert d["sheets"][0]["row_add"] is False and d["sheets"][0]["editable"] is False


def test_query_without_wbs_is_empty(admin, pjt):
    q = query(admin, pjt.pjt_seq)
    assert q["head"]["pjt_no"] == pjt.pjt_no and q["head"]["recv_at"] is None and q["sheets"]["wbs"]["rows"] == []
    assert admin.post(f"{P}/query", json={"cond": {}}).json()["head"] is None


def test_import_from_pms_overwrites_and_orders_rows(admin, db, pjt):  # 9 IF-PMS-04 [WBS가져오기]
    unit_no = None
    with db() as s:
        unit_no = s.get(PjUnit, pjt.unit_seqs[0]).unit_no
    tasks = sample_tasks()
    tasks[2]["erp_unit_no"] = unit_no  # 1.1.1은 1호기 작업
    tasks[3]["erp_unit_no"] = "없는호기"
    calls = serve(db, wbs_body(pjt.pjt_no, tasks))
    r = do_import(admin, pjt.pjt_seq)
    assert r.status_code == 200, r.text
    assert calls[0][0] == "GET" and calls[0][1] == f"/if/v1/pms/projects/{pjt.pjt_no}/wbs"
    res = r.json()["result"]
    assert (res["received"], res["added"], res["changed"], res["marked"], res["removed"]) == (6, 6, 0, 0, 0)
    assert res["baseline_no"] == "BL00" and any("없는호기" in w for w in res["warnings"])
    q = query(admin, pjt.pjt_seq)
    rows = q["sheets"]["wbs"]["rows"]
    assert [r["wbs_order"] for r in rows] == ["1", "1.1", "1.1.1", "1.1.2", "1.2", "1.10"]  # 점 표기 숫자 순서
    assert [r["wbs_name"] for r in rows][:3] == ["설계", "　모듈A", "　　기본설계"]
    assert rows[2]["unit_seq"] == pjt.unit_seqs[0] and rows[2]["unit_cd"] == unit_no
    assert rows[3]["unit_seq"] is None  # 맞는 호기가 없으면 비운다
    w = wbs_of(db, pjt.pjt_seq)
    assert w[k(4)].unit_no_recv == "없는호기" and w[k(2)].is_leaf is False and w[k(3)].is_leaf is True
    assert w[k(1)].baseline_no == "BL00" and w[k(1)].recv_at is not None
    h = q["head"]
    assert h["baseline_no"] == "BL00" and h["recv_at"] and "받은 건수 6" in h["import_result"] and "가져오기" in h["import_result"]
    with db() as s:  # 연동 기록
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04")).one()
        assert log.if_key == pjt.pjt_no and log.http_status == 200


def test_reimport_overwrites_same_key_and_removes_unreferenced(admin, db, pjt):  # 9 같은 키는 덮어쓴다, 참조 없는 작업은 지운다
    serve(db, wbs_body(pjt.pjt_no))
    assert do_import(admin, pjt.pjt_seq).status_code == 200
    tasks = sample_tasks()[:5]  # 1.10 빠짐
    tasks[2]["task_name"] = "기본설계(변경)"
    serve(db, wbs_body(pjt.pjt_no, tasks))
    res = do_import(admin, pjt.pjt_seq).json()["result"]
    assert (res["received"], res["added"], res["changed"], res["removed"], res["marked"]) == (5, 0, 1, 1, 0)
    w = wbs_of(db, pjt.pjt_seq)
    assert k(6) not in w and w[k(3)].wbs_name == "기본설계(변경)"
    assert len(w) == 5
    serve(db, wbs_body(pjt.pjt_no, tasks, baseline="BL01"))  # 기준 계획 번호가 바뀌면 모든 작업이 바뀐 것이다
    assert do_import(admin, pjt.pjt_seq).json()["result"]["changed"] == 5
    assert query(admin, pjt.pjt_seq)["head"]["baseline_no"] == "BL01"


def test_removed_task_referenced_by_document_is_only_marked_deleted(admin, db, pjt, pms_in):  # 9 참조가 있으면 삭제됨 표시만
    serve(db, wbs_body(pjt.pjt_no))
    do_import(admin, pjt.pjt_seq)
    make_period(db, (pjt.pjt_seq,), "2026-50W", __import__("datetime").date(2026, 12, 7))
    r = pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 50, 50)]))
    assert r.status_code == 200, r.text
    tasks = [t for t in sample_tasks() if t["task_key"] not in (k(3), k(6))]
    serve(db, wbs_body(pjt.pjt_no, tasks))
    res = do_import(admin, pjt.pjt_seq).json()["result"]
    assert res["marked"] == 1 and res["removed"] == 1  # 1.1.1은 진척보고가 가리켜 표시만, 1.10은 지움
    w = wbs_of(db, pjt.pjt_seq)
    assert w[k(3)].is_deleted is True and k(6) not in w
    rows = query(admin, pjt.pjt_seq)["sheets"]["wbs"]["rows"]
    assert [r["is_deleted"] for r in rows if r["wbs_order"] == "1.1.1"] == [True]
    tasks = sample_tasks()  # PMS가 다시 살리면 표시가 풀린다
    serve(db, wbs_body(pjt.pjt_no, tasks))
    do_import(admin, pjt.pjt_seq)
    assert wbs_of(db, pjt.pjt_seq)[k(3)].is_deleted is False


def test_push_notice_does_the_same_as_import(admin, db, pjt, pms_in):  # 9 PMS 기준 계획 저장 통지
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no))
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 6 and r.json()["added"] == 6 and r.json()["baseline_no"] == "BL00"
    assert len(query(admin, pjt.pjt_seq)["sheets"]["wbs"]["rows"]) == 6
    assert "통지" in query(admin, pjt.pjt_seq)["head"]["import_result"]
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, sample_tasks()[:2]))  # 새 묶음이 이전 것을 대신한다
    assert r.json()["removed"] == 4 and len(wbs_of(db, pjt.pjt_seq)) == 2


def test_push_notice_rules(admin, db, pjt, pms_in):  # 6 서명·중복·업무 거절
    assert pms_in(WBS_PATH, wbs_body("NOPE-001")).status_code == 404  # ERP에 없는 프로젝트
    bad = wbs_body(pjt.pjt_no, [wbs_task("", "1", "x")])
    assert pms_in(WBS_PATH, bad).status_code == 422
    dup = wbs_body(pjt.pjt_no, [wbs_task(k(1), "1", "a"), wbs_task(k(1), "2", "b")])
    assert pms_in(WBS_PATH, dup).status_code == 422
    assert pms_in(WBS_PATH, {"erp_pjt_no": pjt.pjt_no}).status_code == 422  # tasks 없음
    rid = "11111111-1111-1111-1111-111111111111"
    assert pms_in(WBS_PATH, wbs_body(pjt.pjt_no), rid).status_code == 200
    assert pms_in(WBS_PATH, wbs_body(pjt.pjt_no), rid).status_code == 409  # 같은 요청 ID
    assert pms_in(WBS_PATH, wbs_body(pjt.pjt_no), account="gw-to-erp").status_code in (401, 403)  # 이 계정은 부를 수 없다
    assert pms_in(WBS_PATH, wbs_body(pjt.pjt_no), key=b"x" * 32).status_code == 401  # 서명이 틀리면


def test_late_notice_of_older_baseline_is_skipped(admin, db, pjt, pms_in):  # 연동 계약 6절 "순서"
    """실연동 결함: PMS가 BL00·BL01 통지를 차례로 다시 보내자 BL01인 WBS가 BL00으로 되돌았다가 다시 BL01이 됐다(바뀐 건수 113).
    ERP가 가진 기준 계획보다 옛 기준선의 통지는 반영하지 않고 건너뛴 것으로 답한다. 같은 기준선은 덮어쓰고, [WBS가져오기]는 늘 받는다."""
    from erp.modules.pj import wbs_services as ws

    new_tasks = sample_tasks()
    new_tasks[2]["task_name"] = "기본설계(변경)"
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, new_tasks, baseline="BL01"))
    assert r.status_code == 200 and r.json()["added"] == 6
    before = query(admin, pjt.pjt_seq)["head"]["import_result"]
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, baseline="BL00"))  # 재시도로 늦게 온 옛 통지
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["processed"], j["skipped"], j["changed"]) == (0, 6, 0) and any("BL00" in w for w in j["warnings"])
    w = wbs_of(db, pjt.pjt_seq)
    assert w[k(3)].wbs_name == "기본설계(변경)" and {x.baseline_no for x in w.values()} == {"BL01"}
    assert query(admin, pjt.pjt_seq)["head"]["import_result"] == before  # 마지막 수신 결과도 그대로
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04").order_by(IfLog.log_seq.desc())).first()
        assert "BL00" in (log.warn_detail or "")  # 연동 기록에 경고로 남는다
    # 같은 기준선의 재전송은 덮어쓴다(바뀐 것이 없으면 바뀜 0)
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, new_tasks, baseline="BL01"))
    assert (r.json()["processed"], r.json()["changed"]) == (6, 0)
    # 새 기준선은 받는다
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, sample_tasks(), baseline="BL02"))
    assert r.json()["changed"] == 6 and wbs_of(db, pjt.pjt_seq)[k(3)].baseline_no == "BL02"
    # [WBS가져오기]는 PMS의 최신을 그대로 받는다(옛 번호여도 순서 검사를 하지 않는다)
    serve(db, wbs_body(pjt.pjt_no, baseline="BL01"))
    assert do_import(admin, pjt.pjt_seq).json()["result"]["changed"] == 6
    # 번호를 읽을 수 없으면 버리지 않는다
    assert ws.is_older_baseline("BL00", "BL01") and not ws.is_older_baseline("BL01", "BL01")
    assert not ws.is_older_baseline(None, "BL01") and not ws.is_older_baseline("초기", "BL01") and ws.baseline_order("BL10") == 10


def test_unit_and_dept_matched_by_code(admin, db, pjt, pms_in):  # 9 호기·담당 부서
    from erp.modules.da.models import DaDept

    with db() as s:
        dept = s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first()
        dept_cd, dept_seq = dept.dept_cd, dept.dept_seq
    t = wbs_task(k(1), "1", "설계", dept_cd=dept_cd)
    t2 = wbs_task(k(2), "2", "제작", dept_cd="ZZZZ9")
    r = pms_in(WBS_PATH, wbs_body(pjt.pjt_no, [t, t2]))
    assert r.status_code == 200 and any("ZZZZ9" in w for w in r.json()["warnings"])
    w = wbs_of(db, pjt.pjt_seq)
    assert w[k(1)].dept_seq == dept_seq and w[k(2)].dept_seq is None


def test_import_errors_from_pms(admin, db, pjt):  # 9 PMS가 못 주면 409로 사유를 보인다
    serve(db, {"code": "no_baseline", "message": "기준선이 없습니다"}, 404)
    r = do_import(admin, pjt.pjt_seq)
    assert r.status_code == 409 and "기준 계획" in r.json()["message"]
    serve(db, {"result": "error"}, 500)
    assert do_import(admin, pjt.pjt_seq).status_code == 409
    serve(db, wbs_body("OTHER-001"))
    r = do_import(admin, pjt.pjt_seq)
    assert r.status_code == 409 and "다른 프로젝트" in r.json()["message"]
    assert not wbs_of(db, pjt.pjt_seq)
    with db() as s:
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04", IfLog.if_key == pjt.pjt_no)))
        assert len(logs) == 3 and {x.http_status for x in logs} == {404, 500, 200}


def test_import_needs_pms_account(admin, db, pjt):  # 연동 계정이 없거나 인증키가 없으면
    r = do_import(admin, pjt.pjt_seq)
    assert r.status_code == 409 and "연동 계정" in r.json()["message"]


def test_import_rejects_unconfirmed_project_and_missing_project(admin, db):
    from .projectkit import create_project

    serve(db, wbs_body("x"))
    draft = create_project(admin, db, units=1)  # 확정 전
    r = do_import(admin, draft.pjt_seq)
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]
    assert admin.post(f"{P}/actions/import", json={"key": {}}).status_code == 422


def test_permissions_and_project_auth(admin, db, pjt, make_user, login_as):  # 8.1 인적자원/WBS 메뉴, 8.3 프로젝트 데이터 권한
    serve(db, wbs_body(pjt.pjt_no))
    make_user("wbs_cost", ["원가"])  # 원가: 읽기
    make_user("wbs_sales", ["영업/수출"])  # 영업: 이 메뉴 권한 없음
    make_user("wbs_pm", ["프로젝트"])  # PMO·PM: 읽고쓰기
    cost, sales, pm = login_as("wbs_cost"), login_as("wbs_sales"), login_as("wbs_pm")
    assert sales.get(f"{P}/def").status_code == 403
    d = cost.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"] and d["def"]["actions"] == []
    assert do_import(cost, pjt.pjt_seq).status_code == 403
    assert pm.get(f"{P}/def").json()["auth"]["can_rw"]
    r = pm.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}})
    assert r.status_code == 403  # 프로젝트권한 목록에 없는 사원
    with db() as s:
        from erp.modules.hr.models import HrEmp

        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ewbs_pm")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert pm.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).status_code == 200
    assert do_import(pm, pjt.pjt_seq).status_code == 200


def test_jump_to_progress_sends_project_cond(admin, pjt):  # 5.3 Jump
    r = admin.post(f"{P}/jump/to_progress", json={"rows": [{"pjt_seq": pjt.pjt_seq}]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWPJProgress", "cond": {"pjt_seq": pjt.pjt_seq}}


def test_screen_is_not_a_placeholder_in_menu(admin):  # 메뉴에서 준비 중이 아니다
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = {x.get("program_id"): x for m in menu["menu"] for x in walk(m)}
    for pid in ("FrmWPJWbs", "FrmWPJProgress", "FrmWPJBudget", "FrmWPJBudgetConfirm", "FrmWPJBudgetList"):
        assert nodes[pid]["implemented"] is True, pid


_ = PjProgressReportRow


# 검토 지적 10: 마감 통지가 그 차수의 최종 값이다. 그 뒤에 늦게 온 즉시 통지는 값을 덮지 않고 200으로 받되 경고를 돌려준다
def test_late_immediate_notice_does_not_overwrite_closed_report(admin, db, pjt, pms_in):
    from erp.modules.pj.models import PjProgressReport

    serve(db, wbs_body(pjt.pjt_no))
    do_import(admin, pjt.pjt_seq)
    make_period(db, (pjt.pjt_seq,), "2026-50W", __import__("datetime").date(2026, 12, 7))

    def rate_of(key):
        with db() as s:
            return {r.wbs_key: r.prog_rate for r in s.scalars(select(PjProgressReportRow))}[key]

    assert pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 50, 50)])).status_code == 200  # 즉시 통지
    r = pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 80, 60)], close=True))  # 마감 통지 = 최종 값
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalars(select(PjProgressReport).where(PjProgressReport.pjt_seq == pjt.pjt_seq)).one().is_closed is True
    assert rate_of(k(3)) == 80
    r = pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 10, 10)]))  # 늦게 온 즉시 통지
    assert r.status_code == 200, r.text
    assert any("마감" in w for w in r.json()["warnings"]), r.text
    assert rate_of(k(3)) == 80  # 덮이지 않았다
    r = pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 90, 60)], close=True))  # 마감 통지는 다시 와도 덮는다(재전송)
    assert r.status_code == 200 and rate_of(k(3)) == 90


# 검토 지적 12(IF-PMS-05 범위): 진척률·계획진척률은 0~100이다
def test_progress_rate_range(admin, db, pjt, pms_in):
    serve(db, wbs_body(pjt.pjt_no))
    do_import(admin, pjt.pjt_seq)
    make_period(db, (pjt.pjt_seq,), "2026-50W", __import__("datetime").date(2026, 12, 7))
    for bad in (-1, 100.5, 250):
        assert pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), bad, 50)])).status_code == 422, bad
    assert pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 50, 120)])).status_code == 422
    assert pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 50, 50)], pjt_rate=101)).status_code == 422
    assert pms_in(PROGRESS, progress_body(pjt.pjt_no, "2026-50W", [prow(k(3), 100, 100)])).status_code == 200
