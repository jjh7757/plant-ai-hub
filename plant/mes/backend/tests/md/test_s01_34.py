"""01-34 기준정보수신현황 (01 5.34절)과 예약 작업 `SY.MD.CHECK`(4.2절)."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.sy.job_services import run_task_now
from mes.modules.sy.models import SyJobRun

from .recv_util import TS, TS2, plant_row, send, worker_row

P = "/api/v1/mes/md/01-34"
KOR = ["사업단위", "부서", "사원", "거래처", "품목", "창고", "코드", "공정", "공정흐름유형", "품목별공정흐름유형", "워크센터",
       "제품별공정별워크센터", "BOM", "검사항목", "공정별검사항목", "불량유형", "불량원인"]


def _rows(c, key=None):
    body = {"cond": {}}
    if key:
        body.update(key=key, **{"from": "bundle"})
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _by(sheets) -> dict:
    return {r["bundle"]: r for r in sheets["bundle"]["rows"]}


def test_def(admin):  # 5.34: 열(항목명 글자 그대로), 읽기 전용, Jump 둘
    d = admin.get(f"{P}/def").json()["def"]
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("bundle") == ["기준정보묶음", "사용 건수", "전체 건수", "마지막 수신 일시", "마지막 매일 송신 수신 일시", "오늘 받은 행",
                             "오늘 건너뛴 행", "보류 중 행", "최근 7일 경고", "상태"]
    assert vis("held") == ["연동키", "보류사유", "기다리는 부모", "보류 행 수", "받은 일시"]
    assert [j["label"] for j in d["jumps"]] == ["연동대기열조회", "연동내역조회"]
    assert [c["label"] for c in d["cond"]] == ["기준일"]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_one_row_per_bundle_and_counts(admin):  # 5.34: 묶음마다 한 행, 건수(사용·전체)
    rows = _by(_rows(admin))
    assert list(rows) == KOR
    assert rows["사업단위"]["total_count"] >= 3 and rows["사업단위"]["use_count"] >= 3
    assert rows["BOM"]["total_count"] == 0 and rows["BOM"]["status"] == "정상"  # 한 번도 행이 없는 묶음은 지연이 아니다


def test_today_counts_held_and_warnings(admin, erp_call, db):  # 5.34: 오늘 받은·건너뛴 행, 보류 중 행, 최근 7일 경고, 상태
    send(erp_call, "biz-units", plant_row("TP7", ts=TS2))
    send(erp_call, "biz-units", plant_row("TP7", ts=TS))  # 건너뜀
    send(erp_call, "employees", worker_row("TW200", plant="TP8"))  # 보류
    rows = _by(_rows(admin))
    pl = rows["사업단위"]
    assert pl["today_processed"] == 1 and pl["today_skipped"] == 1 and pl["warn_7d"] == 1
    assert pl["last_recv_at"] is not None and pl["status"] == "정상"
    assert rows["사원"]["held_rows"] == 1 and rows["사원"]["status"] == "보류 있음"
    low = _rows(admin, {"bundle_name": "employees"})
    assert set(low) == {"held", "warn"}
    h = low["held"]["rows"]
    assert len(h) == 1 and h[0]["wait_parent"] == "사업단위 TP8" and h[0]["hold_reason"] == "기준정보 대기 사업단위 TP8"
    assert h[0]["if_key"].startswith("사원 TW200")
    w = _rows(admin, {"bundle_name": "biz-units"})["warn"]["rows"]
    assert any("새 공장" in x["warn"] for x in w)


def test_status_late_after_26_hours(admin, erp_call, db):  # 5.34 규칙: 마지막 수신이 if.md_missing_hours(26시간)를 넘으면 지연
    from mes.modules.md.recv_status import bundle_stats

    send(erp_call, "processes", {"proc_cd": "TPRX", "proc_name": "공정", "proc_abbr": "", "is_proc_insp": False,
                                 "is_last_default": False, "sort_no": 1, "remark": None, "use_yn": True, "changed_at": TS})
    assert _by(_rows(admin))["공정"]["status"] == "정상"

    def status(hours):
        with db() as s:
            return {r["bundle"]: r for r in bundle_stats(s, now=clock.now() + timedelta(hours=hours))}["공정"]["status"]

    assert status(25) == "정상" and status(27) == "지연"


def test_last_daily_receipt(admin, erp_call):  # 5.34: 마지막 매일 송신 수신 일시
    send(erp_call, "depts", {"dept_cd": "TD20", "dept_name": "부서", "up_dept_cd": None, "biz_unit_cd": "P1",
                             "use_yn": True, "changed_at": TS}, kind="즉시")
    assert _by(_rows(admin))["부서"]["last_daily_at"] is None
    send(erp_call, "depts", {"dept_cd": "TD20", "dept_name": "부서2", "up_dept_cd": None, "biz_unit_cd": "P1",
                             "use_yn": True, "changed_at": TS2}, kind="매일")
    assert _by(_rows(admin))["부서"]["last_daily_at"] is not None


def test_jumps(admin):  # 5.34 Jump [연동대기열조회], [연동내역조회]
    r = admin.post(f"{P}/jump/to_outbox", json={"rows": [{"bundle_name": "items"}]})
    assert r.status_code == 200 and r.json()["program_id"] == "01-32" and r.json()["cond"]["if_no"] == "IF-MES-01"
    assert r.json()["cond"]["if_key"] == "품목 "
    r = admin.post(f"{P}/jump/to_log", json={"rows": [{"bundle_name": "items"}]})
    assert r.json()["program_id"] == "01-33" and r.json()["cond"]["if_no"] == "IF-MES-01"
    assert admin.post(f"{P}/jump/to_log", json={"rows": []}).status_code == 422


def test_md_check_job_notifies_missing(make_user, db):  # 4.2·4.8 SY.MD.CHECK: 26시간 넘은 묶음이 있으면 IF-MD-MISSING
    u = make_user("tmcheck", ["PRODCTL"])
    run_seq = run_task_now("SY.MD.CHECK")  # 시연 seed 수신본은 받은 기록이 없어 모두 지연
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.processed_count >= 1 and run.warn_count >= 1
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-MD-MISSING")).one()
        items = s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == u.user_seq)).all()
        assert len(items) == 1 and "공정" in items[0].message and "BOM" not in items[0].message
    assert run_task_now("SY.MD.CHECK") and True  # 같은 날 다시 돌려도 알림은 한 번(dedup)
    with db() as s:
        assert len(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq,
                                                  NtItem.recipient_user_seq == u.user_seq)).all()) == 1
