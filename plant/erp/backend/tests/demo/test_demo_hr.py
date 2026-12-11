"""시연 seed: 인사팀 인사 담당(백다은 `120024`)이 인사발령입력·사원등록을 쓸 수 있다 (시나리오 2절, 실연동 점검 D12).

사내전화를 사원등록에서 바꾸면 IF-GW-01(그룹웨어 조직도)·IF-PMS-01·IF-MES-01이 같은 저장에서 쌓인다. 이 시험이 고치는 값은 이 모듈의 DB 사본에만 있다.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from erp.modules.da.models import DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.sy.models import SyUser, SyUserGroup, SyUserGroupMember

HR = "120024"
TARGET = "190027"  # 박서준: 사내전화 1631


def test_hr_group_has_the_hr_officer(demo_db):  # `인사` 그룹의 구성원은 인사팀 인사 담당 한 명
    with demo_db() as s:
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "인사")).one()
        members = [s.get(SyUser, m.user_seq).user_id for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g.group_seq))]
        assert members == [HR]
        e = s.scalars(select(HrEmp).where(HrEmp.emp_no == HR)).one()
        assert (e.emp_name, s.get(DaDept, e.dept_seq).dept_cd, s.get(DaDept, e.dept_seq).dept_name) == ("백다은", "D110", "인사팀")


def test_hr_officer_changes_phone_and_it_reaches_all_three(demo_login, demo_db):
    c = demo_login(HR)
    r = c.post("/api/v1/hr/FrmWHROrder/query", json={"cond": {}})
    assert r.status_code == 200, r.text  # 인사발령입력은 읽고쓰기
    with demo_db() as s:
        emp_seq = s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == TARGET)).one()
        before = {ob.outbox_seq for ob in s.scalars(select(IfOutbox).where(IfOutbox.if_key == f"employees:{TARGET}"))}
    q = c.post("/api/v1/hr/FrmWHREmp/query", json={"cond": {}, "key": {"emp_seq": emp_seq}}).json()
    assert q["head"]["office_tel"] == "1631"
    r = c.post("/api/v1/hr/FrmWHREmp/save", json={"head": {**q["head"], "office_tel": "1699"}, "sheets": {}})
    assert r.status_code == 200, r.text
    with demo_db() as s:
        assert s.scalars(select(HrEmp.office_tel).where(HrEmp.emp_no == TARGET)).one() == "1699"
        new = [ob for ob in s.scalars(select(IfOutbox).where(IfOutbox.if_key == f"employees:{TARGET}").order_by(IfOutbox.outbox_seq))
               if ob.outbox_seq not in before]
        assert {ob.if_no for ob in new} == {"IF-GW-01", "IF-PMS-01", "IF-MES-01"}
        gw = next(json.loads(ob.payload) for ob in new if ob.if_no == "IF-GW-01")
        assert gw["rows"][0]["office_tel"] == "1699"  # 사내전화는 ERP가 원천이고 그룹웨어 조직도로 간다
    # 되돌림
    q = c.post("/api/v1/hr/FrmWHREmp/query", json={"cond": {}, "key": {"emp_seq": emp_seq}}).json()
    assert c.post("/api/v1/hr/FrmWHREmp/save", json={"head": {**q["head"], "office_tel": "1631"}, "sheets": {}}).status_code == 200
