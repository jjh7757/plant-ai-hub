"""05-17 검사성적서 (5.25절): 확정된 기록만(409), 양식 셋(공정검사·NDE·수압), 등급이 열람 상한을 넘으면 403, PDF."""

from __future__ import annotations

from plant_common.codes import code

from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp
from mes.modules.qi.report_services import render_report_pdf

from ..md.helpers import grant_plants
from .helpers import item_seq, make_reader, rec_scene

U = "/api/v1/mes/qi/reports/{}/print"


def test_report_pdf_and_grade(d0118, admin, db, make_user, login_as):
    with db() as s:
        sc = rec_scene(s, "R7", n_joints=0)
        w = make_reader(s, "TQR701")
        a = Actor(who=None, user_seq=1, worker_seq=w)
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=a, session=s)
        k = r["insp_seq"]
        plant = sc.wos["P50"].plant_seq
    assert admin.get(U.format(k)).status_code == 409  # 작성 중은 출력하지 않는다
    with db() as s:
        ins.insp_confirm(k, actor=Actor(who=None, user_seq=1, worker_seq=w), session=s)
        assert render_report_pdf(k, session=s).startswith(b"%PDF")
    r = admin.get(U.format(k))
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    rows = admin.post("/api/v1/mes/qi/05-17/query", json={"cond": {"plant_seq": plant}}).json()["sheets"]["reports"]["rows"]
    assert rows[0]["report_kind"] == "공정검사 성적서"
    with db() as s:
        s.get(QiInsp, k).sec_grade = code("1511", "통제기술", session=s)
    u = make_user("tqr7in", ["INSPECTOR"])
    grant_plants(db, u.worker_seq, rw=[plant])
    assert login_as("tqr7in").get(U.format(k)).status_code == 403  # 8.3: 등급이 열람 상한을 넘음
