"""04-07 이슈 관리, 04-08 이슈(프로젝트 안), 04-09 이슈 등록·상세 (04 5.6~5.8절, 8.1~8.3절): 정의·조회조건·건수 배지·보이는 범위·규칙(403·409·422)."""

import base64
from datetime import date, timedelta

import pytest

from plant_common import clock
from plant_common.codes import code

from pms.modules.gr import issue as iss
from pms.modules.gr import services as gr
from pms.modules.gr.models import IsIssue

from .grkit import bump, items, join, mkgates, mkproj, mktask

L = "/api/v1/pms/gr"
P7, P8, P9 = f"{L}/04-07", f"{L}/04-08", f"{L}/04-09"
TODAY = clock.today()


def q(c, base, cond=None, key=None, **kw):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    body.update(kw)
    return c.post(f"{base}/query", json=body)


def rows(r, sheet="sheet1"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


def act(c, action, issue_seq, **params):
    return c.post(f"{P9}/actions/{action}", json={"key": {"issue_seq": issue_seq}, "params": params})


@pytest.fixture()
def world(db, make_user):
    """PM·PMO·팀원 둘·외부인과 프로젝트 둘(하나는 외부인이 못 본다)."""
    u = dict(pm=make_user("gspm", ["PM"]), pmo=make_user("gspmo", ["PMO"]), dev=make_user("gsdev", ["GENERAL"]), dev2=make_user("gsdev2", ["GENERAL"]),
             out=make_user("gsout", ["GENERAL"]), pm2=make_user("gspm2", ["PM"]))
    with db() as s:
        p = mkproj(s, "GS-1", pm=u["pm"], pmo=u["pmo"], name="청솔 시험")
        join(s, p, u["dev"], "팀원")
        join(s, p, u["dev2"], "팀원")
        gates = mkgates(s, p, GR1="통과", GR2="통과")
        t = mktask(s, p, "2호기 고압 모듈 용접", stage="제작", assignee=u["dev"], disp_id=3)
        o = mkproj(s, "GS-2", pm=u["pm2"], name="비공개 프로젝트")
        u.update(pjt=p.pjt_seq, task=t.task_seq, other=o.pjt_seq, gate={k: g.gate_seq for k, g in gates.items()})
    return u


def mk(db, w, **kw):
    v = dict(pjt_seq=w["pjt"], title="이슈", type_cd="일정 지연", content="내용", raised_by=w["pm"], action_user_seq=w["dev"], want_date=TODAY + timedelta(days=5))
    v.update(kw)
    with db() as s:
        return gr.issue_create(s, **v)["issue_seq"]


# ---------------------------------------------------------------- 정의 (5.6~5.8절, 8.1절)


def test_5_6_def_04_07_names_conditions_badges_columns(world, login_as):
    """# 04 5.6·8.1: 이름·메뉴코드·조회조건·건수 배지(두 묶음)·열 이름은 설계서 글자 그대로다. `PRJ06`: 일반도 연다."""
    c = login_as("gsdev")
    d = c.get(f"{P7}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("이슈 관리", "PRJ06")
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["프로젝트", "이슈 구분", "심각도", "제기일자", "제기일자", "조치자", "내가 조치자", "내가 제기",
                                                                      "GR 블로커만", "시스템 등록만"]
    assert [b["label"] for b in d["badges"]] == ["오픈", "진행", "홀드", "완료", "전체", "취소", "종료"]
    assert d["badges"][3]["cond"]["status_cd"] == code("4011", "조치완료") and d["badges"][0]["cond"]["status_cd"] == code("4011", "오픈")
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels == ["프로젝트 명", "작업", "모듈", "ID", "제목", "GR 블로커", "심각도", "제기자", "제기일자", "상태", "조치자", "조치희망일", "조치완료일", "지연일수", "댓글"]
    assert {j["id"] for j in d["jumps"]} == {"open", "new"}
    menu = c.get("/api/v1/pms/sy/menu").json()

    def leaves(n):
        return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]

    assert any(n.get("program_id") == "04-07" for m in menu["menu"] for n in leaves(m))
    assert not any(n.get("program_id") == "04-09" for m in menu["menu"] for n in leaves(m))  # 상세 창은 메뉴에 없다


def test_8_1_menu_permissions_audit_and_partner_have_no_issue_menus(world, login_as, make_user):
    """# 04 8.1: 보안감사·협력업체는 이슈 관리(`PRJ06`)를 받지 않는다(403). 협력업체는 프로젝트 안 메뉴 중 요약정보·작업·산출물만이라 이슈·리스크 화면이 없다.
    04-09는 04-07·04-08 중 하나만 있어도 연다."""
    make_user("gsaud", ["AUDIT"])
    make_user("gspar", ["PARTNER"], kind="협력업체")
    for who in ("gsaud", "gspar"):
        assert login_as(who).get(f"{P7}/def").status_code == 403, who
    par = login_as("gspar")
    for base in (P8, P9, f"{L}/04-10", f"{L}/04-11"):
        assert par.get(f"{base}/def").status_code == 403, base
    assert login_as("gspm").get(f"{P9}/def").status_code == 200


# ---------------------------------------------------------------- 04-07 목록


def test_5_6_list_is_filtered_by_visible_projects(db, world, login_as):
    """# 04 5.6·8.2: 목록은 `visible_projects`로 거른다. 참여하지 않은 일반 사용자는 남의 프로젝트 이슈를 못 보고, 전사 범위(PMO)는 본다."""
    a = mk(db, world, title="우리 이슈")
    mk(db, world, pjt_seq=world["other"], title="남의 이슈", raised_by=world["pm2"], action_user_seq=world["pm2"])
    assert [r["issue_seq"] for r in rows(q(login_as("gsdev"), P7))] == [a]
    assert rows(q(login_as("gsout"), P7)) == []
    assert q(login_as("gsout"), P7, {"pjt_seq": world["pjt"]}).json()["sheets"]["sheet1"]["rows"] == []  # 프로젝트를 지정해도 새지 않는다
    from pms.modules.pj.models import PjProject
    from pms.modules.sy.access import visible_projects

    with db() as s:  # PMO의 범위는 01 7.2절이 정한다: 보이는 프로젝트 집합과 목록이 같다
        pmo_sees = {s.get(PjProject, x).pjt_name for x in s.scalars(visible_projects(s, world["pmo"]))}
    assert {r["pjt_name"] for r in rows(q(login_as("gspmo"), P7))} - {"청솔복합 2단계 HRSG 제작"} == pmo_sees & {"청솔 시험", "비공개 프로젝트"}  # 시연 프로젝트는 거른다
    assert {r["pjt_name"] for r in rows(q(login_as("gspm2"), P7))} == {"비공개 프로젝트"}


def test_5_6_default_is_open_issues_and_badges_count_each_state(db, world, login_as):
    """# 04 5.6: 기본 선택은 오픈·진행·홀드·완료(미결). 배지는 상태별 건수이고 `전체`는 미결 합계, 취소·종료는 따로. 배지의 조건으로 다시 조회하면 그 상태만."""
    ids = {n: mk(db, world, title=n) for n in ("open", "doing", "hold", "done", "closed", "cancel")}
    with db() as s:
        iss.act(s, issue_seq=ids["doing"], action="start", user_seq=world["dev"])
        iss.act(s, issue_seq=ids["hold"], action="hold", user_seq=world["pm"], params={"reason": "r"})
        iss.act(s, issue_seq=ids["done"], action="done", user_seq=world["dev"], params={"action_text": "x", "action_done_on": TODAY})
        iss.act(s, issue_seq=ids["closed"], action="close", user_seq=world["pm"])
        iss.act(s, issue_seq=ids["cancel"], action="cancel", user_seq=world["pm"], params={"reason": "r"})
    c = login_as("gspm")
    r = q(c, P7)
    assert {x["issue_seq"] for x in rows(r)} == {ids["open"], ids["doing"], ids["hold"], ids["done"]}
    assert r.json()["badges"] == {"open": 1, "doing": 1, "hold": 1, "done": 1, "all": 4, "cancel": 1, "closed": 1}
    d = c.get(f"{P7}/def").json()["def"]
    cond = {b["id"]: b["cond"] for b in d["badges"]}
    assert [x["issue_seq"] for x in rows(q(c, P7, cond["cancel"]))] == [ids["cancel"]]
    assert [x["issue_seq"] for x in rows(q(c, P7, cond["closed"]))] == [ids["closed"]]
    assert [x["issue_seq"] for x in rows(q(c, P7, cond["done"]))] == [ids["done"]]
    assert len(rows(q(c, P7, cond["all"]))) == 4


def test_5_6_conditions(db, world, login_as):
    """# 04 5.6 조회조건: 이슈 구분, 심각도, 제기일자 기간, 조치자, 내가 조치자, 내가 제기, GR 블로커만, 시스템 등록만. 배지 건수는 상태 조건을 뺀 나머지 조건에 맞는 것."""
    a = mk(db, world, title="a", type_cd="품질 문제", severity_cd="긴급")
    b = mk(db, world, title="b", action_user_seq=world["dev2"], raised_by=world["dev"])
    with db() as s:
        sysi = gr.issue_create(s, pjt_seq=world["pjt"], title="자동", type_cd="일정 지연", src_cd="WK_DELAY", src_key="1")["issue_seq"]
        blk = gr.issue_create(s, pjt_seq=world["pjt"], title="블로커", type_cd="일정 지연", raised_by=world["pm"], task_seq=world["task"], is_gr_blocker=True)["issue_seq"]
        s.get(IsIssue, b).raised_on = TODAY - timedelta(days=30)
    c = login_as("gspm")
    ids = lambda **cond: sorted(x["issue_seq"] for x in rows(q(c, P7, cond)))
    assert ids(type_cd=code("4012", "품질 문제")) == [a]
    assert ids(severity_cd=code("4013", "긴급")) == [a]
    assert ids(action_user_seq=world["dev2"]) == [b]
    assert ids(raised_to=(TODAY - timedelta(days=10)).isoformat()) == [b]
    assert ids(raised_from=(TODAY - timedelta(days=10)).isoformat()) == sorted([a, sysi, blk])
    assert ids(system_only=True) == [sysi]
    assert ids(gr_blocker_only=True) == [blk]
    assert ids(mine_raised=True) == sorted([a, blk])
    assert q(login_as("gsdev2"), P7, {"mine_action": True}).json()["sheets"]["sheet1"]["rows"][0]["issue_seq"] == b
    assert q(c, P7, {"type_cd": code("4012", "품질 문제")}).json()["badges"]["all"] == 1


def test_5_6_row_values(db, world, login_as):
    """# 04 5.6 열: 제목에 `[구분]` 머리말, 심각도 H·M·L, 제기자 `시스템`, 작업은 작업순서 + 작업명, 조치희망일이 지난 미결은 overdue, GR 블로커 표시, 댓글 수, 지연일수(7.8절)."""
    with db() as s:
        a = gr.issue_create(s, pjt_seq=world["pjt"], title="착수 지연", type_cd="일정 지연", severity_cd="긴급", src_cd="WK_DELAY", src_key=str(world["task"]),
                            task_seq=world["task"], delay_days=3, want_date=TODAY - timedelta(days=2), is_gr_blocker=True)["issue_seq"]
        gr.comment_add(s, owner_kind="ISSUE", owner_key=str(a), pjt_seq=world["pjt"], body="메모", user_seq=world["dev"])
        gr.comment_add(s, owner_kind="ISSUE", owner_key=str(a), pjt_seq=world["pjt"], body="메모2", user_seq=world["pm"])
    r = rows(q(login_as("gsdev"), P7))[0]
    assert r["title"] == "[일정 지연] 착수 지연" and r["severity"] == "H" and r["raised_by_name"] == "시스템"
    assert r["task_label"] == "3 2호기 고압 모듈 용접" and r["is_gr_blocker"] is True and r["overdue"] is True
    assert (r["comment_cnt"], r["delay_days"], r["pjt_name"], r["issue_label"], r["status_cd_nm"]) == (2, 3, "청솔 시험", "I-001", "오픈")
    assert r["action_user_name"] == "gsdev님"  # 조치자 기본값: 작업 대표 담당자


def test_5_6_excel_goes_through_01_check(db, world, login_as, make_user):
    """# 04 5.6·01 7.4: 엑셀은 PMS 공통 검사를 거친다. 사내 프로젝트는 바로 내려받고, 대외비 프로젝트 행이 있으면 사유를 요구한다(409)."""
    mk(db, world, title="사내 이슈")
    c = login_as("gspm")
    r = c.get(f"{P7}/excel")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    with db() as s:
        sec = mkproj(s, "GS-SEC", pm=world["pm"], grade="대외비", name="대외비 프로젝트")
        gr.issue_create(s, pjt_seq=sec.pjt_seq, title="비밀 이슈", type_cd="일정 지연", raised_by=world["pm"])
    r2 = c.get(f"{P7}/excel")
    assert r2.status_code == 409 and r2.json()["code"] == "reason_required"


# ---------------------------------------------------------------- 04-08 프로젝트 안


def test_5_7_project_required_and_visibility(db, world, login_as):
    """# 04 5.7: 프로젝트가 필수 조회조건(422), 볼 수 없는 프로젝트는 403이다. 건수 배지·호기·STAGE 조건은 프로젝트 안에서만."""
    c = login_as("gsdev")
    assert q(c, P8).status_code == 422
    assert q(c, P8, {"pjt_seq": world["other"]}).status_code == 403
    mk(db, world, task_seq=world["task"], title="제작 이슈")
    mk(db, world, title="공통 이슈")
    r = q(c, P8, {"pjt_seq": world["pjt"]})
    assert r.status_code == 200 and len(rows(r)) == 2
    assert [f["label"] for f in c.get(f"{P8}/def").json()["def"]["sheets"][0]["columns"] if not f.get("hidden")][0] == "작업"  # 프로젝트 열이 없다
    from .grkit import stage_seq

    with db() as s:
        sseq = stage_seq(s, "제작")
    assert [x["title"] for x in rows(q(c, P8, {"pjt_seq": world["pjt"], "stage_seq": sseq}))] == ["[일정 지연] 제작 이슈"]
    assert r.json()["head"]["pjt_seq"] == world["pjt"] and r.json()["head"]["pjt_nm"] == "청솔 시험"


def test_5_7_donuts_and_ncr_part(db, world, login_as, monkeypatch):
    """# 04 5.7: 상태별·구분별 도넛 자료(issue_summary와 같은 값)와 아래 `공정 부적합(NCR)` 시트(05 `list_ncr`, 05가 `@pending`이면 빈 목록). NCR 행에서 이슈로 간다."""
    a = mk(db, world, title="NCR 이슈", type_cd="품질 문제")
    mk(db, world, title="일정")
    c = login_as("gspm")
    r = q(c, P8, {"pjt_seq": world["pjt"]})
    sheets = r.json()["sheets"]
    st = {x["name"]: x["count"] for x in sheets["by_status"]["rows"]}
    ty = {x["name"]: x["count"] for x in sheets["by_type"]["rows"]}
    assert st["오픈"] == 2 and st["종료"] == 0 and ty["품질 문제"] == 1 and ty["일정 지연"] == 1
    assert sheets["ncr"]["rows"] == []  # 05 본문이 아직 @pending이다
    from pms.modules.mf import services as mf

    monkeypatch.setattr(mf, "list_ncr", lambda s, **kw: [{"ncr_seq": 7, "ncr_no": "NCR-2026-0031", "proc_name": "용접", "disp_kind": "보수", "status": "처리중",
                                                         "issue_date": date(2027, 1, 11), "age_days": 7, "content": "RT 불합격", "issue_seq": a, "gr_blocker": True}])
    ncr = q(c, P8, {"pjt_seq": world["pjt"]}).json()["sheets"]["ncr"]["rows"]
    assert ncr[0]["ncr_no"] == "NCR-2026-0031" and ncr[0]["issue_label"] == "I-001" and ncr[0]["gr_blocker"] is True
    j = c.post(f"{P8}/jump/open_issue_from_ncr", json={"rows": ncr})
    assert j.json() == {"program_id": "04-09", "key": {"issue_seq": a}}
    assert c.post(f"{P8}/jump/open_issue_from_ncr", json={"rows": [{"ncr_seq": 1, "issue_seq": None}]}).status_code == 422


def test_5_7_new_issue_jump_fills_project_and_defaults(db, world, login_as):
    """# 04 5.7·5.8: 프로젝트 안의 [이슈 등록]은 프로젝트가 채워진 채로 연다(심각도 기본 M, 조치희망일 기본 +7일). 04-07에서는 프로젝트가 비어 있다(규칙 3)."""
    c = login_as("gsdev")
    j = c.post(f"{P8}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).json()
    h = j["init"]["head"]
    assert j["program_id"] == "04-09" and h["pjt_seq"] == world["pjt"] and h["pjt_nm"] == "청솔 시험"
    assert h["severity_cd"] == code("4013", "중요") and h["want_date"] == (TODAY + timedelta(days=7)).isoformat() and h["raised_by_name"]
    assert c.post(f"{P8}/jump/new", json={"rows": []}).status_code == 422
    assert login_as("gsout").post(f"{P8}/jump/new", json={"rows": [{"pjt_seq": world["pjt"]}]}).status_code == 403
    h7 = c.post(f"{P7}/jump/new", json={"rows": []}).json()["init"]["head"]
    assert h7["pjt_seq"] is None and h7["severity_cd"] == code("4013", "중요")


# ---------------------------------------------------------------- 04-09 등록·상세


def new_head(w, **kw):
    h = {"_state": "A", "pjt_seq": w["pjt"], "type_cd": code("4012", "품질 문제"), "severity_cd": code("4013", "중요"), "title": "용접 결함", "content": "RT 불합격",
         "action_user_seq": w["dev"], "want_date": (TODAY + timedelta(days=7)).isoformat()}
    h.update(kw)
    return h


def test_5_8_register_new_issue_and_required_fields(db, world, login_as):
    """# 04 5.8: 등록 — 프로젝트·구분·심각도·제목·내용·조치자·조치희망일이 필수(422). 저장하면 오픈, 제기자는 나. 프로젝트의 `IS_CREATE`가 없으면 403."""
    c = login_as("gsdev")
    for f in ("pjt_seq", "type_cd", "severity_cd", "title", "content", "action_user_seq", "want_date"):
        h = new_head(world)
        del h[f]
        r = c.post(f"{P9}/save", json={"head": h, "sheets": {}})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == f, f
    r = c.post(f"{P9}/save", json={"head": new_head(world, title="[품질 문제] 용접 결함"), "sheets": {}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["issue_seq"]
    d = q(c, P9, key={"issue_seq": seq}).json()
    h = d["head"]
    assert (h["issue_label"], h["title"], h["status_cd_nm"], h["raised_by_name"], h["pjt_nm"]) == ("I-001", "용접 결함", "오픈", "gsdev님", "청솔 시험")
    assert h["status_text"] == "현재 상태는 오픈 입니다." and [x["action"] for x in d["sheets"]["hist"]["rows"]] == ["등록"]
    assert login_as("gsout").post(f"{P9}/save", json={"head": new_head(world), "sheets": {}}).status_code == 403


def test_5_8_register_blocker_rights_and_warning_when_no_gate(db, world, login_as):
    """# 04 5.8·7.5: GR 블로커는 PM·PMO만(403). 작업이 있으면 그 STAGE의 게이트가 대상. 대상 게이트를 정할 수 없으면 블로커 없이 저장하고 경고를 메시지로 알린다."""
    assert login_as("gsdev").post(f"{P9}/save", json={"head": new_head(world, is_gr_blocker=True, task_seq=world["task"]), "sheets": {}}).status_code == 403
    c = login_as("gspm")
    r = c.post(f"{P9}/save", json={"head": new_head(world, is_gr_blocker=True, task_seq=world["task"]), "sheets": {}})
    h = q(c, P9, key=r.json()["key"]).json()["head"]
    assert h["is_gr_blocker"] is True and h["blocker_gate_label"] == "GR4 제작 점검" and "경고" not in r.json()["message"]
    r2 = c.post(f"{P9}/save", json={"head": new_head(world, is_gr_blocker=True), "sheets": {}})  # 작업도 게이트도 없다
    assert r2.status_code == 200 and "대상 게이트" in r2.json()["message"]
    assert q(c, P9, key=r2.json()["key"]).json()["head"]["is_gr_blocker"] is False
    r3 = c.post(f"{P9}/save", json={"head": new_head(world, is_gr_blocker=True, blocker_gate_seq=world["gate"]["GR3"]), "sheets": {}})
    assert q(c, P9, key=r3.json()["key"]).json()["head"]["blocker_gate_label"] == "GR3 조달 점검"


def test_5_8_detail_visibility_and_buttons_by_state_and_person(db, world, login_as):
    """# 04 5.8 버튼: 상태와 사람에 맞는 버튼 id가 머리의 `can_actions`로 온다. 못 보는 프로젝트의 이슈는 403, 없는 이슈는 404."""
    a = mk(db, world, raised_by=world["dev2"], action_user_seq=world["dev"])
    can = lambda who: set(filter(None, q(login_as(who), P9, key={"issue_seq": a}).json()["head"]["can_actions"].split(",")))
    assert can("gsdev") == {"save", "start", "done"}  # 조치자
    assert can("gsdev2") == {"save", "cancel", "delete"}  # 제기자(오픈)
    assert can("gspm") == {"save", "start", "done", "close", "cancel", "hold", "delete"}
    assert can("gspmo") == {"save"}  # PMO는 GR 블로커 저장만
    assert q(login_as("gsout"), P9, key={"issue_seq": a}).status_code == 403
    assert q(login_as("gsdev"), P9, key={"issue_seq": 99999}).status_code == 404
    assert q(login_as("gsdev"), P9).json()["head"] is None


def test_4_3_state_buttons_over_http_flow_permissions_and_conflicts(db, world, login_as):
    """# 04 4.3·5.8: [조치 시작] → [조치완료](조치내용·완료일 필수 422) → [종료]. 조치자가 종료하면 403, 상태가 안 맞으면 409. 이력이 쌓이고 IS-04가 간다."""
    a = mk(db, world, raised_by=world["dev2"], action_user_seq=world["dev"], title="협력사 납품 지연")
    dev, dev2, pm = login_as("gsdev"), login_as("gsdev2"), login_as("gspm")
    assert act(dev2, "start", a).status_code == 403  # 제기자는 조치 시작 못 한다
    assert act(dev, "start", a).status_code == 200
    assert act(dev, "start", a).status_code == 409
    assert act(dev, "done", a, action_text="분할 납품 합의").status_code == 422  # 조치완료일 빠짐
    r = act(dev, "done", a, action_text="분할 납품 합의", action_done_on=TODAY.isoformat())
    assert r.status_code == 200, r.text
    assert act(dev, "close", a).status_code == 403
    assert act(dev2, "redo", a).status_code == 422  # 의견 필수
    assert act(dev2, "redo", a, opinion="일정표 첨부 필요").status_code == 200
    assert act(dev, "done", a, action_text="일정표 첨부", action_done_on=TODAY.isoformat()).status_code == 200
    assert act(dev2, "close", a).status_code == 200
    d = q(dev, P9, key={"issue_seq": a}).json()
    assert d["head"]["status_cd_nm"] == "종료" and d["head"]["closed_on"] == TODAY.isoformat() and d["head"]["action_text"] == "일정표 첨부"
    assert [x["action"] for x in d["sheets"]["hist"]["rows"]] == ["등록", "조치 시작", "조치완료", "재조치 요청", "조치완료", "종료"]
    assert act(pm, "hold", a, reason="r").status_code == 409
    with db() as s:
        assert len(items(s, "IS-04")) == 2 and {i.recipient_seq for i in items(s, "IS-04")} == {world["dev2"]}


def test_4_3_cancel_hold_release_over_http(db, world, login_as):
    """# 04 4.3: [취소] 사유 필수(422), 자동 이슈는 409. [홀드]는 PM만(403)·사유 필수, [홀드 해제]는 직전 상태로."""
    a = mk(db, world, raised_by=world["dev"], action_user_seq=world["dev2"])
    auto = mk(db, world, src_cd="NCR", src_key="3", title="NCR 이슈", raised_by=None)
    dev, pm = login_as("gsdev"), login_as("gspm")
    assert act(dev, "cancel", a).status_code == 422
    assert act(pm, "cancel", auto, reason="x").status_code == 409
    assert act(dev, "hold", a, reason="x").status_code == 403
    assert act(pm, "hold", a).status_code == 422
    assert act(pm, "hold", a, reason="발주처 회신 대기").status_code == 200
    assert q(pm, P9, key={"issue_seq": a}).json()["head"]["status_cd_nm"] == "홀드"
    assert act(pm, "release", a).status_code == 200
    assert q(pm, P9, key={"issue_seq": a}).json()["head"]["status_cd_nm"] == "오픈"
    assert act(dev, "cancel", a, reason="이슈 아님").status_code == 200
    assert q(dev, P9, key={"issue_seq": a}).json()["head"]["status_cd_nm"] == "취소"
    assert act(dev, "cancel", a, reason="x").status_code == 409


def test_5_8_save_existing_rules_lock_auto_fields_stale_and_blocker_off(db, world, login_as):
    """# 04 5.8 규칙 1: [저장] 낙관적 잠금(409), 조치자는 처리 칸만(403), 자동 이슈의 구분·제목은 못 고침(409), GR 블로커 해제는 PM·PMO와 사유(422·403)."""
    a = mk(db, world, raised_by=world["dev2"], action_user_seq=world["dev"], task_seq=world["task"], title="원래 제목")
    auto = mk(db, world, src_cd="NCR", src_key="1", title="자동", raised_by=None)
    dev, pm = login_as("gsdev"), login_as("gspm")
    h = q(pm, P9, key={"issue_seq": a}).json()["head"]
    assert dev.post(f"{P9}/save", json={"head": {**h, "title": "조치자가 고침"}, "sheets": {}}).status_code == 403
    assert dev.post(f"{P9}/save", json={"head": {**h, "action_plan": "협의 중"}, "sheets": {}}).status_code == 200  # 처리 칸 + 오픈 → 진행
    bump(db, IsIssue, a)  # 같은 초 안의 저장은 시각이 같아 보이므로 낡은 화면을 확실히 만든다
    assert q(dev, P9, key={"issue_seq": a}).json()["head"]["status_cd_nm"] == "진행"
    assert pm.post(f"{P9}/save", json={"head": {**h, "title": "낡은 화면의 저장"}, "sheets": {}}).status_code == 409  # 먼저 고친 사람이 있음
    h = q(pm, P9, key={"issue_seq": a}).json()["head"]
    assert pm.post(f"{P9}/save", json={"head": {**h, "title": "새 제목", "is_gr_blocker": True}, "sheets": {}}).status_code == 200
    h = q(pm, P9, key={"issue_seq": a}).json()["head"]
    assert (h["title"], h["is_gr_blocker"], h["blocker_gate_label"]) == ("새 제목", True, "GR4 제작 점검")
    assert pm.post(f"{P9}/save", json={"head": {**h, "is_gr_blocker": False}, "sheets": {}}).status_code == 422  # 해제 사유
    assert dev.post(f"{P9}/save", json={"head": {**h, "is_gr_blocker": False, "blocker_off_reason": "x"}, "sheets": {}}).status_code == 403
    assert pm.post(f"{P9}/save", json={"head": {**h, "is_gr_blocker": False, "blocker_off_reason": "발주처가 인정"}, "sheets": {}}).status_code == 200
    ha = q(pm, P9, key={"issue_seq": auto}).json()["head"]
    assert pm.post(f"{P9}/save", json={"head": {**ha, "title": "바꿈"}, "sheets": {}}).status_code == 409
    assert pm.post(f"{P9}/save", json={"head": {**ha, "want_date": (TODAY + timedelta(days=30)).isoformat(), "severity_cd": code("4013", "긴급")}, "sheets": {}}).status_code == 200
    assert pm.post(f"{P9}/save", json={"head": {**ha, "pjt_seq": world["other"]}, "sheets": {}}).status_code in (409, 422, 403)
    hist = [x["action"] for x in q(pm, P9, key={"issue_seq": a}).json()["sheets"]["hist"]["rows"]]
    assert "GR 블로커 지정" in hist and "GR 블로커 해제" in hist


def test_5_8_delete_button_rules(db, world, login_as):
    """# 04 5.8 [삭제]: 오픈이고 처리 이력이 등록뿐이며 자동 이슈가 아닐 때 제기자·PM. 그 밖은 409, 권한 없으면 403."""
    a = mk(db, world, raised_by=world["dev"], action_user_seq=world["dev2"])
    b = mk(db, world, raised_by=world["dev"], action_user_seq=world["dev"])
    auto = mk(db, world, src_cd="NCR", src_key="9", raised_by=None)
    assert login_as("gsdev2").post(f"{P9}/delete", json={"key": {"issue_seq": a}}).status_code == 403
    assert login_as("gsdev").post(f"{P9}/delete", json={"key": {"issue_seq": a}}).status_code == 200
    assert login_as("gsdev").post(f"{P9}/delete", json={"key": {"issue_seq": a}}).status_code == 404
    act(login_as("gsdev"), "start", b)
    assert login_as("gspm").post(f"{P9}/delete", json={"key": {"issue_seq": b}}).status_code == 409
    assert login_as("gspm").post(f"{P9}/delete", json={"key": {"issue_seq": auto}}).status_code == 409


def test_5_8_comments_tab_add_delete_own_and_cancelled(db, world, login_as):
    """# 04 5.8 댓글: 글상자 + [저장]·목록(작성자·일시·내용)·내 댓글 삭제. 빈 댓글 422, 남의 댓글 삭제 403, 취소된 이슈는 댓글 409."""
    a = mk(db, world, raised_by=world["dev"], action_user_seq=world["dev"])
    dev, pm = login_as("gsdev"), login_as("gspm")
    assert act(dev, "comment_add", a, body="").status_code == 422
    r = act(dev, "comment_add", a, body="확인했습니다.")
    assert r.status_code == 200 and r.json()["result"]["comment_seq"]
    assert act(pm, "comment_add", a, body="PM 의견").status_code == 200
    cm = q(dev, P9, key={"issue_seq": a}).json()["sheets"]["comments"]["rows"]
    assert [(x["user_name"], x["body"], x["mine"]) for x in cm] == [("gsdev님", "확인했습니다.", True), ("gspm님", "PM 의견", False)]
    assert dev.post(f"{P9}/actions/comment_delete", json={"key": {"issue_seq": a}, "rows": [cm[1]]}).status_code == 403
    assert dev.post(f"{P9}/actions/comment_delete", json={"key": {"issue_seq": a}, "rows": [cm[0]]}).status_code == 200
    assert len(q(dev, P9, key={"issue_seq": a}).json()["sheets"]["comments"]["rows"]) == 1
    assert rows(q(dev, P7))[0]["comment_cnt"] == 1
    assert login_as("gsout").post(f"{P9}/actions/comment_add", json={"key": {"issue_seq": a}, "params": {"body": "x"}}).status_code == 403
    act(pm, "cancel", a, reason="이슈 아님")
    assert act(pm, "comment_add", a, body="취소 뒤").status_code == 409


def test_5_8_attachments_tab_put_list_download_remove(db, world, login_as, tmp_path):
    """# 04 5.8 첨부: `이슈`·`이슈 조치` 주인으로 올리고(v1) 목록·내려받기·삭제(올린 사람·PM만). 실행 파일 422, 종료된 이슈 409. 등급은 이슈의 것을 따른다."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("dv.store_root", str(tmp_path / "files"), session=s)
    a = mk(db, world, raised_by=world["dev"], action_user_seq=world["dev"])
    dev, dev2, pm = login_as("gsdev"), login_as("gsdev2"), login_as("gspm")
    b64 = lambda b: base64.b64encode(b).decode()
    assert act(dev, "attach_add", a, kind="이슈", file_name="악성.exe", file_data=b64(b"x")).status_code == 422
    assert act(dev, "attach_add", a, kind="이슈", file_name="사진.png", file_data="***").status_code == 422
    assert act(dev, "attach_add", a, kind="이슈", file_name="사진.png", file_data=b64(b"png-bytes")).status_code == 200
    assert act(dev, "attach_add", a, kind="이슈 조치", file_name="조치내역.pdf", file_data=b64(b"pdf-bytes")).status_code == 200
    sh = q(dev, P9, key={"issue_seq": a}).json()["sheets"]
    assert [(x["file_name"], x["ver"], x["uploaded_by_name"]) for x in sh["files"]["rows"]] == [("사진.png", "v1", "gsdev님")]
    assert [x["file_name"] for x in sh["action_files"]["rows"]] == ["조치내역.pdf"]
    f = sh["files"]["rows"][0]
    dl = dev.post(f"{P9}/actions/attach_download", json={"key": {"issue_seq": a}, "rows": [f]}).json()["result"]
    assert base64.b64decode(dl["data_b64"]) == b"png-bytes" and dl["file_name"] == "사진.png"
    assert dev2.post(f"{P9}/actions/attach_remove", json={"key": {"issue_seq": a}, "rows": [f]}).status_code == 403
    assert pm.post(f"{P9}/actions/attach_remove", json={"key": {"issue_seq": a}, "rows": [f]}).status_code == 200
    assert q(dev, P9, key={"issue_seq": a}).json()["sheets"]["files"]["rows"] == []
    act(pm, "close", a)
    assert act(dev, "attach_add", a, kind="이슈", file_name="a.png", file_data=b64(b"x")).status_code == 409


def test_5_8_origin_text_and_source_cleared_flag(db, world, login_as):
    """# 04 5.8 원천: 직접 등록 / 작업 지연 / NCR(부적합번호) / 리스크 전환(R-ID). 원천이 풀렸는데 조치완료·홀드로 남은 자동 이슈는 `원천 해소` 표시."""
    from pms.modules.mf.models import MfNcr

    with db() as s:
        n = MfNcr(pjt_seq=world["pjt"], ncr_no="NCR-2026-0031", sec_grade=code("1008", "사내", session=s), data_origin=code("1009", "자사", session=s))
        s.add(n)
        s.flush()
        ncr_seq = n.ncr_seq
    a = mk(db, world, src_cd="NCR", src_key=str(ncr_seq), raised_by=None, action_user_seq=world["dev"])
    m = mk(db, world, title="직접")
    pm = login_as("gspm")
    ha = q(pm, P9, key={"issue_seq": a}).json()["head"]
    assert ha["src_text"] == "NCR-2026-0031" and ha["src_cd_nm"] == "NCR" and ha["src_cleared"] is False
    assert q(pm, P9, key={"issue_seq": m}).json()["head"]["src_text"] == "직접 등록"
    act(login_as("gsdev"), "done", a, action_text="보수 완료", action_done_on=TODAY.isoformat())
    with db() as s:
        gr.issue_close(s, src_cd="NCR", src_key=str(ncr_seq), reason="NCR 종결")
    assert q(pm, P9, key={"issue_seq": a}).json()["head"]["src_cleared"] is True
    assert pm.post(f"{P9}/jump/open_risk", json={"rows": [{"issue_seq": a}]}).status_code == 409  # 리스크에서 전환한 이슈가 아니다
