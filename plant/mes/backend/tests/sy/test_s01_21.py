"""01-21 문서열람기록조회 화면 (MES 01 5.21절, 7.15절): 조회조건, 시트 열, 권한, 엑셀(AUDIT만), 사용 기록."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock

from mes import core
from mes.modules.md import doc_services as ds
from mes.modules.sy import attach_services as att
from mes.modules.sy.models import SyPopTerminal, SyProgUseLog

from tests.md.docs_util import make_std_doc, pdf, put_file

BASE = "/api/v1/mes/sy/01-21"


@pytest.fixture()
def world(db, make_user, make_plant):
    """열람 기록 네 줄: 내부 직원 POP 보기(작업표준서), 외부직원 POP 거부(도면), 내부 직원 관리화면 내려받기(일반 첨부), 발췌본보기."""
    plant = make_plant("TP1")
    insider = make_user("s21_in", emp_no="TS21001")
    ext = make_user("s21_ext", ext=True, emp_no="XS21001", groups=["WORKER"])
    foreman = make_user("s21_fm", emp_no="TS21002")
    with db() as s:
        from mes.modules.md.models import MdWorker

        s.get(MdWorker, insider.worker_seq).worker_name = "박서준"
    for n, groups in (("s21_audit", ["AUDIT"]), ("s21_sys", ["SYSADMIN"]), ("s21_qa", ["QAMGR"]), ("s21_prod", ["PRODCTL"])):
        make_user(n, groups=groups)
    with db() as s:
        t = SyPopTerminal(term_no="POP-TS-021", term_name="시험 단말", plant_seq=plant, crew_seq=1,
                          status=core.code("1505", "사용"))
        s.add(t)
        s.flush()
        doc, rev = make_std_doc(s, "작업표준서", grade="대외비", proc_cd="TS21")
        gen, _ = put_file(s, "plain.txt", b"x", "사내")
        with clock.freeze(datetime(2027, 1, 11, 10, 40)):
            att.write_view_log(s, who=insider.worker_seq, channel="POP", group_seq=rev.attach_group_seq, serl=1,
                               sec_grade=rev.sec_grade, result="보기", doc_kind="작업표준서", doc_table="md_std_doc_rev",
                               doc_rev_seq=rev.doc_rev_seq, term_seq=t.term_seq, watermark="워터마크 A", ctx_ref="작업지시 202612160004",
                               pages_viewed="1,2")
        with clock.freeze(datetime(2027, 1, 15, 9, 15)):
            att.write_view_log(s, who=ext.worker_seq, channel="POP", group_seq=rev.attach_group_seq, serl=1,
                               sec_grade=rev.sec_grade, result="거부", doc_kind="작업표준서", doc_table="md_std_doc_rev",
                               doc_rev_seq=rev.doc_rev_seq, term_seq=t.term_seq, deny_reason="열람 등급 초과")
        with clock.freeze(datetime(2027, 1, 15, 9, 16)):
            att.write_view_log(s, who=ext.worker_seq, channel="POP", group_seq=rev.attach_group_seq, serl=1,
                               sec_grade=core.code("1511", "사내"), result="발췌본보기", doc_kind="작업표준서",
                               doc_table="md_std_doc_rev", doc_rev_seq=rev.doc_rev_seq, term_seq=t.term_seq,
                               foreman_worker_seq=foreman.worker_seq, watermark="… 확인 TS21002")
        with clock.freeze(datetime(2027, 2, 3, 14, 0)):
            att.write_view_log(s, who=insider.worker_seq, channel="관리화면", group_seq=gen, serl=1,
                               sec_grade=core.code("1511", "사내"), result="내려받기", doc_table="td_test")
        return {"doc_no": doc.doc_no, "rev": rev.doc_rev_seq, "in": insider.worker_seq, "ext": ext.worker_seq}


def _q(c, **cond):
    cond = {"viewed_from": "2027-01-01", "viewed_to": "2027-02-28", **cond}
    r = c.post(f"{BASE}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["logs"]["rows"]


def test_screen_permission(login_as, world):  # 01 8.1·5.21 SYSADMIN·AUDIT·QAMGR가 본다. 생산관리·그룹 없음은 403
    for u in ("s21_audit", "s21_sys", "s21_qa"):
        assert login_as(u).get(f"{BASE}/def").status_code == 200
    assert login_as("s21_prod").get(f"{BASE}/def").status_code == 403
    assert login_as("s21_prod").post(f"{BASE}/query", json={"cond": {"viewed_from": "2027-01-01", "viewed_to": "2027-01-31"}}).status_code == 403


def test_period_required_and_default_columns(login_as, world):  # 01 5.21 열람일자(기간)는 필수, 시트 열
    c = login_as("s21_audit")
    assert c.post(f"{BASE}/query", json={"cond": {}}).status_code == 422
    d = c.get(f"{BASE}/def").json()["def"]
    labels = [x["label"] for x in d["sheets"][0]["columns"] if not x.get("hidden")]
    assert labels == ["열람일시", "경로", "단말", "사번", "작업자", "내/외부", "소속업체", "문서종류", "문서번호", "Rev", "등급", "결과",
                      "거부 사유", "본 쪽", "워터마크 문구", "맥락", "확인한 반장", "접속 IP"]
    rows = _q(c)
    assert [r["viewed_at"] for r in rows] == ["2027-02-03T14:00:00", "2027-01-15T09:16:00", "2027-01-15T09:15:00",
                                              "2027-01-11T10:40:00"]  # 최근 것이 위
    first = rows[-1]
    assert first["channel_nm"] == "POP" and first["term_no"] == "POP-TS-021" and first["worker_no"] == "TS21001"
    assert first["worker_nm"] == "박서준" and first["doc_no"] == world["doc_no"] and first["rev_no"] == "0"
    assert first["result_nm"] == "보기" and first["sec_grade_nm"] == "대외비" and first["pages_viewed"] == "1,2"
    assert first["ctx_ref"] == "작업지시 202612160004" and first["watermark_text"] == "워터마크 A" and first["doc_kind_nm"] == "작업표준서"
    ext = rows[2]
    assert ext["emp_kind_nm"] == "외부사원" and ext["deny_reason"] == "열람 등급 초과" and ext["worker_no"] == "XS21001"
    assert rows[1]["foreman_no"] == "TS21002" and rows[0]["doc_no"] is None  # 일반 첨부는 문서번호가 없다


def test_filters(login_as, world):  # 01 5.21 조회조건: 기간, 문서종류, 문서번호, 작업자, 경로, 단말, 결과, 거부만, 등급
    c = login_as("s21_qa")
    assert len(_q(c, viewed_from="2027-01-12", viewed_to="2027-01-15")) == 2  # 기간(양 끝 날 포함)
    assert len(_q(c, viewed_from="2027-02-03", viewed_to="2027-02-03")) == 1
    assert len(_q(c, doc_kind=core.code("1509", "작업표준서"))) == 3
    assert len(_q(c, doc_no=world["doc_no"][:-2])) == 3 and _q(c, doc_no="없는번호") == []
    assert len(_q(c, worker_seq=world["ext"])) == 2 and len(_q(c, worker_seq=world["in"])) == 2
    assert len(_q(c, channel=core.code("1514", "관리화면"))) == 1 and len(_q(c, channel=core.code("1514", "POP"))) == 3
    assert len(_q(c, term_no="TS-021")) == 3 and _q(c, term_no="POP-NONE") == []
    assert len(_q(c, result=core.code("1513", "내려받기"))) == 1
    assert [r["result_nm"] for r in _q(c, denied_only=True)] == ["거부"]
    assert len(_q(c, sec_grade=core.code("1511", "사내"))) == 2


def test_excel_only_audit(login_as, world):  # 01 5.21 엑셀은 AUDIT만
    q = "?viewed_from=2027-01-01&viewed_to=2027-02-28"
    ok = login_as("s21_audit").get(f"{BASE}/excel{q}")
    assert ok.status_code == 200 and ok.content[:2] == b"PK"
    for u in ("s21_qa", "s21_sys"):
        assert login_as(u).get(f"{BASE}/excel{q}").status_code == 403


def test_query_is_recorded_in_program_use_log(login_as, world, db):  # 01 5.21 이 화면의 조회도 프로그램 사용 기록에 남는다
    _q(login_as("s21_audit"))
    with db() as s:
        use = s.scalars(select(SyProgUseLog).where(SyProgUseLog.action == core.code("1529", "조회"))).all()
        assert use and use[-1].row_count == 4


def test_limit_notice_when_truncated(login_as, world, monkeypatch):  # 01 5.21: 한도에서 잘리면 머리에 안내한다(조용히 잘리지 않는다)
    from mes.modules.sy.screens import s01_21

    c = login_as("s21_audit")
    cond = {"viewed_from": "2027-01-01", "viewed_to": "2027-02-28"}
    r = c.post(f"{BASE}/query", json={"cond": cond}).json()
    assert (r["head"] or {}).get("limit_notice") == "" and len(r["sheets"]["logs"]["rows"]) == 4
    monkeypatch.setattr(s01_21, "LIMIT", 3)
    r = c.post(f"{BASE}/query", json={"cond": cond}).json()
    assert len(r["sheets"]["logs"]["rows"]) == 3 and "3건을 넘어 앞의 3건만" in r["head"]["limit_notice"]
    monkeypatch.setattr(s01_21, "LIMIT", 4)  # 딱 한도만큼이면 잘린 것이 아니다
    r = c.post(f"{BASE}/query", json={"cond": cond}).json()
    assert len(r["sheets"]["logs"]["rows"]) == 4 and r["head"]["limit_notice"] == ""
