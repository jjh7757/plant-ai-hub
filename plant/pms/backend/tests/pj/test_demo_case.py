"""02 7.16 시연 사례에서 보이는 모습(견본 데이터) 재현.

표준 템플릿 seed로 호기 4개짜리 WBS를 만들고(7.7·7.8), 2026-02-16 PM 조정(7.16 ①)을 저장 편집으로 넣은 뒤 초기계획 BL00을 저장한다.
2026-12-13(②): 실적·Over-run 21일·납품예정일을 넣어 예상·여유·크리티컬을 대조한다. 2026-12-14(③): Catch-Up 변경안을 열어 저장하고 BL01을 저장,
변경비교와 예상 일정을 대조한다. 2026-12-18(④): 호기별 출하 계획·예상·납기 여유.

견본이 적지 않은 값은 이 시험이 정한 가정이다(설계서 7.16절에 "시나리오에 없는 세부는 어긋나지 않게 정했다"):
- 2호기 중압·저압 모듈과 드럼은 고압 모듈 표에 영향이 없는 상태(템플릿 일정 그대로, 가공품 입고 11-30의 FS로 밀린 조립·RT)다.
- 3·4호기 후반 공정(수압·최종검사·도장·출하)과 GR4, 2호기 현장 인도 확인은 PM이 직접 잡은 날짜다(후속 연쇄가 2호기 변경을 가리도록).
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj import baseline, edit, lock, snapshot, wbs
from pms.modules.pj import services as pj
from pms.modules.pj.models import WbTask, WbTemplate
from pms.modules.pj.template import create_wbs_from_template

from .pjkit import edit_project, patch, stage_seq_of, tree_rows

D = date
DUE = {11: D(2026, 11, 15), 12: D(2027, 2, 28), 13: D(2027, 5, 31), 14: D(2027, 8, 31)}
UNITS = [{"unit_seq": 11 + i, "unit_order": i + 1, "erp_unit_no": f"U-0{i + 1}", "due_date": DUE[11 + i]} for i in range(4)]
OVERRUN = {"on": True}

# 시연 시나리오를 한 달 앞당기며 PM 조정 날짜는 "달만 바꾸기"가 아니라 납품예정일(ERP, 말일)에서 거꾸로 센 달력 간격을 지키도록 옮겼다:
# 2호기 고압 모듈 줄은 31일(03-31 → 02-28), 3·4호기 후반 공정은 30일(06-30 → 05-31, 09-30 → 08-31). 그래야 기간(용접 57일·수압 5일 등)과
# 납기 여유(+16 → −5 → +9, 3·4호기 +12·+7)가 원래 이야기대로 나온다.
BL00_EDITS = {
    "[2호기] 가공품 입고": (D(2026, 11, 30), D(2026, 11, 30)),
    "[2호기] 고압 튜브 벤딩·핀 가공": (D(2026, 10, 23), D(2026, 11, 19)),
    "[2호기] 고압 모듈 조립 (헤더 취부)": (D(2026, 12, 4), D(2026, 12, 17)),
    "[2호기] 고압 모듈 용접": (D(2026, 11, 20), D(2027, 1, 15)),
    "[2호기] 고압 모듈 비파괴검사(RT)": (D(2027, 1, 18), D(2027, 1, 22)),
    "[2호기] 수압시험": (D(2027, 1, 25), D(2027, 1, 29)),
    "[2호기] 최종검사(발주처 입회)": (D(2027, 1, 30), D(2027, 2, 1)),
    "[2호기] 도장·포장": (D(2027, 2, 2), D(2027, 2, 11)),
    "[2호기] 출하": (D(2027, 2, 12), D(2027, 2, 12)),
    "[2호기] 현장 인도 확인": (D(2027, 2, 22), D(2027, 2, 28)),
    "[1호기] 출하": (D(2026, 11, 15), D(2026, 11, 15)),
    "[3호기] 수압시험": (D(2027, 5, 1), D(2027, 5, 5)), "[3호기] 최종검사(발주처 입회)": (D(2027, 5, 6), D(2027, 5, 8)),
    "[3호기] 도장·포장": (D(2027, 5, 9), D(2027, 5, 18)), "[3호기] 출하": (D(2027, 5, 19), D(2027, 5, 19)),
    "[4호기] 수압시험": (D(2027, 7, 31), D(2027, 8, 4)), "[4호기] 최종검사(발주처 입회)": (D(2027, 8, 5), D(2027, 8, 7)),
    "[4호기] 도장·포장": (D(2027, 8, 8), D(2027, 8, 17)), "[4호기] 출하": (D(2027, 8, 24), D(2027, 8, 24)),
    "제작 점검(GR4)": (D(2027, 7, 27), D(2027, 7, 27)),
}


def _rows_with(s, p, edits):
    by = {t.task_key: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq))}
    name = {(t.task_name or ""): k for k, t in by.items()}
    rows = tree_rows(s, p)
    idx = {r["task_key"]: r for r in rows}
    for n, (a, b) in edits.items():
        r = idx[name[n]]
        r["plan_from"], r["plan_to"] = a, b
    return rows


def _w(s, p):
    out = {}
    for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)):
        out[t.wbs_no] = t
    return out


@pytest.fixture()
def case(db, make_user, make_dept, monkeypatch):
    pm, pmo = make_user("dcpm", name="김도윤"), make_user("dcpmo", name="정민아")
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: list(UNITS), register_module=lambda s, **kw: {"ok": True})
    ov = {}
    patch(monkeypatch, "wk", wk_open_overruns=lambda s, pjt_seq, effective_only=True: (
        [{"task_key": ov["key"], "overrun_days": 21, "expect_finish": D(2027, 2, 5)}] if OVERRUN["on"] and "key" in ov else []))
    OVERRUN["on"] = True
    return pm, pmo, ov


def test_section_7_16_numbers(db, case, monkeypatch):
    pm, pmo, ov = case
    with db() as s:
        p, r = edit_project(s, "TST-DEMO", pm)
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        p.pmo_user_seq = pmo
        # ① 2026-02-16: 템플릿 "HRSG 제작(납품기준)" v1, 시작일 03-02, STAGE 1~6, 호기 4
        with clock.freeze(datetime(2026, 2, 16, 9, 0)):
            tmpl = s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == "HRSG 제작(납품기준)"))
            out = create_wbs_from_template(s, pjt_seq=p.pjt_seq, tmpl_seq=tmpl, stage_seqs=[stage_seq_of(s, n) for n in ["착수", "설계", "조달", "제작", "검사·시험", "출하·납품"]],
                                           start_date=D(2026, 2, 2), unit_seqs=[11, 12, 13, 14], user_seq=pm, session_id="W")
            assert out["row_count"] == 113 and out["module_count"] == 12   # 7.16 ①: 113행 생성, 모듈 12개 등록
            edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=_rows_with(s, p, BL00_EDITS), deps=None, user_seq=pm, session_id="W")
            b0 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
            assert b0["bl_no"] == "BL00" and b0["task_count"] == 113
        w = _w(s, p)
        assert w["4.5"].task_name == "[2호기] 고압 모듈" and w["6.3"].task_name == "[2호기] 출하"
        # 2026-12-13 현재 이미 끝난 일(견본의 GR1·GR2 통과, 1호기 출하 등): 계획완료가 2026-11-20 이전인 말단은 계획대로 끝났다고 둔다
        keep_open = {"조달 점검(GR3)", "[2호기] 고압 튜브 벤딩·핀 가공"}
        for t in w.values():
            if t.is_leaf and t.task_type_cd == code("2004", "TASK", session=s) and t.plan_to <= D(2026, 11, 20) and t.task_name not in keep_open:
                t.act_from, t.act_to, t.done_rate = t.plan_from, t.plan_to, 100
        wbs.recalc_summary(s, pjt_seq=p.pjt_seq)
        weld = w["4.5.3"]
        ov["key"] = weld.task_key

        # ② 2026-12-13
        with clock.freeze(datetime(2026, 12, 13, 9, 0)):
            for no, a, b, rate in (("4.5.1", D(2026, 10, 23), D(2026, 11, 19), 100), ("4.5.3", D(2026, 11, 20), None, 40)):
                pj.update_task_actual(s, task_key=w[no].task_key, act_from=a, act_to=b, done_rate=rate, status_cd=None, prog_status_cd=None,
                                      source="승인", src_key=int(no.replace(".", "")), by_user_seq=pm)
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
        w = _w(s, p)
        g = lambda no: (w[no].plan_from, w[no].plan_to, w[no].fc_from, w[no].fc_to, w[no].total_float, bool(w[no].is_critical))
        # 3.6 [2호기] 가공품 입고 ◆: 계획 11-30, 예상 12-13, 여유 34
        assert g("3.6") == (D(2026, 11, 30), D(2026, 11, 30), D(2026, 12, 13), D(2026, 12, 13), 34, False)
        assert w["4.5.1"].total_float is None and not w["4.5.1"].is_critical and (w["4.5.1"].fc_from, w["4.5.1"].fc_to) == (D(2026, 10, 23), D(2026, 11, 19))
        assert g("4.5.2") == (D(2026, 12, 4), D(2026, 12, 17), D(2026, 12, 17), D(2026, 12, 30), 34, False)
        assert g("4.5.3") == (D(2026, 11, 20), D(2027, 1, 15), D(2026, 11, 20), D(2027, 2, 5), -5, True)       # 예상완료 = Over-run 예상완료(01-15 + 21일)
        assert g("4.5.4") == (D(2027, 1, 18), D(2027, 1, 22), D(2027, 2, 8), D(2027, 2, 12), -5, True)
        assert g("5.4") == (D(2027, 1, 25), D(2027, 1, 29), D(2027, 2, 15), D(2027, 2, 19), -5, True)
        assert g("5.5")[2:] == (D(2027, 2, 20), D(2027, 2, 22), -5, True) and g("5.6")[2:] == (D(2027, 2, 23), D(2027, 3, 4), -5, True)
        assert g("6.3")[2:] == (D(2027, 3, 5), D(2027, 3, 5), -5, True)
        m = w["4.5"]   # 모듈: 계획 10-23~01-22(92일), 완료율 48.8, 예상 10-23~02-12
        assert (m.plan_from, m.plan_to, m.plan_days, m.done_rate, m.weight_days) == (D(2026, 10, 23), D(2027, 1, 22), 92, Decimal("48.8"), 104)
        assert (m.fc_from, m.fc_to, m.total_float) == (D(2026, 10, 23), D(2027, 2, 12), None)
        assert w["4.5.3"].done_rate == 40 and w["3.6"].done_rate == 0
        u2 = {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)}[12]
        assert (u2["plan_to"], u2["fc_to"], u2["due_date"], u2["due_float"]) == (D(2027, 2, 12), D(2027, 3, 5), D(2027, 2, 28), -5)   # 납기 여유 +16 → −5
        # Over-run을 빼면 +16(= 02-28 − 02-12)
        OVERRUN["on"] = False
        with clock.freeze(datetime(2026, 12, 13, 9, 0)):
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
        assert {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)}[12]["due_float"] == 16 and not w["6.3"].is_critical
        OVERRUN["on"] = True

        # ③ 2026-12-14: Catch-Up 변경안을 열어 저장하고 변경계획 BL01을 저장한다
        applied = []

        def catchup_applied(s_, catchup_seq, bl_no):
            applied.append((catchup_seq, bl_no))
            OVERRUN["on"] = False  # 03: 대상 Over-run을 `계획반영`으로 바꾼다 → 유효 Over-run에서 빠진다
            return {"ok": True, "reason": None, "target_cnt": 2, "overrun_applied_cnt": 1}

        patch(monkeypatch, "wk", wk_catchup_applied=catchup_applied)
        import pms.modules.sy.access as acc

        monkeypatch.setattr(acc, "can", lambda s_, u, pjt, a: True)
        with clock.freeze(datetime(2026, 12, 14, 17, 40)):
            op = pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=1, requester_user_seq=pm, rows=[
                {"task_key": w["4.5.3"].task_key, "plan_from": D(2026, 11, 20), "plan_to": D(2027, 1, 25)},
                {"task_key": w["4.5.4"].task_key, "plan_from": D(2027, 1, 28), "plan_to": D(2027, 1, 29)}])
            assert op["ok"] and p.pending_catchup_seq == 1
            rows = tree_rows(s, p)
            idx = {x["task_key"]: x for x in rows}
            for d in op["draft_rows"]:
                idx[d["task_key"]].update(plan_from=d["plan_from"], plan_to=d["plan_to"])
            sv = edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=None, user_seq=pm, session_id=lock.lock_status(s, pjt_seq=p.pjt_seq)["session_id"])
            # 자동일정 `사용`: 수압시험 ~ 출하가 뒤로 밀린다
            w = _w(s, p)
            assert (w["5.4"].plan_from, w["5.4"].plan_to) == (D(2027, 2, 1), D(2027, 2, 5)) and (w["6.3"].plan_from) == D(2027, 2, 19)
            assert len(sv["schedule"]["moved"]) >= 4
            lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
            b1 = baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="변경", reason_cd=None, reason_text=None, user_seq=pm)
        assert b1["bl_no"] == "BL01" and applied == [(1, "BL01")] and p.pending_catchup_seq is None
        # 02-11 변경비교: 비교일 BL00 스냅샷, 기준일 BL01 스냅샷, 계획 열이 바뀐 행
        cmp = snapshot.compare_snapshots(s, pjt_seq=p.pjt_seq, base_snap_seq=b1["snap_seq"], compare_snap_seq=b0["snap_seq"])
        plan_cols = {"plan_days", "plan_from", "plan_to"}
        ch = {x["task_name"]: x for x in cmp["rows"] if plan_cols & set(x["changed_fields"]) and x["change"] == "변경됨"}
        assert {x["wbs_no"] for x in ch.values()} == {"4.5", "4.5.3", "4.5.4", "5.4", "5.5", "5.6", "6.3"}   # 변경 7(말단 6, 모듈 1)
        expect = {"4.5": ((99, 92), (D(2026, 10, 23), D(2026, 10, 23)), (D(2027, 1, 29), D(2027, 1, 22))),
                  "4.5.3": ((67, 57), (D(2026, 11, 20), D(2026, 11, 20)), (D(2027, 1, 25), D(2027, 1, 15))),
                  "4.5.4": ((2, 5), (D(2027, 1, 28), D(2027, 1, 18)), (D(2027, 1, 29), D(2027, 1, 22))),
                  "5.4": ((5, 5), (D(2027, 2, 1), D(2027, 1, 25)), (D(2027, 2, 5), D(2027, 1, 29))),
                  "5.5": ((3, 3), (D(2027, 2, 6), D(2027, 1, 30)), (D(2027, 2, 8), D(2027, 2, 1))),
                  "5.6": ((10, 10), (D(2027, 2, 9), D(2027, 2, 2)), (D(2027, 2, 18), D(2027, 2, 11))),
                  "6.3": ((0, 0), (D(2027, 2, 19), D(2027, 2, 12)), (D(2027, 2, 19), D(2027, 2, 12)))}
        for x in ch.values():
            days, frm, to = expect[x["wbs_no"]]
            assert ((x["base"]["plan_days"], x["compare"]["plan_days"]), (x["base"]["plan_from"], x["compare"]["plan_from"]),
                    (x["base"]["plan_to"], x["compare"]["plan_to"])) == (days, frm, to), x["wbs_no"]
        assert w["4.5.1"].task_key in {x["task_key"] for x in cmp["rows"]}     # 4.5.1·4.5.3은 실적·완료율 때문에도 `바뀐 행만`에 나온다
        assert cmp["summary"]["added"] == 0 and cmp["summary"]["deleted"] == 0
        assert [(x["unit_seq"], x["delta_days"]) for x in cmp["summary"]["ship"]] == [(12, 7)]   # 2호기 출하 계획 +7일
        assert cmp["base"]["label"].endswith("변경계획 저장(BL01) · 김도윤") and cmp["compare"]["bl_no"] == "BL00"
        # BL01 저장 뒤 예상 일정: Over-run은 유효에서 빠졌으므로 용접 예상완료 = 계획완료 01-25, 출하 예상 02-19, 납기 여유 +9
        w = _w(s, p)
        assert w["4.5.3"].fc_to == D(2027, 1, 25) and w["6.3"].fc_to == D(2027, 2, 19) and w["6.3"].total_float == 9 and not w["6.3"].is_critical
        assert {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)}[12]["due_float"] == 9
        # Over-run을 빼지 않으면 용접 예상완료가 02-05로 돌아간다. 설계서 7.16 ③은 여유가 "다시 −5"라고 적었지만 BL01에서 RT가 5일 → 2일로 줄었으므로
        # 계산은 RT 02-08~02-09 → 수압 02-12 → … → 출하 03-02, 납기 여유 −2다(견본이 계산 규칙과 어긋난다. 계산을 따른다).
        OVERRUN["on"] = True
        with clock.freeze(datetime(2026, 12, 14, 18, 0)):
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
        assert w["4.5.3"].fc_to == D(2027, 2, 5) and {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)}[12]["due_float"] == -2
        OVERRUN["on"] = False
        with clock.freeze(datetime(2026, 12, 14, 18, 0)):
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
        # 2호기 현장 인도 확인은 BL01에서도 그대로(7.16 변경 7행에 없다)
        assert (w["6.4"].plan_from, w["6.4"].plan_to) == (D(2027, 2, 22), D(2027, 2, 28))

        # ④ 2026-12-18 호기별 출하: 계획(BL01)·예상·납품예정일·납기 여유
        with clock.freeze(datetime(2026, 12, 18, 9, 0)):
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
            rows = {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)}
        assert [(rows[u]["plan_to"], rows[u]["fc_to"], rows[u]["due_date"], rows[u]["due_float"], rows[u]["is_done"]) for u in (11, 12, 13, 14)] == [
            (D(2026, 11, 15), D(2026, 11, 15), D(2026, 11, 15), 0, True), (D(2027, 2, 19), D(2027, 2, 19), D(2027, 2, 28), 9, False),
            (D(2027, 5, 19), D(2027, 5, 19), D(2027, 5, 31), 12, False), (D(2027, 8, 24), D(2027, 8, 24), D(2027, 8, 31), 7, False)]
        # 프로젝트 끝(PROJECT 행)은 4호기 현장 인도·납품 확인 뒤
        assert r.plan_from == D(2026, 2, 2) and r.fc_to is not None
