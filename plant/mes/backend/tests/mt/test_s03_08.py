"""03-08 절단피스조회 (03 5.20절): 트리 조회·이기 확인·위치·폐기·라벨 재출력·권한."""

from __future__ import annotations

from decimal import Decimal

from plant_common.codes import code

from mes.modules.mt import cut_services as cs
from mes.modules.mt.models import MtInput, MtPiece

from ..wo.helpers import NOW
from .util import make_open_result, p1_seq, receive_tag, user_as

P = "/api/v1/mes/mt/03-08"
CTX = {"worker_seq": 11, "term_seq": 3}


def _cut(db, out_no, wo_no, plan_no, *, heat="6A2107K"):
    iss, tag_seq, tag_no = receive_tag(db, out_no, heat=heat)
    wo, res = make_open_result(db, plan_no, wo_no)
    with db() as s:
        out = cs.mt_cut_save(res, {"tag_seq": tag_seq}, [{"length_mm": 4000, "transfer_method": "각인"}, {"length_mm": 4000, "transfer_method": "각인"}],
                             CTX, stock_length_mm=12000, session=s)
        return tag_seq, tag_no, wo, res, [p["piece_seq"] for p in out["pieces"]]


def _q(c, db, **cond):
    return c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), **cond}})


def test_tree_query_and_filters(db, make_user, login_as):  # 03 5.20 시트(트리): 식별표 > 피스 > 다시 자른 피스, 조회조건
    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260501", "TL90000501", "TL-PLAN-9701")
    with db() as s:
        cs.mt_piece_transfer_verify(ps[2], 12, session=s)  # 잔재 확인
        cs.mt_cut_save(res, {"piece_seq": ps[2]}, [{"length_mm": 500, "transfer_method": "각인"}], CTX, session=s)
    c = user_as(make_user, login_as, "t_fm_a8", ["FOREMAN"])
    j = _q(c, db, tag_no=tag_no).json()
    rows = j["sheets"]["piece"]["rows"]
    labels = [r["piece_no"] for r in rows]
    assert labels[0] == f"{tag_no}-01" and labels[1] == f"{tag_no}-02" and labels[2] == f"{tag_no}-03"
    assert labels[3].strip().startswith("└") and labels[3].endswith(f"{tag_no}-04")  # 다시 자른 피스는 원 피스 밑에 들여쓴다
    r3 = rows[2]
    assert r3["is_remnant"] is True and r3["status_nm"] == "분할" and r3["origin_no"] == tag_no and r3["heat_no"] == "6A2107K"
    assert rows[3]["origin_no"] == f"{tag_no}-03" and rows[3]["cut_result_no"] == "WRTL90000501"
    assert rows[2]["verified_by_nm"] and rows[0]["verified_by_nm"] is None and rows[2]["transfer_method_nm"] == "각인" and rows[2]["input_wo_no"] is None
    assert len(_q(c, db, piece_no=f"{tag_no}-02").json()["sheets"]["piece"]["rows"]) == 1
    assert len(_q(c, db, tag_no=tag_no, remnant_only=True).json()["sheets"]["piece"]["rows"]) == 2  # -03, -05
    assert len(_q(c, db, tag_no=tag_no, verify_wait_only=True).json()["sheets"]["piece"]["rows"]) == 4  # 확인하지 않은 피스
    assert len(_q(c, db, tag_no=tag_no, status=code("3514", "분할")).json()["sheets"]["piece"]["rows"]) == 1
    assert len(_q(c, db, heat_no="6A2107K", item_name="보일러").json()["sheets"]["piece"]["rows"]) >= 5
    assert _q(c, db, cut_from="2099-01-01").json()["sheets"]["piece"]["rows"] == []
    assert len(_q(c, db, tag_no=tag_no, cut_from="2000-01-01", cut_to="2099-01-01").json()["sheets"]["piece"]["rows"]) == 5
    assert _q(c, db, tag_no=tag_no, input_wo_no="TL90000501").json()["sheets"]["piece"]["rows"] == []  # 투입 전
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_cut_log_tab_by_select(db, make_user, login_as):  # 03 5.20 아래 탭 [절단 기록]: 행을 고르면 그 식별표의 절단 기록
    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260502", "TL90000502", "TL-PLAN-9702")
    c = user_as(make_user, login_as, "t_fm_b8", ["FOREMAN"])
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"piece_seq": ps[0]}, "from": "piece"}).json()
    cut = k["sheets"]["cuts"]["rows"][0]
    assert cut["src_label"] == f"식별표 {tag_no}" and cut["stock_length_mm"] == 12000 and cut["kerf_mm"] == 6 and cut["result_no"] == "WRTL90000502"
    assert cut["erp_wo_no"] == "TL90000502" and Decimal(cut["consumed_qty"]) == 12 and "piece" not in k["sheets"]
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"piece_seq": 99999}, "from": "piece"}).status_code == 404


def test_transfer_verify_action_rules(db, make_user, login_as):  # 03 5.20 ① [이기 확인] MT.TRANSFER.VERIFY, 자른 사람과 같은 사람은 불가
    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260503", "TL90000503", "TL-PLAN-9703")
    pc = user_as(make_user, login_as, "t_pc_c8", ["PRODCTL"])
    assert pc.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}]}).status_code == 403  # 기능이 없다
    fm = user_as(make_user, login_as, "t_fm_c8", ["FOREMAN"])
    r = fm.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}, {"piece_seq": ps[1]}]})
    assert r.status_code == 200 and "2개" in r.json()["message"]
    with db() as s:
        p = s.get(MtPiece, ps[0])
        assert p.status == code("3514", "사용가능", session=s) and p.verified_by == fm.worker_seq
    assert fm.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}]}).status_code == 409
    with db() as s:  # 자른 사람이 직접 확인하려는 경우
        s.get(MtPiece, ps[2]).transfer_by = fm.worker_seq
    me = fm.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[2]}]})
    assert me.status_code == 403 and me.json()["code"] == "self_verify"
    assert fm.post(f"{P}/actions/verify", json={"rows": []}).status_code == 422


def test_location_scrap_and_print_actions(db, make_user, login_as):  # 03 5.20 [위치]·[폐기](MT.PIECE.SCRAP, 사유★, 투입 피스 불가)·[라벨 재출력]
    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260504", "TL90000504", "TL-PLAN-9704")
    fm = user_as(make_user, login_as, "t_fm_d8", ["FOREMAN"])
    r = fm.post(f"{P}/actions/location", json={"rows": [{"piece_seq": ps[0]}], "params": {"location": "랙 C-3"}})
    assert r.status_code == 200
    assert fm.post(f"{P}/actions/scrap", json={"rows": [{"piece_seq": ps[0]}], "params": {}}).status_code == 422  # 사유★
    assert fm.post(f"{P}/actions/scrap", json={"rows": [{"piece_seq": ps[0]}], "params": {"reason": "각인 오류"}}).status_code == 200
    with db() as s:
        assert s.get(MtPiece, ps[0]).location == "랙 C-3" and s.get(MtPiece, ps[0]).status == code("3514", "폐기", session=s)
        s.add(MtInput(plant_seq=1, result_seq=res, wo_seq=wo, input_kind=code("3515", "피스", session=s), piece_seq=ps[1], tag_seq=tag_seq, issue_seq=1,
                      item_seq=s.get(MtPiece, ps[1]).item_seq, lot_no="TL-LOT-0001", qty=Decimal("4"), unit_cd="M",
                      status=code("3516", "투입", session=s), other_wo=False, input_by=1, input_at=NOW))
    blocked = fm.post(f"{P}/actions/scrap", json={"rows": [{"piece_seq": ps[1]}], "params": {"reason": "x"}})
    assert blocked.status_code == 409 and blocked.json()["code"] == "has_input"
    ins = user_as(make_user, login_as, "t_ins_d8", ["INSPECTOR"])  # 검사원: 폐기·위치 기능 없음
    assert ins.post(f"{P}/actions/scrap", json={"rows": [{"piece_seq": ps[2]}], "params": {"reason": "x"}}).status_code == 403
    pr = fm.post(f"{P}/actions/print", json={"rows": [{"piece_seq": ps[1]}, {"piece_seq": ps[2]}]})
    assert pr.status_code == 200 and pr.json()["open_url"] == f"/api/v1/mes/mt/labels?kind=piece&no={tag_no}-02,{tag_no}-03"
    q = _q(fm, db, tag_no=tag_no).json()["sheets"]["piece"]["rows"]
    assert q[1]["input_wo_no"] == "TL90000504" and q[1]["input_result_no"] == "WRTL90000504"


def test_inspector_and_qa_can_use_screen(db, make_user, login_as):  # 03 8.1 03-08은 INSPECTOR·QAMGR RW (화면 예외)
    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260505", "TL90000505", "TL-PLAN-9705")
    for uid, g in (("t_ins_e8", "INSPECTOR"), ("t_qa_e8", "QAMGR")):
        c = user_as(make_user, login_as, uid, [g])
        d = c.get(f"{P}/def").json()
        assert d["auth"]["can_rw"] is True
        assert _q(c, db, tag_no=tag_no).status_code == 200
    ins = user_as(make_user, login_as, "t_ins_f8", ["INSPECTOR"])
    r = ins.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}]})
    assert r.status_code == 200  # 검사원이 사무실에서 이기를 확인한다(MT.TRANSFER.VERIFY)
    wk = user_as(make_user, login_as, "t_wk_e8", ["WORKER"])  # 작업자는 관리 화면이 없다
    assert wk.get(f"{P}/def").status_code == 403


def test_other_plant_forbidden(db, make_user, login_as, make_plant):  # 03 8.3
    other = make_plant("TP1")
    c = user_as(make_user, login_as, "t_fm_g8", ["FOREMAN"])
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": other}}).status_code == 403


def test_actions_check_tag_grade_ceiling(db, make_user, login_as):  # 03 8.3: 목록뿐 아니라 처리 버튼(03-06·03-07·03-08)도 열람 상한을 서버가 건다
    from mes.modules.mt.models import MtIdtag, MtIssue
    from mes.modules.sy.seed.s120_groups import add_data_auth

    tag_seq, tag_no, wo, res, ps = _cut(db, "TO20260591", "TL90000591", "TL-PLAN-9791")
    with db() as s:
        t = s.get(MtIdtag, tag_seq)
        t.sec_grade = code("1511", "통제기술", session=s)
        iss = s.get(MtIssue, t.issue_seq)
        iss.sec_grade = code("1511", "통제기술", session=s)
        issue_seq = iss.issue_seq
    fm = user_as(make_user, login_as, "t_fm_g8", ["FOREMAN"])
    with db() as s:
        add_data_auth(s, "등급", worker_seq=fm.worker_seq, max_grade="사내")
    low = _q(fm, db, tag_no=tag_no).json()["sheets"]["piece"]["rows"]
    assert low == []  # 목록은 이미 가려진다
    # 가려진 행의 키를 직접 대는 처리: 03-08 [이기 확인]·03-07 [인쇄]·03-06 [수령 확인]·키 조회 모두 403 (고치기 전에는 200)
    assert fm.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}]}).status_code == 403
    assert fm.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"piece_seq": ps[0]}}).status_code == 403
    assert fm.post("/api/v1/mes/mt/03-07/actions/print", json={"key": {"tag_seq": tag_seq}}).status_code == 403
    assert fm.post("/api/v1/mes/mt/03-06/actions/view_cert", json={"rows": [{"issue_seq": issue_seq}]}).status_code == 403
    with db() as s:
        assert s.get(MtPiece, ps[0]).verified_at is None
    # 상한 이하의 같은 처리는 된다
    with db() as s:
        s.get(MtIdtag, tag_seq).sec_grade = code("1511", "사내", session=s)
    assert fm.post(f"{P}/actions/verify", json={"rows": [{"piece_seq": ps[0]}]}).status_code == 200
    assert fm.post("/api/v1/mes/mt/03-07/actions/print", json={"key": {"tag_seq": tag_seq}}).status_code == 200
