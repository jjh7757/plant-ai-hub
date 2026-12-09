"""프로젝트WBS진척보고등록 (ERP 02 5.3절 S26, 6.4절, 7.5절, 9절 IF-PMS-05)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfLog
from erp.modules.pj import wbs_services as ws
from erp.modules.pj.models import PjAuth, PjProgressReport, PjProgressReportRow, PjWbs

from .pmskit import PROGRESS_PATH, WBS_PATH, k, make_period, pms_in, progress_body, prow, sample_tasks, wbs_body  # noqa: F401
from .projectkit import make_confirmed_project

P = "/api/v1/pj/FrmWPJProgress"
PERIOD = "2026-51W"  # 2026-12-14 ~ 12-20


@pytest.fixture()
def pjt(admin, db, pms_in):
    info = make_confirmed_project(admin, db, units=1)
    assert pms_in(WBS_PATH, wbs_body(info.pjt_no)).status_code == 200
    info.period_seq = make_period(db, (info.pjt_seq,), PERIOD, date(2026, 12, 14))
    return info


def send(pms_in, pjt, rows, **kw):
    return pms_in(PROGRESS_PATH, progress_body(pjt.pjt_no, kw.pop("period", PERIOD), rows, **kw))


def query(c, pjt_seq, **cond):
    r = c.post(f"{P}/query", json={"cond": {"pjt_seq": pjt_seq, **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def by_order(q):
    return {r["wbs_order"]: r for r in q["sheets"]["rows"]["rows"]}


def report_of(db, pjt_seq):
    with db() as s:
        r = s.scalars(select(PjProgressReport).where(PjProgressReport.pjt_seq == pjt_seq)).one()
        s.expunge(r)
        return r


def test_definition_matches_design(admin):  # 5.3 S26 머리·탭·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and d["attach"] is True
    assert [f["label"] for f in d["cond"]] == ["사업단위", "프로젝트명", "보고차수"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "프로젝트명", "프로젝트번호", "계획기간", "책임자", "보고자", "보고차수", "보고일", "보고기간", "계획진척률", "진척률", "달성률",
        "현재 STAGE", "수신일시", "수신상태", "WBS", "상황요약", "최종작업일시"]
    assert [t["label"] for t in d["tabs"]] == ["WBS실적갱신", "상황요약"]
    rows = next(s for s in d["sheets"] if s["id"] == "rows")
    assert [c["label"] for c in rows["columns"] if not c.get("hidden")] == [
        "작업순서", "WBS", "완료여부", "계획진척률", "진척률", "달성률", "작업시작일", "작업종료일", "비고", "계획시작일", "계획종료일", "실적가중치"]
    assert all(c["readonly"] for c in rows["columns"] if not c.get("hidden"))  # 모든 값은 회색이다
    assert next(s for s in d["sheets"] if s["id"] == "tree")["select_query"] is True
    head = {f["name"]: f for f in d["head"]["fields"]}
    assert all(head[n]["readonly"] for n in ("prog_rate", "plan_rate", "achv_rate", "report_date", "reporter_emp_seq"))  # 진척은 입력하지 않는다
    assert not head["summary_text"]["readonly"]


def test_receive_stores_header_rows_and_derives_values(admin, db, pjt, pms_in):  # 9 IF-PMS-05, 7.5 값 계산
    with db() as s:
        emp = s.scalars(select(HrEmp).order_by(HrEmp.emp_no)).first().emp_no
    r = send(pms_in, pjt, [prow(k(3), 100, 100, frm="2026-12-01", to="2026-12-10"), prow(k(4), 20, None, frm="2026-12-11"),
                           prow(k(2), 40, 50)], pjt_rate=26.5, reporter=emp)
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 3
    rep = report_of(db, pjt.pjt_seq)
    assert rep.period_seq == pjt.period_seq and rep.report_date == date(2026, 12, 20) and rep.current_stage == "설계"
    assert rep.reporter_emp_seq is not None and rep.recv_at is not None
    assert rep.prog_rate == Decimal("26.50")  # 진척률은 PMS가 보낸 값
    assert rep.plan_rate == Decimal("33.33")  # 최하위 작업 계획진척률의 실적가중치 가중평균: (100×10 + 33.33×30 + 0×20) ÷ 60
    assert rep.achv_rate == Decimal("79.51")  # 진척률 ÷ 계획진척률 × 100
    with db() as s:
        rows = {x.wbs_key: x for x in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == rep.report_seq))}
    assert rows[k(3)].is_done and rows[k(3)].achv_rate == Decimal("100.00") and rows[k(3)].act_to == date(2026, 12, 10)
    assert rows[k(4)].plan_rate == Decimal("33.33")  # 비었으면 (보고일 − 계획시작일 + 1) ÷ 일정소요일수 × 100
    assert rows[k(4)].achv_rate == Decimal("60.01") and not rows[k(4)].is_done  # 20 ÷ 33.33 × 100 (계획 반올림값 기준)
    assert rows[k(4)].act_from == date(2026, 12, 11) and rows[k(4)].act_to is None


def test_project_progress_computed_when_not_sent(admin, db, pjt, pms_in):  # 7.5 프로젝트 진척률: 최하위 작업 진척률의 가중평균
    send(pms_in, pjt, [prow(k(3), 100, 100), prow(k(4), 20, 33.33)])
    rep = report_of(db, pjt.pjt_seq)
    assert rep.prog_rate == Decimal("26.67")  # (100×10 + 20×30) ÷ 60. 값이 없는 작업(1.2, 1.10)은 0으로 센다


def test_display_summary_rows_weighted_average(admin, db, pjt, pms_in):  # 7.5 상위 작업 값은 하위 작업 값의 실적가중치 가중평균
    send(pms_in, pjt, [prow(k(3), 100, 100), prow(k(4), 20, None)], pjt_rate=26.5)
    q = query(admin, pjt.pjt_seq)
    rows = by_order(q)
    assert list(rows) == ["1", "1.1", "1.1.1", "1.1.2", "1.2", "1.10"]
    assert rows["1.1"]["is_summary"] is True and rows["1.1.1"]["is_summary"] is False
    assert [Decimal(rows["1.1"][c]) for c in ("plan_rate", "prog_rate", "achv_rate")] == [50, 40, 80]  # (100×10+33.33×30)÷40
    assert [Decimal(rows["1"][c]) for c in ("plan_rate", "prog_rate", "achv_rate")] == [Decimal("33.33"), Decimal("26.67"), Decimal("80.02")]
    assert rows["1.1.1"]["is_done"] is True and rows["1.1.2"]["is_done"] is False
    assert Decimal(rows["1.2"]["plan_rate"]) == 0 and rows["1.2"]["prog_rate"] is None and rows["1.2"]["achv_rate"] is None  # 계획 0이면 달성률 비움
    h = q["head"]
    assert [Decimal(h[c]) for c in ("plan_rate", "prog_rate", "achv_rate")] == [Decimal("33.33"), Decimal("26.5"), Decimal("79.51")]
    assert h["recv_state"] == "수신" and h["report_period"] == "2026-12-14 ~ 2026-12-20" and h["period_seq"] == pjt.period_seq
    assert h["pjt_nm"] and h["period_nm"] == PERIOD and h["current_stage"] == "설계"
    assert rows["1.1"]["wbs_name"].startswith("　") and rows["1.1.1"]["wbs_name"].startswith("　　")


def test_example_from_design_7_5():  # 7.5 견본: 보고일 1/28, 착수 1/1~1/31 → 계획 90.32, 진척 100 → 달성 110.72
    w = PjWbs(pjt_seq=1, wbs_key=k(1), plan_from=date(2027, 1, 1), plan_to=date(2027, 1, 31), plan_days=31)
    plan = ws.computed_plan_rate(w, date(2027, 1, 28))
    assert plan == Decimal("90.32") and ws.achievement(Decimal(100), plan) == Decimal("110.72")
    assert ws.computed_plan_rate(w, date(2026, 12, 1)) == Decimal("0.00")  # 0~100으로 자른다
    assert ws.computed_plan_rate(w, date(2027, 3, 1)) == Decimal("100.00")
    assert ws.achievement(Decimal(10), Decimal(0)) is None


def test_zero_weights_use_simple_average_and_deleted_tasks_are_left_out():  # 7.5 가중치가 모두 0이면 단순 평균, 삭제됨은 뺀다
    def w(i, order, parent=None, weight=0, deleted=False):
        return PjWbs(pjt_seq=1, wbs_key=k(i), parent_key=parent, wbs_order=order, weight=Decimal(weight), is_deleted=deleted, wbs_seq=i)

    wbs = [w(1, "1"), w(2, "1.1", k(1)), w(3, "1.2", k(1)), w(4, "1.3", k(1), deleted=True)]
    rows = {k(2): PjProgressReportRow(report_seq=1, serl=1, wbs_key=k(2), plan_rate=Decimal(50), prog_rate=Decimal(40)),
            k(3): PjProgressReportRow(report_seq=1, serl=2, wbs_key=k(3), plan_rate=Decimal(70), prog_rate=Decimal(100)),
            k(4): PjProgressReportRow(report_seq=1, serl=3, wbs_key=k(4), plan_rate=Decimal(10), prog_rate=Decimal(10))}
    d = ws.compute_display(wbs, rows, None)
    assert k(4) not in d
    assert d[k(1)]["plan"] == Decimal("60.00") and d[k(1)]["prog"] == Decimal("70.00") and d[k(1)]["achv"] == Decimal("116.67")
    assert d[k(3)]["done"] is True  # 진척률 100이면 완료


def test_resend_overwrites_same_task_and_keeps_others(admin, db, pjt, pms_in):  # 9 같은 차수의 같은 작업은 덮어쓴다(마감 통지가 최종 값)
    send(pms_in, pjt, [prow(k(3), 50, 100), prow(k(4), 10, 33.33)])
    r = send(pms_in, pjt, [prow(k(3), 100, 100, done=False)], close=True, report_date="2026-12-20")
    assert r.status_code == 200
    with db() as s:
        rep = s.scalars(select(PjProgressReport)).one()
        rows = {x.wbs_key: x for x in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == rep.report_seq))}
    assert len(rows) == 2 and rows[k(3)].prog_rate == Decimal("100.00") and rows[k(3)].is_done  # 진척률 100이면 완료여부를 켠다
    assert rows[k(4)].prog_rate == Decimal("10.00")


def test_unknown_report_period_is_rejected_until_created(admin, db, pjt, pms_in):  # 9 ERP에 없는 보고차수면 실패로 응답한다
    r = send(pms_in, pjt, [prow(k(3), 10, 10)], period="2099-01W")
    assert r.status_code == 422 and r.json()["code"] == "no_report_period" and "2099-01W" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(PjProgressReport)).first() is None
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-05")).one()
        assert log.http_status == 422 and log.if_key == f"{pjt.pjt_no}|2099-01W"
    make_period(db, (pjt.pjt_seq,), "2099-01W", date(2099, 1, 5))  # 담당자가 S08로 만든 뒤 PMS가 다시 보낸다
    assert send(pms_in, pjt, [prow(k(3), 10, 10)], period="2099-01W", report_date="2099-01-06").status_code == 200


def test_receive_rules(admin, db, pjt, pms_in):  # 6 업무 거절과 경고
    assert pms_in(PROGRESS_PATH, progress_body("NOPE-1", PERIOD, [])).status_code == 404
    assert send(pms_in, pjt, [{"rate": 1}]).status_code == 422  # 작업 키 없음
    assert send(pms_in, pjt, [prow(k(3), 1, 1), prow(k(3), 2, 2)]).status_code == 422  # 같은 작업 키 두 번
    assert send(pms_in, pjt, [prow(k(3), "abc", 1)]).status_code == 422
    assert pms_in(PROGRESS_PATH, {"erp_pjt_no": pjt.pjt_no, "rows": []}).status_code == 422  # 보고차수 없음
    r = send(pms_in, pjt, [prow("ffffffff-ffff-ffff-ffff-ffffffffffff", 5, 5)], reporter="없는사번")
    assert r.status_code == 200
    w = " ".join(r.json()["warnings"])
    assert "WBS에 없습니다" in w and "없는사번" in w
    assert report_of(db, pjt.pjt_seq).reporter_emp_seq is None
    rid = "22222222-2222-2222-2222-222222222222"
    assert pms_in(PROGRESS_PATH, progress_body(pjt.pjt_no, PERIOD, []), rid).status_code == 200
    assert pms_in(PROGRESS_PATH, progress_body(pjt.pjt_no, PERIOD, []), rid).status_code == 409


def test_query_defaults_to_latest_received_period_and_shows_not_received(admin, db, pjt, pms_in):  # 5.3 수신 전 표시
    q = query(admin, pjt.pjt_seq)
    assert q["head"]["recv_state"] == "수신 전" and q["head"]["report_seq"] is None and q["head"]["prog_rate"] is None
    assert len(q["sheets"]["rows"]["rows"]) == 6  # WBS는 보인다
    send(pms_in, pjt, [prow(k(3), 100, 100)])
    second = make_period(db, (pjt.pjt_seq,), "2026-52W", date(2026, 12, 21))
    send(pms_in, pjt, [prow(k(3), 100, 100), prow(k(4), 90, 90)], period="2026-52W", report_date="2026-12-27")
    assert query(admin, pjt.pjt_seq)["head"]["period_seq"] == second  # 비우면 가장 최근에 받은 차수
    q1 = query(admin, pjt.pjt_seq, period_seq=pjt.period_seq)
    assert q1["head"]["period_seq"] == pjt.period_seq and by_order(q1)["1.1.2"]["prog_rate"] is None
    third = make_period(db, (pjt.pjt_seq,), "2026-53W", date(2026, 12, 28))
    q3 = query(admin, pjt.pjt_seq, period_seq=third)
    assert q3["head"]["recv_state"] == "수신 전" and q3["head"]["report_period"] == "2026-12-28 ~ 2027-01-03"


def test_select_tree_node_returns_only_subtree_rows(admin, pjt, pms_in):  # 5.3 왼쪽 WBS 트리에서 노드를 고르면
    send(pms_in, pjt, [prow(k(3), 100, 100)])
    q = query(admin, pjt.pjt_seq)
    assert [r["wbs_order"] for r in q["sheets"]["tree"]["rows"]] == ["1", "1.1", "1.1.1", "1.1.2", "1.2", "1.10"]
    r = admin.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}, "key": {"wbs_key": k(2)}, "from": "tree"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert "tree" not in out["sheets"]  # 왼쪽 목록은 그대로 둔다
    assert [x["wbs_order"] for x in out["sheets"]["rows"]["rows"]] == ["1.1", "1.1.1", "1.1.2"]
    assert out["head"]["sel_wbs_name"] == "모듈A" and out["head"]["pjt_seq"] == pjt.pjt_seq


def test_deleted_task_not_shown(admin, db, pjt, pms_in):  # 7.5 삭제됨 작업은 계산에서 뺀다
    send(pms_in, pjt, [prow(k(3), 100, 100)])
    with db() as s:
        s.scalars(select(PjWbs).where(PjWbs.wbs_key == k(5))).one().is_deleted = True
    rows = by_order(query(admin, pjt.pjt_seq))
    assert "1.2" not in rows


def test_save_summary_only(admin, db, pjt, pms_in):  # 5.3 저장은 상황요약·첨부만
    send(pms_in, pjt, [prow(k(3), 100, 100)], pjt_rate=10)
    h = query(admin, pjt.pjt_seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "_state": "U", "summary_text": "  배관 설계 지연  ", "prog_rate": "99.00",
                                              "plan_rate": "1.00", "report_date": "2027-01-01"}, "sheets": {}})
    assert r.status_code == 200, r.text
    rep = report_of(db, pjt.pjt_seq)
    assert rep.summary_text == "배관 설계 지연" and rep.prog_rate == Decimal("10.00") and rep.report_date == date(2026, 12, 20)  # 진척 값은 못 고친다
    assert query(admin, pjt.pjt_seq)["head"]["summary_text"] == "배관 설계 지연"
    stale = {**h, "_state": "U", "summary_text": "예전 값", "updated_at": "2020-01-01T00:00:00"}
    assert admin.post(f"{P}/save", json={"head": stale, "sheets": {}}).status_code == 409  # 다른 사람이 먼저 고쳤다
    send(pms_in, pjt, [prow(k(3), 100, 100)])  # 연동이 다시 와도 상황요약은 그대로
    assert report_of(db, pjt.pjt_seq).summary_text == "배관 설계 지연"


def test_save_before_received_is_rejected(admin, db, pjt):  # 5.3 수신 전
    h = query(admin, pjt.pjt_seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "_state": "U", "summary_text": "x"}, "sheets": {}})
    assert r.status_code == 409 and "수신 전" in r.json()["message"]


def test_permissions_and_project_auth(admin, db, pjt, pms_in, make_user, login_as):  # 8.1 읽기만 하는 그룹, 8.3 프로젝트 데이터 권한
    send(pms_in, pjt, [prow(k(3), 100, 100)])
    h = query(admin, pjt.pjt_seq)["head"]
    make_user("pg_cost", ["원가"])
    make_user("pg_pm", ["프로젝트"])
    cost, pm = login_as("pg_cost"), login_as("pg_pm")
    assert not cost.get(f"{P}/def").json()["auth"]["can_rw"]
    assert cost.post(f"{P}/save", json={"head": {**h, "_state": "U", "summary_text": "x"}, "sheets": {}}).status_code == 403
    assert pm.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).status_code == 403  # 프로젝트권한이 없다
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Epg_pm")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert pm.post(f"{P}/save", json={"head": {**h, "_state": "U", "summary_text": "PM 작성"}, "sheets": {}}).status_code == 200
    assert report_of(db, pjt.pjt_seq).summary_text == "PM 작성"


def test_key_query_from_project_jump(admin, pjt):  # 프로젝트 화면의 Jump는 {"cond": {"pjt_seq"}}로 온다
    q = admin.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).json()
    assert q["head"]["pjt_no"] == pjt.pjt_no and q["head"]["plan_period"]
    assert admin.post(f"{P}/query", json={"cond": {}}).json()["head"] is None


_ = datetime
