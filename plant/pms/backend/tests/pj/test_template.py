"""02 7.7 호기 펼침, 7.8 템플릿에서 WBS 만들기 절차, 02-08 규칙."""

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.pj import lock
from pms.modules.pj.models import (
    PjHistory, PjProject, WbBaseline, WbDep, WbSnapshot, WbStage, WbTask, WbTaskAssign, WbTemplate, WbTemplateDep, WbTemplateTask,
)
from pms.modules.pj.template import create_wbs_from_template, preview_template

from .pjkit import by_name, patch, project, root, stage_seq_of, team

D = date

STAGES_1_6 = ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]
DUE = [D(2026, 12, 15), D(2027, 3, 31), D(2027, 6, 30), D(2027, 9, 30)]
UNITS = [{"unit_seq": 11 + i, "unit_order": i + 1, "due_date": DUE[i]} for i in range(4)]


def _stub_05(monkeypatch, units=UNITS):
    calls = []
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: list(units),
          register_module=lambda s, **kw: calls.append(kw) or {"ok": True},
          release_module=lambda s, task_key: None, on_tasks_deleted=lambda s, task_keys: None,
          count_refs=lambda s, task_keys=None, task_seqs=None: {k: {"removable": True} for k in (task_keys or [])})
    return calls


def _setup(s, no, pm):
    p = project(s, no, pm_user_seq=pm)
    r = root(s, p.pjt_seq, "청솔복합 2단계 HRSG 제작")
    team(s, p.pjt_seq, pm, "PM")
    return p, r


def _hrsg(s):
    return s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)", WbTemplate.ver == 1))


def _create(s, p, pm, stages=STAGES_1_6, units=(11, 12, 13, 14), start=D(2026, 3, 2), **kw):
    return create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=_hrsg(s), stage_seqs=[stage_seq_of(s, n) for n in stages], start_date=start,
                                    unit_seqs=list(units), user_seq=pm, session_id="W1", **kw)


def test_standard_template_four_units_rows_modules_and_names(db, make_user, monkeypatch):
    """# 02 7.7·7.8 표준 템플릿 47행 → 4호기 113행(펼침 없는 25행 + 22행 × 4기). 모듈 12개를 05에 등록. 이름 `[n호기] `, 이웃한 펼침 행은 호기 순서로 묶는다.
    # 02 7.16 ① 작업순서: 3.6 [2호기] 가공품 입고, 4.5 [2호기] 고압 모듈(4.5.1~4.5.4), 5.4 [2호기] 수압시험, 6.3 [2호기] 출하."""
    pm = make_user("tpm1")
    calls = _stub_05(monkeypatch)
    with db() as s:
        p, r = _setup(s, "TST-TP1", pm)
        out = _create(s, p, pm)
        n = s.scalar(select(func.count()).select_from(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_not(None)))
        assert n == 113 and out["row_count"] == 113 and out["unit_count"] == 4 and out["module_count"] == 12 and len(calls) == 12
        rows = {t.wbs_no: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq))}
        assert rows["3.6"].task_name == "[2호기] 가공품 입고" and rows["3.5"].task_name == "[1호기] 가공품 입고"
        assert rows["4.1"].task_name == "[1호기] 고압 모듈" and rows["4.4"].task_name == "[1호기] 드럼 제작" and rows["4.5"].task_name == "[2호기] 고압 모듈"
        assert [rows[f"4.5.{i}"].task_name for i in (1, 2, 3, 4)] == [
            "[2호기] 고압 튜브 벤딩·핀 가공", "[2호기] 고압 모듈 조립 (헤더 취부)", "[2호기] 고압 모듈 용접", "[2호기] 고압 모듈 비파괴검사(RT)"]
        assert rows["5.4"].task_name == "[2호기] 수압시험" and rows["5.5"].task_name == "[2호기] 최종검사(발주처 입회)"
        assert rows["5.6"].task_name == "[2호기] 도장·포장" and rows["6.3"].task_name == "[2호기] 출하"
        assert rows["5.13"].task_name == "데이터북 제출"  # 펼침 없는 행은 펼침 묶음 뒤에 한 번만
        assert rows["4.5"].unit_seq == 12 and rows["4.5.3"].unit_seq == 12 and rows["3.1"].unit_seq is None and rows["5.13"].unit_seq is None
        # STAGE 행: 이름 칸은 비우고 표준 STAGE를 가리킨다
        assert rows["4"].task_name is None and rows["4"].stage_seq == stage_seq_of(s, "제작") and rows["4.5.3"].stage_seq == rows["4"].stage_seq
        # 같은 템플릿 행에서 나온 복제는 같은 expand_group_key
        weld = [t for t in rows.values() if t.task_name and t.task_name.endswith("고압 모듈 용접")]
        assert len(weld) == 4 and len({t.expand_group_key for t in weld}) == 1 and weld[0].expand_group_key
        assert rows["3.1"].expand_group_key is None and len({t.task_key for t in rows.values()}) == len(rows)
        # 계층: 6단 이내, 모듈 아래는 TASK
        assert rows["4.5"].task_type_cd == code("2004", "모듈", session=s) and rows["4.5.3"].task_flag_cd == code("2005", "주요", session=s)
        assert rows["1"].task_type_cd == code("2004", "STAGE", session=s) and rows["0"].disp_id == 1
        # 프로젝트·히스토리·스냅샷
        assert (p.tmpl_seq, p.tmpl_ver) == (_hrsg(s), 1)
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq)).all()
        assert len(h) == 1 and h[0].item_name == "템플릿 생성" and h[0].after_val.startswith("템플릿 생성: 113행") and h[0].snap_seq == out["snap_seq"]
        snap = s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == p.pjt_seq)).one()
        assert snap.trigger_cd == code("2009", "템플릿 생성", session=s) and snap.task_count == 114


def test_standard_template_dependencies_and_dates(db, make_user, monkeypatch):
    """# 02 7.7 선행 연결(둘 다 펼침이면 같은 호기끼리, 선행만 펼침 없음이면 모든 호기가 그 행을, 후속만 펼침 없음이면 그 행이 모든 호기를 선행으로).
    # 02 7.8 5 일정: 선행 없는 말단은 `시작일 + 오프셋`, 나머지는 7.4절 식(FS + 지연)."""
    pm = make_user("tpm2")
    _stub_05(monkeypatch)
    with db() as s:
        p, r = _setup(s, "TST-TP2", pm)
        _create(s, p, pm)
        rows = {t.wbs_no: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq))}
        preds = {}
        for d in s.scalars(select(WbDep).where(WbDep.pjt_seq == p.pjt_seq)):
            preds.setdefault(d.succ_task_seq, []).append((d.pred_task_seq, d.lag_days))

        def pred_nos(no):
            by_seq = {t.task_seq: t.wbs_no for t in rows.values()}
            return sorted((by_seq[a], lag) for a, lag in preds.get(rows[no].task_seq, []))

        # 둘 다 펼침: [2호기] 조립(4.5.2)의 선행 = 같은 호기 벤딩(4.5.1)·같은 호기 가공품 입고(3.6, 지연 3). 11·17은 다른 호기와 무관
        assert pred_nos("4.5.2") == [("3.6", 3), ("4.5.1", 0)]
        # 선행만 펼침 없음: 벤딩(4.5.1)의 선행 = 제작도면 발행(2.5)과 튜브 입고(3.4)
        assert [x[0] for x in pred_nos("4.5.1")] == ["2.5", "3.4"]
        # 후속만 펼침 없음: 조달 점검(GR3, 3.7)은 모든 호기의 가공품 입고(3.5~3.8)와 튜브 입고를 선행으로
        gr3 = next(t for t in rows.values() if t.task_name == "조달 점검(GR3)")
        assert len(preds[gr3.task_seq]) == 5  # 튜브 입고 1 + 가공품 입고 4
        # 제작 점검(GR4) 선행: 12개 모듈 RT 중 각 모듈 마지막 행 + 드럼 4 = 4×3 + 4
        gr4 = next(t for t in rows.values() if t.task_name == "제작 점검(GR4)")
        assert len(preds[gr4.task_seq]) == 16
        # 수압시험(2호기)의 선행: 같은 호기 RT·중압 RT·저압 RT + 같은 호기 드럼, 모두 지연 2
        assert sorted(l for _, l in preds[rows["5.4"].task_seq]) == [2, 2, 2, 2]
        # 총 선행관계: 템플릿 55개 중 둘 다 펼침이거나 펼침 없음인 것은 그대로, 나머지는 호기 수만큼
        assert s.scalar(select(func.count()).select_from(WbDep).where(WbDep.pjt_seq == p.pjt_seq)) > 55
        # 일정(2026-03-02 시작, 선행 없는 말단은 오프셋 0)
        d = lambda no: (rows[no].plan_from, rows[no].plan_to, rows[no].plan_days)
        assert d("1.1") == (D(2026, 3, 2), D(2026, 3, 4), 3)             # 착수 회의
        assert d("1.2") == (D(2026, 3, 5), D(2026, 3, 18), 14)           # 계약 사양 검토
        assert d("1.4")[:2] == (D(2026, 3, 26),) * 2                     # 착수 검토(GR1)는 마일스톤: 03-25 + 1
        assert d("2.1") == (D(2026, 3, 27), D(2026, 4, 16), 21)          # 열·유동 설계
        assert d("2.4")[:2] == (D(2026, 6, 12),) * 2                     # 발주처 도면 승인: 승인도면 05-21 + 1 + 지연 21
        assert d("2.5") == (D(2026, 6, 13), D(2026, 7, 10), 28)          # 제작도면 발행
        assert d("3.4")[:2] == (D(2026, 7, 28),) * 2                     # 튜브 입고: 발주 05-28 + 1 + 60
        assert d("3.5")[:2] == (D(2026, 9, 1),) * 2                      # [1호기] 가공품 입고: 발주 07-17 + 1 + 45
        assert d("4.1.3") == (D(2026, 8, 26), D(2026, 10, 21), 57)       # 용접: 벤딩 08-25 다음 날
        assert d("4.1.2") == (D(2026, 9, 5), D(2026, 9, 18), 14)         # 조립: 가공품 입고 09-01 + 1 + 3
        assert d("4.1.4") == (D(2026, 10, 24), D(2026, 10, 28), 5)       # RT: 용접 10-21 + 1 + 2
        assert d("4.5.3") == d("4.1.3")                                   # 호기 사이 시차는 템플릿에 없다
        assert d("5.1")[:2] == (D(2026, 10, 31), D(2026, 11, 4))         # [1호기] 수압시험
        assert d("6.1")[:2] == (D(2026, 11, 18),) * 2                    # [1호기] 출하 = 도장 11-17 + 1
        assert (r.plan_from, r.plan_to) == (D(2026, 3, 2), D(2026, 11, 26)) and r.weight_days > 0
        assert rows["1"].plan_to == D(2026, 3, 26) and rows["4"].plan_from == D(2026, 7, 11)  # 드럼 제작(07-11)이 가장 이르다
        assert r.fc_to is not None  # 예상 일정(= 계획)과 크리티컬 패스까지 계산됐다
        assert any(t.is_critical for t in rows.values())


def test_stage_selection_inherits_predecessors_with_lag_sum(db, make_user, monkeypatch):
    """# 02 7.8 1 빠진 STAGE의 행을 선행으로 가진 행은 그 행의 선행을 물려받는다(02-08 규칙 4). 지연은 건너뛴 지연의 합."""
    pm = make_user("tpm3")
    _stub_05(monkeypatch)
    with db() as s:
        p, r = _setup(s, "TST-TP3", pm)
        out = _create(s, p, pm, stages=["착수", "조달"], units=(11, 12))
        rows = by_name(s, p.pjt_seq)
        assert (rows["튜브·핀튜브 발주"].plan_from, rows["드럼·헤더 소재 발주"].plan_from) == (D(2026, 3, 27),) * 2  # 승인도면 ← … ← GR1(03-26) 상속
        # 가공품 발주(선행 제작도면 발행 ← 발주처 승인(+0) ← 승인도면(+21) ← … ← GR1): GR1 + 1 + 21
        assert rows["가공품(헤더 노즐) 발주"].plan_from == D(2026, 4, 17)
        assert rows["튜브·핀튜브 입고"].plan_from == D(2026, 6, 2)  # 발주 04-02 + 1 + 60
        stage_names = {s.get(WbStage, t.stage_seq).stage_name for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq == r.task_seq))}
        assert stage_names == {"착수", "조달"} and out["unit_count"] == 2


def _small_template(s, pm_dept=None):
    """호기 펼침·승인자·오프셋·담당 부서를 시험하는 작은 템플릿 하나."""
    ty = s.scalar(select(WbTemplate.type_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)"))
    t = WbTemplate(tmpl_name="시험 템플릿", ver=1, type_seq=ty, status_cd=code("2011", "사용", session=s), task_count=0, expand_count=0)
    s.add(t)
    s.flush()
    seqs = {}

    def add(key, name, typ, parent=None, sort=1, **kw):
        r = WbTemplateTask(tmpl_seq=t.tmpl_seq, parent_tt_seq=seqs.get(parent), sort_no=sort, task_name=name, task_type_cd=code("2004", typ, session=s),
                           task_flag_cd=code("2005", kw.pop("flag"), session=s) if kw.get("flag") else None, **{k: v for k, v in kw.items() if k != "flag"})
        s.add(r)
        s.flush()
        seqs[key] = r.tt_seq
        return r

    add("S", "착수", "STAGE", stage_seq=stage_seq_of(s, "착수"))
    add("x", "공통 준비", "TASK", "S", 1, plan_days=3, offset_days=5, dept_seq=pm_dept, approver_rule="부서장", proc_cd=code("2006", "설계", session=s))
    add("e1", "펼침 1", "TASK", "S", 2, plan_days=2, unit_expand_yn=True, approver_rule="PM")
    add("e2", "펼침 2", "TASK", "S", 3, plan_days=2, unit_expand_yn=True, approver_rule="PL")
    add("y", "공통 마무리", "TASK", "S", 4, plan_days=0, is_milestone=True)
    add("g", "게이트", "TASK", "S", 5, plan_days=0, is_milestone=True, flag="Key", approver_rule="부서장", dept_seq=pm_dept)
    fs = code("2007", "FS", session=s)
    for a, b, lag in (("x", "e1", 0), ("e1", "e2", 1), ("e2", "y", 0), ("y", "g", 0)):
        s.add(WbTemplateDep(tmpl_seq=t.tmpl_seq, pred_tt_seq=seqs[a], succ_tt_seq=seqs[b], dep_type_cd=fs, lag_days=lag))
    s.flush()
    return t


def test_expansion_grouping_links_approvers_and_assignees(db, make_user, make_dept, monkeypatch):
    """# 02 7.7 이웃한 펼침 행은 호기 순서로 묶는다(e1[1], e2[1], e1[2], e2[2]). 둘 다 펼침이면 같은 호기끼리, 한쪽만이면 모든 호기와 잇는다. 오프셋. 이름 형식.
    # 02 7.8 3 승인자: PM·PL은 비움, 부서장은 그 부서장이 팀 멤버일 때 그 사람, 게이트(Key)는 늘 비움. 4 부서별 기본 담당자(단위 100, 대표)."""
    pm, boss, worker = make_user("tpm4"), make_user("tboss4"), make_user("tworker4")
    dept = make_dept("TSTPD", "생산팀")
    _stub_05(monkeypatch)
    with db() as s:
        from pms.modules.sy.models import SyCode, SyUser

        duty = s.scalars(select(SyCode).where(SyCode.major_cd == "1004", SyCode.code_name == "부서장")).first()
        if duty is None:
            duty = SyCode(code_cd="1004901", major_cd="1004", code_name="부서장", sort_no=90, use_yn=True)
            s.add(duty)
            s.flush()
        from plant_common import codes

        codes.invalidate()
        s.get(SyUser, boss).dept_seq, s.get(SyUser, boss).duty_cd = dept, duty.code_cd
        s.get(SyUser, worker).dept_seq = dept
        p, r = _setup(s, "TST-TP4", pm)
        team(s, p.pjt_seq, boss, "팀원")
        team(s, p.pjt_seq, worker, "팀원")
        tm = _small_template(s, dept)
        out = create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=tm.tmpl_seq, stage_seqs=[stage_seq_of(s, "착수")], start_date=D(2026, 3, 2),
                                       unit_seqs=[12, 11], user_seq=pm, session_id="W1", dept_assignees={dept: worker})
        assert out["row_count"] == 8  # 착수 STAGE + 공통 2 + 펼침 2×2 + 게이트 ... = 1 + x + 4 + y + g
        order = [t.task_name for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_not(None)).order_by(WbTask.disp_id))]
        assert order == [None, "공통 준비", "[1호기] 펼침 1", "[1호기] 펼침 2", "[2호기] 펼침 1", "[2호기] 펼침 2", "공통 마무리", "게이트"]  # 호기는 unit_order 순
        t = {x.task_name: x for x in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)) if x.task_name}
        e11, e21, e12, e22 = (t["[1호기] 펼침 1"], t["[1호기] 펼침 2"], t["[2호기] 펼침 1"], t["[2호기] 펼침 2"])
        deps = {(d.pred_task_seq, d.succ_task_seq): d.lag_days for d in s.scalars(select(WbDep).where(WbDep.pjt_seq == p.pjt_seq))}
        assert (e11.task_seq, e21.task_seq) in deps and (e12.task_seq, e22.task_seq) in deps and (e11.task_seq, e22.task_seq) not in deps
        assert deps[(e11.task_seq, e21.task_seq)] == 1
        assert (t["공통 준비"].task_seq, e11.task_seq) in deps and (t["공통 준비"].task_seq, e12.task_seq) in deps       # 선행만 펼침 없음
        assert (e21.task_seq, t["공통 마무리"].task_seq) in deps and (e22.task_seq, t["공통 마무리"].task_seq) in deps  # 후속만 펼침 없음
        # 일정: 오프셋 5 → 03-07, 3일 → 03-09. 펼침 1(2일) 03-10~03-11, 펼침 2 = 03-11 + 1 + 1 = 03-13 ~ 03-14, 마무리 03-15, 게이트 03-16
        assert (t["공통 준비"].plan_from, t["공통 준비"].plan_to) == (D(2026, 3, 7), D(2026, 3, 9))
        assert (e11.plan_from, e11.plan_to, e21.plan_from, e21.plan_to) == (D(2026, 3, 10), D(2026, 3, 11), D(2026, 3, 13), D(2026, 3, 14))
        assert e11.plan_from == e12.plan_from  # 호기마다 같은 오프셋
        assert (t["공통 마무리"].plan_from, t["게이트"].plan_from) == (D(2026, 3, 15), D(2026, 3, 16))
        # 승인자: 부서장 규칙 → 그 부서 부서장이 팀 멤버이므로 boss, PM·PL → 비움, 게이트는 늘 비움
        assert (t["공통 준비"].approver_user_seq, e11.approver_user_seq, e21.approver_user_seq, t["게이트"].approver_user_seq) == (boss, None, None, None)
        # 부서별 기본 담당자
        a = s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t["공통 준비"].task_seq)).all()
        assert [(x.user_seq, x.unit_pct, x.is_main) for x in a] == [(worker, 100, True)]
        assert s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t["게이트"].task_seq)).all() == []  # 마일스톤은 담당자가 없다
        assert t["공통 준비"].proc_cd == code("2006", "설계", session=s) and t["공통 준비"].tt_seq is not None


def test_create_validation_and_permissions(db, make_user, monkeypatch):
    """# 02 02-08 규칙 1 WBS가 PROJECT 행뿐일 때만. 다시 만들기는 기준선·실적이 없을 때만. # 02 8.2 PM만. # 02 7.13 잠금. # 02 7.8 7 호기 없는 모듈은 거부."""
    pm, other = make_user("tpm5"), make_user("tother5")
    _stub_05(monkeypatch)
    with db() as s:
        p, r = _setup(s, "TST-TP5", pm)
        with pytest.raises(Forbidden):
            _create(s, p, other)
        with pytest.raises(Invalid) as e:
            _create(s, p, pm, units=())
        assert "호기" in str(e.value)
        with pytest.raises(Invalid):
            _create(s, p, pm, units=(99,))
        with pytest.raises(Invalid):
            create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=_hrsg(s), stage_seqs=[], start_date=D(2026, 3, 2), unit_seqs=[11], user_seq=pm)
        with pytest.raises(Invalid):  # 템플릿에 없는 STAGE
            _create(s, p, pm, stages=["설치·시운전 지원"])
        tm = s.get(WbTemplate, _hrsg(s))
        tm.status_cd = code("2011", "사용중지", session=s)
        with pytest.raises(Invalid):
            _create(s, p, pm)
        tm.status_cd = code("2011", "사용", session=s)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=other, session_id="X")
        with pytest.raises(Conflict) as e:
            _create(s, p, pm)
        assert e.value.code == "locked"
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=other)
        _create(s, p, pm)
        assert s.get(PjProject, p.pjt_seq).tmpl_seq == _hrsg(s)
        with pytest.raises(Conflict) as e:  # 이미 WBS가 있다
            _create(s, p, pm)
        assert e.value.code == "wbs_exists"


def test_rebuild_snapshots_deletes_old_and_blocks_with_baseline_or_actual(db, make_user, monkeypatch):
    """# 02 02-08 규칙 1 이미 WBS가 있어도 기준선·실적이 하나도 없으면 [다시 만들기]. 지우기 전 스냅샷 `다시 만들기 전`. 기준선·실적이 있으면 막는다."""
    pm = make_user("tpm6")
    _stub_05(monkeypatch)
    with db() as s:
        p, r = _setup(s, "TST-TP6", pm)
        _create(s, p, pm, stages=["착수"], units=(11,))
        first_keys = {t.task_key for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq))}
        out = _create(s, p, pm, stages=["착수", "설계"], units=(11,), rebuild=True)
        after = {t.task_key for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq))}
        assert out["row_count"] == 12 and r.task_key in after and not ((first_keys - {r.task_key}) & after)  # 옛 행은 모두 새 키
        trig = [code("2009", "다시 만들기 전", session=s), code("2009", "템플릿 생성", session=s)]
        snaps = s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == p.pjt_seq).order_by(WbSnapshot.snap_seq)).all()
        assert [x.trigger_cd for x in snaps] == [code("2009", "템플릿 생성", session=s)] + trig
        assert snaps[1].task_count == 6  # 다시 만들기 전 = 착수 STAGE 1 + 작업 4 + PROJECT
        # 실적이 있으면
        t = by_name(s, p.pjt_seq)["착수 회의(Kick-off)"]
        t.act_from, t.done_rate = D(2026, 3, 3), 10
        with pytest.raises(Conflict) as e:
            _create(s, p, pm, stages=["착수"], units=(11,), rebuild=True)
        assert e.value.code == "rebuild_blocked"
        t.act_from, t.done_rate = None, 0
        s.add(WbBaseline(pjt_seq=p.pjt_seq, bl_no="BL00", bl_kind_cd=code("2008", "초기계획", session=s), bl_name="초기계획", saved_by=pm,
                         saved_at=datetime(2026, 3, 16), task_count=0))
        s.flush()
        with pytest.raises(Conflict) as e:
            _create(s, p, pm, stages=["착수"], units=(11,), rebuild=True)
        assert e.value.code == "rebuild_blocked"


def test_module_without_unit_is_rejected_and_rolls_back(db, make_user, monkeypatch):
    """# 02 7.8 7 모듈 행마다 05 `register_module`. 05가 거부하면(호기 없음) 전체를 되돌린다(예외를 던진다)."""
    pm = make_user("tpm7")
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: list(UNITS),
          register_module=lambda s, **kw: {"ok": False, "reason": "unit_required", "message": "모듈 작업에는 호기를 지정해야 합니다"})
    with db() as s:
        p, r = _setup(s, "TST-TP7", pm)
        with pytest.raises(Invalid) as e:
            _create(s, p, pm, stages=["제작"], units=(11,))
        assert "호기" in str(e.value)
        s.rollback()


def test_preview_shows_rows_ship_dates_and_lateness(db, make_user, monkeypatch):
    """# 02 02-08 미리보기: 만들어질 행 수, 호기별 출하 마일스톤 예상일과 납품예정일 비교(늦으면 n일 늦음). 아무것도 쓰지 않는다."""
    pm = make_user("tpm8")
    _stub_05(monkeypatch, [{"unit_seq": 11, "unit_order": 1, "due_date": D(2026, 11, 10)}, {"unit_seq": 12, "unit_order": 2, "due_date": D(2026, 12, 15)}])
    with db() as s:
        p, r = _setup(s, "TST-TP8", pm)
        pv = preview_template(s, pjt_seq=p.pjt_seq, tmpl_seq=_hrsg(s), stage_seqs=[stage_seq_of(s, n) for n in STAGES_1_6], start_date=D(2026, 3, 2),
                              unit_seqs=[11, 12])
        assert pv["row_count"] == 25 + 22 * 2
        assert pv["unit_count"] == 2 and pv["plan_from"] == D(2026, 3, 2) and pv["plan_to"] == D(2026, 11, 26)
        assert [(x["unit_seq"], x["plan_to"], x["late_days"]) for x in pv["ship"]] == [(11, D(2026, 11, 18), 8), (12, D(2026, 11, 18), 0)]
        assert s.scalar(select(func.count()).select_from(WbTask).where(WbTask.pjt_seq == p.pjt_seq)) == 1  # PROJECT 행뿐
