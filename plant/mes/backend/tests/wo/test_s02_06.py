"""02-06 작업지시이력조회 (02 5.6절, 8.1·8.3절). 시험 공장 TP1에 자료를 만든다."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdWorker
from mes.modules.sy.models import SyProgram, SyProgUseLog

from ..md.helpers import grant_plants
from .helpers import add_assign_check, add_dispatch_log, add_hist, add_recv_log, crew_of, dispatch, make_plan, make_wo, wc_of

P = "/api/v1/mes/wo/02-06"
TODAY = clock.today()


def at(n: int, h: int = 10) -> datetime:
    return datetime.combine(TODAY + timedelta(days=n), time(h, 0))


def d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def _make(db, make_plant, make_user):
    tp1 = make_plant("TP1")
    u = make_user("tw06", ["PRODCTL"], plant="TP1")
    other = make_user("tw06x", ["FOREMAN"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[tp1])
    with db() as s:
        a = make_plan(s, "T-PLAN-0601", plant_seq=tp1)
        b = make_plan(s, "T-PLAN-0602", plant_seq=tp1)
        w1 = dispatch(s, make_wo(s, a, "T060000001", "P50", "접수", step_no=10), wc_cd="WC150", crew_cd="WC150-A", status="진행")
        w2 = dispatch(s, make_wo(s, b, "T060000002", "P50", "접수", step_no=10), wc_cd="WC151", crew_cd="WC151-A", status="배분")
        wg = make_wo(s, b, "T060000003", "P50", "접수", step_no=20, sec_grade=code("1511", "통제기술", session=s))
        # 상태 이력
        add_hist(s, w1, "수신작성", None, "접수", at(-3), src="수신", reason="ERP 작성")
        add_hist(s, w1, "배분", "접수", "배분", at(-2), src="관리화면", user_seq=u.user_seq)
        add_hist(s, w1, "시작", "배분", "진행", at(-1), src="POP", result_no="WR-T-1")
        add_hist(s, w1, "수신중단", "진행", "진행", at(0), src="수신", stop_before=False, stop_after=True)
        add_hist(s, w2, "배분", "접수", "배분", at(0), src="배치")
        add_hist(s, wg, "수신작성", None, "접수", at(0))
        # 배분 이력
        add_dispatch_log(s, w1, "배분", at(-2), acted_by=u.user_seq, wc_before=None, wc_after=wc_of(s, "WC150").wc_seq,
                         crew_before=None, crew_after=crew_of(s, "WC150-A").crew_seq, start_before=None, start_after=date(2027, 1, 18),
                         end_before=None, end_after=date(2027, 1, 20), shift_before=None,
                         shift_after=code("2505", "주간", session=s), sort_before=None, sort_after=10)
        add_dispatch_log(s, w1, "변경", at(0), acted_by=other.user_seq, reason="부하 분산", wc_before=wc_of(s, "WC150").wc_seq,
                         wc_after=wc_of(s, "WC151").wc_seq, crew_before=crew_of(s, "WC150-A").crew_seq,
                         crew_after=crew_of(s, "WC151-A").crew_seq, start_before=date(2027, 1, 18), start_after=date(2027, 1, 18),
                         end_before=date(2027, 1, 20), end_after=date(2027, 1, 21), shift_before=code("2505", "주간", session=s),
                         shift_after=code("2505", "주간", session=s), sort_before=10, sort_after=10)
        add_dispatch_log(s, w2, "배분", at(0), acted_by=u.user_seq, crew_after=crew_of(s, "WC151-A").crew_seq)
        add_dispatch_log(s, wg, "배분", at(0), acted_by=u.user_seq)
        # 수신 기록
        add_recv_log(s, tp1, "T060000001", at(-3), wo_seq=w1.wo_seq, kinds="작성")
        add_recv_log(s, tp1, "T060000001", at(0), wo_seq=w1.wo_seq, kinds="변경,중단", changed_cols="due_date: 2027-02-01 → 2027-02-03",
                     seq_no=2)
        add_recv_log(s, tp1, "T060000009", at(0), result="거부", http_status=409, err_code="result_exists",
                     message="실적이 있어 취소할 수 없습니다", kinds="취소", seq_no=3)
        add_recv_log(s, None, "T060000010", at(0), result="보류", http_status=200, kinds="작성", message="기준정보 대기")  # 공장 모름
        add_recv_log(s, tp1, "T060000003", at(0), wo_seq=wg.wo_seq)
        # 배정 자격 확인
        wk = s.scalars(select(MdWorker).where(MdWorker.emp_no == "190027")).one()
        add_assign_check(s, w1, wk.worker_seq, at(-2), result="차단", message="GTAW 만료 2027-01-19")
        add_assign_check(s, w1, wk.worker_seq, at(0), result="허용", trigger="매일재확인", message="유효", job_run_seq=None)
        add_assign_check(s, w2, wk.worker_seq, at(0), result="경고", trigger="일정변경", message="기간 안 만료")
        add_assign_check(s, wg, wk.worker_seq, at(0), result="차단")
        return {"tp1": tp1, "w1": w1.wo_seq, "w2": w2.wo_seq, "wg": wg.wo_seq, "u": u, "other": other, "worker": wk.worker_seq}


def _q(c, plant, **cond):
    body = {"cond": {"plant_seq": plant, "event_from": d(-30), "event_to": d(0), **cond}}
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _nos(res, sheet):
    return [r["erp_wo_no"] for r in res[sheet]["rows"]]


def test_def(admin):  # 02 5.6: 조회조건과 네 탭의 열(항목명 글자 그대로)
    d_ = admin.get(f"{P}/def").json()["def"]
    assert d_["name"] == "작업지시이력조회" and d_["kind"] == "조회" and d_["buttons"] == ["query"]
    assert [f["label"] for f in d_["cond"]] == ["공장", "기간(부터)", "기간(까지)", "작업지시번호", "생산계획번호", "작업반", "출처", "사람",
                                               "차단·경고만"]
    assert next(f for f in d_["cond"] if f["name"] == "event_from")["required"] is True
    assert next(f for f in d_["cond"] if f["name"] == "src_kind")["options"] == [{"value": x, "label": x} for x in ("수신", "관리화면", "POP", "배치")]
    assert next(f for f in d_["cond"] if f["name"] == "only_block_warn")["tab"] == "check"
    assert [t["label"] for t in d_["tabs"]] == ["상태 이력", "배분 이력", "수신 기록", "배정 자격 확인"]
    sh = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d_["sheets"]}
    assert sh["hist"] == ["일시", "작업지시번호", "사건", "이전 상태", "이후 상태", "중단(이전 → 이후)", "출처", "사람", "단말", "실적번호", "요청ID", "사유"]
    assert sh["disp"] == ["일시", "작업지시번호", "동작", "배분 워크센터(이전 → 이후)", "작업반(이전 → 이후)", "예정 시작(이전 → 이후)",
                          "예정 종료(이전 → 이후)", "조업(이전 → 이후)", "작업 순서(이전 → 이후)", "바뀐 칸", "사유", "한 사람"]
    assert sh["recv"] == ["수신일시", "인터페이스", "작업지시번호", "통지 순번", "수신구분", "처리결과", "응답", "오류 코드", "내용", "바뀐 칸", "요청ID"]
    assert sh["check"] == ["확인일시", "작업지시번호", "작업자", "역할", "계기", "이음 수", "용접 프로세스", "WPS·Rev", "기준일", "04 판정", "만료일",
                           "결과", "내용", "확인한 사람"]
    assert all(f.get("readonly") for s in d_["sheets"] for f in s["columns"] if not f.get("hidden"))
    # 기록은 고칠 수 없다
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_hist_tab(admin, db, make_plant, make_user):  # 02 5.6 탭 [상태 이력]
    ids = _make(db, make_plant, make_user)
    res = _q(admin, ids["tp1"])
    rows = res["hist"]["rows"]
    mine = [r for r in rows if r["erp_wo_no"] == "T060000001"]
    assert [r["event_kind_nm"] for r in mine] == ["수신중단", "시작", "배분", "수신작성"]  # 일시 내림차순
    stop = mine[0]
    assert stop["stop_text"] == "꺼짐 → 켜짐" and stop["from_status_nm"] == "진행" and stop["to_status_nm"] == "진행" and stop["src_kind"] == "수신"
    pop = mine[1]
    assert pop["from_status_nm"] == "배분" and pop["to_status_nm"] == "진행" and pop["src_kind"] == "POP" and pop["result_no"] == "WR-T-1"
    adm = mine[2]
    assert adm["src_kind"] == "관리화면" and adm["person_nm"] and adm["stop_text"] == "꺼짐 → 꺼짐"
    assert mine[3]["reason"] == "ERP 작성" and mine[3]["from_status"] is None and mine[3]["occurred_at"] == at(-3).isoformat()


def test_disp_tab(admin, db, make_plant, make_user):  # 02 5.6 탭 [배분 이력]: 이전 → 이후, 바뀐 칸
    ids = _make(db, make_plant, make_user)
    rows = [r for r in _q(admin, ids["tp1"])["disp"]["rows"] if r["erp_wo_no"] == "T060000001"]
    assert [r["act_nm"] for r in rows] == ["변경", "배분"]
    chg, first = rows
    assert chg["wc_text"] == "WC150 → WC151" and chg["crew_text"] == "WC150-A → WC151-A"
    assert chg["start_text"] == "2027-01-18 → 2027-01-18" and chg["end_text"] == "2027-01-20 → 2027-01-21"
    assert chg["shift_text"] == "주간 → 주간" and chg["sort_text"] == "10 → 10"
    assert chg["changed_cols"] == "배분 워크센터, 작업반, 예정 종료" and chg["reason"] == "부하 분산" and chg["acted_nm"]
    assert first["wc_text"] == "- → WC150" and first["sort_text"] == "- → 10" and first["changed_cols"].startswith("배분 워크센터")


def test_recv_tab(admin, db, make_plant, make_user):  # 02 5.6 탭 [수신 기록]: 02-01과 같은 열
    ids = _make(db, make_plant, make_user)
    rows = {(r["erp_wo_no"], r["seq_no"]): r for r in _q(admin, ids["tp1"])["recv"]["rows"]}
    x = rows[("T060000001", 2)]
    assert x["kinds_text"] == "변경,중단" and x["result_nm"] == "반영" and x["http_status"] == 200
    assert "due_date" in x["changed_cols"] and x["err_code"] is None and x["if_no"] == "IF-MES-02" and x["request_id"] == "T-REQ-T060000001"
    rej = rows[("T060000009", 3)]  # 작업지시를 못 찾은 거부도 공장 값으로 보인다
    assert rej["result_nm"] == "거부" and rej["http_status"] == 409 and "실적이 있어" in rej["message"] and rej["kinds_text"] == "취소"
    assert rej["err_code"] == "result_exists"
    assert ("T060000010", 1) not in rows  # 공장을 모르는 보류는 어느 공장의 조회에도 안 나온다(공장 권한으로 거른다)
    kinds = {r["kinds_text"] for r in rows.values()}
    assert "작성" in kinds


def test_check_tab(admin, db, make_plant, make_user):  # 02 5.6 탭 [배정 자격 확인]
    ids = _make(db, make_plant, make_user)
    rows = [r for r in _q(admin, ids["tp1"])["check"]["rows"] if r["erp_wo_no"] == "T060000001"]
    assert [r["result_nm"] for r in rows] == ["허용", "차단"]
    x = rows[1]
    assert x["worker_no"] == "190027" and x["role_nm"] == "용접사" and x["trigger_nm"] == "배정" and x["joint_count"] == 3
    assert x["weld_process"] == "GTAW" and x["wps_text"] == "WPS-GT-012 Rev 2" and x["welder_text"] == "유효 → 만료"
    assert x["check_text"] == "2027-01-18 ~ 2027-01-20" and x["expire_date"] == "2027-01-19" and x["message"] == "GTAW 만료 2027-01-19"
    only = _q(admin, ids["tp1"], only_block_warn=True)["check"]["rows"]
    assert {r["result_nm"] for r in only} == {"차단", "경고"} and len(only) == 3  # 차단 2(w1·등급 높은 wg는 설치 관리자라 보인다) + 경고 1, 허용은 뺀다
    assert len(_q(admin, ids["tp1"])["check"]["rows"]) == 4


def test_period_filter(admin, db, make_plant, make_user):  # 02 5.6 조건 기간(사건 일시)
    ids = _make(db, make_plant, make_user)
    r = _q(admin, ids["tp1"], event_from=d(-3), event_to=d(-3))
    assert [x["erp_wo_no"] for x in r["hist"]["rows"]] == ["T060000001"] and len(r["hist"]["rows"]) == 1
    assert len(r["recv"]["rows"]) == 1 and r["disp"]["rows"] == [] and r["check"]["rows"] == []
    r = _q(admin, ids["tp1"], event_from=d(-2), event_to=d(-1))
    assert [x["event_kind_nm"] for x in r["hist"]["rows"]] == ["시작", "배분"] and len(r["disp"]["rows"]) == 1 and len(r["check"]["rows"]) == 1
    assert _q(admin, ids["tp1"], event_from=d(1), event_to=d(5))["hist"]["rows"] == []
    assert admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"]}}).status_code == 422  # 기간★


def test_wo_plan_crew_filters(admin, db, make_plant, make_user):  # 02 5.6 조건 작업지시번호·생산계획번호·작업반
    ids = _make(db, make_plant, make_user)
    r = _q(admin, ids["tp1"], erp_wo_no="T060000002")
    assert set(_nos(r, "hist")) == {"T060000002"} and set(_nos(r, "disp")) == {"T060000002"} and set(_nos(r, "check")) == {"T060000002"}
    assert r["recv"]["rows"] == []
    r = _q(admin, ids["tp1"], erp_plan_no="T-PLAN-0602")
    assert set(_nos(r, "hist")) == {"T060000002", "T060000003"}  # 같은 계획(통제기술 등급 T060000003은 설치 관리자라 보인다)
    r = _q(admin, ids["tp1"], erp_plan_no="T-PLAN-0601")
    assert set(_nos(r, "hist")) == {"T060000001"} and len(r["recv"]["rows"]) == 2
    with db() as s:
        c151 = crew_of(s, "WC151-A").crew_seq
    r = _q(admin, ids["tp1"], crew_seq=c151)  # 지금 작업반이 WC151-A인 w2 + 배분 이력의 이전·이후 작업반이 WC151-A인 w1의 변경
    assert set(_nos(r, "hist")) == {"T060000002"}
    assert sorted((x["erp_wo_no"], x["act_nm"]) for x in r["disp"]["rows"]) == [("T060000001", "변경"), ("T060000002", "배분")]


def test_source_filter(admin, db, make_plant, make_user):  # 02 5.6 조건 출처
    ids = _make(db, make_plant, make_user)
    r = _q(admin, ids["tp1"], src_kind="수신")
    assert {x["src_kind"] for x in r["hist"]["rows"]} == {"수신"} and r["disp"]["rows"] == [] and r["check"]["rows"] == []
    assert len(r["recv"]["rows"]) >= 3  # 수신 기록은 늘 수신
    r = _q(admin, ids["tp1"], src_kind="POP")
    assert [x["event_kind_nm"] for x in r["hist"]["rows"]] == ["시작"] and r["recv"]["rows"] == [] and r["disp"]["rows"] == []
    r = _q(admin, ids["tp1"], src_kind="관리화면")
    assert {x["src_kind"] for x in r["hist"]["rows"]} == {"관리화면"} and len(r["disp"]["rows"]) == 4 and len(r["check"]["rows"]) == 4
    r = _q(admin, ids["tp1"], src_kind="배치")
    assert {x["src_kind"] for x in r["hist"]["rows"]} == {"배치"} and r["check"]["rows"] == []  # 배치 실행 줄(job_run_seq)이 없다


def test_person_filter(admin, db, make_plant, make_user):  # 02 5.6 조건 사람
    ids = _make(db, make_plant, make_user)
    r = _q(admin, ids["tp1"], worker_seq=ids["u"].worker_seq)
    assert [x["event_kind_nm"] for x in r["hist"]["rows"]] == ["배분"]
    assert len(r["disp"]["rows"]) == 3 and r["recv"]["rows"] == []  # 한 사람이 u인 배분 이력, 수신 기록은 사람이 없다
    r = _q(admin, ids["tp1"], worker_seq=ids["other"].worker_seq)
    assert len(r["disp"]["rows"]) == 1 and r["disp"]["rows"][0]["act_nm"] == "변경"


def test_plant_scope_and_grade(login_as, db, make_plant, make_user):  # 02 8.3: 공장 범위 · 등급
    ids = _make(db, make_plant, make_user)
    c = login_as("tw06")
    r = _q(c, ids["tp1"])
    assert "T060000003" not in _nos(r, "hist") + _nos(r, "disp") + _nos(r, "recv") + _nos(r, "check")  # 통제기술 등급 작업지시의 이력
    assert "T060000001" in _nos(r, "hist")
    with db() as s:
        from .helpers import p1

        p1_seq = p1(s).plant_seq
    resp = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq, "event_from": d(-1), "event_to": d(0)}})
    assert resp.status_code == 403 and resp.json()["code"] == "forbidden"


def test_audit_reads_only_02_06(login_as, make_user, db, make_plant):  # 02 8.1: AUDIT은 이 화면만 읽는다
    tp1 = make_plant("TP1")
    make_user("tw06a", ["AUDIT"], plant="TP1")
    c = login_as("tw06a")
    assert c.get(f"{P}/def").status_code == 200
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp1, "event_from": d(-1), "event_to": d(0)}}).status_code == 200
    assert c.get("/api/v1/mes/wo/02-05/def").status_code == 403
    assert c.get("/api/v1/mes/wo/02-04/def").status_code == 403
    make_user("tw06w", ["WORKER"])
    assert login_as("tw06w").get(f"{P}/def").status_code == 403


def test_excel_and_usage_log(admin, db, make_plant, make_user):  # 02 5.6 규칙: 조회·엑셀도 프로그램 사용 기록에 남는다
    ids = _make(db, make_plant, make_user)
    _q(admin, ids["tp1"])
    r = admin.get(f"{P}/excel", params={"plant_seq": ids["tp1"], "event_from": d(-30), "event_to": d(0)})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    with db() as s:
        seq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == "02-06")).one()
        acts = [code_name(a, session=s) for a in s.scalars(select(SyProgUseLog.action).where(SyProgUseLog.program_seq == seq))]
    assert "조회" in acts and "엑셀" in acts
