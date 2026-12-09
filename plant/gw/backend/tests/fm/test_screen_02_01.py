"""02-01 양식관리 (02 5.1절, 7.1절, 8.1·8.2절): 화면 권한, 왼쪽 목록과 탭, 저장·삭제, [사용 안 함]·[복사하여 새 양식]·[번호 머리 바꾸기]·[미리보기], 연동 양식의 제약,
`FM-FORM-CHANGE` 알림. 시연 seed(양식 일곱)가 있다는 전제다."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code

from gw.modules.fm import services as fm
from gw.modules.fm.models import FmForm, FmFormScope, FmNoHeadHist
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.og.models import OgDept
from gw.modules.sy.models import SyFunc, SyGroupFuncAuth, SyUserGroup
from gw.modules.sy.services import next_no

URL = "/api/v1/gw/fm/02-01"


@pytest.fixture()
def adm(make_user, login_as):
    make_user("t021adm", ["APPRADMIN"], emp_no="T021ADM")
    return login_as("t021adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t021aud", ["AUDIT"])
    return login_as("t021aud")


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t021sys", ["SYSADMIN"])
    return login_as("t021sys")


def q(c, key=None, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}, "key": key, "from": "form" if key else None})
    assert r.status_code == 200, r.text
    return r.json()


def rows(c, **cond):
    return {r["form_cd"]: r for r in q(c, cond=cond)["sheets"]["form"]["rows"]}


def seq(c, cd):
    return rows(c)[cd]["form_seq"]


def detail(c, cd):
    return q(c, {"form_seq": seq(c, cd)})


def new_head(**over):
    h = {"_state": "A", "form_cd": "TNEW", "form_name": "시험 양식", "form_kind": code("2501", "일반"), "default_grade": code("1508", "사내"),
         "retain_years": 10, "title_tpl": "{form_name}_{dept_name}", "title_editable": True, "edit_scope": code("2505", "자유"),
         "allow_copy": True, "tpl_seq": None, "no_head": "TNW", "scope_mode": "전사"}
    h.update(over)
    return h


def tpl_seq(c, tpl_cd):
    with_help = c.get("/api/v1/gw/sy/codehelp/fm_tpl", params={"q": tpl_cd, "ctx": json.dumps({"form_kind": "일반" if not tpl_cd.startswith("TPL_ERP") else "연동"})})
    assert with_help.status_code == 200, with_help.text
    return next(r["fm_tpl_seq"] for r in with_help.json()["rows"] if r["fm_tpl_cd"] == tpl_cd)


def create(c, **over):
    tpl = over.pop("tpl", "TPL_DRAFT")
    h = new_head(**over)
    if "tpl_seq" not in over:
        h["tpl_seq"] = tpl_seq(c, tpl)
    return c.post(URL + "/save", json={"head": h, "sheets": {}})


def change_items(db, rule_cd="FM-FORM-CHANGE"):
    with db() as s:
        return s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd)).all()


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth(adm, auditor, sysadm, make_user, login_as):  # 8.1: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기, 일반 사원은 열 수 없다
    assert adm.get(URL + "/def").json()["auth"]["can_rw"]
    for c in (auditor, sysadm):
        d = c.get(URL + "/def").json()
        assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
        assert not ({"new", "save", "delete"} & set(d["def"]["buttons"])) and d["def"]["actions"][-1]["label"] == "미리보기"
        assert [a["label"] for a in d["def"]["actions"]] == ["미리보기"]  # 읽기만: 미리보기 말고는 버튼이 없다
    make_user("t021gen", [])
    assert login_as("t021gen").get(URL + "/def").status_code == 403


def test_81_read_only_cannot_save(auditor, sysadm):
    for c in (auditor, sysadm):
        assert c.post(URL + "/save", json={"head": new_head(), "sheets": {}}).status_code == 403
        assert c.post(URL + "/actions/disable", json={"key": {"form_seq": 1}}).status_code == 403
        assert c.post(URL + "/delete", json={"key": {"form_seq": 1}}).status_code == 403


def test_51_definition(adm):  # 5.1: 탭·버튼·Jump·조회조건·왼쪽 시트 열
    d = adm.get(URL + "/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["기본", "본문 틀", "번호 머리", "사용 범위", "결재선 규칙", "전결 규정"]
    assert {"new", "query", "save", "delete"} <= set(d["buttons"])
    assert [a["label"] for a in d["actions"]] == ["사용 안 함", "다시 사용", "복사하여 새 양식", "번호 머리 바꾸기", "미리보기"]
    assert [j["label"] for j in d["jumps"]] == ["결재선규칙", "전결규정", "직인관리"]
    assert [j["target"] for j in d["jumps"]] == ["02-03", "02-04", "02-02"]
    assert [f["label"] for f in d["cond"]] == ["양식종류", "사용 여부", "양식 이름", "차수"]
    vis = lambda sid: [c["label"] for sh in d["sheets"] if sh["id"] == sid for c in sh["columns"] if not c.get("hidden")]  # noqa: E731
    assert vis("form") == ["순서", "양식코드", "양식 이름", "종류", "연동 문서 종류", "번호 머리", "사용", "자주 쓰는 양식 순서", "진행 중 문서 수",
                           "전체 문서 수", "연동 작성 건 수", "차수"]
    assert vis("hist") == ["머리", "시작일", "종료일", "바꾼 사람", "사유"] and vis("scope") == ["부서", "부서코드", "부서명", "아래 부서 포함"]
    assert d["change_log"]["tables"] == ["fm_form", "fm_form_scope", "fm_no_head_hist"]
    labels = {f["label"] for f in d["head"]["fields"]}
    assert {"양식코드", "양식 이름", "양식종류", "문서 종류", "사용 여부", "기본 등급", "보존 연한", "제목 틀", "제목을 기안자가 고칠 수 있음", "결재선 수정 범위",
            "결재 금액 칸", "복사하여 작성 허용", "자주 쓰는 양식(전사)", "자주 쓰는 양식 순서", "작성 안내", "직인", "정렬 순서", "비고", "본문 틀", "번호 머리",
            "올해 줄기", "마지막 일련번호", "사용 범위"} <= labels


# ---------------------------------------------------------------- 조회

def test_51_list_seed_forms_and_usage(adm):  # 3.3 seed 일곱, 연동 양식의 연동 문서 종류·작성 건 수(04 등록 자리), 문서 수(03 등록 자리)
    appr = seq(adm, "GEN_APPR")  # 등록 전에 읽는다(등록한 처리 안에서 다시 조회하면 끝없이 돈다)
    fm.register_form_usage_check("doc_counts", lambda fs: {"open": 2 if fs == appr else 0, "total": 5 if fs == appr else 0})
    fm.register_form_usage_check("open_drafts", lambda fs: {"drafts": 3})
    fm.register_form_usage_check("is_erp", lambda fs: {"is_erp": True, "doc_kind_cd": "ApprovalReqPMS", "map_use": True})
    r = rows(adm)
    assert list(r) == ["GEN_DRAFT", "GEN_APPR", "ERP_PJT_PUR", "ERP_PJT_BGT", "ERP_SLIP", "ERP_PUR", "ERP_PJT_OSC"]
    assert (r["GEN_APPR"]["open_count"], r["GEN_APPR"]["total_count"], r["GEN_APPR"]["no_head"]) == (2, 5, "GAP")
    assert r["GEN_APPR"]["doc_kind_cd"] is None and r["GEN_APPR"]["drafts_count"] is None  # 일반 양식은 비운다
    assert (r["ERP_SLIP"]["doc_kind_cd"], r["ERP_SLIP"]["drafts_count"], r["ERP_SLIP"]["form_kind_nm"]) == ("ApprovalReqPMS", 3, "연동")
    assert r["ERP_PUR"]["use_yn"] is False and r["ERP_PUR"]["phase"] == 2 and r["GEN_DRAFT"]["quick_order"] == 1


def test_51_list_filters(adm):  # 조회조건: 양식종류, 사용 여부, 양식 이름(일부), 차수
    assert list(rows(adm, form_kind=code("2501", "일반"))) == ["GEN_DRAFT", "GEN_APPR"]
    assert set(rows(adm, use_filter="사용 안 함")) == {"ERP_PUR", "ERP_PJT_OSC"}
    assert list(rows(adm, form_name="품의서")) == ["GEN_APPR", "ERP_PJT_PUR", "ERP_PJT_BGT", "ERP_PUR", "ERP_PJT_OSC"]
    assert list(rows(adm, form_name="전표")) == ["ERP_SLIP"]
    assert set(rows(adm, phase=2)) == {"ERP_PUR", "ERP_PJT_OSC"}


def test_51_detail_basic_tab(adm):  # [기본] 탭의 값: 품의서
    h = detail(adm, "GEN_APPR")["head"]
    assert (h["form_cd"], h["form_name"], h["form_kind_nm"], h["doc_type"], h["use_yn"], h["default_grade_nm"], h["retain_years"]) == (
        "GEN_APPR", "품의서", "일반", "BASIC", True, "사내", 10)
    assert (h["edit_scope_nm"], h["amount_src"], h["allow_copy"], h["quick_yn"], h["quick_order"], h["seal_name"]) == (
        "자유", "body:2:amount:sum", True, True, 2, None)
    assert h["title_tpl"] == "{form_name}_{dept_name}_{yyyymmdd}" and h["title_editable"] is True
    assert "body:2:amount:sum (명세표 금액 합계)" in h["amount_choices"] and h["updated_at"]
    d = detail(adm, "GEN_DRAFT")["head"]
    assert d["seal_name"] == "대표이사 직인(사용인감)"  # 직인은 02-02에서 정한다(회색)
    e = detail(adm, "ERP_SLIP")["head"]
    assert (e["amount_src"], e["allow_copy"], e["title_editable"], e["form_kind_nm"], e["amount_choices"]) == ("erp", False, False, "연동", "ERP 금액(회색)")


def test_51_detail_tpl_tab_read_only(adm):  # [본문 틀] 탭: 틀·조각 목록·칸 목록(읽기만)
    r = detail(adm, "GEN_APPR")
    h = r["head"]
    assert (h["tpl_cd"], h["tpl_nm"]) == ("TPL_APPR", "품의서")
    parts = r["sheets"]["parts"]["rows"]
    assert [(p["part_no"], p["kind"], p["src"], p["required"], p["row_range"], p["sum"]) for p in parts] == [
        (1, "머리표", "입력", True, None, False), (2, "명세표", "입력", True, "1~100", True), (3, "자유 본문", "입력", True, None, False)]
    flds = {(f["part_no"], f["key"]): f for f in r["sheets"]["tplfields"]["rows"]}
    a = flds[(2, "amount")]
    assert (a["label"], a["type"], a["sum"], a["calc_expr"], a["amount"]) == ("금액", "금액", True, "qty*unit_price", True)
    assert flds[(2, "qty")]["size"] == "소수 2" and flds[(1, "pjt_no")]["size"] == 20
    erp = detail(adm, "ERP_SLIP")["sheets"]["parts"]["rows"]
    assert [(p["kind"], p["src"]) for p in erp] == [("머리표", "ERP"), ("명세표", "ERP")]
    sheets = adm.get(URL + "/def").json()["def"]["sheets"]
    assert all(not s["editable"] for s in sheets if s["id"] in ("parts", "tplfields", "hist", "rules", "regs"))  # 1차는 읽기만


def test_51_detail_no_head_tab(adm, db):  # [번호 머리] 탭: 지금 머리, 이력, 올해 줄기와 마지막 일련번호(01 sy_ext_key_seq의 AP_DOC_NO 행)
    r = detail(adm, "GEN_DRAFT")
    h = r["head"]
    year = clock.today().year
    assert (h["no_head"], h["no_stem"], h["no_last"]) == ("GDR", f"GDR-{year}-", 0)
    [x] = r["sheets"]["hist"]["rows"]
    assert (x["no_head"], x["valid_from"], x["valid_to"], x["reason"]) == ("GDR", "2026-03-02", None, "양식 만들기")
    with db() as s:
        assert next_no("AP_DOC_NO", clock.today(), "GDR", session=s).startswith(f"GDR-{year}-0001")
        assert next_no("AP_DOC_NO", clock.today(), "GDR", session=s).endswith("0002")
    assert detail(adm, "GEN_DRAFT")["head"]["no_last"] == 2


def test_51_detail_rules_and_regs_tabs(adm):  # [결재선 규칙]·[전결 규정] 탭(읽기): 이 양식의 규칙 행, 오늘 적용되는 판의 이 양식 행
    r = detail(adm, "ERP_PJT_PUR")
    rules = r["sheets"]["rules"]["rows"]
    assert rules and rules[0]["rule_cd"] == "R1" and rules[0]["steps_text"] and rules[0]["cond_summary"]
    regs = detail(adm, "GEN_APPR")["sheets"]["regs"]["rows"]
    assert regs and all(x["band"] and x["min_duty"] for x in regs)
    assert any("미만" in x["band"] or "이상" in x["band"] or "없음" in x["band"] for x in regs)


def test_51_detail_scope_tab(adm):  # [사용 범위] 탭: 전사, 연동 양식은 안내 문구
    h = detail(adm, "GEN_DRAFT")["head"]
    assert h["scope_mode"] == "전사" and h["scope_note"] is None and detail(adm, "GEN_DRAFT")["sheets"]["scope"]["rows"] == []
    assert detail(adm, "ERP_SLIP")["head"]["scope_note"] == "ERP의 [결재상신]으로만 작성합니다"


def test_51_query_missing_is_404(adm):
    assert adm.post(URL + "/query", json={"cond": {}, "key": {"form_seq": 99999}}).status_code == 404


def test_51_tpl_codehelp_same_kind_only(adm):  # [본문 틀] 코드도움: 같은 양식종류의 사용 중 틀
    def tpls(kind):
        r = adm.get("/api/v1/gw/sy/codehelp/fm_tpl", params={"ctx": json.dumps({"form_kind": kind})})
        assert r.status_code == 200, r.text
        return {x["fm_tpl_cd"] for x in r.json()["rows"]}

    assert tpls("일반") == {"TPL_DRAFT", "TPL_APPR"} and tpls(code("2501", "일반")) == {"TPL_DRAFT", "TPL_APPR"}
    assert tpls("연동") == {"TPL_ERP_PJT_PUR", "TPL_ERP_PJT_BGT", "TPL_ERP_SLIP", "TPL_ERP_PUR", "TPL_ERP_PJT_OSC"}


# ---------------------------------------------------------------- 저장(만들기)

def test_51_create_general_form(adm, db):  # 5.1 저장: 일반 양식을 만들면 번호 머리 이력 첫 행, 사용 범위 전사
    r = create(adm)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    h = q(adm, key)["head"]
    assert (h["form_cd"], h["form_name"], h["use_yn"], h["no_head"], h["tpl_cd"], h["scope_mode"], h["retain_years"]) == (
        "TNEW", "시험 양식", True, "TNW", "TPL_DRAFT", "전사", 10)
    with db() as s:
        [hist] = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == key["form_seq"])).all()
        assert (hist.no_head, hist.valid_to) == ("TNW", None)
        assert s.get(FmForm, key["form_seq"]).draft_all is True


def test_71_create_rules(adm):  # 7.1 이름·종류·번호 머리·본문 틀: 어기면 422/409/403
    assert create(adm, form_cd="TN1", no_head="TN1", form_name="시험(연동)").status_code == 422  # 일반 양식 이름은 (연동)으로 끝날 수 없다
    assert create(adm, form_cd="tn2", no_head="TN2").status_code == 422  # 양식코드 형식
    assert create(adm, form_cd="TN3", no_head="gdr").status_code == 422  # 번호 머리 형식(대문자·숫자)
    assert create(adm, form_cd="TN4", no_head="GDR").status_code == 409  # 다른 양식이 쓰는 번호 머리
    assert create(adm, form_cd="GEN_DRAFT", no_head="TN5").status_code == 409  # 양식코드 중복
    assert create(adm, form_cd="TN6", no_head="TN6", amount_src="body:9:x").status_code == 422  # 결재 금액 칸이 틀의 칸이 아님
    assert create(adm, form_cd="TN7", no_head="TN7", title_tpl="{nope}").status_code == 422  # 제목 틀 자리표시자
    assert create(adm, form_cd="TN8", no_head="TN8", tpl_seq=None, retain_years=5).status_code == 422
    ok = create(adm, form_cd="TN9", no_head="TN9", tpl="TPL_APPR", amount_src="body:2:amount:sum")
    assert ok.status_code == 200, ok.text
    ret = create(adm, form_cd="TNA", no_head="TNA", retain_years=15)
    assert ret.status_code == 200 and q(adm, ret.json()["key"])["head"]["retain_years"] == 15


def test_71_erp_form_cannot_be_created_from_screen(adm):  # 7.1 종류: 연동 양식은 그룹웨어에서 수동으로 만들 수 없다(8.4 양식으로 우회)
    r = adm.post(URL + "/save", json={"head": new_head(form_cd="TERP", no_head="TER", form_name="새(연동)", form_kind=code("2501", "연동"),
                                                         title_tpl="{erp_title}", tpl_seq=tpl_seq(adm, "TPL_ERP_SLIP")), "sheets": {}})
    assert r.status_code == 403


def test_71_template_kind_must_match(adm):  # 7.1: 같은 양식종류의 본문 틀만
    r = adm.post(URL + "/save", json={"head": new_head(tpl_seq=tpl_seq(adm, "TPL_ERP_SLIP")), "sheets": {}})
    assert r.status_code == 422 and "같은 종류" in r.text


# ---------------------------------------------------------------- 저장(고치기)·낙관적 잠금·알림

def test_51_update_and_lock(adm):  # 고치기: 코드·종류·번호 머리는 바뀌지 않는다, 낙관적 잠금
    key = create(adm).json()["key"]
    h = q(adm, key)["head"]
    with clock.freeze(clock.now() + timedelta(minutes=2)):  # 최종작업일시는 초 단위라 시각을 옮겨서 고친다
        r = adm.post(URL + "/save", json={"head": {**h, "form_name": "이름 바꿈", "guide_text": "안내", "sort_order": 77, "form_cd": "HACK",
                                                    "no_head": "HAK"}, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = q(adm, key)["head"]
    assert (h2["form_name"], h2["guide_text"], h2["sort_order"], h2["form_cd"], h2["no_head"]) == ("이름 바꿈", "안내", 77, "TNEW", "TNW")
    assert adm.post(URL + "/save", json={"head": {**h, "form_name": "또"}, "sheets": {}}).status_code == 409  # 옛 최종작업일시
    assert adm.post(URL + "/save", json={"head": {**h2, "form_name": ""}, "sheets": {}}).status_code == 422
    assert adm.post(URL + "/save", json={"head": {**h2, "form_name": "x" * 60}, "sheets": {}}).status_code == 422


def test_51_retention_floor_and_default(adm):  # 7.1 보존 연한: 01의 최소(10년)보다 짧게 둘 수 없다, 기본값이면 NULL(환경설정 값을 따른다)
    key = create(adm).json()["key"]
    h = q(adm, key)["head"]
    assert adm.post(URL + "/save", json={"head": {**h, "retain_years": 5}, "sheets": {}}).status_code == 422
    assert adm.post(URL + "/save", json={"head": {**h, "retain_years": 99}, "sheets": {}}).status_code == 200
    assert q(adm, key)["head"]["retain_years"] == 99


def test_51_change_notice_on_watched_fields(adm, db):  # 5.1 규칙 ④: 번호 머리·사용 여부·수정 범위·사용 범위·기본 등급이 바뀌면 FM-FORM-CHANGE(결재관리자·보안감사)
    key = create(adm).json()["key"]
    h = q(adm, key)["head"]
    assert adm.post(URL + "/save", json={"head": {**h, "form_name": "이름만", "guide_text": "x"}, "sheets": {}}).status_code == 200
    assert change_items(db) == []  # 이름·안내는 알리지 않는다
    h = q(adm, key)["head"]
    r = adm.post(URL + "/save", json={"head": {**h, "edit_scope": code("2505", "고정"), "default_grade": code("1508", "대외비")}, "sheets": {}})
    assert r.status_code == 200, r.text
    items = change_items(db)
    assert items and {x.recipient_user_seq for x in items}
    with db() as s:
        from plant_common.codes import code_name
        assert {code_name(x.role_cd, session=s) for x in items} == {"결재관리자", "보안감사"}
    card = json.loads(items[0].card_json)
    lines = {ln["label"]: ln["value"] for ln in card["lines"]}
    assert "결재선 수정 범위: 자유 → 고정" in lines["바뀐 칸(전 → 후)"] and "기본 등급: 사내 → 대외비" in lines["바뀐 칸(전 → 후)"]
    assert "시험 양식" in lines["양식"] or "이름만" in lines["양식"]
    assert lines["바꾼 사람"]


# ---------------------------------------------------------------- 사용 범위 탭

def test_51_scope_tab(adm, db):  # 5.1 [사용 범위]: ◉전사 / ◉부서 지정(부서★, ☐아래 부서 포함), 사용 범위 변경은 알림
    key = create(adm).json()["key"]
    with db() as s:
        d1, d2 = (s.scalars(select(OgDept).where(OgDept.dept_cd == c)).one().dept_seq for c in ("D500", "D310"))
    h = q(adm, key)["head"]
    # 부서 지정인데 부서가 없으면 422
    assert adm.post(URL + "/save", json={"head": {**h, "scope_mode": "부서 지정"}, "sheets": {}}).status_code == 422
    r = adm.post(URL + "/save", json={"head": {**h, "scope_mode": "부서 지정"}, "sheets": {"scope": [
        {"_state": "A", "dept_seq": d1, "include_sub": True}, {"_state": "A", "dept_seq": d2, "include_sub": False}]}})
    assert r.status_code == 200, r.text
    got = q(adm, key)
    assert got["head"]["scope_mode"] == "부서 지정"
    assert [(x["dept_cd"], x["include_sub"]) for x in got["sheets"]["scope"]["rows"]] == [("D310", False), ("D500", True)]
    assert any("사용 범위" in x.card_json for x in change_items(db))
    # 행 삭제와 전사로 되돌리기
    h = got["head"]
    assert adm.post(URL + "/save", json={"head": h, "sheets": {"scope": [{"_state": "D", "dept_seq": d2, "dept_cd": "D310"}]}}).status_code == 200
    assert [x["dept_cd"] for x in q(adm, key)["sheets"]["scope"]["rows"]] == ["D500"]
    h = q(adm, key)["head"]
    assert adm.post(URL + "/save", json={"head": {**h, "scope_mode": "전사"}, "sheets": {}}).status_code == 200
    assert q(adm, key)["head"]["scope_mode"] == "전사"
    # 같은 부서를 두 번 넣으면 422
    h = q(adm, key)["head"]
    assert adm.post(URL + "/save", json={"head": {**h, "scope_mode": "부서 지정"}, "sheets": {"scope": [
        {"_state": "A", "dept_seq": d1}]}}).status_code == 200
    assert adm.post(URL + "/save", json={"head": q(adm, key)["head"], "sheets": {"scope": [
        {"_state": "A", "dept_seq": 99999}]}}).status_code == 422


def test_51_scope_changes_who_can_draft(adm, db):  # 7.1 사용 범위: form_list_for_draft가 따른다
    key = create(adm).json()["key"]
    with db() as s:
        dept = s.scalars(select(OgDept).where(OgDept.dept_cd == "D500")).one().dept_seq
        from gw.modules.og.services import user_of_emp
        u_buy, u_pm = user_of_emp("200031", session=s), user_of_emp("150012", session=s)  # 이하늘(구매팀), 김도윤(PM팀)
    h = q(adm, key)["head"]
    adm.post(URL + "/save", json={"head": {**h, "scope_mode": "부서 지정"}, "sheets": {"scope": [{"_state": "A", "dept_seq": dept}]}})
    with db() as s:
        assert "TNEW" in {s.get(FmForm, f["form_seq"]).form_cd for f in fm.form_list_for_draft(u_buy, session=s)}
        assert "TNEW" not in {s.get(FmForm, f["form_seq"]).form_cd for f in fm.form_list_for_draft(u_pm, session=s)}


def test_51_erp_scope_tab_is_gray(adm):  # 5.1: 연동 양식은 [사용 범위] 탭이 회색("ERP의 [결재상신]으로만 작성합니다")
    h = detail(adm, "ERP_SLIP")["head"]
    r = adm.post(URL + "/save", json={"head": {**h, "scope_mode": "부서 지정"}, "sheets": {"scope": [{"_state": "A", "dept_seq": 1}]}})
    assert r.status_code == 422 and "ERP의 [결재상신]" in r.text
    assert adm.post(URL + "/save", json={"head": h, "sheets": {}}).status_code == 200  # 그대로 저장은 된다


# ---------------------------------------------------------------- 연동 양식의 제약 (5.1 규칙 ① ②, 7.1)

def test_71_erp_form_constraints_on_save(adm):  # 연동 양식: 이름은 (연동)으로 끝나야 하고, 제목 틀에 {erp_title}, 결재 금액·복사 허용은 고쳐지지 않는다
    h = detail(adm, "ERP_SLIP")["head"]
    assert adm.post(URL + "/save", json={"head": {**h, "form_name": "회계전표"}, "sheets": {}}).status_code == 422
    assert adm.post(URL + "/save", json={"head": {**h, "title_tpl": "{form_name}"}, "sheets": {}}).status_code == 422
    ok = adm.post(URL + "/save", json={"head": {**h, "amount_src": "body:2:x", "allow_copy": True, "title_editable": True,
                                                 "form_name": "회계전표 새(연동)"}, "sheets": {}})
    assert ok.status_code == 200, ok.text
    h2 = detail(adm, "ERP_SLIP")["head"]
    assert (h2["amount_src"], h2["allow_copy"], h2["title_editable"], h2["form_name"]) == ("erp", False, False, "회계전표 새(연동)")


def test_71_erp_form_cannot_be_deleted_or_copied(adm):  # 5.1 ②③: 연동 양식은 지울 수 없고 [복사하여 새 양식]은 일반 양식만
    key = {"form_seq": seq(adm, "ERP_SLIP")}
    assert adm.post(URL + "/delete", json={"key": key}).status_code == 409
    r = adm.post(URL + "/actions/copy_form", json={"key": key, "params": {"new_form_cd": "TC1", "new_no_head": "TC1"}})
    assert r.status_code == 422 and "일반 양식만" in r.text


def test_71_erp_disable_blocked_by_open_drafts(adm):  # 7.1 사용 여부: 연동 양식은 열린 연동 작성 건이 있어도 '사용 안 함'으로 바꿀 수 없다
    key = {"form_seq": seq(adm, "ERP_SLIP")}
    fm.register_form_usage_check("open_drafts", lambda fs: {"drafts": 2})
    r = adm.post(URL + "/actions/disable", json={"key": key})
    assert r.status_code == 409 and "연동 작성 건" in r.text
    fm.register_form_usage_check("open_drafts", lambda fs: {"drafts": 0})
    assert adm.post(URL + "/actions/disable", json={"key": key}).status_code == 200
    assert rows(adm)["ERP_SLIP"]["use_yn"] is False


# ---------------------------------------------------------------- 삭제 (5.1 규칙 ②)

def test_71_delete_only_never_used_general_forms(adm, db):  # 삭제는 한 번도 상신되지 않은 일반 양식만
    key = create(adm).json()["key"]
    fm.register_form_usage_check("doc_counts", lambda fs: {"open": 0, "total": 3})
    r = adm.post(URL + "/delete", json={"key": key})
    assert r.status_code == 409 and "3건" in r.text
    fm.register_form_usage_check("doc_counts", lambda fs: {"open": 0, "total": 0})
    assert adm.post(URL + "/delete", json={"key": key}).status_code == 200
    assert "TNEW" not in rows(adm)
    assert adm.post(URL + "/delete", json={"key": {"form_seq": seq(adm, "GEN_DRAFT")}}).status_code == 409  # 결재선 규칙·전결 규정이 이 양식을 쓴다


# ---------------------------------------------------------------- [사용 안 함]/[다시 사용]

def test_71_disable_enable_and_open_docs_lock(adm, db):  # 7.1 사용 여부: 진행 중 문서가 있으면 사용 안 함 불가, 바꾸면 FM-FORM-CHANGE
    key = {"form_seq": create(adm).json()["key"]["form_seq"]}
    fm.register_form_usage_check("doc_counts", lambda fs: {"open": 1, "total": 1})
    r = adm.post(URL + "/actions/disable", json={"key": key})
    assert r.status_code == 409 and "진행 중인 문서" in r.text
    fm.register_form_usage_check("doc_counts", lambda fs: {"open": 0, "total": 1})
    assert adm.post(URL + "/actions/disable", json={"key": key}).status_code == 200
    assert rows(adm)["TNEW"]["use_yn"] is False
    assert any("사용 여부: 사용 → 사용 안 함" in x.card_json for x in change_items(db))
    assert adm.post(URL + "/actions/enable", json={"key": key}).status_code == 200 and rows(adm)["TNEW"]["use_yn"] is True
    assert adm.post(URL + "/actions/disable", json={"key": None}).status_code == 422


# ---------------------------------------------------------------- [복사하여 새 양식]

def test_51_copy_form(adm, db):  # 5.1 ③: 일반 양식만, 코드·번호 머리는 새로 받는다, 내용은 복사하고 직인은 복사하지 않는다
    src = seq(adm, "GEN_DRAFT")  # 직인이 걸려 있다
    r = adm.post(URL + "/actions/copy_form", json={"key": {"form_seq": src}, "params": {"new_form_cd": "TCOPY", "new_no_head": "TCP"}})
    assert r.status_code == 200, r.text
    new = r.json()["result"]["form_seq"]
    assert r.json()["open"] == {"program_id": "02-01", "key": {"form_seq": new}}
    h = q(adm, {"form_seq": new})["head"]
    assert (h["form_cd"], h["form_name"], h["no_head"], h["tpl_cd"], h["title_tpl"], h["use_yn"], h["seal_name"], h["quick_yn"]) == (
        "TCOPY", "기안서 사본", "TCP", "TPL_DRAFT", "{form_name}_{dept_name}_{yyyymmdd}", True, None, False)
    r = adm.post(URL + "/actions/copy_form", json={"key": {"form_seq": src}, "params": {"new_form_cd": "TCOPY2", "new_no_head": "GDR", "new_form_name": "또"}})
    assert r.status_code == 409  # 번호 머리 유일
    assert adm.post(URL + "/actions/copy_form", json={"key": {"form_seq": src}, "params": {"new_form_cd": "TCOPY", "new_no_head": "TCQ"}}).status_code == 409
    assert adm.post(URL + "/actions/copy_form", json={"key": {"form_seq": src}, "params": {"new_form_cd": "", "new_no_head": ""}}).status_code == 422


# ---------------------------------------------------------------- [번호 머리 바꾸기] (7.1 번호 머리)

def test_71_change_no_head(adm, db):  # 7.1 바꾸기: 지금 이력의 종료일 = 어제, 새 행 시작일 = 오늘, FM-FORM-CHANGE, 안내 문구
    key = {"form_seq": create(adm).json()["key"]["form_seq"]}
    with db() as s:
        h = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == key["form_seq"])).one()
        h.valid_from = date(2026, 1, 1)  # 오늘 만든 양식이라 하루에 한 번 제한에 걸리지 않게
    r = adm.post(URL + "/actions/change_no_head", json={"key": key, "params": {"new_head": "TN2", "reason": "나누기"}})
    assert r.status_code == 200, r.text
    assert f"오늘부터 완료되는 문서는 TN2-{clock.today().year}-0001부터 번호를 받습니다. 이미 번호를 받은 문서는 그대로입니다." in r.json()["message"]
    got = q(adm, key)
    assert got["head"]["no_head"] == "TN2"
    hist = got["sheets"]["hist"]["rows"]
    assert [(x["no_head"], x["valid_to"] is None, x["reason"]) for x in hist] == [("TN2", True, "나누기"), ("TNW", False, "양식 만들기")]
    assert hist[0]["valid_from"] == clock.today().isoformat() and hist[0]["changed_by_nm"]
    assert any("번호 머리: TNW → TN2" in x.card_json for x in change_items(db))
    # 쓴 머리는 다시 쓸 수 없다, 사유 필수, 지금 머리와 같으면 안 된다
    assert adm.post(URL + "/actions/change_no_head", json={"key": key, "params": {"new_head": "TNW", "reason": "x"}}).status_code in (409, 422)
    assert adm.post(URL + "/actions/change_no_head", json={"key": key, "params": {"new_head": "TN3", "reason": ""}}).status_code == 422
    assert adm.post(URL + "/actions/change_no_head", json={"key": key, "params": {"new_head": "GDR", "reason": "x"}}).status_code in (409, 422)


def test_82_change_no_head_needs_function(adm, db):  # 8.2: FM.FORM.NOHEAD가 없으면 버튼이 숨고 서버가 거절한다
    key = {"form_seq": seq(adm, "GEN_DRAFT")}
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "FM.FORM.NOHEAD")).one()
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq, SyGroupFuncAuth.group_seq == g.group_seq))
    assert adm.post(URL + "/actions/change_no_head", json={"key": key, "params": {"new_head": "ZZ1", "reason": "x"}}).status_code == 403
    assert "번호 머리 바꾸기" not in [a["label"] for a in adm.get(URL + "/def").json()["def"]["actions"]]


# ---------------------------------------------------------------- [미리보기]·Jump

def test_51_preview_blank_body(adm, auditor):  # 5.1 [미리보기]: 그 틀로 그린 빈 견본 본문. 읽기 권한이면 된다
    for c in (adm, auditor):
        r = c.post(URL + "/actions/preview", json={"key": {"form_seq": seq(adm, "GEN_APPR")}})
        assert r.status_code == 200, r.text
        body = r.json()["result"]["body"]
        assert body["tpl_cd"] == "TPL_APPR" and [p["kind"] for p in body["parts"]] == ["머리표", "명세표", "자유 본문"]
        assert body["parts"][0]["items"][0] == {"key": "exec_date", "label": "집행 예정일", "value": ""}
        assert body["parts"][1]["rows"] == [] and [c_["key"] for c_ in body["parts"][1]["cols"]][:2] == ["item", "spec"]
        assert body["parts"][2]["html"] == ""
    erp = adm.post(URL + "/actions/preview", json={"key": {"form_seq": seq(adm, "ERP_SLIP")}}).json()["result"]["body"]
    assert [(p["kind"], p["src"]) for p in erp["parts"]] == [("머리표", "ERP"), ("명세표", "ERP")]


def test_51_jumps(adm):  # Jump [결재선규칙](02-03)·[전결규정](02-04)·[직인관리](02-02): 조회 화면 모양 {program_id, cond}
    fs = seq(adm, "GEN_APPR")
    r = adm.post(URL + "/jump/to_rules", json={"rows": [{"form_seq": fs}]}).json()
    assert r["program_id"] == "02-03" and r["cond"] == {"form_seq": fs}
    assert adm.post(URL + "/jump/to_regs", json={"rows": []}).json()["program_id"] == "02-04"
    assert adm.post(URL + "/jump/to_seals", json={"rows": []}).json()["program_id"] == "02-02"
