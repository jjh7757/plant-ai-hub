"""02-04 작업지시조회 (02 5.4절, 7.10절, 8.3절)."""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdDept, MdItem
from mes.modules.wo.models import WoWorkorder
from mes.modules.wo.services import wo_late_of

from ..md.helpers import grant_plants
from .helpers import dispatch, make_plan, make_wo, p1

P = "/api/v1/mes/wo/02-04"
TODAY = datetime(2027, 1, 20, 9, 0, 0)


def _make(db, make_plant):
    """시험 작업지시(번호 T04…). P1에 6건 + 시험 공장 TP1에 1건(통제기술 등급 1건 포함)."""
    tp1 = make_plant("TP1")
    with db() as s:
        plant = p1(s)
        plan = make_plan(s, "T-PLAN-0401", plant_seq=plant.plant_seq, pjt_no="T-PJT4", unit_no="T-U4")
        a = make_wo(s, plan, "T040000001", "P50", "접수", wo_date=date(2027, 1, 10), erp_work_date=date(2027, 1, 22), step_no=10)
        b = dispatch(s, make_wo(s, plan, "T040000002", "P50", "접수", wo_date=date(2027, 1, 11), erp_work_date=date(2027, 1, 19),
                                step_no=20), start=date(2027, 1, 19), end=date(2027, 1, 19), status="배분", sort_no=10)
        c = dispatch(s, make_wo(s, plan, "T040000003", "P70", "접수", erp_work_date=date(2027, 1, 18), step_no=30,
                                is_stopped=True), wc_cd="WC151", crew_cd="WC150-A", start=date(2027, 1, 16),
                     end=date(2027, 1, 19), status="진행", sort_no=20)
        d = make_wo(s, plan, "T040000004", "P60", "취소", erp_work_date=date(2027, 1, 18), step_no=40, erp_status=None,
                    canceled_at=TODAY)
        e = make_wo(s, plan, "T040000005", "P50", "완료", erp_work_date=date(2027, 1, 12), step_no=50,
                    erp_status=code("6012", "완료", session=s), done_at=TODAY)
        r = make_wo(s, plan, "T040000006", "P50", "접수", step_no=None, rework_step=1, orig_wo_seq=a.wo_seq, ncr_no="NCR-T-04",
                    work_kind=code("6011", "재작업", session=s), erp_work_date=date(2027, 1, 25))
        plan2 = make_plan(s, "T-PLAN-0402", plant_seq=tp1, pjt_no="T-PJT5", unit_no="T-U5")
        x = make_wo(s, plan2, "T040000007", "P50", "접수", erp_work_date=date(2027, 1, 22))
        g = make_wo(s, plan2, "T040000008", "P50", "접수", erp_work_date=date(2027, 1, 22),
                    sec_grade=code("1511", "통제기술", session=s))
        return {"plant": plant.plant_seq, "tp1": tp1, "a": a.wo_seq, "b": b.wo_seq, "c": c.wo_seq, "d": d.wo_seq, "e": e.wo_seq,
                "r": r.wo_seq, "x": x.wo_seq, "g": g.wo_seq, "plan": plan.plan_seq}


def _q(c, plant, **cond):
    cond = {"plant_seq": plant, "erp_wo_no": "T04", **cond}
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["orders"]


def _nos(res):
    return [r["erp_wo_no"] for r in res["rows"]]


def test_def(admin):  # 02 5.4: 조회조건·시트 열(항목명 글자 그대로)·Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "작업지시조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]][:1] == ["공장"] and d["cond"][0]["required"] is True
    assert [f["label"] for f in d["cond"]] == [
        "공장", "작업예정일(부터)", "작업예정일(까지)", "작업지시번호", "진행상태", "워크센터", "워크센터 기준", "생산부서", "공정", "작업구분",
        "제품명", "제품번호", "제품규격", "작업지시일(부터)", "작업지시일(까지)"]
    assert [f["label"] for f in d["cond_more"]] == [
        "MES 상태", "작업반", "예정 기간(부터)", "예정 기간(까지)", "프로젝트", "호기", "생산계획번호", "중단만", "늦음만", "재작업만"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["중단", "작업예정일", "작업지시번호", "진행상태", "워크센터", "생산부서", "공정", "작업구분", "품목소분류", "제품명", "제품번호",
                    "제품규격", "공정차수", "지시수량", "MES 상태", "배분 워크센터", "작업반", "예정 시작", "예정 종료", "조업", "작업 순서",
                    "순서", "최종공정", "늦음", "생산계획번호", "프로젝트번호", "호기품명", "WBS", "원작업지시번호", "원부적합번호", "등급",
                    "수신일시"]
    assert d["sheets"][0]["total_row"] is True and all(f.get("readonly") for f in d["sheets"][0]["columns"] if not f.get("hidden"))
    assert [j["label"] for j in d["jumps"]] == ["작업실적", "작업지시목록"]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403  # 저장은 없다


def test_columns_hold_erp_values(admin, db, make_plant):  # 02 5.4 ① 제품 열에 ERP 값, 뒤 열에 MES 값
    ids = _make(db, make_plant)
    res = _q(admin, ids["plant"])
    r = {x["erp_wo_no"]: x for x in res["rows"]}["T040000003"]
    with db() as s:
        item = s.scalars(select(MdItem).order_by(MdItem.item_seq)).first()
    assert r["is_stopped"] is True and r["erp_work_date"] == "2027-01-18" and r["erp_status_nm"] == "작성"
    assert r["proc_cd"] == "P70" and r["work_kind_nm"] == "생산계획" and r["item_no"] == item.item_no
    assert r["item_name"] == item.item_name and r["spec"] == item.spec and r["item_class_name"] == item.item_class_name
    assert r["routing_text"] and r["routing_text"].count(" ") == 1  # 예 `CWELD 01`(유형 차수)
    assert r["wo_qty"] == "2" and r["status_nm"] == "진행" and r["disp_wc_cd"] == "WC151" and r["crew_cd"] == "WC150-A"
    assert r["plan_start"] == "2027-01-16" and r["plan_end"] == "2027-01-19" and r["plan_shift_nm"] == "주간" and r["sort_no"] == 20
    assert r["erp_plan_no"] == "T-PLAN-0401" and r["pjt_no"] == "T-PJT4" and r["unit_name"] == "시험 호기품"
    assert r["wbs_text"] == "T-W1 시험 WBS" and r["sec_grade_nm"] == "사내" and r["first_recv_at"] == "2027-01-18T09:00:00"
    assert r["step_no"] == 30 and r["is_last_proc"] is False


def test_canceled_has_no_erp_status(admin, db, make_plant):  # 02 5.4 ② 취소는 진행상태가 비고 MES 상태 취소
    ids = _make(db, make_plant)
    r = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000004"]
    assert r["erp_status"] is None and r["status_nm"] == "취소"
    e = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000005"]
    assert e["erp_status_nm"] == "완료" and e["status_nm"] == "완료"


def test_rework_shows_original_no(admin, db, make_plant):  # 02 5.4 열: 원작업지시번호·원부적합번호
    ids = _make(db, make_plant)
    r = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000006"]
    assert r["orig_erp_wo_no"] == "T040000001" and r["ncr_no"] == "NCR-T-04" and r["work_kind_nm"] == "재작업"


def test_total_row(admin, db, make_plant):  # 02 5.4 시트: 첫 행 합계(건수, 지시수량)
    ids = _make(db, make_plant)
    res = _q(admin, ids["plant"])
    assert len(res["rows"]) == 6 and res["total"]["row_count"] == 6 and res["total"]["erp_wo_no"] == "합계 6건"
    assert res["total"]["wo_qty"] == "12"
    res = _q(admin, ids["plant"], work_date_from="2027-01-19")
    assert res["total"]["row_count"] == len(res["rows"]) and Decimal(res["total"]["wo_qty"]) == 2 * len(res["rows"])


def test_filters_basic(admin, db, make_plant):  # 02 5.4 조회조건 앞 12칸
    ids = _make(db, make_plant)
    pl = ids["plant"]
    assert sorted(_nos(_q(admin, pl, work_date_from="2027-01-19", work_date_to="2027-01-22"))) == ["T040000001", "T040000002"]
    assert _nos(_q(admin, pl, erp_wo_no="T040000003")) == ["T040000003"]
    assert len(_q(admin, pl, erp_status=None)["rows"]) == 6  # 빈 값은 거르지 않는다
    with db() as s:
        completed = code("6012", "완료", session=s)
        written = code("6012", "작성", session=s)
        rework = code("6011", "재작업", session=s)
        prod = code("6011", "생산계획", session=s)
    assert _nos(_q(admin, pl, erp_status=completed)) == ["T040000005"]
    assert "T040000005" not in _nos(_q(admin, pl, erp_status=written))
    assert _nos(_q(admin, pl, work_kind=rework)) == ["T040000006"]
    assert "T040000006" not in _nos(_q(admin, pl, work_kind=prod))
    assert _nos(_q(admin, pl, wo_date_from="2027-01-11", wo_date_to="2027-01-11")) == ["T040000002"]


def test_filters_wc_basis(admin, db, make_plant):  # 02 5.4 조회조건 워크센터: 기준 선택 ERP·배분
    ids = _make(db, make_plant)
    with db() as s:
        from .helpers import wc_of

        wc151 = wc_of(s, "WC151").wc_seq
        wc150 = wc_of(s, "WC150").wc_seq
        # 시험 자료: ERP 워크센터를 WC150으로 맞춘다
        from mes.modules.wo.models import WoWorkorder

        for w in s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no.like("T04%"), WoWorkorder.plant_seq == ids["plant"])):
            w.erp_wc_seq = wc150
    pl = ids["plant"]
    assert len(_nos(_q(admin, pl, wc_seq=wc150))) == 6  # 기본 = ERP
    assert len(_nos(_q(admin, pl, wc_seq=wc150, wc_basis="ERP"))) == 6
    assert _nos(_q(admin, pl, wc_seq=wc150, wc_basis="배분")) == ["T040000002"]  # 배분 워크센터가 WC150인 것
    assert _nos(_q(admin, pl, wc_seq=wc151, wc_basis="배분")) == ["T040000003"]
    assert _nos(_q(admin, pl, wc_seq=wc151, wc_basis="ERP")) == []
    r = {x["erp_wo_no"]: x for x in _q(admin, pl)["rows"]}["T040000003"]
    assert r["erp_wc_cd"] == "WC150" and r["disp_wc_cd"] == "WC151"  # ERP 워크센터와 배분 워크센터는 다른 열


def test_filters_dept_proc_item(admin, db, make_plant):  # 02 5.4 생산부서·공정·제품명·제품번호·제품규격
    ids = _make(db, make_plant)
    pl = ids["plant"]
    with db() as s:
        from .helpers import proc

        dept = s.scalars(select(MdDept).where(MdDept.dept_cd == "D630")).one()
        p70 = proc(s, "P70").proc_seq
        item = s.scalars(select(MdItem).order_by(MdItem.item_seq)).first()
        from mes.modules.wo.models import WoWorkorder

        s.get(WoWorkorder, ids["b"]).prod_dept_cd = "D630"
        name_part, no_part, spec_part = item.item_name[:2], item.item_no[:3], item.spec[:1]
    assert _nos(_q(admin, pl, prod_dept_seq=dept.dept_seq)) == ["T040000002"]
    assert _q(admin, pl, prod_dept_seq=dept.dept_seq)["rows"][0]["prod_dept_nm"] == "용접팀"
    assert _nos(_q(admin, pl, proc_seq=p70)) == ["T040000003"]
    assert len(_nos(_q(admin, pl, item_name=name_part))) == 6 and len(_nos(_q(admin, pl, item_no=no_part))) == 6
    assert len(_nos(_q(admin, pl, spec=spec_part))) == 6
    assert _nos(_q(admin, pl, item_name="없는제품이름")) == []
    assert _nos(_q(admin, pl, item_no="없는번호")) == [] and _nos(_q(admin, pl, spec="없는규격")) == []


def test_filters_more(admin, db, make_plant):  # 02 5.4 추가조회조건
    ids = _make(db, make_plant)
    pl = ids["plant"]
    with db() as s:
        recv, run = code("2501", "접수", session=s), code("2501", "진행", session=s)
        from .helpers import crew_of

        crew = crew_of(s, "WC150-A").crew_seq
    assert sorted(_nos(_q(admin, pl, status=recv))) == ["T040000001", "T040000006"]
    assert _nos(_q(admin, pl, status=run)) == ["T040000003"]
    assert sorted(_nos(_q(admin, pl, crew_seq=crew))) == ["T040000002", "T040000003"]
    assert _nos(_q(admin, pl, plan_from="2027-01-17", plan_to="2027-01-17")) == ["T040000003"]  # 예정 기간이 겹치는 것
    assert sorted(_nos(_q(admin, pl, plan_from="2027-01-19", plan_to="2027-01-19"))) == ["T040000002", "T040000003"]
    assert _nos(_q(admin, pl, plan_from="2027-02-01")) == []
    assert len(_nos(_q(admin, pl, pjt_no="T-PJT4"))) == 6 and _nos(_q(admin, pl, pjt_no="T-PJT5")) == []
    assert len(_nos(_q(admin, pl, unit_no="T-U4"))) == 6 and _nos(_q(admin, pl, unit_no="없음")) == []
    assert len(_nos(_q(admin, pl, erp_plan_no="T-PLAN-0401"))) == 6 and _nos(_q(admin, pl, erp_plan_no="T-PLAN-0402")) == []
    assert _nos(_q(admin, pl, stopped_only=True)) == ["T040000003"]
    assert _nos(_q(admin, pl, rework_only=True)) == ["T040000006"]
    assert len(_nos(_q(admin, pl, stopped_only=False, rework_only=False, late_only=False))) == 6


def test_late_7_10(admin, db, make_plant):  # 02 7.10: 늦음은 조회 때 계산한다(`wo_late_of`와 같다). 날짜는 오늘 기준 상대값
    ids = _make(db, make_plant)
    today = clock.today()
    day = lambda n: today + timedelta(days=n)  # noqa: E731
    with db() as s:
        b, c = s.get(WoWorkorder, ids["b"]), s.get(WoWorkorder, ids["c"])
        b.plan_start, b.plan_end = day(-1), day(-1)  # 배분, 예정 종료가 어제 → 종료늦음 1일(시작늦음보다 먼저 본다)
        c.plan_start, c.plan_end = day(-4), day(-3)  # 진행 → 종료늦음 3일
    res = _q(admin, ids["plant"])
    rows = {x["erp_wo_no"]: x for x in res["rows"]}
    assert rows["T040000002"]["late_kind_nm"] == "종료늦음" and rows["T040000002"]["late_days"] == 1
    assert rows["T040000002"]["late_text"] == "종료+1"
    assert rows["T040000003"]["late_kind_nm"] == "종료늦음" and rows["T040000003"]["late_days"] == 3
    assert rows["T040000003"]["late_text"] == "종료+3"
    for no in ("T040000001", "T040000004", "T040000005", "T040000006"):  # 접수·취소·완료는 정상
        assert rows[no]["late_kind_nm"] == "정상" and rows[no]["late_days"] == 0 and rows[no]["late_text"] == ""
    with db() as s:  # 화면 값이 서비스 처리와 같다
        for r in rows.values():
            assert wo_late_of(r["wo_seq"], today, session=s)["days"] == r["late_days"]
    assert sorted(_nos(_q(admin, ids["plant"], late_only=True))) == ["T040000002", "T040000003"]
    assert len(_nos(_q(admin, ids["plant"], late_only=False))) == 6
    with db() as s:  # 시작늦음: 배분이고 예정 종료는 안 지났고 예정 시작만 지남
        w = s.get(WoWorkorder, ids["b"])
        w.plan_start, w.plan_end = day(-2), day(5)
    r = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000002"]
    assert r["late_kind_nm"] == "시작늦음" and r["late_days"] == 2 and r["late_text"] == "시작+2"
    with db() as s:  # 예정 시작일 당일은 늦음이 아니다
        s.get(WoWorkorder, ids["b"]).plan_start = today
    r = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000002"]
    assert r["late_kind_nm"] == "정상" and r["late_days"] == 0
    with db() as s:  # 진행은 시작늦음이 없다(예정 종료 전)
        c = s.get(WoWorkorder, ids["c"])
        c.plan_start, c.plan_end = day(-4), day(2)
    r = {x["erp_wo_no"]: x for x in _q(admin, ids["plant"])["rows"]}["T040000003"]
    assert r["late_kind_nm"] == "정상"


def test_plant_scope(login_as, make_user, db, make_plant):  # 02 8.3: 읽기 공장만. 다른 공장은 403
    ids = _make(db, make_plant)
    u = make_user("tw04", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[ids["tp1"]])  # 작업자 단위 공장 권한: TP1만
    c = login_as("tw04")
    assert _nos(_q(c, ids["tp1"])) == ["T040000007"]  # 자기 공장(통제기술 등급 행은 안 보인다)
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": ids["plant"]}})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422  # 공장★은 필수


def test_grade_hidden(login_as, make_user, admin, db, make_plant):  # 02 5.4 ④·8.3: 등급이 열람 상한보다 높은 행은 보이지 않는다
    ids = _make(db, make_plant)
    u = make_user("tw04g", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[ids["tp1"]])
    c = login_as("tw04g")
    res = _q(c, ids["tp1"])
    assert _nos(res) == ["T040000007"] and res["total"]["row_count"] == 1  # 통제기술 T040000008은 가려진다(대외비 상한)
    assert sorted(_nos(_q(admin, ids["tp1"]))) == ["T040000007", "T040000008"]  # 설치 관리자는 통제기술까지
    # 상한을 올리면 보인다(작업자 단위 등급 권한)
    with db() as s:
        from mes.modules.sy.seed.s120_groups import add_data_auth

        from mes.modules.md.models import MdWorker

        wseq = s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == "Ttw04g")).one()
        add_data_auth(s, "등급", worker_seq=wseq, max_grade="통제기술")
    assert sorted(_nos(_q(login_as("tw04g"), ids["tp1"]))) == ["T040000007", "T040000008"]


def test_screen_permission(login_as, make_user, db, make_plant):  # 02 8.1: 폴더 권한이 없으면 403, 있으면 읽는다
    make_plant("TP1")
    make_user("tw04w", ["WORKER"])
    assert login_as("tw04w").get(f"{P}/def").status_code == 403
    make_user("tw04v", ["VIEWER"])  # VIEWER r(읽기). 전체 공장 읽기
    c = login_as("tw04v")
    assert c.get(f"{P}/def").status_code == 200
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP1")}}).status_code == 200


def test_jumps(admin, db, make_plant):  # 02 5.4 버튼: [작업실적](03-01), [작업지시목록](02-08)
    ids = _make(db, make_plant)
    rows = _q(admin, ids["plant"])["rows"]
    r = admin.post(f"{P}/jump/to_work_result", json={"rows": [rows[0]]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "03-01" and r.json()["cond"] == {"plant_seq": ids["plant"], "erp_wo_no": rows[0]["erp_wo_no"]}
    r = admin.post(f"{P}/jump/to_print", json={"rows": rows[:2]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "02-08"
    assert r.json()["cond"] == {"plant_seq": ids["plant"], "wo_nos": f"{rows[0]['erp_wo_no']},{rows[1]['erp_wo_no']}"}
    assert admin.post(f"{P}/jump/to_print", json={"rows": []}).status_code == 422
    assert admin.post(f"{P}/jump/to_work_result", json={"rows": []}).status_code == 422


def test_excel(admin, db, make_plant):  # 02 5.4 버튼 엑셀
    ids = _make(db, make_plant)
    r = admin.get(f"{P}/excel", params={"plant_seq": ids["plant"], "erp_wo_no": "T04"})
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
    values = [[c.value for c in row] for row in ws.iter_rows()]
    assert values[0][2] == "작업지시번호" and sum(1 for v in values[1:] if str(v[2]).startswith("T04")) >= 6
