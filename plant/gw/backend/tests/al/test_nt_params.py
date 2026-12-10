"""02 7.12·7.13절 알림 카드의 사람 표기: 견본 `임수빈 부장(재무팀)`(대결자 지정), `대결자 조현우`(부재 종료)."""

from __future__ import annotations

from gw.modules.al.nt_params import shape

from tests.al.helpers import JO, LIM


def test_people_in_cards_follow_the_sample(db):
    with db() as s:
        p = shape(s, "AL-DELEGATE-SET", {"what": "지정", "emp_no": LIM, "from_date": "2027-01-15", "to_date": "2027-01-19",
                                          "set_by": JO, "reason": "휴가", "waiting": 0})
        assert p["emp_label"] == "임수빈 부장(재무팀)" and p["set_by_label"] == "조현우 과장(재무팀)"
        p = shape(s, "AL-ABSENCE-END", {"from_date": "2027-01-15", "to_date": "2027-01-19", "delegate_emp_no": JO,
                                         "delegated_count": 0, "returned": 1})
        assert p["delegate_label"] == "조현우" and p["period"] == "2027-01-15 ~ 2027-01-19"
        p = shape(s, "AL-DELEGATE-INVALID", {"emp_no": LIM, "delegate_emp_no": JO, "why": "대결자 퇴직", "waiting": 2})
        assert p["emp_label"] == "임수빈 부장(재무팀)" and p["delegate_label"] == "조현우 과장(재무팀)"
