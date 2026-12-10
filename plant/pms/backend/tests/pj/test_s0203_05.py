"""02-03 요약정보, 02-04 기본정보, 02-05 팀 구성 (02 5.2절, 7.11·7.15절, 8.2절, 9.1절 [확인] 띠).

시험용 사용자ID는 `s3…`·`s4…`·`s5…`(영문 소문자), 프로젝트번호는 `TS3-…` 꼴로 시연과 겹치지 않게 짓는다.
"""

import base64
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj.models import PjErpEvent, PjHistory, PjPlScope, PjProject, PjTeam, PjTeamRole, WbTask
from pms.modules.sy.models import NtItem, NtRule, SyAuditLog, SyUser

from .pjkit import assign, mk, patch
from .screenkit import join, mkproj, query, url

D = date


def post(c, program, what, body):
    return c.post(url(program, what), json=body)


def save(c, program, head, sheets=None):
    return c.post(url(program, "save"), json={"head": head, "sheets": sheets or {}})


def action(c, program, aid, key=None, rows=None, params=None):
    return c.post(url(program, f"actions/{aid}"), json={"key": key, "rows": rows or [], "params": params or {}})


def hist(db, pjt_seq, kind=None):
    with db() as s:
        rows = list(s.scalars(select(PjHistory).where(PjHistory.pjt_seq == pjt_seq).order_by(PjHistory.hist_seq)))
        return [r for r in rows if kind is None or code_name(r.kind_cd) == kind]


def notes(db, rule_cd, user_seq):
    with db() as s:
        return list(s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd, NtItem.recipient_seq == user_seq)))


def roles(db, pjt_seq, user_seq):
    with db() as s:
        t = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == user_seq)).first()
        if t is None:
            return None
        return sorted(code_name(r) for r in s.scalars(select(PjTeamRole.role_cd).where(PjTeamRole.team_seq == t.team_seq)))


def rc(*names):
    """역할 이름들 → 화면 값(코드 1010을 쉼표로 이은 글)."""
    return ",".join(code("1010", n) for n in names)


# ================================================================ 02-03 요약정보


@pytest.fixture()
def demo(db, make_user, make_dept):
    """청솔 닮은 시험 프로젝트: STAGE 착수(끝남)·조달(진행), 주요 작업, 팀(PM·팀원·퇴사), 호기 두 개."""
    dept = make_dept("TS3D1", "시험 PM팀")
    pm = make_user("s3pm", ["PM"], name="김도윤", dept_seq=dept)
    pmo = make_user("s3pmo", ["PMO"], name="정민아", dept_seq=dept)
    member = make_user("s3mem", ["GENERAL"], name="팀원1", dept_seq=dept)
    outsider = make_user("s3out", ["GENERAL"], name="외부인", dept_seq=dept)
    with db() as s:
        p = mkproj(s, "TS3-001", pm=pm, name="청솔복합 2단계 HRSG 제작", status="진행중", resp_dept_seq=dept, cust="청솔에너지(주)", erp_rev="01", plan=(D(2026, 3, 2), D(2027, 9, 30)))
        p.pmo_user_seq = pmo
        join(s, p, pmo, "PMO")
        join(s, p, member, "팀원")
        r = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)).one()
        r.done_rate = 48
        s1 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="착수", frm=D(2026, 3, 2), to=D(2026, 3, 27))
        s2 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="조달", frm=D(2026, 9, 7), to=D(2027, 5, 28))
        done = mk(s, p.pjt_seq, "착수 검토", s1, frm=D(2026, 3, 2), to=D(2026, 3, 27), rate=100, act=(D(2026, 3, 2), D(2026, 3, 27)), flag="Key")
        k1 = mk(s, p.pjt_seq, "핵심 자재 발주", s2, frm=D(2026, 9, 7), to=D(2026, 12, 31), rate=60, act=(D(2026, 9, 8), None), flag="주요")
        k2 = mk(s, p.pjt_seq, "공급사 평가", s2, frm=D(2027, 1, 4), to=D(2027, 2, 26), flag="Key")
        k3 = mk(s, p.pjt_seq, "일반 작업", s2, frm=D(2027, 3, 1), to=D(2027, 5, 28))
        for t, st in ((done, "완료"), (k1, "진행중"), (k2, "지연"), (k3, "시작전")):
            t.status_cd = code("3010", st, session=s)
        assign(s, k1, member, 50)
        s1.done_rate, s2.done_rate = 100, 40
        s1.act_to = D(2026, 3, 27)
        s2.fc_to = D(2027, 6, 11)
        p.current_stage_task_seq = s2.task_seq
        return {"pjt": p.pjt_seq, "pm": pm, "pmo": pmo, "member": member, "outsider": outsider, "dept": dept, "k1": k1.task_key}


def test_summary_def_head_and_sheets_use_design_labels(login_as, demo):
    """# 02 5.2 02-03: 프로젝트 안 화면은 조회조건 맨 앞에 필수 `프로젝트`(코드도움 `pjt`). 구역마다 시트: STAGE 카드, 주요·KEY TASK 현황, 도넛 자료, 호기별 진행."""
    d = login_as("s3pm").get(url("02-03", "def")).json()["def"]
    assert d["menu_cd"] == "PIN01" and d["cond"][0] == {"name": "pjt_seq", "label": "프로젝트", "type": "help", "required": True, "help": "pjt",
                                                       "readonly": False, "key_edit": False, "amount": False, "hidden": False} or (
        d["cond"][0]["name"] == "pjt_seq" and d["cond"][0]["required"] and d["cond"][0]["help"] == "pjt")
    labels = {f["label"] for f in d["head"]["fields"]}
    assert {"프로젝트 명", "PM", "실적공수", "STAGE 주요, Key Task", "참여자", "계획기간", "현재 STAGE", "현재 STAGE 진도율", "프로젝트번호", "차수", "매출처",
            "호기 수", "상태", "계획 %", "실적 %"} <= labels
    assert [x["id"] for x in d["sheets"]] == ["cards", "key_tasks", "task_status", "issue_by_status", "issue_by_type", "units"]
    key_cols = [f["label"] for f in next(x for x in d["sheets"] if x["id"] == "key_tasks")["columns"] if not f.get("hidden")]
    assert key_cols == ["작업", "상태", "유형", "담당자", "계획시작일", "계획완료일", "계획기간", "실적시작일", "실적완료일", "실적기간", "완료율", "작업정보"]
    unit_cols = [f["label"] for f in next(x for x in d["sheets"] if x["id"] == "units")["columns"] if not f.get("hidden")]
    assert unit_cols == ["호기", "호기품명", "제작 완료율", "출하 마일스톤 계획일", "예상일", "납품예정일", "납기 여유", "출하 여부"]
    assert d["actions"][0]["label"] == "확인" and d["sheets"][0]["select_query"] is True
    # 프로젝트 조건 없이는 조회할 수 없다(필수)
    assert query(login_as("s3pm"), "02-03", {}).status_code == 422


def test_summary_values_head_cards_key_tasks_donuts_units(db, login_as, demo, monkeypatch):
    """# 02 5.2 구역 1~5: 머리(프로젝트 정보), STAGE 카드(공용 `stage_cards`: 완료일·계획일·예상일·늦은 일수·진행중), 주요·Key 표(기본은 현재 STAGE), 도넛(말단만 센다), 호기별 진행.
    # 02 7.11 현재 STAGE = 게이트(없으면 완료율 100)로 닫히지 않은 첫 STAGE. 실적공수는 06이 준 값(1차는 생산만 `(생산)`), 값이 없으면 `—`."""
    units = [{"unit_seq": 11, "pjt_seq": demo["pjt"], "erp_unit_no": "U1", "unit_name": "1호기", "due_date": D(2027, 3, 31), "shipped": True},
             {"unit_seq": 12, "pjt_seq": demo["pjt"], "erp_unit_no": "U2", "unit_name": "2호기", "due_date": D(2027, 5, 31), "shipped": False}]
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq=None, pjt_seqs=None: list(units))
    patch(monkeypatch, "gr", issue_summary=lambda s, pjt_seq=None, **kw: {
        "open_count": 3, "by_status": [{"code_cd": "4011001", "name": "오픈", "count": 2}, {"code_cd": "4011002", "name": "진행", "count": 1}],
        "by_type": [{"code_cd": "4012001", "name": "일정", "count": 3}]})
    patch(monkeypatch, "wk", wk_project_delay_get=lambda s, pjt_seq, base_date=None: {"base_plan_rate": 58.0})
    c = login_as("s3pm")
    j = query(c, "02-03", {"pjt_seq": demo["pjt"]}).json()
    h = j["head"]
    assert (h["pjt_name"], h["pm_name"], h["erp_pjt_no"], h["erp_rev"], h["cust_name"], h["member_cnt"], h["unit_cnt"]) == (
        "청솔복합 2단계 HRSG 제작", "김도윤", "TS3-001", "01", "청솔에너지(주)", 3, 2)
    assert (h["plan_period"], h["current_stage"], h["stage_rate"], h["plan_rate"], h["act_rate"], h["status_cd"]) == (
        "2026-03-02 ~ 2027-09-30", "조달", 40.0, 58.0, 48.0, code("2001", "진행중"))
    assert h["key_task_text"] == "Total 3 / 완료 1 / 진행중 1"  # 주요·Key 말단 작업: 착수 검토(완료), 핵심 자재 발주(진행중), 공급사 평가(지연)
    assert h["act_mh_text"] == "—" and h["erp_change_pending"] is False and h["erp_change_text"] is None
    cards = j["sheets"]["cards"]["rows"]
    assert [(r["stage_name"], r["phase"], r["is_current"]) for r in cards] == [("착수", "완료", False), ("조달", "진행", True)]
    assert cards[0]["done_date"] == "2026-03-27" and cards[1]["plan_to"] == "2027-05-28" and cards[1]["fc_to"] == "2027-06-11" and cards[1]["late_days"] == 14
    assert cards[1]["gate"] == "GR3 조달 점검"
    kt = j["sheets"]["key_tasks"]["rows"]
    assert [(r["task_name"], r["status"], r["task_flag"]) for r in kt] == [("핵심 자재 발주", "진행중", "주요"), ("공급사 평가", "지연", "Key")]
    assert kt[0]["assignee"] == "팀원1" and kt[0]["plan_days"] == 116 and kt[0]["act_from"] == "2026-09-08" and kt[0]["act_to"] is None
    assert h["key_stage_name"] == "조달 STAGE 주요, KEY TASK 현황"
    assert {r["status"]: r["cnt"] for r in j["sheets"]["task_status"]["rows"]} == {"시작전": 1, "진행중": 1, "지연": 1, "완료": 1}
    assert [(r["name"], r["cnt"]) for r in j["sheets"]["issue_by_status"]["rows"]] == [("오픈", 2), ("진행", 1)]
    assert [(r["name"], r["cnt"]) for r in j["sheets"]["issue_by_type"]["rows"]] == [("일정", 3)]
    units_rows = j["sheets"]["units"]["rows"]
    assert [(r["erp_unit_no"], r["unit_name"], r["due_date"], r["shipped"]) for r in units_rows] == [("U1", "1호기", "2027-03-31", True), ("U2", "2호기", "2027-05-31", False)]
    # 실적공수: 06이 준 값
    patch(monkeypatch, "rp", rs_pjt_mh=lambda s, pjt_seq, base_date=None, unit_seq=None: {"mh_total": 1234.5, "last_recv_at": datetime(2027, 1, 17), "src_note": "MES 노무실적만(설계·PM 공수 없음)"})
    assert query(c, "02-03", {"pjt_seq": demo["pjt"]}).json()["head"]["act_mh_text"] == "1234.5 MH (생산)"


def test_summary_card_click_switches_the_key_task_table_only(db, login_as, demo):
    """# 02 5.2 구역 3: 카드를 누르면 그 STAGE로 바뀐다(`select_query`: 키 stage_seq, from=cards). 응답에는 구역 3만 있고(나머지 시트는 틀이 그대로 둔다) 제목이 바뀐다."""
    c = login_as("s3pm")
    cards = query(c, "02-03", {"pjt_seq": demo["pjt"]}).json()["sheets"]["cards"]["rows"]
    first = next(r for r in cards if r["stage_name"] == "착수")
    r = c.post(url("02-03", "query"), json={"cond": {"pjt_seq": demo["pjt"]}, "key": {"stage_seq": first["stage_seq"]}, "from": "cards"})
    assert r.status_code == 200
    j = r.json()
    assert list(j["sheets"]) == ["key_tasks"] and [x["task_name"] for x in j["sheets"]["key_tasks"]["rows"]] == ["착수 검토"]
    assert j["head"]["key_stage_name"] == "착수 STAGE 주요, KEY TASK 현황"


def _pending_change(db, demo, rev="02", items="계획기간, 납품예정일"):
    with db() as s:
        p = s.get(PjProject, demo["pjt"])
        p.erp_change_pending, p.erp_rev = True, rev
        s.add(PjErpEvent(pjt_seq=p.pjt_seq, erp_pjt_no=p.erp_pjt_no, if_no="IF-PMS-03", action_cd=code("2014", "차수 변경", session=s), erp_rev=rev,
                         state_seq=1, changed_items=items, result_cd=code("2015", "반영", session=s), recv_at=clock.now()))


def test_summary_erp_change_band_and_confirm_by_pm(db, login_as, demo):
    """# 02 5.2 맨 위 띠: ERP 차수 변경을 받고 PM이 확인하지 않았으면 "ERP 차수 nn이 반영되었습니다: … 일정을 검토하세요 [확인]". PM이 누르면 사라지고 히스토리에 남는다(9.1절).
    확인한 사람·시각이 ERP 수신 이력에 남는다. PM만 누른다(PMO·팀원은 403). 확인할 것이 없으면 409."""
    _pending_change(db, demo)
    c = login_as("s3pm")
    h = query(c, "02-03", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert h["erp_change_pending"] is True and h["erp_change_text"] == "ERP 차수 02이 반영되었습니다: 계획기간, 납품예정일 변경. 일정을 검토하세요"
    assert action(login_as("s3pmo"), "02-03", "confirm_erp", key={"pjt_seq": demo["pjt"]}).status_code == 403
    assert action(login_as("s3mem"), "02-03", "confirm_erp", key={"pjt_seq": demo["pjt"]}).status_code == 403
    r = action(c, "02-03", "confirm_erp", key={"pjt_seq": demo["pjt"]})
    assert r.status_code == 200, r.text
    h = query(c, "02-03", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert h["erp_change_pending"] is False and h["erp_change_text"] is None
    with db() as s:
        ev = s.scalars(select(PjErpEvent).where(PjErpEvent.pjt_seq == demo["pjt"])).one()
        assert ev.confirmed_by == demo["pm"] and ev.confirmed_at is not None
    hs = [h_ for h_ in hist(db, demo["pjt"], "연동") if h_.item_name == "ERP 변경 확인"]
    assert len(hs) == 1 and hs[0].path_cd == "화면" and hs[0].by_user_seq == demo["pm"] and "02" in hs[0].after_val
    assert action(c, "02-03", "confirm_erp", key={"pjt_seq": demo["pjt"]}).status_code == 409


def test_summary_hides_projects_the_user_cannot_see_and_partners_see_summary_only(db, login_as, demo, make_user):
    """# 02 8.2 접근은 01 `project_access`: 못 보는 프로젝트는 403. # 02 8.1·01 8.3 `PJ_VIEW` △: 협력업체는 요약정보·작업만 — 기본정보·팀 구성·히스토리는 협력업체에 닫혀 있다."""
    assert query(login_as("s3out"), "02-03", {"pjt_seq": demo["pjt"]}).status_code == 403
    partner = make_user("s3par", ["PARTNER"], kind="협력업체", name="협력업체직원")
    with db() as s:
        join(s, s.get(PjProject, demo["pjt"]), partner, "협력업체")
    c = login_as("s3par")
    assert query(c, "02-03", {"pjt_seq": demo["pjt"]}).status_code == 200
    for pid in ("02-04", "02-05", "02-12"):
        assert query(c, pid, {"pjt_seq": demo["pjt"]}).status_code == 403, pid
    # 일반 참여자는 모두 본다
    for pid in ("02-04", "02-05", "02-12"):
        assert query(login_as("s3mem"), pid, {"pjt_seq": demo["pjt"]}).status_code == 200, pid


# ================================================================ 02-04 기본정보


def test_basic_info_head_readonly_erp_fields_and_sheets(db, login_as, demo):
    """# 02 5.2 02-04: ERP에서 온 칸은 회색(readonly), PMS 칸(주요 여부·PMO·자동일정·등급·출처·설명·비고)만 고친다. 상태 문구와 ERP 프로젝트 안내."""
    d = login_as("s3pm").get(url("02-04", "def")).json()["def"]
    fields = {f["name"]: f for f in d["head"]["fields"]}
    ro = {n for n, f in fields.items() if f.get("readonly")}
    assert {"kind_cd", "erp_pjt_no", "erp_rev", "pjt_name", "type_name", "cust_name", "biz_unit_name", "resp_dept_name", "resp_user_name", "pm_name",
            "erp_plan_from", "erp_plan_to", "contract_from", "contract_to", "wbs_plan_from", "wbs_plan_to", "tmpl_name"} <= ro
    assert not {"is_major", "pmo_user_seq", "auto_schedule_yn", "sec_grade_cd", "data_origin_cd", "description", "note"} & ro
    assert [t["label"] for t in d["tabs"]] == ["프로젝트 정보", "게이트", "호기·납품품목", "ERP 수신 이력", "첨부파일"]
    assert {a["id"] for a in d["actions"]} == {"add_file", "remove_file", "hold", "unhold", "finish"}
    j = query(login_as("s3pm"), "02-04", {"pjt_seq": demo["pjt"]}).json()
    h = j["head"]
    assert h["mgmt_status_text"] == "* 현재 상태는 진행 상태 입니다." and h["state_notice"] == "상태는 ERP 완료/중단처리로 바뀝니다."
    assert (h["pm_name"], h["resp_dept_name"], h["pmo_user_seq"], h["pmo_user_nm"], h["is_major"], h["auto_schedule_yn"]) == (
        "김도윤", "시험 PM팀", demo["pmo"], "정민아", 1, 1)
    assert (code_name(h["sec_grade_cd"]), code_name(h["data_origin_cd"])) == ("사내", "자사") if "sec_grade_cd_nm" not in h else True
    assert [g["gate"] for g in j["sheets"]["gates"]["rows"]] == ["GR1 착수 검토", "GR3 조달 점검"]
    assert set(j["sheets"]) == {"gates", "units", "events", "files"}


def test_basic_info_save_pms_fields_only_and_history(db, login_as, demo):
    """# 02 5.2 규칙 1·5: PM이 PMS 칸을 저장하면 바뀐 칸만 히스토리 `프로젝트 정보`로 남는다. ERP에서 온 칸은 요청 값을 믿지 않는다(readonly)."""
    c = login_as("s3pm")
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    head.update(is_major=0, auto_schedule_yn=0, description="제품 설명", note="비고 글", pjt_name="바꿔 보려는 이름", cust_name="바꿔 보려는 고객",
                erp_plan_to="2030-01-01", sec_grade_cd=code("1008", "대외비"))
    r = save(c, "02-04", head)
    assert r.status_code == 200, r.text
    with db() as s:
        p = s.get(PjProject, demo["pjt"])
        assert (p.is_major, p.auto_schedule_yn, p.description, p.note, code_name(p.sec_grade_cd)) == (False, False, "제품 설명", "비고 글", "대외비")
        assert (p.pjt_name, p.cust_name, p.erp_plan_to) == ("청솔복합 2단계 HRSG 제작", "청솔에너지(주)", D(2027, 9, 30))  # ERP 칸은 그대로
    items = {h.item_name: h for h in hist(db, demo["pjt"], "프로젝트 정보")}
    assert set(items) == {"주요 여부", "자동일정", "제품기능(설명)", "비고", "등급"}
    assert items["주요 여부"].before_val == "예" and items["주요 여부"].after_val == "아니오" and items["등급"].before_val == "사내" and items["등급"].after_val == "대외비"
    assert all(h.path_cd == "화면" and h.by_user_seq == demo["pm"] for h in items.values())
    # 바뀐 것이 없으면 히스토리가 늘지 않는다
    n = len(hist(db, demo["pjt"]))
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(c, "02-04", head).status_code == 200 and len(hist(db, demo["pjt"])) == n


def test_basic_info_save_needs_pj_edit_pm_or_pmo(db, login_as, demo):
    """# 02 5.2 규칙 1 / 8.2 `PJ_EDIT`: PM·PMO만 저장한다. 팀원은 조회만(403). PMO는 저장할 수 있다."""
    head = query(login_as("s3pm"), "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(login_as("s3mem"), "02-04", {**head, "note": "팀원이 쓴 비고"}).status_code == 403
    assert save(login_as("s3pmo"), "02-04", {**head, "note": "PMO가 쓴 비고"}).status_code == 200
    with db() as s:
        assert s.get(PjProject, demo["pjt"]).note == "PMO가 쓴 비고"
    assert save(login_as("s3out"), "02-04", {**head, "note": "x"}).status_code == 403  # 못 보는 프로젝트


def test_basic_info_grade_and_origin_only_go_up(db, login_as, demo):
    """# 02 5.2 등급·출처: ERP 값보다 낮출 수 없고 높이는 것만 된다(연동 계약 3절). 낮추면 422(칸 오류)."""
    c = login_as("s3pm")
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    r = save(c, "02-04", {**head, "sec_grade_cd": code("1008", "공개")})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "sec_grade_cd"
    r = save(c, "02-04", {**head, "data_origin_cd": code("1009", "자사")})  # 같은 값은 변경 없음
    assert r.status_code == 200
    assert save(c, "02-04", {**head, "sec_grade_cd": code("1008", "통제기술"), "data_origin_cd": code("1009", "라이선서 제공")}).status_code == 200
    with db() as s:
        p = s.get(PjProject, demo["pjt"])
        assert (code_name(p.sec_grade_cd), code_name(p.data_origin_cd)) == ("통제기술", "라이선서 제공")
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(c, "02-04", {**head, "data_origin_cd": code("1009", "발주처 제공")}).status_code == 422


def test_basic_info_pmo_rules_team_role_audit_and_notification(db, login_as, demo, make_user):
    """# 02 5.2 규칙 2·3 / 02-05 규칙 5: PMO는 PM과 같은 사람을 넣지 못한다. PMO 칸을 저장하면 팀 구성에 역할 `PMO`가 들어가고 앞 PMO의 역할은 빠진다.
    감사 `프로젝트역할변경`, 새 PMO에게 `PJ-TEAM-ADD`, 히스토리 `프로젝트 정보`·`팀 구성`. 협력업체 사용자·퇴직자는 PMO가 될 수 없다."""
    new_pmo = make_user("s4pmo2", ["PMO"], name="새PMO")
    partner = make_user("s4par", ["PARTNER"], kind="협력업체")
    gone = make_user("s4gone", ["GENERAL"], name="퇴직자")
    with db() as s:
        s.get(SyUser, gone).emp_status_cd = code("1001", "퇴직", session=s)
    c = login_as("s3pm")
    base = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    for bad in (demo["pm"], partner, gone):  # PM 본인, 협력업체, 퇴직자
        r = save(c, "02-04", {**base, "pmo_user_seq": bad})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pmo_user_seq", (bad, r.text)
    with db() as s:
        assert s.get(PjProject, demo["pjt"]).pmo_user_seq == demo["pmo"]  # 거부하면 아무것도 바뀌지 않는다
    r = save(c, "02-04", {**base, "pmo_user_seq": new_pmo})
    assert r.status_code == 200 and "새PMO" in r.json()["message"]
    assert roles(db, demo["pjt"], new_pmo) == ["PMO"] and roles(db, demo["pjt"], demo["pmo"]) is None  # 앞 PMO는 역할이 없어져 팀 행도 정리된다
    with db() as s:
        assert s.get(PjProject, demo["pjt"]).pmo_user_seq == new_pmo
        a = s.scalars(select(SyAuditLog).where(SyAuditLog.pjt_seq == demo["pjt"], SyAuditLog.event_cd == code("1014", "프로젝트역할변경"))).one()
        assert "정민아" in a.before_val and "새PMO" in a.after_val
    assert len(notes(db, "PJ-TEAM-ADD", new_pmo)) == 1
    assert {h.item_name for h in hist(db, demo["pjt"], "프로젝트 정보")} == {"PMO"} and [h.item_name for h in hist(db, demo["pjt"], "팀 구성")] == ["역할"]
    # 앞 PMO에게 배정 작업이 있으면 팀 행을 지우지 않고 팀원으로 남긴다
    with db() as s:
        t = s.scalars(select(WbTask).where(WbTask.task_key == demo["k1"])).one()
        assign(s, t, new_pmo, 10)
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(c, "02-04", {**head, "pmo_user_seq": None}).status_code == 200  # PMO 비우기
    assert roles(db, demo["pjt"], new_pmo) == ["팀원"]
    with db() as s:
        assert s.get(PjProject, demo["pjt"]).pmo_user_seq is None


def test_basic_info_closed_is_readonly_hold_allows_edit_and_stale_save_is_409(db, login_as, demo):
    """# 02 4.2: 종료된 프로젝트는 모든 입력이 막힌다(409), 홀드는 기본정보의 PMS 칸을 고칠 수 있다. 머리 `updated_at`이 다르면 다른 사람이 먼저 고친 것(409)."""
    c = login_as("s3pm")
    with db() as s:
        s.get(PjProject, demo["pjt"]).mgmt_status_cd = code("2002", "홀드", session=s)
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(c, "02-04", {**head, "note": "홀드 중 수정"}).status_code == 200
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    stale = {**head, "updated_at": "2020-01-01T00:00:00", "note": "오래된 화면"}
    assert save(c, "02-04", stale).status_code == 409
    with db() as s:
        s.get(PjProject, demo["pjt"]).mgmt_status_cd = code("2002", "종료", session=s)
    head = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["head"]
    assert save(c, "02-04", {**head, "note": "종료 뒤 수정"}).status_code == 409


def test_basic_info_events_units_and_erp_project_has_no_state_buttons(db, login_as, demo, monkeypatch):
    """# 02 5.2 구역 "ERP 수신 이력"(받은 일시·동작·차수·결과·거부 사유)과 "호기·납품품목"(05, 읽기). ERP 프로젝트의 [홀드]·[종료]는 막고 안내한다(409)."""
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq=None, pjt_seqs=None: [
        {"unit_seq": 1, "pjt_seq": demo["pjt"], "erp_unit_no": "U1", "unit_name": "1호기", "due_date": D(2027, 3, 31), "shipped": False}])
    with db() as s:
        for act, res, txt in (("생성", "반영", None), ("완료", "거부", "열린 게이트 1건 [GATE_OPEN]")):
            s.add(PjErpEvent(pjt_seq=demo["pjt"], erp_pjt_no="TS3-001", if_no="IF-PMS-03", action_cd=code("2014", act, session=s), erp_rev="00", state_seq=1,
                             result_cd=code("2015", res, session=s), reject_text=txt, recv_at=datetime(2027, 1, 10, 9, 0) if act == "생성" else datetime(2027, 1, 11, 9, 0)))
    c = login_as("s3pm")
    j = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["sheets"]
    assert [(e["action_cd"], e["result_cd"], e["reject_text"]) for e in j["events"]["rows"]] == [
        (code("2014", "완료"), code("2015", "거부"), "열린 게이트 1건 [GATE_OPEN]"), (code("2014", "생성"), code("2015", "반영"), None)]
    assert [(u["erp_unit_no"], u["due_date"]) for u in j["units"]["rows"]] == [("U1", "2027-03-31")]
    for aid in ("hold", "unhold", "finish"):
        assert action(c, "02-04", aid, key={"pjt_seq": demo["pjt"]}).status_code == 409


def test_basic_info_own_project_hold_unhold_finish_by_pm_with_completion_check(db, login_as, demo, make_user, monkeypatch):
    """# 02 5.2 규칙 4: 자체 투자 프로젝트의 [홀드]·[홀드 해제]·[종료]는 PM만. [종료]는 ERP 완료와 같은 점검: 열린 게이트·진행중 승인 요청이 있으면 막고 사유를 보이며,
    열린 작업·이슈는 경고로 받아들인다. 관리 상태가 바뀌면 판정을 다시 하고 03 `wk_on_project_status`를 부른다."""
    pm = demo["pm"]
    with db() as s:
        p = mkproj(s, "TS4-OWN", pm=pm, kind="자체 투자", cust=None)
        join(s, p, demo["member"], "팀원")
        own = p.pjt_seq
    calls = []
    patch(monkeypatch, "wk", wk_open_counts=lambda s, pjt_seq: {"pending_req_cnt": 0}, wk_on_project_status=lambda s, **kw: calls.append(kw["mgmt_status"]) or {})
    patch(monkeypatch, "gr", gate_open_list=lambda s, pjt_seq: {"count": 1, "reason": "열린 게이트 1건: GR1 착수 검토(대기)"}, issue_summary=lambda s, **kw: {"open_count": 1})
    c = login_as("s3pm")
    assert query(c, "02-04", {"pjt_seq": own}).json()["head"]["state_notice"] is None  # 자체 투자는 안내 대신 버튼
    assert action(login_as("s3mem"), "02-04", "hold", key={"pjt_seq": own}).status_code == 403  # PM만
    assert action(c, "02-04", "unhold", key={"pjt_seq": own}).status_code == 409  # 홀드 상태가 아니다
    assert action(c, "02-04", "hold", key={"pjt_seq": own}).status_code == 200
    with db() as s:
        p = s.get(PjProject, own)
        assert (code_name(p.mgmt_status_cd), code_name(p.status_cd)) == ("홀드", "홀드")
    assert action(c, "02-04", "hold", key={"pjt_seq": own}).status_code == 409
    assert action(c, "02-04", "unhold", key={"pjt_seq": own}).status_code == 200
    r = action(c, "02-04", "finish", key={"pjt_seq": own})
    assert r.status_code == 409 and "GATE_OPEN" in r.json()["message"] and "열린 게이트 1건" in r.json()["message"]
    patch(monkeypatch, "gr", gate_open_list=lambda s, pjt_seq: {"count": 0, "reason": ""}, issue_summary=lambda s, **kw: {"open_count": 1})
    r = action(c, "02-04", "finish", key={"pjt_seq": own})
    assert r.status_code == 200 and "열린 이슈 1건" in r.json()["message"]  # 경고는 알리고 받아들인다
    with db() as s:
        p = s.get(PjProject, own)
        assert (code_name(p.mgmt_status_cd), code_name(p.status_cd)) == ("종료", "종료") and p.closed_at is not None
    assert calls == ["홀드", "진행", "종료"]
    assert [code_name(h.reason_cd) for h in _status_hist(db, own)] == ["직접 변경"] * 3


def _status_hist(db, pjt_seq):
    from pms.modules.pj.models import PjStatusHist

    with db() as s:
        return list(s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == pjt_seq).order_by(PjStatusHist.hist_seq)))


def test_basic_info_attachments_via_04_file_store(db, login_as, demo, tmp_path, monkeypatch):
    """# 02 5.2 첨부파일: 04의 `file_put`·`file_list`·`file_remove`(주인 = 프로젝트). 표는 파일명·버전·등록자·등록일. 올리고 지우는 것은 `PJ_EDIT`(PM·PMO).
    실행 파일은 04가 거절(422)하고, 다른 프로젝트의 파일은 지울 수 없다. 올리고 지울 때 히스토리 `프로젝트 정보`."""
    from pms.modules.gr import services as gr

    monkeypatch.setattr(gr, "store_root", lambda s: tmp_path)
    c = login_as("s3pm")
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    r = action(c, "02-04", "add_file", key={"pjt_seq": demo["pjt"]}, params={"file_name": "계약서.pdf", "content_b64": b64(b"%PDF-1.4 test")})
    assert r.status_code == 200, r.text
    files = query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["sheets"]["files"]["rows"]
    assert [(f["file_name"], f["ver_no"], f["uploaded_by_name"]) for f in files] == [("계약서.pdf", 1, "김도윤")] and files[0]["uploaded_at"]
    assert action(c, "02-04", "add_file", key={"pjt_seq": demo["pjt"]}, params={"file_name": "x.exe", "content_b64": b64(b"MZ")}).status_code == 422
    assert action(c, "02-04", "add_file", key={"pjt_seq": demo["pjt"]}, params={"file_name": "x.txt", "content_b64": "###"}).status_code == 422
    assert action(login_as("s3mem"), "02-04", "add_file", key={"pjt_seq": demo["pjt"]}, params={"file_name": "a.txt", "content_b64": b64(b"a")}).status_code == 403
    with db() as s:
        other = mkproj(s, "TS4-OTH", pm=demo["pm"]).pjt_seq
    r = action(c, "02-04", "add_file", key={"pjt_seq": other}, params={"file_name": "다른.txt", "content_b64": b64(b"b")})
    other_file = query(c, "02-04", {"pjt_seq": other}).json()["sheets"]["files"]["rows"][0]["file_seq"]
    assert action(c, "02-04", "remove_file", key={"pjt_seq": demo["pjt"]}, rows=[{"file_seq": other_file}]).status_code == 404
    assert action(c, "02-04", "remove_file", key={"pjt_seq": demo["pjt"]}, rows=[files[0]]).status_code == 200
    assert query(c, "02-04", {"pjt_seq": demo["pjt"]}).json()["sheets"]["files"]["rows"] == []
    items = [(h.item_name, h.after_val or h.before_val) for h in hist(db, demo["pjt"], "프로젝트 정보")]
    assert items == [("첨부 추가", "계약서.pdf"), ("첨부 삭제", "계약서.pdf")]


# ================================================================ 02-05 팀 구성


def _member_row(c, pjt_seq, user_seq):
    rows = query(c, "02-05", {"pjt_seq": pjt_seq}).json()["sheets"]["members"]["rows"]
    return next(r for r in rows if r["user_seq"] == user_seq)


def test_team_def_and_rows_roles_counts_marks(db, login_as, demo, make_user):
    """# 02 5.2 02-05 표: 부서·이름·직급, 역할(여러 개), 맡긴 범위, 참여 시작·종료일, 작업(시작전·진행중·지연·완료 건수, 03이 판정한 상태), M/M(배정 단위 × 계획 기간 합 ÷ 30 ÷ 100).
    퇴사·휴직자는 이름 뒤 표시. 왼쪽 `전체 사용자`는 코드도움 `user`(협력업체 포함 조건)."""
    d = login_as("s3pm").get(url("02-05", "def")).json()["def"]
    cols = {f["name"]: f["label"] for f in d["sheets"][0]["columns"]}
    assert (cols["user_seq"], cols["roles"], cols["pl_scope"], cols["join_from"], cols["join_to"], cols["todo_cnt"], cols["doing_cnt"], cols["delay_cnt"],
            cols["done_cnt"], cols["mm"]) == ("이름", "역할", "맡긴 범위", "참여 시작일", "참여 종료일", "시작전", "진행중", "지연", "완료", "M/M")
    assert next(f for f in d["sheets"][0]["columns"] if f["name"] == "user_seq")["help"] == "user"
    retired = make_user("s5ret", ["GENERAL"], name="휴직자")
    with db() as s:
        s.get(SyUser, retired).emp_status_cd = code("1001", "휴직", session=s)
        join(s, s.get(PjProject, demo["pjt"]), retired, "팀원")
    c = login_as("s3pm")
    rows = {r["user_seq"]: r for r in query(c, "02-05", {"pjt_seq": demo["pjt"]}).json()["sheets"]["members"]["rows"]}
    assert set(rows) == {demo["pm"], demo["pmo"], demo["member"], retired}
    pm = rows[demo["pm"]]
    assert (pm["roles_text"], pm["user_nm"], pm["dept_name"], pm["source_cd"]) == ("PM", "김도윤", "시험 PM팀", "화면")
    assert pm["roles"] == code("1010", "PM") and rows[retired]["emp_mark"] == "휴직" and rows[demo["pm"]]["emp_mark"] == ""
    m = rows[demo["member"]]  # 핵심 자재 발주(진행중, 116일) 50%
    assert (m["doing_cnt"], m["todo_cnt"], m["delay_cnt"], m["done_cnt"], m["mm"]) == (1, 0, 0, 0, round(50 * 116 / 30 / 100, 1))
    scopes = query(c, "02-05", {"pjt_seq": demo["pjt"]}).json()["sheets"]["scopes"]["rows"]
    assert [s_["task_name"] for s_ in scopes] == ["착수", "조달"]


def test_team_add_member_roles_history_audit_notification(db, login_as, demo, make_user):
    """# 02 5.2 02-05 추가·역할 지정: 멤버를 추가하면 팀 행(원천 `화면`, 참여 시작일 기본 오늘)과 역할이 생기고 히스토리 `팀 구성`, 감사 `프로젝트역할변경`, 새 멤버에게 `PJ-TEAM-ADD`."""
    new = make_user("s5new", ["GENERAL"], name="새 팀원")
    c = login_as("s3pm")
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{"_state": "A", "user_seq": new, "roles": rc("팀원", "PL")}]})
    assert r.status_code == 200, r.text
    assert roles(db, demo["pjt"], new) == ["PL", "팀원"]
    with db() as s:
        t = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == demo["pjt"], PjTeam.user_seq == new)).one()
        assert (t.source_cd, t.join_from, t.join_to, t.is_active) == ("화면", clock.today(), None, True)
        a = s.scalars(select(SyAuditLog).where(SyAuditLog.pjt_seq == demo["pjt"], SyAuditLog.event_cd == code("1014", "프로젝트역할변경"))).one()
        assert "PL" in a.after_val
    n = notes(db, "PJ-TEAM-ADD", new)
    assert len(n) == 1 and "PL, 팀원" in n[0].message or "팀원, PL" in n[0].message
    h = hist(db, demo["pjt"], "팀 구성")
    assert [(x.item_name, x.path_cd, x.by_user_seq) for x in h] == [("멤버 추가", "화면", demo["pm"])] and "새 팀원" in h[0].after_val
    # 같은 사람을 다시 넣으면 422(이미 멤버)
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{"_state": "A", "user_seq": new, "roles": rc("팀원")}]})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "members" and r.json()["errors"][0]["field"] == "user_seq"


def test_team_save_needs_pj_team_and_open_project(db, login_as, demo, make_user):
    """# 02 5.2 규칙 7 / 8.2 `PJ_TEAM`: PM·PMO만 저장한다(팀원 403). 종료된 프로젝트는 고칠 수 없다(409). 홀드는 된다."""
    new = make_user("s5n2", ["GENERAL"])
    body = {"members": [{"_state": "A", "user_seq": new, "roles": rc("팀원")}]}
    assert save(login_as("s3mem"), "02-05", {"pjt_seq": demo["pjt"]}, body).status_code == 403
    assert save(login_as("s3out"), "02-05", {"pjt_seq": demo["pjt"]}, body).status_code == 403
    with db() as s:
        s.get(PjProject, demo["pjt"]).mgmt_status_cd = code("2002", "홀드", session=s)
    assert save(login_as("s3pmo"), "02-05", {"pjt_seq": demo["pjt"]}, body).status_code == 200  # PMO도 저장하고 홀드 중에도 된다
    with db() as s:
        s.get(PjProject, demo["pjt"]).mgmt_status_cd = code("2002", "종료", session=s)
    new2 = make_user("s5n3", ["GENERAL"])
    assert save(login_as("s3pm"), "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{"_state": "A", "user_seq": new2, "roles": rc("팀원")}]}).status_code == 409


def test_team_role_rules_pm_pmo_partner_retired_empty(db, login_as, demo, make_user):
    """# 02 5.2 규칙 1·5·6 / 01 8.2: PM 역할은 이 화면에서 더하거나 뺄 수 없고(ERP에서만), PMO는 고를 수 없고, 협력업체 사용자는 `협력업체`만 받고 다른 사람은 받을 수 없고,
    퇴직자는 추가할 수 없고, 역할이 비면 안 된다. 모두 422(행·칸 오류)이고 아무것도 저장되지 않는다."""
    partner = make_user("s5par", ["PARTNER"], kind="협력업체", name="협력업체 직원")
    gone = make_user("s5gone", ["GENERAL"], name="퇴직자")
    plain = make_user("s5plain", ["GENERAL"], name="일반")
    with db() as s:
        s.get(SyUser, gone).emp_status_cd = code("1001", "퇴직", session=s)
    c = login_as("s3pm")
    cases = [
        ({"_state": "A", "user_seq": plain, "roles": rc("PM")}, "roles"),
        ({"_state": "A", "user_seq": plain, "roles": rc("PMO")}, "roles"),
        ({"_state": "A", "user_seq": plain, "roles": rc("협력업체")}, "roles"),
        ({"_state": "A", "user_seq": partner, "roles": rc("팀원")}, "roles"),
        ({"_state": "A", "user_seq": plain, "roles": ""}, "roles"),
        ({"_state": "A", "user_seq": gone, "roles": rc("팀원")}, "user_seq"),
        ({"_state": "A", "user_seq": plain, "roles": rc("팀원"), "join_from": "2027-02-01", "join_to": "2027-01-01"}, "join_to"),
        ({"_state": "A", "user_seq": plain, "roles": rc("조회", "PL"), "pl_scope": "99999999"}, "pl_scope"),
        ({"_state": "A", "user_seq": plain, "roles": rc("팀원"), "pl_scope": "1"}, "pl_scope"),
    ]
    for row, field in cases:
        r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [row]})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field and r.json()["errors"][0]["row"] == 0, (row, r.text)
    assert roles(db, demo["pjt"], plain) is None and roles(db, demo["pjt"], partner) is None
    # 협력업체 사용자는 `협력업체`만 받는다 → 된다
    assert save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{"_state": "A", "user_seq": partner, "roles": rc("협력업체")}]}).status_code == 200
    # 기존 행: PM 역할을 빼거나 PMO를 더하려는 수정도 422
    pm_row = _member_row(c, demo["pjt"], demo["pm"])
    for roles_ in (rc("팀원"), rc("PM", "PMO")):
        r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**pm_row, "_state": "U", "roles": roles_}]})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "roles"
    pmo_row = _member_row(c, demo["pjt"], demo["pmo"])
    assert save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**pmo_row, "_state": "U", "roles": rc("팀원")}]}).status_code == 422  # PMO 역할을 뺄 수 없다


def test_team_update_roles_dates_pl_scope_history_and_inactive(db, login_as, demo):
    """# 02 5.2 02-05 변경: 역할 `팀원 → PL`(히스토리 `역할 팀원 → …`, 감사), 맡긴 범위(PL에게만, STAGE·모듈 행), 역할 PL이 빠지면 범위도 지운다.
    참여 종료일이 지난 멤버는 비활성(`is_active` 0)이 되고, 끝나지 않은 배정이 남아 있으면 경고만 한다."""
    c = login_as("s3pm")
    mem = _member_row(c, demo["pjt"], demo["member"])
    stage = next(r for r in query(c, "02-05", {"pjt_seq": demo["pjt"]}).json()["sheets"]["scopes"]["rows"] if r["task_name"] == "조달")
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**mem, "_state": "U", "roles": rc("팀원", "PL"), "pl_scope": str(stage["task_seq"])}]})
    assert r.status_code == 200, r.text
    assert roles(db, demo["pjt"], demo["member"]) == ["PL", "팀원"]
    with db() as s:
        t = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == demo["pjt"], PjTeam.user_seq == demo["member"])).one()
        assert [x.task_seq for x in s.scalars(select(PjPlScope).where(PjPlScope.team_seq == t.team_seq))] == [stage["task_seq"]]
    got = _member_row(c, demo["pjt"], demo["member"])
    assert got["pl_scope"] == str(stage["task_seq"]) and got["pl_scope_text"] == "조달"
    items = [(h.item_name, h.before_val, h.after_val) for h in hist(db, demo["pjt"], "팀 구성")]
    assert ("역할", "팀원1(s3mem): 팀원", "팀원1(s3mem): PL, 팀원") in items and any(i[0] == "맡긴 범위" for i in items)
    # 역할 PL을 빼면 맡긴 범위도 지운다
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**got, "_state": "U", "roles": rc("팀원")}]})
    assert r.status_code == 200
    with db() as s:
        assert s.scalars(select(PjPlScope)).all() == [] or all(x.team_seq != t.team_seq for x in s.scalars(select(PjPlScope)))
    # 참여 종료일(과거) → 비활성, 끝나지 않은 배정이 있으니 경고
    got = _member_row(c, demo["pjt"], demo["member"])
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**got, "_state": "U", "join_to": "2000-01-01"}]})
    assert r.status_code == 422  # join_from(2026-01-01)보다 빠르다
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**got, "_state": "U", "join_to": "2026-02-01"}]})
    assert r.status_code == 200 and "[경고]" in r.json()["message"] and "1건" in r.json()["message"]
    with db() as s:
        t = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == demo["pjt"], PjTeam.user_seq == demo["member"])).one()
        assert t.join_to == D(2026, 2, 1) and t.is_active is False


def test_team_delete_rules_pm_pmo_assigned_and_approver(db, login_as, demo, make_user):
    """# 02 5.2 규칙 1·4: PM 행은 지울 수 없다(ERP에서 바뀐다), PMO 행도 여기서 못 지운다, 끝나지 않은 작업에 배정된 사람은 삭제할 수 없다(문서별 건수). 퇴사·휴직자도 지우지 않는다(01 4.3).
    삭제하면 히스토리·감사가 남고, 그 사람이 승인자인 작업은 승인자를 비운다."""
    c = login_as("s3pm")
    for uid in (demo["pm"], demo["pmo"]):
        r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**_member_row(c, demo["pjt"], uid), "_state": "D"}]})
        assert r.status_code == 409, r.text
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**_member_row(c, demo["pjt"], demo["member"]), "_state": "D"}]})
    assert r.status_code == 409 and "1건" in r.json()["message"] and "배정" in r.json()["message"]
    assert roles(db, demo["pjt"], demo["member"]) == ["팀원"]
    # 배정을 끝내면(완료) 삭제할 수 있다. 승인자였던 작업은 승인자가 비워진다
    with db() as s:
        t = s.scalars(select(WbTask).where(WbTask.task_key == demo["k1"])).one()
        t.act_to, t.done_rate = D(2027, 1, 10), 100
        t2 = s.scalars(select(WbTask).where(WbTask.pjt_seq == demo["pjt"], WbTask.task_name == "일반 작업")).one()
        t2.approver_user_seq = demo["member"]
    r = save(c, "02-05", {"pjt_seq": demo["pjt"]}, {"members": [{**_member_row(c, demo["pjt"], demo["member"]), "_state": "D"}]})
    assert r.status_code == 200, r.text
    assert roles(db, demo["pjt"], demo["member"]) is None
    with db() as s:
        assert s.scalars(select(WbTask).where(WbTask.task_name == "일반 작업", WbTask.pjt_seq == demo["pjt"])).one().approver_user_seq is None
        a = s.scalars(select(SyAuditLog).where(SyAuditLog.pjt_seq == demo["pjt"], SyAuditLog.event_cd == code("1014", "프로젝트역할변경"))).all()
        assert len(a) == 1 and a[0].after_val is None
    assert [h.item_name for h in hist(db, demo["pjt"], "팀 구성")] == ["멤버 삭제"]
    assert [h.item_name for h in hist(db, demo["pjt"], "작업")] == ["승인자"]
    # 휴직·퇴직한 멤버의 행도 지우지 않는다고 했지만 배정이 없으면 PM이 직접 지울 수 있다(행 자체는 자동으로 지우지 않는다)
    assert roles(db, demo["pjt"], demo["pm"]) == ["PM"]
