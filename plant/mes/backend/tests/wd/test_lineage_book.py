"""06이 읽는 처리(04 9.3절): `joint_lineage`(계보: 모재·차수별 패스·검사·보수·PWHT)와 `weld_book_items`(데이터북: weld map·WPS·PQR·WPQ·보수·PWHT)."""

from __future__ import annotations

from datetime import date

import pytest

from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws

from .helpers import actor, fake_inputs, fitup_body, insp_item_seq, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


@pytest.fixture()
def sc(db, pop_worker, weld_env, monkeypatch):
    s = weld_scene(db, pop_worker, "L1", n_joints=2)
    start_weld_result(db, s)
    fake_inputs(monkeypatch)
    a = actor(s)
    with db() as x:
        ws.fitup_save(s.wo, s.joints[0], fitup_body(s), a, session=x)
        p = ws.pass_start(s.wo, s.joints[0], pass_body(s), a, session=x)
        ws.pass_end(p["pass_seq"], a, session=x)
        ws.weld_complete(p["weld_seq"], s.wo, {"vt_judge": "합격", "confirm_no_cap": True}, a, session=x)
        wd.joint_set_inspected(s.joints[0], {"insp_seq": 11, "insp_no": "QI-T-L1", "insp_item_seq": insp_item_seq(x, "RT"),
                                             "insp_date": date(2027, 1, 19)}, "합격", session=x)
    return s


def test_joint_lineage(db, sc):  # 9.3 joint_lineage
    with db() as s:
        g = wd.joint_lineage(sc.joints[0], session=s)
        assert g["joint"]["joint_no"] == sc.joint_nos[0] and g["joint"]["status_name"] == "합격" and g["joint"]["erp_wo_no"] == "TWPL10001"
        assert [b["side"] for b in g["base"]] == ["A", "B"] and g["base"][0]["kind"] == "피스" and g["base"][0]["item_no"] == "T-WP-L1"
        rev0 = g["revs"][0]
        assert rev0["repair_rev"] == 0 and rev0["vt_judge_name"] == "합격"
        p = rev0["passes"][0]
        assert (p["stamp"], p["process"], p["wps_no"], p["wps_rev"], p["pqr_no"]) == ("W-PL1", "GTAW", "WPS-TWP-L1", "1", "PQR-WPS-TWP-L1-1")
        assert p["tag"]["tag_no"] == sc.cons_tag_no and p["lot_no"] == "T-LOT-W1" and p["mfr_lot"] and p["result_no"] and p["wpq_no"] == "WQ-PL1-GT"
        assert g["nde"][0]["insp_no"] == "QI-T-L1" and g["nde"][0]["judge"] == "합격"
        assert g["repairs"] == [] and g["pwht"] is None
        assert wd.joint_lineage(sc.joints[1], session=s)["revs"] == []


def test_weld_book_items(db, sc):  # 9.3 weld_book_items(item_seq | unit_no)
    with db() as s:
        from mes.modules.wd.models import WdJoint

        b = wd.weld_book_items(s.get(WdJoint, sc.joints[0]).item_seq, session=s)
        assert len(b["weld_maps"]) == 1 and b["weld_maps"][0]["wo"] == "TWPL10001"
        f = b["weld_maps"][0]["map_file"]
        assert f["content"][:4] == b"%PDF" and f["name"] == "weldmap_TWPL10001.pdf"
        assert [w["wps_no"] for w in b["wps"]] == ["WPS-TWP-L1"] and b["wps"][0]["bundle"]
        assert [p["pqr_no"] for p in b["pqr"]] == ["PQR-WPS-TWP-L1-1"]
        assert [(w["welder"], w["wpq_no"]) for w in b["wpq"]] == [("W-PL1", "WQ-PL1-GT")]  # 그 품목을 용접한 사람만
        assert b["repairs"] == [] and b["pwht"] == []
        u = wd.weld_book_items("T-U1", session=s)  # str = 호기번호
        assert [w["wpq_no"] for w in u["wpq"]] == ["WQ-PL1-GT"]


def test_weld_book_items_reports_missing_and_raises_unexpected(db, sc, monkeypatch):  # 12: 일람표 PDF·PWHT 실패를 삼키지 않는다
    from plant_common.errors import Conflict

    from mes.modules.ht import charge_services as hcs
    from mes.modules.wd import print_api
    from mes.modules.wd.models import WdJoint

    with db() as s:
        item = s.get(WdJoint, sc.joints[0]).item_seq
        assert wd.weld_book_items(item, session=s)["missing"] == []
        monkeypatch.setattr(print_api, "weldmap_pdf", lambda *a, **k: (_ for _ in ()).throw(Conflict("첨부를 읽을 수 없습니다.")))
        monkeypatch.setattr(hcs, "pwht_book_items", lambda **k: (_ for _ in ()).throw(Conflict("차지 자료 오류")))
        b = wd.weld_book_items(item, session=s)
        assert [(m["kind"], m["ref"]) for m in b["missing"]] == [("weld_map", "TWPL10001"), ("pwht", str(item))]
        assert all(m["reason"] for m in b["missing"]) and b["weld_maps"][0]["map_file"]["content"] is None and b["pwht"] == []
        monkeypatch.setattr(print_api, "weldmap_pdf", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))  # 예기치 않은 예외는 그대로
        with pytest.raises(RuntimeError):
            wd.weld_book_items(item, session=s)
