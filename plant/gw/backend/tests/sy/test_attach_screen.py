"""01-18 첨부파일조회 (01 5.18절, 8.1·8.2절): 조회, [보기](열람 기록만), [가져오기 다시], 권한. 파일 내용은 이 화면에서 열리지 않는다."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw import core
from gw.modules.sy.models import SyAttachFile, SyAttachGroup

URL = "/api/v1/gw/sy/01-18"
HASH = "ab" * 32
MINE: set[int] = set()  # 이 시험이 만든 묶음. 02의 직인 seed(`fm/seed/s630_seals.py`)도 묶음 하나를 만들어 두므로 자기 묶음만 센다


@pytest.fixture()
def data(db, make_user):
    """묶음 셋: 03 직접 올림(사내, 하나 삭제), 03 직접 올림(대외비, 보존 기한 지남), 04 ERP 사본(실패·대기)."""
    uploader = make_user("upl1", name="박업로드", emp_no="E900")
    with db() as s:
        from plant_common import context as ctxmod

        with ctxmod.use(user_seq=uploader.user_seq):
            g1, _ = core.attach_put(None, [{"file_name": "회의록.pdf", "data": b"1"}, {"file_name": "지운것.txt", "data": b"2"}],
                                    "사내", "자사", "03", "ap_doc", 11)
            core.attach_delete(g1, 2, "잘못 올림")
            g2, _ = core.attach_put(None, [{"file_name": "도면.png", "data": b"3"}], "대외비", "발주처 제공", "03", "ap_doc", 12)
        s.get(SyAttachGroup, g2).retain_until = clock.today() - timedelta(days=1)
        g3 = core.attach_import_erp(
            [{"file_name": "견적.pdf", "size": 3, "hash": HASH, "url": "/if/v1/erp/files/5-1"},
             {"file_name": "표.xlsx", "size": 4, "hash": HASH, "url": "/if/v1/erp/files/5-2"}], "대외비", "자사", "04", "ex_draft", 5)
        s.get(SyAttachFile, (g3, 1)).fetch_status = "실패"
        s.get(SyAttachFile, (g3, 1)).fetch_error = "재시도 6회를 다 썼습니다: 503"
        v = core.attach_get(g1, 1, uploader.user_seq, {"ref": "GW1", "client_ip": "10.0.0.9"})
    MINE.clear()
    MINE.update({g1, g2, g3})
    return {"g1": g1, "g2": g2, "g3": g3, "uploader": uploader}


def rows(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return [x for x in r.json()["sheets"]["sheet1"]["rows"] if not MINE or x["attach_group_seq"] in MINE]


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("sysadm", ["SYSADMIN"])
    return login_as("sysadm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("auditor", ["AUDIT"])
    return login_as("auditor")


def test_definition_matches_5_18(sysadm):  # 5.18 조회조건·시트 칸·버튼
    d = sysadm.get(URL + "/def").json()
    assert d["def"]["name"] == "첨부파일조회"
    assert [c["label"] for c in d["def"]["cond"]] == [
        "등록일자(부터)", "등록일자(까지)", "담당 문서", "원천 테이블", "등급", "첨부출처", "가져오기 상태", "삭제 표시 포함", "보존 기한 지남"]
    cols = [c["label"] for c in d["def"]["sheets"][0]["columns"]]
    assert cols == ["첨부묶음", "순번", "파일명", "크기", "등급", "출처", "첨부출처", "담당 문서", "원천(테이블·번호)", "보존 기한",
                    "가져오기 상태", "해시(앞 12자)", "삭제 표시", "삭제 사유", "올린 사람", "올린 일시"]
    assert [a["label"] for a in d["def"]["actions"]] == ["보기", "가져오기 다시"] and d["auth"]["can_rw"] is True


def test_query_default_hides_deleted(sysadm, data):  # 5.18 ☐삭제 표시 포함: 기본은 삭제된 것을 뺀다
    r = rows(sysadm)
    assert sorted(x["file_name"] for x in r) == ["견적.pdf", "도면.png", "표.xlsx", "회의록.pdf"]
    assert "지운것.txt" in [x["file_name"] for x in rows(sysadm, {"with_deleted": True})]
    gone = next(x for x in rows(sysadm, {"with_deleted": True}) if x["file_name"] == "지운것.txt")
    assert gone["is_deleted"] is True and gone["delete_reason"] == "잘못 올림"


def test_row_columns(sysadm, data):  # 5.18 시트: 원천·보존 기한·해시 앞 12자·올린 사람
    r = {x["file_name"]: x for x in rows(sysadm)}
    a = r["회의록.pdf"]
    assert (a["attach_group_seq"], a["serl"], a["owner_doc"], a["src"], a["uploader"]) == (data["g1"], 1, "03", "ap_doc 11", "박업로드")
    assert len(a["file_hash_short"]) == 12 and a["sec_grade"] == code("1508", "사내") and a["src_kind"] == code("1512", "업로드")
    assert a["retain_until"][:4] == str(clock.today().year + 10)
    e = r["견적.pdf"]
    assert e["fetch_status"] == "실패" and e["file_hash_short"] is None and e["src_kind"] == code("1512", "ERP사본")
    assert "storage_key" not in e and "erp_file_ref" not in e  # 저장소 키는 화면에 없다


@pytest.mark.parametrize("cond,expected", [
    ({"owner_doc": "04"}, {"견적.pdf", "표.xlsx"}),
    ({"src_table": "ap_doc"}, {"회의록.pdf", "도면.png"}),
    ({"sec_grade": "1508003"}, {"도면.png", "견적.pdf", "표.xlsx"}),
    ({"src_kind": "1512002"}, {"견적.pdf", "표.xlsx"}),
    ({"fetch_status": "실패"}, {"견적.pdf"}),
    ({"fetch_status": "대기"}, {"표.xlsx"}),
    ({"retain_over": True}, {"도면.png"}),
])
def test_query_filters(sysadm, data, cond, expected):  # 5.18 조회조건
    assert {x["file_name"] for x in rows(sysadm, cond)} == expected


def test_query_by_register_date(sysadm, data):  # 5.18 등록일자(기간)
    today = clock.today()
    assert len(rows(sysadm, {"created_from": today.isoformat(), "created_to": today.isoformat()})) == 4
    assert rows(sysadm, {"created_from": (today + timedelta(days=1)).isoformat()}) == []
    assert rows(sysadm, {"created_to": (today - timedelta(days=1)).isoformat()}) == []


def test_view_action_opens_only_the_view_log(sysadm, data):  # 5.18 [보기]: 열람 기록만(내용은 열지 않는다)
    r = sysadm.post(URL + "/actions/view", json={"rows": [{"attach_group_seq": data["g1"], "serl": 1}]})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["file_name"] == "회의록.pdf"
    (v,) = res["rows"]
    assert v["emp_no"] == "E900" and v["name"] == "박업로드" and v["result"] == "내려받기" and v["ctx_ref"] == "GW1"
    assert set(v) == {"viewed_at", "emp_no", "name", "result", "deny_reason", "ctx_ref"}  # 내용·저장소 키는 없다
    none = sysadm.post(URL + "/actions/view", json={"rows": [{"attach_group_seq": data["g2"], "serl": 1}]}).json()
    assert none["result"]["rows"] == []
    assert sysadm.post(URL + "/actions/view", json={"rows": []}).status_code == 422


def test_no_content_route_on_screen(sysadm, data):  # 5.18·8.3: 이 화면에서 파일 내용을 꺼내는 길이 없다(주소도 두지 않는다, 9.5절)
    for path in (f"/api/v1/gw/sy/attach/{data['g1']}/1", f"/api/v1/gw/sy/01-18/file/{data['g1']}/1", f"/api/v1/gw/attach/{data['g1']}/1",
                 f"/if/v1/gw/attach/{data['g1']}/1"):
        assert sysadm.get(path).status_code in (404, 405)
    r = sysadm.post(URL + "/actions/download", json={"rows": [{"attach_group_seq": data["g1"], "serl": 1}]})
    assert r.status_code in (404, 422)


def test_refetch_action(sysadm, data, db):  # 5.18 [가져오기 다시]: 실패한 ERP 사본을 대기로
    r = sysadm.post(URL + "/actions/refetch", json={"rows": [{"attach_group_seq": data["g3"], "serl": 1}]})
    assert r.status_code == 200, r.text
    with db() as s:
        f = s.get(SyAttachFile, (data["g3"], 1))
        assert (f.fetch_status, f.fetch_try, f.fetch_error) == ("대기", 0, None)
    again = sysadm.post(URL + "/actions/refetch", json={"rows": [{"attach_group_seq": data["g3"], "serl": 1}]})
    assert again.status_code == 409  # 이제 실패가 아니다


def test_refetch_blocked_for_hash_mismatch(sysadm, data, db):  # 5.18: 해시가 달라 실패한 것은 막는다(ERP에서 다시 상신)
    with db() as s:
        s.get(SyAttachFile, (data["g3"], 2)).fetch_status = "실패"
        s.get(SyAttachFile, (data["g3"], 2)).fetch_error = "내용 불일치: 받은 파일의 크기·해시가 다릅니다"
    r = sysadm.post(URL + "/actions/refetch", json={"rows": [{"attach_group_seq": data["g3"], "serl": 2}]})
    assert r.status_code == 409 and "다시 상신" in r.json()["message"]


def test_auditor_reads_but_cannot_refetch(auditor, data):  # 8.1: AUDIT은 읽기만, IF.RESEND가 없어 [가져오기 다시]는 보이지 않고 서버도 거절
    d = auditor.get(URL + "/def").json()
    assert [a["label"] for a in d["def"]["actions"]] == ["보기"] and d["auth"]["can_rw"] is False
    assert len(rows(auditor)) == 4
    assert auditor.post(URL + "/actions/view", json={"rows": [{"attach_group_seq": data["g1"], "serl": 1}]}).status_code == 200
    r = auditor.post(URL + "/actions/refetch", json={"rows": [{"attach_group_seq": data["g3"], "serl": 1}]})
    assert r.status_code == 403


def test_others_cannot_open(make_user, login_as, data):  # 8.1: 결재관리자·일반 직원은 이 화면을 못 연다
    make_user("apradm", ["APPRADMIN"])
    make_user("plain1")
    for uid in ("apradm", "plain1"):
        c = login_as(uid)
        assert c.post(URL + "/query", json={"cond": {}}).status_code == 403


def test_anonymous_rejected(client):
    assert client.post(URL + "/query", json={"cond": {}}).status_code == 401
