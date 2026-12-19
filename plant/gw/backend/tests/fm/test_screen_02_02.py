"""02-02 직인관리 (02 5.2절, 7.10절, 8.1·8.2·8.4절): 화면 권한, 왼쪽 직인 목록과 오른쪽 탭, 저장, 버튼, 이미지 올리기(내려받기 없음), 엑셀 권한."""

from __future__ import annotations

import io
from datetime import date, datetime

import pytest
from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.al import hooks
from gw.modules.fm.models import FmForm, FmSeal, FmSealGrant
from gw.modules.fm.services import seal_stamp
from gw.modules.og.services import user_of_emp
from gw.modules.sy.models import SyFunc, SyGroupFuncAuth, SyUserGroup

from tests.fm.seal_helpers import JUNG, KIM, LIM, allow_group, blank_pdf, mk_form, mk_seal, png

URL = "/api/v1/gw/fm/02-02"
UP = "/api/v1/gw/fm/seals"


@pytest.fixture()
def adm(make_user, login_as):
    make_user("t022adm", ["APPRADMIN"], emp_no="T022ADM")
    return login_as("t022adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t022aud", ["AUDIT"])
    return login_as("t022aud")


@pytest.fixture()
def docs():
    saved = dict(hooks.AP_HOOKS)
    briefs: dict[str, dict] = {}
    hooks.register_ap_hook("ap_doc_brief", lambda doc_id: briefs.get(doc_id))
    yield briefs
    hooks.AP_HOOKS.clear()
    hooks.AP_HOOKS.update(saved)


def q(c, key=None, cond=None, frm=None):
    body = {"cond": cond or {}, "key": key}
    if frm:
        body["from"] = frm
    r = c.post(URL + "/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def seal_row(c, cd="SEAL01"):
    return next(r for r in q(c)["sheets"]["seal"]["rows"] if r["seal_cd"] == cd)


def upload_new(c, data=None, name="s.png"):
    r = c.post(UP + "/image", files={"file": (name, data or png(), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()


def new_seal_head(img, **over):
    h = {"_state": "A", "seal_cd": "TS1", "seal_name": "시험 직인", "width_mm": "24.0", "height_mm": "24.0", "position": "문서끝",
         "valid_from": "2027-01-01", "custodian_emp_seq": None, **img}
    h.update(over)
    return h


def emp_seq(db, emp_no):
    from gw.modules.og.models import OgEmp

    with db() as s:
        return s.scalars(select(OgEmp.emp_seq).where(OgEmp.emp_no == emp_no)).one()


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth_by_group(adm, auditor, make_user, login_as):  # 8.1: 결재관리자 읽고쓰기, 보안감사 읽기, 시스템관리자·일반은 열 수 없다(화면 예외)
    d = adm.get(URL + "/def").json()
    assert d["auth"]["can_rw"] and d["def"]["name"] == "직인관리" and d["def"]["program_id"] == "02-02"
    ad = auditor.get(URL + "/def").json()
    assert ad["auth"]["can_read"] and not ad["auth"]["can_rw"]
    assert "save" not in ad["def"]["buttons"] and "new" not in ad["def"]["buttons"] and ad["def"]["actions"] == []
    make_user("t022sys", ["SYSADMIN"])
    make_user("t022gen", [])
    assert login_as("t022sys").get(URL + "/def").status_code == 403
    assert login_as("t022gen").get(URL + "/def").status_code == 403


def test_52_definition(adm):  # 5.2: 탭 넷, 버튼·Jump, 조회조건, 시트 열
    d = adm.get(URL + "/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["직인", "찍는 양식", "사용 허용", "사용 기록"]
    assert {a["label"] for a in d["actions"]} >= {"이미지 바꾸기", "사용 중지"}
    assert [j["label"] for j in d["jumps"]] == ["양식관리"] and d["jumps"][0]["target"] == "02-01"
    assert {"new", "query", "save", "excel"} <= set(d["buttons"]) and "delete" not in d["buttons"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["seal"] == ["직인코드", "직인 이름", "유효 기간", "사용", "찍는 양식 수", "허용 대상 수", "마지막 사용일시"]
    assert cols["uses"][:12] == ["사용번호", "사용일시", "사용자", "결재 문서 ID", "양식", "문서번호", "사유", "결과", "거부 사유",
                                 "이미지 해시(앞 12자)", "출력물 해시(앞 12자)", "접속 IP"]
    assert cols["grant"][:4] == ["구분", "권한그룹", "권한그룹코드", "권한그룹명"]
    assert {f["label"] for f in d["cond"]} >= {"사용 여부", "직인 이름", "사용 기간 시작", "사용 기간 끝", "사용자", "결과"}


# ---------------------------------------------------------------- 조회

def test_52_query_left_list_and_detail(adm):  # 5.2 왼쪽 시트와 오른쪽 탭: 3.8 SEAL01(찍는 양식 1, 허용 대상 1), 이미지 칸은 해시 앞 12자만
    row = seal_row(adm)
    assert row["seal_name"] == "대표이사 직인(사용인감)" and row["valid_text"] == "2026-02-02 ~" and row["use_yn"] is True
    assert (row["form_count"], row["grant_count"], row["last_used_at"]) == (1, 1, None)
    r = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")
    h = r["head"]
    assert (h["seal_cd"], h["position"], h["custodian_emp_no"], float(h["width_mm"]), h["use_yn"]) == ("SEAL01", "문서끝", "090011", 24.0, True)
    assert "내려받기·보기 없음" in h["image_info"] and h["attach_group_seq"] is None and h["image_serl"] is None
    forms = r["sheets"]["forms"]["rows"]
    assert [f["form_cd"] for f in forms if f["sel"]] == ["GEN_DRAFT"] and all(not f["form_cd"].startswith("ERP_") for f in forms)  # 연동 양식은 고를 수 없다
    [g] = r["sheets"]["grant"]["rows"]
    assert (g["grant_kind_nm"], g["group_cd"], g["group_nm"], g["revoked_at"]) == ("권한그룹", "APPRADMIN", "결재관리자", None)
    assert r["sheets"]["uses"]["rows"] == []  # 7.13: 사용 기록 0건


def test_52_query_filters_left_list(adm, db):  # 조회조건: 사용 여부, 직인 이름(일부)
    with db() as s:
        seal = mk_seal(s, "TS7", seal_name="검색용 직인")
        seal.use_yn = False
    names = [r["seal_cd"] for r in q(adm, cond={"use_filter": "사용"})["sheets"]["seal"]["rows"]]
    assert names == ["SEAL01"]
    assert [r["seal_cd"] for r in q(adm, cond={"use_filter": "사용 안 함"})["sheets"]["seal"]["rows"]] == ["TS7"]
    assert [r["seal_cd"] for r in q(adm, cond={"seal_name": "검색용"})["sheets"]["seal"]["rows"]] == ["TS7"]


def test_52_query_missing_seal_is_404(adm):
    assert adm.post(URL + "/query", json={"cond": {}, "key": {"seal_seq": 99999}}).status_code == 404


# ---------------------------------------------------------------- 이미지 올리기와 새 직인 저장

def test_52_new_seal_via_staged_image(adm, db):  # 5.2: 새 직인은 이미지를 먼저 올려 두고 저장한다(이미지 필수)
    img = upload_new(adm)
    assert set(img) == {"attach_group_seq", "image_serl", "image_hash"}
    r = adm.post(URL + "/save", json={"head": new_seal_head(img, custodian_emp_seq=emp_seq(db, LIM)), "sheets": {}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    with db() as s:
        seal = s.get(FmSeal, key["seal_seq"])
        assert (seal.seal_cd, seal.custodian_emp_no, seal.image_hash, float(seal.width_mm), seal.use_yn) == ("TS1", LIM, img["image_hash"], 24.0, True)
    # 이미지 없이 저장하면 422, 같은 이미지를 두 번 쓰면 409
    bad = adm.post(URL + "/save", json={"head": new_seal_head({"attach_group_seq": None, "image_serl": None}, seal_cd="TS2",
                                                              custodian_emp_seq=emp_seq(db, LIM)), "sheets": {}})
    assert bad.status_code == 422
    dup = adm.post(URL + "/save", json={"head": new_seal_head(img, seal_cd="TS3", custodian_emp_seq=emp_seq(db, LIM)), "sheets": {}})
    assert dup.status_code == 409


def test_52_upload_rules(adm):  # 5.2 [이미지 바꾸기] 창: PNG·투명·2MB, 확장자
    from PIL import Image

    opaque = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(opaque, format="PNG")
    assert adm.post(UP + "/image", files={"file": ("o.png", opaque.getvalue(), "image/png")}).status_code == 422
    assert adm.post(UP + "/image", files={"file": ("o.gif", png(), "image/gif")}).status_code == 422
    assert adm.post(UP + "/image", files={"file": ("big.png", b"0" * (2 * 1024 * 1024 + 10), "image/png")}).status_code == 422


def test_52_replace_image_route(adm, db):  # 02 9.3: POST /fm/seals/{seal}/image — 이미지를 바꾸고 해시가 달라진다. 사유 필수. 내려받기(GET)는 없다
    from gw.modules.fm.seal_image import sample_seal_png

    row = seal_row(adm)
    old = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]["image_info"]
    url = f"{UP}/{row['seal_seq']}/image"
    new = sample_seal_png(text="변경", size=210)
    assert adm.post(url, files={"file": ("n.png", new, "image/png")}, data={"reason": ""}).status_code == 422
    r = adm.post(url, files={"file": ("n.png", new, "image/png")}, data={"reason": "인영 교체"})
    assert r.status_code == 200 and r.json()["seal_seq"] == row["seal_seq"] and len(r.json()["image_hash"]) == 64
    assert q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]["image_info"] != old
    assert adm.get(url).status_code in (404, 405)  # 내려받기 주소가 없다
    assert adm.get(f"{UP}/{row['seal_seq']}/preview").status_code in (404, 405)
    assert adm.post(f"{UP}/99999/image", files={"file": ("n.png", sample_seal_png(text="x", size=180), "image/png")},
                    data={"reason": "x"}).status_code == 404


def test_52_upload_needs_rw_and_manage(auditor, make_user, login_as, db):  # 올리기는 화면 읽고쓰기와 FM.SEAL.MANAGE가 있어야 한다
    assert auditor.post(UP + "/image", files={"file": ("s.png", png(), "image/png")}).status_code == 403
    make_user("t022gen2", [])
    assert login_as("t022gen2").post(UP + "/image", files={"file": ("s.png", png(), "image/png")}).status_code == 403
    make_user("t022adm2", ["APPRADMIN"])
    c = login_as("t022adm2")
    with db() as s:  # 결재관리자에게서 기능 권한만 떼면 화면 권한이 있어도 막힌다
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "FM.SEAL.MANAGE")).one()
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq, SyGroupFuncAuth.group_seq == g.group_seq))
    assert c.post(UP + "/image", files={"file": ("s.png", png(), "image/png")}).status_code == 403


def test_52_upload_requires_csrf(adm):  # 상태를 바꾸는 요청은 CSRF 헤더가 있어야 한다(01 7.3절)
    saved = adm.headers.pop("X-CSRF-Token")
    try:
        assert adm.post(UP + "/image", files={"file": ("s.png", png(), "image/png")}).status_code == 403
    finally:
        adm.headers["X-CSRF-Token"] = saved


# ---------------------------------------------------------------- 저장(고치기)·낙관적 잠금

def test_52_update_head_and_lock(adm, db):  # 직인 정보 고치기(이미지·코드는 바뀌지 않는다), 낙관적 잠금 409
    row = seal_row(adm)
    h = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]
    h2 = {**h, "seal_name": "이름 바꿈", "remark": "비고", "seal_cd": "HACKED", "use_yn": False, "attach_group_seq": 1, "image_serl": 1}
    r = adm.post(URL + "/save", json={"head": h2, "sheets": {}})
    assert r.status_code == 200, r.text
    with db() as s:
        seal = s.scalars(select(FmSeal).where(FmSeal.seal_seq == row["seal_seq"])).one()
        assert (seal.seal_name, seal.remark, seal.seal_cd, seal.use_yn) == ("이름 바꿈", "비고", "SEAL01", True)  # 코드·사용·이미지는 그대로
    assert adm.post(URL + "/save", json={"head": h2, "sheets": {}}).status_code == 409  # 옛 최종작업일시
    bad = adm.post(URL + "/save", json={"head": {**q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"], "valid_to": "2025-01-01"}, "sheets": {}})
    assert bad.status_code == 422 and bad.json()["errors"][0]["block"] == "head"


# ---------------------------------------------------------------- [찍는 양식]

def test_52_forms_tab_save(adm, db):  # 5.2 [찍는 양식]: 일반 양식을 골라 저장하면 fm_form.seal_seq가 바뀐다. 연동 양식은 고를 수 없다
    with db() as s:
        fseq = mk_form(s, "TF9", None)
        erp = s.scalars(select(FmForm.form_seq).where(FmForm.form_cd == "ERP_SLIP")).one()
    row = seal_row(adm)
    h = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"forms": [{"_state": "U", "form_seq": fseq, "sel": True}]}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(FmForm, fseq).seal_seq == row["seal_seq"]
    h = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"forms": [{"_state": "U", "form_seq": erp, "sel": True}]}})
    assert r.status_code == 422 and "연동" in r.text
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"forms": [{"_state": "U", "form_seq": fseq, "sel": False}]}})
    assert r.status_code == 200
    with db() as s:
        assert s.get(FmForm, fseq).seal_seq is None


# ---------------------------------------------------------------- [사용 허용]

def test_52_grant_tab_add_update_revoke(adm, db):  # 5.2 [사용 허용]: 구분·대상·사유, 유효 종료일 고치기, [회수]
    row = seal_row(adm)
    key = {"seal_seq": row["seal_seq"]}
    h = q(adm, key, frm="seal")["head"]
    kind_emp, kind_group = code("2517", "사원"), code("2517", "권한그룹")
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [
        {"_state": "A", "grant_kind": kind_emp, "emp_seq": emp_seq(db, KIM), "valid_to": "2027-12-31", "reason": "정기 출력"}]}})
    assert r.status_code == 200, r.text
    g = next(x for x in q(adm, key, frm="seal")["sheets"]["grant"]["rows"] if x["emp_no"] == KIM)
    assert (g["grant_kind_nm"], g["emp_nm"], g["valid_to"], g["reason"], g["granted_by_nm"]) == ("사원", g["emp_nm"], "2027-12-31", "정기 출력", g["granted_by_nm"])
    assert g["granted_at"] and g["granted_by_nm"]
    # 같은 대상 중복 → 422(행 번호 포함), 대상 비움 → 422
    dup = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [
        {"_state": "A", "grant_kind": kind_emp, "emp_seq": emp_seq(db, KIM), "reason": "중복"}]}})
    assert dup.status_code in (409, 422)
    miss = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [{"_state": "A", "grant_kind": kind_group, "reason": "대상 없음"}]}})
    assert miss.status_code == 422 and miss.json()["errors"][0]["block"] == "grant" and miss.json()["errors"][0]["row"] == 0
    upd = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [
        {**g, "_state": "U", "valid_to": "2028-06-30", "reason": "연장"}]}})
    assert upd.status_code == 200, upd.text
    rv = adm.post(URL + "/actions/revoke", json={"key": key, "rows": [{"grant_seq": g["grant_seq"]}], "params": {"revoke_reason": "퇴사 예정"}})
    assert rv.status_code == 200, rv.text
    g2 = next(x for x in q(adm, key, frm="seal")["sheets"]["grant"]["rows"] if x["grant_seq"] == g["grant_seq"])
    assert g2["revoked_at"] and g2["revoke_reason"] == "퇴사 예정" and g2["revoked_by_nm"] and g2["valid_to"] == "2028-06-30"
    assert adm.post(URL + "/actions/revoke", json={"key": key, "rows": [{"grant_seq": g["grant_seq"]}], "params": {"revoke_reason": "또"}}).status_code == 409
    assert adm.post(URL + "/actions/revoke", json={"key": key, "rows": [], "params": {"revoke_reason": "x"}}).status_code == 422
    assert row["grant_count"] == 1 and seal_row(adm)["grant_count"] == 1  # 회수된 것은 세지 않는다(SEAL01의 APPRADMIN 허용만)


def test_52_custodian_cannot_grant_self_in_screen(adm, db):  # 5.2 규칙 ③: 관리 담당은 자기 자신을 허용 대상(사원)으로 넣을 수 없다
    with db() as s:
        seal = mk_seal(s, "TCUS", custodian=LIM)
        key = {"seal_seq": seal.seal_seq}
    h = q(adm, key, frm="seal")["head"]
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [
        {"_state": "A", "grant_kind": code("2517", "사원"), "emp_seq": emp_seq(db, LIM), "reason": "내가 쓴다"}]}})
    assert r.status_code == 422 and "자기 자신" in r.text and r.json()["errors"][0]["block"] == "grant"


def test_52_grant_without_manage_is_403(adm, db):  # 8.2: FM.SEAL.MANAGE가 없으면 허용 대상을 바꿀 수 없다(화면 읽고쓰기가 있어도)
    row = seal_row(adm)
    h = q(adm, {"seal_seq": row["seal_seq"]}, frm="seal")["head"]
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "FM.SEAL.MANAGE")).one()
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq, SyGroupFuncAuth.group_seq == g.group_seq))
    r = adm.post(URL + "/save", json={"head": h, "sheets": {"grant": [
        {"_state": "A", "grant_kind": code("2517", "사원"), "emp_seq": emp_seq(db, KIM), "reason": "x"}]}})
    assert r.status_code == 403
    assert adm.post(URL + "/actions/stop", json={"key": {"seal_seq": row["seal_seq"]}, "params": {"reason": "x"}}).status_code == 403
    assert "사용 중지" not in [a["label"] for a in adm.get(URL + "/def").json()["def"]["actions"]]  # 버튼도 숨는다


# ---------------------------------------------------------------- 버튼

def test_52_stop_and_resume_buttons(adm, db):  # 5.2 [사용 중지](사유 필수, 2단계 인증 세션) + 다시 사용
    row = seal_row(adm)
    key = {"seal_seq": row["seal_seq"]}
    assert adm.post(URL + "/actions/stop", json={"key": key, "params": {}}).status_code == 422  # 사유 필수
    r = adm.post(URL + "/actions/stop", json={"key": key, "params": {"reason": "도난 의심"}})
    assert r.status_code == 200, r.text
    assert seal_row(adm)["use_yn"] is False
    assert adm.post(URL + "/actions/stop", json={"key": key, "params": {"reason": "또"}}).status_code == 409
    assert adm.post(URL + "/actions/resume", json={"key": key, "params": {"reason": "재개"}}).status_code == 200
    assert seal_row(adm)["use_yn"] is True
    assert adm.post(URL + "/actions/stop", json={"key": None, "params": {"reason": "x"}}).status_code == 422


def test_52_change_image_button_gives_upload_address_only(adm):  # [이미지 바꾸기]: 화면 틀에 파일 칸이 없어 올릴 주소만 알려 준다(이미지 자체는 주지 않는다)
    row = seal_row(adm)
    r = adm.post(URL + "/actions/change_image", json={"key": {"seal_seq": row["seal_seq"]}})
    assert r.status_code == 200
    assert r.json()["result"]["upload_url"] == f"/api/v1/gw/fm/seals/{row['seal_seq']}/image"


def test_52_auditor_cannot_change(auditor):  # 8.1: 보안감사는 읽기만
    row = seal_row(auditor)
    key = {"seal_seq": row["seal_seq"]}
    assert auditor.post(URL + "/actions/stop", json={"key": key, "params": {"reason": "x"}}).status_code == 403
    assert auditor.post(URL + "/save", json={"head": q(auditor, key, frm="seal")["head"], "sheets": {}}).status_code == 403


def test_52_jump_to_form_management(adm):  # Jump [양식관리](02-01): 조회 화면 모양 {program_id, cond}
    r = adm.post(URL + "/jump/to_form", json={"rows": []})
    assert r.status_code == 200 and r.json()["program_id"] == "02-01" and r.json()["cond"] == {}


# ---------------------------------------------------------------- [사용 기록]과 엑셀

def _stamp_some(db, docs):
    with db() as s:
        seal = mk_seal(s, "TUSE")
        allow_group(s, seal)
        fseq = mk_form(s, "TUSEF", seal)
        docs["DOC-1"] = {"doc_id": "DOC-1", "doc_no": "GDR-2027-0001", "form_seq": fseq, "status": "완료"}
        with clock.freeze(datetime(2027, 1, 15, 10, 0)):
            seal_stamp("DOC-1", "GDR-2027-0001", fseq, user_of_emp(LIM, session=s), blank_pdf(1), "대외 제출", "10.0.0.7", session=s)
        with clock.freeze(datetime(2027, 1, 16, 9, 0)):
            seal_stamp("DOC-1", "GDR-2027-0001", fseq, user_of_emp(KIM, session=s), blank_pdf(1), "남의 것", "10.0.0.8", session=s)
        return seal.seal_seq


def test_52_uses_tab_and_filters(adm, db, docs):  # 5.2 [사용 기록]: 열 값, 조회조건(기간·사용자·결과)
    seq = _stamp_some(db, docs)
    key = {"seal_seq": seq}
    rows = q(adm, key, frm="seal")["sheets"]["uses"]["rows"]
    assert [r["result_nm"] for r in rows] == ["거부", "출력"]  # 최근 것이 위
    out = rows[1]
    assert (out["use_no"], out["doc_id"], out["doc_no"], out["reason"], out["client_ip"]) == ("SEAL-2027-0001", "DOC-1", "GDR-2027-0001", "대외 제출", "10.0.0.7")
    assert "임수빈" in out["user_label"] and len(out["image_hash12"]) == 12 and len(out["output_hash12"]) == 12
    assert out["form_name"].endswith("TUSEF") and out["used_at"].startswith("2027-01-15")
    assert rows[0]["use_no"] is None and rows[0]["deny_reason"] and rows[0]["output_hash12"] is None
    only = q(adm, key, cond={"result": code("2518", "거부")}, frm="seal")["sheets"]["uses"]["rows"]
    assert [r["result_nm"] for r in only] == ["거부"]
    day = q(adm, key, cond={"used_from": "2027-01-15", "used_to": "2027-01-15"}, frm="seal")["sheets"]["uses"]["rows"]
    assert [r["use_no"] for r in day] == ["SEAL-2027-0001"]
    who = q(adm, key, cond={"user_emp_seq": emp_seq(db, KIM)}, frm="seal")["sheets"]["uses"]["rows"]
    assert [r["result_nm"] for r in who] == ["거부"]
    assert q(adm)["sheets"]["seal"]["rows"] and seal_row(adm, "TUSE")["last_used_at"].startswith("2027-01-16")  # 왼쪽의 마지막 사용일시


def test_52_excel_needs_export_function(adm, auditor, db, docs):  # 5.2·8.2: 엑셀(사용 기록)은 기능권한 FM.SEAL.EXPORT(보안감사)가 있어야 한다
    _stamp_some(db, docs)
    r = auditor.get(URL + "/excel")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert r.content[:2] == b"PK"
    assert adm.get(URL + "/excel").status_code == 403  # 결재관리자는 화면 엑셀 권한은 있으나 FM.SEAL.EXPORT가 없다
