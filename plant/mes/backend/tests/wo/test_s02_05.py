"""02-05 작업지시진행조회 (02 5.5절, 7.10절, 8.3절). 시험 공장 TP1에 자료를 만들어 시연 자료와 섞이지 않게 한다."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdWorker
from mes.modules.wo.models import WoWorkorder

from ..md.helpers import grant_plants
from .helpers import add_hist, dispatch, make_plan, make_wo

P = "/api/v1/mes/wo/02-05"
WIDE = {"period_from": "2000-01-01", "period_to": "2099-12-31"}
TODAY = clock.today()


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def at(n: int, h: int = 10) -> datetime:
    return datetime.combine(day(n), time(h, 0))


def _make(db, make_plant):
    """TP1: 생산계획 3개, 작업지시 9건. 번호 T05…"""
    tp1 = make_plant("TP1")
    with db() as s:
        a = make_plan(s, "T-PLAN-0501", plant_seq=tp1, pjt_no="T-PJT-5A", unit_no="U1", unit_name="호기1")
        b = make_plan(s, "T-PLAN-0502", plant_seq=tp1, pjt_no="T-PJT-5A", unit_no="U2", unit_name="호기2")
        c = make_plan(s, "T-PLAN-0503", plant_seq=tp1, pjt_no="T-PJT-5B", unit_no="U1", unit_name="호기3")
        kw = dict(erp_work_date=day(5))
        w = {}
        w[1] = make_wo(s, a, "T050000001", "P50", "접수", step_no=10, **kw)
        w[2] = dispatch(s, make_wo(s, a, "T050000002", "P50", "접수", step_no=20, **kw), start=day(0), end=day(2), status="배분", sort_no=10)
        w[3] = dispatch(s, make_wo(s, a, "T050000003", "P50", "접수", step_no=30, is_stopped=True, **kw), wc_cd="WC151",
                        crew_cd="WC151-A", start=day(-3), end=day(-1), status="진행", sort_no=20)
        w[4] = dispatch(s, make_wo(s, b, "T050000004", "P70", "접수", step_no=10, **kw), wc_cd="WC170", crew_cd="WC170-A",
                        start=day(-5), end=day(-4), status="공정완료", sort_no=10)
        w[5] = dispatch(s, make_wo(s, b, "T050000005", "P70", "접수", step_no=20, done_at=at(-1), **kw), wc_cd="WC170",
                        crew_cd="WC170-A", status="완료", sort_no=20)
        w[6] = dispatch(s, make_wo(s, b, "T050000006", "P70", "접수", step_no=30, erp_status=None, canceled_at=at(-1), **kw), wc_cd="WC170",
                        crew_cd="WC170-A", status="취소", sort_no=None)
        w[7] = make_wo(s, c, "T050000007", "P50", "접수", step_no=None, rework_step=1, orig_wo_seq=w[1].wo_seq, ncr_no="NCR-T-05",
                       work_kind=code("6011", "재작업", session=s), **kw)
        w[8] = dispatch(s, make_wo(s, c, "T050000008", "P50", "접수", step_no=10, **kw), start=day(-2), end=day(3), status="배분",
                        sort_no=30)
        w[9] = make_wo(s, c, "T050000009", "P50", "접수", step_no=20, sec_grade=code("1511", "통제기술", session=s), **kw)
        return {"tp1": tp1, "w": {k: v.wo_seq for k, v in w.items()}}


def _q(c, plant, key=None, **cond):
    body = {"cond": {"plant_seq": plant, "group_by": "워크센터", **WIDE, **cond}}
    if key:
        body["key"], body["from"] = key, "agg"
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _agg(res):
    return {r["group_label"]: r for r in res["agg"]["rows"]}


def test_def(admin):  # 02 5.5: 조회조건·위 시트·아래 시트의 항목명
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업지시진행조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == ["공장", "기간(부터)", "기간(까지)", "기준일", "집계기준", "작업구분", "재작업 제외", "취소 제외"]
    g = next(f for f in d["cond"] if f["name"] == "group_by")
    assert g["required"] is True and [o["value"] for o in g["options"]] == ["워크센터", "작업반", "공정", "생산계획", "프로젝트", "호기"]
    assert next(f for f in d["cond"] if f["name"] == "exclude_rework")["default"] is True  # 기본 켬
    assert next(f for f in d["cond"] if f["name"] == "exclude_cancel")["default"] is True
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("agg") == ["집계기준", "지시", "접수", "배분", "진행", "공정완료", "완료", "취소", "중단", "시작늦음", "종료늦음", "완료율(%)"]
    assert vis("detail") == ["작업지시번호", "작업구분", "공정", "순서", "상태", "중단", "작업반", "예정 시작", "예정 종료", "실제 시작",
                            "공정완료일시", "완료 수신일시", "늦음구분", "늦음 일수"]
    assert sh["agg"]["total_row"] is True and sh["agg"]["select_query"] is True and sh["detail"]["total_row"] is True
    assert [j["label"] for j in d["jumps"]] == ["작업지시관리", "작업지시조회"]


def test_counts_by_workcenter(admin, db, make_plant):  # 02 5.5 ① 건수는 기준일 현재 상태로, ③ 늦음은 조회 때 계산, 7.10
    ids = _make(db, make_plant)
    res = _q(admin, ids["tp1"])  # 재작업 제외·취소 제외(기본 켬)
    agg = _agg(res)
    assert set(agg) == {"WC150 용접 1작업장", "WC151 용접 2작업장", "WC170 비파괴검사실", "#0"}  # 접수는 ERP 워크센터(시험 자료는 0)
    w150 = agg["WC150 용접 1작업장"]  # w2 배분(예정 오늘~+2), w8 배분(시작늦음 2일)
    assert (w150["n_total"], w150["n_dispatch"], w150["n_start_late"], w150["n_end_late"]) == (2, 2, 1, 0)
    w151 = agg["WC151 용접 2작업장"]  # w3 진행·중단·종료늦음 1일
    assert (w151["n_total"], w151["n_run"], w151["n_stopped"], w151["n_end_late"], w151["n_start_late"]) == (1, 1, 1, 1, 0)
    w170 = agg["WC170 비파괴검사실"]  # w4 공정완료, w5 완료 (w6 취소는 뺀다)
    assert (w170["n_total"], w170["n_proc_done"], w170["n_done"], w170["n_cancel"]) == (2, 1, 1, 0)
    none = agg["#0"]  # w1 접수, w9 접수(통제기술) — 건수에는 센다
    assert (none["n_total"], none["n_recv"]) == (2, 2)
    tot = res["agg"]["total"]  # 재작업(w7)·취소(w6) 제외
    assert tot["group_label"] == "합계" and tot["n_total"] == 7 and tot["n_recv"] == 2 and tot["n_dispatch"] == 2
    assert tot["n_run"] == 1 and tot["n_proc_done"] == 1 and tot["n_done"] == 1 and tot["n_cancel"] == 0
    assert tot["n_stopped"] == 1 and tot["n_start_late"] == 1 and tot["n_end_late"] == 1


def test_done_rate(admin, db, make_plant):  # 02 5.5 ② 완료율 = 완료 ÷ (지시 − 취소)
    ids = _make(db, make_plant)
    res = _q(admin, ids["tp1"], exclude_cancel=False, exclude_rework=False)
    tot = res["agg"]["total"]
    assert tot["n_total"] == 9 and tot["n_cancel"] == 1 and tot["n_done"] == 1
    assert tot["done_rate"] == "12.5"  # 1 ÷ (9 − 1) × 100
    a = _agg(res)["WC170 비파괴검사실"]  # 지시 3(공정완료·완료·취소), 완료 1
    assert (a["n_total"], a["n_cancel"], a["n_done"]) == (3, 1, 1) and a["done_rate"] == "50"  # 1 ÷ 2
    res = _q(admin, ids["tp1"])  # 취소 제외 켬: 지시에서 취소가 빠지므로 같은 분모
    assert _agg(res)["WC170 비파괴검사실"]["done_rate"] == "50" and res["agg"]["total"]["done_rate"] == "14.29"  # 1 ÷ 7
    with db() as s:  # 분모 0(전부 취소)이면 비워 둔다
        for no in ("T050000004", "T050000005"):
            s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == no)).one().status = code("2501", "취소", session=s)
    res = _q(admin, ids["tp1"], exclude_cancel=False)
    assert _agg(res)["WC170 비파괴검사실"]["n_cancel"] == 3 and _agg(res)["WC170 비파괴검사실"]["done_rate"] is None


def test_exclude_rework_and_cancel(admin, db, make_plant):  # 02 5.5 조회조건 ☐재작업 제외·☐취소 제외
    ids = _make(db, make_plant)
    assert _q(admin, ids["tp1"])["agg"]["total"]["n_total"] == 7
    assert _q(admin, ids["tp1"], exclude_rework=False)["agg"]["total"]["n_total"] == 8  # 재작업 w7 포함
    assert _q(admin, ids["tp1"], exclude_cancel=False)["agg"]["total"]["n_total"] == 8  # 취소 w6 포함
    t = _q(admin, ids["tp1"], exclude_rework=False, exclude_cancel=False)["agg"]["total"]
    assert t["n_total"] == 9 and t["n_cancel"] == 1 and t["n_recv"] == 3  # 접수 w1·w7(재작업)·w9


def test_group_by_each(admin, db, make_plant):  # 02 5.5 집계기준: 워크센터·작업반·공정·생산계획·프로젝트·호기
    ids = _make(db, make_plant)
    r = _q(admin, ids["tp1"], group_by="작업반")
    ag = _agg(r)
    assert ag["WC150-A 용접 1작업장 A반"]["n_total"] == 2 and ag["WC151-A 용접 2작업장 A반"]["n_total"] == 1
    assert sum(v["n_total"] for v in ag.values()) == 7
    assert ag["(미배분)"]["n_total"] == 2  # 배분하지 않은 접수 w1·w9
    assert [c["label"] for c in r["agg"]["columns"] if c["name"] == "group_label"] == ["작업반"]  # 열 이름이 집계기준을 따른다
    ag = _agg(_q(admin, ids["tp1"], group_by="공정"))
    assert sum(v["n_total"] for v in ag.values()) == 7 and any(k.startswith("P50 ") for k in ag) and any(k.startswith("P70 ") for k in ag)
    ag = _agg(_q(admin, ids["tp1"], group_by="생산계획"))
    assert ag["T-PLAN-0501"]["n_total"] == 3 and ag["T-PLAN-0502"]["n_total"] == 2 and ag["T-PLAN-0503"]["n_total"] == 2
    ag = _agg(_q(admin, ids["tp1"], group_by="프로젝트"))
    assert ag["T-PJT-5A"]["n_total"] == 5 and ag["T-PJT-5B"]["n_total"] == 2
    ag = _agg(_q(admin, ids["tp1"], group_by="호기"))
    assert ag["T-PJT-5A / U1 호기1"]["n_total"] == 3 and ag["T-PJT-5A / U2 호기2"]["n_total"] == 2
    assert ag["T-PJT-5B / U1 호기3"]["n_total"] == 2
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"], "group_by": "WBS"}})  # WBS로는 묶지 않는다(규칙 ④)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_by"


def test_period_basis(admin, db, make_plant):  # 02 5.5 기간: 예정 종료일 기준, 미배분은 ERP 작업예정일. 비우면 이번 달
    ids = _make(db, make_plant)
    base = {"plant_seq": ids["tp1"], "group_by": "생산계획"}

    def total(**cond):
        r = admin.post(f"{P}/query", json={"cond": {**base, **cond}})
        assert r.status_code == 200, r.text
        return r.json()["sheets"]["agg"]["total"]["n_total"]

    assert total(period_from=day(-5).isoformat(), period_to=day(-4).isoformat()) == 1  # w4: 예정 종료 day(-4)
    assert total(period_from=day(5).isoformat(), period_to=day(5).isoformat()) == 2  # 미배분 w1·w9는 ERP 작업예정일
    assert total(period_from=day(3).isoformat(), period_to=day(3).isoformat()) == 1  # w8 예정 종료
    assert total(period_from=day(2).isoformat(), period_to=day(2).isoformat()) == 1  # w2 예정 종료
    assert total(period_from=day(60).isoformat()) == 0
    first = TODAY.replace(day=1)
    with db() as s:  # 기간을 비우면 이번 달: 이번 달 첫날로 옮긴 하나만 센다
        for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plant_seq == ids["tp1"])):
            w.plan_end, w.erp_work_date = None, first - timedelta(days=40)
        one = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "T050000001")).one()
        one.erp_work_date = first
    assert total() == 1


def test_work_kind_filter(admin, db, make_plant):  # 02 5.5 조회조건 작업구분
    ids = _make(db, make_plant)
    with db() as s:
        rework, plan = code("6011", "재작업", session=s), code("6011", "생산계획", session=s)
    assert _q(admin, ids["tp1"], work_kind=rework, exclude_rework=False)["agg"]["total"]["n_total"] == 1
    assert _q(admin, ids["tp1"], work_kind=plan)["agg"]["total"]["n_total"] == 7
    assert _q(admin, ids["tp1"], work_kind=rework)["agg"]["total"]["n_total"] == 0  # 재작업 제외가 켜져 있으면 비어 있다


def test_as_of_date_from_hist(admin, db, make_plant):  # 02 5.5 ①·7.10: 지난 기준일은 상태 이력으로 되짚는다
    ids = _make(db, make_plant)
    with db() as s:
        w = s.get(WoWorkorder, ids["w"][3])  # 현재 진행(중단). 이력: 접수 -10일 → 배분 -8일 → 진행 -5일(중단 켜짐 -4일)
        add_hist(s, w, "수신작성", None, "접수", at(-10))
        add_hist(s, w, "배분", "접수", "배분", at(-8), src="관리화면")
        add_hist(s, w, "시작", "배분", "진행", at(-5), src="POP")
        add_hist(s, w, "수신중단", "진행", "진행", at(-4), stop_before=False, stop_after=True)
        w.plan_start, w.plan_end = day(-9), day(-7)

    r = _agg(_q(admin, ids["tp1"], base_date=day(-11).isoformat()))
    assert "WC151 용접 2작업장" not in r  # w3는 -10일에 받았다: 그날 아직 받지 않은 작업지시는 세지 않는다
    r = _q(admin, ids["tp1"], base_date=day(-9).isoformat())  # 접수 상태
    assert any(k == "WC151 용접 2작업장" and v["n_recv"] == 1 and v["n_dispatch"] == 0 for k, v in _agg(r).items())
    r = _q(admin, ids["tp1"], base_date=day(-6).isoformat())  # 배분 상태(-8) → 진행(-5) 전. 예정 종료 -7 → 종료늦음 1일
    a = _agg(r)["WC151 용접 2작업장"]
    assert (a["n_dispatch"], a["n_run"], a["n_stopped"], a["n_end_late"]) == (1, 0, 0, 1)  # 예정 종료 -7 < -6
    r = _q(admin, ids["tp1"], base_date=day(-4).isoformat())  # 진행 + 중단 켜짐
    a = _agg(r)["WC151 용접 2작업장"]
    assert (a["n_run"], a["n_dispatch"], a["n_stopped"]) == (1, 0, 1) and a["n_end_late"] == 1  # 진행도 종료 늦음(-7 < -4)
    r = _q(admin, ids["tp1"], base_date=day(-8).isoformat())  # 배분 상태, 예정 시작 -9 < -8 → 시작늦음 1일
    a = _agg(r)["WC151 용접 2작업장"]
    assert (a["n_dispatch"], a["n_start_late"], a["n_end_late"]) == (1, 1, 0)


def test_detail_by_selection(admin, db, make_plant):  # 02 5.5 아래 시트: 위에서 고른 줄의 작업지시
    ids = _make(db, make_plant)
    with db() as s:
        w = s.get(WoWorkorder, ids["w"][3])
        add_hist(s, w, "수신작성", None, "접수", at(-10))
        add_hist(s, w, "시작", "배분", "진행", at(-5), src="POP")
        add_hist(s, w, "시작", "배분", "진행", at(-2), src="POP")  # 첫 `시작` 이력을 쓴다
        w.started_at = at(-1)
        w4 = s.get(WoWorkorder, ids["w"][4])
        w4.proc_done_at = at(-3)
    res = _q(admin, ids["tp1"])
    row = _agg(res)["WC151 용접 2작업장"]
    d = _q(admin, ids["tp1"], key={"group_key": row["group_key"]})
    assert list(d) == ["detail"]  # 위 시트는 다시 그리지 않는다
    r = d["detail"]["rows"]
    assert [x["erp_wo_no"] for x in r] == ["T050000003"] and d["detail"]["total"]["row_count"] == 1
    x = r[0]
    assert x["status_nm"] == "진행" and x["is_stopped"] is True and x["crew_cd"] == "WC151-A" and x["proc_cd"] == "P50"
    assert x["step_no"] == 30 and x["work_kind_nm"] == "생산계획" and x["plan_start"] == day(-3).isoformat()
    assert x["started_at"] == at(-5).isoformat()  # 첫 `시작` 이력(started_at 칸이 아니다)
    assert x["late_kind_nm"] == "종료늦음" and x["late_days"] == 1 and x["done_at"] is None and x["proc_done_at"] is None
    d4 = _q(admin, ids["tp1"], key={"group_key": _agg(res)["WC170 비파괴검사실"]["group_key"]})["detail"]["rows"]
    assert [y["erp_wo_no"] for y in d4] == ["T050000004", "T050000005"]
    y = {y["erp_wo_no"]: y for y in d4}
    assert y["T050000004"]["proc_done_at"] == at(-3).isoformat() and y["T050000005"]["done_at"] == at(-1).isoformat()
    assert y["T050000004"]["late_kind_nm"] == "정상" and y["T050000005"]["status_nm"] == "완료"  # 공정완료·완료는 늦음이 없다
    miss = _q(admin, ids["tp1"], key={"group_key": "wc:99999"})["detail"]["rows"]
    assert miss == []


def test_grade_counted_but_hidden_in_detail(login_as, make_user, db, make_plant):  # 02 8.3: 건수에는 세되 명세에서 빼고 "보이지 않는 행 n건"
    ids = _make(db, make_plant)
    u = make_user("tw05", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[ids["tp1"]])
    c = login_as("tw05")
    res = _q(c, ids["tp1"])
    none = _agg(res)["#0"]
    assert none["n_total"] == 2 and none["n_recv"] == 2  # 통제기술 w9도 센다
    d = _q(c, ids["tp1"], key={"group_key": none["group_key"]})["detail"]
    assert [x["erp_wo_no"] for x in d["rows"]] == ["T050000001"]
    assert d["total"]["hidden_count"] == 1 and "보이지 않는 행 1건" in d["total"]["erp_wo_no"]
    with db() as s:  # 상한을 올리면 보인다
        from mes.modules.sy.seed.s120_groups import add_data_auth

        wseq = s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == "Ttw05")).one()
        add_data_auth(s, "등급", worker_seq=wseq, max_grade="통제기술")
    d = _q(login_as("tw05"), ids["tp1"], key={"group_key": none["group_key"]})["detail"]
    assert len(d["rows"]) == 2 and d["total"]["hidden_count"] == 0


def test_plant_scope_and_permission(login_as, make_user, db, make_plant):  # 02 8.3·8.1
    ids = _make(db, make_plant)
    u = make_user("tw05b", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[ids["tp1"]])
    c = login_as("tw05b")
    with db() as s:
        from .helpers import p1

        p1_seq = p1(s).plant_seq
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq, "group_by": "워크센터", **WIDE}})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"  # 읽기 공장이 아니다
    assert c.post(f"{P}/query", json={"cond": {"group_by": "워크센터", **WIDE}}).status_code == 422  # 공장★
    make_user("tw05w", ["WORKER"])
    assert login_as("tw05w").post(f"{P}/query", json={"cond": {"plant_seq": ids["tp1"], "group_by": "워크센터"}}).status_code == 403  # 화면 권한 없음


def test_jumps(admin, db, make_plant):  # 02 5.5 버튼: Jump [작업지시관리](02-03), [작업지시조회](02-04)
    ids = _make(db, make_plant)
    res = _q(admin, ids["tp1"], group_by="작업반")
    row = _agg(res)["WC151-A 용접 2작업장 A반"]
    r = admin.post(f"{P}/jump/to_board", json={"rows": [row]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "02-03" and r.json()["cond"] == {"plant_seq": ids["tp1"], "crew_seq": row["crew_seq"]}
    wo_row = _q(admin, ids["tp1"], key={"group_key": row["group_key"]}, group_by="작업반")["detail"]["rows"][0]
    r = admin.post(f"{P}/jump/to_query", json={"rows": [wo_row]})
    assert r.json() == {"program_id": "02-04", "cond": {"plant_seq": ids["tp1"], "erp_wo_no": "T050000003"}}
    assert admin.post(f"{P}/jump/to_board", json={"rows": []}).status_code == 422
    assert admin.post(f"{P}/jump/to_query", json={"rows": []}).status_code == 422


def test_excel(admin, db, make_plant):
    ids = _make(db, make_plant)
    r = admin.get(f"{P}/excel", params={"plant_seq": ids["tp1"], "group_by": "작업반", **WIDE})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
