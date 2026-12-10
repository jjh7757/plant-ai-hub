"""02-07 결재선 지정 창 JSON API (02 5.7절, 7.3·7.7·7.8절, 8.3·8.4절, 9.3절): `POST /api/v1/gw/al/line/suggest`·`line/validate`·`line/emp-check`,
`GET/POST /al/my-fav-lines`, `…/{id}/preview`·`load`·`rename`, `DELETE …/{id}`. 로그인부터 부른다. 기안자는 세션의 사원이고 요청의 기안자 칸은 믿지 않는다.
견본 기안자는 김도윤(PM팀 대리)이다. 시각은 2027-01-08(로그인도 그 안에서)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock

from gw.modules.al.models import AlFavLine
from gw.modules.fm.models import FmForm
from gw.modules.og.seed.s310_people import DEMO_PASSWORD

from .helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, mk_form, mk_rule, reg_row, step

API = "/api/v1/gw/al"
NOW = datetime(2027, 1, 8, 10, 12)


@pytest.fixture(autouse=True)
def _now():
    with clock.freeze(NOW):
        yield


@pytest.fixture()
def who(login_as):
    return lambda emp: login_as(emp, DEMO_PASSWORD)


def ok(r, code=200):
    assert r.status_code == code, f"{r.status_code} {r.text[:500]}"
    return r.json()


def fseq(db, cd="GEN_DRAFT"):
    with db() as s:
        return s.scalar(select(FmForm.form_seq).where(FmForm.form_cd == cd))


def lines_of(sug):
    return {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in sug["steps"]], "receivers": [], "viewers": []}


def validate(c, db, lines, *, cd="GEN_DRAFT", **extra):
    return c.post(f"{API}/line/validate", json={"form_seq": fseq(db, cd), "lines": lines, **extra})


# ---------------------------------------------------------------- 추천

def test_97_suggest_uses_session_drafter(who, db):  # 9.3: 기안자 칸은 서버가 로그인한 사람으로 채운다(요청의 값을 믿지 않는다)
    c = who(KIM)
    mine = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db)}))
    assert [x["emp_no"] for x in mine["steps"]][:2] == [JUNG, BAE] and mine["rule_cd"] == "R4"
    forged = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db), "drafter_emp_no": LEE, "draft_dept_cd": "D500", "owner_emp_no": LIM}))
    assert forged["steps"] == mine["steps"]  # 이하늘(구매팀)로 속여도 김도윤의 결재선이다
    other = ok(who(LEE).post(f"{API}/line/suggest", json={"form_seq": fseq(db)}))
    assert other["steps"][0]["emp_no"] == NOH


def test_97_suggest_form_must_be_usable(who, db):  # 쓸 수 없는 양식은 404, 양식이 없으면 422
    c = who(KIM)
    assert c.post(f"{API}/line/suggest", json={"form_seq": 999999}).status_code == 404
    assert c.post(f"{API}/line/suggest", json={}).status_code == 422
    assert c.post(f"{API}/line/suggest", json={"form_seq": fseq(db, "ERP_PUR")}).status_code == 404  # 사용 안 함(2차) 양식
    assert c.post(f"{API}/line/suggest", json={"form_seq": fseq(db, "GEN_APPR"), "amount": "abc"}).status_code == 422


def test_97_suggest_amount_cuts_at_final_approver(who, db):  # 금액이 정하는 전결 구간(7.5절)이 추천에 반영된다
    c = who(KIM)
    low = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db, "GEN_APPR"), "amount": 1000000}))
    high = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db, "GEN_APPR"), "amount": 900000000}))
    assert len(low["steps"]) < len(high["steps"]) and low["reg_row_no"] != high["reg_row_no"]


# ---------------------------------------------------------------- 검증

def test_78_validate_suggested_line_is_ok(who, db):  # 추천 그대로면 막음이 없다
    c = who(KIM)
    sug = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db)}))
    v = ok(validate(c, db, lines_of(sug)))
    assert v["ok"] is True and v["diff"] == [] and v["diff_text"] == "추천과 같음" and v["rule_seq"] and v["reg_rev"] == 1


def test_78_validate_diff_text_and_checks(who, db):  # 더한 칸·중복·기안자 본인: 7.8절 검사와 "추천과 다름 n곳" 문장
    c = who(KIM)
    sug = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db)}))
    base = lines_of(sug)
    plus = {**base, "approvals": base["approvals"] + [{"order": 99, "line_kind": "협조", "emp_no": LEE}]}
    v = ok(validate(c, db, plus))
    assert any(d["change"] == "더함" and d["emp_no"] == LEE for d in v["diff"]) and v["diff_text"].startswith("추천과 다름 1곳:")
    assert [i["code"] for i in v["items"] if i["level"] == "막음"] == ["마지막이 협조"]  # 마지막 칸이 협조
    assert v["ok"] is False
    dup = {**base, "approvals": base["approvals"] + [dict(base["approvals"][0], order=50)]}
    assert "중복" in [i["code"] for i in ok(validate(c, db, dup))["items"]]
    me = {**base, "approvals": [{"order": 1, "line_kind": "결재", "emp_no": KIM}] + base["approvals"]}
    assert "기안자 본인" in [i["code"] for i in ok(validate(c, db, me))["items"]]  # 기안자는 세션의 김도윤
    assert ok(validate(c, db, {"approvals": []}))["ok"] is False  # 결재 칸 없음


def test_78_validate_ignores_client_suggested_and_drafter(who, db):  # 추천은 서버가 만든다: 요청의 suggested·drafter로 검증을 속일 수 없다
    c = who(KIM)
    sug = ok(c.post(f"{API}/line/suggest", json={"form_seq": fseq(db)}))
    short = {"approvals": [x for x in lines_of(sug)["approvals"] if x["emp_no"] != BAE], "receivers": [], "viewers": []}
    r = ok(validate(c, db, short, suggested={"steps": [], "receivers": [], "viewers": []}, drafter_emp_no=LEE))
    assert r["diff"] and any(d["change"] == "뺌" and d["emp_no"] == BAE for d in r["diff"])  # 가짜 추천(빈 목록)이 아니라 서버의 추천과 견줬다
    assert "추천 칸 뺌" in [i["code"] for i in r["items"]]


def test_78_validate_edit_scope_fixed_form(who, db):  # 수정 범위 `고정` 양식은 결재·협조가 추천과 다르면 막음
    with db() as s:
        fs = mk_form(s, "T07FIX", scope="고정")
        mk_rule(s, fs, [step("결재", "기안자부서장", "팀장", missing="위로 올리기"), step("결재", "직책", "대표", duty="대표")])
        reg_row(s, fs, min_duty="대표")
        s.commit()
    c = who(KIM)
    sug = ok(c.post(f"{API}/line/suggest", json={"form_seq": fs}))
    ok_ = ok(c.post(f"{API}/line/validate", json={"form_seq": fs, "lines": lines_of(sug)}))
    assert ok_["ok"] is True, ok_["items"]
    cut = {"approvals": lines_of(sug)["approvals"][:1], "receivers": [], "viewers": []}
    bad = ok(c.post(f"{API}/line/validate", json={"form_seq": fs, "lines": cut}))
    assert bad["ok"] is False and "수정 범위" in [i["code"] for i in bad["items"] if i["level"] == "막음"]


def test_97_validate_errors(who, db):
    c = who(KIM)
    assert c.post(f"{API}/line/validate", json={"form_seq": 999999, "lines": {}}).status_code == 404
    assert c.post(f"{API}/line/validate", json={"form_seq": fseq(db, "GEN_APPR"), "lines": {"approvals": []}}).status_code == 422  # 금액 양식인데 금액 없음


# ---------------------------------------------------------------- 사람 자격 확인

def test_53_emp_check(who, db, make_user):  # 조직도 탭: 결재선에 넣을 수 있는지·사유·부재 배지(기간과 대결자만, 사유는 주지 않는다)
    make_user("T9101", work_status="퇴직", emp_no="T9101", dept="D120", name="퇴사자")
    with db() as s:
        a = absence(s, LIM, date(2027, 1, 8), date(2027, 1, 19), JO, status="진행", reason="병가")
        a.reason_text = "수술"
        s.commit()
    c = who(KIM)
    rows = ok(c.post(f"{API}/line/emp-check", json={"emp_nos": [JUNG, "T9101", "X250031", LIM, "NOPE"]}))["rows"]
    by = {r["emp_no"]: r for r in rows}
    assert by[JUNG]["ok"] is True and by[JUNG]["label"].startswith("정민아 부장") and by[JUNG]["absence"] is None
    assert by["T9101"]["ok"] is False and by["T9101"]["reason"] == "재직 아님"
    assert by["X250031"]["ok"] is False and by["X250031"]["reason"] == "외부직원"
    assert by["NOPE"]["ok"] is False and by["NOPE"]["reason"] == "사원 아님"
    ab = by[LIM]["absence"]
    assert ab["to_date"] == "2027-01-19" and ab["delegate_label"].startswith("조현우") and "reason" not in ab and "병가" not in str(by[LIM])
    # 통제기술 등급 자격은 요청의 등급으로 본다
    g = ok(c.post(f"{API}/line/emp-check", json={"emp_nos": [JUNG, KANG], "sec_grade": "통제기술"}))["rows"]
    assert {x["emp_no"]: x["ok"] for x in g} == {JUNG: False, KANG: True}


# ---------------------------------------------------------------- 즐겨찾는 결재선 (7.7절)

def items(*pairs):
    return [{"line_kind": k, "emp_no": e} for k, e in pairs]


def make_fav(c, name="내 기안 라인", **over):
    body = {"name": name, "items": items(("결재", JUNG), ("결재", BAE), ("결재", KANG))}
    body.update(over)
    return ok(c.post(f"{API}/my-fav-lines", json=body))


def test_77_save_list_and_form_filter(who, db):  # 저장: 이름은 주인 안에서 유일, ☐이 양식에서만 보임. 목록은 마지막 사용 순
    c = who(KIM)
    a = make_fav(c, "모든 양식")
    b = make_fav(c, "기안서 전용", form_seq=fseq(db))
    assert a["items"] == 3 and b["fav_name"] == "기안서 전용"
    assert c.post(f"{API}/my-fav-lines", json={"name": "모든 양식", "items": items(("결재", JUNG))}).status_code == 409  # 같은 이름
    assert c.post(f"{API}/my-fav-lines", json={"name": "", "items": items(("결재", JUNG))}).status_code == 422
    assert c.post(f"{API}/my-fav-lines", json={"name": "빈 것", "items": []}).status_code == 422
    assert c.post(f"{API}/my-fav-lines", json={"name": "기안 줄", "items": items(("기안", KIM))}).status_code == 422  # 기안 줄은 넣지 않는다
    rows = ok(c.get(f"{API}/my-fav-lines"))["rows"]
    names = {x["fav_name"]: x["form_name"] for x in rows}
    assert set(names) == {"모든 양식", "기안서 전용"} and names["모든 양식"] == "모든 양식" and names["기안서 전용"] != "모든 양식"
    only = ok(c.get(f"{API}/my-fav-lines", params={"form_seq": fseq(db, "GEN_APPR")}))["rows"]
    assert [x["fav_name"] for x in only] == ["모든 양식"]  # 다른 양식 전용은 빠진다
    assert c.get(f"{API}/my-fav-lines", params={"form_seq": 999999}).status_code == 404


def test_77_max_per_owner(who, db):  # 사람마다 `al.fav_max`(20)개
    c = who(KIM)
    for i in range(20):
        make_fav(c, f"라인 {i}", items=items(("결재", JUNG)))
    assert c.post(f"{API}/my-fav-lines", json={"name": "스물한째", "items": items(("결재", JUNG))}).status_code == 422


def test_83_favorites_are_private(who, db):  # 8.3·8.4: 남의 즐겨찾는 결재선은 목록에도 없고, 불러오기·미리보기·이름 바꾸기·지우기 모두 404
    a = make_fav(who(KIM))["fav_seq"]
    c = who(LEE)
    assert ok(c.get(f"{API}/my-fav-lines"))["rows"] == []
    g = fseq(db)
    assert c.get(f"{API}/my-fav-lines/{a}/preview", params={"form_seq": g}).status_code == 404
    assert c.post(f"{API}/my-fav-lines/{a}/load", json={"form_seq": g}).status_code == 404
    assert c.post(f"{API}/my-fav-lines/{a}/rename", json={"name": "내 것"}).status_code == 404
    assert c.delete(f"{API}/my-fav-lines/{a}").status_code == 404
    # 본문의 주인 칸으로 남의 이름으로 저장할 수 없다: 저장하면 세션의 사원이 주인이다
    ok(c.post(f"{API}/my-fav-lines", json={"name": "이하늘 것", "owner_emp_no": KIM, "items": items(("결재", NOH))}))
    with db() as s:
        assert [f.owner_emp_no for f in s.scalars(select(AlFavLine).where(AlFavLine.fav_name == "이하늘 것"))] == [LEE]
    assert [x["fav_name"] for x in ok(who(KIM).get(f"{API}/my-fav-lines"))["rows"]] == ["내 기안 라인"]  # 김도윤에게는 보이지 않는다


def test_77_rename_and_delete(who, db):
    c = who(KIM)
    a = make_fav(c)["fav_seq"]
    make_fav(c, "다른 이름", items=items(("결재", JUNG)))
    assert ok(c.post(f"{API}/my-fav-lines/{a}/rename", json={"name": "새 이름"}))["fav_name"] == "새 이름"
    assert c.post(f"{API}/my-fav-lines/{a}/rename", json={"name": "다른 이름"}).status_code == 409
    assert c.post(f"{API}/my-fav-lines/{a}/rename", json={"name": " "}).status_code == 422
    assert ok(c.delete(f"{API}/my-fav-lines/{a}")) == {"fav_seq": a, "deleted": True}
    assert [x["fav_name"] for x in ok(c.get(f"{API}/my-fav-lines"))["rows"]] == ["다른 이름"]
    assert c.delete(f"{API}/my-fav-lines/{a}").status_code == 404


def test_77_load_checks_each_slot_now(who, db, make_user):  # 불러오기: 자격이 없는 칸은 빼고 사유, 부서가 바뀌면 안내, 부재 중이면 대결 예고
    make_user("T9102", work_status="재직", emp_no="T9102", dept="D120", name="곧퇴사", duty="파트장")
    c = who(KIM)
    fav = ok(c.post(f"{API}/my-fav-lines", json={"name": "점검용", "items": items(("결재", JUNG), ("협조", "T9102"), ("결재", LIM), ("결재", KANG))}))
    with db() as s:
        from gw.modules.og.models import OgEmp
        from plant_common.codes import code
        s.scalars(select(OgEmp).where(OgEmp.emp_no == "T9102")).one().work_status = code("2003", "퇴직", session=s)
        absence(s, LIM, date(2027, 1, 8), date(2027, 1, 19), JO, status="진행")
        s.commit()
    out = ok(c.post(f"{API}/my-fav-lines/{fav['fav_seq']}/load", json={"form_seq": fseq(db)}))
    assert [x["emp_no"] for x in out["approvals"]] == [JUNG, LIM, KANG] and [x["order"] for x in out["approvals"]] == [1, 2, 3]
    assert [(x["emp_no"], x["reason"]) for x in out["removed"]] == [("T9102", "퇴직")]
    lim = next(x for x in out["approvals"] if x["emp_no"] == LIM)
    assert lim["notes"] and lim["notes"][0].startswith("부재 2027-01-08 ~ 2027-01-19 → 조현우")  # 대결 예고
    assert out["edit_scope"] == "자유"
    # 불러온 줄은 line/validate의 lines로 바로 넘길 수 있다
    v = ok(validate(c, db, {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in out["approvals"]],
                            "receivers": out["receivers"], "viewers": out["viewers"]}))
    assert "대결 예고" in [i["code"] for i in v["items"]]


def test_77_load_counts_use_but_preview_does_not(who, db):  # 쓴 기록(use_count·last_used_at)은 불러올 때만 오른다. 미리보기는 올리지 않는다
    c = who(KIM)
    a = make_fav(c)["fav_seq"]
    g = fseq(db)
    pv = ok(c.get(f"{API}/my-fav-lines/{a}/preview", params={"form_seq": g}))
    assert len(pv["approvals"]) == 3
    with db() as s:
        f = s.get(AlFavLine, a)
        assert (f.use_count, f.last_used_at) == (0, None)
    ok(c.post(f"{API}/my-fav-lines/{a}/load", json={"form_seq": g}))
    with db() as s:
        f = s.get(AlFavLine, a)
        assert f.use_count == 1 and f.last_used_at == NOW
    assert ok(c.get(f"{API}/my-fav-lines"))["rows"][0]["use_count"] == 1


def test_77_load_edit_scope_fixed_and_add_only(who, db):  # 수정 범위: `고정`은 수신·열람만, `더하기만`은 추천 칸 뒤에 즐겨찾기의 다른 사람을 붙인다
    with db() as s:
        fix = mk_form(s, "T07FX2", scope="고정")
        add = mk_form(s, "T07ADD", scope="더하기만", no_head="TS2")
        for f in (fix, add):
            mk_rule(s, f, [step("결재", "기안자부서장", "팀장", missing="위로 올리기"), step("결재", "직책", "대표", duty="대표")])
            reg_row(s, f, min_duty="대표")
        s.commit()
    c = who(KIM)
    fav = ok(c.post(f"{API}/my-fav-lines", json={"name": "혼합", "items": items(("결재", JUNG), ("결재", NOH), ("수신", LEE), ("열람", HWANG))}))["fav_seq"]
    f1 = ok(c.post(f"{API}/my-fav-lines/{fav}/load", json={"form_seq": fix}))
    assert f1["approvals"] == [] and [x["emp_no"] for x in f1["receivers"]] == [LEE] and [x["emp_no"] for x in f1["viewers"]] == [HWANG]
    assert f1["notes"] and "수신·열람만" in f1["notes"][0]
    f2 = ok(c.post(f"{API}/my-fav-lines/{fav}/load", json={"form_seq": add}))
    assert [x["emp_no"] for x in f2["approvals"]] == [JUNG, KANG, NOH]  # 추천(정민아, 강태호) 뒤에 추천에 없는 노은정


def test_97_load_form_must_be_usable(who, db):
    c = who(KIM)
    a = make_fav(c)["fav_seq"]
    assert c.post(f"{API}/my-fav-lines/{a}/load", json={"form_seq": 999999}).status_code == 404
    assert c.post(f"{API}/my-fav-lines/{a}/load", json={}).status_code == 422


def test_97_csrf_and_login(who, db, client):  # 상태를 바꾸는 주소는 CSRF 없이는 403, 로그인 없이는 401
    assert client.post(f"{API}/line/suggest", json={"form_seq": 1}).status_code == 401
    c = who(KIM)
    c.headers.pop("X-CSRF-Token")
    for r in (c.post(f"{API}/line/suggest", json={"form_seq": fseq(db)}), c.post(f"{API}/my-fav-lines", json={"name": "a", "items": []}),
              c.delete(f"{API}/my-fav-lines/1")):
        assert r.status_code == 403
