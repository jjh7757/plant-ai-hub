"""기본정보 화면 테스트(S01~S03·S08·S10~S14)가 같이 쓰는 도우미.

시연 seed에는 프로젝트가 없어 `pj_project`·`pj_unit`·`pj_resource`에 행을 직접 넣는다. 번호·이름은 시연과 겹치지 않게 `T-`로 시작한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da.models import DaBizUnit, DaItemAsset, DaItemClass, DaUnit
from erp.modules.hr.models import HrEmp
from erp.modules.pj import services
from erp.modules.pj.models import PjProject, PjResource, PjType


def ctx_system():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def biz_unit(s, cd: str = "P1") -> DaBizUnit:
    return s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == cd)).one()


def make_type(s, name: str, *, sales="납품기준", bill="매출과연계", unit_mgmt=True) -> PjType:
    t = PjType(type_name=name, sales_basis_cd=code("7001", sales), bill_basis_cd=code("7002", bill),
               cc_class_cd=code("8001", "프로젝트직접"), cc_cost_kind_cd=code("3001", "제조"), unit_mgmt_yn=unit_mgmt)
    s.add(t)
    s.flush()
    return t


def make_project(s, no: str, *, type_seq: int | None = None, status: str = "확정", biz_unit_seq: int | None = None) -> PjProject:
    if type_seq is None:
        type_seq = make_type(s, f"시험유형{no}").type_seq
    p = PjProject(pjt_seq=services.new_pjt_seq(s), rev="00", is_current=True, pjt_no=no, pjt_name=f"시험프로젝트{no}", type_seq=type_seq,
                  status_cd=code("7003", status), is_confirmed=status != "작성", biz_unit_seq=biz_unit_seq)
    s.add(p)
    s.flush()
    return p


def make_emp(s, no: str, name: str | None = None) -> HrEmp:
    e = HrEmp(emp_no=no, emp_name=name or f"시험사원{no}", emp_kind=code("2001", "내부사원"), work_status=code("2003", "재직"))
    s.add(e)
    s.flush()
    return e


def make_resource(s, emp: HrEmp) -> PjResource:
    r = PjResource(is_internal=True, emp_seq=emp.emp_seq, res_name=emp.emp_name, res_kind_cd=code("7012", "내부자원"))
    s.add(r)
    s.flush()
    return r


def project_class(s, name: str = "배열회수보일러") -> DaItemClass:
    """품목생성기본값(프로젝트제품)에 있는 시연 품목소분류."""
    return s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == name)).one()


def asset(s, name: str) -> DaItemAsset:
    return s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == name)).one()


def unit_ea(s) -> DaUnit:
    return s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one()
