"""POP P04-06 용접재료 불출·반납 API(04 5.6절, 7.7절, 9.2절 `/api/v1/pop/wd/cons/…`)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock

from mes.modules.md.models import MdWorker
from mes.modules.wd import cons_services as cs
from mes.modules.wd.models import WdConsDry, WdConsIssue

from ..wo.helpers import crew_of, make_plan, make_wo
from .cons_helpers import ITEM2, build, dry_and_store, make_tag, make_welder

B = "/api/v1/pop/wd/cons"
FOREMAN = "190027"  # 박서준: WC150-A 반장(FOREMAN·WORKER)


def _ready(db, b):
    with db() as s:
        dry_and_store(s, b.tag_seq, clock.now() - timedelta(hours=1))


def _body(b, qty="2", **kw):
    return {"tag_seq": b.tag_seq, "worker_seq": b.worker, "wo_seq": b.wo_seq, "qty": qty, "container_no": "Q-01", **kw}


def _issue(c, b, qty="2", **kw):
    return c.post(f"{B}/issues", json=_body(b, qty, **kw))


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC150-A")
    for path in ("/tag?code=x", "/options", "/issues"):
        assert c.get(f"{B}{path}").status_code == 401
    assert c.post(f"{B}/issues", json={}).status_code == 401
    assert c.post(f"{B}/issues/1/return", json={}).status_code == 401
    assert c.post(f"{B}/dry", json={}).status_code == 401


def test_scan_tag_and_options(db, pop_worker, pop_login):  # 5.6 [불출] 탭: 식별표 QR → 품명·분류·지름·Lot·제조 Lot·건조 상태·불출 가능 수량 / 받는 용접사·작업지시
    b = build(db, pop_worker)
    c = pop_login(FOREMAN)
    r = c.get(f"{B}/tag", params={"code": b.tag_no})
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["tag_no"] == b.tag_no and t["aws_class"] == "ER70S-2" and t["dia_mm"] == "2.4" and t["lot_no"] == "T-LOT-W1"
    assert t["heat_no"] == "T-S2-70522" and t["status_name"] == "대조완료" and t["avail_qty"] == "5" and t["unit_cd"] == "KG"
    assert t["ok"] is False and t["reasons"] == ["건조 안 됨"] and t["dry_text"] == "건조 안 됨" and t["dry_required"] is True
    _ready(db, b)
    t = c.get(f"{B}/tag", params={"code": f"QR|{b.tag_no}"}).json()  # 앞뒤 글이 붙어 와도 번호를 찾는다
    assert t["ok"] is True and "보관 오븐 투입" in t["dry_text"] and t["redry_count"] == 0 and t["exposure_hours"] == "4"
    assert c.get(f"{B}/tag", params={"code": "NOPE"}).status_code == 404
    o = c.get(f"{B}/options").json()
    assert b.worker in [w["worker_seq"] for w in o["welders"]] and next(w for w in o["welders"] if w["worker_seq"] == b.worker)["stamp_no"] == "T-W1"
    assert [w["erp_wo_no"] for w in o["work_orders"] if w["erp_wo_no"] == b.wo_no] == [b.wo_no]
    with db() as s:
        nb = make_tag(s, "RM-TB-213T22-3840")  # 용접재료 기준이 없는 품목
        other = make_tag(s, ITEM2, plant_seq=None)
        s.flush()
        nb_no = nb.tag_no
        from mes.modules.md.models import MdPlant

        px = MdPlant(biz_unit_cd="TX6", plant_name="시험 다른 공장", use_yn=True, plant_abbr="TX6", pop_use_yn=True)
        s.add(px)
        s.flush()
        foreign = make_tag(s, plant_seq=px.plant_seq)
        foreign_no = foreign.tag_no
        other_no = other.tag_no
    miss = c.get(f"{B}/tag", params={"code": nb_no})
    assert miss.status_code == 422 and miss.json()["code"] == "not_consumable"
    assert c.get(f"{B}/tag", params={"code": other_no}).status_code == 422
    assert c.get(f"{B}/tag", params={"code": foreign_no}).status_code == 403  # 다른 공장


def test_issue_return_flow(db, pop_worker, pop_login):  # 5.6: [불출 저장] → [이 작업반]·[반납] 목록 → [반납 저장]
    b = build(db, pop_worker)
    _ready(db, b)
    c = pop_login(FOREMAN)
    r = _issue(c, b, "2")
    assert r.status_code == 200, r.text
    i = r.json()["issue"]
    assert i["qty_issued"] == "2" and i["status_name"] == "사용중" and i["container_no"] == "Q-01" and i["stamp_no"] == "T-W1"
    assert i["erp_wo_no"] == b.wo_no and i["tag_no"] == b.tag_no and i["limit_at"] and 239 <= i["limit_min"] <= 240 and i["self_issue"] is False
    assert "불출했습니다" in r.json()["message"]
    with db() as s:
        row = s.get(WdConsIssue, i["issue_seq"])
        assert row.term_seq == c.term_seq and row.crew_seq == c.crew_seq and row.plant_seq == c.plant_seq and row.issued_by
        assert row.pjt_no == "T-PJT"
    opened = c.get(f"{B}/issues", params={"open": "true"}).json()["rows"]
    assert [x["issue_seq"] for x in opened] == [i["issue_seq"]]
    today = c.get(f"{B}/issues").json()
    assert today["day"] == clock.today().isoformat() and [x["issue_seq"] for x in today["rows"]] == [i["issue_seq"]]
    rt = c.post(f"{B}/issues/{i['issue_seq']}/return", json={"qty_returned": "1.5", "qty_scrapped": "0.5", "remark": "오염", "redry_needed": True})
    assert rt.status_code == 200, rt.text
    done = rt.json()["issue"]
    assert done["status_name"] == "반납" and done["qty_returned"] == "1.5" and done["usage_qty"] == "0" and done["limit_min"] is None
    assert c.get(f"{B}/issues", params={"open": "true"}).json()["rows"] == []
    assert len(c.get(f"{B}/issues").json()["rows"]) == 1  # 오늘 목록에는 닫힌 것도 남는다
    again = c.post(f"{B}/issues/{i['issue_seq']}/return", json={"qty_returned": "1"})
    assert again.status_code == 409 and again.json()["code"] == "already_closed"
    t = c.get(f"{B}/tag", params={"code": b.tag_no}).json()
    assert t["avail_qty"] == "4.5" and t["reasons"] == ["재건조 필요"]


def test_issue_blocks(db, pop_worker, pop_login):  # 5.6 규칙 ②③과 7.7 불출의 막는 조건
    b = build(db, pop_worker)
    c = pop_login(FOREMAN)
    r = _issue(c, b)
    assert r.status_code == 409 and r.json()["code"] == "cons_unavailable" and r.json()["reasons"] == ["건조 안 됨"]  # ③ 건조 필요
    _ready(db, b)
    assert _issue(c, b, "9").json()["code"] == "over_qty"
    assert _issue(c, b, container_no="").json()["code"] == "container_required"
    miss = c.post(f"{B}/issues", json={"tag_seq": b.tag_seq})
    assert miss.status_code == 422 and miss.json()["code"] == "missing_field"
    outsider = pop_worker("TW6103", crew="WC151-A")  # 다른 작업반 명단의 용접사
    with db() as s:
        make_welder(s, outsider, "T-W3")
    r = c.post(f"{B}/issues", json=_body(b, worker_seq=outsider))
    assert r.status_code == 422 and r.json()["code"] == "not_crew_member"
    with db() as s:
        plan = make_plan(s, "T-PLAN-W21", plant_seq=b.plant_seq)
        far = make_wo(s, plan, "TW00000021", "P50", "배분", crew_seq=crew_of(s, "WC151-A").crew_seq)
        new = make_wo(s, make_plan(s, "T-PLAN-W22", plant_seq=b.plant_seq), "TW00000022", "P50", "접수")
        far_seq, new_seq = far.wo_seq, new.wo_seq
    assert _issue(c, b, wo_seq=far_seq).json()["code"] == "wo_not_crew"
    with db() as s:
        s.get(type(new), new_seq).crew_seq = crew_of(s, "WC150-A").crew_seq
    assert _issue(c, b, wo_seq=new_seq).json()["code"] == "wo_invalid"  # 접수 상태(배분·진행이 아님)
    with db() as s:
        plan = make_plan(s, "T-PLAN-W23", plant_seq=b.plant_seq, pjt_no="OTHER")
        diff = make_wo(s, plan, "TW00000023", "P50", "배분", crew_seq=crew_of(s, "WC150-A").crew_seq)
        diff_seq = diff.wo_seq
    d = _issue(c, b, wo_seq=diff_seq)
    assert d.status_code == 409 and d.json()["code"] == "project_mismatch"  # ② 프로젝트·호기가 다르다
    with db() as s:
        t = make_tag(s, status="발행")  # 대조 전 식별표
        pre = t.tag_seq
    r = c.post(f"{B}/issues", json=_body(b, tag_seq=pre))
    assert r.status_code == 409 and r.json()["reasons"][:1] == ["Lot 대조 전(03)"]
    with db() as s:
        cancel = make_tag(s, recv="출고취소")
        cseq = cancel.tag_seq
    assert c.post(f"{B}/issues", json=_body(b, tag_seq=cseq)).json()["reasons"][:1] == ["출고취소된 Lot"]
    assert _issue(c, b, "1").status_code == 200  # 위 시도들은 아무것도 남기지 않았다
    with db() as s:
        assert s.scalar(select(cs.func.count()).select_from(WdConsIssue)) == 1


def test_self_issue_mark(db, pop_worker, pop_login):  # 5.6 규칙 ①: 반장이 자기에게 불출하는 것은 받되 본인 불출 표시
    b = build(db, pop_worker, dry=False)
    with db() as s:
        fw = s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == FOREMAN)).one()
        make_welder(s, fw, "T-F1")
    c = pop_login(FOREMAN)
    r = c.post(f"{B}/issues", json=_body(b, "1", worker_seq=fw, container_no=None))
    assert r.status_code == 200, r.text
    assert r.json()["issue"]["self_issue"] is True and "본인 불출" in r.json()["message"] and r.json()["issue"]["limit_at"] is None


def test_issue_permission_worker_cannot(db, pop_worker, pop_login):  # 8.2: WD.CONS.ISSUE는 FOREMAN·WELDENG. WORKER는 못 한다(건조 기록은 WORKER도)
    b = build(db, pop_worker)
    _ready(db, b)
    pop_worker("TW6104", groups=("WORKER",))
    w = pop_login("TW6104")
    r = _issue(w, b)
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert w.post(f"{B}/issues/1/return", json={"qty_returned": "1"}).status_code == 403
    assert w.post(f"{B}/issues/1/scrap", json={"reason": "x"}).status_code == 403
    assert w.get(f"{B}/issues").status_code == 200  # 조회는 로그인한 작업자면 된다
    d = w.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "꺼냄", "oven_no": "OV-151", "temp_c": 150})
    assert d.status_code == 200  # WD.CONS.DRY는 WORKER에게도 있다(_ready가 이미 오븐에 넣었으므로 꺼냄이 받아진다)


def test_scrap_and_other_crew(db, pop_worker, pop_login):  # 5.6 [폐기], 같은 작업반·공장만
    b = build(db, pop_worker, dry=False)
    c = pop_login(FOREMAN)
    seq = _issue(c, b, "3", container_no=None).json()["issue"]["issue_seq"]
    assert c.post(f"{B}/issues/{seq}/scrap", json={}).status_code == 422  # 사유★
    r = c.post(f"{B}/issues/{seq}/scrap", json={"qty_scrapped": "1", "reason": "습기"})
    assert r.status_code == 200 and r.json()["issue"]["status_name"] == "폐기" and r.json()["issue"]["qty_scrapped"] == "1"
    assert c.post(f"{B}/issues/{seq}/scrap", json={"reason": "x"}).status_code == 409
    assert c.post(f"{B}/issues/999999/scrap", json={"reason": "x"}).status_code == 404
    with db() as s:
        far = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=crew_of(s, "WC151-A").crew_seq, now=clock.now(), session=s)
        fseq = far.issue_seq
    assert c.post(f"{B}/issues/{fseq}/return", json={"qty_returned": "1"}).status_code == 403  # 다른 작업반의 불출


def test_over_limit_shown_and_return_forces_redry(db, pop_worker, pop_login):  # 7.7 노출 한도: 한도초과는 시각으로 읽고 반납은 재건조 필요가 켜진다
    b = build(db, pop_worker)
    _ready(db, b)
    c = pop_login(FOREMAN)
    seq = _issue(c, b, "2").json()["issue"]["issue_seq"]
    with db() as s:
        s.get(WdConsIssue, seq).limit_at = clock.now() - timedelta(minutes=5)
    row = c.get(f"{B}/issues", params={"open": "true"}).json()["rows"][0]
    assert row["status_name"] == "한도초과" and row["limit_min"] == 0
    r = c.post(f"{B}/issues/{seq}/return", json={"qty_returned": "2", "redry_needed": False})
    assert r.status_code == 200 and r.json()["issue"]["redry_needed"] is True and r.json()["issue"]["status_name"] == "반납"


def test_dry_record_pop(db, pop_worker, pop_login):  # 5.17 ⑤: P04-06 창에서 같은 기록. 건조는 hours로
    b = build(db, pop_worker)
    c = pop_login(FOREMAN)
    low = c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "건조", "oven_no": "OV-151", "temp_c": 250, "hours": 2})
    assert low.status_code == 422 and low.json()["code"] == "dry_condition"
    short = c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "건조", "oven_no": "OV-151", "temp_c": 310, "hours": "0.5"})
    assert short.status_code == 422
    assert c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "건조", "oven_no": "OV-151", "temp_c": 310}).status_code == 422  # 시간 없음
    ok = c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "건조", "oven_no": "OV-151", "temp_c": 310, "hours": 2})
    assert ok.status_code == 200, ok.text
    assert ok.json()["warnings"] == [] and ok.json()["tag"]["reasons"] == ["건조 안 됨 — 보관 오븐 투입 필요"]
    put = c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "act_kind": "보관투입", "oven_no": "OV-151", "temp_c": 150})
    assert put.status_code == 200 and put.json()["tag"]["ok"] is True
    with db() as s:
        rows = list(s.scalars(select(WdConsDry).where(WdConsDry.tag_seq == b.tag_seq).order_by(WdConsDry.dry_seq)))
        assert [r.redry_count for r in rows] == [0, 1] and all(r.term_seq == c.term_seq and r.by_worker for r in rows)
        assert rows[0].end_at - rows[0].start_at == timedelta(hours=2) and rows[0].plant_seq == c.plant_seq
    assert c.post(f"{B}/dry", json={"tag_seq": b.tag_seq, "oven_no": "OV", "temp_c": 1}).status_code == 422  # 동작 없음
    assert c.post(f"{B}/dry", json={"tag_seq": 999999, "act_kind": "건조", "oven_no": "OV", "temp_c": 300, "hours": 2}).status_code == 404
