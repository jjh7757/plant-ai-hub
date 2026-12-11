"""생산 기준정보 seed (ERP 04 3.3·3.4·3.5절): 공정 9개, 공정흐름유형 6개(차수 01), 워크센터 10개.

- 시연 seed가 아니다. 설계서 3절이 값을 정해 둔 기준정보라 넣는다. 품목별공정흐름유형·제품별공정별워크센터(3.4절 끝 표)는
  시연 품목에 걸리므로 시연 seed(다음 단계)가 넣는다.
- 워크센터의 생산부서는 01 시연 부서(3.1절) 이름으로 찾고 사업단위는 부서의 사업단위를 따른다. 부서가 없으면 멈춘다(01 조직 seed가 먼저 돌아야 한다).
- 코스트센터(`cc_seq`)는 06의 생성 처리가 채운다. 여기서는 비워 두고 `s700_pd_workcenter_cc.py`가 채운다.
- `사내외주` 워크센터(WC170)의 외주거래처는 거래처분류 `검사용역` 거래처 중 첫 번째다. 없으면 멈춘다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...da.models import DaCust, DaDept
from ..models import PdProc, PdRoutingStep, PdRoutingType, PdWorkcenter

ORDER = 690

# (공정코드, 공정명, 담는 작업) — 공정검사여부는 모두 켠다(3.3절). 공정약명은 공정명과 같다(3.3절 표)
PROCS = [
    ("P10", "절단", "마킹, 용해번호 이기, 절단, 개선 가공"),
    ("P20", "성형·벤딩", "판 롤링, 경판 성형, 튜브 벤딩, 헤더 드릴링·노즐 가공"),
    ("P30", "핀튜브", "튜브에 핀 스트립 고주파 용접"),
    ("P40", "조립", "가조립, 취부(fit-up), 모듈 조립"),
    ("P50", "용접", "본용접, 보수용접"),
    ("P60", "열처리", "용접후열처리"),
    ("P70", "비파괴검사", "RT, UT, MT, PT"),
    ("P80", "수압시험", "공장 수압시험"),
    ("P90", "도장·포장", "표면처리, 도장, 명판, 포장"),
]

# (유형코드, 유형명, 차수, [공정 순서]) — 순서 번호는 10부터 10씩. 마지막 순서가 최종공정(5.1.2절)
ROUTINGS = [
    ("HARP", "하프(코일)", "01", ["P10", "P30", "P20", "P40", "P50", "P70", "P60", "P80", "P90"]),
    ("HEADER", "헤더", "01", ["P10", "P20", "P40", "P50", "P70", "P60"]),
    ("DRUM", "증기 드럼", "01", ["P10", "P20", "P40", "P50", "P70", "P60", "P70", "P80", "P90"]),
    ("MODULE", "모듈 조립", "01", ["P40", "P50", "P70", "P80", "P90"]),
    ("CWELD", "코일 원주 용접", "01", ["P50", "P70"]),
    ("HWELD", "헤더 용접", "01", ["P50"]),
]

# (코드, 이름, 워크센터구분, 생산부서 이름)
WORKCENTERS = [
    ("WC110", "절단 작업장", "사내생산", "제관팀"),
    ("WC120", "벤딩·성형 작업장", "사내생산", "제관팀"),
    ("WC130", "핀튜브 라인", "사내생산", "제관팀"),
    ("WC140", "조립 작업장", "사내생산", "조립팀"),
    ("WC150", "용접 1작업장", "사내생산", "용접팀"),
    ("WC151", "용접 2작업장", "사내생산", "용접팀"),
    ("WC160", "열처리로", "사내생산", "용접팀"),
    ("WC170", "비파괴검사실", "사내외주", "NDE팀"),
    ("WC180", "수압시험장", "사내생산", "검사팀"),
    ("WC190", "도장·포장장", "사내생산", "조립팀"),
]


def run(s):
    procs = {}
    for i, (cd, name, remark) in enumerate(PROCS, start=1):
        p = PdProc(proc_cd=cd, proc_name=name, proc_abbr=name, is_proc_insp=True, is_last_default=(cd == "P90"), sort_no=i * 10,
                   remark=remark, use_yn=True)
        s.add(p)
        procs[cd] = p
    s.flush()
    for cd, name, rev, steps in ROUTINGS:
        r = PdRoutingType(routing_cd=cd, routing_name=name, routing_rev=rev, rev_name=f"{name} {rev}차", use_yn=True)
        s.add(r)
        s.flush()
        for n, proc_cd in enumerate(steps, start=1):
            s.add(PdRoutingStep(routing_seq=r.routing_seq, step_no=n * 10, proc_seq=procs[proc_cd].proc_seq,
                                is_last=(n == len(steps))))
    s.flush()
    inspector = s.scalars(select(DaCust).where(DaCust.cust_class == code("1102", "검사용역", session=s))
                          .order_by(DaCust.cust_cd)).first()
    for cd, name, kind, dept_name in WORKCENTERS:
        dept = s.scalars(select(DaDept).where(DaDept.dept_name == dept_name)).first()
        if dept is None:
            raise RuntimeError(f"04 seed: 워크센터 {cd}의 생산부서 '{dept_name}'이 01 시연 부서에 없습니다. 01의 조직 시연 seed(hr/seed/s300…)가 먼저 돌아야 합니다.")
        if kind == "사내외주" and inspector is None:
            raise RuntimeError(f"04 seed: 사내외주 워크센터 {cd}의 외주거래처(거래처분류 검사용역)가 01 시연 거래처에 없습니다. da/seed/s510_cust.py가 먼저 돌아야 합니다.")
        s.add(PdWorkcenter(wc_cd=cd, wc_name=name, wc_kind=code("6010", kind, session=s),
                           prod_dept_seq=dept.dept_seq if dept else None,
                           biz_unit_seq=dept.biz_unit_seq if dept else None,
                           os_cust_seq=inspector.cust_seq if (inspector and kind == "사내외주") else None,
                           use_yn=True))
    s.flush()
