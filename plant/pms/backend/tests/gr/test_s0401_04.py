"""04-01 게이트 리뷰, 04-02 게이트 상세(04-03 창 포함), 04-04 Gate 점검 현황 (04 5.1~5.4절, 8.1~8.3절): 정의·조회·건수 배지·권한(403)·상태(409)·입력(422)."""

import base64
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.gr import gate as G
from pms.modules.gr.models import GrCheck, GrCondition, GrGate
from pms.modules.pj.models import WbTask

from .gkit import D, build, synced


L = "/api/v1/pms/gr"
P1, P2, P4 = f"{L}/04-01", f"{L}/04-02", f"{L}/04-04"
NOW = datetime(2027, 1, 18, 9, 0)
TODAY = clock.today()


class P:
    def __init__(self, pjt_seq):
        self.pjt_seq = pjt_seq


def q(c, base, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(f"{base}/query", json=body)


def act(c, name, gate_seq, rows=None, **params):
    return c.post(f"{P2}/actions/{name}", json={"key": {"gate_seq": gate_seq}, "rows": rows or [], "params": params})


@pytest.fixture()
def world(db, make_user, monkeypatch):
    from pms.modules.wk import services as wk

    monkeypatch.setattr(wk, "wk_apply_actual", lambda s, **kw: {"ok": True, "req_seq": 1, "reason": None})
    # 게이트 시험은 산출물이 없는 WBS를 전제한다(필수 산출물 판정은 `test_deliv_required.py`가 본다)
    from pms.modules.gr import services as gr_services

    monkeypatch.setattr(gr_services, "deliv_required_check", lambda s, *, task_seqs: {})
    u = dict(pm=make_user("gspm", ["PM"], name="김도윤"), pmo=make_user("gspmo", ["PMO"], name="정민아"), dev=make_user("gsdev", ["GENERAL"]),
             out=make_user("gsout", ["GENERAL"]), pm2=make_user("gspm2", ["PM"]), par=make_user("gspar", ["PARTNER"], kind="협력업체"))
    with db() as s:
        p = build(s, "GS-1", pm=u["pm"], pmo=u["pmo"], members=(u["dev"],))
        g = synced(s, P(p.pjt_seq))
        o = build(s, "GS-2", pm=u["pm2"], pmo=u["pmo"])
        synced(s, P(o.pjt_seq))
        u.update(pjt=p.pjt_seq, other=o.pjt_seq, g={k: v.gate_seq for k, v in g.items()})
    return u


def fill_all(db, gate_seq):
    with db() as s:
        g = s.get(GrGate, gate_seq)
        G.recalc(s, g)
        for r in s.scalars(select(GrCheck).where(GrCheck.gate_seq == gate_seq, GrCheck.review_no == G.active_review_no(s, g))):
            r.result_cd = code("4003", "Pass")
        G.recalc(s, g)


# ---------------------------------------------------------------- 04-01


def test_5_1_def_names_badges_and_menu(world, login_as):
    """# 04 5.1·8.1: 이름·메뉴코드·건수 배지(통과·조건부·진행·대기 + 반려·스킵)·카드 열. 메뉴 잎이다. 협력업체는 이 메뉴가 없다(403)."""
    c = login_as("gsdev")
    d = c.get(f"{P1}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["buttons"]) == ("게이트 리뷰", "PIN05", ["query"])
    assert [b["label"] for b in d["badges"]] == ["통과", "조건부", "진행", "대기", "반려", "스킵"]
    assert d["badges"][1]["cond"]["status_cd"] == code("4001", "조건부통과")
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "GATE", "상태", "단계명", "단계 %", "날짜", "점", "평가 영역", "첨부", "지연·임박", "GR 블로커", "조건"]
    menu = c.get("/api/v1/pms/sy/menu").json()

    def leaves(n):
        return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]

    ids = {n.get("program_id") for m in menu["menu"] for n in leaves(m)}
    assert {"04-01", "04-04", "04-06"} <= ids or {"04-01", "04-04"} <= ids
    assert "04-02" not in ids
    assert login_as("gspar").get(f"{P1}/def").status_code == 403


def test_5_1_cards_in_stage_order_with_badges_and_filter(db, world, login_as):
    """# 04 5.1·4.6: STAGE 순서로 게이트 카드, 건수 배지, 상태 배지를 누르면 그 상태만, 승인 : (PMO 이름), 무효 게이트는 보이지 않는다."""
    with db() as s:
        g = s.get(GrGate, world["g"]["GR1"])
        g.status_cd, g.decided_on = code("4001", "통과"), D(2027, 1, 20)
        s.get(GrGate, world["g"]["GR3"]).is_void = True
        s.get(GrGate, world["g"]["GR2"]).status_cd = code("4001", "진행")
    c = login_as("gsdev")
    r = q(c, P1, {"pjt_seq": world["pjt"]}).json()
    assert r["head"]["approver_text"] == "승인 : 정민아 (PMO)"
    cards = r["sheets"]["cards"]["rows"]
    assert [x["gate_label"] for x in cards] == ["GR1 착수 검토", "GR2 설계 검토"] and cards[0]["card_date"] == "2027-01-20" and cards[0]["gate_no"] == 1
    assert cards[1]["status_text"] == "진행" and len(cards[1]["area_result"]) == 5
    assert r["badges"] == {"pass": 1, "cond": 0, "doing": 1, "wait": 0, "reject": 0, "skip": 0}
    only = q(c, P1, {"pjt_seq": world["pjt"], "status_cd": code("4001", "통과")}).json()["sheets"]["cards"]["rows"]
    assert [x["gate_label"] for x in only] == ["GR1 착수 검토"]
    j = c.post(f"{P1}/jump/open", json={"rows": [cards[0]]}).json()
    assert j == {"program_id": "04-02", "key": {"gate_seq": world["g"]["GR1"]}}


def test_8_2_cards_forbidden_for_invisible_project_and_required_project(world, login_as):
    """# 04 8.2: 못 보는 프로젝트는 403, 프로젝트 조건이 없으면 422(필수 조회조건)."""
    c = login_as("gsout")
    assert q(c, P1, {"pjt_seq": world["pjt"]}).status_code == 403
    assert q(login_as("gsdev"), P1).status_code == 422


def test_5_1_delay_and_soon_labels_and_report_icon(db, world, login_as):
    """# 04 5.1·7.4: `지연 n일`(빨강)·`D-n`(심사 임박 이내), GR 블로커 수, 조건 `n/m 이행`."""
    from pms.modules.gr import issue as iss
    with clock.freeze(NOW), db() as s:
        s.get(WbTask, s.get(GrGate, world["g"]["GR1"]).gate_task_seq).plan_to = D(2027, 1, 15)
        s.get(WbTask, s.get(GrGate, world["g"]["GR2"]).gate_task_seq).plan_to = D(2027, 1, 22)
        iss.create(s, pjt_seq=world["pjt"], title="막음", type_cd="품질 문제", raised_by=world["pm"], action_user_seq=world["dev"], is_gr_blocker=True,
                   blocker_gate_seq=world["g"]["GR2"])
        g3 = s.get(GrGate, world["g"]["GR3"])
        g3.status_cd = code("4001", "조건부통과")
        s.add_all([GrCondition(gate_seq=g3.gate_seq, review_no=1, cond_text="a", status_cd=code("4006", "확인")),
                   GrCondition(gate_seq=g3.gate_seq, review_no=1, cond_text="b", status_cd=code("4006", "미이행"))])
    with clock.freeze(NOW):
        cards = q(login_as("gsdev"), P1, {"pjt_seq": world["pjt"]}).json()["sheets"]["cards"]["rows"]
    assert [(x["delay_text"], x["blocker_count"], x["cond_text"]) for x in cards] == [("지연 3일", 0, ""), ("D-4", 1, ""), ("", 0, "조건 1/2 이행")]


# ---------------------------------------------------------------- 04-02


def test_5_2_detail_def_head_and_tabs(db, world, login_as):
    """# 04 5.2·8.1: 머리·탭 셋(PSO는 2차)·버튼. 열은 설계서 글자 그대로. 04-02는 메뉴에 없고 04-01·04-04 중 하나만 있어도 열린다."""
    c = login_as("gsdev")
    d = c.get(f"{P2}/def").json()["def"]
    assert d["name"] == "게이트 상세" and [t["label"] for t in d["tabs"]] == ["Gate 점검 현황", "심사 이력", "조건"]
    assert not any("PSO" in t["label"] for t in d["tabs"])
    sheets = {s["id"]: s for s in d["sheets"]}
    assert [x["label"] for x in sheets["tasks"]["columns"] if not x.get("hidden")] == [
        "작업명", "호기", "계획 종료일", "담당자", "실적 종료일", "상태", "산출물", "등록 산출물", "점검 기준", "의견", "제안", "결과", "점검", "첨부"]
    assert [x["label"] for x in sheets["reviews"]["columns"] if not x.get("hidden")][:6] == ["GR 단계", "차수", "진행상태", "승인요청일", "요청자", "판정일"]


def test_5_2_query_head_rows_and_sync(db, world, login_as):
    """# 04 5.2 규칙 2: 열 때 점검 대상 작업 행을 02와 맞추고 체크리스트와 함께 보인다. 머리: 게이트 명·PM·계획 종료일·상태·대기/완료·점검 현황."""
    c = login_as("gspm")
    r = q(c, P2, key={"gate_seq": world["g"]["GR1"]}).json()
    h = r["head"]
    assert h["gate_label"] == "GR1 착수 검토 (게이트 시험 GS-1)" and (h["pm_name"], h["plan_to"], h["status_text"], h["wait_cnt"], h["done_cnt"]) == ("김도윤", "2027-01-25", "진행", 6, 0)
    assert h["check_text"] == "Pass 0 · Partial 0 · Fail 0 · 미점검 6 (0%)" and h["approver_name"] == "정민아"
    assert [x["task_label"] for x in r["sheets"]["tasks"]["rows"]] == ["101 착수 주요 작업"] and r["sheets"]["tasks"]["rows"][0]["status_text"] == "시작전"
    assert len(r["sheets"]["checks"]["rows"]) == 5 and r["sheets"]["checks"]["rows"][0]["is_required"] is True
    assert set(h["can_actions"].split(",")) == {"request", "save"}
    assert q(login_as("gsout"), P2, key={"gate_seq": world["g"]["GR1"]}).status_code == 403
    assert q(c, P2, key={"gate_seq": 424242}).status_code == 404


def test_5_2_save_results_rights_and_counts(db, world, login_as):
    """# 04 5.2 규칙 1·3: 저장하면 결과·의견이 들어가고 건수·진행률이 다시 계산된다. 팀원(점검자 아님)은 403, 끝난 게이트는 409, 잘못된 결과 코드는 422."""
    c = login_as("gspm")
    r = q(c, P2, key={"gate_seq": world["g"]["GR1"]}).json()
    row = r["sheets"]["checks"]["rows"][0]
    head = {"gate_seq": world["g"]["GR1"], "updated_at": r["head"]["updated_at"], "overall_opinion": "종합"}
    ok = c.post(f"{P2}/save", json={"head": head, "sheets": {"checks": [{**row, "_state": "U", "result_cd": code("4003", "Pass"), "opinion": "확인"}]}})
    assert ok.status_code == 200, ok.text
    h = q(c, P2, key={"gate_seq": world["g"]["GR1"]}).json()["head"]
    assert (h["done_cnt"], h["wait_cnt"], h["progress"], h["overall_opinion"]) == (1, 5, 16, "종합")
    bad = c.post(f"{P2}/save", json={"head": {"gate_seq": world["g"]["GR1"]}, "sheets": {"checks": [{**row, "_state": "U", "result_cd": "1234567"}]}})
    assert bad.status_code == 422
    assert login_as("gsdev").post(f"{P2}/save", json={"head": {"gate_seq": world["g"]["GR1"]}, "sheets": {"checks": [{**row, "_state": "U", "result_cd": code("4003", "Fail")}]}}).status_code == 403
    with db() as s:
        s.get(GrGate, world["g"]["GR1"]).status_cd = code("4001", "통과")
    assert c.post(f"{P2}/save", json={"head": {"gate_seq": world["g"]["GR1"]}, "sheets": {"checks": [{**row, "_state": "U", "result_cd": code("4003", "Fail")}]}}).status_code == 409


def test_5_2_add_and_delete_item_via_sheet(db, world, login_as):
    """# 04 5.2: 항목 추가(PM, 필수 아님)·삭제(필수 아닌 항목만)."""
    c = login_as("gspm")
    gk = world["g"]["GR1"]
    r = c.post(f"{P2}/save", json={"head": {"gate_seq": gk}, "sheets": {"checks": [{"_state": "A", "area_cd": code("4004", "품질"), "item_name": "추가 점검", "criteria": "기준"}]}})
    assert r.status_code == 200, r.text
    rows = q(c, P2, key={"gate_seq": gk}).json()["sheets"]["checks"]["rows"]
    mine = [x for x in rows if x["is_user_added"]]
    assert len(rows) == 6 and mine[0]["item_name"] == "추가 점검"
    required = next(x for x in rows if x["is_required"])
    assert c.post(f"{P2}/save", json={"head": {"gate_seq": gk}, "sheets": {"checks": [{**required, "_state": "D"}]}}).status_code == 409
    assert c.post(f"{P2}/save", json={"head": {"gate_seq": gk}, "sheets": {"checks": [{**mine[0], "_state": "D"}]}}).status_code == 200


def test_5_3_request_approve_flow_via_actions(db, world, login_as):
    """# 04 5.3: 심사 요청 창(PM, 요청 의견 필수) → 판정 창(승인자) → 통과. 권한 403·상태 409·입력 422. 심사 이력·처리 이력 탭에 남는다."""
    gk = world["g"]["GR1"]
    q(login_as("gspm"), P2, key={"gate_seq": gk})
    fill_all(db, gk)
    pm, pmo, dev = login_as("gspm"), login_as("gspmo"), login_as("gsdev")
    assert act(dev, "request", gk, req_opinion="x").status_code == 403
    assert act(pmo, "request", gk, req_opinion="x").status_code == 403
    assert act(pm, "request", gk).status_code == 422
    r = act(pm, "request", gk, req_opinion="요청합니다")
    assert r.status_code == 200 and "1차 심사를 요청" in r.json()["message"] and "심사 보고서 없음" in r.json()["message"]
    assert act(pm, "request", gk, req_opinion="또").status_code == 409
    head = q(pmo, P2, key={"gate_seq": gk}).json()["head"]
    assert head["status_text"] == "진행 · 심사중" and set(head["can_actions"].split(",")) >= {"approve", "prefill_conds", "save"} and "request" not in head["can_actions"]
    assert act(pm, "approve", gk, decision="통과", decided_on="2027-01-18").status_code == 403
    assert act(pmo, "approve", gk, decision="통과").status_code == 422  # 판정일 필수가 아니라 값 없음 → 기본 today가 아니므로 필수
    assert act(pmo, "approve", gk, decision="반려", decided_on=TODAY.isoformat(), opinion="").status_code in (422, 409)
    if True:
        ok = act(pmo, "approve", gk, decision="통과", decided_on=TODAY.isoformat(), opinion="좋습니다")
    assert ok.status_code == 200, ok.text
    r = q(pm, P2, key={"gate_seq": gk}).json()
    assert r["head"]["status_text"] == "통과" and r["head"]["act_to"] == TODAY.isoformat()
    assert [(x["review_no"], x["status_cd_nm"]) for x in r["sheets"]["reviews"]["rows"]] == [(1, "통과")]
    assert [x["action"] for x in r["sheets"]["gate_hist"]["rows"]][-2:] == ["심사 요청", "통과"]
    assert len(r["sheets"]["review_checks"]["rows"]) == 6


def test_5_3_withdraw_skip_and_conditions_via_screen(db, world, login_as):
    """# 04 5.3: 회수(PM)·스킵(승인자, 사유 필수)·조건 시트 저장 → 조건부통과 → 이행 보고(담당) → 확인(PM)."""
    gk, g2 = world["g"]["GR1"], world["g"]["GR2"]
    pm, pmo, dev = login_as("gspm"), login_as("gspmo"), login_as("gsdev")
    q(pm, P2, key={"gate_seq": gk})
    fill_all(db, gk)
    assert act(pm, "request", gk, req_opinion="요청").status_code == 200
    assert act(pmo, "skip", gk, reason="사유").status_code == 409  # 심사중
    assert act(pmo, "withdraw", gk).status_code == 403
    assert act(pm, "withdraw", gk).status_code == 200
    assert act(pmo, "skip", gk).status_code == 422
    assert act(pm, "skip", gk, reason="사유").status_code == 403
    assert act(pmo, "skip", g2, reason="사유").status_code == 409  # 대기 게이트
    assert act(pm, "request", gk, req_opinion="재요청").status_code == 200
    row = {"_state": "A", "cond_text": "도면 보완", "owner_user_seq": world["dev"], "due_date": "2027-02-10"}
    assert pm.post(f"{P2}/save", json={"head": {"gate_seq": gk}, "sheets": {"conds": [row]}}).status_code == 403
    sv = pmo.post(f"{P2}/save", json={"head": {"gate_seq": gk}, "sheets": {"conds": [row]}})
    assert sv.status_code == 200, sv.text
    if True:
        assert act(pmo, "approve", gk, decision="조건부통과", decided_on=TODAY.isoformat(), opinion="조건").status_code == 200
    conds = q(pm, P2, key={"gate_seq": gk}).json()["sheets"]["conds"]["rows"]
    assert [(x["cond_text"], x["status_cd_nm"], x["is_draft"]) for x in conds] == [("도면 보완", "미이행", False)]
    c = conds[0]
    assert act(pm, "cond_report", gk, rows=[c], done_text="함").status_code == 403
    assert act(dev, "cond_report", gk, rows=[c], done_text="완료").status_code == 200
    assert act(dev, "cond_confirm", gk, rows=[c]).status_code == 403
    assert act(pm, "cond_confirm", gk, rows=[c]).status_code == 200
    assert q(pm, P2, key={"gate_seq": gk}).json()["sheets"]["conds"]["rows"][0]["status_cd_nm"] == "확인"
    assert act(pm, "cond_confirm", gk, rows=[c]).status_code == 409


def test_4_5_report_upload_download_and_lock(db, world, login_as, tmp_path):
    """# 04 4.5·5.2: [올리기] — 게이트 작업의 산출물 글(없으면 만든다)에 파일·새 버전. 심사중에는 잠긴다(409). 팀원은 못 올린다(403). 내려받기."""
    from pms.modules.sy.services import set_config
    with db() as s:
        set_config("dv.store_root", str(tmp_path / "files"), session=s)
    gk = world["g"]["GR1"]
    pm, dev = login_as("gspm"), login_as("gsdev")
    data = base64.b64encode(b"%PDF-1 report").decode()
    assert act(dev, "report_upload", gk, file_name="r.pdf", file_data=data).status_code == 403
    assert act(pm, "report_upload", gk, file_name="r.exe", file_data=data).status_code == 422
    assert act(pm, "report_upload", gk, file_name="r.pdf", file_data="***").status_code == 422
    assert act(pm, "report_upload", gk, file_name="r.pdf", file_data=data).status_code == 200
    assert act(pm, "report_upload", gk, file_name="r2.pdf", file_data=data).status_code == 200
    h = q(pm, P2, key={"gate_seq": gk}).json()["head"]
    assert (h["report_text"], h["report_ver"], h["report_by"]) == ("r2.pdf", "v2", "김도윤")
    dl = act(dev, "report_download", gk)
    assert dl.status_code == 200 and base64.b64decode(dl.json()["result"]["data_b64"]) == b"%PDF-1 report"
    with db() as s:
        from pms.modules.gr.models import DvDoc
        d = s.scalars(select(DvDoc).where(DvDoc.gate_seq == gk)).one()
        assert d.task_seq == s.get(GrGate, gk).gate_task_seq and s.get(GrGate, gk).report_doc_seq == d.doc_seq
    fill_all(db, gk)
    assert act(pm, "request", gk, req_opinion="요청").status_code == 200
    assert act(pm, "report_upload", gk, file_name="r3.pdf", file_data=data).status_code == 409


# ---------------------------------------------------------------- 04-04


def test_5_4_list_filters_default_range_badges_and_visibility(db, world, login_as):
    """# 04 5.4·8.2: 전 프로젝트 게이트 목록(`visible_projects`), 계획일 기본 −30~+60일, 지연 큰 순 정렬, 배지(대기·진행·심사중·반려·조건부·통과·스킵·지연),
    게이트·PM·`내 승인만`·`지연·임박만` 조건."""
    with clock.freeze(NOW), db() as s:
        s.get(WbTask, s.get(GrGate, world["g"]["GR1"]).gate_task_seq).plan_to = D(2027, 1, 10)   # 지연 8
        s.get(WbTask, s.get(GrGate, world["g"]["GR2"]).gate_task_seq).plan_to = D(2027, 1, 28)
        s.get(WbTask, s.get(GrGate, world["g"]["GR3"]).gate_task_seq).plan_to = D(2027, 9, 1)    # 기본 기간 밖
        s.get(GrGate, world["g"]["GR1"]).in_review = True
    d = login_as("gsdev").get(f"{P4}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("Gate 점검 현황", "MFG01")
    assert [b["label"] for b in d["badges"]] == ["대기", "진행", "심사중", "반려", "조건부", "통과", "스킵", "지연"]
    with clock.freeze(NOW):
        r = q(login_as("gsdev"), P4).json()
        rows = r["sheets"]["sheet1"]["rows"]
        mine = [x for x in rows if x["pjt_seq"] == world["pjt"]]
        assert [x["gate_label"] for x in mine] == ["GR1 착수 검토", "GR2 설계 검토"]  # 지연 큰 순, GR3은 기간 밖
        assert (mine[0]["delay_text"], mine[0]["status_text"], mine[0]["pm_name"], mine[0]["approver_name"]) == ("지연 8일", "진행 · 심사중", "김도윤", "정민아")
        assert all(x["pjt_seq"] != world["other"] for x in rows)  # 참여하지 않은 프로젝트는 안 보인다
        assert r["badges"]["review"] == 1 and r["badges"]["delay"] >= 1
        assert [x["gate_label"] for x in q(login_as("gsdev"), P4, {"gate_code": "GR2", "pjt_seq": world["pjt"]}).json()["sheets"]["sheet1"]["rows"]] == ["GR2 설계 검토"]
        by_pmo = {x["pjt_seq"] for x in q(login_as("gspmo"), P4, {"mine": True}).json()["sheets"]["sheet1"]["rows"]}
        assert world["pjt"] in by_pmo and world["other"] in by_pmo  # PMO는 전사 범위, 두 프로젝트의 승인자
        assert q(login_as("gspm2"), P4, {"mine": True}).json()["sheets"]["sheet1"]["rows"] == []
        rv = q(login_as("gsdev"), P4, {"view": "review"}).json()["sheets"]["sheet1"]["rows"]
        assert [x["gate_label"] for x in rv] == ["GR1 착수 검토"]
        assert [x["gate_label"] for x in q(login_as("gspmo"), P4, {"pjt_seq": world["pjt"], "plan_from": "2027-09-01", "plan_to": "2027-09-02"}).json()["sheets"]["sheet1"]["rows"]] == ["GR3 조달 점검"]
    j = login_as("gsdev").post(f"{P4}/jump/open", json={"rows": [mine[0]]}).json()
    assert j["program_id"] == "04-02" and j["key"]["gate_seq"] == mine[0]["gate_seq"]
    assert login_as("gspar").get(f"{P4}/def").status_code == 403


def test_5_4_excel_checks_secret_projects(db, world, login_as):
    """# 04 5.4·개요 3.1: 엑셀은 01 `check_excel_download`를 거친다(사내 등급 프로젝트는 그대로 내려받는다)."""
    r = login_as("gspm").get(f"{P4}/excel", params={"pjt_seq": world["pjt"]})
    assert r.status_code == 200 and r.content[:2] == b"PK"
