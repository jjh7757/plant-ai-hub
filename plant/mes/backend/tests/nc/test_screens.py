"""05-10 부적합관리(5.18절)·05-11 부적합조회(5.19절)·05-12 부적합보고서(5.20절, PDF 등급 403)·P05-07 POP(5.7절, 9.3절 `/api/v1/pop/nc/ncrs`).
쓰기 버튼의 공장·등급 검사(8.3절, 검토 지적 유형)도 본다."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.nc.models import NcNcr

from ..attach_help import own_attach
from ..md.helpers import grant_plants
from ..qi.helpers import make_witness
from .helpers import SYS, issued, scene

P10, P11, P12 = "/api/v1/mes/nc/05-10", "/api/v1/mes/nc/05-11", "/api/v1/mes/nc/05-12"
PDF = "/api/v1/mes/nc/reports/{}/print"


def test_05_10_flow_by_screen(d0118, admin, db):  # 5.18: 조회·맥락으로 새 문서·저장(초안)·[발행]·[처리유형 결정]·[동의 기록]·[보고서]·이력 탭
    with db() as s:
        x = scene(s, "S1")
        plant, insp, joint = x.sc.wos["P70"].plant_seq, x.insp, x.fails[0]
        ctx = {"channel": "관리화면", "wo_seq": x.sc.wos["P70"].wo_seq, "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}],
               "found_insp_seq": insp, "src": "QI"}
        w = make_witness(s, "T문S1", "공인검사원")
        draft = x.drafts[0]
    r = admin.post(f"{P10}/query", json={"cond": {"plant_seq": plant}, "key": {"ncr_ctx": ctx}})  # 05-06·05-07 [부적합 발행]이 여는 모양(정함)
    d = r.json()
    assert r.status_code == 200 and d["head"]["ncr_seq"] is None and d["sheets"]["targets"]["rows"][0]["target_no"] == x.joints[0].joint_no
    head = {**d["head"], "defect_type_seq": None, "content": "공정 중 발견", "_state": "A"}
    from mes.modules.md.models import MdDefectType

    with db() as s:
        head["defect_type_seq"] = s.scalars(select(MdDefectType.defect_type_seq).where(MdDefectType.defect_type_cd == "DT01")).one()
    r = admin.post(f"{P10}/save", json={"head": head, "sheets": {"targets": d["sheets"]["targets"]["rows"]}})
    assert r.status_code == 200, r.text
    new_key = r.json()["key"]
    lst = admin.post(f"{P10}/query", json={"cond": {"plant_seq": plant, "found_insp_no": None}}).json()["sheets"]["ncrs"]["rows"]
    assert {x_["ncr_seq"] for x_ in lst} >= {draft, new_key["ncr_seq"]}
    assert admin.post(f"{P10}/actions/report", json={"key": {"ncr_seq": draft}}).status_code == 409  # 초안은 보고서 없음
    r = admin.post(f"{P10}/actions/issue", json={"key": {"ncr_seq": draft}})
    assert r.status_code == 200, r.text
    r = admin.post(f"{P10}/actions/decide", json={"key": {"ncr_seq": draft}, "params": {"disp_kind": "보수", "disp_basis": "보수"}})
    assert r.status_code == 200 and "공인검사원회부" in r.json()["message"]
    r = admin.post(f"{P10}/actions/consent", json={"key": {"ncr_seq": draft}, "params": {"answer": "동의", "witness_seq": w}})
    assert r.status_code == 422 and r.json()["code"] == "need_sign"  # 서명본★
    with db() as s:
        from ..qi.helpers import make_attach

        g = make_attach(s, "nc_consent")
    own_attach(admin, g)
    r = admin.post(f"{P10}/actions/consent", json={"key": {"ncr_seq": draft}, "params": {"answer": "동의", "witness_seq": w, "attach_group_seq": g}})
    assert r.status_code == 200, r.text
    q = admin.post(f"{P10}/query", json={"cond": {"plant_seq": plant}, "key": {"ncr_seq": draft}}).json()
    assert code_name(q["head"]["status"]) == "처리중" and q["head"]["repair_rev"] == 1
    assert [code_name(h["event"]) for h in q["sheets"]["hist"]["rows"]] == ["초안", "발행", "결정", "동의"]
    assert q["sheets"]["hist"]["rows"][1]["seq_no"] == 1 and q["sheets"]["consents"]["rows"][0]["witness_name"] == "T문S1"
    assert admin.post(f"{P10}/actions/report", json={"key": {"ncr_seq": draft}}).json()["open_url"] == PDF.format(draft)
    r = admin.post(f"{P10}/delete", json={"key": {"ncr_seq": draft}})
    assert r.status_code == 409  # 발행된 부적합은 지우지 않는다
    # 05-11 목록과 05-12 PDF
    rows = admin.post(f"{P11}/query", json={"cond": {"plant_seq": plant, "open_only": True}}).json()["sheets"]["rows"]["rows"]
    one = next(r_ for r_ in rows if r_["ncr_seq"] == draft)
    assert one["consent_text"] == "공인검사원회부 동의" and one["send_state"].startswith("2 ") and one["days"] == 0
    p = admin.get(PDF.format(draft))
    assert p.status_code == 200 and p.content.startswith(b"%PDF")
    assert admin.post(f"{P12}/query", json={"cond": {"plant_seq": plant}}).json()["sheets"]["rows"]["rows"][0]["ncr_seq"] == draft


def test_05_10_consent_with_signed_copy_from_attach_tab(d0118, admin, db):  # 실연동 점검 D10: [동의 기록]의 서명본을 화면의 첨부 탭으로 올린다
    """화면 틀의 처리 버튼은 파일을 싣지 못하므로 서명본은 05-10의 첨부파일관리 탭(`attach_source` = `nc_ncr`)으로 올리고 [동의 기록]을 누른다.
    그 묶음(아직 어느 문서에도 붙지 않은 `nc_ncr` 묶음)을 동의 행이 받아야 한다. 전에는 `nc_consent`로 붙이려다 422 "다른 문서의 첨부 묶음"이었다."""
    with db() as s:
        x = scene(s, "S7")
        n = issued(s, x)
        plant, seq = n.plant_seq, n.ncr_seq
        w = make_witness(s, "T문S7", "공인검사원")
    r = admin.post(f"{P10}/actions/decide", json={"key": {"ncr_seq": seq}, "params": {"disp_kind": "보수", "disp_basis": "보수"}})
    assert r.status_code == 200, r.text
    up = admin.post("/api/v1/mes/sy/attach?program_id=05-10", data={"sec_grade": "3", "data_origin": "1"},
                    files={"file": ("sign.pdf", b"%PDF-1.4 signed")})
    assert up.status_code == 200, up.text
    r = admin.post(f"{P10}/actions/consent", json={"key": {"ncr_seq": seq}, "params": {"answer": "동의", "witness_seq": w}})
    assert r.status_code == 200, r.text
    q = admin.post(f"{P10}/query", json={"cond": {"plant_seq": plant}, "key": {"ncr_seq": seq}}).json()
    assert code_name(q["head"]["status"]) == "처리중"
    from mes.modules.nc.models import NcConsent
    from mes.modules.sy.models import SyAttachGroup

    with db() as s:
        c = s.scalars(select(NcConsent).where(NcConsent.ncr_seq == seq)).one()
        g = s.get(SyAttachGroup, c.attach_group_seq)
        assert c.attach_group_seq == up.json()["group_seq"] and (g.src_table, g.src_seq) == ("nc_consent", c.consent_seq)


def test_write_checks_plant_and_grade(d0118, db, make_user, login_as):  # 8.3 + 검토 지적: 쓰기 버튼은 쓰기 공장·등급, 출력은 등급(403)
    with db() as s:
        x = scene(s, "S2")
        n = issued(s, x)
        plant, seq = n.plant_seq, n.ncr_seq
    u = make_user("tnc_ro", ["QAMGR"])
    grant_plants(db, u.worker_seq, r=[plant])  # 읽기만
    c = login_as("tnc_ro")
    assert c.post(f"{P10}/query", json={"cond": {"plant_seq": plant}, "key": {"ncr_seq": seq}}).status_code == 200
    r = c.post(f"{P10}/actions/decide", json={"key": {"ncr_seq": seq}, "params": {"disp_kind": "폐기"}})
    assert r.status_code == 403
    u2 = make_user("tnc_rw", ["INSPECTOR"])  # 검사원은 열람 상한이 낮다(qi 05-17 시험과 같은 그룹)
    grant_plants(db, u2.worker_seq, rw=[plant])
    with db() as s:
        s.get(NcNcr, seq).sec_grade = code("1511", "통제기술", session=s)
    c2 = login_as("tnc_rw")
    assert c2.post(f"{P10}/actions/scrap", json={"key": {"ncr_seq": seq}, "params": {"scrap_note": "x"}}).status_code == 403  # 등급
    assert c2.get(PDF.format(seq)).status_code == 403
    with db() as s:
        s.get(NcNcr, seq).sec_grade = code("1511", "사내", session=s)
    r = c2.post(f"{P10}/actions/scrap", json={"key": {"ncr_seq": seq}, "params": {"scrap_note": "x"}})
    assert r.status_code == 409 and r.json()["code"] == "bad_state"  # 등급을 낮추면 상태 검사까지 간다
    u3 = make_user("tnc_qa", ["QAMGR"])
    grant_plants(db, u3.worker_seq, rw=[plant])
    c3 = login_as("tnc_qa")
    r = c3.post(f"{P10}/actions/decide", json={"key": {"ncr_seq": seq}, "params": {"disp_kind": "폐기"}})
    assert r.status_code == 422 and r.json()["code"] == "missing_field"  # 폐기는 대상 LotNo 필수(7.12절)
    r = c3.post(f"{P10}/actions/decide", json={"key": {"ncr_seq": seq}, "params": {"disp_kind": "폐기", "lot_no": "LOT-S2-1"}})
    assert r.status_code == 200, r.text


def test_pop_p05_07(d0118, db, pop_worker, pop_login):  # 5.7·9.3: 창 값(맥락), 작업자는 초안만·발행 403, 검사원 발행, 내 작업반 목록
    with db() as s:
        x = scene(s, "S3", fail=(), confirm=False)
        wo = x.sc.wos["P50"].wo_seq
        j = x.joints[0]
        ctx = {"channel": "POP", "wo_seq": wo, "targets": [{"target_kind": "이음", "joint_seq": j.joint_seq, "target_no": j.joint_no, "defect_rev": 0,
                                                           "qty": 1, "stamps": []}], "found_insp_seq": None, "src": "MANUAL", "worker_seq": 999}
    pop_worker("TNCPW1", groups=("WORKER",), name="작업N")
    c = pop_login("TNCPW1")
    f = c.post("/api/v1/pop/nc/ncrs/form", json={"ctx": ctx})
    assert f.status_code == 200, f.text
    fj = f.json()
    assert fj["buttons"]["draft"]["enabled"] and not fj["buttons"]["issue"]["enabled"] and fj["defect_wo"]["wo_seq"] == wo
    body = {"ctx": ctx, "act": "발행", "defect_type_cd": "DT01", "content": "기공", "found_via": "공정중"}
    r = c.post("/api/v1/pop/nc/ncrs", json=body)
    assert r.status_code == 403 and r.json()["code"] == "no_permission"
    r = c.post("/api/v1/pop/nc/ncrs", json={**body, "act": "초안"})
    assert r.status_code == 200 and r.json()["ncr_no"] is None, r.text
    seq = r.json()["ncr_seq"]
    with db() as s:
        n = s.get(NcNcr, seq)
        assert n.drafted_by != 999 and code_name(n.detail_step) == "초안"  # 본문의 worker_seq는 믿지 않는다
    lst = c.get("/api/v1/pop/nc/ncrs").json()["rows"]
    assert [z["ncr_seq"] for z in lst] == [seq]
    assert c.get(f"/api/v1/pop/nc/ncrs/{seq}").json()["targets"][0]["target_no"] == j.joint_no
    pop_worker("TNCPI1", groups=("INSPECTOR",), name="검사N")
    ci = pop_login("TNCPI1")
    r = ci.post("/api/v1/pop/nc/ncrs", json={**body, "ctx": {**ctx, "targets": [{"target_kind": "이음", "joint_seq": x.joints[1].joint_seq}]}})
    assert r.status_code == 200 and r.json()["ncr_no"], r.text
