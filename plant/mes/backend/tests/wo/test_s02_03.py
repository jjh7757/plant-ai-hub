"""02-03 작업지시관리 화면(02 5.3절, 7.6절 순서 바꾸기, 7.9·7.10절 표시, 8.2절 WO.SEQ)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdPlant
from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD
from mes.modules.qi import services as qi_s
from mes.modules.wo.models import WoDispatchLog, WoWorkorder

from .helpers import crew_of, make_assign, make_plan, make_wo, set_dispatched, worker_of

P = "/api/v1/mes/wo/02-03"


@pytest.fixture()
def board(db, monkeypatch):
    """WC150-A에 배분 셋(하나는 재작업·중단) + 진행 하나 + 공정완료 하나, WC151-A에 하나. 예정은 오늘 근처."""
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    t = clock.today()
    with db() as s:
        p1 = s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()
        plan = make_plan(s, "T-PLAN-BD", plant_seq=p1)
        ws = {}
        for no, crew, st, so, a, b in (("T0000000601", "WC150-A", "배분", 30, 1, 3), ("T0000000602", "WC150-A", "배분", 10, 2, 4),
                                       ("T0000000603", "WC150-A", "진행", 20, -5, -1), ("T0000000604", "WC150-A", "공정완료", 5, 0, 1),
                                       ("T0000000605", "WC151-A", "배분", 10, 1, 2)):
            ws[no] = set_dispatched(s, make_wo(s, plan, no, "P50"), crew, t + timedelta(days=a), t + timedelta(days=b),
                                    status=st, sort_no=so)
        rw = ws["T0000000601"]
        rw.work_kind, rw.is_stopped, rw.ncr_no, rw.step_no, rw.rework_step = code("6011", "재작업"), True, "NCR-T-9", None, 10
        a = make_assign(s, ws["T0000000602"], worker_of(s, "190027"), lead=True)
        make_assign(s, ws["T0000000602"], worker_of(s, "X250031"), status="자격만료", check="차단")
        return {"plant": p1, "crew": crew_of(s, "WC150-A").crew_seq, "crew2": crew_of(s, "WC151-A").crew_seq,
                "ws": {k: v.wo_seq for k, v in ws.items()}, "assign": a.assign_seq}


def _list(c, b, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": b["plant"], **cond}, "key": {"crew_seq": b["crew"]}, "from": "tree"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_tree_and_list(admin, board):  # 02 5.3 왼쪽 트리 건수, 목록 순서·표시·배정 인원, 공정완료는 끝
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": board["plant"]}}).json()
    tree = {x["crew_seq"]: x for x in r["sheets"]["tree"]["rows"]}
    me = tree[board["crew"]]
    assert me["cnt_disp"] >= 2 and me["cnt_prog"] >= 1 and me["cnt_late"] >= 1 and me["leader_nm"] == "박서준"
    rows = [x for x in _list(admin, board) if x["erp_wo_no"].startswith("T00000006")]
    assert [x["erp_wo_no"] for x in rows] == ["T0000000602", "T0000000603", "T0000000601", "T0000000604"]
    by = {x["erp_wo_no"]: x for x in rows}
    assert "중단■" in by["T0000000601"]["mark"] and "재작업R" in by["T0000000601"]["mark"] and by["T0000000601"]["step_text"] == "재작업 10"
    assert "종료+1" in by["T0000000603"]["mark"] and by["T0000000604"]["mark"].startswith("공정완료")
    assert by["T0000000602"]["assignee_text"] == "박서준 외 1명" and by["T0000000602"]["has_expired"] is True
    only = [x["erp_wo_no"] for x in _list(admin, board, only_rework=True)]
    assert only == ["T0000000601"]
    assert [x["erp_wo_no"] for x in _list(admin, board, only_late=True) if x["erp_wo_no"].startswith("T00000006")] == ["T0000000603"]


def test_bottom_tabs(admin, board):  # 02 5.3 아래 탭: 같은 생산계획, H 포인트, 상태 이력
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": board["plant"]}, "key": {"wo_seq": board["ws"]["T0000000602"]},
                                       "from": "list"})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    assert "list" not in sh and len(sh["sib"]["rows"]) == 5 and sh["hold"]["rows"][0]["message"] == "대기 없음"
    assert r.json()["head"]["crew_seq"] == board["crew"]


def test_save_order_and_log(admin, board, db):  # 02 5.3 규칙 ②: 고친 순서로 세워 10 간격, 순서변경 이력, 공정완료 제외
    out = admin.post(f"{P}/save", json={"head": {"crew_seq": board["crew"]}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000601"], "sort_no": 1}]}})
    assert out.status_code == 200, out.text
    rows = [x for x in _list(admin, board) if x["erp_wo_no"].startswith("T00000006")]
    assert [(x["erp_wo_no"], x["sort_no"]) for x in rows][:3] == [("T0000000601", 10), ("T0000000602", 20), ("T0000000603", 30)]
    assert rows[-1]["erp_wo_no"] == "T0000000604" and rows[-1]["sort_no"] == 5
    with db() as s:
        assert s.scalars(select(WoDispatchLog).where(WoDispatchLog.wo_seq == board["ws"]["T0000000601"])).first().sort_after == 10
    bad = admin.post(f"{P}/save", json={"head": {"crew_seq": board["crew"]}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000604"], "sort_no": 1}]}})
    assert bad.status_code == 422
    mixed = admin.post(f"{P}/save", json={"head": {}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000601"], "sort_no": 1},
        {"_state": "U", "wo_seq": board["ws"]["T0000000605"], "sort_no": 1}]}})
    assert mixed.status_code == 422 and "한 작업반" in mixed.json()["message"]


def test_foreman_only_own_crew_and_renumber(board, login_as):  # 02 5.3 규칙 ③, 8.2 WO.SEQ
    fm = login_as("190027", DEMO_PASSWORD)  # WC150-A 반장
    ok = fm.post(f"{P}/save", json={"head": {}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000603"], "sort_no": 1}]}})
    assert ok.status_code == 200, ok.text
    no = fm.post(f"{P}/save", json={"head": {}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000605"], "sort_no": 1}]}})
    assert no.status_code == 403
    rn = fm.post(f"{P}/actions/renumber", json={"key": {"crew_seq": board["crew"]}})
    assert rn.status_code == 200 and "다시 매겼습니다" in rn.json()["message"]
    assert fm.post(f"{P}/actions/renumber", json={"key": {"crew_seq": board["crew2"]}}).status_code == 403
    viewer_rows = login_as("170031", DEMO_PASSWORD).post(f"{P}/query", json={"cond": {"plant_seq": board["plant"]}})
    assert viewer_rows.status_code == 200


def test_jumps(admin, board):  # 02 5.3 Jump: 작업지시배분, 작업지시이력조회, 출력
    r = admin.post(f"{P}/jump/to_dispatch", json={"rows": [{"wo_seq": board["ws"]["T0000000602"], "plant_seq": board["plant"]}]})
    assert r.json()["program_id"] == "02-02" and r.json()["cond"]["status"] == "배분"
    h = admin.post(f"{P}/jump/to_history", json={"rows": [{"wo_seq": board["ws"]["T0000000602"], "plant_seq": board["plant"],
                                                           "erp_wo_no": "T0000000602"}]}).json()
    assert h["program_id"] == "02-06" and h["cond"]["erp_wo_no"] == "T0000000602"
    p = admin.post(f"{P}/jump/to_print", json={"rows": [{"crew_seq": board["crew"], "plant_seq": board["plant"]}]}).json()
    assert p["program_id"] == "02-08" and p["cond"]["crew_cds"] == "WC150-A" and p["cond"]["with_done"] is True
    assert date.today()


def test_grade_ceiling_blocks_order_save(board, db, make_user, login_as):  # 02 8.3: 열람 상한보다 높은 등급의 행은 순서도 못 바꾼다
    from ..md.helpers import grant_plants

    with db() as s:
        s.get(WoWorkorder, board["ws"]["T0000000602"]).sec_grade = code("1511", "통제기술", session=s)
    u = make_user("tg03", ["PRODCTL"])
    grant_plants(db, u.worker_seq, rw=[board["plant"]])
    c = login_as("tg03")
    r = c.post(f"{P}/save", json={"head": {}, "sheets": {"list": [
        {"_state": "U", "wo_seq": board["ws"]["T0000000602"], "sort_no": 1}]}})
    assert r.status_code == 422 and "등급" in r.json()["message"], r.text


def test_excel_exports_work_list(admin, board):  # 02 5.3 [엑셀]: 작업반 요약이 아니라 모든 작업반의 작업 목록
    import io

    from openpyxl import load_workbook

    r = admin.get(f"{P}/excel", params={"plant_seq": board["plant"]})
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[0] != "작업반" and len(wb.sheetnames) == 1
    ws = wb[wb.sheetnames[0]]
    head = [c.value for c in ws[1]]
    assert head[:3] == ["작업반", "작업 순서", "작업지시번호"] and "배정 인원" in head
    nos = {row[head.index("작업지시번호")].value: row[0].value for row in ws.iter_rows(min_row=2)}
    assert {"T0000000601", "T0000000602", "T0000000603", "T0000000604", "T0000000605"} <= set(nos)
    assert nos["T0000000601"].startswith("WC150-A") and nos["T0000000605"].startswith("WC151-A")
