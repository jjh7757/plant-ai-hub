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
        h = sign_headers("mes-to-erp", sk, b"")
        return client.get(f"/if/v1/erp/files/{key}", headers=h)

    r = get(f"{g}-{serl}")
    assert r.status_code == 200 and r.content == b"PDF"
    assert get(f"{g2}-{serl2}").status_code == 404
    assert get("abc").status_code == 404
    with db() as s:
        logs = s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-09").order_by(IfLog.log_seq)).all()
        assert [(lg.if_key, lg.http_status) for lg in logs[:2]] == [(f"{g}-{serl}", 200), (f"{g2}-{serl2}", 404)]
    _ = (json, SyProgram)
