"""01-22 첨부파일조회 화면 (MES 01 5.22절, 7.11절): 조회조건, [보기], [가져오기 다시], 권한."""

from __future__ import annotations

import hashlib
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration import accounts as ifaccounts
from plant_common.integration import client as ifclient

from mes import core
from mes.modules.ifm.models import IfAccount
from mes.modules.sy import attach_services as att
from mes.modules.sy.models import SyAttachFile, SyAttachGroup, SyDocViewLog

from tests.md.docs_util import as_user, pdf, put_file

BASE = "/api/v1/mes/sy/01-22"


@pytest.fixture()
def world(db, make_user):
    for n, groups in (("s22_audit", ["AUDIT"]), ("s22_sys", ["SYSADMIN"]), ("s22_prod", ["PRODCTL"])):
        make_user(n, groups=groups)
    up = make_user("s22_up")
    with db() as s:
        with as_user(up):
            a, _ = put_file(s, "report.pdf", pdf(), "대외비", table="s22_doc", src_seq=11, owner="03")
            b, _ = put_file(s, "memo.txt", b"memo", "사내", table="s22_other", src_seq=12, owner="05")
            c, _ = put_file(s, "gone.txt", b"gone", "사내", table="s22_doc", src_seq=13, owner="03")
            att.attach_delete(c, 1, "잘못 올림", session=s)
            e = core.attach_import_erp([{"file_name": "mill.pdf", "file_size": 3, "file_hash": hashlib.sha256(b"abc").hexdigest(),
                                         "url": "/if/v1/erp/files/9-1"}], "사내", "발주처 제공", "03", "s22_erp", 14, session=s)
        s.get(SyAttachGroup, b).retain_until = clock.today() - timedelta(days=1)  # 보존 기한이 지난 묶음
    return {"a": a, "b": b, "c": c, "e": e}


def _q(c, **cond):
    r = c.post(f"{BASE}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return {(x["attach_group_seq"], x["serl"]): x for x in r.json()["sheets"]["files"]["rows"]}


def test_permission(login_as, world):  # 01 8.1·5.22 SYSADMIN·AUDIT가 본다. 생산관리는 403
    assert login_as("s22_audit").get(f"{BASE}/def").status_code == 200
    assert login_as("s22_sys").get(f"{BASE}/def").status_code == 200
    assert login_as("s22_prod").get(f"{BASE}/def").status_code == 403
    assert login_as("s22_prod").post(f"{BASE}/query", json={"cond": {}}).status_code == 403


def test_columns_and_default_hides_deleted(login_as, world):  # 01 5.22 시트 열, 삭제 표시는 기본으로 안 보인다
    c = login_as("s22_audit")
    rows = _q(c)
    assert (world["c"], 1) not in rows and len(rows) >= 3
    r = rows[(world["a"], 1)]
    assert r["file_name"] == "report.pdf" and r["sec_grade_nm"] == "대외비" and r["data_origin_nm"] == "자사"
    assert r["src_kind_nm"] == "업로드" and r["owner_doc"] == "03" and r["src_table"] == "s22_doc" and r["src_seq"] == 11
    assert r["hash12"] == r["hash12"][:12] and len(r["hash12"]) == 12 and r["uploader"] == "s22_up" and r["created_at"]
    assert r["retain_until"] and r["is_deleted"] is False and r["fetch_status"] is None
    with_deleted = _q(c, incl_deleted=True)[(world["c"], 1)]
    assert with_deleted["is_deleted"] is True and with_deleted["delete_reason"] == "잘못 올림"
    d = c.get(f"{BASE}/def").json()["def"]
    assert [x["label"] for x in d["sheets"][0]["columns"] if not x.get("hidden")] == [
        "첨부묶음", "순번", "파일명", "크기", "등급", "출처", "첨부출처", "담당 문서", "원천 테이블", "원천 번호", "보존 기한",
        "가져오기 상태", "가져오기 오류", "해시(앞 12자)", "삭제 표시", "삭제 사유", "올린 사람", "올린 일시"]


def test_filters(login_as, world):  # 01 5.22 조회조건: 등록일자, 담당 문서, 원천 테이블, 등급, 첨부출처, 가져오기 상태, 보존 기한 지남
    c = login_as("s22_sys")
    keys = lambda **k: set(_q(c, **k))  # noqa: E731
    assert (world["a"], 1) in keys(owner_doc="03") and (world["b"], 1) not in keys(owner_doc="03")
    assert keys(src_table="s22_other") == {(world["b"], 1)}
    assert keys(sec_grade=core.code("1511", "대외비")) >= {(world["a"], 1)} and (world["b"], 1) not in keys(sec_grade=core.code("1511", "대외비"))
    assert keys(src_kind=core.code("1515", "ERP사본")) == {(world["e"], 1)}
    assert keys(fetch_status="대기") == {(world["e"], 1)} and keys(fetch_status="완료") == set()
    assert keys(retention_over=True) == {(world["b"], 1)}
    today = clock.today().isoformat()
    assert (world["a"], 1) in keys(created_from=today, created_to=today)
    assert keys(created_from="2020-01-01", created_to="2020-01-02") == set()


def test_view_action_opens_judged_url(login_as, world, db):  # 01 5.22 [보기]: attach_get 판정을 거친다(대외비 PDF는 쪽 이미지, 사내 txt는 파일)
    c = login_as("s22_audit")
    r = c.post(f"{BASE}/actions/view", json={"rows": [{"attach_group_seq": world["a"], "serl": 1}]})
    assert r.status_code == 200
    img = c.get(r.json()["open_url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    r = c.post(f"{BASE}/actions/view", json={"rows": [{"attach_group_seq": world["b"], "serl": 1}]})
    assert c.get(r.json()["open_url"]).content == b"memo"
    gone = c.post(f"{BASE}/actions/view", json={"rows": [{"attach_group_seq": world["c"], "serl": 1}]}).json()["open_url"]
    assert c.get(gone).status_code == 404  # 삭제 표시된 파일은 열 수 없다
    pending = c.post(f"{BASE}/actions/view", json={"rows": [{"attach_group_seq": world["e"], "serl": 1}]}).json()["open_url"]
    r = c.get(pending)
    assert r.status_code == 403 and "가져오는 중" in r.json()["message"]
    assert c.post(f"{BASE}/actions/view", json={"rows": []}).status_code == 422
    with db() as s:
        results = [core.code_name(x.result) for x in s.scalars(select(SyDocViewLog).order_by(SyDocViewLog.view_seq))]
        assert results == ["보기", "내려받기", "거부"]  # 모든 꺼내기가 기록된다(삭제 표시 파일은 판정 전에 없는 파일)


def test_attach_part_cannot_write_from_this_screen(login_as, world):  # 01 5.22 올리기·삭제는 업무 화면의 첨부 부품에서만
    c = login_as("s22_audit")
    assert c.get(f"/api/v1/mes/sy/attach/{world['a']}?program_id=01-22").status_code == 200
    r = c.post("/api/v1/mes/sy/attach?program_id=01-22", data={"sec_grade": "2", "data_origin": "1"}, files={"file": ("x.txt", b"x")})
    assert r.status_code == 403
    assert c.delete(f"/api/v1/mes/sy/attach/{world['a']}/1?program_id=01-22").status_code == 403


def test_refetch_action(login_as, world, db):  # 01 5.22 [가져오기 다시]: 실패한 ERP 사본만, IF.RESEND 기능
    data = b"abc"
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).first()
        a.base_url, a.use_yn, a.valid_from, a.valid_to = "http://erp.test/if/v1", True, None, None
        ifaccounts.input_key(a, "test-erp-key-0123456789")
        f = s.get(SyAttachFile, (world["e"], 1))
        f.fetch_status, f.fetch_error = "실패", "해시가 다릅니다"
    ifclient.set_transport(httpx.MockTransport(lambda req: httpx.Response(200, content=data)))
    sysadmin = login_as("s22_sys")  # SYSADMIN은 IF.RESEND 기능이 있다
    assert "가져오기 다시" in [x["label"] for x in sysadmin.get(f"{BASE}/def").json()["def"]["actions"]]
    assert "가져오기 다시" not in [x["label"] for x in login_as("s22_audit").get(f"{BASE}/def").json()["def"]["actions"]]
    assert login_as("s22_audit").post(f"{BASE}/actions/refetch", json={"rows": [{"attach_group_seq": world["e"], "serl": 1}]}).status_code == 403
    # 실패가 아닌 파일은 다시 받지 않는다
    r = sysadmin.post(f"{BASE}/actions/refetch", json={"rows": [{"attach_group_seq": world["a"], "serl": 1}]})
    assert r.status_code == 409 or r.status_code == 422
    r = sysadmin.post(f"{BASE}/actions/refetch", json={"rows": [{"attach_group_seq": world["e"], "serl": 1}]})
    assert r.status_code == 200 and "성공 1건" in r.json()["message"]
    assert _q(sysadmin, fetch_status="완료")[(world["e"], 1)]["hash12"] == hashlib.sha256(data).hexdigest()[:12]


def test_limit_notice_when_truncated(login_as, world, monkeypatch):  # 01 5.22: 한도에서 잘리면 머리에 안내한다
    from mes.modules.sy.screens import s01_22

    c = login_as("s22_audit")
    full = c.post(f"{BASE}/query", json={"cond": {}}).json()
    n = len(full["sheets"]["files"]["rows"])
    assert full["head"]["limit_notice"] == "" and n >= 3
    monkeypatch.setattr(s01_22, "LIMIT", n - 1)
    r = c.post(f"{BASE}/query", json={"cond": {}}).json()
    assert len(r["sheets"]["files"]["rows"]) == n - 1 and f"{n - 1}건을 넘어" in r["head"]["limit_notice"]
