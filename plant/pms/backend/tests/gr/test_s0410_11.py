"""04-10 리스크, 04-11 리스크 등록·상세 (04 5.9·5.10절, 7.6절, 8.1·8.3절): 정의·목록·매트릭스·카드·규칙(403·409·422)."""

import base64
from datetime import timedelta

import pytest

from plant_common import clock
from plant_common.codes import code

from pms.modules.gr import risk as risk_mod

from pms.modules.gr.models import RkRisk

from .grkit import bump, items, join, mkgates, mkproj, mktask

L = "/api/v1/pms/gr"
P10, P11 = f"{L}/04-10", f"{L}/04-11"
TODAY = clock.today()


def q(c, base, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(f"{base}/query", json=body)


def rows(r, sheet="risks"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


def act(c, action, risk_seq, **params):
    return c.post(f"{P11}/actions/{action}", json={"key": {"risk_seq": risk_seq}, "params": params})


@pytest.fixture()
def world(db, make_user):
    u = dict(pm=make_user("gtpm", ["PM"]), pmo=make_user("gtpmo", ["PMO"]), dev=make_user("gtdev", ["GENERAL"]), dev2=make_user("gtdev2", ["GENERAL"]),
             out=make_user("gtout", ["GENERAL"]))
    with db() as s:
        p = mkproj(s, "GT-1", pm=u["pm"], pmo=u["pmo"], name="청솔 시험")
        join(s, p, u["dev"], "팀원")
        join(s, p, u["dev2"], "팀원")
        mkgates(s, p)
        t = mktask(s, p, "고압 헤더 구매", stage="조달", assignee=u["dev"], disp_id=5)
        u.update(pjt=p.pjt_seq, task=t.task_seq)
    return u


def mk(db, w, **kw):
    v = dict(class_cd="일정", title="가공 협력사 한 곳에 의존", prob=2, impact=3, response_cd="완화", owner_user_seq=w["dev"], due_date=TODAY + timedelta(days=10))
    user = kw.pop("user", w["pm"])
    v.update(kw)
    with db() as s:
        return risk_mod.create(s, user_seq=user, pjt_seq=w["pjt"], values=v)["risk_seq"]


def new_head(w, **kw):
    h = {"_state": "A", "pjt_seq": w["pjt"], "class_cd": code("4021", "일정"), "title": "새 리스크", "prob": 2, "impact": 3, "response_cd": code("4023", "완화"),
         "owner_user_seq": w["dev"], "due_date": (TODAY + timedelta(days=10)).isoformat()}
    h.update(kw)
    return h


# ---------------------------------------------------------------- 정의


def test_5_9_def_04_10_and_04_11(world, login_as):
    """# 04 5.9·5.10·8.1: 이름·메뉴코드·조건·카드·열 이름은 설계서 글자 그대로. `PIN10`은 일반도 연다. 04-11은 메뉴에 잎으로 보이지 않는다."""
    c = login_as("gtdev")
    d = c.get(f"{P10}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("리스크", "PIN10")
    assert [f["label"] for f in d["cond"]] == ["프로젝트", "해결된 리스크도 보기"]
    assert [b["label"] for b in d["badges"]] == ["주의 필요", "관리중", "해결", "이슈 전환"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == ["ID", "분류", "리스크", "전사 공유", "식별 작업", "발생 · 영향", "위험도", "대처",
                                                                                      "담당", "대응 기한", "상태", "이슈 보기"]
    assert [f["label"] for f in d["sheets"][1]["columns"]] == ["발생가능성", "영향정도", "건수", "등급", "위험도"]
    d11 = c.get(f"{P11}/def").json()["def"]
    labels = [f["label"] for f in d11["head"]["fields"] if not f.get("hidden")]
    assert labels[:3] == ["ID", "프로젝트", "분류"] and {"리스크", "리스크 내용", "발생 조건", "식별 작업", "발생가능성", "영향정도", "위험도", "대처", "대응 계획", "담당",
                                                      "대응 기한", "전사 공유", "식별일", "식별자", "상태", "해결일", "해결 내용"} <= set(labels)
    assert {a["id"] for a in d11["actions"]} >= {"to_issue", "resolve", "reopen"}
    menu = c.get("/api/v1/pms/sy/menu").json()

    def leaves(n):
        return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]

    ids = {n.get("program_id") for m in menu["menu"] for n in leaves(m)}
    assert "04-10" in ids and "04-11" not in ids


# ---------------------------------------------------------------- 04-10


def test_5_9_project_required_and_visibility(db, world, login_as):
    """# 04 5.9·8.2: 프로젝트 필수(422), 못 보는 프로젝트 403. 목록은 그 프로젝트의 리스크만."""
    mk(db, world)
    assert q(login_as("gtdev"), P10).status_code == 422
    assert q(login_as("gtout"), P10, {"pjt_seq": world["pjt"]}).status_code == 403
    assert len(rows(q(login_as("gtdev"), P10, {"pjt_seq": world["pjt"]}))) == 1


def test_5_9_matrix_sheet_and_cards_exclude_resolved(db, world, login_as):
    """# 04 5.9·7.6: 응답에 매트릭스(9칸: 발생가능성·영향정도·건수·등급)와 요약 카드 건수가 함께 온다. 매트릭스는 해결을 뺀다, 조회조건과 상관없다."""
    mk(db, world, prob=2, impact=3)  # 6 주의 필요
    mk(db, world, prob=3, impact=2)  # 6 주의 필요
    mk(db, world, prob=2, impact=2)  # 4
    done = mk(db, world, prob=1, impact=2)  # 해결
    conv = mk(db, world, prob=3, impact=3)  # 이슈 전환
    with db() as s:
        risk_mod.resolve(s, risk_seq=done, user_seq=world["pm"], resolve_text="x")
        risk_mod.to_issue(s, risk_seq=conv, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="긴급", title="t", action_user_seq=world["dev"], want_date=TODAY + timedelta(days=3)))
    r = q(login_as("gtdev"), P10, {"pjt_seq": world["pjt"]})
    assert r.json()["badges"] == {"attention": 2, "managing": 3, "resolved": 1, "to_issue": 1}
    m = rows(r, "matrix")
    assert len(m) == 9 and sum(x["count"] for x in m) == 4
    cell = {(x["prob"], x["impact"]): x for x in m}
    assert cell[(2, 3)]["count"] == 1 and cell[(2, 3)]["grade"] == "높음" and cell[(2, 3)]["score"] == 6
    assert cell[(1, 2)]["count"] == 0 and cell[(2, 2)]["grade"] == "중간" and cell[(1, 1)]["grade"] == "낮음"
    assert r.json()["head"]["pjt_nm"] == "청솔 시험"
    only = q(login_as("gtdev"), P10, {"pjt_seq": world["pjt"], "prob": 2, "impact": 3})  # 칸을 누르면 목록만 걸러지고 매트릭스는 그대로
    assert len(rows(only)) == 1 and sum(x["count"] for x in rows(only, "matrix")) == 4


def test_5_9_default_sort_hide_resolved_and_card_filters(db, world, login_as):
    """# 04 5.9: 기본 정렬은 상태(관리 → 이슈 → 해결) → 위험도 큰 순 → 대응 기한. `해결된 리스크도 보기`는 기본 꺼짐, 카드를 누르면(조건 덮기) 걸러진다."""
    late = mk(db, world, title="b 6 늦음", prob=2, impact=3, due_date=TODAY + timedelta(days=20))
    soon = mk(db, world, title="a 6 빠름", prob=3, impact=2, due_date=TODAY + timedelta(days=2))
    big = mk(db, world, title="c 9", prob=3, impact=3)
    low = mk(db, world, title="d 2", prob=1, impact=2)
    done = mk(db, world, title="e 해결", prob=3, impact=3)
    conv = mk(db, world, title="f 전환", prob=3, impact=3)
    with db() as s:
        risk_mod.resolve(s, risk_seq=done, user_seq=world["pm"], resolve_text="x")
        risk_mod.to_issue(s, risk_seq=conv, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="긴급", title="t", action_user_seq=world["dev"], want_date=TODAY + timedelta(days=3)))
    c = login_as("gtdev")
    c0 = {"pjt_seq": world["pjt"]}
    assert [x["risk_seq"] for x in rows(q(c, P10, c0))] == [big, soon, late, low, conv]  # 관리(9, 6 빠름, 6 늦음, 2) → 이슈. 해결은 빠진다
    assert rows(q(c, P10, {**c0, "include_resolved": True}))[-1]["risk_seq"] == done
    cards = {b["id"]: b["cond"] for b in c.get(f"{P10}/def").json()["def"]["badges"]}
    assert [x["risk_seq"] for x in rows(q(c, P10, {**c0, **cards["attention"]}))] == [big, soon, late]
    assert [x["risk_seq"] for x in rows(q(c, P10, {**c0, **cards["resolved"]}))] == [done]
    assert [x["risk_seq"] for x in rows(q(c, P10, {**c0, **cards["to_issue"]}))] == [conv]
    assert len(rows(q(c, P10, {**c0, **cards["managing"]}))) == 4


def test_5_9_row_values_and_jumps(db, world, login_as):
    """# 04 5.9 열: 발생·영향은 상/중/하, 식별 작업은 STAGE 이름, 대응 기한이 지났고 관리면 overdue, 이슈면 `이슈 보기` ID, 전사 공유 표시. Jump는 04-11·04-09."""
    a = mk(db, world, task_seq=world["task"], due_date=TODAY - timedelta(days=1), is_shared=True, user=world["pmo"])
    b = mk(db, world, prob=3, impact=3)
    with db() as s:
        i = risk_mod.to_issue(s, risk_seq=b, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="긴급", title="t", action_user_seq=world["dev"], want_date=TODAY + timedelta(days=3)))
    c = login_as("gtpm")
    rs = {x["risk_seq"]: x for x in rows(q(c, P10, {"pjt_seq": world["pjt"]}))}
    r = rs[a]
    assert (r["risk_label"], r["prob_impact"], r["score"], r["stage_name"], r["owner_name"], r["is_shared"], r["overdue"], r["is_attention"]) == \
        ("R-001", "중 · 상", 6, "조달", "gtdev님", True, True, True)
    assert rs[b]["issue_label"] == "I-001" and rs[b]["overdue"] is False and rs[b]["status_cd_nm"] == "이슈"
    assert c.post(f"{P10}/jump/open", json={"rows": [r]}).json() == {"program_id": "04-11", "key": {"risk_seq": a}}
    assert c.post(f"{P10}/jump/open_issue", json={"rows": [rs[b]]}).json() == {"program_id": "04-09", "key": {"issue_seq": i["issue_seq"]}}
    assert c.post(f"{P10}/jump/open_issue", json={"rows": [r]}).status_code == 422
    assert c.post(f"{P10}/jump/open", json={"rows": []}).status_code == 422


def test_5_9_new_jump_fills_project_and_checks_rk_edit(db, world, login_as):
    """# 04 5.9·8.3 `RK_EDIT`: [리스크 등록]은 프로젝트가 채워진 채로 04-11을 연다. 프로젝트가 없으면 422, 못 보는 프로젝트는 403."""
    j = login_as("gtdev").post(f"{P10}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).json()
    assert j["program_id"] == "04-11" and j["init"]["head"]["pjt_seq"] == world["pjt"] and j["init"]["head"]["pjt_nm"] == "청솔 시험"
    assert login_as("gtdev").post(f"{P10}/jump/new", json={"rows": []}).status_code == 422
    assert login_as("gtout").post(f"{P10}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).status_code == 403


def test_5_9_excel_goes_through_01_check(db, world, login_as):
    """# 04 5.9·01 7.4: 엑셀 검사를 거친다. 사내 프로젝트는 내려받고, 대외비 프로젝트 행이 있으면 사유를 요구한다."""
    mk(db, world)
    c = login_as("gtpm")
    assert c.get(f"{P10}/excel", params={"pjt_seq": world["pjt"]}).status_code == 200
    with db() as s:
        sec = mkproj(s, "GT-SEC", pm=world["pm"], grade="대외비")
        join(s, s.get(type(sec), sec.pjt_seq), world["dev"], "팀원")
        risk_mod.create(s, user_seq=world["pm"], pjt_seq=sec.pjt_seq, values=dict(class_cd="일정", title="비밀", prob=1, impact=1, response_cd="수용", owner_user_seq=world["dev"], due_date=TODAY))
        sp = sec.pjt_seq
    r = c.get(f"{P10}/excel", params={"pjt_seq": sp})
    assert r.status_code == 409 and r.json()["code"] == "reason_required"


# ---------------------------------------------------------------- 04-11


def test_5_10_register_required_fields_and_computed_score(db, world, login_as):
    """# 04 5.10: 분류·리스크·발생가능성·영향정도·대처·담당·대응 기한이 필수(422). 위험도는 서버가 계산하고, 식별일·식별자는 지금. 프로젝트 `RK_EDIT`이 없으면 403."""
    c = login_as("gtdev")
    for f in ("pjt_seq", "class_cd", "title", "prob", "impact", "response_cd", "owner_user_seq", "due_date"):
        h = new_head(world)
        del h[f]
        r = c.post(f"{P11}/save", json={"head": h, "sheets": {}})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == f, f
    r = c.post(f"{P11}/save", json={"head": new_head(world, score=1), "sheets": {}})  # 읽기 전용 위험도는 믿지 않는다
    assert r.status_code == 200, r.text
    h = q(c, P11, key=r.json()["key"]).json()["head"]
    assert (h["risk_label"], h["score"], h["status_cd_nm"], h["identified_by_name"], h["identified_on"]) == ("R-001", 6, "관리", "gtdev님", TODAY.isoformat())
    assert h["status_text"] == "현재 상태는 관리 입니다." and h["owner_user_nm"] == "gtdev님" and h["pjt_nm"] == "청솔 시험"
    assert login_as("gtout").post(f"{P11}/save", json={"head": new_head(world), "sheets": {}}).status_code == 403
    assert c.post(f"{P11}/save", json={"head": new_head(world, owner_user_seq=world["out"]), "sheets": {}}).status_code == 422  # 담당은 팀원
    assert c.post(f"{P11}/save", json={"head": new_head(world, is_shared=True), "sheets": {}}).status_code == 403  # 전사 공유는 PM·PMO


def test_5_10_detail_buttons_by_state_and_person(db, world, login_as):
    """# 04 5.10 버튼: 머리의 `can_actions` — 관리일 때 PM·담당은 이슈 전환·해결, 해결이면 PM만 다시 열기, 삭제는 식별자·PM(전환 이력 없을 때). 남은 사람은 저장 없음."""
    a = mk(db, world, user=world["dev2"])  # 식별자 dev2, 담당 dev
    can = lambda who: set(filter(None, q(login_as(who), P11, key={"risk_seq": a}).json()["head"]["can_actions"].split(",")))
    assert can("gtpm") == {"save", "to_issue", "resolve", "delete"}
    assert can("gtdev") == {"save", "to_issue", "resolve"}  # 담당
    assert can("gtdev2") == {"save", "delete"}  # 식별자
    assert can("gtpmo") == set()
    assert q(login_as("gtout"), P11, key={"risk_seq": a}).status_code == 403
    assert q(login_as("gtpm"), P11, key={"risk_seq": 99999}).status_code == 404
    assert q(login_as("gtpm"), P11).json()["head"] is None
    assert act(login_as("gtpm"), "resolve", a, resolve_text="해소").status_code == 200
    assert can("gtpm") == {"save", "reopen"} and can("gtdev") == {"save"}  # 해결된 리스크는 삭제할 수 없다


def test_5_10_save_reassess_stale_and_history_tab(db, world, login_as):
    """# 04 5.10·4.4: 재평가(발생·영향·대처)는 PM·담당만(403), 낡은 화면의 저장은 409, 바뀌면 재평가 이력 탭에 한 줄. 식별자는 그 밖의 칸만 고친다."""
    a = mk(db, world, user=world["dev2"], prob=1, impact=2)
    dev, dev2, pm = login_as("gtdev"), login_as("gtdev2"), login_as("gtpm")
    h = q(pm, P11, key={"risk_seq": a}).json()["head"]
    assert dev2.post(f"{P11}/save", json={"head": {**h, "prob": 3}, "sheets": {}}).status_code == 403
    assert dev2.post(f"{P11}/save", json={"head": {**h, "response_plan": "분할 발주"}, "sheets": {}}).status_code == 200
    bump(db, RkRisk, a)  # 같은 초 안의 저장은 시각이 같아 보이므로 낡은 화면을 확실히 만든다
    assert dev.post(f"{P11}/save", json={"head": {**h, "prob": 3}, "sheets": {}}).status_code == 409  # h는 낡았다
    h = q(pm, P11, key={"risk_seq": a}).json()["head"]
    assert h["response_plan"] == "분할 발주"
    assert dev.post(f"{P11}/save", json={"head": {**h, "prob": 3, "impact": 3}, "sheets": {}}).status_code == 200
    d = q(pm, P11, key={"risk_seq": a}).json()
    assert d["head"]["score"] == 9
    assert [(x["action"], x["prob"], x["impact"], x["score"], x["acted_by_name"]) for x in d["sheets"]["hist"]["rows"]] == [("등록", 1, 2, 2, "gtdev2님"), ("재평가", 3, 3, 9, "gtdev님")]
    with db() as s:
        assert len(items(s, "RK-01")) == 1  # 주의 필요 진입
    assert pm.post(f"{P11}/save", json={"head": {**d["head"], "pjt_seq": 999}, "sheets": {}}).status_code in (409, 422, 403)


def test_5_10_to_issue_window_defaults_and_effects(db, world, login_as):
    """# 04 5.10: [이슈 전환] 창의 기본값 — 분류 일정이면 `일정 지연`, 위험도 6이면 M, 제목 = 리스크 제목, 내용 = 리스크 내용 + 발생 조건, 조치자 = 담당. 창에서 비운 칸은 기본값.
    전환하면 리스크는 `이슈`가 되고 04-09로 열린다. 관리가 아니면 409, 남이 하면 403."""
    a = mk(db, world, content="납기 지연 우려", trigger_text="소재 입고 지연 통보", prob=2, impact=3)
    c, dev2 = login_as("gtpm"), login_as("gtdev2")
    h = q(c, P11, key={"risk_seq": a}).json()["head"]
    assert (h["dflt_type_cd"], h["dflt_severity_cd"], h["dflt_title"], h["dflt_action_user_seq"]) == (code("4012", "일정 지연"), code("4013", "중요"), "가공 협력사 한 곳에 의존", world["dev"])
    assert h["dflt_content"] == "납기 지연 우려\n발생 조건: 소재 입고 지연 통보"
    assert act(dev2, "to_issue", a).status_code == 403
    r = act(c, "to_issue", a)  # 모두 기본값
    assert r.status_code == 200, r.text
    assert r.json()["open"]["program_id"] == "04-09"
    issue_seq = r.json()["result"]["issue_seq"]
    d = q(c, P11, key={"risk_seq": a}).json()["head"]
    assert d["status_cd_nm"] == "이슈" and d["issue_label"] == "I-001" and d["can_actions"] == "save"
    assert act(c, "to_issue", a).status_code == 409
    assert act(c, "resolve", a, resolve_text="x").status_code == 409
    from pms.modules.gr.models import IsIssue

    with db() as s:
        i = s.get(IsIssue, issue_seq)
        assert code_name_of(i.src_cd) == "리스크 전환" and i.src_key == str(a) and i.action_user_seq == world["dev"] and i.title == "가공 협력사 한 곳에 의존"
    j = c.post(f"{P11}/jump/open_issue", json={"rows": [{"risk_seq": a}]}).json()
    assert j == {"program_id": "04-09", "key": {"issue_seq": issue_seq}}


def code_name_of(cd):
    from plant_common.codes import code_name

    return code_name(cd)


def test_5_10_to_issue_quality_class_and_severity_levels(db, world, login_as):
    """# 04 5.10 기본값: 분류가 품질이면 `품질 문제`, 위험도 9는 H·6은 M·그 밖은 L. 일정·품질이 아닌 분류는 구분을 창에서 골라야 한다(422)."""
    from pms.modules.gr.screens.s0411 import severity_default

    assert [severity_default(x) for x in (9, 6, 4, 1)] == ["긴급", "중요", "일반", "일반"]
    q_ = mk(db, world, class_cd="품질", prob=3, impact=3)
    c = login_as("gtpm")
    h = q(c, P11, key={"risk_seq": q_}).json()["head"]
    assert h["dflt_type_cd"] == code("4012", "품질 문제") and h["dflt_severity_cd"] == code("4013", "긴급")
    tech = mk(db, world, class_cd="기술")
    assert q(c, P11, key={"risk_seq": tech}).json()["head"]["dflt_type_cd"] is None
    assert act(c, "to_issue", tech).status_code == 422
    assert act(c, "to_issue", tech, type_cd=code("4012", "기준 이견")).status_code == 200


def test_5_10_resolve_reopen_delete_over_http(db, world, login_as):
    """# 04 5.10: [해결] 내용 필수(422)·PM/담당, [다시 열기] PM, [삭제] 관리이고 전환 이력이 없을 때 식별자·PM(그 밖은 409)."""
    a = mk(db, world, user=world["dev2"])
    dev, dev2, pm, out = login_as("gtdev"), login_as("gtdev2"), login_as("gtpm"), login_as("gtout")
    assert act(dev2, "resolve", a, resolve_text="x").status_code == 403
    assert act(pm, "resolve", a).status_code == 422
    assert act(dev, "resolve", a, resolve_text="분할 납품으로 해소").status_code == 200
    h = q(pm, P11, key={"risk_seq": a}).json()["head"]
    assert (h["status_cd_nm"], h["resolve_text"], h["resolved_on"]) == ("해결", "분할 납품으로 해소", TODAY.isoformat())
    assert act(dev, "reopen", a).status_code == 403
    assert pm.post(f"{P11}/delete", json={"key": {"risk_seq": a}}).status_code == 409  # 해결 상태
    assert act(pm, "reopen", a).status_code == 200
    assert act(pm, "reopen", a).status_code == 409
    assert dev.post(f"{P11}/delete", json={"key": {"risk_seq": a}}).status_code == 403
    assert dev2.post(f"{P11}/delete", json={"key": {"risk_seq": a}}).status_code == 200
    assert pm.post(f"{P11}/delete", json={"key": {"risk_seq": a}}).status_code == 404
    b = mk(db, world)
    assert act(pm, "to_issue", b, type_cd=code("4012", "일정 지연")).status_code == 200
    assert pm.post(f"{P11}/delete", json={"key": {"risk_seq": b}}).status_code == 409
    assert out.post(f"{P11}/actions/resolve", json={"key": {"risk_seq": b}, "params": {"resolve_text": "x"}}).status_code == 403


def test_5_10_attachments_owner_risk(db, world, login_as, tmp_path):
    """# 04 5.10 첨부: 주인 `리스크`. 올리기·목록·내려받기·삭제(올린 사람·PM). 등급은 프로젝트의 것(하한). 실행 파일은 422."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("dv.store_root", str(tmp_path / "files"), session=s)
    a = mk(db, world)
    dev, dev2, pm = login_as("gtdev"), login_as("gtdev2"), login_as("gtpm")
    b64 = lambda b: base64.b64encode(b).decode()
    assert act(dev, "attach_add", a, file_name="x.exe", file_data=b64(b"x")).status_code == 422
    assert act(dev, "attach_add", a, file_name="대응계획.pdf", file_data=b64(b"pdf!")).status_code == 200
    files = q(dev, P11, key={"risk_seq": a}).json()["sheets"]["files"]["rows"]
    assert [(f["file_name"], f["ver"], f["uploaded_by_name"]) for f in files] == [("대응계획.pdf", "v1", "gtdev님")]
    dl = dev.post(f"{P11}/actions/attach_download", json={"key": {"risk_seq": a}, "rows": files}).json()["result"]
    assert base64.b64decode(dl["data_b64"]) == b"pdf!"
    assert dev2.post(f"{P11}/actions/attach_remove", json={"key": {"risk_seq": a}, "rows": files}).status_code == 403
    assert pm.post(f"{P11}/actions/attach_remove", json={"key": {"risk_seq": a}, "rows": files}).status_code == 200
    assert q(dev, P11, key={"risk_seq": a}).json()["sheets"]["files"]["rows"] == []


def test_7_6_issue_closed_updates_risk_tab_via_screens(db, world, login_as):
    """# 04 7.6: 전환된 이슈를 04-09에서 종료하면 04-11의 리스크가 해결로 바뀌고 재평가 이력 탭에 자동 해결이 남는다."""
    a = mk(db, world)
    pm = login_as("gtpm")
    issue_seq = act(pm, "to_issue", a, type_cd=code("4012", "일정 지연")).json()["result"]["issue_seq"]
    r = pm.post("/api/v1/pms/gr/04-09/actions/close", json={"key": {"issue_seq": issue_seq}, "params": {}})
    assert r.status_code == 200, r.text
    d = q(pm, P11, key={"risk_seq": a}).json()
    assert d["head"]["status_cd_nm"] == "해결" and [x["action"] for x in d["sheets"]["hist"]["rows"]] == ["등록", "이슈 전환", "자동 해결"]
    j = pm.post("/api/v1/pms/gr/04-09/jump/open_risk", json={"rows": [{"issue_seq": issue_seq}]}).json()
    assert j == {"program_id": "04-11", "key": {"risk_seq": a}}
