"""IF-PMS-08 품질 수신 (05 7.1·7.3·7.8·7.9절, 9.3절): 서명한 요청으로 검사·부적합 저장, 순번, 보류, 코드·등급 변환, 이슈, 알림."""

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.gr.models import GrGate, IsIssue
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfInsp, MfNcr, MfNcrLog
from pms.modules.sy.models import IfLog, NtItem

from .mfkit import insp_row, items, ncr_row, post

NO = "NCR-2027-9931"


def ncr(s, no=NO, pjt=None):
    q = select(MfNcr).where(MfNcr.ncr_no == no)
    if pjt:
        q = q.where(MfNcr.pjt_seq == pjt)
    return s.scalars(q).one()


def logs(s, ncr_seq):
    return [(code_name(g.status_cd) if g.status_cd else None, code_name(g.disp_kind_cd) if g.disp_kind_cd else None, g.issue_action)
            for g in s.scalars(select(MfNcrLog).where(MfNcrLog.ncr_seq == ncr_seq).order_by(MfNcrLog.ncr_log_seq))]


def test_7_9_demo_ncr_2027_0031(client, key, db, mfw):
    """# 05 7.9 시연 견본: 2호기 고압 모듈 원주 용접부 RT 불합격 → NCR 발행, 작업 4.5.3 자동 연결, 이슈 `[품질 문제]` H·GR4 블로커, MF-01(merge_key), 상태 이력."""
    w = mfw
    r = post(client, key, "MFW-1", [insp_row(task_key=w["keys"][3], ncr_no=NO), ncr_row(task_key=w["keys"][3])])
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 2 and r.json()["errors"] == []
    with db() as s:
        i = s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one()
        assert i.judge_cd == code("5002", "불합격") and i.task_key == w["keys"][3] and i.unit_seq == w["u2"] and i.ncr_no == NO and i.if_request_id
        n = ncr(s)
        assert (n.link_src, n.task_key, n.unit_seq, n.module_seq) == ("A", w["keys"][3], w["u2"], w["module_seq"])
        assert n.status_cd == code("5004", "발행") and n.is_open and n.disp_kind_cd is None and n.issue_date.isoformat() == "2027-01-11"
        assert n.sec_grade == code("1008", "사내") and n.data_origin == code("1009", "자사") and n.if_seq_no == 1
        iss = s.get(IsIssue, n.issue_seq)
        assert iss.type_cd == code("4012", "품질 문제") and iss.severity_cd == code("4013", "긴급")           # 늘 긴급(H)
        assert iss.src_cd == code("4014", "NCR") and iss.src_key == str(n.ncr_seq) and iss.is_src_open
        assert iss.title == f"NCR {NO} 비파괴검사(RT) 처리 검토 — [2호기] 고압 모듈 용접"
        assert iss.want_date.isoformat() == "2027-01-25"                                                         # 발행일 + 14일
        assert iss.is_gr_blocker and n.gr_blocker
        gate = s.get(GrGate, iss.blocker_gate_seq)
        assert gate.gate_code == "GR4"                                                                           # 작업이 속한 STAGE `제작`의 게이트
        assert iss.sec_grade == n.sec_grade and iss.task_seq == w["tseq"][3] and iss.unit_seq == w["u2"]
        # MF-01: PM에게, merge_key NCR:번호
        mf01 = items(s, "MF-01", w["pjt"])
        assert [(x.recipient_seq, x.merge_key) for x in mf01] == [(w["pm"], f"NCR:{NO}")]
        assert "MF-06" not in {x for x in ()} and items(s, "MF-06", w["pjt"]) == []                             # 연결된 NCR이라 미연결 알림 없음
        assert logs(s, n.ncr_seq) == [("발행", None, "CREATE")]
        # 04의 이슈 알림도 같은 merge_key라 PM이 받은 알림은 한 건으로 센다
        keys = {x.merge_key for x in s.scalars(select(NtItem).where(NtItem.recipient_seq == w["pm"], NtItem.pjt_seq == w["pjt"])) if x.merge_key}
        assert keys == {f"NCR:{NO}"}


def test_7_3_status_change_log_and_issue_update(client, key, db, mfw):
    """# 05 7.3 3·표 2행: 상태·처리유형이 바뀐 수신마다 이력 한 줄, 처리유형이 바뀌면 `issue_update`로 제목을 고친다. 같은 값을 다시 받으면 이력이 늘지 않는다."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3])])
    r = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수", notice=2, rework_wo_no="RW-001")])
    assert r.json()["processed"] == 1
    again = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수", notice=3)])
    assert again.json()["processed"] == 1
    with db() as s:
        n = ncr(s)
        assert n.status_cd == code("5004", "처리중") and n.disp_kind_cd == code("5003", "보수") and n.rework_wo_no == "RW-001" and n.if_seq_no == 3
        assert logs(s, n.ncr_seq) == [("발행", None, "CREATE"), ("처리중", "보수", "UPDATE")]
        assert s.get(IsIssue, n.issue_seq).title == f"NCR {NO} 비파괴검사(RT) 보수 — [2호기] 고압 모듈 용접"
        assert len(items(s, "MF-01", w["pjt"])) == 1                                                             # 처음 받을 때만


def test_6_old_notice_is_ignored(client, key, db, mfw):
    """# 연동 계약 6·05 7.1: 이미 처리한 통지 순번보다 작은 것은 무시한다(skipped). 같은 순번은 덮어쓴다."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수", notice=5)])
    r = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="발행", disp="재작업", notice=4, content="옛 값")])
    assert r.json()["processed"] == 0 and r.json()["skipped"] == 1
    r = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수", notice=5, content="같은 순번 덮어씀")])
    assert r.json()["processed"] == 1
    with db() as s:
        n = ncr(s)
        assert n.status_cd == code("5004", "처리중") and n.disp_kind_cd == code("5003", "보수") and n.content == "같은 순번 덮어씀" and n.if_seq_no == 5


def test_7_3_close_and_reopen(client, key, db, mfw):
    """# 05 4.3·7.3 표: 종결이면 `issue_close`, 종결일은 오지 않으면 처음 받은 날. 종결에서 다시 열리면 새 이슈 없이 `issue_reopen`. 미결 수에서 빠졌다 돌아온다."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3])])
    with db() as s:
        issue_seq = ncr(s).issue_seq
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"])["total"] == 1
    r = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="종결", disp="보수", notice=2)])
    assert r.json()["processed"] == 1
    with db() as s:
        n = ncr(s)
        assert not n.is_open and n.closed_date == clock.today()
        iss = s.get(IsIssue, issue_seq)
        assert code_name(iss.status_cd) == "종료" and not iss.is_src_open and "자동 종료" in (iss.close_reason or "")
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"])["total"] == 0
        assert logs(s, n.ncr_seq)[-1] == ("종결", "보수", "CLOSE")
    r = post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="보수", notice=3)])
    with db() as s:
        n = ncr(s)
        assert n.is_open and n.closed_date is None and n.issue_seq == issue_seq                                  # 새 이슈를 만들지 않는다
        assert code_name(s.get(IsIssue, issue_seq).status_cd) == "오픈" and logs(s, n.ncr_seq)[-1] == ("처리중", "보수", "REOPEN")
        assert len(s.scalars(select(IsIssue).where(IsIssue.pjt_seq == w["pjt"], IsIssue.src_key == str(n.ncr_seq))).all()) == 1


def test_7_3_first_received_closed_makes_no_issue(client, key, db, mfw):
    """# 05 4.3: 처음 받았는데 이미 종결이면 이슈·알림이 없다(미결 NCR을 처음 받을 때만). 나중에 다시 열리면 그때 이슈를 만든다."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="종결", disp="특채")])
    with db() as s:
        n = ncr(s)
        assert n.issue_seq is None and not n.is_open and items(s, "MF-01", w["pjt"]) == [] and logs(s, n.ncr_seq) == [("종결", "특채", None)]
    post(client, key, "MFW-1", [ncr_row(task_key=w["keys"][3], status="처리중", disp="특채", notice=2)])
    with db() as s:
        assert ncr(s).issue_seq is not None


def test_7_3_unlinked_ncr_mf06_and_gr5(client, key, db, mfw):
    """# 05 7.3·7.8: 작업 키가 없거나 PMS에 없으면 `미연결`, PM에게 MF-06. 이슈는 작업 없이 만들고 GR 블로커는 04가 GR5로 정한다."""
    w = mfw
    r = post(client, key, "MFW-1", [ncr_row("NCR-A", task_key=None), ncr_row("NCR-B", task_key="00000000-0000-0000-0000-000000000000", unit_no="MFW-1-01")])
    assert r.json()["processed"] == 2
    with db() as s:
        a, b = ncr(s, "NCR-A"), ncr(s, "NCR-B")
        assert (a.link_src, a.task_key, a.module_seq) == ("N", None, None) and b.recv_task_key and b.task_key is None
        assert b.unit_seq == w["u1"] and a.unit_seq is None                                                        # 작업이 없으면 받은 호기
        assert sorted(x.recipient_seq for x in items(s, "MF-06", w["pjt"])) == [w["pm"], w["pm"]]
        iss = s.get(IsIssue, a.issue_seq)
        assert iss.task_seq is None and iss.title == "NCR NCR-A 비파괴검사(RT) 처리 검토" and iss.is_gr_blocker
        assert s.get(GrGate, iss.blocker_gate_seq).gate_code == "GR5"


def test_7_3_issue_auto_setting_off(client, key, db, mfw):
    """# 05 3.2 `MF_NCR_ISSUE_AUTO` 아니오: 이슈를 만들지 않는다(NCR·MF-01은 그대로)."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("MF_NCR_ISSUE_AUTO", False, session=s)
    post(client, key, "MFW-1", [ncr_row(task_key=mfw["keys"][3])])
    with db() as s:
        n = ncr(s)
        assert n.issue_seq is None and not n.gr_blocker and len(items(s, "MF-01", mfw["pjt"])) == 1 and logs(s, n.ncr_seq) == [("발행", None, None)]


def test_7_3_gr_blocker_setting_off(client, key, db, mfw):
    """# 05 3.2·7.3: 04 설정 `is.ncr_gr_blocker`가 꺼지면 이슈는 GR 블로커가 아니다(mf_ncr.gr_blocker도 거짓)."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("is.ncr_gr_blocker", False, session=s)
    post(client, key, "MFW-1", [ncr_row(task_key=mfw["keys"][3])])
    with db() as s:
        n = ncr(s)
        assert n.issue_seq and not n.gr_blocker and not s.get(IsIssue, n.issue_seq).is_gr_blocker


def test_7_1_unknown_status_and_disp_keep_raw(client, key, db, mfw):
    """# 05 7.1·4.3: 모르는 상태값은 코드를 비우고 원문을 보이며 미결로 둔다. 맞는 코드가 없는 처리유형은 비우고 경고(01 연동 기록)."""
    r = post(client, key, "MFW-1", [ncr_row(task_key=mfw["keys"][3], status="검토보류", disp="임시조치")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert any("검토보류" in w for w in r.json()["warnings"]) and any("임시조치" in w for w in r.json()["warnings"])
    with db() as s:
        n = ncr(s)
        assert n.status_cd is None and n.status_raw == "검토보류" and n.is_open and n.disp_kind_cd is None
        rows = mf.list_ncr(s, pjt_seq=mfw["pjt"])
        assert rows[0]["status"] == "검토보류" and rows[0]["status_cd"] is None


def test_7_1_grade_and_origin_conversion_never_lowers(client, key, db, mfw):
    """# 05 7.1 등급·연동 계약 3: 정수 등급 1~4·출처 1~3을 코드로. 받은 등급이 지금보다 낮으면 지금 등급을 둔다. 값이 없으면 프로젝트 등급."""
    w = mfw
    post(client, key, "MFW-1", [ncr_row("N-G", task_key=w["keys"][3], sec_grade=3, data_origin=2), ncr_row("N-P", task_key=w["keys"][3], sec_grade=None, data_origin=None)])
    with db() as s:
        assert (ncr(s, "N-G").sec_grade, ncr(s, "N-G").data_origin) == (code("1008", "대외비"), code("1009", "발주처 제공"))
        assert ncr(s, "N-P").sec_grade == code("1008", "사내")                                                     # 프로젝트 등급
    post(client, key, "MFW-1", [ncr_row("N-G", task_key=w["keys"][3], sec_grade=1, notice=2)])
    with db() as s:
        assert ncr(s, "N-G").sec_grade == code("1008", "대외비")
    post(client, key, "MFW-1", [ncr_row("N-G", task_key=w["keys"][3], sec_grade=4, notice=3)])
    with db() as s:
        assert ncr(s, "N-G").sec_grade == code("1008", "통제기술")


def test_9_3_partial_rows_keep_going(client, key, db, mfw):
    """# 05 9.3: 행 하나가 틀려도(번호 없음·모르는 등급 값·모르는 row_type) 나머지는 처리하고 errors에 담는다. 틀린 행은 되돌려진다."""
    rows = [{"row_type": "ncr", "content": "번호 없음"}, ncr_row("N-OK", task_key=mfw["keys"][3]), ncr_row("N-BAD", sec_grade=9), {"row_type": "x", "ncr_no": "N-X"},
            insp_row("INS-OK", task_key=mfw["keys"][3]), insp_row(None)]
    r = post(client, key, "MFW-1", rows)
    assert r.status_code == 200
    j = r.json()
    assert j["processed"] == 2 and len(j["errors"]) == 4
    assert {e["key"] for e in j["errors"]} == {"NCR:None", "NCR:N-BAD", "NCR:N-X", "INSP:None"}
    with db() as s:
        assert ncr(s, "N-OK") and s.scalars(select(MfNcr).where(MfNcr.ncr_no == "N-BAD")).first() is None
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-OK")).first() is not None


def test_7_1_project_missing_holds_then_release(client, key, db, mfw):
    """# 05 7.1 프로젝트 찾기: 프로젝트가 없으면 200으로 받고 `프로젝트 없음 번호`로 보류한다(IF-PMS-02 전)."""
    r = post(client, key, "NOPJT-1", [ncr_row(task_key=None)])
    assert r.status_code == 200, r.text
    assert r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert s.scalars(select(MfNcr).where(MfNcr.ncr_no == NO)).first() is None


def test_7_1_bad_body_is_422(client, key):
    assert post(client, key, "MFW-1", [], kind="weird").status_code == 422
    assert post(client, key, "", [], kind="quality").status_code == 422


def test_6_signature_required(client, mfw):
    r = client.post("/if/v1/pms/procurement-quality", json={"kind": "quality", "pjt_no": "MFW-1", "rows": []})
    assert r.status_code in (401, 403)


def test_6_materials_kind_goes_to_material_receiver(client, key, mfw):
    """# 05 9.1: `kind`가 `materials`면 자재 갈래(`mat_in`)가 받는다(자세한 규칙은 test_mat_in.py). 행 키가 모자라면 그 줄만 errors."""
    r = post(client, key, "MFW-1", [{"bom_serl": 1, "unit_no": ""}], kind="materials", batch_id="B1", batch_end={"batch_id": "B1", "row_count": 1})
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["errors"] == []
    bad = post(client, key, "MFW-1", [{"item_no": "X"}], kind="materials", batch_id="B2")
    assert bad.status_code == 200 and bad.json()["processed"] == 0 and len(bad.json()["errors"]) == 1


def test_7_3_insp_judge_without_ncr_has_no_ncr_row(client, key, db, mfw):
    """# 05 7.3 4: 불합격 검사에 부적합번호가 아직 없으면 NCR 줄을 만들지 않는다. 검사번호가 같으면 덮어쓴다(이후 번호가 붙는다)."""
    post(client, key, "MFW-1", [insp_row(task_key=mfw["keys"][4], judge="불합격")])
    with db() as s:
        assert s.scalars(select(MfNcr).where(MfNcr.pjt_seq == mfw["pjt"])).first() is None
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().ncr_no is None
    post(client, key, "MFW-1", [insp_row(task_key=mfw["keys"][4], judge="합격", repair_rev="R1", ncr_no=NO)])
    with db() as s:
        i = s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one()
        assert (i.judge_cd, i.repair_rev, i.ncr_no) == (code("5002", "합격"), "R1", NO)
        assert len(s.scalars(select(MfInsp).where(MfInsp.pjt_seq == mfw["pjt"])).all()) == 1


# ---------------------------------------------------------------- 7.3절 6: 본문에 없는 줄 = ERP에서 없어짐


def test_7_3_rows_missing_from_body_become_gone(client, key, db, mfw):
    """# 05 7.3 규칙 6: 본문은 그 프로젝트의 살아 있는 줄 전부다. 빠진 검사·부적합은 `is_gone`, 미결 NCR은 닫히고 이슈도 닫힌다. 지우지 않는다."""
    w = mfw
    k = w["keys"][3]
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), insp_row("INS-T-0200", task_key=k, judge="합격"), ncr_row(task_key=k),
                                 ncr_row("NCR-2027-9932", task_key=k, found_insp_no="INS-T-0200")])
    with db() as s:
        issue_seq = ncr(s, "NCR-2027-9932").issue_seq
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"])["total"] == 2
    r = post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)])   # 검사 0200과 NCR 9932가 ERP에서 취소됐다
    assert r.status_code == 200 and r.json()["errors"] == []
    with db() as s:
        gone = ncr(s, "NCR-2027-9932")
        assert gone.is_gone and not gone.is_open and gone.closed_date == clock.today()
        assert logs(s, gone.ncr_seq)[-1] == ("발행", None, "CLOSE")
        iss = s.get(IsIssue, issue_seq)
        assert code_name(iss.status_cd) == "종료" and not iss.is_src_open and "없어져" in (iss.close_reason or "")
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0200")).one().is_gone
        kept = ncr(s)
        assert not kept.is_gone and kept.is_open and not s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().is_gone
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"])["total"] == 1
        assert [x["ncr_no"] for x in mf.list_ncr(s, pjt_seq=w["pjt"], status="all")] == [NO]   # 없어진 부적합은 목록에 없다
        assert mf.task_blockers(s, task_keys=[k])[k]["block_100"]                                        # 남은 미결 NCR이 여전히 막는다


def test_7_3_empty_rows_hide_everything_and_rows_come_back(client, key, db, mfw):
    """# 05 7.3 규칙 6: 빈 `rows`면 전부 없어짐. 다시 오면 표시가 꺼지고, 미결로 오면 같은 이슈가 다시 열린다."""
    w = mfw
    k = w["keys"][3]
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)])
    with db() as s:
        issue_seq = ncr(s).issue_seq
    r = post(client, key, "MFW-1", [])
    assert r.status_code == 200 and r.json()["errors"] == []
    with db() as s:
        n = ncr(s)
        assert n.is_gone and not n.is_open and mf.open_ncr_count(s, pjt_seq=w["pjt"])["total"] == 0
        assert not mf.task_blockers(s, task_keys=[k])[k]["block_100"]
        n_logs = len(logs(s, n.ncr_seq))
    post(client, key, "MFW-1", [])                                                                 # 같은 빈 본문을 또 받아도 이력이 늘지 않는다
    with db() as s:
        assert len(logs(s, ncr(s).ncr_seq)) == n_logs
    r = post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="처리중", disp="보수", notice=2)])
    assert r.json()["processed"] == 2
    with db() as s:
        n = ncr(s)
        assert not n.is_gone and n.is_open and n.closed_date is None and n.issue_seq == issue_seq
        assert code_name(s.get(IsIssue, issue_seq).status_cd) == "오픈" and logs(s, n.ncr_seq)[-1] == ("처리중", "보수", "REOPEN")
        assert not s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().is_gone


def test_7_3_gone_is_skipped_when_a_row_failed_and_other_projects_are_untouched(client, key, db, mfw, make_user):
    """# 05 7.3 규칙 6: 처리하지 못한 줄이 있으면 그 수신에서는 없어짐으로 바꾸지 않는다(경고). 다른 프로젝트의 줄은 건드리지 않는다."""
    from .mfkit import build

    w = mfw
    k = w["keys"][3]
    with db() as s:
        other = build(s, "MFW-9", pm=w["pm"], pmo=w["pmo"], dev=w["dev"], qa=w["qa"])
        other_key = other["tasks"][3].task_key
    post(client, key, "MFW-9", [ncr_row("NCR-2027-9940", task_key=other_key)])
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)])
    r = post(client, key, "MFW-1", [{"row_type": "ncr"}])                                         # 부적합번호가 없는 줄: 오류
    body = r.json()
    assert len(body["errors"]) == 1 and any("없어짐" in x for x in body["warnings"])
    with db() as s:
        assert not ncr(s).is_gone and ncr(s).is_open
    post(client, key, "MFW-1", [])
    with db() as s:
        assert ncr(s, NO, w["pjt"]).is_gone
        o = ncr(s, "NCR-2027-9940")
        assert not o.is_gone and o.is_open                                                         # MFW-9의 부적합은 그대로다


# ---------------------------------------------------------------- 연동 계약 6절 "순서": 옛 본문은 건너뛴다


def test_6_old_quality_body_is_skipped_as_a_whole(client, key, db, mfw):
    """# 연동 계약 6절·05 7.3절: 부적합 줄이 모두 이미 처리한 통지 순번보다 작으면 그 본문은 옛 것이 뒤늦게 온 것이라 검사 줄까지 통째로 건너뛴다(skipped, 경고).
    같은 순번은 덮어쓰고 더 큰 순번은 반영한다."""
    k = mfw["keys"][3]
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="처리중", disp="보수", notice=2, rework_wo_no="RW-1")])
    r = post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=None, report_no="옛 값"), ncr_row(task_key=k, status="발행", notice=1)])
    assert r.status_code == 200 and r.json()["processed"] == 0 and r.json()["skipped"] == 2 and any("옛 본문" in w for w in r.json()["warnings"])
    with db() as s:
        n = ncr(s)
        assert code_name(n.status_cd) == "처리중" and n.if_seq_no == 2 and n.rework_wo_no == "RW-1"
        i = s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one()
        assert i.ncr_no == NO and i.report_no == "RT-0107"            # 옛 본문의 검사 줄이 덮어쓰지 못했다
        assert logs(s, n.ncr_seq) == [("처리중", "보수", "CREATE")]                 # 옛 본문은 이력도 남기지 않는다
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="처리중", disp="보수", notice=2)]).json()["processed"] == 2
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="종결", disp="보수", notice=3)]).json()["processed"] == 2


def test_6_body_without_ncr_rows_does_not_hide_a_noticed_ncr(client, key, db, mfw):
    """# 부적합 줄이 하나도 없는 본문은 통지 순번으로 새것인지 옛것인지 가릴 수 없다. 이미 통지 순번을 받은 부적합이 있으면 그 본문이 부적합이 생기기 전의 옛 본문일 수 있어
    `ERP에서 없어짐`으로 바꾸지 않는다(이슈가 닫혔다 다시 열리는 일이 없다). 빈 `rows`는 마지막 줄의 취소라 그대로 전부 가린다."""
    k = mfw["keys"][3]
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)])
    with db() as s:
        issue_seq = ncr(s).issue_seq
    r = post(client, key, "MFW-1", [insp_row("INS-T-0001", task_key=k, judge="합격")])  # 부적합이 없던 때의 본문
    assert r.status_code == 200 and r.json()["errors"] == [] and any("없어짐" in w for w in r.json()["warnings"])
    with db() as s:
        n = ncr(s)
        assert not n.is_gone and n.is_open and code_name(s.get(IsIssue, issue_seq).status_cd) == "오픈"
        assert logs(s, n.ncr_seq) == [("발행", None, "CREATE")]
        assert not s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().is_gone
    post(client, key, "MFW-1", [])
    with db() as s:
        assert ncr(s).is_gone


# ---------------------------------------------------------------- 본문 머리의 배치 번호로 옛 본문 거르기 (ERP IF-PMS-08 품질 `batch_id`)


def test_6_old_quality_batch_is_skipped_as_a_whole(client, key, db, mfw):
    """# 연동 계약 6절·05 7.1절: 품질 본문에도 자재처럼 배치 번호(`QC{YYYYMMDD}-{순번}`)가 있으면 이미 반영한 번호보다 작은 본문은 통째로 건너뛴다(skipped, 경고).
    부적합 줄이 없는 본문도 가린다(통지 순번으로는 가릴 수 없던 것). 같은 번호는 덮어쓰고 더 큰 번호는 반영한다."""
    k = mfw["keys"][3]
    r = post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="처리중", disp="보수", notice=2)], batch_id="QC20270108-312")
    assert r.status_code == 200 and r.json()["processed"] == 2
    with db() as s:
        assert ncr(s).last_batch_id == "QC20270108-312"
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().last_batch_id == "QC20270108-312"
    # 부적합 줄이 없는 옛 본문(순번 311): 통지 순번으로는 가릴 수 없지만 배치 번호로 건너뛴다
    r = post(client, key, "MFW-1", [insp_row("INS-T-0001", task_key=k, judge="합격")], batch_id="QC20270108-311")
    assert r.status_code == 200 and r.json()["processed"] == 0 and r.json()["skipped"] == 1 and any("옛 것" in w for w in r.json()["warnings"])
    # 하루 앞선 날짜의 큰 순번도 옛 것이다
    r = post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=None, report_no="옛 값")], batch_id="QC20270107-999")
    assert r.json()["skipped"] == 1
    with db() as s:
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0001")).first() is None  # 건너뛴 본문의 줄은 들어오지 않았다
        assert s.scalars(select(MfInsp).where(MfInsp.insp_no == "INS-T-0107")).one().report_no == "RT-0107"
    # 같은 번호는 덮어쓰고, 더 큰 번호는 반영한다
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="처리중", disp="보수", notice=2)],
                batch_id="QC20270108-312").json()["processed"] == 2
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k, status="종결", disp="보수", notice=3)],
                batch_id="QC20270109-5").json()["processed"] == 2
    with db() as s:
        assert ncr(s).last_batch_id == "QC20270109-5"


def test_6_newer_batch_without_ncr_rows_hides_a_cancelled_ncr(client, key, db, mfw):
    """# 배치 번호로 새것임을 아는 본문에 부적합 줄이 없으면 ERP가 그 부적합을 취소한 것이다: `ERP에서 없어짐`으로 바꾼다(번호 없는 본문은 바꾸지 않는다 — 위 시험)."""
    k = mfw["keys"][3]
    post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)], batch_id="QC20270108-312")
    r = post(client, key, "MFW-1", [insp_row("INS-T-0001", task_key=k, judge="합격")], batch_id="QC20270108-313")
    assert r.status_code == 200 and r.json()["errors"] == []
    with db() as s:
        assert ncr(s).is_gone


def test_6_quality_body_without_batch_id_works_as_before(client, key, db, mfw):
    """# 번호가 없는 본문(예전 ERP)은 거르지 않는다: 줄에 배치 번호도 적히지 않는다."""
    k = mfw["keys"][3]
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)]).json()["processed"] == 2
    assert post(client, key, "MFW-1", [insp_row(task_key=k, ncr_no=NO), ncr_row(task_key=k)], batch_id="모르는 꼴").json()["processed"] == 2
    with db() as s:
        assert ncr(s).last_batch_id is None
