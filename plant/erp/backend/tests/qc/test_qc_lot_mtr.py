"""수입검사입력의 Lot 성적서 첨부(행 첨부, ERP 04 5.5.2절·6.6절 `lg_lot.attach_group_seq`, 규격 2.5절)와 IF-MES-09 파일 목록.

- 올린 묶음은 저장 버튼과 무관하게 그 Lot에 바로 걸린다. 검사 확정 뒤에도 더 올릴 수 있고 지우기만 막힌다.
- 파일 등급은 그 Lot의 검사의뢰가 속한 프로젝트·품목의 등급 이상이다(개요 4.6절).
- 그 Lot가 프로젝트자재출고되면 IF-MES-09 본문 `files`에 파일 참조가 실리고, MES 계정(`mes-to-erp`)이 그 주소를 부르면 ERP가 내준다.
"""

import json

import pytest
from sqlalchemy import select

from plant_common import attach as attachmod
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.da.models import DaItemUnit
from erp.modules.ifm.models import IfAccount
from erp.modules.lg.models import LgLot
from erp.modules.pj.models import PjProject
from tests.pj.matkit import OUT, out_head, out_row, outbox, pjt_wh, save_out, setup_mes, stock_in
from tests.pu.pu_helpers import ctx

from .qckit import delv_env, make_delv, req_of
from .test_FrmWQCIncomingInsp import P, delv_state, open_doc, row, save  # noqa: F401

A = "/api/v1/sy/attach"
PDF = b"%PDF-1.4 mill test certificate"


@pytest.fixture()
def env(db):
    return delv_env(db)


def lot_delv(admin, env, db):
    dk = make_delv(admin, env, "po_lot_it", "40", lot_no="L-MTR-1")
    return dk, req_of(db, dk)


def up(c, lot_seq, *, grade=2, name="HBS-MTC.pdf", data=PDF, group=None):
    form = {"program_id": "FrmWQCIncomingInsp"}
    body = {"row_key": str(lot_seq), "sec_grade": str(grade), "data_origin": "1"}
    if group:
        body["group_seq"] = str(group)
    return c.post(A, params=form, data=body, files={"file": (name, data, "application/pdf")})


def lot_group(db, lot_seq):
    with ctx(), db() as s:
        return s.get(LgLot, lot_seq).attach_group_seq


def test_definition_has_row_attach_and_columns(admin):  # 화면 정의: 행 첨부 탭과 성적서파일 칸. 서버 전용 값(table·key_col)은 JSON에 나가지 않는다
    d = admin.get(f"{P}/def").json()["def"]
    assert d["row_attach"] == {"sheet": "items", "key": "lot_seq", "label": "성적서첨부"}
    cols = {c["name"]: c for c in d["sheets"][0]["columns"]}
    assert cols["mtr_file_count"]["label"] == "성적서파일" and cols["mtr_file_count"]["readonly"]
    assert cols["attach_group_seq"]["hidden"] and cols["lot_seq"]["hidden"]


def test_upload_binds_to_lot_before_save_and_shows_in_query(admin, env, db):  # 저장 전에도 올려진다: 묶음이 그 Lot에 바로 걸린다
    dk, rq = lot_delv(admin, env, db)
    assert lot_group(db, rq["lot_seq"]) is None
    r = up(admin, rq["lot_seq"])
    assert r.status_code == 200, r.text
    g = r.json()["group_seq"]
    assert lot_group(db, rq["lot_seq"]) == g
    with ctx(), db() as s:
        assert [f.file_name for f in attachmod.list_files(g, session=s)] == ["HBS-MTC.pdf"]
    r2 = up(admin, rq["lot_seq"], name="second.pdf", data=PDF + b"2")  # 두 번째 파일은 같은 묶음에
    assert r2.status_code == 200 and r2.json()["group_seq"] == g and r2.json()["serl"] == 2
    lst = admin.get(f"{A}/{g}", params={"program_id": "FrmWQCIncomingInsp", "row_key": rq["lot_seq"]}).json()["rows"]
    assert [x["name"] for x in lst] == ["HBS-MTC.pdf", "second.pdf"]
    dl = admin.get(f"{A}/{g}/1", params={"program_id": "FrmWQCIncomingInsp", "row_key": rq["lot_seq"]})
    assert dl.status_code == 200 and dl.content == PDF
    # 검사를 확정해 저장한 뒤 조회에서 파일 수와 묶음이 행에 실린다
    s1 = save(admin, env, db, [row(rq, "40", heat_no="HT-M-1", mill_cert_no="MC-M-1", mtr_checked=True)])
    assert s1.status_code == 200, s1.text
    r0 = open_doc(admin, s1.json()["key"]["insp_seq"])["sheets"]["items"]["rows"][0]
    assert r0["mtr_file_count"] == 2 and r0["attach_group_seq"] == g
    # 코드도움도 같은 칸을 준다(새 행에서 의뢰를 고르면 묶음이 같이 채워진다)
    # 이미 확정된 의뢰는 코드도움에 나오지 않으므로 새 납품으로 본다
    dk2 = make_delv(admin, env, "po_lot_it", "30", lot_no="L-MTR-2")
    rq2 = req_of(db, dk2)
    up(admin, rq2["lot_seq"])
    h = admin.get("/api/v1/sy/codehelp/qc_insp_req", params={"q": "", "program_id": "FrmWQCIncomingInsp", "ctx": '{"insp_kind": "수입검사"}'})
    x = next(x for x in h.json()["rows"] if x["insp_req_no"] == rq2["insp_req_no"])
    assert x["mtr_file_count"] == 1 and x["attach_group_seq"] == lot_group(db, rq2["lot_seq"])


def test_after_confirm_can_add_but_not_delete(admin, env, db):  # 늦게 오는 성적서는 더 올릴 수 있다. 확정의 근거는 못 지운다
    dk, rq = lot_delv(admin, env, db)
    g = up(admin, rq["lot_seq"]).json()["group_seq"]
    assert admin.delete(f"{A}/{g}/1", params={"program_id": "FrmWQCIncomingInsp", "row_key": rq["lot_seq"]}).status_code == 200  # 확정 전에는 지워진다
    assert up(admin, rq["lot_seq"], name="again.pdf").json()["serl"] == 2
    s1 = save(admin, env, db, [row(rq, "40", heat_no="HT-M-2", mill_cert_no="MC-M-2", mtr_checked=True)])
    assert s1.status_code == 200
    late = up(admin, rq["lot_seq"], name="late.pdf", data=PDF + b"late")
    assert late.status_code == 200 and late.json()["serl"] == 3
    d = admin.delete(f"{A}/{g}/3", params={"program_id": "FrmWQCIncomingInsp", "row_key": rq["lot_seq"]})
    assert d.status_code == 409 and "확정" in d.json()["message"]


def test_row_attach_rules(admin, env, db):  # 다른 Lot의 묶음·수입검사 의뢰 없는 Lot·없는 Lot·등급 하한·권한
    dk, rq = lot_delv(admin, env, db)
    dk2 = make_delv(admin, env, "po_lot_it", "10", lot_no="L-MTR-9")
    rq2 = req_of(db, dk2)
    g = up(admin, rq["lot_seq"]).json()["group_seq"]
    prm = {"program_id": "FrmWQCIncomingInsp"}
    # 다른 Lot의 키로 이 묶음을 보거나 지우지 못한다
    assert admin.get(f"{A}/{g}", params=prm | {"row_key": rq2["lot_seq"]}).status_code == 403
    assert admin.delete(f"{A}/{g}/1", params=prm | {"row_key": rq2["lot_seq"]}).status_code == 403
    assert admin.get(f"{A}/{g}", params=prm | {"row_key": 987654}).status_code == 404
    # 수입검사 의뢰가 없는 Lot(MES 쪽에서 쓰는 Lot 등)에는 이 화면으로 올릴 수 없다
    with ctx(), db() as s:
        from erp.modules.lg.services import register_lot

        stray = register_lot(s, item_seq=env["lot_it"], lot_no="L-STRAY", src_kind="PUDELV", src_seq=0, src_serl=0, heat_no=None, mill_cert_no=None)
        s.commit()
    assert up(admin, stray).status_code == 403
    # 행 첨부가 없는 화면
    assert admin.get(f"{A}/{g}", params={"program_id": "FrmWQCInspReqList", "row_key": rq["lot_seq"]}).status_code == 403
    # 첨부 묶음 키를 문서 키로 쓰는 머리 첨부 경로는 이 화면에 없다
    assert admin.get(f"{A}/{g}", params=prm).status_code == 403
    # 등급 하한: 프로젝트 등급이 3이면 2등급 파일은 못 올린다
    with ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == env["pjt"], PjProject.is_current == True)).one()  # noqa: E712
        p.sec_grade = 3
        s.commit()
    low = up(admin, rq["lot_seq"], grade=2, name="low.pdf")
    assert low.status_code == 422 and "등급" in json.dumps(low.json(), ensure_ascii=False)
    assert up(admin, rq["lot_seq"], grade=3, name="ok.pdf").status_code == 200


def test_read_only_user_cannot_upload(admin, env, db, make_user, login_as):  # 화면 읽고쓰기 권한이 없으면 올릴 수 없다
    dk, rq = lot_delv(admin, env, db)
    make_user("mtr_nobody", [])
    assert up(login_as("mtr_nobody"), rq["lot_seq"]).status_code == 403


def test_lot_files_reach_if_mes_09_and_mes_can_fetch(admin, env, db, client):  # Lot의 성적서 → 자재출고 IF-MES-09 본문 files → MES 계정이 ERP 파일 조회
    calls = setup_mes(db)  # noqa: F841
    dk, rq = lot_delv(admin, env, db)
    g = up(admin, rq["lot_seq"], name="HBS-MTC-1.pdf").json()["group_seq"]
    s1 = save(admin, env, db, [row(rq, "40", heat_no="HT-M-3", mill_cert_no="MC-M-3", mtr_checked=True)])
    assert s1.status_code == 200, s1.text
    with ctx(), db() as s:  # 시험 품목에는 단위 등록이 없다(출고 화면이 품목의 등록 단위만 받는다)
        s.add(DaItemUnit(item_seq=env["lot_it"], unit_seq=env["unit"], conv_num=1, conv_den=1))
        s.commit()
    wh = pjt_wh(db, env["pjt"])
    stock_in(db, env["pjt"], env["lot_it"], 20, wh_seq=wh, unit_seq=env["u1"], lot_seq=rq["lot_seq"])
    k = save_out(admin, out_head(db, env["pjt"]), [out_row(db, env["pjt"], env["lot_it"], 5, wh_seq=wh, lot_seq=rq["lot_seq"], unit_seq=env["u1"], qty_unit_seq=env["unit"])])["key"]
    ob = outbox(db)
    assert len(ob) == 1
    f = ob[0][2]["rows"][0]["files"]
    assert len(f) == 1 and f[0]["file_name"] == "HBS-MTC-1.pdf" and f[0]["file_size"] == len(PDF) and len(f[0]["file_hash"]) == 64
    assert f[0]["url"] == f"/if/v1/erp/files/{g}-1"
    # MES가 그 주소를 연동 계정으로 부르면 내준다(서명의 본문 자리는 빈 문자열). 보낸 본문에 없는 다른 파일은 404
    with ctx(), db() as s:
        acct = s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one()
        sk = derive_sign_key(accounts.issue_key(acct))
        other, o_serl = attachmod.add_file(None, "other.pdf", b"nope", src=("lg_lot", None), session=s)
        s.commit()
    got = client.get(f[0]["url"], headers=sign_headers("mes-to-erp", sk, b"", method="GET", url=f[0]["url"]))
    assert got.status_code == 200 and got.content == PDF
    assert "HBS-MTC-1" in got.headers["content-disposition"]
    import hashlib

    assert hashlib.sha256(got.content).hexdigest() == f[0]["file_hash"]
    other_url = f"/if/v1/erp/files/{other}-{o_serl}"
    assert client.get(other_url, headers=sign_headers("mes-to-erp", sk, b"", method="GET", url=other_url)).status_code == 404
    _ = k
