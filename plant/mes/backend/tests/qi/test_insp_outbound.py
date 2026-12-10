"""05 7.15절·9.2절 IF-MES-07(검사): 확정·정정·취소마다 쌓기, 같은 검사번호로 순번 +1, 항목 줄 전부(취소 0줄), 본문 키·값 모양이 ERP 키와 같다,
가짜 ERP로 보내기까지."""

from __future__ import annotations

import json

from mes.modules.ifm.services import dispatch_due
from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor

from .helpers import item_seq, make_reader, outbox_rows, rec_scene

# ERP `qc/interfaces/mes_quality.py`가 읽는 키(`plant/mes/연동-요청.md` "IF-MES-07의 키")
ERP_KEYS = {"insp_no", "seq_no", "insp_date", "wo_no", "pjt_no", "unit_no", "wbs_key", "proc_cd", "insp_kind", "insp_party", "witness_kind",
            "judge", "inspector_emp_no", "inspector_name", "report_no", "repair_rev", "ncr_no", "link_insp_no", "sec_grade", "data_origin", "items"}


def _a(w):
    return Actor(who=None, user_seq=1, worker_seq=w)


def test_body_keys_and_values(db, d0118):  # 9.2: 키는 ERP 키 그대로, 코드값 칸은 이름, 등급·출처는 정수, 보수차수 R0
    from mes.modules.md.models import MdWorker

    with db() as s:
        sc = rec_scene(s, "O1", n_joints=0)
        w = make_reader(s, "TQOB01")
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "순회", "stage": "중물", "insp_date": "2027-01-17",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격", "result_value": "이상 없음"}]},
                          actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        b = outbox_rows(s, r["insp_no"])[0]["body"]
        assert set(b) == ERP_KEYS
        assert b["seq_no"] == 1 and b["insp_date"] == "2027-01-17" and b["wo_no"] == sc.wos["P50"].erp_wo_no and b["proc_cd"] == "P50"
        assert b["insp_kind"] == "공정검사" and b["insp_party"] == "자체" and b["judge"] == "합격" and b["repair_rev"] == "R0"
        assert b["sec_grade"] == 2 and b["data_origin"] == 1 and b["report_no"] == r["insp_no"] and b["link_insp_no"] is None
        wk = s.get(MdWorker, w)
        assert b["inspector_emp_no"] == wk.emp_no and b["inspector_name"] == wk.worker_name
        assert b["items"] == [{"insp_item_cd": "VT", "result_value": "이상 없음", "item_judge": "합격"}]


def test_correct_and_cancel_sequence(db, d0118):  # 7.15: 확정 1 → 정정 확정 2(항목 전부) → 취소 3(0줄), 정정중에는 쌓지 않는다
    with db() as s:
        sc = rec_scene(s, "O2", n_joints=0)
        w = make_reader(s, "TQOB02")
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        ins.insp_correct(r["insp_seq"], actor=_a(w), session=s)
        assert len(outbox_rows(s, r["insp_no"])) == 1
        ins.insp_save({"insp_seq": r["insp_seq"], "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "불합격"},
                                                             {"insp_item_seq": item_seq(s, "DIM"), "item_judge": "합격", "result_value": "11"}]},
                      actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        ins.insp_cancel(r["insp_seq"], "작업지시 잘못", actor=_a(w), session=s)
        rows = outbox_rows(s, r["insp_no"], )
        assert [x["seq_no"] for x in rows] == [1, 2, 3]
        assert [x["state"] for x in rows] == ["취소", "취소", "대기"]  # 같은 키의 옛 건은 01이 취소(새 건이 전체 값)
        assert len(rows[1]["body"]["items"]) == 2 and rows[1]["body"]["judge"] == "불합격"
        assert rows[2]["body"]["items"] == []


def test_send_to_erp(db, d0118, erp_mock):  # 7.15·01 7.13: 가짜 ERP로 보내기(주소 inspections, 본문 그대로)
    with db() as s:
        sc = rec_scene(s, "O3", n_joints=0)
        w = make_reader(s, "TQOB03")
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        no = r["insp_no"]
    seen = erp_mock()
    dispatch_due()
    reqs = [q for q in seen if q.url.path.endswith("/if/v1/erp/mes/inspections")]
    assert len(reqs) == 1
    body = json.loads(reqs[0].content)
    assert body["insp_no"] == no and body["seq_no"] == 1 and set(body) == ERP_KEYS
    with db() as s:
        assert outbox_rows(s, no)[0]["state"] == "성공"
