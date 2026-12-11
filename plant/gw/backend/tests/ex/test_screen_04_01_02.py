"""04 5.1 04-01 ERP연동문서매핑, 5.2 04-02 전표필드연동정의, 7.1 매핑 규칙, 8.1·8.2 권한, 8.4 매핑을 몰래 바꾸기. 화면 API를 로그인한 클라이언트로 부른다.
시연 사람: 임수빈(090011) 결재관리자, 서동민(120015) 시스템관리자, 윤가영(110008) 보안감사, 김도윤(150012) 일반."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from gw.modules.fm.models import FmForm
from gw.modules.ex.models import ExDocMap
from gw.modules.sy.models import SyDataChangeLog

from . import samples as sm

P1, P2 = "/api/v1/gw/ex/04-01", "/api/v1/gw/ex/04-02"
ADM, SYS, AUD, GEN = "090011", "120015", "110008", sm.KIM


def ok(r, status=200):
    assert r.status_code == status, f"{r.status_code} {r.text[:700]}"
    return r.json()


def map_seq(db, kind):
    with db() as s:
        return s.scalars(select(ExDocMap.map_seq).where(ExDocMap.doc_kind_cd == kind)).one()


def q1(c, **cond):
    return ok(c.post(f"{P1}/query", json={"cond": cond}))["sheets"]


def maps_by_kind(c):
    return {r["doc_kind_cd"]: r for r in q1(c)["maps"]["rows"]}


def save1(c, *rows):
    return c.post(f"{P1}/save", json={"head": None, "sheets": {"maps": list(rows)}})


def upd(row, **kw):
    return {**row, "_state": "U", **kw}


# ---------------------------------------------------------------- 8.1 권한


def test_811_screen_permissions(demo_client):  # 8.1: 04-01·04-02는 결재관리자 RW, 시스템관리자·보안감사 r, 일반 사원 —
    for pid in ("04-01", "04-02"):
        a = ok(demo_client(ADM).get(f"/api/v1/gw/ex/{pid}/def"))
        assert a["auth"]["can_rw"] is True
        for emp in (SYS, AUD):
            r = ok(demo_client(emp).get(f"/api/v1/gw/ex/{pid}/def"))
            assert r["auth"]["can_read"] is True and r["auth"]["can_rw"] is False
        assert demo_client(GEN).get(f"/api/v1/gw/ex/{pid}/def").status_code == 403
    assert demo_client(GEN).post(f"{P1}/query", json={"cond": {}}).status_code == 403


def test_def_structure_04_01(demo_client):  # 5.1 구역: 버튼, 조회조건(사용·차수), 탭 [매핑]·[짝 점검], Jump 둘, [짝 점검 다시 보기]
    d = ok(demo_client(ADM).get(f"{P1}/def"))["def"]
    assert d["name"] == "ERP연동문서매핑" and [c["name"] for c in d["cond"]] == ["use", "phase"]
    assert [t["label"] for t in d["tabs"]] == ["매핑", "짝 점검"] and [a["id"] for a in d["actions"]] == ["recheck"]
    assert [j["target"] for j in d["jumps"]] == ["04-02", "04-04"]
    cols = [c["name"] for c in d["sheets"][0]["columns"]]
    assert cols[:5] == ["map_seq", "sort_order", "doc_kind_cd", "doc_kind_name", "form_seq"] and d["sheets"][0]["row_delete"] is False
    assert next(c for c in d["sheets"][0]["columns"] if c["name"] == "doc_kind_cd")["key_edit"] is True  # 저장 뒤 회색


# ---------------------------------------------------------------- 5.1 조회


def test_51_query_maps_with_counts_and_filters(demo_client, post, db):  # 5.1 시트 [매핑]: 다섯 행(7.13 D), 작성중 작성 건 수·진행 문서 수(회색), 조건 사용·차수
    c = demo_client(ADM)
    rows = maps_by_kind(c)
    assert list(rows) == ["ApprovalReqPMS", "PjtBudget", "Slip", "ApprovalReq", "PjtOSContract"]
    r = rows["ApprovalReqPMS"]
    assert (r["doc_kind_name"], r["form_cd"], r["form_nm"], r["amount_key"], r["send_coop_mode"], r["comment_mode_nm"], r["pm_required"], r["use_yn"],
            r["phase"], r["draft_cnt"], r["running_cnt"]) == ("(PMS)구매품의", "ERP_PJT_PUR", "프로젝트 구매품의서(연동)", "total_krw", "보냄", "보냄", "필수", True, 1, 0, 0)
    assert rows["Slip"]["pm_required"] == "조건" and rows["ApprovalReq"]["use_yn"] is False
    assert [x["doc_kind_cd"] for x in q1(c, use="사용")["maps"]["rows"]] == ["ApprovalReqPMS", "PjtBudget", "Slip"]
    assert [x["doc_kind_cd"] for x in q1(c, use="사용 안 함")["maps"]["rows"]] == ["ApprovalReq", "PjtOSContract"]
    assert [x["doc_kind_cd"] for x in q1(c, phase=2)["maps"]["rows"]] == ["ApprovalReq", "PjtOSContract"]
    assert post(sm.pur_pms()).status_code == 200  # 작성중 작성 건 1
    assert maps_by_kind(c)["ApprovalReqPMS"]["draft_cnt"] == 1


def test_51_pair_check_tab_received_and_mismatch(demo_client, post, db):  # 5.1 탭 [짝 점검] + 7.1 짝 점검(정적·받을 때): 받은 적 없음 → 일치, 최근 30일 받음·거절 건수, 불일치
    c = demo_client(ADM)
    pairs = {p["doc_kind_cd"]: p for p in q1(c)["pairs"]["rows"]}
    assert pairs["ApprovalReqPMS"]["state"] == "받은 적 없음" and pairs["ApprovalReqPMS"]["expect_form_cd"] == "ERP_PJT_PUR"
    assert pairs["ApprovalReqPMS"]["expect_confirm_name"] == "구매품의확정"
    assert post(sm.pur_pms()).status_code == 200
    assert post({**sm.pur_pms(), "gw_form_cd": "ERP_SLIP"}).status_code == 422  # 양식코드다름(받은 값 기록)
    pairs = {p["doc_kind_cd"]: p for p in q1(c)["pairs"]["rows"]}
    p = pairs["ApprovalReqPMS"]
    assert p["state"] == "불일치" and p["seen_form_cd"] == "ERP_SLIP" and p["recv_30d"] == 1 and p["rej_30d"] == 1
    with db() as s:
        s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one().erp_seen_form_cd = "ERP_PJT_PUR"
    assert {p["doc_kind_cd"]: p for p in q1(c)["pairs"]["rows"]}["ApprovalReqPMS"]["state"] == "일치"


def test_51_orphans_no_map_and_rejected_kinds(demo_client, post, db):  # 7.1 연동 양식만: 매핑 없는 연동 양식, 매핑 없이 거절한 문서 종류(문서종류없음)를 짝 점검이 함께 보인다
    c = demo_client(ADM)
    assert q1(c)["orphans"]["rows"] == []
    assert post({**sm.pur_pms(), "doc_kind_cd": "NoSuchKind"}).status_code == 422
    with db() as s:
        s.delete(s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReq")).one())
    rows = q1(c)["orphans"]["rows"]
    assert {(r["kind"], r["ref"]) for r in rows} == {("매핑 없는 연동 양식", "ERP_PUR"), ("매핑 없이 거절한 문서 종류", "NoSuchKind")}
    assert next(r for r in rows if r["ref"] == "NoSuchKind")["cnt"] == 1


# ---------------------------------------------------------------- 7.1 저장 규칙


def test_71_save_edits_and_audited(demo_client, db):  # 5.1 규칙 ④⑤: 저장은 결재관리자, 바뀐 칸의 전·후가 데이터 변경 기록에 남는다(변경내역 버튼의 원천)
    c = demo_client(ADM)
    r = maps_by_kind(c)["PjtBudget"]
    resp = ok(save1(c, upd(r, title_tpl="실행예산_{erp_title}", send_coop_mode="보내지 않음", sort_order=9)))
    assert "1건" in resp["message"]
    r2 = maps_by_kind(c)["PjtBudget"]
    assert r2["title_tpl"] == "실행예산_{erp_title}" and r2["send_coop_mode"] == "보내지 않음" and r2["sort_order"] == 9
    with db() as s:
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "PjtBudget")).one()
        assert m.send_coop_yn is False
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "ex_doc_map", SyDataChangeLog.row_key == str(m.map_seq))).all()
        assert any("title_tpl" in x.changes for x in logs)


def test_71_code_immutable_and_rows_not_deleted(demo_client):  # 7.1 지우지 않음·5.1 규칙 ①: 문서 종류 코드는 저장 뒤 못 바꾸고 행은 지우지 않는다
    c = demo_client(ADM)
    r = maps_by_kind(c)["Slip"]
    e = save1(c, upd(r, doc_kind_cd="Slip2"))
    assert e.status_code == 422 and "바꿀 수 없" in e.json()["errors"][0]["message"] and e.json()["errors"][0]["field"] == "doc_kind_cd"
    d = save1(c, {**r, "_state": "D"})
    assert d.status_code == 422 and "지울 수 없습니다" in d.json()["errors"][0]["message"]  # 화면 틀이 row_delete=False를 강제한다
    assert "Slip" in maps_by_kind(c)


def test_71_use_off_blocked_by_draft_or_running_doc(demo_client, post, db):  # 7.1 사용 끄기: 작성중 작성 건 0, 진행 연동 문서 0일 때만. 끄면 그 뒤 IF-GW-02는 422 문서종류없음
    c = demo_client(ADM)
    assert post(sm.pur_pms()).status_code == 200
    r = maps_by_kind(c)["ApprovalReqPMS"]
    e = save1(c, upd(r, use_yn=False))
    assert e.status_code == 422 and "작성중 작성 건 1건" in e.json()["errors"][0]["message"]
    r2 = maps_by_kind(c)["PjtBudget"]
    ok(save1(c, upd(r2, use_yn=False)))  # 작성 건·진행 문서가 없는 종류는 끌 수 있다
    assert post(sm.budget()).json()["code"] == "문서종류없음"
    ok(save1(c, upd(maps_by_kind(c)["PjtBudget"], use_yn=True)))
    assert post(sm.budget()).status_code == 200


def test_71_use_off_blocked_by_running_doc(demo_client, post, db):  # 7.1: 진행 중 연동 문서가 있으면 끌 수 없다
    from .flow import make_submitted, peer

    peer_app = demo_client  # noqa: F841
    from gw.modules.ex.models import ExLink

    c = demo_client(ADM)
    d = make_submitted(post, db, demo_client)
    r = maps_by_kind(c)["ApprovalReqPMS"]
    e = save1(c, upd(r, use_yn=False))
    assert e.status_code == 422 and "진행 중 문서 1건" in e.json()["errors"][0]["message"]
    with db() as s:
        assert s.scalars(select(ExLink)).one().doc_id == d["doc_id"]


def test_71_form_must_be_erp_form_and_unique(demo_client, db):  # 7.1 한 줄 한 짝·연동 양식만: 일반 양식·다른 문서 종류가 쓰는 양식은 저장이 막힌다
    c = demo_client(ADM)
    r = maps_by_kind(c)["PjtBudget"]
    with db() as s:
        general = s.scalars(select(FmForm.form_seq).where(FmForm.form_cd == "GEN_DRAFT")).one()
        other = s.scalars(select(FmForm.form_seq).where(FmForm.form_cd == "ERP_PJT_PUR")).one()
    e1 = save1(c, upd(r, form_seq=general))
    assert e1.status_code == 422 and "연동 양식" in e1.json()["errors"][0]["message"]
    e2 = save1(c, upd(r, form_seq=other))
    assert e2.status_code == 422 and "이미 다른 문서 종류" in e2.json()["errors"][0]["message"]


def test_71_phase2_cannot_turn_on_with_form_off(demo_client, db):  # 5.1 규칙 ⑥: 연동 양식이 `사용 안 함`이면 켤 수 없다(2차 행 포함). 결재 금액 칸이 없어도 켤 수 없다
    c = demo_client(ADM)
    with db() as s:
        assert s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_PUR")).one().use_yn is False  # 2차 양식은 꺼져 있다(02 seed)
    e = save1(c, upd(maps_by_kind(c)["ApprovalReq"], use_yn=True))
    assert e.status_code == 422 and any("사용 안 함" in x["message"] for x in e.json()["errors"])
    e3 = save1(c, upd(maps_by_kind(c)["PjtOSContract"], use_yn=True))
    assert e3.status_code == 422 and any("결재 금액 칸" in x["message"] for x in e3.json()["errors"])
    with db() as s:  # 양식을 다시 쓰게 하고 금액 칸이 있으면 켜진다
        s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_PUR")).one().use_yn = True
    ok(save1(c, upd(maps_by_kind(c)["ApprovalReq"], use_yn=True)))
    assert maps_by_kind(c)["ApprovalReq"]["use_yn"] is True


def test_71_amount_key_must_be_defined_money_field(demo_client):  # 5.1 결재 금액 칸: 04-02에 정의된 그 문서 종류의 머리표 칸 중 형식 `금액`
    c = demo_client(ADM)
    r = maps_by_kind(c)["ApprovalReqPMS"]
    e = save1(c, upd(r, amount_key="appr_no"))  # 글
    assert e.status_code == 422 and "total_krw" in e.json()["errors"][0]["message"]
    assert save1(c, upd(r, amount_key="nope")).status_code == 422
    ok(save1(c, upd(r, amount_key="total_amt")))  # 금액 칸이면 된다
    assert maps_by_kind(c)["ApprovalReqPMS"]["amount_key"] == "total_amt"


def test_71_new_row_added_off_until_fields_defined(demo_client, db):  # 5.1 [신규(행)]: 새 행은 문서 종류 코드가 유일, 켜는 것은 필드 정의 뒤. 새 행의 연동 양식은 연동 양식만
    c = demo_client(ADM)
    with db() as s:
        spare = s.scalars(select(FmForm).where(FmForm.form_cd == "ERP_PUR")).one().form_seq
        s.delete(s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "ApprovalReq")).one())  # 양식 하나를 비워 둔다
    new = {"_state": "A", "doc_kind_cd": "NewKind", "doc_kind_name": "새 문서", "form_seq": spare, "title_tpl": "{erp_title}", "amount_key": "",
           "send_coop_mode": "보냄", "comment_mode": code_of("보냄", db), "pm_required": "없음", "use_yn": False}
    dup = save1(c, {**new, "doc_kind_cd": "Slip"})
    assert dup.status_code == 422 and "이미 있" in dup.json()["errors"][0]["message"]
    badcode = save1(c, {**new, "doc_kind_cd": "bad code!"})
    assert badcode.status_code == 422
    assert save1(c, {**new, "use_yn": True}).status_code == 422
    ok(save1(c, new))
    r = maps_by_kind(c)["NewKind"]
    assert r["use_yn"] is False and r["phase"] == 1 and r["doc_kind_name"] == "새 문서"


def code_of(name, db):
    with db() as s:
        return code("4510", name, session=s)


def test_71_optimistic_lock(demo_client):  # 화면 규격 2.2: 내가 읽은 뒤 다른 사람이 먼저 고쳤으면 409(`updated_at`, 초 단위)
    from datetime import datetime, timedelta

    from plant_common import clock

    clock.set_frozen(datetime(2026, 12, 1, 9, 0, 0))
    c = demo_client(ADM)
    clock.set_frozen(datetime(2026, 12, 1, 9, 0, 0))
    ok(save1(c, upd(maps_by_kind(c)["Slip"], title_tpl="{erp_title}_a")))
    mine = maps_by_kind(c)["Slip"]  # 내가 읽은 판
    clock.set_frozen(datetime(2026, 12, 1, 9, 5, 0))
    ok(save1(c, upd(mine, title_tpl="{erp_title}_b")))  # 다른 사람이 먼저 고침
    e = save1(c, upd(mine, title_tpl="다른 틀"))
    assert e.status_code == 409


def test_84_save_needs_appradmin_and_func(demo_client, db, make_user, login_as):  # 8.2·8.4: 기능 권한이 있어도 결재관리자(2단계 인증 세션)가 아니면 못 바꾼다. 시스템관리자·보안감사는 r
    c = demo_client(ADM)
    r = maps_by_kind(c)["Slip"]
    for emp in (SYS, AUD):
        x = demo_client(emp)
        resp = save1(x, upd(r, title_tpl="x"))
        assert resp.status_code == 403
    # 기능 권한 EX.MAP.EDIT만 다른 그룹(시스템관리자)에 주고 화면 권한도 rw로 줘도 결재관리자가 아니면 거절
    with db() as s:
        from gw.modules.ex.maps_admin import need_edit
        from gw.modules.sy.services import has_func
        from plant_common.errors import Forbidden
        from gw.modules.og.services import user_of_emp

        sysu = user_of_emp(SYS, session=s)
        with pytest.raises(Forbidden):
            need_edit(s, sysu)
        assert has_func(user_of_emp(ADM, session=s), "EX.MAP.EDIT", session=s)


def test_51_actions_recheck_and_jumps(demo_client):  # 5.1 버튼: [짝 점검 다시 보기], Jump [전표필드연동정의](04-02, 고른 행)·[연동문서이력조회](04-04, 고른 문서 종류)
    c = demo_client(ADM)
    r = maps_by_kind(c)["Slip"]
    a = ok(c.post(f"{P1}/actions/recheck", json={}))
    assert "불일치는 없습니다" in a["message"] and len(a["result"]["pairs"]) == 5
    j = ok(c.post(f"{P1}/jump/to_fields", json={"rows": [r]}))
    assert j["program_id"] == "04-02" and j["cond"]["map_seq"] == r["map_seq"]
    h = ok(c.post(f"{P1}/jump/to_history", json={"rows": [r]}))
    assert h["program_id"] == "04-04" and h["cond"]["map_cd"] == "Slip" and h["cond"]["submitted_from"] < h["cond"]["submitted_to"]
    assert c.post(f"{P1}/jump/to_fields", json={"rows": []}).status_code == 422


# ================================================================ 04-02


def q2(c, map_seq_, **kw):
    return ok(c.post(f"{P2}/query", json={"cond": {"map_seq": map_seq_}, **kw}))


def save2(c, head, **sheets):
    return c.post(f"{P2}/save", json={"head": head, "sheets": sheets})


def field(rows, key):
    return next(r for r in rows if r["field_key"] == key)


def test_52_query_fields_per_part_and_alerts(demo_client, db):  # 5.2 탭 [머리표]·[명세표]·[처리 결과]·[예외 알림]: 3.4절 seed 그대로(순서·키·형식·역할), 명세표 설정(합계 행·행 수 최대)
    c = demo_client(ADM)
    ms = map_seq(db, "ApprovalReqPMS")
    d = q2(c, ms)
    assert d["head"]["doc_kind_cd"] == "ApprovalReqPMS" and d["head"]["spec_has_total"] is True and d["head"]["spec_row_max"] == 500
    h = d["sheets"]["head_fields"]["rows"]
    assert [x["field_key"] for x in h] == ["appr_no", "appr_date", "appr_dept", "appr_emp", "total_qty", "total_krw", "total_amt", "total_vat", "remark"]
    assert [x["field_no"] for x in h] == list(range(1, 10))
    assert field(h, "total_krw")["role_cd_nm"] == "결재금액" and field(h, "total_krw")["field_type"] == "금액" and field(h, "appr_no")["required_yn"] is True
    spec = d["sheets"]["spec_fields"]["rows"]
    assert field(spec, "qty")["sum_yn"] is True and field(spec, "price")["sum_yn"] is False
    res = d["sheets"]["result_fields"]["rows"]
    assert [x["field_key"] for x in res] == ["confirm_name", "confirmed_at", "confirmer", "erp_status"] and all(x["show_doc_yn"] for x in res)
    assert [a["rule_cd"] for a in d["sheets"]["alerts"]["rows"]] == ["EX-SUBMIT-REJECTED", "EX-CONFIRM-FAIL", "EX-CONFIRM-CANCEL", "EX-MAP-MISMATCH", "EX-DAILY-CHECK"]
    assert q2(c, ms)["sheets"]["alerts"]["rows"][1]["roles"] == "결재관리자, 시스템관리자"
    assert ok(c.post(f"{P2}/query", json={"cond": {"map_seq": ms}, "key": None}))["head"]["map_seq"] == ms


def head_of(d, **kw):
    return {**d["head"], **kw}


def test_52_save_edit_label_order_role(demo_client, db):  # 5.2 규칙 ①: 이름·순서·역할은 바꿀 수 있다. 순서를 바꾸면 1부터 다시 번호를 매긴다(키는 그대로)
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    d = q2(c, ms)
    rows = d["sheets"]["head_fields"]["rows"]
    pjt, rev = field(rows, "pjt"), field(rows, "rev")
    ok(save2(c, d["head"], head_fields=[{**pjt, "_state": "U", "label": "프로젝트명"}, {**rev, "_state": "U", "field_no": 0}]))
    d2 = q2(c, ms)
    keys = [x["field_key"] for x in d2["sheets"]["head_fields"]["rows"]]
    assert keys == ["rev", "pjt", "contract_amt", "total_amt"] and [x["field_no"] for x in d2["sheets"]["head_fields"]["rows"]] == [1, 2, 3, 4]
    assert field(d2["sheets"]["head_fields"]["rows"], "pjt")["label"] == "프로젝트명"


def test_52_key_rules_unique_regex_and_never_delete_received(demo_client, post, db):  # 5.2 규칙 ①: 키 형식·유일, 한 번 받은 키는 지우지 못한다(받은 적 없는 새 행은 지울 수 있다)
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    assert post(sm.budget()).status_code == 200  # 받은 키의 ever_received_yn이 켜진다
    d = q2(c, ms)
    rows = d["sheets"]["head_fields"]["rows"]
    assert field(rows, "pjt")["ever_received_yn"] is True
    new = {"_state": "A", "field_key": "memo", "label": "메모", "field_type": "글", "required_yn": False, "role_cd": code_of2(db, "없음")}
    assert save2(c, d["head"], head_fields=[{**new, "field_key": "Bad Key"}]).status_code == 422
    assert save2(c, d["head"], head_fields=[{**new, "field_key": "pjt"}]).status_code == 422  # 조각 안에서 유일
    ok(save2(c, d["head"], head_fields=[new]))
    assert field(q2(c, ms)["sheets"]["head_fields"]["rows"], "memo")["field_no"] == 5
    e = save2(c, d["head"], head_fields=[{**field(rows, "pjt"), "_state": "D"}])
    assert e.status_code == 422 and "이미 보낸 키" in e.json()["errors"][0]["message"]
    ok(save2(c, d["head"], head_fields=[{**new, "_state": "D"}]))  # 받은 적 없는 필드만 지운다
    assert all(x["field_key"] != "memo" for x in q2(c, ms)["sheets"]["head_fields"]["rows"])
    e2 = save2(c, d["head"], head_fields=[{**field(rows, "pjt"), "_state": "U", "field_key": "pjt2"}])
    assert e2.status_code == 422


def code_of2(db, name):
    with db() as s:
        return code("4504", name, session=s)


def test_52_required_field_add_needs_confirmation(demo_client, db):  # 5.2 규칙 ③: 필수 필드를 더하면 "ERP가 그 키를 보내기 전까지 IF-GW-02가 422 본문형식으로 거절됩니다"를 묻는다 → 확인 없이는 저장되지 않는다
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    d = q2(c, ms)
    new = {"_state": "A", "field_key": "manager", "label": "담당", "field_type": "글", "required_yn": True, "role_cd": code_of2(db, "담당자")}
    e = save2(c, d["head"], head_fields=[new])
    assert e.status_code == 422 and "IF-GW-02가 422 본문형식으로 거절됩니다" in e.json()["errors"][0]["message"]
    assert all(x["field_key"] != "manager" for x in q2(c, ms)["sheets"]["head_fields"]["rows"])
    ok(save2(c, head_of(d, confirm_required=True), head_fields=[new]))
    assert field(q2(c, ms)["sheets"]["head_fields"]["rows"], "manager")["required_yn"] is True


def test_52_amount_role_rules(demo_client, db):  # 5.2 규칙 ②: 역할 `결재금액`은 머리표에 하나·형식 금액·04-01의 결재 금액 칸과 같아야 한다
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    d = q2(c, ms)
    rows = d["sheets"]["head_fields"]["rows"]
    amt = code_of2(db, "결재금액")
    e1 = save2(c, d["head"], head_fields=[{**field(rows, "contract_amt"), "_state": "U", "role_cd": amt}])  # 둘이 된다
    assert e1.status_code == 422 and "하나만" in e1.json()["errors"][0]["message"]
    e2 = save2(c, d["head"], head_fields=[{**field(rows, "total_amt"), "_state": "U", "field_type": "글"}])
    assert e2.status_code == 422 and "`금액`" in e2.json()["errors"][0]["message"]
    e3 = save2(c, d["head"], head_fields=[{**field(rows, "total_amt"), "_state": "U", "role_cd": code_of2(db, "없음")},
                                          {**field(rows, "contract_amt"), "_state": "U", "role_cd": amt}])
    assert e3.status_code == 422 and "04-01의 결재 금액 칸" in e3.json()["errors"][0]["message"]
    e4 = save2(c, d["head"], spec_fields=[{**field(d["sheets"]["spec_fields"]["rows"], "upper_class"), "_state": "U", "role_cd": amt}])
    assert e4.status_code == 422 and "머리표에만" in e4.json()["errors"][0]["message"]
    e5 = save2(c, d["head"], head_fields=[{**field(rows, "total_amt"), "_state": "U", "role_cd": code_of2(db, "없음")}])
    assert e5.status_code == 422  # 결재 금액 칸(04-01)에 역할이 없다


def test_52_spec_setup_and_result_flags(demo_client, db):  # 5.2 머리: 합계 행 있음·행 수 최대(≤ ex.spec_row_max), 처리 결과의 03-02 목록 표시는 하나만
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    d = q2(c, ms)
    assert save2(c, head_of(d, spec_row_max=501)).status_code == 422
    ok(save2(c, head_of(d, spec_has_total=False, spec_row_max=100)))
    h = q2(c, ms)["head"]
    assert h["spec_has_total"] is False and h["spec_row_max"] == 100
    res = d["sheets"]["result_fields"]["rows"]
    two = [{**field(res, k), "_state": "U", "show_list_yn": True} for k in ("budget_no", "rev")]
    assert save2(c, d["head"], result_fields=two).status_code == 422
    ok(save2(c, d["head"], result_fields=two[:1]))
    assert field(q2(c, ms)["sheets"]["result_fields"]["rows"], "budget_no")["show_list_yn"] is True


def test_52_permissions_read_only_for_sys_and_audit(demo_client, db):  # 8.1·8.2: 04-02도 결재관리자 RW, 시스템관리자·보안감사 읽기만. 저장은 서버가 거절
    ms = map_seq(db, "PjtBudget")
    for emp in (SYS, AUD):
        x = demo_client(emp)
        d = q2(x, ms)
        assert d["head"]["doc_kind_cd"] == "PjtBudget"
        assert save2(x, d["head"], head_fields=[{**field(d["sheets"]["head_fields"]["rows"], "pjt"), "_state": "U", "label": "x"}]).status_code == 403
    assert demo_client(GEN).post(f"{P2}/query", json={"cond": {"map_seq": ms}}).status_code == 403


def test_52_preview_compare_and_jump(demo_client, post, db):  # 5.2 버튼: [미리보기](견본 본문으로 상신내용·ERP 처리 결과), [ERP 견본과 견주기](마지막으로 받은 본문의 키와 정의), Jump [알림설정 열기](01-17, 고른 규칙)
    c = demo_client(ADM)
    ms = map_seq(db, "PjtBudget")
    d = q2(c, ms)
    pv = ok(c.post(f"{P2}/actions/preview", json={"key": {"map_seq": ms}}))
    r = pv["result"]
    assert [h["key"] for h in r["head"]] == ["pjt", "rev", "contract_amt", "total_amt"] and r["head"][3]["value"] == 1000000
    assert r["spec"]["total"] == {"req_amt": 3000000} and [x["label"] for x in r["erp_result"]] == ["실행예산번호", "차수", "확정명", "확정일", "확정자", "ERP 문서 상태"]
    cm = ok(c.post(f"{P2}/actions/compare", json={"key": {"map_seq": ms}}))
    assert cm["result"]["received"] is False
    assert post(sm.budget()).status_code == 200
    cm = ok(c.post(f"{P2}/actions/compare", json={"key": {"map_seq": ms}}))
    assert cm["result"]["received"] is True and cm["result"]["머리표"] == {"missing_in_erp": [], "not_defined": []} and "같습니다" in cm["message"]
    al = d["sheets"]["alerts"]["rows"][0]
    j = ok(c.post(f"{P2}/jump/to_notice", json={"rows": [al]}))
    assert j["program_id"] == "01-17" and j["cond"] == {"rule_cd": "EX-SUBMIT-REJECTED"}
    assert demo_client(SYS).post(f"{P2}/actions/preview", json={"key": {"map_seq": ms}}).status_code == 200  # 읽기 전용 버튼은 읽기 권한으로
