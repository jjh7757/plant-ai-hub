"""01-03 대시보드 API (01 5.3절, 7.8절, 9.5절 `GET /api/v1/gw/dashboard`, 개요 10.3절): 사용자 카드의 건수, 전자결재 위젯, 바로가기, 본인 것만, 권한.

문서를 만드는 법은 `tests/ap/view_helpers.py`의 `build_demo`(개요 10.3절 A·B-1·B-2·C·D)다. 시연 기준일 D = 2027-01-18.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.ap.services import ap_box_counts, ap_counts
from gw.modules.sy.models import SyProgUseLog, SyProgram, SyShortcut, SyUserShortcut

from tests.ap.conftest import _ap_registered, ex  # noqa: F401  (가짜 04와 03 등록 — 03의 시험 도우미)
from tests.ap.view_helpers import BAE, D_DAY, JO, JUNG, KIM, build_demo, general_doc, real_view_check, uid  # noqa: F401
from tests.ap.api_helpers import as_emp

URL = "/api/v1/gw/dashboard"
WIDGET = {"doc_id", "status_badge", "title", "form_name", "drafter_label", "dept_name", "at", "via_delegate", "url"}


@pytest.fixture()
def demo(db, ex):  # noqa: F811
    return build_demo(db, ex)


def get(c, **params):
    r = c.get(URL, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def tab(d, box):
    return next(t for t in d["widget"]["tabs"] if t["box"] == box)


def test_10_3_demo_counts_on_d(db, login_as, demo):  # 개요 10.3: D에 김도윤은 결재대기 0·진행중 1, 조현우는 결재대기 1(7.8절 사용자 카드)
    with clock.freeze(D_DAY):
        kim = get(as_emp(login_as, KIM))
        jo = get(as_emp(login_as, JO))
        bae = get(as_emp(login_as, BAE))
    assert kim["counts"] == {"pending": 0, "progress": 1}
    assert jo["counts"] == {"pending": 1, "progress": 0}
    assert bae["counts"] == {"pending": 1, "progress": 0}  # 배성훈: 문서 D(결재보류)


def test_card_counts_equal_box_counts_7_8(db, login_as, demo):  # 7.8: 건수는 직접 세지 않고 03의 처리 결과 — 결재함 건수와 어긋나지 않는다
    with clock.freeze(D_DAY):
        for emp in (KIM, JO, BAE, JUNG):
            d = get(as_emp(login_as, emp))
            with db() as s:
                c, b = ap_counts(uid(s, emp), session=s), ap_box_counts(uid(s, emp), session=s)["counts"]
            assert d["counts"] == {"pending": c["pending"], "progress": c["progress_submitted"]}
            assert (d["counts"]["pending"], d["counts"]["progress"]) == (b["결재할문서"], b["진행상신"])


def test_widget_tabs_and_lines_5_3(db, login_as, demo):  # 5.3: 위젯 탭 `결재할 문서`·`진행`, 줄은 여덟 칸(+ 문서 주소). 김도윤의 진행 탭에는 문서 D
    with clock.freeze(D_DAY):
        kim = get(as_emp(login_as, KIM))
        jo = get(as_emp(login_as, JO))
    assert [(t["box"], t["name"]) for t in kim["widget"]["tabs"]] == [("결재할문서", "결재할 문서"), ("진행상신", "진행")]
    assert tab(kim, "결재할문서")["items"] == []
    (line,) = tab(kim, "진행상신")["items"]
    assert set(line) == WIDGET
    assert line["doc_id"] == demo["D"] and line["title"] == "2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영"
    assert line["status_badge"] == "결재보류" and line["drafter_label"].startswith("김도윤") and line["url"] == f"/approval/docs/{demo['D']}"
    (c_line,) = tab(jo, "결재할문서")["items"]  # 문서 C: 임수빈이 부재라 조현우에게 대결로 온 것도 `결재할 문서`에 센다(03이 판정)
    assert c_line["doc_id"] == demo["C"] and c_line["via_delegate"] is True and c_line["status_badge"] == "결재대기"
    assert c_line["form_name"] and c_line["dept_name"] and c_line["at"]


def test_widget_rows_limited_by_env_db_widget_rows(db, login_as, make_user):  # 3.4: `db.widget_rows`(5)줄까지. 건수는 줄 수에 걸리지 않는다
    from gw.core import env_set

    with db() as s:
        for i in range(7):
            general_doc(s, KIM, title=f"기안 {i}")
    jung = as_emp(login_as, JUNG)
    d = get(jung)
    assert d["counts"]["pending"] == 7 and len(tab(d, "결재할문서")["items"]) == 5 and d["widget"]["rows"] == 5
    with db() as s:
        env_set("db.widget_rows", "2", session=s)
    d = get(jung)
    assert d["counts"]["pending"] == 7 and len(tab(d, "결재할문서")["items"]) == 2
    kim = get(as_emp(login_as, KIM))
    assert kim["counts"]["progress"] == 7 and len(tab(kim, "진행상신")["items"]) == 2


def test_user_card_5_3(login_as, db):  # 5.3 사용자 카드: 사진 자리(이름 첫 글자), `이름 직급`, 부서
    d = get(as_emp(login_as, KIM))
    u = d["user"]
    assert u["name"] == "김도윤" and u["initial"] == "김" and u["label"] == f"김도윤 {u['rank']}" and u["emp_no"] == KIM
    assert u["dept_name"]
    assert d["refresh_sec"] == 60 and d["links"]["pending"] == "/approval/box/결재할문서" and d["links"]["progress"] == "/approval/box/진행상신"
    assert d["links"]["more"] == "/approval"


def test_shortcuts_system_and_selected_5_3(db, login_as, make_user):  # 5.3·3.6: 시스템 링크(모두) + 그 사람이 붙인 선택 링크. 선택 링크는 붙인 사람에게만
    me = make_user("t03me")
    other = make_user("t03ot")
    with db() as s:
        sel = code("1527", "선택", session=s)
        a = SyShortcut(kind=sel, label="경비처리", url="https://expense.example.local/", sort_order=10, new_tab_yn=True, use_yn=True)
        b = SyShortcut(kind=sel, label="지식", url="https://kb.example.local/", sort_order=11, new_tab_yn=False, use_yn=True)
        s.add_all([a, b])
        s.flush()
        s.add(SyUserShortcut(user_seq=me.user_seq, shortcut_seq=b.shortcut_seq, sort_order=1))
        s.add(SyUserShortcut(user_seq=me.user_seq, shortcut_seq=a.shortcut_seq, sort_order=2))
        seqs = (a.shortcut_seq, b.shortcut_seq)
    c = login_as("t03me")
    d = get(c)
    assert [(x["label"], x["kind"], x["removable"]) for x in d["shortcuts"]] == [
        ("ERP", "시스템", False), ("PMS", "시스템", False), ("MES", "시스템", False), ("지식", "선택", True), ("경비처리", "선택", True)]
    assert d["shortcuts"][0]["url"] == "https://erp.example.local/" and d["shortcuts"][3]["new_tab"] is False
    assert [x["label"] for x in get(login_as("t03ot"))["shortcuts"]] == ["ERP", "PMS", "MES"]
    with db() as s:  # 사용을 끈 선택 링크는 카드에서 빠진다
        s.get(SyShortcut, seqs[1]).use_yn = False
    assert [x["label"] for x in get(c)["shortcuts"] if x["kind"] == "선택"] == ["경비처리"]


def test_only_own_data_query_params_ignored(db, login_as, demo):  # 남의 것 접근: 사용자는 세션에서 얻는다 — 조현우가 `user_seq`·`emp_no`를 실어도 자기 것이다
    with clock.freeze(D_DAY):
        c = as_emp(login_as, JUNG)
        with db() as s:
            kim_seq = uid(s, KIM)
        mine = get(c)
        other = get(c, user_seq=kim_seq, emp_no=KIM)
        assert other == mine and other["user"]["emp_no"] == JUNG
        assert c.get("/api/v1/gw/dashboard/" + str(kim_seq)).status_code == 404


def test_permissions_all_staff_only(admin, client):  # 01-03은 `all_staff`: 로그인하지 않으면 401, 사원이 없는 설치 계정(gwadmin)은 403
    assert client.get(URL).status_code == 401
    assert admin.get(URL).status_code == 403


def test_dashboard_is_read_only_and_not_cached(login_as, client):  # 읽기 전용(POST·PUT은 없다), 개인 응답이라 캐시하지 않는다
    c = as_emp(login_as, KIM)
    assert c.post(URL, json={}).status_code in (404, 405)
    assert c.put(URL, json={}).status_code in (404, 405)
    r = c.get(URL)
    assert r.headers["Cache-Control"].startswith("no-store")


def test_program_use_log_7_16(db, login_as):  # 7.16: 조회는 프로그램 사용 기록에 남는다
    get(as_emp(login_as, KIM))
    with db() as s:
        seq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == "01-03")).one()
        logs = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.program_seq == seq)))
        assert len(logs) == 1 and logs[0].row_count == 1 and logs[0].user_seq
