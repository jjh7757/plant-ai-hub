"""산출물 감사 이벤트 (PMS 04 8.4절: 산출물 등급 변경·열람 지정·삭제·복원은 01의 감사 기록에 남긴다).

01의 감사 이벤트 대분류(1014)에는 산출물 이벤트가 없어 소분류만 더한다(멱등, 이미 있는 이름은 건너뛴다).
"""

from __future__ import annotations

from pms.modules.sy.seed.s100_codes import Major, add_majors

ORDER = 425

EVENTS = ["산출물등급변경", "산출물열람지정", "산출물삭제", "산출물복원"]


def run(s):
    add_majors(s, [Major("1014", "감사 이벤트", EVENTS)])
