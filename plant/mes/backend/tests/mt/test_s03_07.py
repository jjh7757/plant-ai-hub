"""03-07 자재식별표 (03 5.19절): 발행(저장)·조회·대조·불일치 해제·무효·위치·부적합관리·권한."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt import tag_services as ts
from mes.modules.mt.models import MtIdtag, MtIssue

from .util import get_issue, p1_seq, receive_tag, row, send, user_as

P = "/api/v1/mes/mt/03-07"


def _tag_row(db, tag_seq):
    with db() as s:
        t = s.get(MtIdtag, tag_seq)
        s.expunge(t)
        return t


def _issue_head(c, db, out_no, **kw):
    """03-06 [식별표 발행] Jump의 init 머리."""
    i = get_issue(db, out_no)
    j = c.post("/api/v1/mes/mt/03-06/jump/to_tag", json={"rows": [{"issue_seq": i.issue_seq}]}).json()
    return {**j["init"]["head"], "_state": "A", **kw}


def _received(erp_call, db, out_no, **kw):
    send(erp_call, db, out_no, [row(1, 1, **kw)])
    i = get_issue(db, out_no)
    with db() as s:
        ts.mt_issue_receive(i.issue_seq, worker_seq=1, session=s)
    return i


def test_def_head_tabs_and_buttons(admin, make_user, login_as):  # 03 5.19 머리·탭·버튼(버튼은 기능 권한이 있는 것만 보인다)
    qa = user_as(make_user, login_as, "t_qa_a", ["QAMGR"])
    assert {a["id"] for a in qa.get(f"{P}/def").json()["def"]["actions"]} == {"ncr", "release", "void"}
    d = admin.get(f"{P}/def").json()["def"]
    names = [f["name"] for f in d["head"]["fields"]]
    assert {"tag_no", "erp_out_no", "lot_no", "heat_no", "qty", "remain_qty", "location", "stamp_heat_no", "cert_heat_no", "verify_result", "cons_qty"} <= set(names)
    assert [t["label"] for t in d["tabs"]] == ["용해번호 대조", "피스", "투입", "송신", "04 불출 현황"]
    assert d["attach"] is True
    assert {a["id"] for a in d["actions"]} == {"print", "verify", "release", "ncr", "void", "location"}
    assert {j["id"] for j in d["jumps"]} == {"to_piece", "to_receive"}
    assert set(d["buttons"]) == {"new", "query", "save"}


def test_issue_by_save_from_jump_init(erp_call, db, make_user, login_as):  # 03 7.13 식별표 발행: 03-06 Jump의 새 문서를 저장하면 한 장 발행
    i = _received(erp_call, db, "TO20260401", heat="6A2107K", cert="HBS-MTC-2611-0457")
    c = user_as(make_user, login_as, "t_pc_b7", ["PRODCTL"])
    head = _issue_head(c, db, "TO20260401", location="용접 1작업장 랙 R-1")
    r = c.post(f"{P}/save", json={"head": head})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert "발행" in r.json()["message"]
    t = _tag_row(db, key["tag_seq"])
    assert t.qty == Decimal("24") and t.location == "용접 1작업장 랙 R-1" and t.issued_by == c.worker_seq and t.heat_no == "6A2107K"
    q = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": key}).json()
    h = q["head"]
    assert h["tag_no"] == t.tag_no and h["status_nm"] == "발행" and h["erp_out_no"] == "TO20260401" and h["item_no"] and h["lot_no"] == "TL-LOT-0001"
    assert h["heat_no"] == "6A2107K" and h["issued_by_nm"] and h["print_count"] == 0
    assert set(q["sheets"]) == {"pieces", "inputs", "outbox", "cons"}


def test_split_issue_and_limits(erp_call, db, make_user, login_as):  # 03 7.13 [나누어 발행]: 나눌 수량마다 한 장, 합 ≤ 미식별 수량
    _received(erp_call, db, "TO20260402")
    c = user_as(make_user, login_as, "t_pc_c7", ["PRODCTL"])
    r = c.post(f"{P}/save", json={"head": _issue_head(c, db, "TO20260402", split_qtys="10, 8", qty="10")})
    assert r.status_code == 200 and "2장" in r.json()["message"]
    i = get_issue(db, "TO20260402")
    with db() as s:
        assert s.get(MtIssue, i.issue_seq).tagged_qty == Decimal("18")
    over = c.post(f"{P}/save", json={"head": _issue_head(c, db, "TO20260402", qty="7")})
    assert over.status_code == 422 and over.json()["code"] == "over_qty"
    bad = c.post(f"{P}/save", json={"head": _issue_head(c, db, "TO20260402", qty="0")})
    assert bad.status_code == 422


def test_issue_requires_receive_and_func(erp_call, db, make_user, login_as):  # 03 7.13 수령 확인 먼저, 기능 MT.RECEIVE
    send(erp_call, db, "TO20260403", [row(1, 1)])
    c = user_as(make_user, login_as, "t_pc_d7", ["PRODCTL"])
    r = c.post(f"{P}/save", json={"head": _issue_head(c, db, "TO20260403")})
    assert r.status_code == 409 and r.json()["code"] == "not_received"
    ins = user_as(make_user, login_as, "t_ins_d7", ["INSPECTOR"])  # 검사원은 화면 RW지만 MT.RECEIVE가 없다
    assert ins.post(f"{P}/save", json={"head": _issue_head(c, db, "TO20260403")}).status_code == 403
    assert c.post(f"{P}/save", json={"head": {"_state": "A", "qty": "1"}}).status_code == 422  # 출고 통지가 없다
    assert c.post(f"{P}/save", json={"head": None}).status_code in (400, 422)


def test_query_by_cond_and_not_found(erp_call, db, make_user, login_as):  # 03 5.19 조회조건: 조건에 맞는 첫 건, 없으면 head null
    iss, tag_seq, tag_no = receive_tag(db, "TO20260404", heat="T-HEAT-Q1", verified=False)
    c = user_as(make_user, login_as, "t_pc_e7", ["PRODCTL"])
    plant = p1_seq(db)
    j = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "tag_no": tag_no}}).json()
    assert j["head"]["tag_no"] == tag_no
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "tag_no": tag_no, "status": code("3511", "무효") }}).json()["head"] is None
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "heat_no": "Q1", "verify_result": code("3512", "일치")}}).json()["head"] is None
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": {"tag_seq": 999999}}).status_code == 404


def test_other_plant_and_grade_blocked(erp_call, db, make_user, login_as, make_plant):  # 03 8.3
    iss, tag_seq, tag_no = receive_tag(db, "TO20260405")
    other = make_plant("TP1")
    c = user_as(make_user, login_as, "t_pc_f7", ["PRODCTL"])
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": other}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"tag_seq": tag_seq}}).status_code == 200


def test_verify_action_match_and_mismatch(erp_call, db, make_user, login_as):  # 03 5.19 [대조](MT.HEAT.VERIFY), 03 7.14
    iss, tag_seq, tag_no = receive_tag(db, "TO20260406", heat="T-HEAT-V1", verified=False)
    pc = user_as(make_user, login_as, "t_pc_g7", ["PRODCTL"])
    key = {"tag_seq": tag_seq}
    body = {"key": key, "params": {"stamp_heat_no": "T-HEAT-V1", "cert_heat_no": "T-HEAT-V1"}}
    assert pc.post(f"{P}/actions/verify", json=body).status_code == 403  # PRODCTL에는 대조 기능이 없다
    fm = user_as(make_user, login_as, "t_fm_g7", ["FOREMAN"])
    assert fm.post(f"{P}/actions/verify", json={"key": key, "params": {"stamp_heat_no": "T-HEAT-V1"}}).status_code == 422  # 성적서 값 필수
    r = fm.post(f"{P}/actions/verify", json=body)
    assert r.status_code == 409 and r.json()["code"] == "cert_missing"  # 사본도 사진도 없다
    # 성적서를 첨부(종이 성적서 촬영)했다고 보고 묶음을 붙인다
    with db() as s:
        from mes.modules.sy.attach_services import attach_put

        g, _ = attach_put(None, [("mtc.png", b"\x89PNG\r\n")], "사내", "자사", "03", "mt_issue", iss, session=s)
        s.get(MtIssue, iss).attach_group_seq = g
    r = fm.post(f"{P}/actions/verify", json=body)
    assert r.status_code == 200 and "일치" in r.json()["message"]
    assert _tag_row(db, tag_seq).status == _code(db, "3511", "대조완료")
    bad = fm.post(f"{P}/actions/verify", json={"key": key, "params": {"stamp_heat_no": "T-HEAT-V1", "cert_heat_no": "T-HEAT-V9"}})
    assert bad.status_code == 200 and "불일치" in bad.json()["message"]
    assert _tag_row(db, tag_seq).status == _code(db, "3511", "불일치")
    q = fm.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": key}).json()
    assert q["head"]["verify_result_nm"] == "불일치" and q["head"]["stamp_heat_no"] == "T-HEAT-V1" and q["head"]["cert_heat_no"] == "T-HEAT-V9"
    assert len(q["sheets"]["outbox"]["rows"]) >= 1  # [송신] 탭: IF-MES-05 대기열


def _code(db, major, name):
    with db() as s:
        return code(major, name, session=s)


def test_release_mismatch_by_qa_only(erp_call, db, make_user, login_as):  # 03 5.19 [불일치 해제] MT.MISMATCH.RELEASE(품질책임자), 사유★
    iss, tag_seq, tag_no = receive_tag(db, "TO20260407", heat="T-HEAT-R1", verified=False)
    with db() as s:
        ts.mt_tag_verify(tag_seq, "T-HEAT-R9", "T-HEAT-R1", worker_seq=1, photo_group_seq=1, session=s)
    key = {"tag_seq": tag_seq}
    fm = user_as(make_user, login_as, "t_fm_h7", ["FOREMAN"])
    assert fm.post(f"{P}/actions/release", json={"key": key, "params": {"reason": "x"}}).status_code == 403
    qa = user_as(make_user, login_as, "t_qa_h7", ["QAMGR"])
    assert qa.post(f"{P}/actions/release", json={"key": key, "params": {}}).status_code == 422
    r = qa.post(f"{P}/actions/release", json={"key": key, "params": {"reason": "판독 실수"}})
    assert r.status_code == 200
    t = _tag_row(db, tag_seq)
    assert t.status == _code(db, "3511", "발행") and t.released_by == qa.worker_seq and t.release_reason == "판독 실수"
    assert qa.post(f"{P}/actions/release", json={"key": key, "params": {"reason": "again"}}).status_code == 409


def test_void_location_and_print_actions(erp_call, db, make_user, login_as):  # 03 5.19 [무효] MT.TAG.VOID, [위치], [라벨 출력]
    iss, tag_seq, tag_no = receive_tag(db, "TO20260408", verified=False)
    key = {"tag_seq": tag_seq}
    pc = user_as(make_user, login_as, "t_pc_i7", ["PRODCTL"])
    pr = pc.post(f"{P}/actions/print", json={"key": key})
    assert pr.status_code == 200 and pr.json()["open_url"] == f"/api/v1/mes/mt/labels?kind=tag&no={tag_no}"
    assert pc.post(f"{P}/actions/location", json={"key": key, "params": {"location": "랙 R-9"}}).status_code == 200
    assert _tag_row(db, tag_seq).location == "랙 R-9"
    assert pc.post(f"{P}/actions/void", json={"key": key, "params": {}}).status_code == 422
    r = pc.post(f"{P}/actions/void", json={"key": key, "params": {"reason": "잘못 발행"}})
    assert r.status_code == 200 and "라벨" in r.json()["message"]
    assert _tag_row(db, tag_seq).status == _code(db, "3511", "무효")
    fm = user_as(make_user, login_as, "t_fm_i7", ["FOREMAN"])  # 반장은 무효 기능이 없다
    assert fm.post(f"{P}/actions/void", json={"key": key, "params": {"reason": "x"}}).status_code == 403
    assert pc.post(f"{P}/actions/void", json={"params": {"reason": "x"}}).status_code in (400, 422)  # 키 없음


def test_ncr_button(erp_call, db, make_user, login_as, monkeypatch):  # 03 7.14 ③ [부적합관리]: 05 ncr_create(src MT_TAG) 호출, 돌려받은 부적합번호를 남긴다
    from mes.modules.md.models import MdDefectType
    from mes.modules.nc import services as nc

    iss, tag_seq, tag_no = receive_tag(db, "TO20260409", heat="T-HEAT-N1", verified=False)
    with db() as s:
        ts.mt_tag_verify(tag_seq, "T-HEAT-N9", "T-HEAT-N1", worker_seq=1, photo_group_seq=1, session=s)
        dt = s.scalars(select(MdDefectType)).first()
        dcd = dt.defect_type_cd
    qa = user_as(make_user, login_as, "t_qa_j7", ["QAMGR"])
    key = {"tag_seq": tag_seq}
    params = {"defect_type_cd": dcd, "content": "성적서와 각인이 다름"}
    # 05 구현 뒤(2026-12-10): 작업지시가 없는 구매 자재 식별표는 결함·발견 작업지시가 없어 05가 422 missing_field로 거절한다(보고함)
    r = qa.post(f"{P}/actions/ncr", json={"key": key, "params": params})
    assert r.status_code == 422 and r.json()["code"] == "missing_field" and "ERP 수입검사" in r.json()["message"]  # 분명한 문구(05 NO_WO_MSG)
    seen = {}

    def fake(ctx, data, act, *, session=None):
        seen.update(ctx=ctx, data=data, act=act)
        return {"ncr_seq": 1, "ncr_no": "NCR-2027-0777", "status": "발행"}

    monkeypatch.setattr(nc, "ncr_create", fake)
    r = qa.post(f"{P}/actions/ncr", json={"key": key, "params": params})
    assert r.status_code == 200 and "NCR-2027-0777" in r.json()["message"]
    assert _tag_row(db, tag_seq).ncr_no == "NCR-2027-0777"
    assert seen["ctx"]["src"] == "MT_TAG" and seen["ctx"]["src_seq"] == tag_seq and seen["ctx"]["channel"] == "관리화면"
    assert seen["ctx"]["targets"][0]["tag_seq"] == tag_seq and seen["act"] == "발행" and seen["data"]["content"] == "성적서와 각인이 다름"
    assert qa.post(f"{P}/actions/ncr", json={"key": key, "params": {**params, "defect_type_cd": "NOPE"}}).status_code == 422
    iss2, t2, _ = receive_tag(db, "TO20260410")  # 불일치가 아닌 식별표에는 부적합을 발행하지 않는다
    assert qa.post(f"{P}/actions/ncr", json={"key": {"tag_seq": t2}, "params": params}).status_code == 409


def test_jumps(erp_call, db, make_user, login_as):  # 03 5.19 Jump [절단피스조회](03-08)·[자재수령](03-06)
    iss, tag_seq, tag_no = receive_tag(db, "TO20260411")
    c = user_as(make_user, login_as, "t_pc_k7", ["PRODCTL"])
    h = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"tag_seq": tag_seq}}).json()["head"]
    j = c.post(f"{P}/jump/to_piece", json={"rows": [h]}).json()
    assert j["program_id"] == "03-08" and j["cond"]["tag_no"] == tag_no
    j = c.post(f"{P}/jump/to_receive", json={"rows": [h]}).json()
    assert j["program_id"] == "03-06" and j["cond"]["erp_out_no"] == "TO20260411"


def test_location_by_save_update(erp_call, db, make_user, login_as):  # 이미 있는 식별표의 [저장]은 위치만 고친다
    iss, tag_seq, tag_no = receive_tag(db, "TO20260412")
    c = user_as(make_user, login_as, "t_pc_l7", ["PRODCTL"])
    h = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"tag_seq": tag_seq}}).json()["head"]
    r = c.post(f"{P}/save", json={"head": {**h, "qty": "1", "location": "새 위치", "_state": "U"}})
    assert r.status_code == 200
    t = _tag_row(db, tag_seq)
    assert t.location == "새 위치" and t.qty == Decimal("24")  # 수량은 고치지 않는다
