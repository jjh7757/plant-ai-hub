"""06 권한 점검(보안 검토 지적) 시험. 이름이나 주석의 "권한 점검 N"은 지적 번호다.

11 06-12 지연 프로젝트의 조기 경보 수·등급이 `CT_VIEW`가 없는 사람에게 예산 초과 경보(6001006)를 드러내지 않는다.
"""

from sqlalchemy import select

from pms.modules.pj.models import PjProject
from pms.modules.rp.models import RpEarlyWarning, RpPjtDaily
from plant_common.codes import code

from tests.pj.screenkit import join

from .snapkit import NO1
from .test_dash import Q, L, snap, w, run  # noqa: F401  (픽스처와 도우미를 쓴다)

P12 = f"{L}/06-12"


def test_perm11_delay_projects_warning_count_hides_cost_alerts(snap, db, make_user, login_as):
    """권한 점검 11: P1에는 예산 초과(6001006) 포함 경보 3건이 있다. `CT_VIEW`가 없는 팀원 역할의 PM 그룹 사용자는 06-12의 `조기 경보` 수·배지에서 비용 경보가 빠진 2건을 본다.
    PMO(CT_VIEW 있음)는 3건을 본다. 스냅샷 행은 고치지 않는다."""
    with db() as s:
        cost = code("6001", "예산 초과", session=s)
        open_ew = list(s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq == snap["p1"], RpEarlyWarning.status_cd == code("6003", "발생중", session=s))))
        assert any(e.rule_cd == cost for e in open_ew) and len(open_ew) == 3
        join(s, s.get(PjProject, snap["p1"]), make_user("snteam", ["PM"]), "팀원")
    pmo = Q(login_as, "snpmo", P12, {"view": "all"})
    team = Q(login_as, "snteam", P12, {"view": "all"})
    assert [r["pjt_no"] for r in pmo["sheets"]["sheet1"]["rows"]] == [r["pjt_no"] for r in team["sheets"]["sheet1"]["rows"]] == [NO1]
    assert pmo["sheets"]["sheet1"]["rows"][0]["ew_cnt"] == 3
    assert team["sheets"]["sheet1"]["rows"][0]["ew_cnt"] == 2 and team["sheets"]["sheet1"]["rows"][0]["ew_level"] == "중"  # 6001003 중 · 6001001 하
    with db() as s:  # 스냅샷의 값은 그대로다
        assert s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == snap["p1"]).order_by(RpPjtDaily.base_date.desc())).first().ew_cnt == 3


def test_perm11_cost_only_warning_does_not_show_up_for_member_without_ct_view(snap, db, make_user, login_as):
    """권한 점검 11: 비용 경보만 있는 프로젝트는 `CT_VIEW`가 없는 사람의 `조기 경보` 배지·탭에 잡히지 않는다(비용 경보가 있다는 것을 짐작하지 못한다)."""
    with db() as s:
        cost = code("6001", "예산 초과", session=s)
        for e in s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq == snap["p1"], RpEarlyWarning.rule_cd != cost)):
            e.status_cd = code("6003", "해소", session=s)
            e.resolved_date = e.first_date  # 처음 생긴 날에 해소된 것으로: 스냅샷 날짜에는 발생중이 아니다
        join(s, s.get(PjProject, snap["p1"]), make_user("snteam2", ["PM"]), "팀원")
        for r in s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == snap["p1"])):
            r.ew_cnt, r.ew_max_level_cd = 1, code("6002", "중", session=s)
    team = Q(login_as, "snteam2", P12, {"view": "warn"})
    assert team["badges"]["warn"] == 0 and team["sheets"]["sheet1"]["rows"] == []
    pmo = Q(login_as, "snpmo", P12, {"view": "warn"})
    assert pmo["badges"]["warn"] == 1 and pmo["sheets"]["sheet1"]["rows"][0]["ew_cnt"] == 1
