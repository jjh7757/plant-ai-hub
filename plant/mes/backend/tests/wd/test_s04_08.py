"""04-08 용접재료불출반납 화면(04 5.16절, 7.7절, 8.1·8.2절 `WD.CONS.ISSUE`)."""

from __future__ import annotations

from datetime import timedelta

from plant_common import clock

from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD
from mes.modules.wd import cons_services as cs
from mes.modules.wd.models import WdConsIssue

from ..wo.helpers import make_plan, make_wo
from .cons_helpers import build, dry_and_store, screen_post, user_as

P = "04-08"


def _cond(b, **kw):
    t = clock.today().isoformat()
    return {"plant_seq": b.plant_seq, "issued_from": t, "issued_to": t, **kw}


def _query(c, b, key=None, **cond):
    body = {"cond": _cond(b, **cond)}
    if key:
        body.update(key=key, **{"from": "tags"})
    r = screen_post(c, P, "query", body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _act(c, name, rows, params=None):
    return screen_post(c, P, f"actions/{name}", {"rows": rows, "params": params or {}})


def _ready(db, b):
    with db() as s:
        dry_and_store(s, b.tag_seq, clock.now() - timedelta(hours=1))


def _issue(c, b, qty="2", **kw):
    return _act(c, "issue", [{"tag_seq": b.tag_seq}], {"worker_seq": b.worker, "erp_wo_no": b.wo_no, "qty": qty, "container_no": "Q-01", **kw})


def _issues(db, b):
    with db() as s:
        return list(s.scalars(cs.select(WdConsIssue).where(WdConsIssue.tag_seq == b.tag_seq).order_by(WdConsIssue.issue_seq)))


def test_def_sheets_buttons_jumps(db, pop_worker, make_user, login_as):  # 5.16 시트·버튼·Jump
    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c08_a", ["WELDENG"])
    d = c.get(f"/api/v1/mes/wd/{P}/def").json()["def"]
    assert d["name"] == "용접재료불출반납" and [s["id"] for s in d["sheets"]] == ["tags", "issues"]
    assert [a["label"] for a in d["actions"]] == ["불출", "반납", "폐기", "한도 연장"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("자재식별표", "03-07"), ("용접재료건조기록", "04-09")]
    assert [f["name"] for f in d["cond"]][:2] == ["plant_seq", "issued_from"]
    tag_cols = [f["label"] for f in next(s for s in d["sheets"] if s["id"] == "tags")["columns"]]
    assert {"식별표 번호", "재료 분류", "용해번호(제조 Lot)", "불출 가능 수량", "건조 상태"} <= set(tag_cols)
    issue_cols = [f["label"] for f in next(s for s in d["sheets"] if s["id"] == "issues")["columns"]]
    assert {"불출 시각", "노출 한도 시각", "사용량", "재건조 표시", "저장된 패스 수"} <= set(issue_cols)


def test_issue_return_flow_and_query(db, pop_worker, make_user, login_as):  # 5.16 [불출]→대장→[반납], 위 시트 수량, select_query
    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c08_b", ["WELDENG"])
    sh = _query(c, b)
    tag = next(r for r in sh["tags"]["rows"] if r["tag_seq"] == b.tag_seq)
    assert tag["avail_qty"] == "5" and tag["ok"] is False and "건조 안 됨" in tag["block_text"] and tag["status_nm"] == "대조완료"
    assert tag["aws_class"] == "ER70S-2" and tag["heat_no"] == "T-S2-70522"
    bad = _issue(c, b)
    assert bad.status_code == 409 and bad.json()["code"] == "cons_unavailable"
    _ready(db, b)
    ok = _issue(c, b, "2")
    assert ok.status_code == 200, ok.text
    assert "불출했습니다" in ok.json()["message"] and "노출 한도" in ok.json()["message"]
    sh = _query(c, b)
    tag = next(r for r in sh["tags"]["rows"] if r["tag_seq"] == b.tag_seq)
    assert tag["avail_qty"] == "3" and tag["in_use_qty"] == "2" and tag["ok"] is True
    row = sh["issues"]["rows"][0]
    assert row["welder_text"].endswith("시험용접사") and row["erp_wo_no"] == b.wo_no and row["status_nm"] == "사용중"
    assert row["qty_issued"] == "2" and row["container_no"] == "Q-01" and row["limit_at"] and row["pass_count"] == 0 and row["tag_no"] == b.tag_no
    only = _query(c, b, key={"tag_seq": b.tag_seq})  # 위 시트의 행을 고르면 아래 시트만 온다
    assert list(only) == ["issues"] and len(only["issues"]["rows"]) == 1
    rt = _act(c, "return", [{"issue_seq": row["issue_seq"]}], {"qty_returned": "1.5", "qty_scrapped": "0.5", "remark": "녹"})
    assert rt.status_code == 200, rt.text
    sh = _query(c, b)
    row = sh["issues"]["rows"][0]
    assert row["status_nm"] == "반납" and row["usage_qty"] == "0" and row["redry_needed"] is True and row["scrap_reason"] == "녹"
    assert next(r for r in sh["tags"]["rows"] if r["tag_seq"] == b.tag_seq)["avail_qty"] == "4.5"  # 5 − 2 + 1.5(폐기 0.5는 돌아오지 않는다)
    assert next(r for r in sh["tags"]["rows"] if r["tag_seq"] == b.tag_seq)["ok"] is False  # 재건조 필요(반납 때 켜짐)
    again = _act(c, "return", [{"issue_seq": row["issue_seq"]}], {"qty_returned": "1"})
    assert again.status_code == 409 and again.json()["code"] == "already_closed"


def test_scrap_and_extend_actions(db, pop_worker, make_user, login_as):  # 5.16 [폐기], [한도 연장](사유, 재건조 뒤)
    b = build(db, pop_worker)
    c = user_as(make_user, login_as, "t_c08_c", ["WELDENG"])
    _ready(db, b)
    assert _issue(c, b, "2").status_code == 200
    seq = _issues(db, b)[0].issue_seq
    row = [{"issue_seq": seq}]
    assert _act(c, "scrap", row, {"reason": ""}).status_code == 422  # 사유★
    ext = _act(c, "extend", row, {"reason": "재건조 예정"})
    assert ext.status_code == 409 and ext.json()["code"] == "redry_required"
    with db() as s:  # 불출 뒤의 재건조
        dry_and_store(s, b.tag_seq, clock.now() + timedelta(hours=3))
    ok = _act(c, "extend", row, {"reason": "재건조 완료"})
    assert ok.status_code == 200 and "연장했습니다" in ok.json()["message"]
    sc = _act(c, "scrap", row, {"reason": "습기", "qty_scrapped": "2"})
    assert sc.status_code == 200
    r = _query(c, b)["issues"]["rows"][0]
    assert r["status_nm"] == "폐기" and r["qty_scrapped"] == "2" and r["scrap_reason"] == "습기"
    assert _act(c, "scrap", row, {"reason": "x"}).status_code == 409
    assert _act(c, "scrap", [], {"reason": "x"}).status_code == 422  # 아래 시트에서 불출 행을 고르지 않음
    assert _act(c, "issue", [{}], {"worker_seq": b.worker, "erp_wo_no": b.wo_no, "qty": "1"}).status_code == 422


def test_conditions_and_open_issues_ignore_period(db, pop_worker, make_user, login_as):  # 5.16 조회조건. 열린 불출은 기간과 상관없이 보인다
    b = build(db, pop_worker, dry=False)
    c = user_as(make_user, login_as, "t_c08_d", ["WELDENG"])
    with db() as s:
        old = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=clock.now() - timedelta(days=3), session=s)
        closed = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=clock.now() - timedelta(days=3), session=s)
        cs.cons_return(closed.issue_seq, "1", now=clock.now() - timedelta(days=3), session=s)
        oldseq, closedseq = old.issue_seq, closed.issue_seq
    ids = {r["issue_seq"] for r in _query(c, b)["issues"]["rows"]}
    assert oldseq in ids and closedseq not in ids  # 사흘 전이라도 열려 있으면 보이고, 닫힌 것은 기간 밖이라 안 보인다
    t = clock.today()
    wide = {r["issue_seq"] for r in _query(c, b, issued_from=(t - timedelta(days=5)).isoformat())["issues"]["rows"]}
    assert {oldseq, closedseq} <= wide
    assert {r["issue_seq"] for r in _query(c, b, status="4512002", issued_from=(t - timedelta(days=5)).isoformat())["issues"]["rows"]} == {closedseq}
    assert _query(c, b, aws_class="ZZZ")["issues"]["rows"] == []
    assert [r["tag_no"] for r in _query(c, b, tag_no=b.tag_no[-4:])["tags"]["rows"]] == [b.tag_no]
    assert [r["tag_seq"] for r in _query(c, b, lot_no="T-LOT-W1")["tags"]["rows"]] == [b.tag_seq]
    assert _query(c, b, erp_wo_no="NOPE")["tags"]["rows"] == []  # 불출 조건을 주면 그 불출이 있는 식별표만


def test_foreman_scope_and_permissions(db, pop_worker, make_user, login_as, make_plant):  # 8.1·8.2: FOREMAN은 자기 작업반만, VIEWER·WORKER는 못 쓴다
    b = build(db, pop_worker)
    _ready(db, b)
    fm = login_as("190027", DEMO_PASSWORD)  # WC150-A 반장
    assert _issue(fm, b, "1").status_code == 200
    with db() as s:  # 다른 작업반(WC151-A) 작업지시
        from ..wo.helpers import crew_of

        plan = make_plan(s, "T-PLAN-W09", plant_seq=b.plant_seq)
        far = make_wo(s, plan, "TW00000009", "P50", "배분", crew_seq=crew_of(s, "WC151-A").crew_seq)
        far_no = far.erp_wo_no
    no = _issue(fm, b, "1", erp_wo_no=far_no)
    assert no.status_code == 403
    seq = _issues(db, b)[0].issue_seq
    assert _act(fm, "return", [{"issue_seq": seq}], {"qty_returned": "1", "redry_needed": False}).status_code == 200
    with db() as s:  # 다른 반장(작업반이 다른 불출)
        far_issue = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", container_no="Q", crew_seq=crew_of(s, "WC151-A").crew_seq,
                                  now=clock.now(), session=s)
        fseq = far_issue.issue_seq
    assert _act(fm, "return", [{"issue_seq": fseq}], {"qty_returned": "1"}).status_code == 403
    viewer = login_as("170031", DEMO_PASSWORD)
    assert screen_post(viewer, P, "query", {"cond": _cond(b)}).status_code == 200
    assert _issue(viewer, b).status_code == 403
    wk = user_as(make_user, login_as, "t_c08_e", ["WORKER"])
    assert screen_post(wk, P, "query", {"cond": _cond(b)}).status_code == 403
    adm = user_as(make_user, login_as, "t_c08_f", ["WELDENG"])
    other = make_plant("TP8")
    assert screen_post(adm, P, "query", {"cond": {**_cond(b), "plant_seq": other}}).status_code == 403


def test_self_issue_mark_and_jumps(db, pop_worker, make_user, login_as):  # 5.6: 불출한 사람 = 받은 사람이면 본인 불출. Jump 03-07·04-09
    b = build(db, pop_worker, dry=False)
    c = user_as(make_user, login_as, "t_c08_g", ["WELDENG"])
    assert _issue(c, b, "1", container_no=None).status_code == 200
    row = _query(c, b)["issues"]["rows"][0]
    assert row["self_issue"] is False and row["issued_by_nm"]
    j = screen_post(c, P, "jump/to_tag", {"rows": [{"tag_seq": b.tag_seq}]})
    assert j.status_code == 200 and j.json() == {"program_id": "03-07", "key": {"tag_seq": b.tag_seq}}
    d = screen_post(c, P, "jump/to_dry", {"rows": [{"plant_seq": b.plant_seq, "tag_no": b.tag_no}]})
    assert d.status_code == 200 and d.json()["program_id"] == "04-09" and d.json()["cond"]["tag_no"] == b.tag_no
    assert screen_post(c, P, "jump/to_tag", {"rows": []}).status_code == 422
