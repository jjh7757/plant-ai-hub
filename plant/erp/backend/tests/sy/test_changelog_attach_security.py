"""규격 2.5절 공통 부품의 권한: 변경내역(`change_log`)과 첨부파일관리(`attach`), 파일 조회(ERP 01 9.5절).

권한 없는 사람이 거절당하는지를 본다.
"""

import json

import pytest
from sqlalchemy import select

from plant_common import attach as attachmod
from plant_common.codes import code
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ifm.models import IfAccount, IfLog
from erp.modules.sy.models import SyAttachGroup, SyGroupDetailAuth, SyProcMenu, SyProcMenuItem, SyProgram
from erp.modules.sy.seed.s120_menus import add_program
from erp.modules.sy.seed.s130_groups import group

from ..testmodels import TtApprDoc

T = "/api/v1/tt/FrmWTTDoc"


@pytest.fixture()
def ttdoc(db):
    """시험 화면을 [운영] 전사정보(OPR-010)에 넣고 금액권한 여부를 켠다. 관리자 그룹은 OPR-010 RW, 인사 그룹은 R."""
    with db() as s:
        p = add_program(s, "FrmWTTDoc", "시험문서", "입력", 1, "운영/기본", amount_auth=True)
        m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == "OPR-010")).one()
        s.add(SyProcMenuItem(proc_menu_seq=m.proc_menu_seq, serl=99, disp_name="시험",
                             elem_kind=code("1013", "직접 입력"), program_seq=p.program_seq))
        # 관리자 그룹에는 금액 권한을 주고 인사 그룹에는 주지 않는다
        d = s.get(SyGroupDetailAuth, (group(s, "관리자").group_seq, m.proc_menu_seq))
        d.can_amount = True


# ---------------------------------------------------------------- 변경내역


def test_change_log_requires_program_and_tables(admin, make_user, login_as):
    admin.post("/api/v1/da/FrmWDACust/save", json={"head": {
        "cust_name": "거래처", "domestic_kind": code("1103", "해외"), "trade_status": code("1104", "거래중")},
        "sheets": {"kind": [{"_state": "A", "cust_kind": code("1101", "매출처")}]}})
    url = "/api/v1/sy/change-log"
    ok = admin.get(url, params={"program_id": "FrmWDACust", "table": "da_cust", "key": "1"})
    assert ok.status_code == 200 and ok.json()["rows"]
    # program_id 없이는 부를 수 없다
    assert admin.get(url, params={"table": "da_cust", "key": "1"}).status_code == 422
    # 화면 정의의 change_log.tables 밖의 테이블(사용자·권한)은 Administrator도 거절
    r = admin.get(url, params={"program_id": "FrmWDACust", "table": "sy_user", "key": "1"})
    assert r.status_code == 403
    r = admin.get(url, params={"program_id": "FrmWDACust", "table": "da_cust,sy_group_detail_auth", "key": "1"})
    assert r.status_code == 403
    # change_log가 없는 화면
    from plant_common.screen import REGISTRY

    bare = next(p for p, scr in sorted(REGISTRY.items()) if scr.change_log is None)
    assert admin.get(url, params={"program_id": bare, "table": "da_item", "key": "1"}).status_code == 403
    # 그 화면의 읽기 권한이 없는 사람(인사 그룹은 [기본] 거래처정보 권한 없음)
    make_user("hr1", ["인사"])
    r = login_as("hr1").get(url, params={"program_id": "FrmWDACust", "table": "da_cust", "key": "1"})
    assert r.status_code == 403


def test_change_log_masks_amount(admin, ttdoc, make_user, login_as):
    r = admin.post(f"{T}/save", json={"head": {"doc_no": "D1", "amount": 1000}, "sheets": {}})
    key = r.json()["key"]
    admin.post(f"{T}/save", json={"head": {"doc_seq": key["doc_seq"], "doc_no": "D1", "amount": 2000}, "sheets": {}})
    params = {"program_id": "FrmWTTDoc", "table": "tt_appr_doc", "key": str(key["doc_seq"])}
    make_user("mgr", ["관리자"])  # 금액 권한 있음
    make_user("hr1", ["인사"])  # 읽기만, 금액 권한 없음
    full = login_as("mgr").get("/api/v1/sy/change-log", params=params).json()["rows"]
    assert any(r["field"] == "amount" and r["after"] == 2000 for r in full)
    masked = login_as("hr1").get("/api/v1/sy/change-log", params=params).json()["rows"]
    amt = [r for r in masked if r["field"] == "amount"]
    assert amt and all(r["before"] is None and r["after"] is None for r in amt)
    assert any(r["field"] == "doc_no" and r["after"] == "D1" for r in masked)  # 다른 칸은 보인다


# ---------------------------------------------------------------- 첨부


def _upload(c, group_seq=None, grade=None, program_id="FrmWTTDoc", name="a.txt"):
    data = {}
    if group_seq:
        data["group_seq"] = str(group_seq)
    if grade is not None:
        data["sec_grade"] = str(grade)
    return c.post(f"/api/v1/sy/attach?program_id={program_id}", files={"file": (name, b"hello", "text/plain")},
                  data=data)


def test_attach_upload_list_and_owner_checks(app, ttdoc, make_user, login_as, db):
    make_user("mgr", ["관리자"])
    make_user("mgr2", ["관리자"])
    make_user("hr1", ["인사"])
    a = login_as("mgr")
    r = _upload(a, grade=2)
    assert r.status_code == 200, r.text
    g = r.json()["group_seq"]
    # 아직 문서에 저장되지 않은 새 묶음은 만든 사람만 본다
    assert a.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWTTDoc"}).status_code == 200
    b = login_as("mgr2")
    assert b.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWTTDoc"}).status_code == 403
    # 문서에 붙인 뒤에는 그 화면 읽기 권한이 있는 사람이 본다
    key = a.post(f"{T}/save", json={"head": {"doc_no": "D1", "attach_group_seq": g, "sec_grade": 2}, "sheets": {}}).json()["key"]
    lst = b.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWTTDoc"}).json()["rows"]
    assert [x["name"] for x in lst] == ["a.txt"] and lst[0]["file_key"] == f"{g}-1"
    assert b.get(f"/api/v1/sy/attach/{g}/1", params={"program_id": "FrmWTTDoc"}).content == b"hello"
    # 읽기만 있는 사람은 올리기·삭제 불가
    h = login_as("hr1")
    assert h.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWTTDoc"}).status_code == 200
    assert _upload(h, g, 2).status_code == 403
    assert h.delete(f"/api/v1/sy/attach/{g}/1", params={"program_id": "FrmWTTDoc"}).status_code == 403
    # 읽기 권한이 있는 다른 화면의 program_id를 넣어도 남의 묶음은 못 본다
    assert a.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWDACust"}).status_code == 403
    # 다른 테이블의 묶음
    with db() as s:
        other = SyAttachGroup(src_table="da_cust", src_seq=1)
        s.add(other)
        s.flush()
        og = other.attach_group_seq
    assert a.get(f"/api/v1/sy/attach/{og}", params={"program_id": "FrmWTTDoc"}).status_code == 403
    # 문서 저장에서 다른 테이블의 묶음을 붙이면 거절(attach.claim)
    r = a.post(f"{T}/save", json={"head": {"doc_no": "D2", "attach_group_seq": og}, "sheets": {}})
    assert r.status_code == 422
    # 등급: 파일 등급은 문서 등급(2)보다 낮게 둘 수 없다
    r = _upload(a, g, 1)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sec_grade"
    assert _upload(a, g, 3).status_code == 200
    # 결재중 문서는 추가·삭제를 막는다
    with db() as s:
        s.get(TtApprDoc, key["doc_seq"]).appr_status = code("1008", "결재중")
    assert _upload(a, g, 3).status_code == 409
    assert a.delete(f"/api/v1/sy/attach/{g}/1", params={"program_id": "FrmWTTDoc"}).status_code == 409
    with db() as s:
        s.get(TtApprDoc, key["doc_seq"]).appr_status = code("1008", "상신전")
    assert a.delete(f"/api/v1/sy/attach/{g}/1", params={"program_id": "FrmWTTDoc"}).status_code == 200
    assert [x["serl"] for x in a.get(f"/api/v1/sy/attach/{g}", params={"program_id": "FrmWTTDoc"}).json()["rows"]] == [2]


# ---------------------------------------------------------------- 파일 조회 GET /if/v1/erp/files/{파일키}


def test_if_files_only_sent_keys(app, client, db):
    from plant_common.integration.outbox import enqueue

    with db() as s:
        g, serl = attachmod.add_file(None, "성적서.pdf", b"PDF", src=("tt_appr_doc", None), session=s)
        g2, serl2 = attachmod.add_file(None, "비밀.pdf", b"NO", src=("tt_appr_doc", None), session=s)
        acct = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one()
        sk = derive_sign_key(accounts.issue_key(acct))
        # IF-MES-09 본문에 실린 파일키만 내준다
        enqueue("IF-MES-09", "ISSUE-1", {"rows": [{"files": [{"url": f"/if/v1/erp/files/{g}-{serl}"}]}]}, session=s)

    def get(key):
        h = sign_headers("mes-to-erp", sk, b"", method="GET", url=f"/if/v1/erp/files/{key}")
        return client.get(f"/if/v1/erp/files/{key}", headers=h)

    r = get(f"{g}-{serl}")
    assert r.status_code == 200 and r.content == b"PDF"
    assert get(f"{g2}-{serl2}").status_code == 404
    assert get("abc").status_code == 404
    # 서명 v2(2026-12-11): 가로챈 서명으로 경로·쿼리·메서드를 바꿔 쓸 수 없다
    sent = f"/if/v1/erp/files/{g}-{serl}"
    h = sign_headers("mes-to-erp", sk, b"", method="GET", url=sent)
    assert client.get(f"/if/v1/erp/files/{g2}-{serl2}", headers=h).status_code == 401  # 경로
    assert client.get(sent + "?download=1", headers=sign_headers("mes-to-erp", sk, b"", method="GET", url=sent)).status_code == 401  # 쿼리
    assert client.get(sent, headers=sign_headers("mes-to-erp", sk, b"", method="POST", url=sent)).status_code == 401  # 메서드
    with db() as s:
        logs = s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-09").order_by(IfLog.log_seq)).all()
        assert [(lg.if_key, lg.http_status) for lg in logs[:2]] == [(f"{g}-{serl}", 200), (f"{g2}-{serl2}", 404)]
    _ = (json, SyProgram)


# ---------------------------------------------------------------- 검토 지적(01 가): 변경내역 키·작업자, 첨부 가로채기·범위


def test_change_log_key_is_escaped_and_required(admin):
    """키의 `%`·`_`는 문자 그대로 찾고(전 문서 기록이 나오면 안 된다), 빈 키는 거절한다(422)."""
    admin.post("/api/v1/da/FrmWDACust/save", json={"head": {
        "cust_name": "거래처", "domestic_kind": code("1103", "해외"), "trade_status": code("1104", "거래중")},
        "sheets": {"kind": [{"_state": "A", "cust_kind": code("1101", "매출처")}]}})
    url = "/api/v1/sy/change-log"
    base = {"program_id": "FrmWDACust", "table": "da_cust"}
    assert admin.get(url, params={**base, "key": "1"}).json()["rows"]
    for wild in ("%", "_", "1%", "%1"):
        r = admin.get(url, params={**base, "key": wild})
        assert r.status_code == 200 and r.json()["rows"] == [], wild
    for empty in ("", "  "):
        assert admin.get(url, params={**base, "key": empty}).status_code == 422, repr(empty)


def test_change_log_shows_actor_label_when_no_user(admin, db):
    """작업자 사용자가 없는 기록(연동·예약)은 `시스템`만이 아니라 작업 주체 이름을 보인다."""
    from plant_common import context as ctxmod
    from plant_common.audit import log_change

    with ctxmod.use(user_seq=None, actor_kind="if", actor_label="연동:gw-to-erp"), db() as s:
        log_change("da_cust", 987, "수정", {"cust_name": ["가", "나"]}, session=s)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label=None), db() as s:
        log_change("da_cust", 988, "수정", {"cust_name": ["가", "나"]}, session=s)
    p = {"program_id": "FrmWDACust", "table": "da_cust"}
    rows = admin.get("/api/v1/sy/change-log", params={**p, "key": "987"}).json()["rows"]
    assert rows and rows[0]["changed_by"] == "연동:gw-to-erp"
    rows = admin.get("/api/v1/sy/change-log", params={**p, "key": "988"}).json()["rows"]
    assert rows and rows[0]["changed_by"] == "시스템"


def test_attach_claim_only_by_creator(app, ttdoc, make_user, login_as, db):
    """아직 어느 문서에도 붙지 않은 묶음은 만든 사람만 자기 문서에 붙인다(남의 미저장 첨부 가로채기 방지)."""
    make_user("mgr", ["관리자"])
    make_user("mgr2", ["관리자"])
    a, b = login_as("mgr"), login_as("mgr2")
    g = _upload(a, grade=2).json()["group_seq"]
    r = b.post(f"{T}/save", json={"head": {"doc_no": "STEAL", "attach_group_seq": g}, "sheets": {}})
    assert r.status_code == 422, r.text
    with db() as s:
        assert s.get(SyAttachGroup, g).src_seq is None
    # 만든 사람은 붙일 수 있고, 이미 그 문서에 붙은 묶음은 다시 저장해도 통과한다
    key = a.post(f"{T}/save", json={"head": {"doc_no": "OK", "attach_group_seq": g, "sec_grade": 2}, "sheets": {}}).json()["key"]
    r = a.post(f"{T}/save", json={"head": {"doc_seq": key["doc_seq"], "doc_no": "OK", "attach_group_seq": g, "sec_grade": 2}, "sheets": {}})
    assert r.status_code == 200, r.text
    # 이미 붙은 묶음은 다른 사람도 다른 문서에 못 붙인다
    r = b.post(f"{T}/save", json={"head": {"doc_no": "STEAL2", "attach_group_seq": g}, "sheets": {}})
    assert r.status_code == 422


def test_attach_claim_function_requester(app, db):
    from plant_common.errors import Invalid

    with db() as s:
        g = SyAttachGroup(src_table="tt_appr_doc", src_seq=None)
        s.add(g)
        s.flush()
        g.created_by = 41
        s.flush()
        with pytest.raises(Invalid):
            attachmod.claim(g.attach_group_seq, "tt_appr_doc", 1, user_seq=42, session=s)
        attachmod.claim(g.attach_group_seq, "tt_appr_doc", 1, user_seq=41, session=s)
        assert g.src_seq == 1


def test_attach_upload_limit_and_value_ranges(app, ttdoc, make_user, login_as, monkeypatch):
    from erp.modules.sy import api as syapi

    make_user("mgr", ["관리자"])
    a = login_as("mgr")

    def up(grade, origin, name="a.txt"):
        data = {"sec_grade": str(grade), "data_origin": str(origin)}
        return a.post("/api/v1/sy/attach?program_id=FrmWTTDoc", files={"file": (name, b"hello", "text/plain")}, data=data)

    assert up(2, 1).status_code == 200
    for g, o in ((0, 1), (5, 1), (-1, 1), (2, 0), (2, 4)):
        r = up(g, o)
        assert r.status_code == 422, (g, o, r.text)
    monkeypatch.setattr(syapi, "MAX_UPLOAD", 4)
    assert up(2, 1).status_code == 422


def test_attach_download_content_type_fixed(app, ttdoc, make_user, login_as):
    make_user("mgr", ["관리자"])
    a = login_as("mgr")
    r = a.post("/api/v1/sy/attach?program_id=FrmWTTDoc", files={"file": ("x.html", b"<script>1</script>", "text/html")},
               data={"sec_grade": "2"})
    g = r.json()["group_seq"]
    got = a.get(f"/api/v1/sy/attach/{g}/1", params={"program_id": "FrmWTTDoc"})
    assert got.status_code == 200 and got.headers["content-type"].startswith("application/octet-stream")
    assert got.headers["content-disposition"].startswith("attachment")
