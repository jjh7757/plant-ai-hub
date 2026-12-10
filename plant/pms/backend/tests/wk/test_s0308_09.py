"""03 화면 03-08 지연 관리·03-09 Catch-Up Plan 창·03-03 Over-run 등록 창(03-01·03-07·03-08의 입력 창) (5.3·5.8·5.9절, 8.1·8.2절), 그리고 4.6절 지연 시연 사례 전체 흐름.

작업 A = `4.5.3` 용접(담당 `mem`), RT = `4.5.4`. PM `pm`(김도윤), PMO `pmo`(정민아). 로그인은 시각을 고정한 안에서 한다(세션이 기준일 뒤로 만료되지 않게).
"""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj.models import PjProject, WbTask
from pms.modules.wk import catchup, overrun
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkCatchup, WkCatchupTask, WkOverrun, WkOverrunRef

from .cukit import REG_AT, items, make_world, task

A_NEW = ("2026-12-21", "2027-02-25")
RT_NEW = ("2027-02-28", "2027-03-01")
CAUSE_TEXT = "고압 헤더 가공품이 01-22에야 들어와 헤더 취부가 18일 늦음. RT 불합격 보수 3일"


def ov_params(**kw):
    """03-03 입력 창의 값. 코드 칸은 화면 틀이 코드값(7자리)을 보낸다."""
    return {"overrun_days": 21, "cause_cd": code("3060", "자재 입고 지연"), "cause_text": CAUSE_TEXT, **kw}


def url(pid, what="query"):
    return f"/api/v1/pms/wk/{pid}/{what}"


def q(c, pid, cond=None, key=None):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    return c.post(url(pid), json=body)


def act(c, pid, action, *, key=None, rows=None, params=None):
    return c.post(url(pid, f"actions/{action}"), json={"key": key, "rows": rows or [], "params": params or {}})


def sheet(r, sid):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sid]["rows"]


@pytest.fixture()
def world(db, make_user, login_as, monkeypatch):
    w = make_world(db, make_user, monkeypatch, "WKS")
    with clock.freeze(REG_AT):
        w.c = {k: login_as(f"wks_{s}") for k, s in (("pm", "pm"), ("mem", "mem"), ("other", "oth"), ("out", "out"), ("partner", "par"), ("pmo", "pmo"))}
        yield w


def reg_db(db, w, days=21, **kw):
    with db() as s:
        o = overrun.register(s, task_seq=w.a, user_seq=w.mem, days=days, cause="자재 입고 지연", cause_text="x", **kw)
        return o.overrun_seq


def cond(w):
    return {"pjt_seq": w.pjt}


# ---------------------------------------------------------------- 03-08 정의·조회


def test_5_8_definition_matches_design(world):
    """# 03 5.8 정의: 메뉴 `PIN14`·프로젝트 필수 조건·지표 카드·탭 넷(지연 작업·Over-run·원인·Catch-Up Plan, 진척 추이)·버튼. 항목 이름은 설계서 글자 그대로."""
    d = world.c["pm"].get(url("03-08", "def")).json()["def"]
    assert d["name"] == "지연 관리" and d["menu_cd"] == "PIN14"
    assert [(f["name"], f["required"]) for f in d["cond"] if not f.get("hidden")] == [("pjt_seq", True)]
    labels = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert labels == ["프로젝트", "프로젝트 지연 판정", "기준선 대비", "계획 진척률 (기준선)", "실적 진척률", "현재 계획 기준", "예상 완료 · 납기 여유", "지연 작업", "Over-run", "Catch-Up Plan"]
    assert [t["label"] for t in d["tabs"]][:4] == ["지연 작업", "Over-run", "원인 (NCR·조달)", "Catch-Up Plan"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["delay"] == ["작업ID", "작업", "모듈", "호기", "담당자", "계획 시작", "계획 완료", "실적 시작", "완료율", "계획 진척률", "상태", "작업상태", "지연 구분", "지연일수",
                             "예상 완료(02)", "여유(02)", "원인(05)", "지연 이슈", "열린 Over-run", "Catch-Up"]
    assert cols["overrun"] == ["등록일", "작업", "등록자", "현재 계획완료(등록 시)", "추가 필요 기간", "예상 완료일", "원인 구분", "원인 내용", "관련 근거", "상태", "PM 알림일",
                               "확인자", "확인일", "확인 의견", "Catch-Up"]
    assert cols["ncr"] == ["번호", "작업", "호기", "공정", "처리 유형", "상태", "조치 부서", "경과일수", "연결된 Over-run"]
    assert cols["mat"] == ["품명", "호기", "진행 단계", "최초 납품예정일", "현재 납품예정일", "ERP 지연 일수", "최근 발주번호", "경고 종류", "소요 작업", "연결된 Over-run"]
    assert cols["catchup"] == ["번호", "제목", "만회 방안", "대상 작업 수", "만회 목표일", "납기 영향", "상태", "승인자", "승인일", "계획 반영(변경계획)", "조치(완료/전체, 기한 지남)", "결과"]
    assert [a["label"] for a in d["actions"]] == ["Over-run 등록", "Over-run 등록 취소", "Over-run 확인", "Catch-Up Plan 등록"]


def test_5_8_query_cards_and_tables(db, world):
    """# 03 5.8 지표 카드와 탭 표: 판정·진척률·예상 완료/납기 여유(02)·지연 작업·Over-run(열림·2주 이상·미확인)·Catch-Up. 지연 작업 기본은 `상태 지연 또는 지연진행 또는 열린 Over-run`."""
    w = world
    oid = reg_db(db, w)
    with db() as s:
        wk.wk_rejudge(s, pjt_seq=w.pjt)
    r = q(w.c["pm"], "03-08", cond(w))
    assert r.status_code == 200, r.text
    h = r.json()["head"]
    assert h["pjt_name"] == "시험 WKS-001" and h["overrun_text"] == "열림 1 (2주 이상 1, 미확인 1)" and h["catchup_text"] == "진행 0 / 기한 지남 0"
    assert h["delay_text"].startswith("지연 1 (착수지연 1 / 완료지연 0) · 지연진행 ") and h["is_pm"] is True
    assert "2027-03-14" in h["fc_text"] and "BL00 대비" in h["fc_text"] and "최소 여유 7호기 +3일" not in h["fc_text"] and "+3일" in h["fc_text"]  # 02 예상 출하 03-14, 납품예정일 03-17
    got = {x["disp_id"]: x for x in sheet(r, "delay")}
    assert set(got) == {"4.5.2", "4.5.3"}  # 조립(착수지연)과 Over-run이 있는 용접. 정상 작업은 빠진다
    a = got["4.5.3"]
    assert a["task_name"] == "고압 모듈 용접" and a["owner_name"] == "박서준" and code_name(a["work_status_cd"]) == "지연진행" and a["fc_to"] == "2027-03-08"
    assert a["overrun_text"] == "+21일 (03-08, 등록)" and code_name(got["4.5.2"]["delay_type_cd"]) == "착수지연" and got["4.5.2"]["delay_days"] == 8
    ov = sheet(r, "overrun")
    assert [(x["overrun_seq"], x["task_name"], x["reg_name"], x["overrun_days"], x["expect_finish"], code_name(x["status_cd"])) for x in ov] == [
        (oid, "고압 모듈 용접", "박서준", 21, "2027-03-08", "등록")]
    assert ov[0]["pjt_seq"] == w.pjt and ov[0]["alerted_at"].startswith("2027-01-12")  # 엑셀 검사용 pjt_seq, PM 알림일


def test_5_8_card_filters_the_tabs(db, world):
    """# 03 5.8 카드를 누르면 아래 탭이 그 조건으로 걸러진다(`card`): 지연(상태 지연만)·지연진행·Over-run 2주 이상·미확인."""
    w = world
    reg_db(db, w)
    with db() as s:
        wk.wk_rejudge(s, pjt_seq=w.pjt)
    c = w.c["pm"]
    assert [x["disp_id"] for x in sheet(q(c, "03-08", {**cond(w), "card": "delay"}), "delay")] == ["4.5.2"]
    assert [x["disp_id"] for x in sheet(q(c, "03-08", {**cond(w), "card": "overrun"}), "delay")] == ["4.5.3"]
    assert len(sheet(q(c, "03-08", {**cond(w), "card": "overrun_2w"}), "overrun")) == 1
    assert sheet(q(c, "03-08", {**cond(w), "card": "catchup"}), "catchup") == []
    with db() as s:
        overrun.confirm(s, overrun_seq=s.scalars(select(WkOverrun.overrun_seq).where(WkOverrun.pjt_seq == w.pjt)).first(), user_seq=w.pm)
    assert sheet(q(c, "03-08", {**cond(w), "card": "overrun_unconf"}), "overrun") == []


def test_5_8_cause_tab_reads_05_and_marks_linked_overruns(db, world):
    """# 03 5.8 원인 탭: 05 `list_ncr`·`list_mat`의 그 프로젝트 행(번호·작업·처리 유형·상태 …)과 연결된 Over-run. 05가 비어 있으면 빈 표."""
    w = world
    assert sheet(q(w.c["pm"], "03-08", cond(w)), "ncr") == [] and sheet(q(w.c["pm"], "03-08", cond(w)), "mat") == []
    with db() as s:
        akey = task(s, w.a).task_key
    w.fx.ncr_rows.append({"ncr_seq": 9, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031", "content": "RT 불합격 보수", "task_key": akey, "unit_seq": 2, "proc_name": "RT",
                          "disp_kind": "보수", "status": "접수", "age_days": 1, "action_dept_seq": None})
    w.fx.mat_rows.append({"mat_seq": 4, "pjt_seq": w.pjt, "item_name": "고압 헤더 가공품", "unit_seq": 2, "stage": "발주", "orig_due_date": date(2026, 12, 28),
                          "cur_due_date": date(2027, 1, 22), "erp_delay_days": 25, "last_po_no": "PO-1", "alert_kind": "제작 영향", "use_task_key": akey})
    reg_db(db, w, refs=[{"ref_type": "NCR", "ref_seq": 9, "ref_label": "NCR-2027-0031 RT 불합격 보수"}, {"ref_type": "조달", "ref_seq": 4}])
    r = q(w.c["pm"], "03-08", cond(w))
    ncr, mat = sheet(r, "ncr")[0], sheet(r, "mat")[0]
    assert (ncr["ncr_no"], ncr["task_name"], ncr["disp_kind"], ncr["overrun_text"]) == ("NCR-2027-0031", "고압 모듈 용접", "보수", "+21일")
    assert (mat["item_name"], mat["cur_due_date"], mat["alert_kind"], mat["use_task_name"], mat["overrun_text"]) == ("고압 헤더 가공품", "2027-01-22", "제작 영향", "고압 모듈 용접", "+21일")
    ov = sheet(r, "overrun")[0]
    assert ov["ref_text"] == "NCR-2027-0031 RT 불합격 보수, 고압 헤더 가공품"  # 조달 문구는 05 `list_mat`에서 읽었다


@pytest.mark.parametrize("who", ["partner", "out"])
def test_8_1_partner_and_outsiders_cannot_open_delay_screens(db, world, who):
    """# 03 8.1 협력업체에게는 지연 관리·Catch-Up이 없다(01 8.1절 `PARTNER`는 `PIN14` 없음). 볼 수 없는 프로젝트도 403."""
    w = world
    c = w.c[who]
    assert q(c, "03-08", cond(w)).status_code == 403
    assert q(c, "03-09", cond(w)).status_code == 403


def test_8_2_members_and_pmo_can_read_but_buttons_are_pm_only(db, world):
    """# 03 8.2 지연 관리 보기는 읽을 수 있는 모든 역할(PJ 팀원·PMO)에게 열린다. 버튼은 해당 역할만."""
    w = world
    for who in ("mem", "other", "pmo", "pm"):
        assert q(w.c[who], "03-08", cond(w)).status_code == 200, who
    assert q(w.c["mem"], "03-08", cond(w)).json()["head"]["is_pm"] is False


# ---------------------------------------------------------------- 03-03 Over-run 등록 창 (입력 창)


def test_5_3_register_from_03_01_03_07_and_03_08(db, world):
    """# 03 5.3 `Over-run 등록` 입력 창: 03-01(고른 줄)·03-07(문서)·03-08(고른 줄)에서 같은 처리가 돈다. 응답에 등록 결과와 PM 알림 여부."""
    w = world
    with db() as s:
        key_b = task(s, w.b).task_key
    r = act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.a}], params=ov_params())
    assert r.status_code == 200, r.text
    assert r.json()["result"]["overrun_days"] == 21 and r.json()["result"]["alerted"] is True and "PM에게 알렸습니다" in r.json()["message"]
    r = act(w.c["mem"], "03-07", "overrun", key={"task_seq": w.a}, params=ov_params(overrun_days=10))  # 대체
    assert r.status_code == 200 and r.json()["result"]["alerted"] is False
    with db() as s:
        task(s, w.b).plan_to = date(2027, 1, 10)  # 계획완료일이 이미 지난 작업(기준일 01-12)
    r = act(w.c["mem"], "03-08", "overrun", rows=[{"task_seq": w.b}], params=ov_params(overrun_days=None, expect_finish="2027-01-17"))
    assert r.status_code == 200 and r.json()["result"]["overrun_days"] == 7 and "계획완료일(01-10)이 지났습니다. 추가 필요 기간은 계획완료일부터 셉니다." in r.json()["message"]
    with db() as s:
        rows = s.scalars(select(WkOverrun).order_by(WkOverrun.overrun_seq)).all()
        assert [(code_name(o.status_cd), o.overrun_days) for o in rows if o.task_seq == w.a] == [("종료", 21), ("등록", 10)]
        assert len(items(s, "WK-OVERRUN-2W", w.pm)) == 1  # 21일만


def test_5_3_register_errors_403_409_422(db, world):
    """# 03 5.3 담당이 아니면 403, 게이트 작업·요약 행이면 409, 입력이 틀리면 422(`params` 칸 오류). 서버가 거절한다."""
    w = world
    assert act(w.c["other"], "03-01", "overrun", rows=[{"task_seq": w.a}], params=ov_params()).status_code == 403
    assert act(w.c["pm"], "03-08", "overrun", rows=[{"task_seq": w.a}], params=ov_params()).status_code == 403
    assert act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.mod}], params=ov_params()).status_code == 409
    r = act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.a}], params=ov_params(overrun_days=400, cause_text="x"))
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params" and r.json()["errors"][0]["field"] == "overrun_days"
    r = act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.a}], params={"overrun_days": 5, "cause_text": "x"})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"cause_cd"}
    assert act(w.c["mem"], "03-01", "overrun", rows=[], params=ov_params()).status_code == 422  # 작업을 안 골랐다
    w.fx.gates.add(w.b)
    assert act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.b}], params=ov_params()).status_code == 409


def test_5_3_refs_are_found_by_number_in_05_and_04(db, world):
    """# 03 5.3 관련 근거: 05 선택 창(05-14)이 생기기 전까지 NCR 번호·조달 품명·이슈 번호를 글로 받아 서버가 찾는다. 못 찾으면 422."""
    w = world
    w.fx.ncr_rows.append({"ncr_seq": 9, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031", "content": "RT 불합격 보수"})
    w.fx.mat_rows.append({"mat_seq": 4, "pjt_seq": w.pjt, "item_name": "고압 헤더 가공품", "item_no": "HH-01"})
    r = act(w.c["mem"], "03-08", "overrun", rows=[{"task_seq": w.a}], params=ov_params(ref_ncr="ncr-2027-0031", ref_mat="HH-01"))
    assert r.status_code == 200, r.text
    with db() as s:
        refs = s.scalars(select(WkOverrunRef).join(WkOverrun, WkOverrun.overrun_seq == WkOverrunRef.overrun_seq).where(WkOverrun.pjt_seq == w.pjt).order_by(WkOverrunRef.serl)).all()  # 시연 seed의 근거는 거른다
        assert [(x.ref_type, x.ref_seq, x.ref_label) for x in refs] == [("NCR", 9, "NCR-2027-0031 RT 불합격 보수"), ("조달", 4, "고압 헤더 가공품")]
    for field, val in (("ref_ncr", "NCR-없음"), ("ref_mat", "없는 자재"), ("ref_issue", "I-999")):
        r = act(w.c["mem"], "03-08", "overrun", rows=[{"task_seq": w.a}], params=ov_params(**{field: val}))
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field, field


def test_4_4_cancel_my_registration_from_the_screen(db, world):
    """# 03 5.3 내 등록 건이 `등록` 상태면 `등록 취소`. 확인된 뒤에는 불가."""
    w = world
    act(w.c["mem"], "03-01", "overrun", rows=[{"task_seq": w.a}], params=ov_params())
    r = act(w.c["mem"], "03-01", "overrun_cancel", rows=[{"task_seq": w.a}])
    assert r.status_code == 200
    with db() as s:
        assert code_name(s.scalars(select(WkOverrun).where(WkOverrun.pjt_seq == w.pjt)).one().status_cd) == "취소"
    assert act(w.c["mem"], "03-01", "overrun_cancel", rows=[{"task_seq": w.a}]).status_code == 422  # 취소할 것이 없다
    assert act(w.c["other"], "03-01", "overrun_cancel", rows=[{"task_seq": w.a}]).status_code == 422


# ---------------------------------------------------------------- 03-08 버튼


def test_5_8_confirm_button_pm_only_once(db, world):
    """# 03 5.8·8.2 `Over-run 확인`: PM만(403), 의견은 선택, 이미 확인했으면 409, 고르지 않으면 422. 확인 줄은 Over-run 탭에 확인자·확인일로 보인다."""
    w = world
    oid = reg_db(db, w)
    row = [{"overrun_seq": oid}]
    assert act(w.c["mem"], "03-08", "confirm", rows=row).status_code == 403
    assert act(w.c["pmo"], "03-08", "confirm", rows=row).status_code == 403
    assert act(w.c["pm"], "03-08", "confirm", rows=[]).status_code == 422
    r = act(w.c["pm"], "03-08", "confirm", rows=row, params={"text": "확인했습니다"})
    assert r.status_code == 200 and r.json()["result"]["confirmed"] == [oid]
    assert act(w.c["pm"], "03-08", "confirm", rows=row).status_code == 409
    ov = sheet(q(w.c["pm"], "03-08", cond(w)), "overrun")[0]
    assert (code_name(ov["status_cd"]), ov["confirm_name"], ov["confirm_text"]) == ("확인", "김도윤", "확인했습니다") and ov["confirmed_at"]


def test_5_8_catchup_new_button_creates_a_draft_and_opens_03_09(db, world):
    """# 03 5.8 `Catch-Up Plan 등록`(PM): 제목·방안으로 작성중 한 건을 만들고 03-09를 연다(응답 `open`). PM이 아니면 403."""
    w = world
    p = {"title": "2호기 만회", "method_cd": code_of("인력·교대 추가")}
    assert act(w.c["mem"], "03-08", "catchup_new", key={"pjt_seq": w.pjt}, params=p).status_code == 403
    assert act(w.c["pmo"], "03-08", "catchup_new", key={"pjt_seq": w.pjt}, params=p).status_code == 403
    assert act(w.c["pm"], "03-08", "catchup_new", key={"pjt_seq": w.pjt}, params={"method_cd": code_of("인력·교대 추가")}).status_code == 422
    r = act(w.c["pm"], "03-08", "catchup_new", key={"pjt_seq": w.pjt}, params=p)
    assert r.status_code == 200 and r.json()["result"]["catchup_no"] == "CU-001"
    assert r.json()["open"] == {"program_id": "03-09", "key": {"catchup_seq": r.json()["result"]["catchup_seq"]}}
    cu = sheet(q(w.c["pm"], "03-08", cond(w)), "catchup")
    assert [(x["catchup_no"], x["title"], code_name(x["status_cd"]), x["target_cnt"], x["deliv_text"], x["action_text"]) for x in cu] == [
        ("CU-001", "2호기 만회", "작성중", 0, "없음", "0/0 (기한 지남 0)")]


# ---------------------------------------------------------------- 03-09


def test_5_9_definition_matches_design(world):
    """# 03 5.9 정의: 머리(번호·제목·상태·책임자·만회 방안·원인 요약·만회 목표일·납기 영향·승인자·승인 의견·승인일·계획 반영·결과)·시트 셋·버튼. 메뉴 `PIN14`(메뉴에 없다)."""
    d = world.c["pm"].get(url("03-09", "def")).json()["def"]
    assert d["name"] == "Catch-Up Plan" and d["menu_cd"] == "PIN14" and d["kind"] == "입력"
    labels = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert labels == ["프로젝트", "번호", "제목", "상태", "책임자", "만회 방안", "방안 설명", "원인 요약", "만회 목표일", "납기 영향", "영향 호기", "발주처 납기 협의 필요",
                      "승인자", "승인 의견", "승인일", "계획 반영", "결과", "완료일·취소일", "취소 사유"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["sheet1"] == ["작업", "Over-run 연결", "Over-run 예상 완료", "현재 계획 시작", "현재 계획 완료", "만회 후 계획 시작", "만회 후 계획 완료", "넣을 때 예상 완료", "단축 일수",
                              "반영된 계획 시작", "반영된 계획 완료", "원인", "실적 완료", "달성"]
    assert cols["sheet2"] == ["조치 내용", "담당자", "기한", "단축 기대 일수", "상태", "완료일", "비고"] and cols["sheet3"] == ["일시", "처리자", "처리", "의견"]
    assert [a["label"] for a in d["actions"]] == ["승인요청", "승인", "반려", "계획 변경안 열기", "완료", "취소"]
    assert {a["id"]: [p["label"] for p in (a.get("params") or [])] for a in d["actions"]}["reject"] == ["반려 사유"]


def save_new(w, c=None, head=None, sheet1=None, sheet2=None):
    body = {"head": {"pjt_seq": w.pjt, "title": "2호기 고압 모듈 가공품 지연·RT 보수 만회", "method_cd": code_of("인력·교대 추가"),
                    "owner_seq": w.pm, "target_finish": "2027-03-01", "deliv_impact_yn": False, **(head or {})},
            "sheets": {"sheet1": sheet1 if sheet1 is not None else [{"_state": "A", "task_seq": w.a, "new_from": A_NEW[0], "new_to": A_NEW[1]},
                                                                   {"_state": "A", "task_seq": w.rt, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}],
                       "sheet2": sheet2 or []}}
    return (c or w.c["pm"]).post(url("03-09", "save"), json=body)


def code_of(name):
    return code("3080", name)


def test_5_9_save_new_then_query_shows_head_flags_and_sheets(db, world):
    """# 03 5.9 새 문서 저장(머리에 `catchup_seq` 없음)이 `CU-001`을 만든다. 조회: 대상 작업(Over-run 연결 기본 켬)·조치·이력, 머리의 `can_*` 버튼 값."""
    w = world
    oid = reg_db(db, w)
    r = save_new(w, sheet2=[{"_state": "A", "action_text": "용접 2교대 편성", "owner_seq": w.other, "due_date": "2027-01-18", "cut_days": 7}],
                 sheet1=[{"_state": "A", "task_seq": w.a, "new_from": A_NEW[0], "new_to": A_NEW[1]}, {"_state": "A", "task_seq": w.rt, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}])
    assert r.status_code == 200, r.text
    seq = r.json()["key"]["catchup_seq"]
    got = q(w.c["pm"], "03-09", key={"catchup_seq": seq})
    assert got.status_code == 200, got.text
    h = got.json()["head"]
    assert (h["catchup_no"], code_name(h["status_cd"]), h["owner_seq"], h["owner_nm"], h["approver_text"], h["request_label"]) == ("CU-001", "작성중", w.pm, "김도윤", "정민아", "승인요청")
    assert (h["can_edit"], h["can_request"], h["can_approve"], h["can_open_draft"], h["can_complete"], h["can_cancel"]) == (True, True, False, False, False, True)
    assert h["target_finish"] == "2027-03-01" and "자재 입고 지연" in h["cause_text"]  # 기본 채움
    t = {x["task_seq"]: x for x in sheet(got, "sheet1")}
    assert (t[w.a]["link_overrun"], t[w.a]["overrun_seq"], t[w.a]["cut_days"], t[w.a]["overrun_text"]) == (True, oid, 11, "2027-03-08 (만회계획)") and t[w.rt]["link_overrun"] is False
    cols = got.json()["sheets"]["sheet1"]["columns"]
    opts = {c["name"]: c for c in cols}["task_seq"]["options"]
    first = [o["label"] for o in opts if o["label"].endswith("(지연·Over-run)")]
    assert [o["label"] for o in opts][:len(first)] == first and any(x.startswith("고압 모듈 용접") for x in first)  # 지연·Over-run이 있는 작업이 먼저
    assert w.mod not in {o["value"] for o in opts} and w.done not in {o["value"] for o in opts}  # 요약·완료는 뺀다
    act_rows = sheet(got, "sheet2")
    assert (act_rows[0]["action_text"], act_rows[0]["owner_nm"], code_name(act_rows[0]["status_cd"])) == ("용접 2교대 편성", "오세훈", "예정")
    assert [x["action"] for x in sheet(got, "sheet3")] == ["작성"]
    with db() as s:
        assert code_name(s.get(WkOverrun, oid).status_cd) == "만회계획"


def test_5_9_new_blank_document_for_a_project(world):
    """# 03 5.9 조회조건에 `pjt_seq`만 주면 새 문서의 빈 머리(책임자 기본 PM)."""
    w = world
    h = q(w.c["pm"], "03-09", cond(w)).json()["head"]
    assert h["catchup_seq"] is None and h["owner_seq"] == w.pm and h["owner_nm"] == "김도윤" and h["can_edit"] is True
    assert q(w.c["mem"], "03-09", cond(w)).json()["head"]["can_edit"] is False


def test_5_9_save_rules_403_409_422(db, world):
    """# 03 5.9·7.11 PM이 아니면 저장 403. 대상 작업 오류는 `sheet1`의 줄 번호·칸으로 422. 반영 뒤 대상 표는 409."""
    w = world
    assert save_new(w, c=w.c["mem"]).status_code == 403
    assert save_new(w, c=w.c["pmo"]).status_code == 403
    r = save_new(w, sheet1=[{"_state": "A", "task_seq": w.rt, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}, {"_state": "A", "task_seq": w.mod, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
    assert r.status_code == 422 and (r.json()["errors"][0]["block"], r.json()["errors"][0]["row"], r.json()["errors"][0]["field"]) == ("sheet1", 1, "task_seq")
    assert save_new(w, head={"title": ""}).status_code == 422
    with db() as s:
        assert s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == w.pjt)).first() is None  # 실패하면 만들어지지 않는다(저장 한 번은 트랜잭션 하나)


def test_5_9_edit_after_request_goes_back_to_draft_and_non_pm_can_change_own_action(db, world):
    """# 03 5.9 반영 전에 일정을 고치면 작성중으로 돌아간다. 조치 담당자는 자기 줄의 상태만(8.2), 머리가 그대로 오면 저장하지 않는다."""
    w = world
    r = save_new(w, sheet2=[{"_state": "A", "action_text": "용접 2교대 편성", "owner_seq": w.other, "due_date": "2027-01-18"}])
    seq = r.json()["key"]["catchup_seq"]
    assert act(w.c["pm"], "03-09", "request", key={"catchup_seq": seq}).status_code == 200
    head = q(w.c["other"], "03-09", key={"catchup_seq": seq}).json()["head"]
    rows2 = sheet(q(w.c["other"], "03-09", key={"catchup_seq": seq}), "sheet2")
    r = w.c["other"].post(url("03-09", "save"), json={"head": head, "sheets": {"sheet2": [{**rows2[0], "_state": "U", "status_cd": code("3100", "완료"), "note": "끝"}]}})
    assert r.status_code == 200, r.text
    assert w.c["other"].post(url("03-09", "save"), json={"head": {**head, "title": "남의 것"}, "sheets": {}}).status_code == 403
    assert w.c["other"].post(url("03-09", "save"), json={"head": head, "sheets": {"sheet2": [{**rows2[0], "_state": "D"}]}}).status_code == 403
    with db() as s:
        a = catchup.actions_of(s, seq)[0]
        assert code_name(a.status_cd) == "완료" and a.done_date == REG_AT.date() and a.note == "끝" and code_name(s.get(WkCatchup, seq).status_cd) == "승인요청"
    # PM이 대상 일정을 고치면 작성중
    t = sheet(q(w.c["pm"], "03-09", key={"catchup_seq": seq}), "sheet1")
    r = w.c["pm"].post(url("03-09", "save"), json={"head": head, "sheets": {"sheet1": [{**t[0], "_state": "U", "new_to": "2027-02-26"}]}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert code_name(s.get(WkCatchup, seq).status_cd) == "작성중"


def test_5_9_buttons_request_approve_reject_cancel_with_roles(db, world):
    """# 03 5.9·8.2 버튼: `승인요청`(PM) → `승인`·`반려`(PMO만, 반려 사유 필수) → 반려 뒤 다시 `승인요청`. `취소`는 사유 필수(PM). 권한·상태 어긋남은 403·409·422."""
    w = world
    seq = save_new(w).json()["key"]["catchup_seq"]
    key = {"catchup_seq": seq}
    assert act(w.c["mem"], "03-09", "request", key=key).status_code == 403
    assert act(w.c["pmo"], "03-09", "approve", key=key).status_code == 409  # 아직 작성중
    assert act(w.c["pm"], "03-09", "request", key=key).status_code == 200
    assert act(w.c["pm"], "03-09", "approve", key=key).status_code == 403
    assert act(w.c["mem"], "03-09", "reject", key=key, params={"text": "x"}).status_code == 403
    assert act(w.c["pmo"], "03-09", "reject", key=key, params={"text": " "}).status_code == 422
    assert act(w.c["pm"], "03-09", "request", key=key).status_code == 409
    assert act(w.c["pm"], "03-09", "cancel", key=key, params={"text": "접음"}).status_code == 409  # 승인요청 중에는 취소할 수 없다
    assert act(w.c["pmo"], "03-09", "reject", key=key, params={"text": "기간이 짧습니다"}).status_code == 200
    h = q(w.c["pm"], "03-09", key=key).json()["head"]
    assert code_name(h["status_cd"]) == "반려" and h["decide_text"] == "기간이 짧습니다" and h["can_request"] is True and h["can_approve"] is False
    assert act(w.c["pm"], "03-09", "request", key=key).status_code == 200
    r = act(w.c["pmo"], "03-09", "approve", key=key, params={"text": "승인"})
    assert r.status_code == 200 and q(w.c["pmo"], "03-09", key=key).json()["head"]["can_approve"] is False
    h = q(w.c["pm"], "03-09", key=key).json()["head"]
    assert code_name(h["status_cd"]) == "진행" and (h["can_open_draft"], h["can_complete"], h["can_cancel"]) == (True, True, True)
    assert act(w.c["pm"], "03-09", "cancel", key=key, params={"text": " "}).status_code == 422
    assert act(w.c["mem"], "03-09", "cancel", key=key, params={"text": "x"}).status_code == 403
    assert act(w.c["pm"], "03-09", "cancel", key=key, params={"text": "접음"}).status_code == 200
    assert [x["action"] for x in sheet(q(w.c["pm"], "03-09", key=key), "sheet3")] == ["작성", "승인요청", "반려", "승인요청", "승인", "취소"]
    for pid in ("03-09",):
        assert act(w.c["out"], pid, "request", key=key).status_code == 403


def test_5_9_open_draft_returns_the_02_address_and_locked_message(db, world, monkeypatch):
    """# 03 5.9 `계획 변경안 열기`: 승인된(진행) 계획 반영 전·PM에게만. 응답 `open_url` = 02가 돌려준 주소. 02가 잠겨 있으면 409와 `(이름)님이 … 편집 중입니다.`."""
    w = world
    key = {"catchup_seq": save_new(w).json()["key"]["catchup_seq"]}
    assert act(w.c["pm"], "03-09", "open_draft", key=key).status_code == 409  # 진행이 아니다
    act(w.c["pm"], "03-09", "request", key=key)
    act(w.c["pmo"], "03-09", "approve", key=key)
    assert act(w.c["mem"], "03-09", "open_draft", key=key).status_code == 403
    assert act(w.c["pmo"], "03-09", "open_draft", key=key).status_code == 403
    r = act(w.c["pm"], "03-09", "open_draft", key=key)
    assert r.status_code == 200, r.text
    assert r.json()["open_url"] == f"/projects/{w.pjt}/tasks?catchup={key['catchup_seq']}"
    from pms.modules.pj import services as pj

    monkeypatch.setattr(pj, "open_plan_draft", lambda s, **kw: {"ok": False, "url": None, "error": "locked", "locked_by": w.other,
                                                                  "locked_since": datetime(2027, 1, 14, 9, 30), "warnings": []})
    r = act(w.c["pm"], "03-09", "open_draft", key=key)  # 02가 잠겨 있다고 하면
    assert r.status_code == 409 and r.json()["message"] == "오세훈님이 2027-01-14 09:30부터 WBS를 편집 중입니다."


def test_5_9_complete_and_result(db, world):
    """# 03 5.9 `완료`(PM): 진행 → 완료, 결과 `미달성`(대상이 끝나지 않았으므로). 머리의 결과·완료일이 보인다."""
    w = world
    key = {"catchup_seq": save_new(w).json()["key"]["catchup_seq"]}
    act(w.c["pm"], "03-09", "request", key=key)
    act(w.c["pmo"], "03-09", "approve", key=key)
    assert act(w.c["pmo"], "03-09", "complete", key=key).status_code == 403
    assert act(w.c["pm"], "03-09", "complete", key=key).status_code == 200
    h = q(w.c["pm"], "03-09", key=key).json()["head"]
    assert code_name(h["status_cd"]) == "완료" and code_name(h["result_cd"]) == "미달성" and h["closed_at"].startswith("2027-01-12") and h["can_cancel"] is False


# ---------------------------------------------------------------- 4.6 지연 시연 사례의 흐름


def test_4_6_delay_demo_flow_end_to_end(db, world):
    """# 03 4.6 박서준 Over-run 21일 → 02 예상 일정이 밀림 → PM에게 `WK-OVERRUN-2W`(단독) → PM 확인 → Catch-Up `CU-001` 작성 → PMO 승인 → 계획 변경안 열기 →
    02에서 변경계획 저장(`save_baseline`) → `wk_catchup_applied`로 반영 · Over-run `계획반영`. 05의 원인은 가짜."""
    from pms.modules.pj.baseline import save_baseline

    w = world
    c = w.c
    with db() as s:
        akey = task(s, w.a).task_key
        assert task(s, w.ship).fc_to == date(2027, 3, 1)  # 아직 여유 +16
    w.fx.ncr_rows.append({"ncr_seq": 31, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031", "content": "RT 불합격 보수", "task_key": akey, "unit_seq": 2, "proc_name": "RT",
                          "disp_kind": "보수", "status": "접수", "age_days": 1})
    w.fx.mat_rows.append({"mat_seq": 41, "pjt_seq": w.pjt, "item_name": "고압 헤더 가공품", "unit_seq": 2, "stage": "발주", "alert_kind": "제작 영향", "use_task_key": akey,
                          "cur_due_date": date(2027, 1, 22), "orig_due_date": date(2026, 12, 28), "erp_delay_days": 25})
    # 1) 담당자가 Over-run 21일 등록(원인·근거 NCR·조달)
    r = act(c["mem"], "03-01", "overrun", rows=[{"task_seq": w.a}], params=ov_params(ref_ncr="NCR-2027-0031", ref_mat="고압 헤더 가공품"))
    assert r.status_code == 200, r.text
    oid = r.json()["result"]["overrun_seq"]
    with db() as s:
        # 2) 02 예상 일정이 21일 밀림(RT·출하도), WBS 계획은 그대로
        a, rt, ship = (task(s, x) for x in (w.a, w.rt, w.ship))
        assert (a.fc_to, rt.fc_to, ship.fc_to) == (date(2027, 3, 8), date(2027, 3, 13), date(2027, 3, 14)) and a.plan_to == date(2027, 2, 15)
        # 3) PM에게 WK-OVERRUN-2W(단독 메일 + 화면), PMO에게는 화면만
        pm_i, pmo_i = items(s, "WK-OVERRUN-2W", w.pm), items(s, "WK-OVERRUN-2W", w.pmo)
        assert len(pm_i) == len(pmo_i) == 1 and code_name(pm_i[0].mail_status_cd) == "대기" and code_name(pmo_i[0].mail_status_cd) == "메일없음"
        assert "NCR-2027-0031" in pm_i[0].message and "고압 헤더 가공품" in pm_i[0].message
    h = q(c["pm"], "03-08", cond(w)).json()["head"]
    assert h["overrun_text"] == "열림 1 (2주 이상 1, 미확인 1)" and "+3일" in h["fc_text"]  # 납기 여유 16 → 3일로 줄었다
    # 4) PM이 Over-run 확인
    assert act(c["pm"], "03-08", "confirm", rows=[{"overrun_seq": oid}], params={"text": "확인"}).status_code == 200
    # 5) Catch-Up CU-001 작성(대상 A·RT, Over-run 연결) → 승인요청 → PMO 승인
    r = act(c["pm"], "03-08", "catchup_new", key={"pjt_seq": w.pjt}, params={"title": "2호기 고압 모듈 가공품 지연·RT 보수 만회", "method_cd": code_of("인력·교대 추가")})
    assert r.status_code == 200 and r.json()["result"]["catchup_no"] == "CU-001"
    key = {"catchup_seq": r.json()["result"]["catchup_seq"]}
    r = c["pm"].post(url("03-09", "save"), json={"head": q(c["pm"], "03-09", key=key).json()["head"], "sheets": {
        "sheet1": [{"_state": "A", "task_seq": w.a, "new_from": A_NEW[0], "new_to": A_NEW[1]}, {"_state": "A", "task_seq": w.rt, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}],
        "sheet2": [{"_state": "A", "action_text": "용접 2교대 편성", "owner_seq": w.other, "due_date": "2027-01-18", "cut_days": 7}]}})
    assert r.status_code == 200, r.text
    assert act(c["pm"], "03-09", "request", key=key).status_code == 200
    assert [i.recipient_seq for i in _items(db, "WK-CATCHUP-REQ")] == [w.pmo]
    assert act(c["pmo"], "03-09", "approve", key=key, params={"text": "승인합니다"}).status_code == 200
    with db() as s:
        assert [i.recipient_seq for i in items(s, "WK-CATCHUP-REQ")] == [w.pmo, w.pm]
        assert code_name(s.get(WkOverrun, oid).status_cd) == "만회계획"
    # 6) 계획 변경안 열기 → (PM이 02-06에서 값을 확인·저장하는 것을 작업 행 갱신으로 흉내) → 02-09 변경계획 저장
    r = act(c["pm"], "03-09", "open_draft", key=key)
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(PjProject, w.pjt).pending_catchup_seq == key["catchup_seq"]
        a, rt, ship = (task(s, x) for x in (w.a, w.rt, w.ship))
        a.plan_to, a.plan_days = date(2027, 2, 25), 67
        rt.plan_from, rt.plan_to, rt.plan_days = date(2027, 2, 28), date(2027, 3, 1), 2
        ship.plan_from = ship.plan_to = date(2027, 3, 2)
        s.flush()
        from pms.modules.pj import services as pj

        pj.recalc_summary(s, pjt_seq=w.pjt)
        out = save_baseline(s, pjt_seq=w.pjt, kind="변경", reason_cd=None, reason_text=None, user_seq=w.pm)
        # 7) 02가 wk_catchup_applied를 불러 반영 표시
        assert out["bl_no"] == "BL01" and out["catchup"] == {"ok": True, "reason": None, "target_cnt": 2, "overrun_applied_cnt": 1}
        assert s.get(PjProject, w.pjt).pending_catchup_seq is None
        cu = s.get(WkCatchup, key["catchup_seq"])
        assert (cu.applied_bl_no, code_name(cu.status_cd)) == ("BL01", "진행") and cu.applied_at == REG_AT
        row = s.get(WkCatchupTask, (cu.catchup_seq, w.a))
        assert (row.applied_from, row.applied_to) == (date(2026, 12, 21), date(2027, 2, 25))
        o = s.get(WkOverrun, oid)
        assert (code_name(o.status_cd), o.applied_bl_no) == ("계획반영", "BL01")
        # 계획반영 Over-run은 02 예상 일정에 더 쓰이지 않는다 → 출하 예상이 되돌아온다
        a, ship = task(s, w.a), task(s, w.ship)
        assert a.fc_to == date(2027, 2, 25) and ship.fc_to == date(2027, 3, 2)
        assert code_name(s.get(__import__("pms.modules.wk.models", fromlist=["WkTaskState"]).WkTaskState, w.a).work_status_cd) in ("지연진행", "정상진행")
    # 8) 지연 관리에서: Over-run 계획반영, Catch-Up 계획 반영(BL01)
    r = q(c["pm"], "03-08", cond(w))
    assert code_name(sheet(r, "overrun")[0]["status_cd"]) == "계획반영"
    cu = sheet(r, "catchup")[0]
    assert (cu["catchup_no"], code_name(cu["status_cd"]), cu["target_cnt"], cu["applied_text"].split(" ")[0]) == ("CU-001", "진행", 2, "BL01")
    assert r.json()["head"]["catchup_text"] == "진행 1 / 기한 지남 0"
    assert [x["action"] for x in sheet(q(c["pm"], "03-09", key=key), "sheet3")] == ["작성", "승인요청", "승인", "계획 변경안 열기", "계획 반영"]
    h = q(c["pm"], "03-09", key=key).json()["head"]
    assert h["applied"] is True and h["can_open_draft"] is False and h["applied_text"].endswith("BL01")


def _items(db, rule):
    with db() as s:
        return items(s, rule)
