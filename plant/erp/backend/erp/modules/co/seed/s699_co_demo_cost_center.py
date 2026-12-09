"""시연 seed: 시연 부서마다 코스트센터 하나 (ERP 06 3.3절, 4.5절).

ERP 01 시연 seed가 부서를 직접 넣었으므로(화면을 거치지 않아 코스트센터 처리가 불리지 않았다) 여기서 06의 생성 처리를 불러
원천 종류 `부서`의 코스트센터를 만든다. 부서 화면에서 저장하는 것과 같은 처리다.

분류는 3.3절 "우리 회사의 코스트센터" 표에 따라 원가 담당이 바꾼 것으로 본다. 부서 기본값은 일반관리·판관이다.
- 프로젝트간접·제조: 설계팀(기계설계팀 D410, 전기설계팀 D420), 비파괴검사팀(NDE팀 D720)
- 프로젝트공통·제조: 생산관리팀 D610, 품질보증팀 D700 (표의 공장지원팀은 시연 부서에 없다)
- 판매직접·판관: 영업팀(국내영업팀 D210, 해외영업팀 D220)
표에 없는 부서(제관팀·용접팀·조립팀·검사팀 …)는 기본값을 그대로 둔다. 워크센터 6개(절단·성형·용접·열처리·조립·도장)의 코스트센터와
프로젝트 활동센터는 04·02가 워크센터·프로젝트를 만들 때 생기므로 여기서 만들지 않는다.

비용구분 `3001`은 05의 코드다. 05 seed가 ORDER 699보다 먼저 돌아야 비용구분이 채워진다(없으면 비워 두고 테스트가 알린다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_or_none

from ...da.models import DaDept
from .. import services
from ..models import CoCostCenter

ORDER = 699

# 부서코드 → (분류, 비용구분)
OVERRIDES = {
    "D410": ("프로젝트간접", "제조"),
    "D420": ("프로젝트간접", "제조"),
    "D720": ("프로젝트간접", "제조"),
    "D610": ("프로젝트공통", "제조"),
    "D700": ("프로젝트공통", "제조"),
    "D210": ("판매직접", "판관"),
    "D220": ("판매직접", "판관"),
}


def run(s):
    for d in s.scalars(select(DaDept).order_by(DaDept.dept_cd)):
        cc_seq = services.create_cost_center(s, "부서", d.dept_seq, resp_emp_seq=d.head_emp_seq, resp_dept_seq=d.dept_seq)
        if d.dept_cd in OVERRIDES:
            cls, cost = OVERRIDES[d.dept_cd]
            cc = s.get(CoCostCenter, cc_seq)
            cc.cc_class = code("8001", cls, session=s)
            cc.cost_type = code_or_none("3001", cost, session=s) or cc.cost_type
    s.flush()
