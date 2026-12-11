"""02 9.1 IF-PMS-02 프로젝트 생성(생성 처리 1~6), IF-PMS-03 변경·종료(변경·종료 처리 표, 완료 점검 표).

본문은 ERP가 실제로 보내는 모양이다(`erp/modules/pj/project_services.py`의 `build_create_payload`·`build_event_payload`, 키 이름·중첩·날짜 글·정수 등급).
서명한 요청으로 주소를 부른다(`/if/v1/pms/projects`, `/if/v1/pms/projects/{번호}/events`). 시험용 코드(`TSTE…`, 사용자ID `ie…`)는 시연과 겹치지 않게 짓는다.
"""

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.outbox import held_count
from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.pj import lock
from pms.modules.pj.models import PjErpEvent, PjHistory, PjProject, PjStatusHist, PjTeam, PjTeamRole, PjType, WbTask
from pms.modules.sy.models import IfAccount, IfLog, IfOutbox, NtItem, NtRule, SyUser

from .pjkit import mk, patch, team

CREATE = "/if/v1/pms/projects"


# ---------------------------------------------------------------- ERP 본문 견본 (project_services.build_create_payload / build_event_payload)


def erp_create(no="TSTE-001", **over) -> dict:
    body = {
        "pjt_no": no, "rev": "00", "pjt_name": "시험 복합 2단계 HRSG 제작",
        "type": {"type_seq": 9101, "type_name": "시험 신규 유형"},
        "sales_basis": {"code": "7001001", "name": "매출과연계"},
        "cust": {"cust_cd": "C00001", "cust_name": "시험에너지(주)"},
        "dom_exp": {"code": "1103001", "name": "국내"},
        "plan_from": "2027-03-02", "plan_to": "2027-09-30", "contract_from": "2027-03-02", "contract_to": "2027-12-31",
        "resp_dept_cd": "TSTIE1", "resp_emp_no": "ieresp", "pm_emp_no": "iepm",
        "deliv_items": [{"serl": 1, "deliv_plan_date": "2027-03-31", "item_no": "TSTU1", "item_name": "HRSG 1호기", "spec": None,
                         "unit_no": "TSTU1", "qty": 1, "non_sales_yn": False},
                        {"serl": 2, "deliv_plan_date": "2027-05-31", "item_no": "TSTU2", "item_name": "HRSG 2호기", "spec": "대형",
                         "unit_no": "TSTU2", "qty": "1.5", "non_sales_yn": False}],
        "units": [{"unit_order": 1, "unit_no": "TSTU1", "unit_name": "1호기", "deliv_plan_date": "2027-03-31"},
                  {"unit_order": 2, "unit_no": "TSTU2", "unit_name": "2호기", "deliv_plan_date": "2027-05-31"}],
        "sec_grade": 3, "data_origin": 1, "changed_at": "2027-01-05T10:00:00",
    }
    body.update(over)
    return body


def erp_event(no, state, seq, rev="01", **changed) -> dict:
    body = {"pjt_no": no, "rev": rev, "state": {"code": {"확정": "7003002", "완료": "7003003", "중단": "7003004"}[state], "name": state},
            "state_seq": seq, "rev_reason": "고객 요청", "changed_items": sorted(changed), "sec_grade": 3, "data_origin": 1,
            "changed_at": "2027-02-01T09:00:00"}
    body.update(changed)
    return body


# ---------------------------------------------------------------- 도우미


@pytest.fixture()
def key(db):
    with db() as s:
        return accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())


def post(client, raw, path, payload, *, request_id=None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    return client.post(path, content=body, headers=sign_headers("erp-to-pms", derive_sign_key(raw), body, method="POST", url=path,
                                                                    request_id=request_id))


def ev_path(no):
    return f"/if/v1/pms/projects/{no}/events"


@pytest.fixture()
def org(db, make_user, make_dept):
    dept = make_dept("TSTIE1", "시험 사업관리본부")
    pm = make_user("iepm", ["PM"], name="시험PM", dept_seq=dept)
    resp = make_user("ieresp", ["GENERAL"], name="시험책임자", dept_seq=dept)
    return {"dept": dept, "pm": pm, "resp": resp}


def proj(db, no) -> PjProject:
    with db() as s:
        return s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).one()


def roles_of(db, no, user_seq) -> list[str]:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).one()
        t = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == p.pjt_seq, PjTeam.user_seq == user_seq)).first()
        if t is None:
            return []
        return sorted(code_name(r.role_cd) for r in s.scalars(select(PjTeamRole).where(PjTeamRole.team_seq == t.team_seq)))


def notes(db, rule_cd, user_seq=None, like=None) -> list[NtItem]:
    with db() as s:
        q = select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd)
        if user_seq is not None:
            q = q.where(NtItem.recipient_seq == user_seq)
        rows = list(s.scalars(q))
        return [r for r in rows if like is None or like in (r.message or "")]


def hist(db, no, kind=None) -> list[PjHistory]:
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).one()
        q = select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq).order_by(PjHistory.hist_seq)
        rows = list(s.scalars(q))
        return [r for r in rows if kind is None or code_name(r.kind_cd) == kind]


def events(db, no) -> list[PjErpEvent]:
    with db() as s:
        return list(s.scalars(select(PjErpEvent).where(PjErpEvent.erp_pjt_no == no).order_by(PjErpEvent.event_seq)))


def created(client, key, db, org, no="TSTE-001", **over):
    r = post(client, key, CREATE, erp_create(no, **over))
    assert r.status_code == 200, r.text
    return r


# ---------------------------------------------------------------- 생성 처리 (9.1절 1~6)


def test_create_with_erp_shaped_body_builds_project_team_root_history_event(client, key, db, org):
    """# 02 9.1 생성 3: 판정 상태 시작전, 관리 상태 진행, PROJECT 행 하나(계획 = ERP 계획기간), 팀 구성(PM, 책임자 조회), 히스토리 연동(SYSTEM-ERP),
    pj_erp_event 한 줄(if_request_id). 구분은 내외구분에서, 등급·출처는 정수를 코드로."""
    rid = str(uuid.uuid4())
    r = post(client, key, CREATE, erp_create(), request_id=rid)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 1 and j["errors"] == [] and j["warnings"] == []
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-001")).one()
        assert (code_name(p.status_cd), code_name(p.mgmt_status_cd), code_name(p.kind_cd)) == ("시작전", "진행", "국내 수주")
        assert (p.erp_rev, p.pjt_name, p.cust_cd, p.cust_name, p.dom_exp_cd) == ("00", "시험 복합 2단계 HRSG 제작", "C00001", "시험에너지(주)", "1103001")
        assert (p.erp_plan_from, p.erp_plan_to, p.contract_to) == (date(2027, 3, 2), date(2027, 9, 30), date(2027, 12, 31))
        assert (p.pm_user_seq, p.pm_emp_no, p.resp_user_seq, p.resp_emp_no, p.resp_dept_cd) == (org["pm"], "iepm", org["resp"], "ieresp", "TSTIE1")
        assert p.resp_dept_seq == org["dept"] and p.biz_unit_cd  # ERP가 사업단위를 보내지 않아 책임부서의 사업부로 채운다
        assert (code_name(p.sec_grade_cd), code_name(p.data_origin_cd)) == ("대외비", "자사")
        assert p.auto_schedule_yn is True and p.is_major is True and p.erp_state_seq is None and p.erp_change_pending is False
        tasks = list(s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)))
        assert len(tasks) == 1 and code_name(tasks[0].task_type_cd) == "PROJECT" and tasks[0].parent_seq is None
        assert (tasks[0].task_name, tasks[0].plan_from, tasks[0].plan_to, tasks[0].depth, tasks[0].disp_id) == (p.pjt_name, date(2027, 3, 2), date(2027, 9, 30), 0, 1)
        ev = s.scalars(select(PjErpEvent).where(PjErpEvent.pjt_seq == p.pjt_seq)).one()
        assert (ev.if_no, ev.if_request_id, code_name(ev.action_cd), code_name(ev.result_cd), ev.erp_rev) == ("IF-PMS-02", rid, "생성", "반영", "00")
        sys_erp = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "SYSTEM-ERP")).one()
        hs = list(s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq)))
        assert hs and all(h.by_user_seq == sys_erp and h.path_cd == "연동" for h in hs)
        assert {code_name(h.kind_cd) for h in hs} >= {"프로젝트 정보", "연동", "팀 구성"}
        assert any(h.item_name == "프로젝트 생성" for h in hs)
        # 판정 상태 이력 줄은 아직 없다(PJ.STATUS 배치가 처음 판정할 때 남긴다)
        assert s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq)).first() is None
    assert roles_of(db, "TSTE-001", org["pm"]) == ["PM"] and roles_of(db, "TSTE-001", org["resp"]) == ["조회"]
    with db() as s:
        tm = {t.user_seq: t for t in s.scalars(select(PjTeam).where(PjTeam.pjt_seq == proj(db, "TSTE-001").pjt_seq))}
        assert all(t.source_cd == "ERP" and t.is_active and t.join_from for t in tm.values())


def test_create_passes_units_and_deliv_items_to_05_and_records_changed_units(client, key, db, org):
    """# 02 9.1 생성 4·표: 호기·납품품목은 05 `save_units`에 차수·인터페이스 번호·등급·출처와 함께 넘기고, 돌려받은 바뀐 호기 목록을 히스토리 `프로젝트 정보`에 쓴다."""
    created(client, key, db, org)
    from pms.modules.mf import services as mf

    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-001")).one()
        units = mf.list_units(s, pjt_seq=p.pjt_seq)
        assert [(u["erp_unit_no"], u["unit_name"], u["due_date"]) for u in units] == [("TSTU1", "1호기", date(2027, 3, 31)),
                                                                                       ("TSTU2", "2호기", date(2027, 5, 31))]
        from pms.modules.mf.models import MfDelivItem, MfUnit

        items = list(s.scalars(select(MfDelivItem).where(MfDelivItem.pjt_seq == p.pjt_seq).order_by(MfDelivItem.erp_serl)))
        assert [(i.erp_serl, i.item_no) for i in items] == [(1, "TSTU1"), (2, "TSTU2")]
        assert items[0].deliv_kind_name is None and items[0].qty_unit is None  # ERP가 납품구분·단위를 아직 보내지 않는다
        assert {code_name(u.sec_grade) for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == p.pjt_seq))} == {"대외비"}
    adds = [h for h in hist(db, "TSTE-001", "프로젝트 정보") if h.item_name == "호기 추가"]
    assert sorted(h.after_val for h in adds) == ["TSTU1", "TSTU2"]


def test_create_same_project_twice_is_applied_once_and_overwrites_without_touching_status_or_wbs(client, key, db, org):
    """# 02 9.1 생성 1: 같은 프로젝트번호가 있으면 받은 값으로 덮어쓰고(관리 상태·WBS는 그대로) 반영. 같은 것을 두 번 받아도 한 번만 반영된다.
    팀 구성 행·PJ-NEW 알림이 늘지 않는다."""
    created(client, key, db, org)
    with db() as s:  # 사람이 이미 WBS를 만들고 홀드로 돌려 둔 상태
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-001")).one()
        r0 = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)).one()
        mk(s, p.pjt_seq, "손으로 만든 작업", r0, frm=date(2027, 4, 1), to=date(2027, 4, 10))
        p.mgmt_status_cd = code("2002", "홀드", session=s)
        p.is_major = False
    r = post(client, key, CREATE, erp_create(pjt_name="이름이 바뀐 프로젝트"))
    assert r.status_code == 200 and r.json()["processed"] == 1
    p = proj(db, "TSTE-001")
    assert p.pjt_name == "이름이 바뀐 프로젝트" and code_name(p.mgmt_status_cd) == "홀드" and p.is_major is False
    with db() as s:
        tasks = list(s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)))
        assert len(tasks) == 2 and sum(1 for t in tasks if t.task_name == "손으로 만든 작업") == 1
        assert s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one().task_name == "이름이 바뀐 프로젝트"
        assert len(list(s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-001")))) == 1
        assert len(list(s.scalars(select(PjTeam).where(PjTeam.pjt_seq == p.pjt_seq)))) == 2
    assert len(notes(db, "PJ-NEW", org["pm"])) == 1
    assert [code_name(e.result_cd) for e in events(db, "TSTE-001")] == ["반영", "반영"]
    assert any(h.item_name == "프로젝트 명" and h.before_val == "시험 복합 2단계 HRSG 제작" for h in hist(db, "TSTE-001", "프로젝트 정보"))
    # 5.1 규칙 낮출 수 없다: 이미 대외비인 프로젝트에 사내 등급이 와도 대외비로 둔다
    r = post(client, key, CREATE, erp_create(sec_grade=2))
    assert r.status_code == 200 and code_name(proj(db, "TSTE-001").sec_grade_cd) == "대외비"


def test_create_pm_not_found_is_422_user_not_found_and_nothing_is_created(client, key, db, org):
    """# 02 9.1 생성 2: PM 사번을 01에서 못 찾으면 프로젝트를 만들지 않고 422 `user_not_found`. ERP는 본문 `code`(또는 `errors[].code`)로 읽는다.
    거부는 `pj_erp_event`(프로젝트 비움)에 남는다."""
    r = post(client, key, CREATE, erp_create("TSTE-002", pm_emp_no="nobody99"))
    assert r.status_code == 422, r.text
    j = r.json()
    assert j["code"] == "user_not_found" and j["result"] == "error" and "nobody99" in j["message"] and j["errors"]
    with db() as s:
        assert s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-002")).first() is None
        assert s.scalars(select(PjType).where(PjType.erp_type_cd == "9101")).first() is None  # 유형도 만들지 않았다
    ev = events(db, "TSTE-002")
    assert len(ev) == 1 and ev[0].pjt_seq is None and code_name(ev[0].result_cd) == "거부" and ev[0].reject_codes == "user_not_found"
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-02").order_by(IfLog.log_seq.desc())).first()
        assert lg.http_status == 422
    # 사용자 동기화 뒤 다시 보내면 만들어진다
    assert post(client, key, CREATE, erp_create("TSTE-002", pm_emp_no="iepm")).status_code == 200
    assert proj(db, "TSTE-002").pm_user_seq == org["pm"]


def test_create_without_pm_emp_no_is_user_not_found_too(client, key, db, org):
    """# 02 9.1 생성 2: PM이 아예 없는 본문도 같다."""
    body = erp_create("TSTE-003")
    body["pm_emp_no"] = None
    assert post(client, key, CREATE, body).json()["code"] == "user_not_found"


def test_create_resp_not_found_is_a_warning_only(client, key, db, org):
    """# 02 9.1 생성 2: 책임자를 못 찾으면 비워 두고 경고만. 책임자가 PM과 같은 사람이면 조회 역할을 넣지 않는다(02-05 규칙 2)."""
    r = post(client, key, CREATE, erp_create("TSTE-004", resp_emp_no="ghost01"))
    assert r.status_code == 200
    assert any("ghost01" in w for w in r.json()["warnings"])
    p = proj(db, "TSTE-004")
    assert p.resp_user_seq is None and p.resp_emp_no == "ghost01"
    with db() as s:
        assert len(list(s.scalars(select(PjTeam).where(PjTeam.pjt_seq == p.pjt_seq)))) == 1  # PM뿐
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-02").order_by(IfLog.log_seq.desc())).first()
        assert code_name(lg.pms_result_cd) == "경고"
    assert post(client, key, CREATE, erp_create("TSTE-005", resp_emp_no="iepm")).status_code == 200
    assert roles_of(db, "TSTE-005", org["pm"]) == ["PM"]  # PM과 같은 사람이므로 조회가 붙지 않는다


def test_create_project_type_by_code_by_name_or_auto_created(client, key, db, org):
    """# 02 9.1 표 프로젝트유형 / 02-13 규칙 4: ERP는 `type_seq`·`type_name`을 보낸다. `erp_type_cd`로 찾고, 없으면 이름이 같은 유형에 코드를 채우고,
    그래도 없으면 자동 생성(STAGE 체크 없음·기본 템플릿 없음)하며 시스템 관리자에게 `PJ-TYPE-NEW`."""
    sysadm = org_sysadmin(db)
    # ③ 처음 보는 유형 → 자동 생성
    created(client, key, db, org, "TSTE-010")
    with db() as s:
        t = s.scalars(select(PjType).where(PjType.erp_type_cd == "9101")).one()
        assert (t.type_name, t.is_auto_created, t.use_yn, t.default_tmpl_seq) == ("시험 신규 유형", True, True, None)
        assert proj(db, "TSTE-010").type_seq == t.type_seq
    assert len(notes(db, "PJ-TYPE-NEW", sysadm, "시험 신규 유형")) == 1
    # ① 같은 유형 코드 → 그 유형
    created(client, key, db, org, "TSTE-011")
    with db() as s:
        assert proj(db, "TSTE-011").type_seq == s.scalars(select(PjType.type_seq).where(PjType.erp_type_cd == "9101")).one()
        assert len(list(s.scalars(select(PjType).where(PjType.type_name == "시험 신규 유형")))) == 1
    assert len(notes(db, "PJ-TYPE-NEW", sysadm, "시험 신규 유형")) == 1  # 알림은 처음 한 번만
    # ② 코드는 모르지만 이름이 같은 seed 유형 → 그 유형에 ERP 코드를 채운다(새로 만들지 않는다)
    with db() as s:
        seeded = s.scalars(select(PjType).where(PjType.type_name == "보일러 제작(설치감독 포함)")).one()
        n_before, seeded_seq = len(list(s.scalars(select(PjType)))), seeded.type_seq
        assert seeded.erp_type_cd is None
    created(client, key, db, org, "TSTE-012", type={"type_seq": 9102, "type_name": "보일러 제작(설치감독 포함)"})
    with db() as s:
        assert s.get(PjType, seeded_seq).erp_type_cd == "9102" and s.get(PjType, seeded_seq).is_auto_created is False
        assert len(list(s.scalars(select(PjType)))) == n_before
        assert proj(db, "TSTE-012").type_seq == seeded_seq
    assert notes(db, "PJ-TYPE-NEW", sysadm, "보일러 제작") == []


def org_sysadmin(db) -> int:
    """`PJ-TYPE-NEW`를 받는 시스템 관리자 한 명(계정이 `사용`인 `SYSADMIN` 구성원)."""
    from pms.modules.sy.services import group_members

    with db() as s:
        return group_members("SYSADMIN", session=s)[0]


def test_create_save_units_failure_rolls_everything_back(client, key, db, org):
    """# 02 9.1 생성 4: 05 `save_units`가 실패하면 전체를 되돌리고 실패로 응답한다(같은 트랜잭션). 호기번호 없는 호기는 05가 거부한다."""
    bad = erp_create("TSTE-020", units=[{"unit_order": 1, "unit_name": "번호 없음", "deliv_plan_date": "2027-03-31"}])
    r = post(client, key, CREATE, bad)
    assert r.status_code == 422, r.text
    assert "호기" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-020")).first() is None
        assert s.scalars(select(PjType).where(PjType.erp_type_cd == "9101")).first() is None
        assert s.scalars(select(PjErpEvent).where(PjErpEvent.erp_pjt_no == "TSTE-020")).first() is None
        assert s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "PJ-NEW", NtItem.message.contains("TSTE-020"))).first() is None


def test_create_notifies_pm_with_pj_new_and_links_to_wbs(client, key, db, org):
    """# 02 9.1 생성 5: PM에게 `PJ-NEW` "새 프로젝트 (프로젝트명)이 생성되었습니다. WBS를 만들어 주세요"(바로가기 02-06)."""
    created(client, key, db, org)
    items = notes(db, "PJ-NEW", org["pm"])
    assert len(items) == 1 and items[0].message == "새 프로젝트 시험 복합 2단계 HRSG 제작이 생성되었습니다. WBS를 만들어 주세요"
    assert items[0].link_url.endswith(f"/projects/{proj(db, 'TSTE-001').pjt_seq}/tasks")


def test_create_releases_held_inbound_for_the_project(client, key, db, org):
    """# 02 9.1 생성 6: 프로젝트보다 먼저 와서 보류된 수신을 `release_hold("프로젝트 없음 번호")`로 푼다. 보류 건은 대기로 돌아간다.
    # 01 4.8 보류된 IF-PMS-03은 프로젝트가 생기면 다시 처리되고(경로 변수 없이 본문의 pjt_no로) 반영된다."""
    r = post(client, key, ev_path("TSTE-030"), erp_event("TSTE-030", "확정", 1, plan_to="2027-10-31"))
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert held_count("프로젝트 없음 TSTE-030", session=s) == 1
    created(client, key, db, org, "TSTE-030")
    with db() as s:
        assert held_count("프로젝트 없음 TSTE-030", session=s) == 0
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-03", IfOutbox.if_key.like("TSTE-030%"))).one()
        assert code_name(row.state_cd) == "대기"
        from plant_common.integration.inbound import process_held

        assert process_held(s, row) == "success"
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TSTE-030")).one()
        assert p.erp_plan_to == date(2027, 10, 31) and p.erp_change_pending is True and p.erp_state_seq == 1


def test_create_rejects_bad_signature_duplicate_request_and_bad_body(client, key, db, org):
    """# 연동 계약 6 인증·응답: 서명이 틀리면 401, 같은 요청 ID는 409, 필수 값이 없으면 422."""
    assert post(client, "wrong-key-0123456789abcdefghij", CREATE, erp_create("TSTE-040")).status_code == 401
    rid = str(uuid.uuid4())
    assert post(client, key, CREATE, erp_create("TSTE-040"), request_id=rid).status_code == 200
    assert post(client, key, CREATE, erp_create("TSTE-040"), request_id=rid).status_code == 409
    r = post(client, key, CREATE, {"pjt_name": "번호 없음", "pm_emp_no": "iepm"})
    assert r.status_code == 422 and "pjt_no" in r.json()["message"]
    r = post(client, key, CREATE, erp_create("TSTE-041", sec_grade=9))
    assert r.status_code == 422 and "sec_grade" in r.json()["message"]
    r = post(client, key, CREATE, erp_create("TSTE-042", type=None))
    assert r.status_code == 422


# ---------------------------------------------------------------- 변경·종료 처리 (9.1절 표)


@pytest.fixture()
def pj1(client, key, db, org):
    created(client, key, db, org, "TSTE-100")
    return "TSTE-100"


def test_event_old_or_equal_state_seq_is_ignored_with_200(client, key, db, org, pj1):
    """# 02 9.1 순번 검사: 상태 변경 순번이 `erp_state_seq` 이하면 아무것도 하지 않고 `무시`로 200 응답."""
    r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", 2, rev="01", plan_to="2027-10-31"))
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert proj(db, pj1).erp_state_seq == 2
    for seq in (2, 1):
        r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", seq, rev="02", plan_to="2028-01-31"))
        assert r.status_code == 200 and r.json()["processed"] == 0 and r.json()["skipped"] == 1
    p = proj(db, pj1)
    assert p.erp_plan_to == date(2027, 10, 31) and p.erp_rev == "01" and p.erp_state_seq == 2
    ev = events(db, pj1)
    assert [code_name(e.result_cd) for e in ev] == ["반영", "반영", "무시", "무시"]
    assert any(h.item_name.startswith("차수 변경 무시") for h in hist(db, pj1, "연동"))


def test_event_revision_updates_erp_fields_only_notifies_and_sets_pending(client, key, db, org, pj1):
    """# 02 9.1 차수 변경: 바뀐 항목(기간·납품예정일·호기)만 반영. 기간은 ERP 칸만 바꾸고 WBS 계획은 건드리지 않는다. 납품예정일·호기는 05 `save_units`로.
    `erp_change_pending = 1`, PM에게 `PJ-ERP-CHANGE`, `pj_erp_event`, 히스토리 `프로젝트 정보`(계획기간·납품예정일·호기)."""
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == pj1)).one()
        r0 = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        t = mk(s, p.pjt_seq, "작업", r0, frm=date(2027, 4, 1), to=date(2027, 4, 10))
        key_t = t.task_key
    ch = {"plan_from": "2027-03-02", "plan_to": "2027-11-30", "contract_from": "2027-03-02", "contract_to": "2028-01-31",
          "deliv_items": [{"serl": 1, "deliv_plan_date": "2027-04-30", "item_no": "TSTU1", "item_name": "HRSG 1호기", "spec": None, "unit_no": "TSTU1",
                           "qty": 1, "non_sales_yn": False}],
          "units": [{"unit_order": 1, "unit_no": "TSTU1", "unit_name": "1호기", "deliv_plan_date": "2027-04-30"},
                    {"unit_order": 2, "unit_no": "TSTU2", "unit_name": "2호기", "deliv_plan_date": "2027-05-31"},
                    {"unit_order": 3, "unit_no": "TSTU3", "unit_name": "3호기", "deliv_plan_date": "2027-08-31"}]}
    r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", 1, rev="01", **ch))
    assert r.status_code == 200, r.text
    assert r.json()["processed"] == 1 and r.json()["errors"] == []
    p = proj(db, pj1)
    assert (p.erp_plan_to, p.contract_to, p.erp_rev, p.erp_state_seq, p.erp_change_pending) == (date(2027, 11, 30), date(2028, 1, 31), "01", 1, True)
    assert code_name(p.mgmt_status_cd) == "진행"
    with db() as s:  # WBS 계획은 그대로
        t = s.scalars(select(WbTask).where(WbTask.task_key == key_t)).one()
        assert (t.plan_from, t.plan_to) == (date(2027, 4, 1), date(2027, 4, 10))
        root_ = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        assert root_.plan_to == date(2027, 9, 30)
        from pms.modules.mf import services as mf

        us = {u["erp_unit_no"]: u for u in mf.list_units(s, pjt_seq=p.pjt_seq)}
        assert us["TSTU1"]["due_date"] == date(2027, 4, 30) and "TSTU3" in us
    items = notes(db, "PJ-ERP-CHANGE", org["pm"])
    assert len(items) == 1 and "01" in items[0].message and "계획기간" in items[0].message and "호기" in items[0].message
    info = {h.item_name: h for h in hist(db, pj1, "프로젝트 정보")}
    assert info["계획기간(ERP)"].after_val == "2027-03-02 ~ 2027-11-30" and info["계획기간(ERP)"].before_val == "2027-03-02 ~ 2027-09-30"
    assert info["납품예정일"].after_val == "2027-04-30" and info["호기 추가"].after_val == "TSTU3"
    e = events(db, pj1)[-1]
    assert (code_name(e.action_cd), code_name(e.result_cd), e.erp_rev, e.state_seq) == ("차수 변경", "반영", "01", 1)
    assert "계획기간" in e.changed_items and "납품예정일" in e.changed_items and "호기" in e.changed_items


def test_event_pm_change_swaps_roles_clears_approvers_and_clears_pmo_if_same(client, key, db, org, pj1, make_user):
    """# 02 9.1 차수 변경 PM 교체 / 02-05 규칙 1: 새 사람에게 역할 PM, 앞 PM은 PM이 빠지고 팀원이 붙고, 앞 PM이 승인자인 작업은 승인자를 비운다.
    # 02-04 규칙 2: 새 PM이 지금 PMO와 같으면 PMO 칸을 비우고 `PJ-PMO-CLEARED`(PM, PMO 권한그룹)."""
    new_pm = make_user("ienpm", ["PM"], name="새PM")
    pmo_member = make_user("iepmog", ["PMO"], name="PMO그룹원")
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == pj1)).one()
        r0 = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        t = mk(s, p.pjt_seq, "승인자 있는 작업", r0, frm=date(2027, 4, 1), to=date(2027, 4, 10), approver_user_seq=org["pm"])
        t2 = mk(s, p.pjt_seq, "다른 승인자", r0, frm=date(2027, 4, 1), to=date(2027, 4, 10), approver_user_seq=org["resp"])
        k1, k2 = t.task_key, t2.task_key
        # 새 PM이 이미 PMO로 지정된 상태
        p.pmo_user_seq = new_pm
        team(s, p.pjt_seq, new_pm, "PMO")
    r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", 1, pm_emp_no="ienpm"))
    assert r.status_code == 200, r.text
    p = proj(db, pj1)
    assert (p.pm_user_seq, p.pm_emp_no, p.pmo_user_seq) == (new_pm, "ienpm", None)
    assert roles_of(db, pj1, new_pm) == ["PM"]  # PMO 역할은 빠지고 PM이 붙는다
    assert roles_of(db, pj1, org["pm"]) == ["팀원"]
    with db() as s:
        assert s.scalars(select(WbTask).where(WbTask.task_key == k1)).one().approver_user_seq is None
        assert s.scalars(select(WbTask).where(WbTask.task_key == k2)).one().approver_user_seq == org["resp"]
    assert len(notes(db, "PJ-PMO-CLEARED", new_pm)) == 1 and len(notes(db, "PJ-PMO-CLEARED", pmo_member)) == 1
    assert len(notes(db, "PJ-ERP-CHANGE", new_pm)) == 1  # 알림은 새 PM에게
    items = {h.item_name for h in hist(db, pj1, "프로젝트 정보")}
    assert {"PM(ERP)", "PMO"} <= items
    assert any(h.item_name == "승인자" for h in hist(db, pj1, "작업"))


def test_event_pm_change_unknown_pm_is_422_and_changes_nothing(client, key, db, org, pj1):
    """# 02 9.1 / 연동 계약 4.2: 바뀐 PM 사번을 못 찾으면 422 `user_not_found`. 아무것도 바뀌지 않고 거부가 남는다."""
    r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", 1, pm_emp_no="nobody77", plan_to="2028-01-01"))
    assert r.status_code == 422 and r.json()["code"] == "user_not_found"
    p = proj(db, pj1)
    assert p.pm_user_seq == org["pm"] and p.erp_plan_to == date(2027, 9, 30) and p.erp_state_seq is None
    assert code_name(events(db, pj1)[-1].result_cd) == "거부"


# ---------------------------------------------------------------- 완료 점검


def _gates(count, reason="GR6 납품 확인 게이트가 대기 상태입니다"):
    return lambda s, pjt_seq: {"pjt_seq": pjt_seq, "count": count, "gates": [], "reason": reason if count else ""}


def _wk_counts(pending):
    return lambda s, pjt_seq: {"pending_req_cnt": pending, "open_overrun_cnt": 3, "effective_overrun_cnt": 3, "active_catchup_cnt": 1}


def _issues(n):
    return lambda s, **kw: {"open_count": n, "total": n}


def test_done_rejected_with_gate_open_and_approval_pending_409(client, key, db, org, pj1, monkeypatch):
    """# 02 9.1 완료 점검: 열린 게이트(`GATE_OPEN`, 메시지는 04가 준 사유)와 진행중 승인 요청(`APPROVAL_PENDING`)은 거부(409). ERP는 완료를 되돌린다.
    유효 Over-run·진행 Catch-Up은 거부 사유가 아니다. 거부는 `pj_erp_event`·히스토리 `연동`에 남고 프로젝트는 그대로이며 순번을 올리지 않는다(ERP가 같은 순번으로 다시 보낼 수 있다)."""
    patch(monkeypatch, "gr", gate_open_list=_gates(1))
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(2))
    r = post(client, key, ev_path(pj1), erp_event(pj1, "완료", 1))
    assert r.status_code == 409, r.text
    j = r.json()
    assert j["result"] == "error" and j["code"] == "GATE_OPEN" and j["processed"] == 0
    assert [x["code"] for x in j["reasons"]] == ["GATE_OPEN", "APPROVAL_PENDING"]
    assert j["reasons"][0] == {"code": "GATE_OPEN", "count": 1, "message": "GR6 납품 확인 게이트가 대기 상태입니다"}
    assert j["reasons"][1] == {"code": "APPROVAL_PENDING", "count": 2, "message": "작업 승인 요청 2건이 진행중입니다"}
    assert "GR6 납품 확인 게이트가 대기 상태입니다" in j["errors"][0] and "APPROVAL_PENDING" in j["errors"][0]  # ERP가 읽는 errors[]
    p = proj(db, pj1)
    assert code_name(p.mgmt_status_cd) == "진행" and p.closed_at is None and p.erp_state_seq is None
    e = events(db, pj1)[-1]
    assert (code_name(e.action_cd), code_name(e.result_cd), e.reject_codes, e.state_seq) == ("완료", "거부", "GATE_OPEN,APPROVAL_PENDING", 1)
    assert "GR6" in e.reject_text and "작업 승인 요청 2건" in e.reject_text
    assert any(h.item_name == "완료 요청 거부: GATE_OPEN,APPROVAL_PENDING" for h in hist(db, pj1, "연동"))
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-03").order_by(IfLog.log_seq.desc())).first()
        assert lg.http_status == 409
    # 사유 하나만 걸려도 거부(승인 요청만): 유효 Over-run 3·진행 Catch-Up 1은 세지 않는다
    patch(monkeypatch, "gr", gate_open_list=_gates(0))
    r = post(client, key, ev_path(pj1), erp_event(pj1, "완료", 1))
    assert r.status_code == 409 and [x["code"] for x in r.json()["reasons"]] == ["APPROVAL_PENDING"]
    # 걸린 것이 없어지면 같은 순번으로 다시 보내도 받아들인다
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(0))
    assert post(client, key, ev_path(pj1), erp_event(pj1, "완료", 1)).status_code == 200


def test_done_passes_with_task_and_issue_warnings_and_closes_the_project(client, key, db, org, pj1, monkeypatch):
    """# 02 9.1 완료: 통과하면 관리 상태 `종료`, 판정 상태 `종료`, 편집 잠금 강제 해제, `closed_at`, 03 `wk_on_project_status`. 열린 작업·이슈(`TASK_OPEN`·`ISSUE_OPEN`)는
    경고로 받아들인다(200, `errors[]`에 `level: warn`). 경고는 `pj_erp_event`가 아니라 히스토리 `연동`에도 남는다."""
    calls = []
    patch(monkeypatch, "gr", gate_open_list=_gates(0), issue_summary=_issues(2))
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(0), wk_on_project_status=lambda s, **kw: calls.append(kw) or {})
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == pj1)).one()
        r0 = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        mk(s, p.pjt_seq, "끝난 작업", r0, frm=date(2027, 4, 1), to=date(2027, 4, 10), rate=100, act=(date(2027, 4, 1), date(2027, 4, 9)))
        mk(s, p.pjt_seq, "안 끝난 작업", r0, frm=date(2027, 4, 11), to=date(2027, 4, 20), rate=40)
        mk(s, p.pjt_seq, "또 안 끝난 작업", r0, frm=date(2027, 4, 21), to=date(2027, 4, 30))
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=org["pm"], session_id="W1")
    r = post(client, key, ev_path(pj1), erp_event(pj1, "완료", 1))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["processed"] == 1 and [(e["code"], e["count"], e["level"]) for e in j["errors"]] == [("TASK_OPEN", 2, "warn"), ("ISSUE_OPEN", 2, "warn")]
    assert all(e["message"] for e in j["errors"]) and len(j["warnings"]) == 2
    p = proj(db, pj1)
    assert (code_name(p.mgmt_status_cd), code_name(p.status_cd), p.erp_state_seq) == ("종료", "종료", 1) and p.closed_at is not None
    with db() as s:
        from pms.modules.pj.models import PjEditLock

        assert s.get(PjEditLock, p.pjt_seq) is None
        sh = s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq).order_by(PjStatusHist.hist_seq.desc())).first()
        assert code_name(sh.to_status_cd) == "종료" and code_name(sh.reason_cd) == "ERP 완료" and sh.changed_at == p.closed_at
    assert calls == [{"pjt_seq": p.pjt_seq, "mgmt_status": "종료"}]
    e = events(db, pj1)[-1]
    assert (code_name(e.action_cd), code_name(e.result_cd)) == ("완료", "반영")
    assert {h.item_name for h in hist(db, pj1, "연동")} >= {"완료 반영", "완료 경고: TASK_OPEN", "완료 경고: ISSUE_OPEN"}
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-03").order_by(IfLog.log_seq.desc())).first()
        assert lg.http_status == 200 and code_name(lg.pms_result_cd) == "경고"


def test_done_passes_cleanly_when_nothing_is_open(client, key, db, org, pj1, monkeypatch):
    """# 02 9.1 완료 점검: 걸린 것이 없으면 경고도 없이 200."""
    patch(monkeypatch, "gr", gate_open_list=_gates(0), issue_summary=_issues(0))
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(0))
    r = post(client, key, ev_path(pj1), erp_event(pj1, "완료", 1))
    assert r.status_code == 200 and r.json()["errors"] == [] and r.json()["warnings"] == []
    assert code_name(proj(db, pj1).mgmt_status_cd) == "종료"


def test_hold_and_cancel_flow_rejudges_and_calls_03(client, key, db, org, pj1, monkeypatch):
    """# 02 9.1 중단 → 홀드(상태 홀드), 완료취소·중단취소(상태 확정 + 지금 관리 상태로 가른다) → 관리 상태 진행 → 7.10으로 다시 판정, 03 `wk_on_project_status`."""
    calls = []
    patch(monkeypatch, "gr", gate_open_list=_gates(0), issue_summary=_issues(0))
    patch(monkeypatch, "wk", wk_open_counts=_wk_counts(0), wk_on_project_status=lambda s, **kw: calls.append((kw["mgmt_status"])) or {})
    assert post(client, key, ev_path(pj1), erp_event(pj1, "중단", 1)).status_code == 200
    p = proj(db, pj1)
    assert (code_name(p.mgmt_status_cd), code_name(p.status_cd)) == ("홀드", "홀드")
    assert post(client, key, ev_path(pj1), erp_event(pj1, "확정", 2)).status_code == 200  # 중단취소
    p = proj(db, pj1)
    assert (code_name(p.mgmt_status_cd), code_name(p.status_cd)) == ("진행", "시작전") and p.erp_change_pending is False
    assert post(client, key, ev_path(pj1), erp_event(pj1, "완료", 3)).status_code == 200
    assert code_name(proj(db, pj1).status_cd) == "종료"
    assert post(client, key, ev_path(pj1), erp_event(pj1, "확정", 4)).status_code == 200  # 완료취소
    p = proj(db, pj1)
    assert (code_name(p.mgmt_status_cd), code_name(p.status_cd), p.closed_at) == ("진행", "시작전", None)
    assert calls == ["홀드", "진행", "종료", "진행"]
    assert [code_name(e.action_cd) for e in events(db, pj1)] == ["생성", "중단", "중단취소", "완료", "완료취소"]
    with db() as s:
        p = proj(db, pj1)
        reasons = [code_name(h.reason_cd) for h in s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq).order_by(PjStatusHist.hist_seq))]
        assert reasons == ["ERP 중단", "ERP 중단취소", "ERP 완료", "ERP 완료취소"]
    # 이미 홀드인데 또 중단 → 무시
    assert post(client, key, ev_path(pj1), erp_event(pj1, "중단", 5)).status_code == 200
    r = post(client, key, ev_path(pj1), erp_event(pj1, "중단", 6))
    assert r.status_code == 200 and r.json()["skipped"] == 1 and code_name(events(db, pj1)[-1].result_cd) == "무시"


def test_event_bad_requests(client, key, db, org, pj1):
    """# 연동 계약 4.2: 주소와 본문의 프로젝트번호가 다르거나 알 수 없는 상태면 422(업무 거절)."""
    assert post(client, key, ev_path(pj1), erp_event("TSTE-OTHER", "확정", 1)).status_code == 422
    body = erp_event(pj1, "확정", 1)
    body["state"] = {"code": "7003001", "name": "작성"}
    assert post(client, key, ev_path(pj1), body).status_code == 422
    assert post(client, key, ev_path(pj1), erp_event(pj1, "확정", 1)).status_code == 200


def test_event_sec_grade_never_lowers_and_raises(client, key, db, org, pj1):
    """# 02 02-04 / 연동 계약 3: 등급·출처는 ERP 값보다 낮출 수 없다. ERP 값이 더 높으면 올린다."""
    r = post(client, key, ev_path(pj1), erp_event(pj1, "확정", 1, sec_grade=2))
    assert r.status_code == 200 and code_name(proj(db, pj1).sec_grade_cd) == "대외비"
    body = erp_event(pj1, "확정", 2)
    body["sec_grade"] = 4
    assert post(client, key, ev_path(pj1), body).status_code == 200
    assert code_name(proj(db, pj1).sec_grade_cd) == "통제기술"
