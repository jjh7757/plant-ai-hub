"""06-05 추적결과출력 PDF (MES 06 5.5절, 7.16절, 8.3절): 화면 권한(읽기·출력), 공장 데이터 권한, 등급(결과에 든 호기 등급 중 가장 높은 것), 사용 기록, 추적조사 첨부."""

from __future__ import annotations

import pymupdf
import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.sy.models import SyAttachFile, SyAttachGroup
from mes.modules.tr import survey_services as sv

from ..md.helpers import grant_plants
from .helpers import NOW, add_ncr, build_index, scene, worker_seq

P = "/api/v1/mes/tr"


def text_of(resp) -> str:
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf" and resp.content.startswith(b"%PDF")
    doc = pymupdf.open(stream=resp.content, filetype="pdf")
    try:
        return "\n".join(p.get_text() for p in doc)
    finally:
        doc.close()


@pytest.fixture()
def world(db):
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc, "T-NCR-TR-1", status="처리중")
        build_index(s)
        return sc


def prm(sc, **kw):
    d = {"plant_seq": sc.plant, "src": "정추적", "start_kind": "용해번호", "start_value": sc.heat}
    d.update(kw)
    return d


def test_forward_pdf(admin, world):  # 06 5.5 출력 내용: 머리(조회조건, 색인 기준 시각, 출력한 사람·일시, 등급), 결과 요약, 영향 목록, 호기별 요약
    sc = world
    t = text_of(admin.get(f"{P}/print", params=prm(sc)))
    for want in ("정추적 결과", f"용해번호 {sc.heat}", "색인 기준 시각: 2027-01-19 10:00", "결과 요약", "영향 목록", "호기별 요약", "남은 자재", sc.joints[0].joint_no, sc.unit_no,
                 "출력자", "2027-01-19 10:00", "등급 사내"):
        assert want in t, want


def test_backward_and_graph_pdf(admin, world):  # 06 5.5: 역추적 탭들, 계보도(마디·간선 목록)
    sc = world
    t = text_of(admin.get(f"{P}/print", params={"plant_seq": sc.plant, "src": "역추적", "target_kind": "이음", "target_key": sc.joints[0].joint_no}))
    for want in ("역추적 결과", "자재", "용접", "검사·부적합", "T-NCR-TR-1", sc.insp.insp_no, sc.welder.stamp_no, "하위 품목"):
        assert want in t, want
    t = text_of(admin.get(f"{P}/print", params={"plant_seq": sc.plant, "src": "계보도", "center_kind": "식별표", "center_key": sc.tag.tag_no, "depth": 2}))
    assert "계보도(마디·간선 목록)" in t and sc.tag.tag_no in t and "간선" in t


def test_pdf_paginates_many_rows(admin, db):  # 행이 쪽을 넘으면 이어 그린다(머리글을 다시 그린다)
    with db() as s:
        sc = scene(s, "A", n_joints=70)
        build_index(s)
    r = admin.get(f"{P}/print", params=prm(sc))
    t = text_of(r)
    doc = pymupdf.open(stream=r.content, filetype="pdf")
    assert doc.page_count >= 3 and "(이어서)" in t and f"T-TRA-CW-070" in t
    doc.close()


def test_print_errors(admin, world):  # 입력 오류는 422(공장 없음·출력 종류·시작 값)
    sc = world
    assert admin.get(f"{P}/print", params={"src": "정추적"}).status_code == 422
    assert admin.get(f"{P}/print", params=prm(sc, src="없는종류")).status_code == 422
    assert admin.get(f"{P}/print", params=prm(sc, start_kind="계측기")).status_code == 422
    assert admin.get(f"{P}/print", params={"plant_seq": sc.plant, "src": "정추적", "start_kind": "용해번호"}).status_code == 422


def test_grade_gate(admin, db, world):  # 06 5.5 규칙 ①·7.16: 결과에 든 호기 등급 중 가장 높은 것 — 대외비 이상은 인쇄할 수 없고(보기 전용), 열람 상한을 넘으면 거부
    sc = world
    with db() as s:
        sc.plan = s.merge(sc.plan)
        sc.plan.sec_grade = code("1511", "대외비", session=s)
    r = admin.get(f"{P}/print", params=prm(sc))
    assert r.status_code == 403 and "인쇄" in r.json()["message"]
    q = admin.post(f"{P}/06-05/query", json={"cond": {"plant_seq": sc.plant, "src": "정추적", "start_kind": "용해번호", "start_value": sc.heat}}).json()
    assert q["head"]["print_state"].startswith("이 등급은 인쇄할 수 없습니다") and q["head"]["grade_nm"] == "대외비"
    with db() as s:
        s.merge(sc.plan).sec_grade = code("1511", "사내", session=s)
    assert admin.get(f"{P}/print", params=prm(sc)).status_code == 200


def test_ceiling_denies_print(db, make_user, login_as, world):  # 열람 상한(데이터 권한 등급)을 넘는 결과는 거부
    from mes.modules.sy.seed.s120_groups import add_data_auth as seed_add

    sc = world
    qa = make_user("tr_qp1", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, r=[sc.plant])
    with db() as s:
        seed_add(s, "등급", worker_seq=qa.worker_seq, max_grade="사내")
        sc.plan = s.merge(sc.plan)
        sc.plan.sec_grade = code("1511", "대외비", session=s)
    c = login_as("tr_qp1")
    r = c.get(f"{P}/print", params=prm(sc))
    assert r.status_code == 403 and "등급" in r.json()["message"]


def test_print_needs_screen_print_and_plant(db, make_user, login_as, make_plant, world):  # 06 8.1·8.3: 06-05의 읽기·출력 권한, 조회조건 공장이 읽기 공장
    sc = world
    qa = make_user("tr_qp2", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, r=[sc.plant])
    vw = make_user("tr_qp3", ["VIEWER"], plant="P1")  # VIEWER r: 읽기만, 출력 없음
    grant_plants(db, vw.worker_seq, r=[sc.plant])
    assert login_as("tr_qp2").get(f"{P}/print", params=prm(sc)).status_code == 200
    r = login_as("tr_qp3").get(f"{P}/print", params=prm(sc))
    assert r.status_code == 403 and "출력" in r.json()["message"]
    tp1 = make_plant("TP1")
    other = make_user("tr_qp4", ["QAMGR"], plant="TP1")
    grant_plants(db, other.worker_seq, r=[tp1])
    assert login_as("tr_qp4").get(f"{P}/print", params=prm(sc)).status_code == 403  # 읽기 공장이 아니다
    assert login_as("tr_qp4").get(f"{P}/print", params=prm(sc, plant_seq=tp1)).status_code == 200  # 자기 공장은 빈 결과


def test_unauthenticated(client, world):
    assert client.get(f"{P}/print", params=prm(world)).status_code == 401
    assert client.get(f"{P}/cases/1/print").status_code == 401


def test_case_pdf_and_attach(admin, db, world):  # 06 5.5 규칙 ②: 06-04의 출력은 그 조사의 첨부(출처 시스템생성)로 남긴다. 06-01·02의 출력은 남기지 않는다
    sc = world
    with db() as s:
        c = sv.case_create({"plant_seq": sc.plant, "trigger": "자재결함통보", "recv_date": "2027-01-12", "notice_text": "용해번호 재시험 통보", "start_kind": "용해번호",
                            "start_key": sc.heat, "owner_worker_seq": worker_seq(s)}, session=s)
        sv.save_scope(c.case_seq, session=s)
        sv.set_actions(c.case_seq, list(range(1, 8)), "영향없음", "근거", None, worker_seq=1, session=s)
        sv.close(c.case_seq, "영향 없음", user_seq=1, session=s)
        seq = c.case_seq
    t = text_of(admin.get(f"{P}/cases/{seq}/print"))
    for want in ("추적조사 TC-2027-0001", "자재결함통보", "통보 내용: 용해번호 재시험 통보", "결론: 영향 없음", "영향 행과 조치", "영향없음", sc.joints[0].joint_no):
        assert want in t, want
    with db() as s:
        c = s.get(type(c), seq)
        g = s.get(SyAttachGroup, c.result_attach_group_seq)
        assert g.src_table == "tr_case" and g.src_seq == seq
        files = list(s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == g.attach_group_seq)))
        assert len(files) == 1 and files[0].file_name == "추적조사-TC-2027-0001.pdf"
        grp = c.result_attach_group_seq
    admin.get(f"{P}/cases/{seq}/print")
    with db() as s:
        assert s.get(type(c), seq).result_attach_group_seq == grp  # 같은 묶음에 더한다
    assert admin.get(f"{P}/cases/999999/print").status_code == 404
    with db() as s:  # 정추적 출력은 첨부를 남기지 않는다
        n0 = len(list(s.scalars(select(SyAttachGroup).where(SyAttachGroup.src_table == "tr_case"))))
    admin.get(f"{P}/print", params=prm(sc))
    with db() as s:
        assert len(list(s.scalars(select(SyAttachGroup).where(SyAttachGroup.src_table == "tr_case")))) == n0


def test_print_is_logged(admin, db, world):  # 06 5.5 규칙 ②: 01 프로그램 사용 기록에 `출력` 한 줄
    from mes.modules.sy.models import SyProgUseLog

    sc = world
    with db() as s:
        n0 = len(list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.action == code("1529", "출력", session=s)))))
    admin.get(f"{P}/print", params=prm(sc))
    with db() as s:
        rows = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.action == code("1529", "출력", session=s))))
        assert len(rows) == n0 + 1
