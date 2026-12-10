"""04 일일 알림 대상 추출(IS-03·RK-02, 7.8·7.12절)과 이슈 검색 제공(9.2절)."""

from datetime import date

import pytest


from pms.modules.gr import issue as iss
from pms.modules.gr import risk
from pms.modules.sy.nt_mail import run_daily
from pms.modules.sy.search import PROVIDERS, run_search

from .grkit import items, join, mkproj

D = date(2027, 1, 18)


@pytest.fixture()
def world(db, make_user):
    pm, dev, dev2 = make_user("gxpm", ["PM"]), make_user("gxdev", ["GENERAL"]), make_user("gxdev2", ["GENERAL"])
    with db() as s:
        p = mkproj(s, "GX-1", pm=pm, name="청솔 시험")
        join(s, p, dev, "팀원")
        join(s, p, dev2, "팀원")
        return dict(pm=pm, dev=dev, dev2=dev2, pjt=p.pjt_seq)


def mk_issue(s, w, **kw):
    v = dict(pjt_seq=w["pjt"], title="이슈", type_cd="일정 지연", raised_by=w["pm"], action_user_seq=w["dev"], want_date=date(2027, 1, 11))
    v.update(kw)
    return iss.create(s, **v)["issue_seq"]


def test_7_8_is03_goes_to_action_user_for_overdue_open_progress_hold_only(db, world):
    """# 04 7.8·7.12 IS-03: 조치희망일이 지난 오픈·진행·홀드 이슈의 조치자에게, 한 이슈마다 한 건(중복 키 issue_seq). 조치희망일 당일·조치완료·종료는 대상이 아니다.
    같은 기준일에 다시 돌려도 중복되지 않는다."""
    with db() as s:
        a = mk_issue(s, world, title="오픈")
        b = mk_issue(s, world, title="진행", action_user_seq=world["dev2"])
        iss.act(s, issue_seq=b, action="start", user_seq=world["dev2"])
        c = mk_issue(s, world, title="홀드")
        iss.act(s, issue_seq=c, action="hold", user_seq=world["pm"], params={"reason": "r"})
        mk_issue(s, world, title="당일", want_date=D)
        d = mk_issue(s, world, title="조치완료")
        iss.act(s, issue_seq=d, action="done", user_seq=world["dev"], params={"action_text": "x", "action_done_on": D})
        e = mk_issue(s, world, title="종료")
        iss.act(s, issue_seq=e, action="close", user_seq=world["pm"])
        stats = run_daily(s, D)
        got = sorted((i.ref_seq, i.recipient_seq) for i in items(s, "IS-03", world["pjt"]))
        assert got == sorted([(a, world["dev"]), (b, world["dev2"]), (c, world["dev"])])
        it = [i for i in items(s, "IS-03") if i.ref_seq == a][0]
        assert "7일" in it.message and it.link_url == f"/issues?action_user=me&issue={a}" and it.pjt_seq == world["pjt"]
        assert not [w for w in stats.warnings if "IS-03" in w]
        run_daily(s, D)
        assert len(items(s, "IS-03", world["pjt"])) == 3


def test_7_12_rk02_notifies_owner_once_per_day(db, world):
    """# 04 7.6·7.12 RK-02: 대응 기한이 지난 관리 리스크의 담당에게 매일(중복 키 risk_seq). 해결된 것은 안 보낸다."""
    with db() as s:
        v = dict(class_cd="일정", title="가공 의존", prob=2, impact=3, response_cd="완화", owner_user_seq=world["dev"], due_date=date(2027, 1, 10))
        a = risk.create(s, user_seq=world["pm"], pjt_seq=world["pjt"], values=v)["risk_seq"]
        b = risk.create(s, user_seq=world["pm"], pjt_seq=world["pjt"], values={**v, "title": "해결됨"})["risk_seq"]
        risk.resolve(s, risk_seq=b, user_seq=world["pm"], resolve_text="x")
        risk.create(s, user_seq=world["pm"], pjt_seq=world["pjt"], values={**v, "due_date": date(2027, 3, 1)})
        run_daily(s, D)
        got = [(i.ref_seq, i.recipient_seq) for i in items(s, "RK-02", world["pjt"])]
        assert got == [(a, world["dev"])]
        assert "2027-01-10" in items(s, "RK-02")[0].message and items(s, "RK-02")[0].link_url == f"/projects/{world['pjt']}/risks?risk={a}"
        run_daily(s, D)
        assert len(items(s, "RK-02", world["pjt"])) == 1


def test_9_2_issue_search_provider_by_title_and_label_with_visibility(db, world, make_user):
    """# 04 9.2 `@search_provider('이슈')`: 제목·ID(`I-001`)로 찾는다(최대 20건), 결과에 프로젝트·상태·04-09 링크. 볼 수 없는 프로젝트의 이슈는 안 나온다."""
    outsider = make_user("gxout", ["GENERAL"])
    with db() as s:
        a = mk_issue(s, world, title="가공품 납품 지연")
        other = mkproj(s, "GX-2", pm=make_user("gxpm2", ["PM"]))
        iss.create(s, pjt_seq=other.pjt_seq, title="가공품 비밀 이슈", type_cd="품질 문제")
        assert "이슈" in PROVIDERS
        got = run_search(s, world["dev"], "가공품", "이슈")["이슈"]
        assert [r["title"] for r in got] == ["I-001 가공품 납품 지연"] and got[0]["pjt_seq"] == world["pjt"] and got[0]["status"] == "오픈"
        assert got[0]["link"] == {"program_id": "04-09", "key": {"issue_seq": a}}
        assert run_search(s, world["dev"], "I-001", "이슈")["이슈"][0]["link"]["key"]["issue_seq"] == a
        assert run_search(s, outsider, "가공품", "이슈")["이슈"] == []
        for i in range(25):
            mk_issue(s, world, title=f"반복 이슈 {i}")
        assert len(run_search(s, world["dev"], "반복 이슈", "이슈")["이슈"]) == 20
