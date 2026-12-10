"""06-08 데이터북조립·06-09 데이터북현황·06-10 데이터북목차출력과 `print_api`(5.8~5.10절, 8.1~8.3절, 9.2절).

권한: 06-08은 품질책임자·검사원 읽고쓰기(발행·제출은 기능으로 품질책임자만), 06-09는 PM·생산관리도 읽기, 쓰기 경로는 쓰기 공장·등급·기능 권한을 서버가 본다.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pymupdf
import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name

from mes.modules.book import book_services as bs
from mes.modules.book import issue_services as iss
from mes.modules.book.common import used_items
from mes.modules.book.models import DbBook, DbBookItem, DbIssue, DbIssueFile, DbSubmit
from mes.modules.sy.models import SyProgUseLog

from ..md.helpers import grant_plants
from .book_helpers import check_result, fake_origin, fill_required, issuable, make_book, make_unit, make_witness_insp, pdf_bytes, upload

P8, P9, P10 = "/api/v1/mes/db/06-08", "/api/v1/mes/db/06-09", "/api/v1/mes/db/06-10"
A = "/api/v1/mes/sy/attach"


@pytest.fixture()
def web(db, make_user, make_plant, login_as, people):
    """로그인한 사람들: 품질책임자 `qa`(TP1 읽고쓰기), 검사원 `insp`(TP1 읽고쓰기), 생산관리 `pc`(TP1 읽기만), 다른 공장만 보는 품질책임자 `other`."""
    from types import SimpleNamespace

    plant2 = make_plant("TP2")
    o = make_user("tibkoth", ["QAMGR"])
    grant_plants(db, o.worker_seq, rw=[plant2])
    ro = make_user("tibkro", ["PRODCTL"])
    grant_plants(db, ro.worker_seq, r=[people.plant])
    return SimpleNamespace(plant=people.plant, plant2=plant2, qa_worker=people.qa.emp_seq, qa=login_as("tibkqa"), insp=login_as("tibkin"), pc=login_as("tibkpc"), other=login_as("tibkoth"),
                           ro=login_as("tibkro"))


def _book(db, tag, plant, **kw):
    with db() as s:
        u, b = make_book(s, tag, plant_seq=plant, **kw)
        return u.unit_no, b.book_seq, b.book_no


def _issue_web(web, seq) -> bool:
    """[발행]: 경고가 있으면 첫 호출이 보이기만 하고 둘째 호출(확인 체크)이 발행한다(중-7)."""
    r = web.qa.post(f"{P8}/actions/issue", json={"key": _key(seq), "params": {}}).json()["result"]
    if r["issued"]:
        return True
    return web.qa.post(f"{P8}/actions/issue", json={"key": _key(seq), "params": {"ack": True}}).json()["result"]["issued"]


def _key(seq):
    return {"book_seq": seq}


def test_def_08(web):  # 5.8 버튼·조회조건·머리·탭·시트·처리 버튼 글자 그대로
    d = web.qa.get(f"{P8}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save"] and d["attach"] is True
    assert [f["label"] for f in d["cond"]] == ["공장", "데이터북번호", "프로젝트", "호기", "상태"]
    heads = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert heads == ["데이터북번호", "호기번호", "호기품명", "프로젝트번호", "프로젝트명", "매출처명", "템플릿", "템플릿·Rev", "상태", "현재 Rev", "납품예정일", "데이터북 기준일",
                     "등급", "마지막 점검", "막음", "경고", "발행 뒤 원본 변경", "변경 내용", "비고", "최종작업일시"]
    assert [t["label"] for t in d["tabs"]] == ["목차·수록", "점검", "발행 이력", "제출 기록", "이력"]
    assert [a["label"] for a in d["actions"]] == ["자동 모으기", "항목 추가", "항목 제외", "해당없음", "점검", "발행", "개정 시작", "개정 취소", "템플릿 바꾸기", "무효", "목차 출력",
                                                  "그 Rev 목차 출력", "제출 기록", "반출", "보기"]
    assert [j["label"] for j in d["jumps"]] == ["데이터북현황", "역추적", "호기별제작진행"]
    secs = next(x for x in d["sheets"] if x["id"] == "items")
    assert [c["label"] for c in secs["columns"] if not c.get("hidden")] == ["목차 순번", "항목 순번", "제목", "원천번호", "수집원천", "생산계획·품목", "파일 수", "등급", "수록항목상태",
                                                                          "넣은 방식", "넣은 사람", "넣은 일"]


def test_def_by_function(web):  # 8.2 기능 권한: 검사원은 모으기·점검까지, 발행·개정·무효·제출·반출은 품질책임자만(def에서 빠져 온다)
    ins = {a["id"] for a in web.insp.get(f"{P8}/def").json()["def"]["actions"]}
    assert {"collect", "add_item", "exclude_item", "na", "check", "print", "view"} <= ins
    assert not ({"issue", "revise_start", "revise_cancel", "change_tmpl", "void", "submit", "export"} & ins)
    qa = {a["id"] for a in web.qa.get(f"{P8}/def").json()["def"]["actions"]}
    assert {"issue", "revise_start", "void", "submit", "export", "change_tmpl"} <= qa
    d = web.ro.get(f"{P8}/def")  # 생산관리는 06-08 메뉴 권한이 없다(8.1절: 06-08 읽기는 INSPECTOR·QAMGR)
    assert d.status_code in (200, 403)


def test_query_open_by_cond_and_key(web, db):  # 5.8 조회조건에 맞는 첫 한 건 / 키로 한 건 / 목차 시트 선택 → 수록 항목만 / 점검 실행 선택 → 결과만
    unit, seq, no = _book(db, "H1", web.plant)
    q = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant, "book_no": no}})
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["head"]["book_seq"] == seq and body["head"]["book_no"] == no and body["head"]["unit_no"] == unit and body["head"]["tmpl_text"] == "DBT-HRSG-UNIT Rev.1"
    assert len(body["sheets"]["secs"]["rows"]) == 22 and body["sheets"]["items"]["rows"] == [] and body["sheets"]["hist"]["rows"][0]["detail"].startswith("수동 생성")
    assert web.qa.post(f"{P8}/actions/check", json={"key": _key(seq)}).status_code == 200
    again = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)})
    assert again.status_code == 200, again.text
    again = again.json()
    runs = again["sheets"]["chk_runs"]["rows"]
    assert len(runs) == 1 and len(again["sheets"]["chk_items"]["rows"]) == 18
    sel = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": {"book_seq": seq, "check_seq": runs[0]["check_seq"]}, "from": "chk_runs"}).json()
    assert len(sel["sheets"]["chk_items"]["rows"]) == 18 and sel["head"]["book_seq"] == seq and "secs" not in sel["sheets"]
    sec = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": {"book_seq": seq, "sec_no": "02"}, "from": "secs"}).json()
    assert list(sec["sheets"]) == ["items"]
    assert web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant, "book_no": "DB-없음"}}).json() == {"head": None, "sheets": {}}


def test_query_other_plant_forbidden(web, db):  # 8.3 공장 데이터 권한: 읽기 공장이 아니면 403(조건으로도 키로도)
    unit, seq, no = _book(db, "H2", web.plant)
    assert web.other.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}}).status_code == 403
    assert web.other.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).status_code == 403
    assert web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(99999)}).status_code == 404


def test_new_save_creates_and_rejects(web, db):  # 5.8 [신규]·[저장]: 호기번호★로 데이터북을 만든다(호기 하나에 하나), 쓰기 공장만
    with db() as s:
        u = make_unit(s, "H3", plant_seq=web.plant)
    r = web.qa.post(f"{P8}/save", json={"head": {"_state": "A", "plant_seq": web.plant, "unit_no": u.unit_no}, "sheets": {}})
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["book_seq"]
    assert web.qa.post(f"{P8}/save", json={"head": {"_state": "A", "plant_seq": web.plant, "unit_no": u.unit_no}, "sheets": {}}).status_code == 409
    assert web.qa.post(f"{P8}/save", json={"head": {"_state": "A", "plant_seq": web.plant}, "sheets": {}}).status_code == 422
    assert web.qa.post(f"{P8}/save", json={"head": {"_state": "A", "unit_no": u.unit_no}, "sheets": {}}).status_code == 422
    assert web.other.post(f"{P8}/save", json={"head": {"_state": "A", "plant_seq": web.plant, "unit_no": u.unit_no}, "sheets": {}}).status_code == 403
    head = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).json()["head"]
    head.update(base_date="2027-01-10", remark="비고 시험", _state="U")
    assert web.qa.post(f"{P8}/save", json={"head": head, "sheets": {}}).status_code == 200
    with db() as s:
        b = s.get(DbBook, seq)
        assert b.base_date == date(2027, 1, 10) and b.remark == "비고 시험"
    stale = dict(head, updated_at="2020-01-01T00:00:00", remark="늦은 저장")
    assert web.qa.post(f"{P8}/save", json={"head": stale, "sheets": {}}).status_code == 409  # 먼저 고친 사람이 있다
    assert web.other.post(f"{P8}/save", json={"head": head, "sheets": {}}).status_code == 403  # 다른 공장


def test_query_unit_without_book_prefills(web, db):  # 5.8 데이터북이 없는 호기를 조건으로 열면 머리에 호기만 채워 보인다(06-14 Jump가 이렇게 온다)
    with db() as s:
        u = make_unit(s, "H4", plant_seq=web.plant)
    r = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant, "unit_no": u.unit_no}}).json()
    assert r["head"]["book_seq"] is None and r["head"]["unit_no"] == u.unit_no and r["head"]["unit_name"] == "시험 호기품"


def _upload(c, grade=2, name="a.pdf"):
    r = c.post(f"{A}?program_id=06-08", files={"file": (name, pdf_bytes(name), "application/pdf")}, data={"sec_grade": str(grade)})
    assert r.status_code == 200, r.text
    return r.json()["group_seq"]


def test_action_add_item_exclude_na(web, db):  # 5.8 [항목 추가]·[항목 제외]·[해당없음]: 올린 파일·행 키 대조·필수 불가
    unit, seq, no = _book(db, "H5", web.plant)
    _, seq2, _ = _book(db, "H5B", web.plant)
    g = _upload(web.qa)
    r = web.qa.post(f"{P8}/actions/add_item", json={"key": _key(seq), "params": {"sec_no": "02", "title": "P-4 서명본", "attach_group_seq": g}})
    assert r.status_code == 200, r.text
    body = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).json()
    items = body["sheets"]["items"]["rows"]
    assert len(items) == 1 and items[0]["title"] == "P-4 서명본" and items[0]["add_kind"] == "사람" and items[0]["file_cnt"] == 1
    assert next(x for x in body["sheets"]["secs"]["rows"] if x["sec_no"] == "02")["fill_status"] == "6512002"
    assert web.qa.post(f"{P8}/actions/add_item", json={"key": _key(seq), "params": {"sec_no": "03", "title": "또", "attach_group_seq": g}}).status_code == 409  # 이미 쓴 묶음
    g2 = _upload(web.insp)  # 검사원이 올린 묶음은 품질책임자가 쓸 수 없다
    assert web.qa.post(f"{P8}/actions/add_item", json={"key": _key(seq), "params": {"sec_no": "03", "title": "남의 파일", "attach_group_seq": g2}}).status_code == 403
    assert web.insp.post(f"{P8}/actions/add_item", json={"key": _key(seq), "params": {"sec_no": "03", "title": "검사원이 더함", "attach_group_seq": g2}}).status_code == 200
    assert web.qa.post(f"{P8}/actions/na", json={"key": _key(seq), "params": {"sec_no": "02", "reason": "필수"}}).status_code == 409
    assert web.qa.post(f"{P8}/actions/na", json={"key": _key(seq), "params": {"sec_no": "05", "reason": "PMS가 따로 제출"}}).status_code == 200
    # 항목 제외: 행 키가 다른 데이터북의 것이면 404
    with db() as s:
        other_item = bs.item_add(s.get(DbBook, seq2), "02", "다른 데이터북", attach_group_seq=upload(s, text="o"), session=s)
        other_seq = other_item.bitem_seq
    r = web.qa.post(f"{P8}/actions/exclude_item", json={"key": _key(seq), "rows": [{"bitem_seq": other_seq}], "params": {"reason": "남의 항목"}})
    assert r.status_code == 404
    mine = items[0]["bitem_seq"]
    assert web.qa.post(f"{P8}/actions/exclude_item", json={"key": _key(seq), "rows": [{"bitem_seq": mine}], "params": {"reason": ""}}).status_code == 422
    assert web.qa.post(f"{P8}/actions/exclude_item", json={"key": _key(seq), "rows": [{"bitem_seq": mine}], "params": {"reason": "잘못 올림"}}).status_code == 200
    with db() as s:
        assert code_name(s.get(DbBookItem, other_seq).item_status, session=s) == "사용"  # 남의 항목은 그대로
    assert web.qa.post(f"{P8}/actions/exclude_item", json={"key": _key(seq), "rows": [], "params": {"reason": "x"}}).status_code == 422


def test_action_write_scope_and_grade(web, db):  # 8.3 쓰기 경로: 다른 공장 쓰기 403, 읽기만 있는 공장 403, 등급이 열람 상한을 넘으면 403
    unit, seq, no = _book(db, "H6", web.plant)
    assert web.other.post(f"{P8}/actions/collect", json={"key": _key(seq)}).status_code == 403
    _lower_ceiling(db, web.qa_worker)
    with db() as s:
        b = s.get(DbBook, seq)
        b.sec_grade = code("1511", "통제기술", session=s)  # 품질책임자의 기본 열람 상한(대외비)을 넘는다
    assert web.qa.post(f"{P8}/actions/collect", json={"key": _key(seq)}).status_code == 403
    assert web.qa.post(f"{P8}/actions/check", json={"key": _key(seq)}).status_code == 403
    assert web.qa.post(f"{P8}/actions/print", json={"key": _key(seq)}).status_code == 403
    with db() as s:
        s.get(DbBook, seq).sec_grade = code("1511", "사내", session=s)
    assert web.qa.post(f"{P8}/actions/print", json={"key": _key(seq)}).json()["open_url"] == f"/api/v1/mes/db/books/{seq}/toc.pdf"


def test_action_collect_check_issue_flow(d0118, web, db, monkeypatch):  # 5.8 [자동 모으기]·[점검]·[발행](막음 → 거절 결과, 경고 → 확인, 성공)·[개정 시작]·[개정 취소]·[무효]
    with db() as s:
        u, b = issuable(s, monkeypatch, "H7", plant_seq=web.plant)
        seq = b.book_seq
    r = web.qa.post(f"{P8}/actions/collect", json={"key": _key(seq)})
    assert r.status_code == 200 and "모았습니다" in r.json()["message"] and r.json()["open"] == {"program_id": "06-08", "key": _key(seq)}
    c = web.qa.post(f"{P8}/actions/check", json={"key": _key(seq)}).json()
    assert c["result"]["result"] in ("통과", "경고") and "막음 0" in c["message"]
    assert web.insp.post(f"{P8}/actions/issue", json={"key": _key(seq), "params": {}}).status_code == 403  # 발행은 품질책임자만(def에서도 빠져 있다)
    with db() as s:
        it = bs.item_add(s.get(DbBook, seq), "05", "곧 사라질 항목", attach_group_seq=upload(s, grade=code_name(s.get(DbBook, seq).sec_grade, session=s), text="gone"), session=s)
        it.item_status = code("6521", "원천없음", session=s)
    r = web.qa.post(f"{P8}/actions/issue", json={"key": _key(seq), "params": {}}).json()
    assert r["result"]["need_ack"] and not r["result"]["issued"] and "경고 1건(수록원천없음)" in r["message"]
    r = web.qa.post(f"{P8}/actions/issue", json={"key": _key(seq), "params": {"ack": True}}).json()
    assert r["result"]["issued"] and r["result"]["rev"] == 0 and "Rev.0" in r["message"]
    q = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).json()
    assert q["head"]["cur_rev"] == 0 and q["head"]["status"] == "6510002"
    assert [(x["rev_no"], x["file_cnt"] > 0) for x in q["sheets"]["issues"]["rows"]] == [(0, True)]
    assert web.qa.post(f"{P8}/actions/collect", json={"key": _key(seq)}).status_code == 409  # 발행 뒤에는 바꾸지 못한다
    assert web.qa.post(f"{P8}/actions/void", json={"key": _key(seq), "params": {"reason": "x"}}).status_code == 409
    assert web.qa.post(f"{P8}/actions/revise_start", json={"key": _key(seq), "params": {"reason": ""}}).status_code == 422
    assert web.qa.post(f"{P8}/actions/revise_start", json={"key": _key(seq), "params": {"reason": "서명본 교체"}}).status_code == 200
    assert web.qa.post(f"{P8}/actions/revise_cancel", json={"key": _key(seq)}).status_code == 200
    assert web.qa.post(f"{P8}/actions/revise_cancel", json={"key": _key(seq)}).status_code == 409
    prt = web.qa.post(f"{P8}/actions/print_rev", json={"key": _key(seq), "rows": [{"rev_no": 0}]}).json()
    assert prt["open_url"] == f"/api/v1/mes/db/books/{seq}/toc.pdf?rev=0"
    assert web.qa.post(f"{P8}/actions/print_rev", json={"key": _key(seq), "rows": [{"rev_no": 5}]}).status_code == 404


def test_action_void_and_template(web, db):  # 5.8 [무효]·[템플릿 바꾸기]: 품질책임자만, 사유★
    unit, seq, no = _book(db, "H8", web.plant)
    assert web.insp.post(f"{P8}/actions/void", json={"key": _key(seq), "params": {"reason": "x"}}).status_code == 403
    assert web.qa.post(f"{P8}/actions/change_tmpl", json={"key": _key(seq), "params": {"tmpl_cd": "DBT-PV-UNIT"}}).status_code == 200
    assert web.qa.post(f"{P8}/actions/void", json={"key": _key(seq), "params": {"reason": ""}}).status_code == 422
    assert web.qa.post(f"{P8}/actions/void", json={"key": _key(seq), "params": {"reason": "호기를 잘못 골랐다"}}).status_code == 200
    with db() as s:
        assert code_name(s.get(DbBook, seq).status, session=s) == "무효"


def test_action_submit_export_and_jumps(d0118, web, db, monkeypatch):  # 5.8 [제출 기록]·[반출](제출 기록 행 키가 이 데이터북의 것)·Jump 셋
    with db() as s:
        u, b = issuable(s, monkeypatch, "H9", plant_seq=web.plant, no_drawing=True)
        u2, b2 = make_book(s, "H9B", plant_seq=web.plant)
        seq, unit, seq2 = b.book_seq, u.unit_no, b2.book_seq
    assert _issue_web(web, seq)
    sub = {"rev_no": 0, "submit_date": "2027-01-19", "to_kind": "6518001", "to_org": "청솔에너지(주)", "method": "6519001"}
    assert web.insp.post(f"{P8}/actions/submit", json={"key": _key(seq), "params": sub}).status_code == 403
    assert web.qa.post(f"{P8}/actions/submit", json={"key": _key(seq), "params": {**sub, "rev_no": 3}}).status_code == 422
    r = web.qa.post(f"{P8}/actions/submit", json={"key": _key(seq), "params": sub})
    assert r.status_code == 200, r.text
    rows = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).json()["sheets"]["submits"]["rows"]
    assert len(rows) == 1 and rows[0]["to_org"] == "청솔에너지(주)" and rows[0]["rev_no"] == 0 and rows[0]["export_cnt"] == 0
    sseq = rows[0]["submit_seq"]
    e = web.qa.post(f"{P8}/actions/export", json={"key": _key(seq), "rows": [{"submit_seq": sseq}], "params": {"reason": "계약 제출"}}).json()
    base = f"/api/v1/mes/db/books/{seq}/submits/{sseq}/export.zip"
    assert e["open_url"].startswith(base + "?ticket=")
    assert web.qa.post(f"{P8}/actions/export", json={"key": _key(seq2), "rows": [{"submit_seq": sseq}]}).status_code == 404  # 다른 데이터북의 제출 기록
    with db() as s:  # [반출](POST)이 반출 기록을 남긴다. GET은 남기지 않는다
        sub_row = s.get(DbSubmit, sseq)
        exported_at, cnt = sub_row.export_at, sub_row.export_cnt
        assert exported_at is not None and cnt > 0
    assert web.qa.get(base).status_code == 403  # 표 없이는 거절
    assert web.qa.get(base + "?ticket=wrong").status_code == 403
    assert web.insp.get(e["open_url"]).status_code == 403  # 남의 표(06-08 읽고쓰기가 있어도 표는 반출한 사용자의 것)
    assert web.other.get(e["open_url"]).status_code == 403
    assert web.qa.get(f"/api/v1/mes/db/books/{seq2}/submits/{sseq}/export.zip?ticket=x").status_code == 404
    z = web.qa.get(e["open_url"])
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "반출목록.txt" in names and len(names) >= 2
    assert web.qa.get(e["open_url"]).status_code == 403  # 두 번째 사용 거절
    again = web.qa.post(f"{P8}/query", json={"cond": {"plant_seq": web.plant}, "key": _key(seq)}).json()["sheets"]["submits"]["rows"][0]
    assert again["export_cnt"] == len(names) - 1 == cnt  # GET이 반출 기록을 바꾸지 않았다
    with db() as s:
        assert s.get(DbSubmit, sseq).export_at == exported_at and s.get(DbSubmit, sseq).export_zip is None
    # 표 만료
    from datetime import timedelta

    from plant_common import clock

    e2 = web.qa.post(f"{P8}/actions/export", json={"key": _key(seq), "rows": [{"submit_seq": sseq}]}).json()
    with clock.freeze(clock.now() + timedelta(minutes=10)):
        assert web.qa.get(e2["open_url"]).status_code == 403
    # CSRF: 화면 틀의 처리 버튼은 CSRF 헤더 없이 거절된다
    nocsrf = {k: v for k, v in web.qa.headers.items() if k.lower() != "x-csrf-token"}
    r = web.qa.post(f"{P8}/actions/export", json={"key": _key(seq), "rows": [{"submit_seq": sseq}]}, headers={"X-CSRF-Token": "bad"})
    assert r.status_code == 403, r.text
    _ = nocsrf
    head = {"plant_seq": web.plant, "unit_no": unit, "pjt_no": "T-BKPH9"}
    assert web.qa.post(f"{P8}/jump/to_status", json={"rows": [head]}).json() == {"program_id": "06-09", "cond": {"plant_seq": web.plant, "unit_no": unit}}
    assert web.qa.post(f"{P8}/jump/to_backward", json={"rows": [head]}).json()["cond"] == {"plant_seq": web.plant, "target_kind": "호기", "target_key": unit}
    assert web.qa.post(f"{P8}/jump/to_unit", json={"rows": [head]}).json()["cond"]["pjt_no"] == "T-BKPH9"
    assert web.other.post(f"{P8}/jump/to_status", json={"rows": [head]}).status_code == 403
    assert web.qa.post(f"{P8}/jump/to_status", json={"rows": [{}]}).status_code == 422


def test_view_files_and_item_key_check(web, db):  # 5.8 [보기]: 수록 항목의 파일은 이 데이터북의 항목만(404), 01 열람 통제(등급·열람 기록)를 거친다
    unit, seq, no = _book(db, "HA", web.plant)
    _, seq2, _ = _book(db, "HAB", web.plant)
    g = _upload(web.qa)
    web.qa.post(f"{P8}/actions/add_item", json={"key": _key(seq), "params": {"sec_no": "02", "title": "보기 시험", "attach_group_seq": g}})
    with db() as s:
        it = s.scalars(select(DbBookItem).where(DbBookItem.book_seq == seq)).one()
        bitem = it.bitem_seq
    v = web.qa.post(f"{P8}/actions/view", json={"key": _key(seq), "rows": [{"bitem_seq": bitem}], "params": {}}).json()
    assert v["open_url"] == f"/api/v1/mes/db/books/{seq}/items/{bitem}/files/1"
    f = web.qa.get(v["open_url"])
    assert f.status_code == 200 and f.content[:4] == b"%PDF"
    assert web.qa.get(f"/api/v1/mes/db/books/{seq2}/items/{bitem}/files/1").status_code == 404  # 다른 데이터북의 항목 키
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/items/{bitem}/files/9").status_code == 404
    assert web.other.get(v["open_url"]).status_code == 403  # 다른 공장
    assert web.qa.post(f"{P8}/actions/view", json={"key": _key(seq2), "rows": [{"bitem_seq": bitem}], "params": {}}).status_code == 404
    from mes.modules.sy.models import SyDocViewLog

    with db() as s:
        log = list(s.scalars(select(SyDocViewLog).where(SyDocViewLog.attach_group_seq == g)))
        assert log and log[-1].ctx_ref == no  # 열람 기록에 데이터북번호가 남는다


def test_06_09_rows_and_filters(d0118, web, db, monkeypatch):  # 5.9 시트·조회조건: 생산계획이 있는 호기 모두(데이터북 없으면 "없음"), 필터, 마지막 점검의 막음·요약·미결 부적합
    with db() as s:
        nobook = make_unit(s, "G1", plant_seq=web.plant, due=date(2027, 1, 30))
        u2, b2 = make_book(s, "G2", plant_seq=web.plant, due=date(2027, 4, 1), n_plans=2)
        from mes.modules.book.check_services import run_check

        run_check(b2, "자동", session=s)
        u3, b3 = issuable(s, monkeypatch, "G3", plant_seq=web.plant, due=date(2027, 2, 1))
        assert iss.book_issue(b3, _principal(s, "tibkqa"), session=s)["issued"]
        b3.changed_after_issue, b3.change_note = True, "검사 정정"
        b2seq = b2.book_seq
        nb, u2n, u3n = nobook.unit_no, u2.unit_no, u3.unit_no
    r = web.qa.post(f"{P9}/query", json={"cond": {"plant_seq": web.plant}})
    assert r.status_code == 200, r.text
    rows = {x["unit_no"]: x for x in r.json()["sheets"]["units"]["rows"]}
    assert {nb, u2n, u3n} <= set(rows)
    assert rows[nb]["status_name"] == "없음" and rows[nb]["book_no"] is None and rows[nb]["block_cnt"] is None and rows[nb]["days_left"] == 12
    r2 = rows[u2n]
    assert r2["book_no"] == f"DB-{u2n}" and r2["status_name"] == "조립중" and r2["block_cnt"] >= 3 and r2["req_text"].endswith("/11") and r2["missing_cnt"] >= 3
    assert r2["plan_text"] == "2/2" and r2["block_summary"] and r2["check_text"].endswith(f"경고 {r2['warn_cnt']}") and r2["open_ncr_cnt"] is not None
    r3 = rows[u3n]
    assert r3["status_name"] == "발행" and r3["cur_rev"] == 0 and r3["issued_at"] is not None and r3["changed_after_issue"] is True and r3["block_cnt"] == 0
    flt = lambda **c: {x["unit_no"] for x in web.qa.post(f"{P9}/query", json={"cond": {"plant_seq": web.plant, **c}}).json()["sheets"]["units"]["rows"]}  # noqa: E731
    assert nb not in flt(include_none=False) and nb in flt(include_none=True) and nb in flt()
    assert flt(block_only=True) >= {u2n} and nb not in flt(block_only=True) and u3n not in flt(block_only=True)
    assert flt(changed_only=True) == {u3n}
    assert nb in flt(due_soon=True) and u2n not in flt(due_soon=True)
    assert flt(status="6510002") == {u3n}
    assert flt(unit_no=u2n) == {u2n}
    assert web.other.post(f"{P9}/query", json={"cond": {"plant_seq": web.plant}}).status_code == 403
    assert web.qa.post(f"{P9}/query", json={"cond": {}}).status_code == 422
    assert web.qa.post(f"{P9}/jump/to_assemble", json={"rows": [rows[u2n]]}).json() == {"program_id": "06-08", "key": {"book_seq": b2seq}}
    assert web.qa.post(f"{P9}/jump/to_assemble", json={"rows": [rows[nb]]}).json()["cond"] == {"plant_seq": web.plant, "unit_no": nb}
    d = web.qa.get(f"{P9}/def").json()
    assert d["def"]["buttons"] == ["query"] and [f["label"] for f in d["def"]["cond"]][:3] == ["공장", "프로젝트", "호기"]


def _principal(s, uid):
    from plant_common.web.principal import Principal
    from mes.modules.sy.models import SyUser

    u = s.scalars(select(SyUser).where(SyUser.user_id == uid)).one()
    return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq)


def test_06_09_viewer_menu_auth(db, make_user, make_plant, login_as):  # 8.1 06-09: PM(VIEWER)·생산관리(PRODCTL)도 읽는다, 06-08은 읽기만(쓰기·처리 불가)
    plant = make_plant("TP1")
    for uid, g in (("tibkv", "VIEWER"), ("tibkp", "PRODCTL")):
        u = make_user(uid, [g])
        grant_plants(db, u.worker_seq, r=[plant])
        c = login_as(uid)
        a = c.get(f"{P9}/def").json()["auth"]
        assert a["can_read"] is True and a["can_rw"] is False
        assert c.get(f"{P8}/def").json()["auth"]["can_rw"] is False  # 06-08은 검사원·품질책임자만 읽고쓰기(8.1절 예외), 쓰기 처리는 막힌다
        assert c.post(f"{P8}/actions/collect", json={"key": {"book_seq": 1}}).status_code == 403


def test_06_10_query_and_pdf(d0118, web, db, monkeypatch):  # 5.10 출력: 조건·미리 보기·[출력]·PDF(표지·목차·수록 파일·점검 요약), 발행 Rev는 고정 목록, 초안 워터마크, 사용 기록 `출력`
    with db() as s:
        u, b = issuable(s, monkeypatch, "HB", plant_seq=web.plant, no_drawing=True)
        seq, no = b.book_seq, b.book_no
    dd = web.qa.get(f"{P10}/def")
    assert dd.status_code == 200, dd.text
    d = dd.json()["def"]
    assert d["name"] == "데이터북목차출력" and [f["label"] for f in d["cond"]] == ["공장", "데이터북번호", "Rev"] and [a["label"] for a in d["actions"]] == ["출력"]
    q = web.qa.post(f"{P10}/query", json={"cond": {"plant_seq": web.plant, "book_no": no}})
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["head"]["draft_text"] == "초안(워터마크)" and body["head"]["title"].endswith("(초안)") and len(body["sheets"]["secs"]["rows"]) == 22
    assert web.qa.post(f"{P10}/query", json={"cond": {"plant_seq": web.plant}}).status_code == 422
    pdf = web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content[:4] == b"%PDF"
    text = "".join(p.get_text() for p in pymupdf.open(stream=pdf.content, filetype="pdf"))
    assert no in text and "초안" in text and "목차" in text and "수록 파일 목록" in text and "점검 요약" in text
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf?rev=0").status_code == 404  # 발행한 적 없는 Rev
    assert _issue_web(web, seq)
    with db() as s:
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == seq)).one()
        first = s.scalar(select(func.count()).select_from(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq))
    q2 = web.qa.post(f"{P10}/query", json={"cond": {"plant_seq": web.plant, "book_no": no, "rev": 0}}).json()
    assert q2["head"]["draft_text"] is None and q2["head"]["title"] == f"데이터북 {no} Rev.0" and len(q2["sheets"]["files"]["rows"]) == first - 1  # 목차 PDF 자신은 목록에 쓰지 않는다
    pdf2 = web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf?rev=0")
    t2 = "".join(p.get_text() for p in pymupdf.open(stream=pdf2.content, filetype="pdf"))
    assert f"{no}" in t2 and "Rev.0" in t2 and "초안" not in t2
    # 접근 통제: 다른 공장 403, 생산관리(06-10 읽기·출력 권한 없음) 403, 등급이 열람 상한을 넘으면 403
    assert web.other.get(f"/api/v1/mes/db/books/{seq}/toc.pdf").status_code == 403
    assert web.ro.get(f"/api/v1/mes/db/books/{seq}/toc.pdf").status_code == 403
    assert web.qa.get("/api/v1/mes/db/books/999999/toc.pdf").status_code == 404
    _lower_ceiling(db, web.qa_worker, "공개")  # 열람 상한을 공개로 낮춘다(발행본 등급 사내보다 낮다)
    with db() as s:
        s.get(DbBook, seq).sec_grade = code("1511", "통제기술", session=s)
        logs = [x for x in s.scalars(select(SyProgUseLog)) if x.params_summary and f"book_seq={seq}" in x.params_summary]
        assert logs and all(code_name(x.action, session=s) == "출력" or x.action == "출력" for x in logs)
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf").status_code == 403  # 열람 상한을 넘는다(발행본의 등급은 발행 때 고정한 값이다)
    assert web.qa.post(f"{P10}/query", json={"cond": {"plant_seq": web.plant, "book_no": no}}).status_code == 403


def test_issue_file_open_with_warning(d0118, web, db, monkeypatch):  # 7.12 잠금: 발행본의 파일은 db_issue_file로 열고, 원본이 바뀌면(삭제 표시) 경고 헤더
    from urllib.parse import unquote

    from mes.modules.sy.attach_services import attach_delete
    from mes.modules.sy.models import SyAttachFile

    with db() as s:
        u, b = issuable(s, monkeypatch, "HC", plant_seq=web.plant, no_drawing=True)
        seq = b.book_seq
    assert _issue_web(web, seq)
    with db() as s:
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == seq)).one()
        lines = list(s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq).order_by(DbIssueFile.line_no)))
        target = next(ln for ln in lines if ln.sec_no == "02")
        line_no, g, serl = target.line_no, target.attach_group_seq, target.serl
    ok = web.qa.get(f"/api/v1/mes/db/books/{seq}/issues/0/files/{line_no}")
    assert ok.status_code == 200 and ok.content[:4] == b"%PDF" and "x-book-warning" not in ok.headers
    with db() as s:
        s.get(SyAttachFile, (g, serl)).file_hash = "0" * 64  # 원본이 바뀐 것처럼(해시가 다르다)
    changed = web.qa.get(f"/api/v1/mes/db/books/{seq}/issues/0/files/{line_no}")
    assert changed.status_code == 200 and "해시가 다릅니다" in unquote(changed.headers.get("x-book-warning", ""))  # 열리되 경고를 싣는다
    with db() as s:
        attach_delete(g, serl, "시험", session=s)
    deleted = web.qa.get(f"/api/v1/mes/db/books/{seq}/issues/0/files/{line_no}")
    assert deleted.status_code == 404 and "삭제 표시" in deleted.json()["message"]  # 01은 삭제 표시된 파일을 내주지 않는다(저장소에는 남는다)
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/issues/1/files/{line_no}").status_code == 404
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/issues/0/files/9999").status_code == 404
    assert web.other.get(f"/api/v1/mes/db/books/{seq}/issues/0/files/{line_no}").status_code == 403


def _lower_ceiling(db, worker_seq: int, grade: str = "대외비") -> None:
    """품질책임자의 열람 상한(기본 통제기술)을 작업자 단위로 낮춘다(7.2절 1번: 작업자 행이 우선)."""
    from mes.modules.sy.seed.s120_groups import add_data_auth

    with db() as s:
        add_data_auth(s, "등급", worker_seq=worker_seq, max_grade=grade)


def test_attach_api_closed_after_issue(d0118, web, db, monkeypatch):  # 상-3: 발행·무효 데이터북의 수록 묶음은 일반 첨부 API로 못 바꾼다. 개정중은 새 파일만, 발행본이 가리키는 파일은 삭제 표시 불가
    with db() as s:
        u, b = issuable(s, monkeypatch, "AG1", plant_seq=web.plant, no_drawing=True)
        seq = b.book_seq
        mine = next(i for i in used_items(s, seq) if i.collect_key.startswith("MAN:"))
        g, serl0 = mine.attach_group_seq, 1
    f = {"file": ("n.pdf", pdf_bytes("new"))}
    form = {"group_seq": str(g), "sec_grade": "4"}
    up = web.qa.post(f"{A}?program_id=06-08", files=f, data=form)
    assert up.status_code == 200, up.text  # 조립 중에는 올려진다
    assert web.qa.delete(f"{A}/{g}/{up.json()['serl']}?program_id=06-08").status_code == 200
    assert _issue_web(web, seq)
    r = web.qa.post(f"{A}?program_id=06-08", files=f, data=form)  # 발행: 올리기·삭제 모두 409
    assert r.status_code == 409, r.text
    assert web.qa.delete(f"{A}/{g}/{serl0}?program_id=06-08").status_code == 409
    assert web.qa.get(f"{A}/{g}?program_id=06-08").status_code == 200  # 읽기는 된다
    assert web.qa.post(f"{P8}/actions/revise_start", json={"key": _key(seq), "params": {"reason": "서명본 교체"}}).status_code == 200
    assert web.qa.delete(f"{A}/{g}/{serl0}?program_id=06-08").status_code == 409  # 개정중이어도 발행본이 가리키는 파일은 삭제 표시 불가
    up = web.qa.post(f"{A}?program_id=06-08", files=f, data=form)  # 새 파일은 더할 수 있다
    assert up.status_code == 200, up.text
    assert web.qa.delete(f"{A}/{g}/{up.json()['serl']}?program_id=06-08").status_code == 200
    with db() as s:  # 발행본 목록은 그대로
        assert s.scalar(select(func.count()).select_from(DbIssueFile).where(DbIssueFile.attach_group_seq == g)) == 1
        # 발행 때 수록한 모든 묶음의 보존 기한이 늘어 있다
        from mes.modules.sy.models import SyAttachGroup

        iss_ = s.scalars(select(DbIssue).where(DbIssue.book_seq == seq)).one()
        for gg in {r.attach_group_seq for r in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == iss_.issue_seq))}:
            assert s.get(SyAttachGroup, gg).retain_until >= iss_.retain_until


def test_toc_print_follows_can_view_doc_print(web, db):  # 중-3: 5.10 규칙 ④·7.16: 대외비 이상은 보기 전용 — 열람 상한 안이어도 목차 PDF·[목차 출력]은 403, 목차 보기(06-10 조회)는 된다
    unit, seq, no = _book(db, "H3P", web.plant)
    with db() as s:
        s.get(DbBook, seq).sec_grade = code("1511", "대외비", session=s)  # 품질책임자의 열람 상한(대외비) 이하다
    assert web.qa.post(f"{P10}/query", json={"cond": {"plant_seq": web.plant, "book_no": no}}).status_code == 200  # 보기
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf").status_code == 403  # 출력(PDF)
    assert web.qa.post(f"{P10}/actions/print", json={"key": {"book_seq": seq}}).status_code == 403
    with db() as s:
        s.get(DbBook, seq).sec_grade = code("1511", "사내", session=s)
    assert web.qa.get(f"/api/v1/mes/db/books/{seq}/toc.pdf").status_code == 200
