"""04 이슈 처리: 상태 전이(4.3절), GR 블로커(7.5절), 심각도·지연일수(7.6·7.7·7.8절), 원천과 중복 방지(7.7절), 등급(7.10절), 알림(7.12절)."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.gr import issue as iss
from pms.modules.gr import services as gr
from pms.modules.gr.daily import run_issue_daily
from pms.modules.gr.models import IsHist, IsIssue
from pms.modules.pj.models import PjProject
from pms.modules.sy.services import system_user

from .grkit import TODAY, items, join, mkgates, mkproj, mktask, recipients

NOW = datetime(2027, 1, 18, 9, 0)


def c(s, major, name):
    return code(major, name, session=s)


def hist(s, issue_seq):
    return [h.action for h in s.scalars(select(IsHist).where(IsHist.issue_seq == issue_seq).order_by(IsHist.hist_seq))]


@pytest.fixture()
def world(db, make_user):
    """PM·PMO·팀원 둘과 프로젝트(게이트 GR1~GR6, 제작 STAGE의 작업)."""
    pm, pmo = make_user("gipm", ["PM"]), make_user("gipmo", ["PMO"])
    dev, dev2 = make_user("gidev", ["GENERAL"]), make_user("gidev2", ["GENERAL"])
    with db() as s:
        p = mkproj(s, "GI-1", pm=pm, pmo=pmo)
        join(s, p, dev, "팀원")
        join(s, p, dev2, "팀원")
        gates = mkgates(s, p, GR1="통과", GR2="조건부통과")
        make = mktask(s, p, "2호기 고압 모듈 용접", stage="제작", assignee=dev, disp_id=3)
        proc = mktask(s, p, "자재 구매", stage="조달", assignee=dev2, disp_id=2)
        w = dict(pm=pm, pmo=pmo, dev=dev, dev2=dev2, pjt=p.pjt_seq, make=make.task_seq, proc=proc.task_seq,
                 gate={k: g.gate_seq for k, g in gates.items()})
    return w


def new(s, w, **kw):
    base = dict(pjt_seq=w["pjt"], title="시험 이슈", type_cd="일정 지연")
    base.update(kw)
    return gr.issue_create(s, **base)


# ---------------------------------------------------------------- 4.3 등록과 기본값


def test_4_3_create_defaults_manual_issue(db, world):
    """# 04 4.3·5.8: 등록은 오픈. 조치자 기본은 작업 담당자, 조치희망일 기본은 등록일 + 7일, 심각도 기본 M, 직접 등록은 사람이 만든 행(act_dept)."""
    with db() as s, clock.freeze(NOW):
        r = new(s, world, task_seq=world["make"], raised_by=world["pm"])
        i = s.get(IsIssue, r["issue_seq"])
        assert (r["created"], r["issue_no"], r["warnings"]) == (1, 1, [])
        assert code_name(i.status_cd) == "오픈" and code_name(i.severity_cd) == "중요" and code_name(i.src_cd) == "직접 등록"
        assert i.action_user_seq == world["dev"] and i.want_date == date(2027, 1, 25) and i.raised_on == TODAY
        assert i.raised_by == world["pm"] and not i.is_src_open and i.src_key is None
        assert hist(s, i.issue_seq) == ["CREATE"]
        r2 = new(s, world)  # 작업이 없으면 조치자는 PM
        assert r2["issue_no"] == 2 and s.get(IsIssue, r2["issue_seq"]).action_user_seq == world["pm"]


def test_7_7_title_prefix_only_for_type_names(db, world):
    """# 04 7.7 제목 머리말: `[구분]`은 떼고, 구분이 아닌 대괄호(`[2호기] …`)는 제목의 일부로 둔다."""
    with db() as s:
        a = new(s, world, title="[일정 지연] 가공품 납품 지연")
        b = new(s, world, title="[2호기] 고압 모듈 조립 — 착수 1일 지연")
        assert s.get(IsIssue, a["issue_seq"]).title == "가공품 납품 지연"
        assert s.get(IsIssue, b["issue_seq"]).title == "[2호기] 고압 모듈 조립 — 착수 1일 지연"


def test_7_7_system_raiser_and_bad_input(db, world):
    """# 04 7.7 제기자: 비우면 `시스템`(act_dept 비움). 없는 프로젝트·다른 프로젝트의 작업·구분 없음은 거절."""
    with db() as s:
        r = new(s, world, src_cd="WK_DELAY", src_key="1")
        i = s.get(IsIssue, r["issue_seq"])
        assert i.raised_by == system_user("시스템", session=s) and i.act_dept_seq is None and i.is_src_open
        other = mkproj(s, "GI-X")
        t2 = mktask(s, other, "남의 작업")
        with pytest.raises(Invalid):
            new(s, world, task_seq=t2.task_seq)
        with pytest.raises(Invalid):
            new(s, world, type_cd="없는구분")
        with pytest.raises(Invalid):
            new(s, world, title="  ")
        with pytest.raises(Exception):
            gr.issue_create(s, pjt_seq=999999, title="x", type_cd="일정 지연")


# ---------------------------------------------------------------- 7.7 원천과 중복 방지


def test_7_7_same_open_source_is_updated_not_duplicated(db, world):
    """# 04 7.7: 같은 (프로젝트, 원천, 원천 키)의 열린 이슈가 있으면 새로 만들지 않고 지연일수·심각도(올리기만)·내용 끝 한 줄을 갱신한다."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, src_cd="WK_DELAY", src_key="77", delay_days=3, content="착수 지연")
        b = new(s, world, src_cd="작업 지연", src_key="77", delay_days=5)
        assert (a["created"], b["created"], b["issue_seq"]) == (1, 0, a["issue_seq"])
        i = s.get(IsIssue, a["issue_seq"])
        assert i.delay_days == 5 and i.content == "착수 지연\n2027-01-18 지연 5일"
        assert code_name(i.severity_cd) == "중요"
        new(s, world, src_cd="WK_DELAY", src_key="77", delay_days=6)  # 같은 날 다시: 줄은 하나만 남는다
        assert s.get(IsIssue, a["issue_seq"]).content == "착수 지연\n2027-01-18 지연 6일"
        assert hist(s, a["issue_seq"]) == ["CREATE", "DELAY_UPD", "DELAY_UPD"]
        other = new(s, world, src_cd="WK_DELAY", src_key="78")  # 원천 키가 다르면 새 이슈
        assert other["created"] == 1 and other["issue_seq"] != a["issue_seq"]
        assert s.scalar(select(IsIssue.issue_seq).where(IsIssue.pjt_seq == world["pjt"], IsIssue.src_key == "77")) == a["issue_seq"]


def test_7_7_severity_only_goes_up_when_merging(db, world):
    """# 04 7.7 심각도 올림: 부른 쪽이 더 높은 심각도를 넘기면 올리고, 낮은 값을 넘겨도 내리지 않는다."""
    with db() as s:
        a = new(s, world, src_cd="NCR", src_key="5", severity_cd="긴급")
        new(s, world, src_cd="NCR", src_key="5", severity_cd="일반")
        assert code_name(s.get(IsIssue, a["issue_seq"]).severity_cd) == "긴급"
        b = new(s, world, src_cd="GR_COND", src_key="9", severity_cd="일반")
        new(s, world, src_cd="GR_COND", src_key="9", severity_cd="중요")
        assert code_name(s.get(IsIssue, b["issue_seq"]).severity_cd) == "중요"


def test_7_7_human_closed_source_stays_deduped_until_source_clears(db, world):
    """# 04 4.3·7.7: 사람이 먼저 [종료]해도 원천이 열려 있으면 같은 원천으로 새 이슈를 만들지 않고 다시 열지도 않는다. 원천이 풀리면(close) 닫힘만 확인."""
    with db() as s:
        a = new(s, world, src_cd="WK_DELAY", src_key="40", delay_days=2)
        iss.act(s, issue_seq=a["issue_seq"], action="close", user_seq=world["pm"])  # PM은 오픈에서도 종료
        b = new(s, world, src_cd="WK_DELAY", src_key="40", delay_days=4)
        i = s.get(IsIssue, a["issue_seq"])
        assert b["created"] == 0 and code_name(i.status_cd) == "종료" and i.delay_days == 4
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="40", reason="완료") == [{"issue_seq": a["issue_seq"], "result": "이미 닫힘"}]
        assert not s.get(IsIssue, a["issue_seq"]).is_src_open
        c2 = new(s, world, src_cd="WK_DELAY", src_key="40", delay_days=1)  # 원천이 풀린 뒤 다시 지연되면 새 이슈
        assert c2["created"] == 1 and c2["issue_seq"] != a["issue_seq"]


def test_7_7_close_results_three_kinds(db, world):
    """# 04 7.7·4.3 자동 종료: 오픈·진행이면 종료(AUTO_CLOSE), 조치완료·홀드면 상태는 두고 SRC_CLEAR(원천 해소), 이미 닫혔으면 원천 열림만 끈다. 대상이 없으면 빈 목록."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, src_cd="WK_DELAY", src_key="1")["issue_seq"]
        b = new(s, world, src_cd="WK_DELAY", src_key="2")["issue_seq"]
        d = new(s, world, src_cd="WK_DELAY", src_key="3")["issue_seq"]
        iss.act(s, issue_seq=b, action="done", user_seq=world["pm"], params={"action_text": "처리", "action_done_on": TODAY})
        iss.act(s, issue_seq=d, action="hold", user_seq=world["pm"], params={"reason": "보류"})
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="1", reason="작업 100% 승인") == [{"issue_seq": a, "result": "종료함"}]
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="2", reason="r") == [{"issue_seq": b, "result": "원천 해소만"}]
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="3", reason="r") == [{"issue_seq": d, "result": "원천 해소만"}]
        assert gr.issue_close(s, src_cd="WK_DELAY", src_key="999", reason="r") == []
        ia, ib, id_ = (s.get(IsIssue, x) for x in (a, b, d))
        assert code_name(ia.status_cd) == "종료" and ia.closed_on == TODAY and ia.close_reason == "작업 100% 승인" and not ia.is_src_open
        assert code_name(ib.status_cd) == "조치완료" and not ib.is_src_open
        assert code_name(id_.status_cd) == "홀드" and not id_.is_src_open
        assert "AUTO_CLOSE" in hist(s, a) and "SRC_CLEAR" in hist(s, b) and "SRC_CLEAR" in hist(s, d)
        assert gr.issue_close(s, issue_seq=a, reason="again") == [{"issue_seq": a, "result": "이미 닫힘"}]  # issue_seq로도 부른다


def test_7_7_reopen_closed_and_cancelled(db, world):
    """# 04 7.7 다시 열기: 종료면 오픈으로(SRC_REOPEN, 종료일 비움), 취소면 새 이슈를 만든다, 없으면 아무 일도 없다."""
    with db() as s:
        a = new(s, world, src_cd="NCR", src_key="10", title="NCR 보수")["issue_seq"]
        gr.issue_close(s, src_cd="NCR", src_key="10", reason="종결")
        r = gr.issue_reopen(s, src_cd="NCR", src_key="10", reason="다시 미결")
        i = s.get(IsIssue, a)
        assert r == {"issue_seq": a, "reopened": True, "created_new": False}
        assert code_name(i.status_cd) == "오픈" and i.is_src_open and i.closed_on is None
        assert hist(s, a)[-2:] == ["AUTO_CLOSE", "SRC_REOPEN"]
        # 취소된 이슈(사람이 만든 리스크 전환이 아닌 경우를 흉내): 새 이슈
        i.status_cd, i.is_src_open = c(s, "4011", "취소"), True
        s.flush()
        r2 = gr.issue_reopen(s, src_cd="NCR", src_key="10", reason="재발")
        assert r2["created_new"] and not r2["reopened"] and r2["issue_seq"] != a
        n = s.get(IsIssue, r2["issue_seq"])
        assert n.title == "NCR 보수" and n.is_src_open and code_name(n.status_cd) == "오픈"
        assert gr.issue_reopen(s, src_cd="NCR", src_key="없음") == {"issue_seq": None, "reopened": False, "created_new": False}


def test_7_7_update_changes_and_refuses_closed(db, world):
    """# 04 7.7 이슈 고치기: 넘어온 칸만 바꾸고(심각도는 내릴 수도) 이력 SRC_UPDATE. 종료·취소된 이슈는 고치지 않고 closed."""
    with db() as s:
        a = new(s, world, src_cd="NCR", src_key="20", severity_cd="긴급", title="처음")["issue_seq"]
        r = gr.issue_update(s, src_cd="NCR", src_key="20", changes={"title": "[품질 문제] 보수로 변경", "severity_cd": "중요", "content": "내용"}, acted_by=world["dev"])
        i = s.get(IsIssue, a)
        assert r["issue_seq"] == a and set(r["changed"]) == {"title", "severity_cd", "content"} and not r["closed"]
        assert i.title == "보수로 변경" and code_name(i.severity_cd) == "중요" and i.content == "내용"
        assert hist(s, a)[-1] == "SRC_UPDATE"
        assert gr.issue_update(s, src_cd="NCR", src_key="20", changes={"title": "처음"})["changed"] == ["title"]
        assert gr.issue_update(s, issue_seq=a, changes={})["changed"] == []
        gr.issue_close(s, src_cd="NCR", src_key="20")
        assert gr.issue_update(s, src_cd="NCR", src_key="20", changes={"title": "x"}) == {"issue_seq": a, "changed": [], "closed": True, "warnings": []}
        assert gr.issue_update(s, src_cd="NCR", src_key="없음", changes={"title": "x"})["issue_seq"] is None


# ---------------------------------------------------------------- 7.5 GR 블로커


def blocker(s, w, **kw):
    r = new(s, w, is_gr_blocker=True, **kw)
    return r, s.get(IsIssue, r["issue_seq"])


def test_7_5_blocker_gate_is_the_stage_gate_of_the_task(db, world):
    """# 04 7.5: 막는 게이트는 작업이 속한 STAGE의 게이트다(부른 쪽이 넘기지 않아도). IS-05가 PM·승인자에게 간다."""
    with db() as s:
        r, i = blocker(s, world, task_seq=world["make"])
        assert i.is_gr_blocker and i.blocker_gate_seq == world["gate"]["GR4"] and r["warnings"] == []
        assert hist(s, i.issue_seq) == ["CREATE", "BLOCKER_ON"]
        assert set(recipients(s, "IS-05", world["pjt"])) == {world["pm"], world["pmo"]}  # 승인자를 비우면 프로젝트 PMO
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][3]["blocker_count"] == 1


def test_7_5_ended_gate_moves_to_next_open_gate(db, world):
    """# 04 7.5: 그 게이트가 이미 끝났으면 그 뒤의 끝나지 않은 첫 게이트로 둔다."""
    with db() as s:
        t = mktask(s, s.get(PjProject, world["pjt"]), "설계 작업", stage="설계", disp_id=9)
        r, i = blocker(s, world, task_seq=t.task_seq)  # GR2는 조건부통과(끝남) → GR3
        assert i.blocker_gate_seq == world["gate"]["GR3"]


def test_7_5_no_gate_cannot_turn_on_and_warns(db, world):
    """# 04 7.5: 대상 게이트를 정할 수 없으면 블로커를 켜지 않고 경고를 돌려준다(작업 없음, STAGE 없는 작업, 뒤 게이트 없음)."""
    with db() as s:
        p = s.get(PjProject, world["pjt"])
        r, i = blocker(s, world)  # 작업 없음, 게이트도 안 넘김
        assert not i.is_gr_blocker and i.blocker_gate_seq is None and len(r["warnings"]) == 1 and "대상 게이트" in r["warnings"][0]
        nost = mktask(s, p, "STAGE 모르는 작업", disp_id=8)
        r2, i2 = blocker(s, world, task_seq=nost.task_seq)
        assert not i2.is_gr_blocker and r2["warnings"]
        # 모든 게이트가 끝난 프로젝트
        done = mkproj(s, "GI-D", pm=world["pm"])
        mkgates(s, done, **{f"GR{n}": "통과" for n in range(1, 7)})
        r3 = gr.issue_create(s, pjt_seq=done.pjt_seq, title="x", type_cd="일정 지연", task_seq=mktask(s, done, "t", stage="제작").task_seq, is_gr_blocker=True)
        assert r3["warnings"] and not s.get(IsIssue, r3["issue_seq"]).is_gr_blocker


def test_7_5_given_gate_for_taskless_issue(db, world):
    """# 04 7.5·7.3: 작업이 없는 이슈는 부른 쪽이 대상 게이트를 넘긴다(조건 기한경과). 다른 프로젝트의 게이트는 쓰지 않는다."""
    with db() as s:
        r, i = blocker(s, world, blocker_gate_seq=world["gate"]["GR3"], src_cd="GR_COND", src_key="1")
        assert i.is_gr_blocker and i.blocker_gate_seq == world["gate"]["GR3"] and not r["warnings"]
        other = mkproj(s, "GI-O", pm=world["pm"])
        og = mkgates(s, other)
        r2, i2 = blocker(s, world, blocker_gate_seq=og["GR3"].gate_seq)
        assert not i2.is_gr_blocker and r2["warnings"]


def test_7_5_ncr_blocker_rules(db, world):
    """# 04 7.5 NCR: STAGE의 게이트가 끝났거나 작업이 없으면 GR5, GR5도 끝났으면 그 뒤의 끝나지 않은 첫 게이트."""
    with db() as s:
        p = s.get(PjProject, world["pjt"])
        r, i = blocker(s, world, task_seq=world["make"], src_cd="NCR", src_key="1")
        assert i.blocker_gate_seq == world["gate"]["GR4"]  # 제작 STAGE의 게이트 GR4
        t2 = mktask(s, p, "설계 작업", stage="설계", disp_id=9)
        r2, i2 = blocker(s, world, task_seq=t2.task_seq, src_cd="NCR", src_key="2")  # GR2는 끝남 → GR5
        assert i2.blocker_gate_seq == world["gate"]["GR5"]
        r3, i3 = blocker(s, world, src_cd="NCR", src_key="3")  # 작업 없는(미연결) NCR → GR5
        assert i3.blocker_gate_seq == world["gate"]["GR5"]
        q = mkproj(s, "GI-5", pm=world["pm"])
        qg = mkgates(s, q, GR1="통과", GR2="통과", GR3="통과", GR4="통과", GR5="통과")
        r4 = gr.issue_create(s, pjt_seq=q.pjt_seq, title="x", type_cd="품질 문제", src_cd="NCR", src_key="4", is_gr_blocker=True)
        assert s.get(IsIssue, r4["issue_seq"]).blocker_gate_seq == qg["GR6"].gate_seq  # GR5까지 끝남 → GR6


def test_7_5_blocker_cleared_by_closed_or_cancelled_not_by_done(db, world):
    """# 04 7.5 해소: 이슈 상태가 설정 `is.blocker_clear_status`(종료, 취소)일 때만. 조치완료는 해소가 아니다."""
    with db() as s, clock.freeze(NOW):
        _, a = blocker(s, world, task_seq=world["make"])
        _, b = blocker(s, world, task_seq=world["make"])
        cnt = lambda: gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][3]["blocker_count"]
        assert cnt() == 2
        iss.act(s, issue_seq=a.issue_seq, action="done", user_seq=world["pm"], params={"action_text": "x", "action_done_on": TODAY})
        assert cnt() == 2
        iss.act(s, issue_seq=a.issue_seq, action="close", user_seq=world["pm"])
        assert cnt() == 1
        iss.act(s, issue_seq=b.issue_seq, action="cancel", user_seq=world["pm"], params={"reason": "이슈 아님"})
        assert cnt() == 0
        assert gr.issue_summary(s, pjt_seq=world["pjt"])["gr_blocker_count"] == 0


def test_7_5_task_change_retargets_gate(db, world):
    """# 04 7.5 작업이 바뀌면(05의 이슈 고치기로 작업이 연결되면) 대상 게이트를 다시 정한다."""
    with db() as s:
        _, i = blocker(s, world, task_seq=world["make"])
        assert i.blocker_gate_seq == world["gate"]["GR4"]
        r = gr.issue_update(s, issue_seq=i.issue_seq, changes={"task_seq": world["proc"]})
        assert "task_seq" in r["changed"] and "blocker_gate_seq" in r["changed"]
        assert i.blocker_gate_seq == world["gate"]["GR3"] and i.unit_seq is None
        assert [h for h in hist(s, i.issue_seq)] == ["CREATE", "BLOCKER_ON", "BLOCKER_ON", "SRC_UPDATE"]
        r2 = gr.issue_update(s, issue_seq=i.issue_seq, changes={"is_gr_blocker": False})
        assert r2["changed"] == ["is_gr_blocker"] and not i.is_gr_blocker and hist(s, i.issue_seq)[-2] == "BLOCKER_OFF"


# ---------------------------------------------------------------- 7.6·7.7·7.8 심각도와 지연일수


def test_7_7_delay_14_days_raises_severity_to_h_with_is02(db, world):
    """# 04 7.7 심각도 올림: 작업 지연·게이트 지연 이슈는 지연일수가 `is.delay_high_days`(14일) 이상이면 H. 올릴 때 PM에게 IS-02."""
    with db() as s:
        a = new(s, world, src_cd="WK_DELAY", src_key="50", delay_days=13)
        assert code_name(s.get(IsIssue, a["issue_seq"]).severity_cd) == "중요" and not items(s, "IS-02")
        new(s, world, src_cd="WK_DELAY", src_key="50", delay_days=14)
        assert code_name(s.get(IsIssue, a["issue_seq"]).severity_cd) == "긴급"
        assert recipients(s, "IS-02", world["pjt"]) == [world["pm"]]
        b = new(s, world, src_cd="GR_DELAY", src_key="60", delay_days=20)  # 처음부터 H로 만들어지면 IS-02는 만들 때 한 번
        assert code_name(s.get(IsIssue, b["issue_seq"]).severity_cd) == "긴급"
        assert len(items(s, "IS-02", world["pjt"])) == 2
        c_ = new(s, world, src_cd="NCR", src_key="61", delay_days=30)  # 다른 원천은 지연일수로 올리지 않는다
        assert code_name(s.get(IsIssue, c_["issue_seq"]).severity_cd) == "중요"


def test_7_8_daily_copies_task_delay_and_raises_severity(db, world, monkeypatch):
    """# 04 7.7·7.8 매일 배치: 원천이 작업 지연이고 열린 이슈의 지연일수를 03 `wk_task_state`에서 읽어 적고(DELAY_UPD) 14일이면 H로 올린다. 원천이 풀리면 멈춘다."""
    with db() as s:
        a = new(s, world, src_cd="WK_DELAY", src_key=str(world["make"]), delay_days=1)["issue_seq"]
        monkeypatch.setattr(iss, "wk_delay_days", lambda s_, seqs: {world["make"]: 14})
        stats = run_issue_daily(s, TODAY)
        i = s.get(IsIssue, a)
        assert stats["work_delay_synced"] == 1 and i.delay_days == 14 and code_name(i.severity_cd) == "긴급"
        assert hist(s, a)[-1] == "DELAY_UPD" and recipients(s, "IS-02", world["pjt"]) == [world["pm"]]
        monkeypatch.setattr(iss, "wk_delay_days", lambda s_, seqs: {world["make"]: 20})
        gr.issue_close(s, src_cd="WK_DELAY", src_key=str(world["make"]), reason="승인")
        run_issue_daily(s, TODAY)
        assert s.get(IsIssue, a).delay_days == 14  # 원천이 풀리면 마지막 값으로 멈춘다


def test_7_8_daily_other_issues_use_want_date(db, world):
    """# 04 7.8: 그 밖의 이슈는 상태가 오픈·진행·홀드이고 오늘 > 조치희망일이면 오늘 − 조치희망일, 아니면 0. 조치완료는 0, 닫힌 이슈는 멈춘다."""
    with db() as s:
        past, today_, future = date(2027, 1, 11), TODAY, date(2027, 1, 25)
        a = new(s, world, want_date=past)["issue_seq"]
        b = new(s, world, want_date=today_)["issue_seq"]
        d = new(s, world, want_date=future)["issue_seq"]
        e = new(s, world, want_date=past)["issue_seq"]  # 홀드
        f = new(s, world, want_date=past)["issue_seq"]  # 조치완료
        g = new(s, world, want_date=past)["issue_seq"]  # 종료: 멈춘다
        with clock.freeze(NOW):
            iss.act(s, issue_seq=e, action="hold", user_seq=world["pm"], params={"reason": "r"})
            iss.act(s, issue_seq=f, action="done", user_seq=world["pm"], params={"action_text": "x", "action_done_on": TODAY})
            s.get(IsIssue, g).delay_days = 3
            iss.act(s, issue_seq=g, action="close", user_seq=world["pm"])
            stats = run_issue_daily(s, TODAY, pjt_seq=world["pjt"])
        got = {k: s.get(IsIssue, k).delay_days for k in (a, b, d, e, f, g)}
        assert got == {a: 7, b: 0, d: 0, e: 7, f: 0, g: 3}
        assert stats["delay_updated"] == 2


def test_7_8_display_delay_reads_task_state_for_open_work_delay(db, world, monkeypatch):
    """# 04 7.8 표시: 원천이 작업 지연이고 열려 있으면 03의 `delay_days`를 그대로 읽는다(저장값과 다를 수 있다). 원천이 풀리면 저장값."""
    with db() as s:
        a = s.get(IsIssue, new(s, world, src_cd="WK_DELAY", src_key="123", delay_days=2)["issue_seq"])
        monkeypatch.setattr(iss, "wk_delay_days", lambda s_, seqs: {123: 9})
        assert iss.delays_for_display(s, [a]) == {a.issue_seq: 9}
        a.is_src_open = False
        assert iss.delays_for_display(s, [a]) == {a.issue_seq: 2}


# ---------------------------------------------------------------- 7.10 등급과 출처


def test_7_10_grade_floor_is_project_grade(db, world):
    """# 04 7.10: 이슈 등급은 프로젝트 등급 이상. 더 높게 줄 수는 있고, 저장된 등급보다 낮출 수 없다."""
    with db() as s:
        sec = mkproj(s, "GI-S", pm=world["pm"], grade="대외비")
        a = gr.issue_create(s, pjt_seq=sec.pjt_seq, title="x", type_cd="일정 지연", sec_grade="사내")
        assert code_name(s.get(IsIssue, a["issue_seq"]).sec_grade) == "대외비"
        b = gr.issue_create(s, pjt_seq=sec.pjt_seq, title="x", type_cd="일정 지연", sec_grade="통제기술", data_origin="라이선서 제공")
        i = s.get(IsIssue, b["issue_seq"])
        assert code_name(i.sec_grade) == "통제기술" and code_name(i.data_origin) == "라이선서 제공"
        with pytest.raises(Invalid):
            iss.edit(s, issue_seq=i.issue_seq, user_seq=world["pm"], values={"sec_grade": "사내"})
        iss.edit(s, issue_seq=a["issue_seq"], user_seq=world["pm"], values={"sec_grade": "통제기술"})
        assert code_name(s.get(IsIssue, a["issue_seq"]).sec_grade) == "통제기술"


# ---------------------------------------------------------------- 4.3·5.8 사람이 하는 상태 전이


def test_4_3_start_done_close_flow_with_notifications(db, world):
    """# 04 4.3: 오픈 → [조치 시작] 진행 → [조치완료](내용·완료일 필수, 조치자 부서 기록, IS-04 제기자) → [종료]. 이력이 한 줄씩 남는다."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, task_seq=world["make"], raised_by=world["dev2"])["issue_seq"]
        assert recipients(s, "IS-01") == [world["dev"]]  # 조치자 지정
        iss.act(s, issue_seq=a, action="start", user_seq=world["dev"])
        assert code_name(s.get(IsIssue, a).status_cd) == "진행"
        with pytest.raises(Invalid):
            iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_done_on": TODAY})
        with pytest.raises(Invalid):
            iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_text": "처리함"})
        iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_text": "교체 완료", "action_done_on": TODAY})
        i = s.get(IsIssue, a)
        assert code_name(i.status_cd) == "조치완료" and i.action_text == "교체 완료" and i.action_done_on == TODAY
        assert recipients(s, "IS-04") == [world["dev2"]]  # 제기자
        with pytest.raises(Forbidden):  # 조치자는 종료하지 못한다(제기자·PM)
            iss.act(s, issue_seq=a, action="close", user_seq=world["dev"])
        iss.act(s, issue_seq=a, action="close", user_seq=world["dev2"])
        assert code_name(i.status_cd) == "종료" and i.closed_on == TODAY
        assert hist(s, a) == ["CREATE", "START", "DONE", "CLOSE"]
        with pytest.raises(Conflict):
            iss.act(s, issue_seq=a, action="start", user_seq=world["dev"])


def test_4_3_redo_sends_back_to_progress_and_is04_counts_each_done(db, world):
    """# 04 4.3·7.12: [재조치 요청](의견 필수)은 조치완료 → 진행. 다시 조치완료하면 IS-04가 한 번 더(중복 키 `issue_seq·횟수`)."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, raised_by=world["dev2"], action_user_seq=world["dev"])["issue_seq"]
        done = lambda: iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_text": "x", "action_done_on": TODAY})
        done()
        with pytest.raises(Invalid):
            iss.act(s, issue_seq=a, action="redo", user_seq=world["dev2"])
        iss.act(s, issue_seq=a, action="redo", user_seq=world["dev2"], params={"opinion": "다시 확인 필요"})
        i = s.get(IsIssue, a)
        assert code_name(i.status_cd) == "진행" and i.action_done_on is None
        done()
        assert len(items(s, "IS-04")) == 2
        assert [h for h in hist(s, a)] == ["CREATE", "DONE", "REOPEN", "DONE"]


def test_4_3_is04_goes_to_pm_for_system_issue(db, world):
    """# 04 7.12 IS-04: 제기자에게, 시스템 이슈면 PM에게."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, src_cd="NCR", src_key="30", action_user_seq=world["dev"])["issue_seq"]
        iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_text": "x", "action_done_on": TODAY})
        assert recipients(s, "IS-04") == [world["pm"]]


def test_4_3_cancel_needs_reason_and_refuses_auto_issue(db, world):
    """# 04 4.3·5.8 [취소]: 사유 필수, 오픈·진행만, 자동 이슈(작업 지연·게이트 지연·조건 기한경과·NCR)는 취소할 수 없다. 사람이 만든 이슈는 제기자·PM."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, raised_by=world["dev"], action_user_seq=world["dev2"])["issue_seq"]
        with pytest.raises(Invalid):
            iss.act(s, issue_seq=a, action="cancel", user_seq=world["dev"])
        with pytest.raises(Forbidden):  # 조치자(제기자 아님·PM 아님)
            iss.act(s, issue_seq=a, action="cancel", user_seq=world["dev2"], params={"reason": "x"})
        iss.act(s, issue_seq=a, action="cancel", user_seq=world["dev"], params={"reason": "이슈가 아님"})
        i = s.get(IsIssue, a)
        assert code_name(i.status_cd) == "취소" and i.close_reason == "이슈가 아님" and i.closed_on == TODAY
        for src in ("WK_DELAY", "GR_DELAY", "GR_COND", "NCR"):
            auto = new(s, world, src_cd=src, src_key=f"c-{src}")["issue_seq"]
            with pytest.raises(Conflict):
                iss.act(s, issue_seq=auto, action="cancel", user_seq=world["pm"], params={"reason": "x"})
        with pytest.raises(Conflict):  # 취소된 이슈는 고칠 수 없다
            iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"title": "x"})


def test_4_3_hold_and_release_return_to_previous_status(db, world):
    """# 04 4.3 홀드: PM만, 사유 필수, 직전 상태(prev_status_cd)로 돌아간다. 홀드에서는 조치완료·조치 시작이 안 된다."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, action_user_seq=world["dev"])["issue_seq"]
        iss.act(s, issue_seq=a, action="start", user_seq=world["dev"])
        with pytest.raises(Forbidden):
            iss.act(s, issue_seq=a, action="hold", user_seq=world["dev"], params={"reason": "r"})
        with pytest.raises(Invalid):
            iss.act(s, issue_seq=a, action="hold", user_seq=world["pm"])
        iss.act(s, issue_seq=a, action="hold", user_seq=world["pm"], params={"reason": "발주처 회신 대기"})
        i = s.get(IsIssue, a)
        assert code_name(i.status_cd) == "홀드" and code_name(i.prev_status_cd) == "진행"
        with pytest.raises(Conflict):
            iss.act(s, issue_seq=a, action="done", user_seq=world["dev"], params={"action_text": "x", "action_done_on": TODAY})
        iss.act(s, issue_seq=a, action="release", user_seq=world["pm"])
        assert code_name(i.status_cd) == "진행" and i.prev_status_cd is None
        assert hist(s, a)[-2:] == ["HOLD", "RELEASE"]


def test_4_3_pm_can_close_open_issue_but_raiser_cannot(db, world):
    """# 04 4.3·5.8 [종료]: 조치완료에서 제기자·PM, PM은 오픈·진행에서도. 제기자가 오픈에서 종료할 수는 없다(취소를 쓴다)."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, raised_by=world["dev2"], action_user_seq=world["dev"])["issue_seq"]
        with pytest.raises(Forbidden):
            iss.act(s, issue_seq=a, action="close", user_seq=world["dev2"])
        iss.act(s, issue_seq=a, action="close", user_seq=world["pm"])
        assert code_name(s.get(IsIssue, a).status_cd) == "종료"


def test_5_8_delete_only_untouched_manual_issue(db, world):
    """# 04 5.8 [삭제]: 오픈이고 처리 이력이 등록뿐이며 자동 이슈가 아닌 이슈를 제기자·PM이. 처리 이력이 생기면 못 지운다."""
    with db() as s:
        a = new(s, world, raised_by=world["dev"], action_user_seq=world["dev2"])["issue_seq"]
        with pytest.raises(Forbidden):
            iss.remove(s, issue_seq=a, user_seq=world["dev2"])
        iss.remove(s, issue_seq=a, user_seq=world["dev"])
        assert s.get(IsIssue, a) is None
        b = new(s, world, raised_by=world["dev"], action_user_seq=world["dev"])["issue_seq"]
        iss.act(s, issue_seq=b, action="start", user_seq=world["dev"])
        with pytest.raises(Conflict):
            iss.remove(s, issue_seq=b, user_seq=world["pm"])
        auto = new(s, world, src_cd="NCR", src_key="x1")["issue_seq"]
        with pytest.raises(Conflict):
            iss.remove(s, issue_seq=auto, user_seq=world["pm"])


# ---------------------------------------------------------------- 5.8 저장(edit): 권한과 규칙


def test_5_8_edit_permissions_by_field(db, world):
    """# 04 5.8·8.3 [저장]: 제기자(오픈일 때 전부)·PM(전부)·조치자(처리 칸만). 조치자가 제목을 고치면 403, 무관한 사람은 403."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, raised_by=world["dev2"], action_user_seq=world["dev"])["issue_seq"]
        iss.edit(s, issue_seq=a, user_seq=world["dev2"], values={"title": "제목 수정", "content": "내용"})  # 제기자, 오픈
        with pytest.raises(Forbidden):
            iss.edit(s, issue_seq=a, user_seq=world["dev"], values={"title": "조치자가 고침"})
        iss.edit(s, issue_seq=a, user_seq=world["dev"], values={"want_date": date(2027, 2, 1)})  # 조치자는 처리 칸
        with pytest.raises(Forbidden):
            iss.edit(s, issue_seq=a, user_seq=world["pmo"], values={"title": "x"})  # 팀원도 아닌 PMO 역할은 제기자·PM·조치자가 아니다
        i = s.get(IsIssue, a)
        assert i.title == "제목 수정" and i.want_date == date(2027, 2, 1)
        iss.act(s, issue_seq=a, action="start", user_seq=world["dev"])
        with pytest.raises(Forbidden):  # 오픈이 아니면 제기자의 전부 수정 권한이 없다
            iss.edit(s, issue_seq=a, user_seq=world["dev2"], values={"title": "다시"})
        iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"title": "PM이 고침"})
        assert s.get(IsIssue, a).title == "PM이 고침"


def test_5_8_auto_issue_fields_locked_but_pm_can_adjust(db, world):
    """# 04 5.8 규칙 1: 자동 이슈는 구분·제목·내용·작업을 화면에서 못 고친다. 조치자·조치희망일·심각도·GR 블로커는 PM이 고칠 수 있다."""
    with db() as s:
        a = new(s, world, src_cd="WK_DELAY", src_key="9")["issue_seq"]
        with pytest.raises(Conflict):
            iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"title": "바꿈"})
        with pytest.raises(Conflict):
            iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"task_seq": world["make"]})
        r = iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"action_user_seq": world["dev"], "want_date": date(2027, 3, 1), "severity_cd": "긴급"})
        assert set(r["changed"]) == {"action_user_seq", "want_date", "severity_cd"}
        assert [i.recipient_seq for i in items(s, "IS-01") if i.ref_seq == a][-1] == world["dev"] and [i.recipient_seq for i in items(s, "IS-02") if i.ref_seq == a] == [world["pm"]]
        assert "ASSIGN" in hist(s, a)


def test_5_8_action_plan_moves_open_to_progress(db, world):
    """# 04 4.3·5.8: 조치계획을 저장하면 오픈 → 진행(START)."""
    with db() as s:
        a = new(s, world, action_user_seq=world["dev"])["issue_seq"]
        iss.edit(s, issue_seq=a, user_seq=world["dev"], values={"action_plan": "협력사와 일정 협의"})
        i = s.get(IsIssue, a)
        assert code_name(i.status_cd) == "진행" and i.action_plan == "협력사와 일정 협의" and hist(s, a)[-1] == "START"


def test_7_5_blocker_edit_rights_and_off_reason(db, world):
    """# 04 5.8 규칙 1·7.5: GR 블로커는 PM·PMO만 켜고 끈다. 끌 때 사유가 필수(BLOCKER_OFF). 켜면 IS-05, 대상 게이트는 작업의 STAGE 게이트."""
    with db() as s, clock.freeze(NOW):
        a = new(s, world, task_seq=world["make"], raised_by=world["dev"], action_user_seq=world["dev2"])["issue_seq"]
        with pytest.raises(Forbidden):
            iss.edit(s, issue_seq=a, user_seq=world["dev"], values={"is_gr_blocker": True})
        r = iss.edit(s, issue_seq=a, user_seq=world["pmo"], values={"is_gr_blocker": True})
        assert r["changed"] == ["is_gr_blocker"] and s.get(IsIssue, a).blocker_gate_seq == world["gate"]["GR4"]
        assert set(recipients(s, "IS-05")) == {world["pm"], world["pmo"]}
        with pytest.raises(Invalid):
            iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"is_gr_blocker": False})
        iss.edit(s, issue_seq=a, user_seq=world["pm"], values={"is_gr_blocker": False}, blocker_off_reason="발주처가 인정함")
        i = s.get(IsIssue, a)
        assert not i.is_gr_blocker and i.blocker_gate_seq is None
        last = s.scalars(select(IsHist).where(IsHist.issue_seq == a, IsHist.action == "BLOCKER_OFF")).one()
        assert last.note == "발주처가 인정함"


def test_5_8_register_partner_only_own_task_and_blocker_rights(db, world, make_user):
    """# 04 8.3 `IS_CREATE`: 협력업체는 자기가 담당한 작업의 이슈만. GR 블로커 지정은 PM·PMO만."""
    par = make_user("gipar", ["PARTNER"], kind="협력업체")
    with db() as s:
        p = s.get(PjProject, world["pjt"])
        join(s, p, par, "협력업체")
        own = mktask(s, p, "협력업체 작업", stage="제작", assignee=par, disp_id=7)
        vals = dict(type_cd="품질 문제", title="협력사 이슈", content="내용", severity_cd="중요")
        with pytest.raises(Forbidden):
            iss.register(s, user_seq=par, pjt_seq=world["pjt"], values={**vals, "task_seq": world["make"]})
        with pytest.raises(Forbidden):
            iss.register(s, user_seq=par, pjt_seq=world["pjt"], values=vals)
        r = iss.register(s, user_seq=par, pjt_seq=world["pjt"], values={**vals, "task_seq": own.task_seq})
        assert s.get(IsIssue, r["issue_seq"]).raised_by == par
        with pytest.raises(Forbidden):
            iss.register(s, user_seq=world["dev"], pjt_seq=world["pjt"], values={**vals, "is_gr_blocker": True, "task_seq": world["make"]})
        r2 = iss.register(s, user_seq=world["pm"], pjt_seq=world["pjt"], values={**vals, "is_gr_blocker": True, "task_seq": world["make"]})
        assert s.get(IsIssue, r2["issue_seq"]).blocker_gate_seq == world["gate"]["GR4"]
        with pytest.raises(Invalid):
            iss.register(s, user_seq=world["pm"], pjt_seq=world["pjt"], values={**vals, "title": ""})


# ---------------------------------------------------------------- 7.12 알림


def test_7_12_is01_is02_is05_dedup_and_no_self_notice(db, world):
    """# 04 7.12: IS-01 조치자 지정(자기 자신이면 안 보냄, 중복 키 issue_seq·조치자), IS-02 H 등록 PM, IS-05 PM·승인자(해당 게이트 승인자가 있으면 그 사람)."""
    with db() as s, clock.freeze(NOW):
        new(s, world, raised_by=world["dev"], action_user_seq=world["dev"])  # 자기 자신
        assert items(s, "IS-01") == []
        a = new(s, world, raised_by=world["dev"], action_user_seq=world["dev2"], severity_cd="긴급", task_seq=world["make"], is_gr_blocker=True)
        assert recipients(s, "IS-01") == [world["dev2"]] and recipients(s, "IS-02") == [world["pm"]]
        assert set(recipients(s, "IS-05")) == {world["pm"], world["pmo"]}
        it = items(s, "IS-05")[0]
        assert it.ref_table == "is_issue" and it.ref_seq == a["issue_seq"] and "GR4 제작 점검" in it.message and "I-0" in it.message
        assert it.link_url.endswith(f"issue={a['issue_seq']}") or "issue=" in it.link_url
        # 승인자가 따로 정해진 게이트
        from pms.modules.gr.models import GrGate

        s.get(GrGate, world["gate"]["GR3"]).approver_user_seq = world["dev"]
        b = new(s, world, task_seq=world["proc"], is_gr_blocker=True)
        assert {i.recipient_seq for i in items(s, "IS-05") if i.ref_seq == b["issue_seq"]} == {world["pm"], world["dev"]}


def test_7_12_ncr_issue_notifications_share_merge_key(db, world):
    """# 04 7.12·구현 안내 7: 원천이 NCR이면 `merge_key`를 비워도 04가 `NCR:{부적합번호}`로 채워 IS-01·IS-02·IS-05에 넣는다(05의 MF-01과 합쳐진다). 다른 원천은 비운다."""
    from pms.modules.mf.models import MfNcr

    with db() as s:
        n = MfNcr(pjt_seq=world["pjt"], ncr_no="NCR-2027-0031", sec_grade=c(s, "1008", "사내"), data_origin=c(s, "1009", "자사"))
        s.add(n)
        s.flush()
        a = new(s, world, src_cd="NCR", src_key=str(n.ncr_seq), type_cd="품질 문제", severity_cd="긴급", task_seq=world["make"], is_gr_blocker=True,
                action_user_seq=world["dev"])
        got = {(i.merge_key) for r in ("IS-01", "IS-02", "IS-05") for i in items(s, r, world["pjt"])}
        assert got == {"NCR:NCR-2027-0031"} and a["created"] == 1
        new(s, world, severity_cd="긴급", action_user_seq=world["dev2"])
        assert {i.merge_key for i in items(s, "IS-02", world["pjt"])} == {"NCR:NCR-2027-0031", None}
        # 05가 merge_key를 직접 넘기면 그 값을 쓴다
        new(s, world, src_cd="NCR", src_key="999", severity_cd="긴급", merge_key="NCR:직접")
        assert "NCR:직접" in {i.merge_key for i in items(s, "IS-02", world["pjt"])}


def test_7_12_is03_extractor_and_rk02_registered(db, world):
    """# 04 7.12·7.8: IS-03은 조치희망일이 지난 오픈·진행·홀드 이슈의 조치자에게(`is_overdue_targets`, 중복 키 issue_seq). seed의 extractor 이름과 같은 키로 등록된다."""
    from pms.modules.sy.models import NtRule
    from pms.modules.sy.notify import EXTRACTORS
    from plant_common.db.engine import current_session  # noqa: F401

    with db() as s:
        for name in ("is_overdue_targets", "rk_overdue_targets"):
            assert s.scalars(select(NtRule).where(NtRule.extractor == name)).first() is not None
            assert name in EXTRACTORS


# ---------------------------------------------------------------- 4.6 시연 사례


def test_4_6_demo_cases_ncr_and_start_delay_issues(db, world):
    """# 04 4.6: I-004 NCR 이슈 = 품질 문제·H·제작 STAGE 작업이라 GR4를 막는 GR 블로커·`NCR:NCR-2027-0031`. I-002 착수지연 자동 이슈는 14일이 된 날 M → H, PM에게 IS-02."""
    from pms.modules.mf.models import MfNcr

    with db() as s, clock.freeze(NOW):
        n = MfNcr(pjt_seq=world["pjt"], ncr_no="NCR-2027-0031", sec_grade=c(s, "1008", "사내"), data_origin=c(s, "1009", "자사"))
        s.add(n)
        s.flush()
        # I-002: 03이 착수지연으로 만든 자동 이슈(지연 1일, 조치희망일 2027-01-12)
        i2 = new(s, world, type_cd="일정 지연", src_cd="WK_DELAY", src_key=str(world["make"]), delay_days=1, title="[2호기] 고압 모듈 조립 (헤더 취부) — 착수 1일 지연",
                 task_seq=world["make"], want_date=date(2027, 1, 12))
        # I-004: 05가 NCR을 받아 만든 이슈(조치희망일은 발행일 + 14일)
        i4 = new(s, world, type_cd="품질 문제", severity_cd="긴급", src_cd="NCR", src_key=str(n.ncr_seq), task_seq=world["make"], is_gr_blocker=True,
                 want_date=date(2027, 1, 25), title="NCR NCR-2027-0031 RT 보수 — [2호기] 고압 모듈 용접")
        a, b = s.get(IsIssue, i2["issue_seq"]), s.get(IsIssue, i4["issue_seq"])
        assert (a.issue_no, b.issue_no) == (1, 2)
        assert code_name(b.type_cd) == "품질 문제" and code_name(b.severity_cd) == "긴급" and b.is_gr_blocker and b.blocker_gate_seq == world["gate"]["GR4"]
        assert code_name(b.src_cd) == "NCR" and b.is_src_open and b.raised_by == system_user("시스템", session=s)
        assert {i.merge_key for i in items(s, "IS-05", world["pjt"])} == {"NCR:NCR-2027-0031"}
        assert a.title.startswith("[2호기]") and code_name(a.severity_cd) == "중요" and a.action_user_seq == world["dev"]
        # D 아침 배치: 03의 지연일수가 14일이 되면 M → H, PM에게 IS-02
        import pms.modules.gr.issue as m

        orig = m.wk_delay_days
        m.wk_delay_days = lambda s_, seqs: {world["make"]: 14}
        try:
            run_issue_daily(s, TODAY)
        finally:
            m.wk_delay_days = orig
        assert code_name(a.severity_cd) == "긴급" and a.delay_days == 14
        assert world["pm"] in recipients(s, "IS-02", world["pjt"])
        # NCR이 종결되면 05가 종료 처리를 부르고, 다시 미결로 오면 다시 연다
        assert gr.issue_close(s, src_cd="NCR", src_key=str(n.ncr_seq), reason="NCR 종결")[0]["result"] == "종료함"
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][3]["blocker_count"] == 0
        assert gr.issue_reopen(s, src_cd="NCR", src_key=str(n.ncr_seq))["reopened"]
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][3]["blocker_count"] == 1
