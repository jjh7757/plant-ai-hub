"""05-09 납기·출하 일정, 05-10 납기·출하 관리, 05-11 조달·납기(프로젝트 안) (05 5.9~5.11절, 7.6·7.7절, 8.1~8.3절). 날짜는 오늘(`clock.today()`) 기준 상대값이다."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.mf import due, due_view as dv, services as mf
from pms.modules.mf import mat as mat_mod
from pms.modules.mf.models import MfNcr, MfUnit
from pms.modules.pj.models import PjProject, WbTask

from ..pj.pjkit import mk
from .mfkit import add_deliv_items, post_ship, ship_row, unit as mkunit
from .test_mat_alert import mkmat

L = "/api/v1/pms/mf"
P9, P10, P11 = f"{L}/05-09", f"{L}/05-10", f"{L}/05-11"


def q(c, base, cond=None):
    return c.post(f"{base}/query", json={"cond": cond or {}})


def sheet(r, name):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][name]["rows"]


def ship_ms(s, w, unit_key, due, fc_to):
    """STAGE `출하·납품` 아래 그 호기의 출하 마일스톤(공정 `출하`). 02 `unit_forecast`가 읽는 예상완료 `fc_to`를 직접 둔다."""
    root_task = s.scalars(select(WbTask).where(WbTask.pjt_seq == w["pjt"], WbTask.parent_seq.is_(None))).one()
    stg = s.scalars(select(WbTask).where(WbTask.pjt_seq == w["pjt"], WbTask.task_type_cd == code("2004", "STAGE"), WbTask.stage_seq.is_not(None),
                                         WbTask.parent_seq == root_task.task_seq)).all()
    from ..pj.pjkit import stage_seq_of

    want = stage_seq_of(s, "출하·납품")
    ship_stage = next((t for t in stg if t.stage_seq == want), None)
    if ship_stage is None:
        ship_stage = mk(s, w["pjt"], None, root_task, typ="STAGE", stage="출하·납품")
        ship_stage.is_leaf, ship_stage.disp_id = False, 6
    t = mk(s, w["pjt"], f"[{unit_key[-1]}호기] 출하", ship_stage, ms=True, proc="출하", unit_seq=w[unit_key], frm=due, to=due)
    t.fc_from = t.fc_to = fc_to
    s.flush()
    return t


@pytest.fixture()
def dworld(db, mfw, client, key):
    """1호기 납품(준수, T−10) · 2호기 위험(납기 T+30, 여유 −5, 최초 T+20) · 3호기 예정(납기 T+200, 여유 +12) · 4호기 미납품 지연(납기 T−5)."""
    T = clock.today()
    with db() as s:
        items = add_deliv_items(s, mfw, spare=True)
        p = s.get(PjProject, mfw["pjt"])
        u1, u2 = s.get(MfUnit, mfw["u1"]), s.get(MfUnit, mfw["u2"])
        u1.deliv_plan_date = u1.orig_deliv_date = T - timedelta(days=10)
        u2.deliv_plan_date, u2.orig_deliv_date = T + timedelta(days=30), T + timedelta(days=20)
        u3 = mkunit(s, p, "MFW-1-03", 3, due=T + timedelta(days=200))
        u4 = mkunit(s, p, "MFW-1-04", 4, due=T - timedelta(days=5))
        mfw["u3"], mfw["u4"] = u3.unit_seq, u4.unit_seq
        ship_ms(s, mfw, "u2", T + timedelta(days=30), T + timedelta(days=35))
        ship_ms(s, mfw, "u3", T + timedelta(days=200), T + timedelta(days=188))
        p.forecast_at = clock.now()
        mfw["items"] = items
    r = post_ship(client, key, [ship_row(inv_no="INV-1", unit_no="MFW-1-01", deliv_date=(T - timedelta(days=10)).isoformat())])
    assert r.json()["processed"] == 1, r.text
    with db() as s:
        due.judge_project(s, pjt_seq=mfw["pjt"], base_date=T, notify=False)
    mfw["T"] = T
    return mfw


def judges(rows):
    return {r["unit_text"]: r["due_judge"] for r in rows}


# ---------------------------------------------------------------- 05-09


def test_5_9_def(dworld, login_as):
    """# 05 5.9·8.1: 이름·메뉴 `MFG05`·타임라인이라 `custom`(`PmsDeliveryTimeline`)·조회조건·배지·왼쪽 표 열은 설계서 글자 그대로. 편집 버튼이 없다."""
    d = login_as("mfpm").get(f"{P9}/def").json()["def"]
    assert (d["name"], d["menu_cd"], d["kind"], d["component"]) == ("납기·출하 일정", "MFG05", "custom", "PmsDeliveryTimeline")
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["사업부", "프로젝트", "납품예정일", "납품예정일", "납기 판정", "미납품만", "내 프로젝트만"]
    assert next(f for f in d["cond"] if f["name"] == "only_open")["default"] is True
    assert [b["label"] for b in d["badges"]] == ["예정", "주의", "위험", "지연", "이번 달 납품 예정", "납품 완료(기간 안)"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == ["프로젝트", "프로젝트번호", "호기(설비)", "납품예정일", "예상 출하일", "출하 여유", "납기 판정", "모듈", "현재 STAGE", "출하 마일스톤"]
    assert d["actions"] == [] and {j["id"] for j in d["jumps"]} == {"open_unit", "open_task"}


def test_5_9_rows_badges_head(dworld, login_as):
    """# 05 5.9·7.6: 왼쪽 표 = 호기별 납품예정일·예상 출하일·출하 여유(+n/−n일)·납기 판정(매일 배치 값). 미납품만(기본 켬)이면 납품한 호기는 빠진다. 배지는 판정별 미납품 호기 수. 머리에 두 계산 시각."""
    w, T = dworld, dworld["T"]
    pm = login_as("mfpm")
    r = q(pm, P9, {"only_open": True})
    rs = sheet(r, "units")
    assert judges(rs) == {"2호기": "위험", "3호기": "예정", "4호기": "지연"}
    u2 = next(x for x in rs if x["unit_text"] == "2호기")
    assert (u2["pjt_no"], u2["deliv_plan_date"], u2["fc_ship_date"], u2["float_text"], u2["float_days"]) == ("MFW-1", (T + timedelta(days=30)).isoformat(), (T + timedelta(days=35)).isoformat(), "-5일", -5)
    assert next(x for x in rs if x["unit_text"] == "3호기")["float_text"] == "+12일" and next(x for x in rs if x["unit_text"] == "4호기")["ship_ms_text"] == "출하 마일스톤 없음"
    assert u2["module_text"] == "0/1" and u2["ship_ms_text"].endswith("[2호기] 출하")
    month = sum(1 for d in (T + timedelta(days=30), T - timedelta(days=5)) if (d.year, d.month) == (T.year, T.month))
    assert r.json()["badges"] == {"plan": 1, "caution": 0, "risk": 1, "delay": 1, "month": month, "done": 1}
    h = r.json()["head"]
    assert h["today"] == T.isoformat() and h["forecast_at"] and h["judged_at"] and h["range_from"] < T.isoformat() < h["range_to"]
    assert judges(sheet(q(pm, P9, {"only_open": False}), "units")) == {"1호기": "준수", "2호기": "위험", "3호기": "예정", "4호기": "지연"}


def test_5_9_filters_and_cards(dworld, login_as):
    """# 05 5.9 조회조건: 납기 판정·납품예정일 기간·프로젝트·내 프로젝트만·카드(이번 달 납품 예정·납품 완료)."""
    w, T = dworld, dworld["T"]
    pm = login_as("mfpm")
    base = {"only_open": False}
    assert judges(sheet(q(pm, P9, {**base, "judge_cd": code("5008", "위험")}), "units")) == {"2호기": "위험"}
    assert judges(sheet(q(pm, P9, {**base, "due_to": (T + timedelta(days=100)).isoformat()}), "units")) == {"1호기": "준수", "2호기": "위험", "4호기": "지연"}
    assert judges(sheet(q(pm, P9, {**base, "due_from": (T + timedelta(days=100)).isoformat()}), "units")) == {"3호기": "예정"}
    assert judges(sheet(q(pm, P9, {"only_open": False, "card": "done"}), "units")) == {"1호기": "준수"}
    assert judges(sheet(q(pm, P9, {"only_open": True, "card": "month"}), "units")) == {k: v for k, v in {"2호기": "위험", "4호기": "지연"}.items()
                                                                                     if (((T + timedelta(days=30)) if k == "2호기" else (T - timedelta(days=5))).month == T.month and
                                                                                         ((T + timedelta(days=30)) if k == "2호기" else (T - timedelta(days=5))).year == T.year)}
    assert len(sheet(q(pm, P9, {**base, "pjt_seq": w["pjt"], "mine_only": True}), "units")) == 4
    assert sheet(q(login_as("mfout"), P9, base), "units") == []
    assert sheet(q(login_as("mfout"), P9, {**base, "mine_only": True}), "units") == []
    assert q(pm, P9, {"due_from": "2027-02-01", "due_to": "2027-01-01"}).status_code == 422


def test_5_9_timeline_marks(dworld, login_as):
    """# 05 5.9 오른쪽 타임라인: 출하·납품 STAGE의 그 호기 작업 막대(계획·예상), `납기 MM-DD`(최초와 다르면 최초 표식), ◆ 예상 출하일(위험 빨강), 게이트 표식 `GR4`·`GR6`, ✔ 납품일."""
    w, T = dworld, dworld["T"]
    tl = sheet(q(login_as("mfpm"), P9, {"only_open": False}), "timeline")
    by = lambda unit, kind: [x for x in tl if x["unit_seq"] == w[unit] and x["row_kind"] == kind]
    due2 = T + timedelta(days=30)
    assert [x["label"] for x in by("u2", "due")] == [f"납기 {due2:%m-%d}"] and [x["label"] for x in by("u2", "orig_due")] == [f"최초 {T + timedelta(days=20):%m-%d}"]
    f = by("u2", "forecast")[0]
    assert (f["at"], f["tone"], f["state"]) == ((T + timedelta(days=35)).isoformat(), "red", "위험") and "-5일" in f["label"]
    bar = by("u2", "bar")[0]
    assert bar["is_milestone"] is True and bar["fc_to"] == (T + timedelta(days=35)).isoformat() and bar["label"].endswith("[2호기] 출하") and bar["task_seq"]
    assert {(x["label"], x["state"]) for x in by("u2", "gate")} == {("GR4", "대기"), ("GR6", "대기")}
    assert by("u3", "forecast")[0]["tone"] == "gray" and by("u3", "orig_due") == []
    assert [(x["label"], x["tone"]) for x in by("u1", "deliv")] == [(f"✔ {T - timedelta(days=10):%m-%d}", "green")] and by("u1", "forecast") == []
    assert by("u4", "bar") == [] and [x["tone"] for x in by("u4", "forecast")] == []


def test_5_9_jumps_and_permissions(dworld, login_as, make_user):
    """# 05 5.9 규칙 ②: 줄을 누르면 05-02, 막대를 누르면 02의 작업 상세. 협력업체·프로젝트 밖은 403."""
    w = dworld
    pm = login_as("mfpm")
    assert pm.post(f"{P9}/jump/open_unit", json={"rows": [{"unit_seq": w["u2"], "pjt_seq": w["pjt"]}]}).json() == {"program_id": "05-02", "key": {"unit_seq": w["u2"]}}
    assert pm.post(f"{P9}/jump/open_task", json={"rows": [{"task_seq": 5, "pjt_seq": w["pjt"]}]}).json() == {"program_id": "02-07", "key": {"task_seq": 5}}
    assert pm.post(f"{P9}/jump/open_unit", json={"rows": []}).status_code == 422
    assert login_as("mfout").post(f"{P9}/jump/open_unit", json={"rows": [{"unit_seq": w["u2"], "pjt_seq": w["pjt"]}]}).status_code == 403
    assert q(login_as("mfout"), P9, {"pjt_seq": w["pjt"]}).status_code == 403
    make_user("mfpartner4", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner4"), P9).status_code == 403


# ---------------------------------------------------------------- 05-10


def test_5_10_def(dworld, login_as):
    """# 05 5.10·8.1: 이름·메뉴 `MFG06`·조회조건·탭(`추이`는 2차라 없다)·세 표의 열 이름은 설계서 글자 그대로."""
    d = login_as("mfpm").get(f"{P10}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("납기·출하 관리", "MFG06")
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["사업부", "프로젝트", "매출처", "기준 기간", "기준 기간", "기준 납기", "납기 판정"]
    assert [t["label"] for t in d["tabs"]] == ["호기별 출하", "납품품목", "출하 실적"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["units"] == ["프로젝트", "프로젝트번호", "매출처", "호기(설비)", "최초 납품예정일", "현재 납품예정일", "기준 납기", "예상 출하일", "납품일", "차이 일수", "납기 판정", "준수율 셈 대상", "거래명세서번호"]
    assert cols["deliv"] == ["프로젝트", "프로젝트번호", "호기", "납품구분", "품번", "품명", "규격", "단위", "납품수량", "기납품수량", "잔량", "납품예정일", "마지막 납품일", "매출대상외"]
    assert cols["ship"] == ["수신일시", "거래명세서번호", "행", "구분", "납품일", "프로젝트", "프로젝트번호", "호기", "납품품목", "수량"]
    assert [b["label"] for b in d["badges"]] == ["납품 완료 호기", "미납품 지연 호기", "납기 위험 호기", "납기 주의 호기", "이번 달 납품 예정 호기"]
    assert [h["label"] for h in d["head"]["fields"] if not h.get("hidden")] == ["납기 준수율", "납품 완료 호기", "미납품 지연 호기 수", "납기 위험 호기", "납기 주의 호기", "이번 달 납품 예정 호기"]


def test_5_10_cards_use_otd_rate(dworld, login_as, db):
    """# 05 5.10 규칙 ①·7.7: 준수율 카드는 `otd_rate`와 같은 숫자다(06 대시보드와 같은 처리). 기본 기간 = 최근 12개월(11개월 전 1일 ~ 오늘). 1호기 준수 + 4호기 미납품 지연 → 50.0%, 목표 85% 대비 −35.0%p."""
    w, T = dworld, dworld["T"]
    r = q(login_as("mfpm"), P10)
    h = r.json()["head"]
    assert (h["target_cnt"], h["ok_cnt"], h["late_cnt"], h["unshipped_late_cnt"], h["otd_rate"], h["otd_target"], h["otd_diff"]) == (2, 1, 0, 1, 50.0, 85, -35.0)
    assert h["otd_text"] == "50.0% (목표 85% 대비 -35.0%p)"
    assert (h["done_cnt"], h["delay_cnt"], h["risk_cnt"], h["caution_cnt"]) == (1, 1, 1, 0) and h["base_to"] == T.isoformat()
    assert h["base_from"] == dv.default_otd_period(T)[0].isoformat() and h["base_from"].endswith("-01")           # 11개월 전 1일
    with db() as s_:
        same = mf.otd_rate(s_, date_from=dv.default_otd_period(T)[0], date_to=T, base_date=T, pjt_seqs=[w["pjt"]])
    assert (same["target_cnt"], same["ok_cnt"], same["rate"]) == (h["target_cnt"], h["ok_cnt"], h["otd_rate"])
    assert r.json()["badges"] == {"done": 1, "delay": 1, "risk": 1, "caution": 0, "month": h["month_cnt"]}


def test_5_10_units_tab_counted_and_diff(dworld, login_as):
    """# 05 5.10 `호기별 출하`·규칙 ①: 기준 납기가 기간 안인 호기(1호기 납품 준수, 4호기 미납품 지연). `준수율 셈 대상` ○/—, 차이 일수(납품일 − 기준 납기, 미납품이면 −출하 여유), 거래명세서번호."""
    w, T = dworld, dworld["T"]
    rs = sheet(q(login_as("mfpm"), P10), "units")
    assert {x["unit_text"]: (x["counted"], x["due_judge"], x["diff_days"], x["deliv_inv_no"]) for x in rs} == {"1호기": ("○", "준수", 0, "INV-1"), "4호기": ("○", "지연", None, None)}
    u1 = next(x for x in rs if x["unit_text"] == "1호기")
    assert (u1["base_due_date"], u1["deliv_date"]) == ((T - timedelta(days=10)).isoformat(), (T - timedelta(days=10)).isoformat())
    risk = sheet(q(login_as("mfpm"), P10, {"card": "risk"}), "units")                      # 카드는 지금 상태: 기간과 상관없이
    assert [(x["unit_text"], x["counted"], x["diff_days"]) for x in risk] == [("2호기", "—", 5)]
    assert [x["unit_text"] for x in sheet(q(login_as("mfpm"), P10, {"card": "delay"}), "units")] == ["4호기"]
    assert [x["unit_text"] for x in sheet(q(login_as("mfpm"), P10, {"card": "done"}), "units")] == ["1호기"]
    assert sheet(q(login_as("mfpm"), P10, {"card": "caution"}), "units") == []
    assert [x["unit_text"] for x in sheet(q(login_as("mfpm"), P10, {"judge_cd": code("5008", "준수")}), "units")] == ["1호기"]


def test_5_10_period_and_base_conditions(dworld, login_as):
    """# 05 5.10 조회조건·7.7: 기준 기간을 좁히면 대상이 바뀌고(4호기만), 기준 납기 `최초`로 바꾸면 그 값으로 센다. 기간이 거꾸로면 422."""
    w, T = dworld, dworld["T"]
    pm = login_as("mfpm")
    r = q(pm, P10, {"base_from": (T - timedelta(days=7)).isoformat(), "base_to": T.isoformat()})
    h = r.json()["head"]
    assert (h["target_cnt"], h["ok_cnt"], h["unshipped_late_cnt"], h["otd_rate"]) == (1, 0, 1, 0.0) and [x["unit_text"] for x in sheet(r, "units")] == ["4호기"]
    o = q(pm, P10, {"due_base": "최초", "base_from": (T + timedelta(days=15)).isoformat(), "base_to": (T + timedelta(days=25)).isoformat()})
    assert o.json()["head"]["due_base"] == "최초"
    assert q(pm, P10, {"base_from": T.isoformat(), "base_to": (T - timedelta(days=1)).isoformat()}).status_code == 422
    assert q(pm, P10, {"cust_q": "없는매출처"}).json()["head"]["otd_text"].startswith("—")


def test_5_10_deliv_and_ship_tabs(dworld, login_as, client, key):
    """# 05 5.10 `납품품목`·`출하 실적`·규칙 ②③: 납품품목(잔량 = 납품수량 − 기납품수량)과 IF-PMS-09 수신 기록 전체. 출고취소는 빨간 줄(`is_cancel`)로 남는다."""
    w, T = dworld, dworld["T"]
    pm = login_as("mfpm")
    r = q(pm, P10)
    dl = sheet(r, "deliv")
    assert [(x["erp_unit_no"], x["item_no"], x["qty"], x["delivered_qty"], x["remain_qty"]) for x in dl] == [
        ("MFW-1-01", "MFW-1-01", "1", "1", "0"), ("MFW-1-02", "MFW-1-02", "1", "0", "1"), ("MFW-1-02", "SPARE-01", "10", "0", "10")]
    assert dl[0]["last_deliv_date"] == (T - timedelta(days=10)).isoformat() and dl[2]["non_sales_yn"] is False
    post_ship(client, key, [ship_row(inv_no="INV-1", seq=2, kind="출고취소", deliv_date=T.isoformat())])
    sh = sheet(q(pm, P10), "ship")
    assert [(x["inv_no"], x["ship_kind"], x["is_cancel"], x["erp_unit_no"], x["qty"]) for x in sh] == [("INV-1", "출고취소", True, "MFW-1-01", "1"), ("INV-1", "출고", False, "MFW-1-01", "1")]
    assert sheet(q(pm, P10, {"card": "risk"}), "deliv")[0]["erp_unit_no"] == "MFW-1-02" and len(sheet(q(pm, P10, {"card": "risk"}), "deliv")) == 2      # 카드에 걸린 호기의 품목만


def test_5_10_permissions_and_jump(dworld, login_as, make_user):
    """# 05 8.1·8.2: 보이는 프로젝트만(없으면 빈 카드 `—`), 프로젝트를 정하면 `MF_VIEW`, 협력업체 403. 줄을 두 번 누르면 05-02."""
    w = dworld
    r = q(login_as("mfout"), P10)
    assert r.status_code == 200 and r.json()["head"]["otd_text"].startswith("—") and sheet(r, "units") == [] and sheet(r, "ship") == []
    assert q(login_as("mfout"), P10, {"pjt_seq": w["pjt"]}).status_code == 403
    make_user("mfpartner5", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner5"), P10).status_code == 403
    assert login_as("mfpm").post(f"{P10}/jump/open_unit", json={"rows": [{"unit_seq": w["u1"], "pjt_seq": w["pjt"]}]}).json()["program_id"] == "05-02"
    assert login_as("mfout").post(f"{P10}/jump/open_unit", json={"rows": [{"unit_seq": w["u1"], "pjt_seq": w["pjt"]}]}).status_code == 403


# ---------------------------------------------------------------- 05-11


def test_5_11_def_and_required_project(dworld, login_as, make_user):
    """# 05 5.11·8.1: 프로젝트 안 메뉴 `PIN13`, 탭 `조달 현황`·`납기·출하`, 프로젝트가 필수 조건. 못 보는 프로젝트·협력업체는 403."""
    pm = login_as("mfpm")
    d = pm.get(f"{P11}/def").json()["def"]
    assert (d["name"], d["menu_cd"], [t["label"] for t in d["tabs"]]) == ("조달·납기", "PIN13", ["조달 현황", "납기·출하"])
    assert next(f for f in d["cond"] if f["name"] == "pjt_seq")["required"] is True
    assert {a["id"] for a in d["actions"]} == {"link", "unlink", "ack"} and [b["label"] for b in d["badges"]] == ["경고", "주의", "확인함", "정상", "미연결", "전체"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["프로젝트", "호기 수", "납품 완료 호기", "가장 가까운 납품예정일", "납기 주의 호기", "납기 위험 호기", "납기 지연 호기", "경고 자재 수", "미결 NCR 수"]
    assert q(pm, P11).status_code == 422
    assert q(login_as("mfout"), P11, {"pjt_seq": dworld["pjt"]}).status_code == 403
    make_user("mfpartner6", ["PARTNER"], kind="협력업체")
    assert q(login_as("mfpartner6"), P11, {"pjt_seq": dworld["pjt"]}).status_code == 403


def test_5_11_summary_and_tabs(dworld, login_as, db):
    """# 05 5.11: 머리 요약(호기 수·납품 완료·가장 가까운 납품예정일 D-n·주의·위험 호기·경고 자재 수·미결 NCR 수)과 두 탭의 표를 그 프로젝트로 고정해 준다."""
    w, T = dworld, dworld["T"]
    with db() as s:
        m = mkmat(s, w, 7, erp_delay_days=4)
        from pms.modules.mf import mat_alert

        mat_alert.compute(s, pjt_seq=w["pjt"], base_date=T)
        s.add(MfNcr(pjt_seq=w["pjt"], ncr_no="NCR-11", link_src="N", is_open=True, sec_grade=code("1008", "사내"), data_origin=code("1009", "자사")))
    r = q(login_as("mfpm"), P11, {"pjt_seq": w["pjt"], "hide_done": True})
    assert r.status_code == 200, r.text
    h = r.json()["head"]
    assert (h["pjt_name"], h["unit_cnt"], h["shipped_cnt"], h["next_due_days"], h["next_due_text"], h["caution_cnt"], h["risk_cnt"], h["delay_cnt"], h["mat_alert_cnt"], h["ncr_cnt"]) == (
        "청솔복합 2단계 HRSG 제작", 4, 1, -5, f"{T - timedelta(days=5):%Y-%m-%d} (D+5)", 0, 1, 1, 1, 1)
    assert [x["item_name"] for x in sheet(r, "mats")] == ["고압 헤더 가공품"] and r.json()["badges"]["alert"] == 1
    assert {x["row_kind"] for x in sheet(r, "timeline")} >= {"due", "forecast", "bar", "gate", "deliv"}
    assert {x["unit_text"] for x in sheet(r, "units")} == {"1호기", "4호기"} and len(sheet(r, "deliv")) == 3
    assert r.json()["badges"] == {"alert": 1, "caution": 0, "acked": 0, "normal": 0, "unlinked": 1, "all": 1}


def test_5_11_actions_and_jumps(dworld, login_as, db):
    """# 05 5.11·5.7·8.3: 이 화면에서도 `작업 연결`·`연결 풀기`·`경고 확인`을 같은 규칙(`MF_LINK` + 행 조건)으로 한다. 줄 두 번 누름은 05-08·05-02."""
    from .mfkit import add_procure

    w, T = dworld, dworld["T"]
    with db() as s:
        pr = add_procure(s, w)
        m = mkmat(s, w, 7, erp_delay_days=4)
        w.update(pr)
        w["mat"] = m.mat_seq
    rows = [{"mat_seq": w["mat"], "pjt_seq": w["pjt"]}]
    assert login_as("mfqa").post(f"{P11}/actions/link", json={"rows": rows, "params": {"use_task_seq": w["use_seq"]}}).status_code == 403
    assert login_as("mfdev").post(f"{P11}/actions/link", json={"rows": rows, "params": {"use_task_seq": w["use_seq"]}}).status_code == 200
    assert login_as("mfpm").post(f"{P11}/actions/ack", json={"rows": rows, "params": {"memo": "확인함"}}).status_code == 200
    assert login_as("mfpm").post(f"{P11}/actions/unlink", json={"rows": rows}).status_code == 200
    pm = login_as("mfpm")
    assert pm.post(f"{P11}/jump/open_mat", json={"rows": rows}).json() == {"program_id": "05-08", "key": {"mat_seq": w["mat"]}}
    assert pm.post(f"{P11}/jump/open_unit", json={"rows": [{"unit_seq": w["u1"], "pjt_seq": w["pjt"]}]}).json()["program_id"] == "05-02"
    assert login_as("mfout").post(f"{P11}/jump/open_mat", json={"rows": rows}).status_code == 403


def test_4_2_unit_head_shows_delivery_state(dworld, login_as):
    """# 05 4.2·5.2: 호기 상세·트리의 호기 줄에 출하 상태·납기 판정이 채워져 보인다(출고 수신·매일 배치가 `mf_unit`을 채우면 05-01·05-02에 저절로 보인다). 납품한 호기는 납품일·거래명세서번호."""
    w, T = dworld, dworld["T"]
    pm = login_as("mfpm")
    h1 = pm.post(f"{L}/05-02/query", json={"cond": {}, "key": {"unit_seq": w["u1"]}}).json()["head"]
    assert (h1["ship_status"], h1["due_judge"], h1["deliv_date"], h1["deliv_inv_no"]) == ("납품", "준수", (T - timedelta(days=10)).isoformat(), "INV-1")
    h2 = pm.post(f"{L}/05-02/query", json={"cond": {}, "key": {"unit_seq": w["u2"]}}).json()["head"]
    assert (h2["ship_status"], h2["due_judge"], h2["float_days"], h2["fc_ship_date"], h2["judged_at"] is not None) == ("미납품", "위험", -5, (T + timedelta(days=35)).isoformat(), True)
    ship = pm.post(f"{L}/05-02/query", json={"cond": {}, "key": {"unit_seq": w["u1"]}}).json()["sheets"]["ship"]["rows"]
    assert [(x["inv_no"], x["ship_kind"]) for x in ship] == [("INV-1", "출고")]
    tree = pm.post(f"{L}/05-01/query", json={"cond": {"pjt_seq": w["pjt"]}}).json()["sheets"]["tree"]["rows"]
    units = {x["unit_text"] if "unit_text" in x else x["tree_name"].strip(): (x["ship_status"], x["due_judge"]) for x in tree if x["node_kind"] == "호기"}
    assert {v for v in units.values()} >= {("납품", "준수"), ("미납품", "위험")}
