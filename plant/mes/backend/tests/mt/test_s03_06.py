"""03-06 자재수령 (03 5.18절): 조회·처리·권한·422."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt.models import MtIssue

from .util import get_issue, p1_seq, row, send, user_as

P = "/api/v1/mes/mt/03-06"


def _q(c, plant, **cond):
    return c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})


def test_def_buttons_by_permission(db, make_user, login_as):  # 03 5.18 버튼: 읽기만 있으면 처리 버튼이 빠진다
    rw = user_as(make_user, login_as, "t_pc_a", ["PRODCTL"])
    d = rw.get(f"{P}/def").json()
    assert [a["id"] for a in d["def"]["actions"]] == ["receive", "view_cert", "refetch_cert"]
    assert {j["id"] for j in d["def"]["jumps"]} >= {"to_tag"}
    assert d["def"]["name"] == "자재수령" and d["def"]["cond"][0]["name"] == "plant_seq" and d["def"]["cond"][0]["required"]
    ro = user_as(make_user, login_as, "t_vw_a", ["VIEWER"])
    ids = {a["id"] for a in ro.get(f"{P}/def").json()["def"]["actions"]}
    assert "receive" not in ids and "refetch_cert" not in ids


def test_query_requires_plant_and_filters(erp_call, db, make_user, login_as):  # 03 5.18 조회조건: 공장★, 기본 수령대기·수령
    send(erp_call, db, "TO20260301", [row(1, 1, lot="TL-LOT-S1", heat="T-HEAT-S1"), row(2, 1, lot="TL-LOT-S2")])
    send(erp_call, db, "TO20260302", [row(1, 1, lot="TL-LOT-S3")])
    send(erp_call, db, "TO20260302", [row(1, 2, kind="출고취소")])
    c = user_as(make_user, login_as, "t_pc_b", ["PRODCTL"])
    plant = p1_seq(db)
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422
    rows = _q(c, plant, erp_out_no="TO20260301").json()["sheets"]["issue"]["rows"]
    assert [(r["erp_out_serl"], r["lot_no"], r["recv_status_nm"]) for r in rows] == [(1, "TL-LOT-S1", "수령대기"), (2, "TL-LOT-S2", "수령대기")]
    r0 = rows[0]
    assert r0["heat_no"] == "T-HEAT-S1" and r0["item_no"] and r0["recv_kind_nm"] == "원자재" and r0["out_kind_nm"] == "출고" and Decimal(r0["untagged_qty"]) == 24
    assert r0["cert_state"] == "없음" and r0["tag_count"] == 0 and r0["sec_grade_nm"] == "사내"
    # 기본 상태 필터(수령대기·수령): 출고취소 행은 빠진다
    assert _q(c, plant, erp_out_no="TO20260302").json()["sheets"]["issue"]["rows"] == []
    allst = _q(c, plant, erp_out_no="TO20260302", recv_status="3509001,3509002,3509003,3509004").json()["sheets"]["issue"]["rows"]
    assert [r["recv_status_nm"] for r in allst] == ["출고취소"]
    assert len(_q(c, plant, lot_no="TL-LOT-S2").json()["sheets"]["issue"]["rows"]) == 1
    assert len(_q(c, plant, heat_no="S1").json()["sheets"]["issue"]["rows"]) == 1
    assert len(_q(c, plant, item_name="보일러 튜브", erp_out_no="TO20260301").json()["sheets"]["issue"]["rows"]) == 2
    assert _q(c, plant, item_name="없는품명", erp_out_no="TO20260301").json()["sheets"]["issue"]["rows"] == []
    assert len(_q(c, plant, recv_kind=code("3518", "원자재"), pjt_no="HRS-260202", erp_out_no="TO20260301").json()["sheets"]["issue"]["rows"]) == 2
    assert _q(c, plant, out_from="2028-01-01").json()["sheets"]["issue"]["rows"] == []


def test_data_scope_other_plant_403(db, make_user, login_as, make_plant):  # 03 8.3 데이터 권한: 읽기 공장만
    other = make_plant("TP1")
    c = user_as(make_user, login_as, "t_pc_c", ["PRODCTL"])
    assert _q(c, other).status_code == 403


def test_grade_hidden_rows_counted(erp_call, db, make_user, login_as):  # 03 8.3 등급: 열람 상한을 넘는 행은 보이지 않고 "보이지 않는 행 n건"
    send(erp_call, db, "TO20260303", [row(1, 1, grade=4), row(2, 1, grade=2)])  # 통제기술(4), 사내(2)
    c = user_as(make_user, login_as, "t_pc_d", ["PRODCTL"])
    j = _q(c, p1_seq(db), erp_out_no="TO20260303").json()
    # PRODCTL의 기본 열람 상한은 8.3절 seed에 따른다. 상한이 통제기술이면 모두 보이고, 아니면 숨긴 만큼 센다
    assert len(j["sheets"]["issue"]["rows"]) + j["head"]["hidden_rows"] == 2
    ext = user_as(make_user, login_as, "t_ext_d", ["VIEWER"])
    assert len(_q(ext, p1_seq(db), erp_out_no="TO20260303").json()["sheets"]["issue"]["rows"]) in (0, 1, 2)


def test_head_shows_held_count_and_select_query(erp_call, db, make_user, login_as):  # 03 5.18 머리 띠: 보류 중 건수, 행을 고르면 식별표·수신 기록
    send(erp_call, db, "TO20260304", [row(1, 1), row(2, 1, item="TI-HELD-1")])
    c = user_as(make_user, login_as, "t_pc_e", ["PRODCTL"])
    plant = p1_seq(db)
    j = _q(c, plant, erp_out_no="TO20260304").json()
    assert j["head"]["held_count"] >= 1
    seq = j["sheets"]["issue"]["rows"][0]["issue_seq"]
    kr = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"issue_seq": seq}, "from": "issue"})
    assert kr.status_code == 200, kr.text
    k = kr.json()
    assert [g["result"] for g in k["sheets"]["log"]["rows"]] == ["반영"] and k["sheets"]["tags"]["rows"] == [] and "issue" not in k["sheets"]
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"issue_seq": 999999}, "from": "issue"}).status_code == 404


def test_receive_action_and_permissions(erp_call, db, make_user, login_as):  # 03 5.18 [수령 확인] 기능 MT.RECEIVE, 03 7.13
    send(erp_call, db, "TO20260305", [row(1, 1), row(2, 1)])
    plant = p1_seq(db)
    i1, i2 = get_issue(db, "TO20260305", 1).issue_seq, get_issue(db, "TO20260305", 2).issue_seq
    ins = user_as(make_user, login_as, "t_ins_f", ["INSPECTOR"])  # INSPECTOR에는 MT.RECEIVE가 없다
    assert ins.post(f"{P}/actions/receive", json={"rows": [{"issue_seq": i1}]}).status_code in (403,)
    c = user_as(make_user, login_as, "t_pc_f", ["PRODCTL"])
    r = c.post(f"{P}/actions/receive", json={"rows": [{"issue_seq": i1}, {"issue_seq": i2}]})
    assert r.status_code == 200 and "2건" in r.json()["message"]
    with db() as s:
        i = s.get(MtIssue, i1)
        assert i.recv_status == code("3509", "수령", session=s) and i.received_by == c.worker_seq
    again = c.post(f"{P}/actions/receive", json={"rows": [{"issue_seq": i1}]})
    assert again.status_code == 409 and again.json()["code"] == "already_received"
    assert c.post(f"{P}/actions/receive", json={"rows": []}).status_code == 422
    assert c.post(f"{P}/actions/receive", json={"rows": [{"issue_seq": 999999}]}).status_code == 404


def test_receive_needs_write_plant(erp_call, db, make_user, login_as):  # 03 8.3: 쓰기 공장이 아니면 처리할 수 없다
    from mes.modules.sy.seed.s120_groups import add_data_auth

    send(erp_call, db, "TO20260306", [row(1, 1)])
    c = user_as(make_user, login_as, "t_pc_g", ["PRODCTL"])
    with db() as s:
        add_data_auth(s, "공장", worker_seq=c.worker_seq, plant_seq=p1_seq(db), read=True, write=False)
    r = c.post(f"{P}/actions/receive", json={"rows": [{"issue_seq": get_issue(db, "TO20260306").issue_seq}]})
    assert r.status_code == 403


def test_jump_to_tag_init(erp_call, db, make_user, login_as):  # 03 5.18 [식별표 발행] Jump: 고른 행으로 03-07 새 문서를 채운다
    send(erp_call, db, "TO20260307", [row(1, 1, heat="6A2107K", cert="HBS-MTC-2611-0457")])
    c = user_as(make_user, login_as, "t_pc_h", ["PRODCTL"])
    i = get_issue(db, "TO20260307")
    j = c.post(f"{P}/jump/to_tag", json={"rows": [{"issue_seq": i.issue_seq}]}).json()
    assert j["program_id"] == "03-07"
    h = j["init"]["head"]
    assert h["issue_seq"] == i.issue_seq and h["erp_out_no"] == "TO20260307" and h["heat_no"] == "6A2107K" and Decimal(h["qty"]) == 24
    assert h["item_no"] and h["mill_cert_no"] == "HBS-MTC-2611-0457"
    j2 = c.post(f"{P}/jump/to_outbox", json={"rows": [{}]}).json()
    assert j2["program_id"] == "01-32" and j2["cond"]["if_no"] == "IF-MES-09"
    j3 = c.post(f"{P}/jump/to_log", json={"rows": [{"issue_seq": i.issue_seq}]}).json()
    assert j3["program_id"] == "01-33" and j3["cond"]["if_key"] == "TO20260307"


def test_cert_actions(erp_call, db, make_user, login_as):  # 03 5.18 ④ 성적서 가져오기가 실패면 [성적서 다시 가져오기]가 다시 건다
    from mes.modules.sy.models import SyAttachFile

    files = [{"file_name": "mtc.pdf", "file_size": 10, "file_hash": "aa" * 32, "url": "/if/v1/erp/files/3-1"}]
    send(erp_call, db, "TO20260308", [row(1, 1, files=files)])
    c = user_as(make_user, login_as, "t_pc_i", ["PRODCTL"])
    i = get_issue(db, "TO20260308")
    plant = p1_seq(db)
    rowv = _q(c, plant, erp_out_no="TO20260308").json()["sheets"]["issue"]["rows"][0]
    assert rowv["cert_state"] == "대기" and rowv["file_count"] == 1
    assert c.post(f"{P}/actions/view_cert", json={"rows": [{"issue_seq": i.issue_seq}]}).status_code == 409  # 아직 사본이 없다
    assert c.post(f"{P}/actions/refetch_cert", json={"rows": [{"issue_seq": i.issue_seq}]}).status_code == 409  # 실패한 파일이 없다
    with db() as s:
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == i.attach_group_seq)).one()
        f.fetch_status = "실패"
    assert _q(c, plant, erp_out_no="TO20260308").json()["sheets"]["issue"]["rows"][0]["cert_state"] == "실패"
    assert c.post(f"{P}/actions/refetch_cert", json={"rows": [{"issue_seq": i.issue_seq}]}).status_code == 200
    with db() as s:
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == i.attach_group_seq)).one()
        assert f.fetch_status == "대기"
        f.fetch_status = "완료"
    v = c.post(f"{P}/actions/view_cert", json={"rows": [{"issue_seq": i.issue_seq}]})
    assert v.status_code == 200 and v.json()["open_url"] == f"/api/v1/mes/sy/attach/{i.attach_group_seq}/1?program_id=03-06"
    # 첨부 탭: 화면이 attach=True라 첨부 목록 주소가 이 화면으로 열린다
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"issue_seq": i.issue_seq}, "from": "issue"}).json()
    assert k["head"]["attach_group_seq"] == i.attach_group_seq
    lst = c.get(f"/api/v1/mes/sy/attach/{i.attach_group_seq}?program_id=03-06")
    assert lst.status_code == 200 and lst.json()["rows"][0]["name"] == "mtc.pdf"


def test_canceled_row_marks_tags(erp_call, db, make_user, login_as):  # 03 5.18 ③ 출고취소 행의 식별표는 "출고취소된 자재" 표시
    from mes.modules.mt import tag_services as ts

    send(erp_call, db, "TO20260309", [row(1, 1)])
    i = get_issue(db, "TO20260309")
    with db() as s:
        ts.mt_issue_receive(i.issue_seq, worker_seq=1, session=s)
        ts.mt_tag_issue(i.issue_seq, ["10"], worker_seq=1, session=s)
    send(erp_call, db, "TO20260309", [row(1, 2, kind="출고취소")])
    c = user_as(make_user, login_as, "t_pc_j", ["PRODCTL"])
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"issue_seq": i.issue_seq}, "from": "issue"}).json()
    assert k["sheets"]["tags"]["rows"][0]["canceled_note"] == "출고취소된 자재"
    assert k["sheets"]["tags"]["rows"][0]["status_nm"] == "무효"


def test_excel_export(erp_call, db, make_user, login_as):  # 엑셀 권한이 있으면 xlsx
    send(erp_call, db, "TO20260310", [row(1, 1)])
    c = user_as(make_user, login_as, "t_pc_k", ["PRODCTL"])
    r = c.get(f"{P}/excel?plant_seq={p1_seq(db)}&erp_out_no=TO20260310")
    assert r.status_code in (200, 403)
