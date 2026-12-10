"""05 9.4절 `insp_book_items(scope)`(06 데이터북 조립): 확정 기록을 양식별로, 출력 묶음은 없으면 만들고 다시 부르면 같은 묶음, 교정 성적서, 이동표·ITP."""

from __future__ import annotations

from mes.modules.qi import hydro_services as hy
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi import services as qi
from mes.modules.qi.common import Actor
from mes.modules.sy.attach_services import attach_list

from .helpers import item_seq, make_pgauge, make_reader, make_xray, rec_scene


def _a(w):
    return Actor(who=None, user_seq=1, worker_seq=w)


def test_book_items(db, d0118):
    with db() as s:
        sc = rec_scene(s, "BK", n_joints=2, hydro=True)
        w = make_reader(s, "TQBK01")
        pl = sc.wos["P50"].plant_seq
        # 공정검사 성적서
        r = ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물",
                                 "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        # NDE 보고서
        b = nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "all": True,
                                  "gauge_no": make_xray(s, pl, "TG-XR-BK")}, actor=_a(w), session=s)
        nde.nde_shots(b["head"]["insp_seq"], [{"joint_seq": j.joint_seq, "media_no": "1", "files": [{"name": "a.png", "data_b64": "iVBORw0KGgo="}]}
                                              for j in sc.joints], actor=_a(w), session=s)
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": j.joint_seq, "judge": "합격"} for j in sc.joints], actor=_a(w), session=s)
        ins.insp_confirm(b["head"]["insp_seq"], actor=_a(w), session=s)
        # 작성 중 기록은 빠진다
        h = hy.hydro_save({"wo_seq": sc.wos["P80"].wo_seq, "mawp_mpa": "10", "medium": "물", "water_temp_c": 15,
                           "gauges": [{"gauge_no": make_pgauge(s, pl, "TG-PG-BK1")}, {"gauge_no": make_pgauge(s, pl, "TG-PG-BK2")}]},
                          actor=_a(w), session=s)
        out = qi.insp_book_items({"plan_seq": sc.plan.plan_seq}, session=s)
        assert [x["insp_no"] for x in out["proc_reports"]] == [r["insp_no"]]
        assert out["nde_reports"][0]["insp_no"] == b["head"]["insp_no"] and out["nde_reports"][0]["method"] == "방사선투과(RT)"
        assert out["nde_reports"][0]["joint_range"].endswith("(2)")
        assert out["hydro_reports"] == []
        grp = out["nde_reports"][0]["print_attach_group_seq"]
        files = attach_list(grp, session=s)
        assert files and files[0]["file_name"].endswith(".pdf")
        again = qi.insp_book_items({"plan_seq": sc.plan.plan_seq}, session=s)
        assert again["nde_reports"][0]["print_attach_group_seq"] == grp  # 다시 만들지 않는다
        assert {c["gauge_no"] for c in out["calib_certs"]} == {"TG-XR-BK"}
        assert out["itps"][0]["itp_no"] == sc.itp.itp_no and out["travelers"][0]["trv_status"] == "진행"
        assert h["head"]["insp_no"] not in {x["insp_no"] for v in out.values() for x in v if isinstance(x, dict) and "insp_no" in x}
        by_unit = qi.insp_book_items({"unit_no": sc.wos["P50"].unit_no}, session=s)
        assert {x["insp_no"] for x in by_unit["proc_reports"]} >= {r["insp_no"]}
