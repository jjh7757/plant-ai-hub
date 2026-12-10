"""04 리스크 처리: 위험도·매트릭스(7.6절), 상태 전이(4.4절), 이슈 전환, 재평가 이력, RK-01(7.12절), 시연 사례(4.6절)."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.gr import issue as iss
from pms.modules.gr import risk
from pms.modules.gr import services as gr
from pms.modules.gr.models import IsIssue, RkRisk, RkRiskHist

from .grkit import TODAY, items, join, mkgates, mkproj, mktask, recipients

NOW = datetime(2027, 1, 18, 9, 0)


@pytest.fixture()
def world(db, make_user):
    pm, pmo = make_user("gkpm", ["PM"]), make_user("gkpmo", ["PMO"])
    dev, dev2 = make_user("gkdev", ["GENERAL"]), make_user("gkdev2", ["GENERAL"])
    with db() as s:
        p = mkproj(s, "GK-1", pm=pm, pmo=pmo)
        join(s, p, dev, "팀원")
        join(s, p, dev2, "팀원")
        mkgates(s, p)
        t = mktask(s, p, "고압 헤더 구매", stage="조달", assignee=dev, disp_id=5)
        w = dict(pm=pm, pmo=pmo, dev=dev, dev2=dev2, pjt=p.pjt_seq, task=t.task_seq)
    return w


def mk(s, w, user=None, **kw):
    v = dict(class_cd="일정", title="가공 협력사 한 곳에 의존", prob=2, impact=3, response_cd="완화", owner_user_seq=w["dev"], due_date=date(2027, 1, 29))
    v.update(kw)
    return risk.create(s, user_seq=user or w["pm"], pjt_seq=w["pjt"], values=v)


def hist(s, risk_seq):
    return [h.action for h in s.scalars(select(RkRiskHist).where(RkRiskHist.risk_seq == risk_seq).order_by(RkRiskHist.hist_seq))]


# ---------------------------------------------------------------- 7.6 위험도와 매트릭스


def test_7_6_score_is_prob_times_impact_and_grades():
    """# 04 7.6: 위험도 = 발생 × 영향 = 1, 2, 3, 4, 6, 9. 칸 색 단계는 1~2 낮음, 3~4 중간, 6~9 높음(5.9절)."""
    assert sorted({risk.score_of(p, i) for p in (1, 2, 3) for i in (1, 2, 3)}) == [1, 2, 3, 4, 6, 9]
    assert [risk.grade_of(x) for x in (1, 2, 3, 4, 6, 9)] == ["낮음", "낮음", "중간", "중간", "높음", "높음"]


def test_7_6_create_computes_score_and_accepts_names_and_codes(db, world):
    """# 04 7.6: 저장 때 위험도를 계산한다. 발생·영향은 1~3, 이름(상·중·하), 4022 코드값 어느 것으로 와도 된다. 범위 밖이면 422."""
    with db() as s:
        a = mk(s, world, prob="상", impact=code("4022", "하", session=s))
        r = s.get(RkRisk, a["risk_seq"])
        assert (r.prob, r.impact, r.score, r.risk_no) == (3, 1, 3, 1)
        assert code_name(r.status_cd) == "관리" and r.identified_on == clock.today()
        assert hist(s, r.risk_seq) == ["CREATE"] and r.created_by == world["pm"]
        assert mk(s, world)["risk_no"] == 2
        for bad in (0, 4, "최상"):
            with pytest.raises(Invalid):
                mk(s, world, prob=bad)


def test_7_6_matrix_excludes_resolved_and_counts_cells(db, world):
    """# 04 7.6 매트릭스: 해결을 뺀 리스크(관리·이슈)를 (발생, 영향) 칸에 센다. 주의 필요 = 관리이고 위험도 ≥ 6, 이슈 전환 수, 해결 수."""
    with db() as s, clock.freeze(NOW):
        a = mk(s, world, prob=2, impact=3)["risk_seq"]  # 6 관리
        b = mk(s, world, prob=3, impact=2)["risk_seq"]  # 6 관리
        mk(s, world, prob=2, impact=2)  # 4 관리
        d = mk(s, world, prob=1, impact=2)["risk_seq"]  # 2 해결
        e = mk(s, world, prob=3, impact=3)["risk_seq"]  # 9 이슈 전환
        risk.resolve(s, risk_seq=d, user_seq=world["pm"], resolve_text="환율 안정")
        risk.to_issue(s, risk_seq=e, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="긴급", title="t", action_user_seq=world["dev"], want_date=date(2027, 2, 1)))
        sm = gr.risk_summary(s, pjt_seqs=[world["pjt"]])
        cells = {(c["prob"], c["impact"]): c["count"] for c in sm["matrix"]}
        assert cells[(2, 3)] == 1 and cells[(3, 2)] == 1 and cells[(2, 2)] == 1 and cells[(3, 3)] == 1 and cells[(1, 2)] == 0
        assert sum(cells.values()) == 4  # 해결 제외
        assert (sm["attention_count"], sm["managing_count"], sm["resolved_count"], sm["to_issue_count"]) == (2, 3, 1, 1)
        rows = risk.matrix_rows(s, sm["matrix"])
        assert {(r["prob"], r["impact"]): r["grade"] for r in rows}[(1, 1)] == "낮음" and {(r["prob"], r["impact"]): r["grade"] for r in rows}[(2, 2)] == "중간"
        assert {(r["prob"], r["impact"]): r["grade"] for r in rows}[(3, 3)] == "높음"
        assert a and b


# ---------------------------------------------------------------- 4.4 상태 전이와 권한


def test_4_4_create_required_fields_team_owner_and_share_rights(db, world, make_user):
    """# 04 5.10: 분류·리스크·발생·영향·대처·담당·대응 기한이 필수, 담당은 프로젝트 팀원, 식별 작업은 같은 프로젝트, 전사 공유는 PM·PMO만."""
    outsider = make_user("gkout", ["GENERAL"])
    with db() as s:
        for f in ("class_cd", "title", "response_cd", "owner_user_seq", "due_date", "prob", "impact"):
            with pytest.raises(Invalid):
                mk(s, world, **{f: None})
        with pytest.raises(Invalid):
            mk(s, world, owner_user_seq=outsider)
        other = mkproj(s, "GK-O")
        with pytest.raises(Invalid):
            mk(s, world, task_seq=mktask(s, other, "남의 작업").task_seq)
        with pytest.raises(Forbidden):
            mk(s, world, user=world["dev"], is_shared=True)
        assert s.get(RkRisk, mk(s, world, user=world["pmo"], is_shared=True)["risk_seq"]).is_shared
        assert s.get(RkRisk, mk(s, world, task_seq=world["task"])["risk_seq"]).task_seq == world["task"]


def test_4_4_resolve_reopen_and_status_guards(db, world):
    """# 04 4.4: [해결](해결 내용 필수, PM·담당) → 해결일·내용. [다시 열기](PM)는 관리로. 관리가 아니면 해결·전환이 안 된다."""
    with db() as s, clock.freeze(NOW):
        a = mk(s, world)["risk_seq"]
        with pytest.raises(Invalid):
            risk.resolve(s, risk_seq=a, user_seq=world["pm"], resolve_text=" ")
        with pytest.raises(Forbidden):
            risk.resolve(s, risk_seq=a, user_seq=world["dev2"], resolve_text="x")
        risk.resolve(s, risk_seq=a, user_seq=world["dev"], resolve_text="분할 납품으로 해소")  # 담당
        r = s.get(RkRisk, a)
        assert code_name(r.status_cd) == "해결" and r.resolved_on == TODAY and r.resolve_text == "분할 납품으로 해소"
        with pytest.raises(Conflict):
            risk.resolve(s, risk_seq=a, user_seq=world["pm"], resolve_text="x")
        with pytest.raises(Conflict):
            risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values={})
        with pytest.raises(Forbidden):
            risk.reopen(s, risk_seq=a, user_seq=world["dev"])
        risk.reopen(s, risk_seq=a, user_seq=world["pm"])
        assert code_name(r.status_cd) == "관리" and r.resolved_on is None and r.resolve_text is None
        assert hist(s, a) == ["CREATE", "RESOLVE", "REOPEN"]
        with pytest.raises(Conflict):
            risk.reopen(s, risk_seq=a, user_seq=world["pm"])


def test_4_4_to_issue_creates_issue_with_risk_source_and_links_back(db, world):
    """# 04 4.4·5.10: [이슈 전환]은 이슈 생성 처리(원천 리스크 전환, 키 = risk_seq)를 불러 이슈를 만들고 리스크는 `이슈`가 된다. 연결 이슈가 남는다. IS-01 조치자."""
    with db() as s:
        a = mk(s, world, task_seq=world["task"])["risk_seq"]
        with pytest.raises(Forbidden):
            risk.to_issue(s, risk_seq=a, user_seq=world["dev2"], values={})
        with pytest.raises(Invalid):
            risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="중요", title="x"))
        res = risk.to_issue(s, risk_seq=a, user_seq=world["dev"], values=dict(  # 담당도 전환할 수 있다
            type_cd="일정 지연", severity_cd="중요", title="[일정 지연] 협력사 납품 지연", content="발생", action_user_seq=world["dev2"], want_date=date(2027, 2, 1)))
        r, i = s.get(RkRisk, a), s.get(IsIssue, res["issue_seq"])
        assert code_name(r.status_cd) == "이슈" and r.issue_seq == i.issue_seq and hist(s, a) == ["CREATE", "TO_ISSUE"]
        assert code_name(i.src_cd) == "리스크 전환" and i.src_key == str(a) and i.task_seq == world["task"] and i.title == "협력사 납품 지연"
        assert i.raised_by == world["dev"] and not i.is_src_open
        assert world["dev2"] in recipients(s, "IS-01", world["pjt"])
        with pytest.raises(Conflict):  # 이미 이슈
            risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values={})


def test_7_6_issue_closed_resolves_risk_and_cancelled_returns_to_manage(db, world):
    """# 04 7.6·4.4: 전환된 이슈가 종료되면 리스크를 해결(해결일 = 종료일, 해결 내용 = 조치내용)로, 취소되면 관리로. 같은 트랜잭션에서. 취소 뒤 다시 전환할 수 있다."""
    vals = dict(type_cd="품질 문제", severity_cd="중요", title="용접 결함", action_user_seq=None, want_date=date(2027, 2, 1))
    with db() as s, clock.freeze(NOW):
        a = mk(s, world)["risk_seq"]
        i = risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values={**vals, "action_user_seq": world["dev"]})["issue_seq"]
        iss.act(s, issue_seq=i, action="done", user_seq=world["dev"], params={"action_text": "재용접 완료", "action_done_on": TODAY})
        assert code_name(s.get(RkRisk, a).status_cd) == "이슈"  # 조치완료는 아직
        iss.act(s, issue_seq=i, action="close", user_seq=world["pm"])
        r = s.get(RkRisk, a)
        assert code_name(r.status_cd) == "해결" and r.resolved_on == TODAY and r.resolve_text == "재용접 완료" and hist(s, a)[-1] == "AUTO_RESOLVE"
        # 해결된 리스크를 다시 열어 전환 → 이슈를 취소하면 관리로
        risk.reopen(s, risk_seq=a, user_seq=world["pm"])
        j = risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values={**vals, "action_user_seq": world["dev"]})["issue_seq"]
        assert j != i and s.get(RkRisk, a).issue_seq == j
        iss.act(s, issue_seq=j, action="cancel", user_seq=world["pm"], params={"reason": "발생하지 않음"})
        assert code_name(s.get(RkRisk, a).status_cd) == "관리" and hist(s, a)[-1] == "BACK_TO_MANAGE"
        assert gr.risk_summary(s, pjt_seqs=[world["pjt"]])["to_issue_count"] == 0


def test_7_6_auto_close_of_converted_issue_also_resolves_risk(db, world):
    """# 04 7.6: 이슈 종료 처리(자동 종료)로 닫혀도 같다(이슈 상태 변경이 한 곳에서 리스크를 맞춘다)."""
    with db() as s:
        a = mk(s, world)["risk_seq"]
        i = risk.to_issue(s, risk_seq=a, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="중요", title="x", action_user_seq=world["dev"], want_date=date(2027, 2, 1)))["issue_seq"]
        assert gr.issue_close(s, issue_seq=i, reason="원천 해소") == [{"issue_seq": i, "result": "종료함"}]
        assert code_name(s.get(RkRisk, a).status_cd) == "해결"


def test_4_4_only_manage_can_reassess_and_history_rows(db, world):
    """# 04 4.4: 관리인 리스크만 발생·영향을 고칠 수 있고, 고칠 때마다 재평가 이력(REASSESS)이 남는다. 재평가는 PM·담당만, 식별자는 그 밖의 칸만."""
    with db() as s:
        a = mk(s, world, user=world["dev2"], prob=1, impact=2)["risk_seq"]  # 식별자 dev2, 담당 dev
        risk.edit(s, risk_seq=a, user_seq=world["dev2"], values={"response_plan": "대응 계획", "title": "제목 수정"})  # 식별자: 평가 외 칸
        with pytest.raises(Forbidden):
            risk.edit(s, risk_seq=a, user_seq=world["dev2"], values={"prob": 3})
        with pytest.raises(Forbidden):
            risk.edit(s, risk_seq=a, user_seq=world["pmo"], values={"title": "x"})  # PMO는 식별자·PM·담당이 아니다
        r = risk.edit(s, risk_seq=a, user_seq=world["dev"], values={"prob": 3, "impact": 2})
        row = s.get(RkRisk, a)
        assert r["changed"] == ["prob"] and (row.prob, row.impact, row.score) == (3, 2, 6)
        h = s.scalars(select(RkRiskHist).where(RkRiskHist.risk_seq == a, RkRiskHist.action == "REASSESS")).one()
        assert (h.prob, h.impact, h.score, code_name(h.status_cd)) == (3, 2, 6, "관리") and h.acted_by == world["dev"]
        assert risk.edit(s, risk_seq=a, user_seq=world["dev"], values={"prob": 3})["changed"] == []  # 같은 값은 변경 없음
        risk.resolve(s, risk_seq=a, user_seq=world["pm"], resolve_text="x")
        with pytest.raises(Conflict):
            risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"impact": 1})
        risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"response_plan": "해결 뒤 메모"})  # 평가 외 칸은 가능
        with pytest.raises(Forbidden):
            risk.edit(s, risk_seq=a, user_seq=world["dev"], values={"is_shared": True})


def test_4_4_delete_rules(db, world):
    """# 04 5.10 [삭제]: 관리이고 이슈 전환 이력이 없을 때 식별자·PM. 전환한 적이 있으면(취소돼 관리로 돌아와도) 못 지운다."""
    with db() as s:
        a = mk(s, world, user=world["dev2"])["risk_seq"]
        with pytest.raises(Forbidden):
            risk.remove(s, risk_seq=a, user_seq=world["dev"])
        risk.remove(s, risk_seq=a, user_seq=world["dev2"])
        assert s.get(RkRisk, a) is None and not s.scalars(select(RkRiskHist).where(RkRiskHist.risk_seq == a)).all()
        b = mk(s, world)["risk_seq"]
        i = risk.to_issue(s, risk_seq=b, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="중요", title="x", action_user_seq=world["dev"], want_date=date(2027, 2, 1)))["issue_seq"]
        with pytest.raises(Conflict):
            risk.remove(s, risk_seq=b, user_seq=world["pm"])
        with pytest.raises(Conflict):  # 리스크에서 전환한 이슈는 지울 수 없다
            iss.remove(s, issue_seq=i, user_seq=world["pm"])
        iss.act(s, issue_seq=i, action="cancel", user_seq=world["pm"], params={"reason": "x"})
        with pytest.raises(Conflict):
            risk.remove(s, risk_seq=b, user_seq=world["pm"])


# ---------------------------------------------------------------- 7.12 알림


def test_7_12_rk01_on_entering_attention_only(db, world):
    """# 04 7.6·7.12 RK-01: 주의 필요(관리·위험도 ≥ 6)가 되는 순간(등록·재평가) PM에게. 이미 주의 필요인 채 고쳐도 다시 보내지 않는다. 6 미만 등록은 안 보낸다."""
    with db() as s, clock.freeze(NOW):
        mk(s, world, prob=2, impact=2)  # 4
        assert items(s, "RK-01") == []
        a = mk(s, world, prob=2, impact=3)["risk_seq"]  # 6 → 등록 때 주의 필요
        assert recipients(s, "RK-01", world["pjt"]) == [world["pm"]]
        it = items(s, "RK-01")[0]
        assert it.ref_table == "rk_risk" and it.ref_seq == a and "R-002" in it.message and "6" in it.message and "risks?risk=" in it.link_url
        risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"impact": 2})  # 4로 내림
        assert len(items(s, "RK-01")) == 1
        risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"prob": 3, "impact": 3})  # 9로 다시 주의 필요 진입
        assert len(items(s, "RK-01")) == 2
        risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"response_plan": "계획"})
        risk.edit(s, risk_seq=a, user_seq=world["pm"], values={"impact": 3, "prob": 3})
        assert len(items(s, "RK-01")) == 2


def test_7_6_attention_threshold_follows_setting(db, world):
    """# 04 3.2·7.6: 주의 필요 문턱은 설정 `rk.attention_score`를 따른다."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("rk.attention_score", 4, session=s)
        mk(s, world, prob=2, impact=2)
        assert len(items(s, "RK-01")) == 1
        assert gr.risk_summary(s, pjt_seqs=[world["pjt"]])["attention_count"] == 1


def test_7_6_rk02_overdue_targets_owner(db, world):
    """# 04 7.6·7.12 RK-02: 대응 기한이 지난 `관리` 리스크만 대상이다. 해결·이슈 전환·기한 안 지난 것은 아니다(알림은 test_issue_extractors)."""
    with db() as s:
        late = mk(s, world, due_date=date(2027, 1, 10))["risk_seq"]
        mk(s, world, due_date=date(2027, 2, 10))
        done = mk(s, world, due_date=date(2027, 1, 10))["risk_seq"]
        risk.resolve(s, risk_seq=done, user_seq=world["pm"], resolve_text="x")
        conv = mk(s, world, due_date=date(2027, 1, 10))["risk_seq"]
        risk.to_issue(s, risk_seq=conv, user_seq=world["pm"], values=dict(type_cd="일정 지연", severity_cd="중요", title="x", action_user_seq=world["dev"], want_date=date(2027, 2, 1)))
        assert [r.risk_seq for r in risk.overdue_targets(s, TODAY) if r.pjt_seq == world["pjt"]] == [late]  # 시연 seed의 리스크는 거른다
        assert [r for r in risk.overdue_targets(s, date(2027, 1, 10)) if r.pjt_seq == world["pjt"]] == []  # 기한 당일은 지나지 않았다


# ---------------------------------------------------------------- 4.6 시연 사례


def test_4_6_demo_risks_r001_to_r004(db, world):
    """# 04 4.6: R-001 중×상 6, R-002 상×중 6(처음 발생 중 4 → 2027-01-12 상으로 재평가해 주의 필요, 재평가 이력 한 줄, PM에게 RK-01), R-003 중×중 4,
    R-004 해결. 요약: 주의 필요 2 · 관리중 3 · 해결 1 · 이슈 전환 0, 매트릭스는 세 칸."""
    with db() as s, clock.freeze(NOW):
        mk(s, world, class_cd="일정", title="고압 헤더 가공을 협력사 한 곳에 맡김", prob=2, impact=3, response_cd="완화")
        r2 = mk(s, world, class_cd="기술", title="2~4호기 고압 모듈 용접 결함 재발", prob=2, impact=2, response_cd="완화")["risk_seq"]
        assert items(s, "RK-01") != [] and len(items(s, "RK-01")) == 1  # R-001이 6으로 등록되어 주의 필요
        mk(s, world, class_cd="품질", title="발주처 입회 검사 일정 충돌", prob=2, impact=2, response_cd="회피")
        r4 = mk(s, world, class_cd="원가", title="수입 튜브 환율 상승", prob=1, impact=2, response_cd="수용")["risk_seq"]
        risk.resolve(s, risk_seq=r4, user_seq=world["pm"], resolve_text="환율 안정")
        risk.edit(s, risk_seq=r2, user_seq=world["dev"], values={"prob": "상"})
        sm = gr.risk_summary(s, pjt_seqs=[world["pjt"]])
        assert (sm["attention_count"], sm["managing_count"], sm["resolved_count"], sm["to_issue_count"]) == (2, 3, 1, 0)
        assert sorted((c["prob"], c["impact"], c["count"]) for c in sm["matrix"] if c["count"]) == [(2, 2, 1), (2, 3, 1), (3, 2, 1)]
        assert len(items(s, "RK-01")) == 2 and [a["risk_label"] for a in sm["attention_list"]] == ["R-001", "R-002"]
        assert hist(s, r2) == ["CREATE", "REASSESS"]
