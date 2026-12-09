"""02-08 작업지시목록 (출력, 02 5.8절, 9.4절, 8.1·8.3절). 시험 공장 TP1에 작업반 둘을 만들어 시연 자료와 섞이지 않게 한다."""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import pymupdf
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdCrew, MdWorker
from mes.modules.sy.models import SyProgram, SyProgUseLog

from ..md.helpers import grant_plants, make_crew, make_wc
from .helpers import make_assign, make_plan, make_wo

P = "/api/v1/mes/wo/02-08"
PDF = "/api/v1/mes/wo/print/list"
TODAY = clock.today()


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def _setup(db, make_plant):
    """TP1: 작업반 T08A(반장 박서준)·T08B. 작업지시: A반 배분 2(+진행 1, 공정완료 1, 완료 1), B반 배분 1, 미배분 접수 1, 등급 높은 1."""
    tp1 = make_plant("TP1")
    wc = make_wc(db, tp1, "T08WC")
    ca, cb = make_crew(db, tp1, wc, "T08A", "시험 A반"), make_crew(db, tp1, wc, "T08B", "시험 B반")
    with db() as s:
        leader = s.scalars(select(MdWorker).where(MdWorker.emp_no == "190027")).one()
        s.get(MdCrew, ca).leader_worker_seq = leader.worker_seq
        plan = make_plan(s, "T-PLAN-0801", plant_seq=tp1, unit_name="시험 호기품", drawing_no="T-DWG-8")
        shift = code("2505", "야간", session=s)

        def mk(no, status, crew, sort_no, start, end, **kw):
            w = make_wo(s, plan, no, "P50", "접수", step_no=kw.pop("step_no", 10), **kw)
            w.status = code("2501", status, session=s)
            if crew:
                w.crew_seq, w.sort_no, w.plan_start, w.plan_end, w.plan_shift = crew, sort_no, start, end, shift
            return w

        w = {
            1: mk("T080000001", "배분", ca, 20, day(-2), day(3), step_no=20),  # 시작늦음 2일
            2: mk("T080000002", "배분", ca, 10, day(0), day(2), step_no=10, is_stopped=True),
            3: mk("T080000003", "진행", ca, 30, day(-5), day(-1), step_no=30),  # 종료늦음 1일
            4: mk("T080000004", "공정완료", ca, 40, day(-6), day(-3), step_no=40),
            5: mk("T080000005", "완료", ca, 50, day(-9), day(-8), step_no=50),
            6: mk("T080000006", "배분", cb, 10, day(1), day(2), step_no=10),
            7: mk("T080000007", "접수", None, None, None, None, step_no=60),
            8: mk("T080000008", "배분", ca, 5, day(1), day(2), step_no=None, rework_step=1, orig_wo_seq=None, ncr_no="NCR-T-08",
                  work_kind=code("6011", "재작업", session=s)),
            9: mk("T080000009", "배분", cb, 20, day(1), day(2), step_no=70, sec_grade=code("1511", "통제기술", session=s)),
        }
        w[8].orig_wo_seq = w[1].wo_seq
        s.flush()
        make_assign(s, w[2], leader.worker_seq, "용접사", lead=True)
        make_assign(s, w[2], s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == "X250031")).one(), "작업자")
        make_assign(s, w[2], leader.worker_seq, "검사원", status="해제")  # 해제는 뺀다
        ids = {k: v.wo_seq for k, v in w.items()}
    return {"tp1": tp1, "ca": ca, "cb": cb, "w": ids}


def _user(db, make_user, login_as, ids, uid="tw08", groups=("PRODCTL",)):
    u = make_user(uid, list(groups), plant="TP1")
    grant_plants(db, u.worker_seq, rw=[ids["tp1"]])
    return login_as(uid)


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _nos(res):
    return [r["erp_wo_no"] for r in res["sheets"]["rows"]["rows"]]


def test_def(admin):  # 02 5.8: 조회조건(출력 조건 창)·머리·시트·[출력]
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업지시목록" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == ["공장", "작업반(코드, 여럿은 쉼표)", "기간(부터)", "기간(까지)", "상태(기본 배분·진행)", "배정 인원 넣기",
                                               "공정완료 넣기", "용지", "작업지시번호(쉼표)"]
    assert d["cond"][0]["required"] is True
    paper = next(f for f in d["cond"] if f["name"] == "paper")
    assert paper["options"] == [{"value": "A4 가로", "label": "A4 가로"}] and paper["default"] == "A4 가로"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["제목", "공장", "작업반(반장)", "기간", "출력자", "출력일시", "등급"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["작업반", "작업 순서", "작업지시번호", "상태", "표시", "공정·순서", "품번", "품명", "호기품명", "도면번호",
                    "예정 시작 ~ 예정 종료", "조업", "배정 인원", "원부적합번호", "확인"]
    assert [a["label"] for a in d["actions"]] == ["출력"] and d["actions"][0]["scope"] == "doc"
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_preview_default_status_and_order(admin, db, make_plant):  # 02 5.8 출력 조건 창: 상태 기본 배분·진행. 작업반마다 작업 순서대로
    ids = _setup(db, make_plant)
    res = _q(admin, ids["tp1"])
    rows = res["sheets"]["rows"]["rows"]
    # A반: 재작업 w8(순서 5), w2(10), w1(20), w3(30). 공정완료·완료·접수는 빠진다. B반: w6(10), w9(20, 통제기술이지만 admin)
    assert [r["erp_wo_no"] for r in rows] == ["T080000008", "T080000002", "T080000001", "T080000003", "T080000006", "T080000009"]
    assert [r["sort_no"] for r in rows[:4]] == [5, 10, 20, 30]
    assert rows[0]["crew_label"] == "T08A 시험 A반(반장 박서준)" and rows[4]["crew_label"] == "T08B 시험 B반"
    assert rows[1]["status_nm"] == "배분" and rows[3]["status_nm"] == "진행" and rows[1]["plan_shift_nm"] == "야간"
    assert rows[1]["plan_text"] == f"{day(0).isoformat()} ~ {day(2).isoformat()}"
    assert rows[1]["item_no"] and rows[1]["item_name"] and rows[1]["unit_name"] == "시험 호기품" and rows[1]["drawing_no"] == "T-DWG-8"
    assert rows[1]["proc_text"] == "P50 10" and rows[0]["proc_text"] == "P50 R1"  # 재작업지시는 R순서
    assert rows[0]["ncr_no"] == "NCR-T-08"


def test_status_options(admin, db, make_plant):  # 02 5.8 조건: 상태, ☐공정완료 넣기
    ids = _setup(db, make_plant)
    with db() as s:
        recv, done = code("2501", "접수", session=s), code("2501", "완료", session=s)
    assert "T080000004" in _nos(_q(admin, ids["tp1"], with_done=True))  # 공정완료 넣기
    assert "T080000004" not in _nos(_q(admin, ids["tp1"]))
    assert "T080000005" not in _nos(_q(admin, ids["tp1"], with_done=True))  # 완료는 아니다
    assert _nos(_q(admin, ids["tp1"], statuses=recv)) == ["T080000007"]  # 접수만(미배분 작업반 줄)
    assert _nos(_q(admin, ids["tp1"], statuses=done)) == ["T080000005"]
    only = _q(admin, ids["tp1"], statuses=f"{recv},{code_name_of(db, '2501', '진행')}")
    assert sorted(_nos(only)) == ["T080000003", "T080000007"]
    assert _q(admin, ids["tp1"], statuses=recv)["sheets"]["rows"]["rows"][0]["crew_label"] == "(작업반 미배분)"


def code_name_of(db, major, name):
    with db() as s:
        return code(major, name, session=s)


def test_crew_filter(admin, db, make_plant):  # 02 5.8 조건: 작업반(여럿)
    ids = _setup(db, make_plant)
    assert set(_nos(_q(admin, ids["tp1"], crew_cds="T08B"))) == {"T080000006", "T080000009"}
    assert set(_nos(_q(admin, ids["tp1"], crew_cds="T08A,T08B"))) == set(_nos(_q(admin, ids["tp1"])))
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"], "crew_cds": "T08A,NOPE"}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "crew_cds" and "NOPE" in r.json()["errors"][0]["message"]


def test_period_filter(admin, db, make_plant):  # 02 5.8 조건: 기간(예정 기간이 겹치는 것)
    ids = _setup(db, make_plant)
    assert set(_nos(_q(admin, ids["tp1"], plan_from=day(3).isoformat(), plan_to=day(3).isoformat()))) == {"T080000001"}
    got = set(_nos(_q(admin, ids["tp1"], plan_from=day(1).isoformat(), plan_to=day(1).isoformat())))
    assert got == {"T080000001", "T080000002", "T080000006", "T080000008", "T080000009"}
    assert _nos(_q(admin, ids["tp1"], plan_from=day(30).isoformat())) == []
    assert _nos(_q(admin, ids["tp1"], plan_to=day(-6).isoformat(), statuses=code_name_of(db, "2501", "공정완료"))) == ["T080000004"]


def test_selected_rows_wo_nos(admin, db, make_plant):  # 02 5.8 여는 곳: 02-04 [작업지시목록](고른 행). 상태·기간으로 거르지 않는다
    ids = _setup(db, make_plant)
    res = _q(admin, ids["tp1"], wo_nos="T080000007,T080000005,T080000002")
    assert sorted(_nos(res)) == ["T080000002", "T080000005", "T080000007"]  # 접수·완료도 고른 것은 넣는다
    assert res["head"]["period_text"] == "선택한 작업지시 3건"
    assert _nos(_q(admin, ids["tp1"], wo_nos="T080000007,T080000002", statuses=code_name_of(db, "2501", "배분"))) == ["T080000002"]


def test_assign_text(admin, db, make_plant):  # 02 5.8 본문: 배정 인원(역할별 이름), ☐배정 인원 넣기
    ids = _setup(db, make_plant)
    rows = {r["erp_wo_no"]: r for r in _q(admin, ids["tp1"])["sheets"]["rows"]["rows"]}
    assert rows["T080000002"]["assign_text"] == ""  # 기본은 넣지 않는다
    rows = {r["erp_wo_no"]: r for r in _q(admin, ids["tp1"], with_assign=True)["sheets"]["rows"]["rows"]}
    assert rows["T080000002"]["assign_text"] == "용접사 박서준 / 작업자 송지호"  # 해제된 검사원은 뺀다
    assert rows["T080000001"]["assign_text"] == ""


def test_marks_7_10(admin, db, make_plant, no_hold):  # 02 5.8 본문 표시: 중단·재작업·늦음(7.10). H 대기는 아래 시험이 따로 본다
    ids = _setup(db, make_plant)
    rows = {r["erp_wo_no"]: r for r in _q(admin, ids["tp1"])["sheets"]["rows"]["rows"]}
    assert rows["T080000002"]["marks"] == "중단■"
    assert rows["T080000001"]["marks"] == "시작+2"  # 배분, 예정 시작이 이틀 지남
    assert rows["T080000003"]["marks"] == "종료+1"  # 진행, 예정 종료가 하루 지남
    assert rows["T080000008"]["marks"] == "재작업R"
    assert rows["T080000006"]["marks"] == ""


def test_marks_hold_wait(admin, db, make_plant, hold_fake):  # 02 5.8 ④·7.10: H 대기 ◆는 05 hold_check가 대기일 때만, 중단·늦음과 이어 붙는다
    ids = _setup(db, make_plant)
    hold_fake["waiting"].update({ids["w"][1], ids["w"][2]})
    rows = {r["erp_wo_no"]: r for r in _q(admin, ids["tp1"])["sheets"]["rows"]["rows"]}
    assert rows["T080000002"]["marks"] == "중단■ H대기◆"
    assert rows["T080000001"]["marks"] == "H대기◆ 시작+2"
    assert rows["T080000006"]["marks"] == ""


def test_head_preview(admin, db, make_plant):  # 02 5.8 머리: 제목·공장·작업반(반장)·기간·출력자·출력일시·등급(가장 높은 등급)
    ids = _setup(db, make_plant)
    res = _q(admin, ids["tp1"], plan_from=day(-10).isoformat(), plan_to=day(10).isoformat())
    h = res["head"]
    assert h["title"] == "작업지시 목록" and h["plant_nm"] == "시험공장 TP1"
    assert h["crew_text"] == "T08A 시험 A반(반장 박서준), T08B 시험 B반"
    assert h["period_text"] == f"{day(-10).isoformat()} ~ {day(10).isoformat()}"
    assert h["printer"] == "mesadmin" and h["printed_at"]
    assert h["sec_grade_nm"] == "통제기술"  # 행 중 가장 높은 등급(T080000009)
    assert h["plant_seq"] == ids["tp1"] and h["with_assign"] is False and h["paper"] == "A4 가로"


def test_grade_and_scope(login_as, make_user, db, make_plant):  # 02 5.8 규칙 ③·8.3: 등급이 열람 상한을 넘는 행은 넣지 않는다. 공장 범위
    ids = _setup(db, make_plant)
    c = _user(db, make_user, login_as, ids)
    res = _q(c, ids["tp1"])
    assert "T080000009" not in _nos(res) and "T080000006" in _nos(res)
    assert res["head"]["sec_grade_nm"] == "사내"  # 보이는 행 중 가장 높은 등급
    assert len(res["sheets"]["rows"]["rows"]) == 5
    with db() as s:
        from .helpers import p1

        p1_seq = p1(s).plant_seq
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq}})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert c.get(PDF, params={"plant_seq": p1_seq}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422  # 공장★


def test_action_print_returns_url(admin, db, make_plant):  # 02 5.8: [출력]은 open_url로 PDF 주소를 연다
    ids = _setup(db, make_plant)
    res = _q(admin, ids["tp1"], crew_cds="T08A", with_assign=True, plan_from=day(-1).isoformat())
    head = res["head"]
    key = {k: head.get(k) for k in ["plant_seq", "crew_cds", "plan_from", "plan_to", "statuses", "with_assign", "with_done", "wo_nos", "paper"]}
    r = admin.post(f"{P}/actions/print", json={"key": key})
    assert r.status_code == 200, r.text
    u = urlparse(r.json()["open_url"])
    assert u.path == PDF
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    assert q == {"plant_seq": str(ids["tp1"]), "paper": "A4 가로", "crew_cds": "T08A", "plan_from": day(-1).isoformat(), "with_assign": "1"}
    pdf = admin.get(r.json()["open_url"])  # 그 주소가 곧 PDF
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    # 머리 키로 다시 조회해도 같은 미리 보기가 나온다(화면 틀이 [출력] 뒤 다시 조회한다)
    again = admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"]}, "key": key}).json()
    assert set(_nos(again)) == set(_nos(res)) and all(r_["assign_text"] is not None for r_ in again["sheets"]["rows"]["rows"])
    assert admin.post(f"{P}/actions/print", json={}).status_code == 422  # 먼저 조회하십시오


def _doc(resp):
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf" and resp.content[:4] == b"%PDF"
    return pymupdf.open(stream=resp.content, filetype="pdf")


def test_pdf_pages_per_crew(admin, db, make_plant):  # 02 5.8 본문: 작업반마다 새 쪽. 머리·바닥
    ids = _setup(db, make_plant)
    doc = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"]}))
    assert doc.page_count == 2  # A반, B반
    assert abs(doc[0].rect.width - 842) < 1 and abs(doc[0].rect.height - 595) < 1  # A4 가로
    a, b = doc[0].get_text(), doc[1].get_text()
    for t in ("작업지시 목록", "시험공장 TP1", "T08A 시험 A반(반장 박서준)", "쪽 1 / 2", "작업지시번호", "공정·순서", "원부적합번호", "확인", "출력자", "출력일시"):
        assert t.replace(" ", "") in a.replace(" ", ""), t
    assert "T080000002" in a and "T080000001" in a and "T080000003" in a and "T080000008" in a and "NCR-T-08" in a
    assert "T080000006" not in a and "T080000004" not in a  # 공정완료는 넣지 않는다
    assert "T08B" in b and "T080000006" in b and "T080000009" in b and "쪽 2 / 2" in b.replace("  ", " ")
    assert "T080000002" not in b and "통제기술" in a  # 등급: 목록 행 중 가장 높은 등급이 머리와 바닥에
    assert "mesadmin" in a  # 출력자(설치 관리자는 작업자가 없어 사용자ID)


def test_pdf_options(admin, db, make_plant):  # 02 5.8 출력 조건 창: 작업반·☐배정 인원 넣기·☐공정완료 넣기·선택한 행
    ids = _setup(db, make_plant)
    doc = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"], "crew_cds": "T08A", "with_assign": "1", "with_done": "1"}))
    assert doc.page_count == 1
    t = doc[0].get_text()
    assert "배정 인원" in t and "박서준" in t and "송지호" in t and "T080000004" in t and "T080000006" not in t
    t = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"], "crew_cds": "T08A"}))[0].get_text()
    assert "배정 인원" not in t and "송지호" not in t  # 넣지 않으면 열이 없다
    doc = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"], "wo_nos": "T080000007"}))
    assert doc.page_count == 1 and "(작업반미배분)" in doc[0].get_text().replace(" ", "")
    empty = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"], "wo_nos": "NOPE"}))  # 조건에 맞는 것이 없어도 한 쪽
    assert empty.page_count == 1 and "조건에 맞는 작업지시가 없습니다" in empty[0].get_text()
    assert admin.get(PDF, params={"plant_seq": ids["tp1"], "crew_cds": "NOPE"}).status_code == 422
    assert admin.get(PDF).status_code == 422 and admin.get(PDF, params={"plant_seq": ids["tp1"], "paper": "A3"}).status_code == 422
    assert admin.get(PDF, params={"plant_seq": ids["tp1"], "statuses": "없는상태"}).status_code == 422


def test_pdf_many_rows_paginate(admin, db, make_plant):  # 한 작업반이 쪽을 넘으면 같은 작업반으로 이어진다
    ids = _setup(db, make_plant)
    with db() as s:
        plan = make_plan(s, "T-PLAN-0802", plant_seq=ids["tp1"])
        for i in range(30):
            w = make_wo(s, plan, f"T0809{i:05d}", "P50", "접수", step_no=10)
            w.status = code("2501", "배분", session=s)
            w.crew_seq, w.sort_no, w.plan_start, w.plan_end = ids["cb"], 100 + i, day(1), day(2)
    doc = _doc(admin.get(PDF, params={"plant_seq": ids["tp1"], "crew_cds": "T08B"}))
    assert doc.page_count == 2
    assert "쪽 1 / 2" in doc[0].get_text().replace("  ", " ") and "T08B" in doc[1].get_text()
    assert "T080900029" in doc[1].get_text()


def test_pdf_permissions(client, login_as, make_user, db, make_plant):  # 02 5.8 규칙 ②·8.1: 출력 권한이 없으면 403, 로그인하지 않으면 401
    ids = _setup(db, make_plant)
    assert client.get(PDF, params={"plant_seq": ids["tp1"]}).status_code == 401
    viewer = make_user("tw08v", ["VIEWER"], plant="TP1")  # 폴더 r(읽기만, 출력 없음). 전체 공장 읽기
    assert viewer
    c = login_as("tw08v")
    assert c.get(f"{P}/def").json()["auth"]["can_print"] is False
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"]}}).status_code == 200  # 미리 보기는 읽기 권한이면 된다
    r = c.get(PDF, params={"plant_seq": ids["tp1"]})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    head = c.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"]}}).json()["head"]
    r = c.post(f"{P}/actions/print", json={"key": {k: head.get(k) for k in ("plant_seq", "paper")}})
    assert r.status_code == 403  # [출력]도 같은 판정
    make_user("tw08w", ["WORKER"])
    assert login_as("tw08w").get(PDF, params={"plant_seq": ids["tp1"]}).status_code == 403  # 화면 권한 없음
    prod = _user(db, make_user, login_as, ids)  # PRODCTL RW: 출력 있음
    assert prod.get(f"{P}/def").json()["auth"]["can_print"] is True
    assert _doc(prod.get(PDF, params={"plant_seq": ids["tp1"]})).page_count >= 1


def test_pdf_grade_excluded(login_as, make_user, db, make_plant):  # 02 5.8 규칙 ③: 등급이 출력자의 열람 상한을 넘는 행은 PDF에도 없다
    ids = _setup(db, make_plant)
    c = _user(db, make_user, login_as, ids)
    doc = _doc(c.get(PDF, params={"plant_seq": ids["tp1"]}))
    text = "".join(p.get_text() for p in doc)
    assert "T080000006" in text and "T080000009" not in text and "통제기술" not in text


def test_usage_log_on_print(admin, db, make_plant):  # 02 5.8 규칙 ②: 출력은 01 프로그램 사용 기록(출력)에 남는다
    ids = _setup(db, make_plant)
    assert admin.get(PDF, params={"plant_seq": ids["tp1"]}).status_code == 200
    with db() as s:
        seq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == "02-08")).one()
        logs = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.program_seq == seq)))
        assert [code_name(lg.action, session=s) for lg in logs] == ["출력"] and logs[0].row_count == 6
        assert "plant_seq" in logs[0].params_summary


def test_jump_from_02_04(admin, db, make_plant):  # 02-04 [작업지시목록] → 02-08(고른 행)
    ids = _setup(db, make_plant)
    rows = [{"erp_wo_no": "T080000007", "plant_seq": ids["tp1"]}, {"erp_wo_no": "T080000002", "plant_seq": ids["tp1"]}]
    j = admin.post("/api/v1/mes/wo/02-04/jump/to_print", json={"rows": rows}).json()
    assert j["program_id"] == "02-08"
    res = _q(admin, **{"plant": j["cond"]["plant_seq"]}, wo_nos=j["cond"]["wo_nos"])
    assert sorted(_nos(res)) == ["T080000002", "T080000007"]
