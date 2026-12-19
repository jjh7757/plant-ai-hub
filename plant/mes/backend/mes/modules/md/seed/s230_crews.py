"""MES 고유 기준정보 견본: 조업구분·작업반·POP 단말 (MES 01 3.6·7.16절).

MES가 소유하는 값이라 수신본이 아니다(작성자는 seed 실행기의 `SYSTEM` 문맥). 이 파일은 ORDER 200대로 공장·워크센터(`s200`·`s220`) 뒤에 돈다.

- 조업구분(`P1`, 2025-12-01부터): 주간 08:00~17:00(휴게 12:00~13:00), 야간 20:00~05:00(휴게 00:00~01:00, 자정을 넘김).
  `P2`·`P3`는 POP 사용 안 함이라 조업구분을 두지 않는다(3.6절이 `P1`만 적었다).
- 작업반 10개(3.6절 표): 투입유형 `작업지시`, 산출유형 `단품`. 반장은 사람 seed(`s300_workers.py`)가 정한다.
- POP 단말 `POP-P1-001`~`011`(3.6절 표의 작업반 짝). 위치는 7.16절이 적은 세 대(005 용접 1작업장 동쪽 기둥, 006 서쪽 기둥, 009 판독실)만 넣는다.
  **상태는 `사용`**(7.16절 로그인 기록이 005를 쓴다). 단말 키 원문은 넣지 않고(구현 안내 7절), 키 해시는 아무도 모르는 난수의 해시다.
  그래서 단말은 `사용` 상태지만 실제로 로그인하려면 01-06 [등록 코드 발급]으로 키를 새로 받아야 한다(7.4절 "다시 발급하면 앞 키가 무효").
- 조업 패턴(`md_crew_shift`)과 공장 달력은 `s320_crew_pattern.py`(작성자 오세훈)가 넣는다. 패턴이 없는 작업반은 1교대(주간)다(7.9절).
"""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import select

from plant_common.codes import code
from plant_common.security import new_token, sha256_hex

from ...sy.models import SyPopTerminal
from ..models import MdCrew, MdPlant, MdShift, MdWorkcenter

ORDER = 230

SHIFT_VALID_FROM = date(2025, 12, 1)
# (조업구분, 시작, 종료, 휴게 시작, 휴게 종료)
SHIFTS = [
    ("주간", time(8, 0), time(17, 0), time(12, 0), time(13, 0)),
    ("야간", time(20, 0), time(5, 0), time(0, 0), time(1, 0)),
]

# (작업반코드, 작업반명, 워크센터)
CREWS = [
    ("WC110-A", "절단 작업장 A반", "WC110"), ("WC120-A", "벤딩·성형 작업장 A반", "WC120"),
    ("WC130-A", "핀튜브 라인 A반", "WC130"), ("WC140-A", "조립 작업장 A반", "WC140"),
    ("WC150-A", "용접 1작업장 A반", "WC150"), ("WC151-A", "용접 2작업장 A반", "WC151"),
    ("WC160-A", "열처리로 A반", "WC160"), ("WC170-A", "비파괴검사실 A반", "WC170"),
    ("WC180-A", "수압시험장 A반", "WC180"), ("WC190-A", "도장·포장장 A반", "WC190"),
]

# (단말번호, 작업반코드, 위치)
TERMINALS = [
    ("POP-P1-001", "WC110-A", None), ("POP-P1-002", "WC120-A", None), ("POP-P1-003", "WC130-A", None),
    ("POP-P1-004", "WC140-A", None), ("POP-P1-005", "WC150-A", "용접 1작업장 동쪽 기둥"),
    ("POP-P1-006", "WC150-A", "용접 1작업장 서쪽 기둥"), ("POP-P1-007", "WC151-A", None),
    ("POP-P1-008", "WC160-A", None), ("POP-P1-009", "WC170-A", "판독실"), ("POP-P1-010", "WC180-A", None),
    ("POP-P1-011", "WC190-A", None),
]
KEY_ISSUED_AT = datetime(2026, 11, 1, 9, 0, 0)
KEY_EXPIRES = datetime(2027, 10, 31, 0, 0, 0)


def run(s):
    p1 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()
    for kind, start, end, b_from, b_to in SHIFTS:
        s.add(MdShift(plant_seq=p1.plant_seq, shift_kind=code("1506", kind, session=s), start_time=start, end_time=end,
                      break1_from=b_from, break1_to=b_to, crosses_midnight=end <= start, valid_from=SHIFT_VALID_FROM,
                      use_yn=True))
    s.flush()

    crews = {}
    for i, (cd, name, wc_cd) in enumerate(CREWS, start=1):
        wc = s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == wc_cd)).one()
        c = MdCrew(plant_seq=wc.plant_seq, wc_seq=wc.wc_seq, crew_cd=cd, crew_name=name,
                   input_kind=code("1533", "작업지시", session=s), output_kind=code("1534", "단품", session=s),
                   sort_order=i, use_yn=True)
        s.add(c)
        crews[cd] = c
    s.flush()

    for no, crew_cd, location in TERMINALS:
        c = crews[crew_cd]
        s.add(SyPopTerminal(term_no=no, term_name=f"{c.crew_name} 단말 {no[-3:]}", plant_seq=c.plant_seq, crew_seq=c.crew_seq,
                            location=location, status=code("1505", "사용", session=s),
                            term_key_hash=sha256_hex(new_token()), key_issued_at=KEY_ISSUED_AT, key_expires_at=KEY_EXPIRES))
    s.flush()
