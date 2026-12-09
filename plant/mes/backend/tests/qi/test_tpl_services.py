"""05 7.1 ITP 템플릿(만들기·개정·유효·폐지)과 5.9 활동 행 규칙(`tpl_services`)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.qi import tpl_services as ts
from mes.modules.qi.models import QiItpTpl

from .helpers import act, item_seq, make_tpl, make_valid_tpl

pytestmark = pytest.mark.usefixtures("d0118")


def _fields(e: Invalid) -> set[tuple]:
    return {(x.block, x.row, x.field) for x in e.errors}


def _st(s, t) -> str:
    return code_name(t.rev_status, session=s)


# ---------------------------------------------------------------- 만들기 (5.9, 7.1)


def test_create_new_template_rev0_in_progress(db):  # 7.1 만드는 때: Rev 0, 작성
    with db() as s:
        t = make_tpl(s, "TG-T1", "DRUM")
        assert (t.rev_no, _st(s, t), t.routing_cds) == (0, "작성", "DRUM")
        assert [a.act_name for a in ts.acts_of(t.tpl_seq, s)] == ["용접부 육안"]
        t2 = ts.tpl_save(None, {"tpl_name": "  이름 ", "routing_cds": " HEADER , CWELD ,"}, [], tpl_cd="TG-T2", session=s)
        assert t2.tpl_name == "이름" and t2.routing_cds == "HEADER,CWELD"  # 여럿은 쉼표로, 공백은 정리


def test_code_unique_and_required(db):  # 6.2 고유 (tpl_cd, rev_no): 같은 코드는 새 템플릿으로 못 만든다
    with db() as s:
        make_tpl(s, "TG-T3")
        with pytest.raises(Conflict, match="TG-T3"):
            make_tpl(s, "TG-T3")
        with pytest.raises(Invalid):
            ts.tpl_save(None, {"tpl_name": "x", "routing_cds": "CWELD"}, [], tpl_cd=" ", session=s)
        with pytest.raises(Invalid):
            ts.tpl_save(None, {"tpl_name": "x", "routing_cds": "CWELD"}, [], tpl_cd="X" * 21, session=s)
        with pytest.raises(Conflict):  # 시연 견본의 코드와도 겹치지 않는다
            make_tpl(s, "ITPT-CWELD")


def test_head_validation(db):  # 5.9 머리: 템플릿명★·공정흐름유형★(01 md_routing, 여럿 가능)
    with db() as s:
        for head, field in (({"tpl_name": " ", "routing_cds": "CWELD"}, "tpl_name"), ({"tpl_name": "x", "routing_cds": ""}, "routing_cds"),
                            ({"tpl_name": "x", "routing_cds": "CWELD,NOPE"}, "routing_cds"),
                            ({"tpl_name": "x", "routing_cds": "CWELD", "change_note": "가" * 501}, "change_note")):
            with pytest.raises(Invalid) as e:
                ts.tpl_save(None, head, [], tpl_cd="TG-T4", session=s)
            assert ("head", None, field) in _fields(e.value), head


def test_act_h_point_needs_block_target(db):  # 5.9 규칙 ④: H 포인트가 있는 활동은 막는대상이 `없음`이면 저장을 막는다
    with db() as s:
        for col in ("self_", "ai", "owner"):
            with pytest.raises(Invalid) as e:
                make_tpl(s, "TG-T5", acts=[act(s, 10, "육안", "공정검사", item="VT", block="없음", **{col: "H"})])
            assert ("acts", 0, "block_target") in _fields(e.value), col
        ok = make_tpl(s, "TG-T5", acts=[act(s, 10, "육안", "공정검사", item="VT", block="없음", self_="W", ai="R", owner="SW"),
                                          act(s, 20, "육안2", "공정검사", item="VT", block="다음 공정 시작", self_="H")])
        assert len(ts.acts_of(ok.tpl_seq, s)) == 2  # H가 아니거나 막는대상이 있으면 통과


def test_act_row_validations(db):  # 5.9 시트 열 규칙: 순서·이름·종류·포인트·공정(공정흐름에 있어야 함)·검사항목·수압 칸
    with db() as s:
        bad = [act(s, 0, " ", "공정검사", item="VT"),  # 0: 순서·이름
               {**act(s, 20, "a", "공정검사", item="VT"), "act_kind": "9999999", "block_target": None},  # 1: 종류·막는대상
               {**act(s, 30, "b", "공정검사", item="VT"), "pt_self": code("5501", "작성", session=s)},  # 2: 포인트가 아닌 코드
               act(s, 40, "c", "공정검사", item="VT", proc="P90"),  # 3: CWELD 흐름(P50→P70)에 없는 공정
               act(s, 50, "d", "공정검사", item="VT", proc="PXX"),  # 4: 없는 공정
               act(s, 60, "e", "공정검사"),  # 5: 검사항목 필요
               act(s, 70, "f", "공정검사", item="VT", hydro_factor=1.5, hold_min=30),  # 6: 수압 칸은 수압시험만
               act(s, 80, "g", "수압시험", item="HYDRO", proc="P70", hydro_factor=0, hold_min=0)]  # 7: 계수·유지 값
        with pytest.raises(Invalid) as e:
            make_tpl(s, "TG-T6", acts=bad)
        got = _fields(e.value)
        assert {("acts", 0, "sort_no"), ("acts", 0, "act_name"), ("acts", 1, "act_kind"), ("acts", 1, "block_target"), ("acts", 2, "pt_self"),
                ("acts", 3, "proc_cd"), ("acts", 4, "proc_cd"), ("acts", 5, "insp_item_seq"), ("acts", 6, "hydro_factor"),
                ("acts", 6, "hold_min"), ("acts", 7, "hydro_factor"), ("acts", 7, "hold_min")} <= got


def test_act_item_optional_kinds_and_hydro_fields(db):  # 5.9 "서류검토는 비울 수 있음", 6.2 수압 계수·최소 유지는 수압시험 활동만
    with db() as s:
        t = make_tpl(s, "TG-T7", acts=[
            act(s, 10, "서류", "서류검토", proc=None, self_="R"), act(s, 20, "열처리", "열처리확인", proc=None),
            act(s, 30, "보수", "보수(발생 시)", ai="H", block="이 공정 시작"),
            act(s, 40, "수압", "수압시험", proc="P70", item="HYDRO", block="다음 공정 시작", self_="H", hydro_factor=1.5, hold_min=30)])
        rows = ts.acts_of(t.tpl_seq, s)
        assert [r.proc_cd for r in rows] == [None, None, "P50", "P70"] and str(rows[3].hydro_factor) == "1.500" and rows[3].hold_min == 30
        assert rows[0].insp_item_seq is None


def test_duplicate_sort_no(db):  # 6.2 고유 (tpl_seq, sort_no)
    with db() as s:
        with pytest.raises(Invalid) as e:
            make_tpl(s, "TG-T8", acts=[act(s, 10, "a", "공정검사", item="VT"), act(s, 10, "b", "공정검사", item="VT")])
        assert ("acts", 1, "sort_no") in _fields(e.value)


def test_proc_must_be_in_any_routing_of_template(db):  # 7.1 활동과 작업지시: 공정은 템플릿의 공정흐름(여럿이면 합집합)에 있어야 한다
    with db() as s:
        make_tpl(s, "TG-T9", "HWELD", acts=[act(s, 10, "a", "공정검사", item="VT", proc="P50")])
        with pytest.raises(Invalid):
            make_tpl(s, "TG-T9B", "HWELD", acts=[act(s, 10, "a", "공정검사", item="RT", proc="P70")])  # HWELD는 P50만
        make_tpl(s, "TG-T9C", "HWELD,CWELD", acts=[act(s, 10, "a", "비파괴검사", item="RT", proc="P70")])  # CWELD에 P70이 있다
        make_tpl(s, "TG-T9D", "HWELD", acts=[act(s, 10, "a", "서류검토", proc=None)])  # 공정에 매지 않은 활동


# ---------------------------------------------------------------- 수정·상태 (5.9 규칙, 7.1)


def test_edit_acts_incrementally(db):  # 바뀐 행(A·U·D)만 오고 기존 행에 합쳐 전체를 검사한다
    with db() as s:
        t = make_tpl(s, "TG-E1", acts=[act(s, 10, "a", "공정검사", item="VT"), act(s, 20, "b", "공정검사", item="VT")])
        a, b = ts.acts_of(t.tpl_seq, s)
        ts.tpl_save(t.tpl_seq, {"tpl_name": "새 이름"}, [{"_state": "U", "tpl_act_seq": a.tpl_act_seq, "act_name": "a2", "pt_self": code("5502", "W", session=s)},
                                                      {"_state": "D", "tpl_act_seq": b.tpl_act_seq}, act(s, 20, "c", "공정검사", item="VT")], session=s)
        rows = ts.acts_of(t.tpl_seq, s)
        assert t.tpl_name == "새 이름" and [(r.sort_no, r.act_name) for r in rows] == [(10, "a2"), (20, "c")]
        assert code_name(rows[0].pt_self, session=s) == "W" and rows[0].act_kind == a.act_kind  # 안 보낸 칸은 그대로
        with pytest.raises(Invalid) as e:  # 기존 행과 순서가 겹친다
            ts.tpl_save(t.tpl_seq, {}, [act(s, 10, "d", "공정검사", item="VT")], session=s)
        assert ("acts", 0, "sort_no") in _fields(e.value)
        with pytest.raises(Invalid) as e:
            ts.tpl_save(t.tpl_seq, {}, [{"_state": "U", "tpl_act_seq": 99999, "act_name": "x"}], session=s)
        assert ("acts", 0, "sort_no") in _fields(e.value)


def test_swap_sort_numbers_in_one_save(db):  # 지우고 같은 순서로 넣는 저장이 된다
    with db() as s:
        t = make_tpl(s, "TG-E2", acts=[act(s, 10, "a", "공정검사", item="VT")])
        a = ts.acts_of(t.tpl_seq, s)[0]
        ts.tpl_save(t.tpl_seq, {}, [{"_state": "D", "tpl_act_seq": a.tpl_act_seq}, act(s, 10, "새 a", "공정검사", item="VT")], session=s)
        assert [r.act_name for r in ts.acts_of(t.tpl_seq, s)] == ["새 a"]


def test_only_in_progress_revision_is_editable(db):  # 5.9: 유효 개정의 수정 금지(409). 검토 중도 고칠 수 없다
    with db() as s:
        t = make_tpl(s, "TG-E3")
        ts.tpl_submit(t.tpl_seq, session=s)
        with pytest.raises(Conflict, match="검토"):
            ts.tpl_save(t.tpl_seq, {"tpl_name": "x"}, [], session=s)
        t.created_by = 1
        ts.tpl_approve(t.tpl_seq, by=2, session=s)
        with pytest.raises(Conflict, match="개정"):
            ts.tpl_save(t.tpl_seq, {"tpl_name": "x"}, [], session=s)
        with pytest.raises(NotFound):
            ts.tpl_save(999999, {}, [], session=s)


def test_submit_rules(db):  # 7.1: 검토 요청은 활동이 있어야 하고 개정은 바뀐 점이 필수
    with db() as s:
        empty = ts.tpl_save(None, {"tpl_name": "x", "routing_cds": "DRUM"}, [], tpl_cd="TG-S1", session=s)
        with pytest.raises(Invalid, match="활동"):
            ts.tpl_submit(empty.tpl_seq, session=s)
        t = make_valid_tpl(s, "TG-S2")
        rev = ts.tpl_revise(t.tpl_seq, "포인트 조정", session=s)
        ts.tpl_save(rev.tpl_seq, {"change_note": " "}, [], session=s)
        with pytest.raises(Invalid, match="바뀐 점"):
            ts.tpl_submit(rev.tpl_seq, session=s)
        ts.tpl_save(rev.tpl_seq, {"change_note": "다시 적음"}, [], session=s)
        assert _st(s, ts.tpl_submit(rev.tpl_seq, session=s)) == "검토"
        with pytest.raises(Conflict):
            ts.tpl_submit(rev.tpl_seq, session=s)  # 이미 검토 중
        with pytest.raises(NotFound):
            ts.tpl_submit(999999, session=s)


def test_submit_rechecks_routing_change(db):  # 공정흐름유형을 바꿔 기존 활동의 공정이 맞지 않으면 검토 요청이 막는다
    with db() as s:
        t = make_tpl(s, "TG-S3", "CWELD", acts=[act(s, 10, "RT", "비파괴검사", item="RT", proc="P70")])
        ts.tpl_save(t.tpl_seq, {"routing_cds": "HWELD"}, [], session=s)  # 저장은 바뀐 행만 보므로 통과
        with pytest.raises(Invalid) as e:
            ts.tpl_submit(t.tpl_seq, session=s)
        assert ("acts", 0, "proc_cd") in _fields(e.value)


def test_approve_flow_and_obsoletes_previous(db):  # 4.3·5.9: 검토 → 승인 → 유효, 새 Rev 승인 때 앞 Rev 폐지
    with db() as s:
        t = make_tpl(s, "TG-A1")
        t.created_by = 1
        with pytest.raises(Conflict):
            ts.tpl_approve(t.tpl_seq, by=2, session=s)  # 검토 전
        ts.tpl_submit(t.tpl_seq, session=s)
        ts.tpl_approve(t.tpl_seq, by=2, session=s)
        assert _st(s, t) == "유효" and t.approved_by == 2 and t.approved_at is not None
        rev = ts.tpl_revise(t.tpl_seq, "개정 1", session=s)
        assert _st(s, t) == "유효"  # 개정 중에도 앞 Rev가 유효(현장이 멈추지 않게)
        rev.created_by = 3
        ts.tpl_submit(rev.tpl_seq, session=s)
        ts.tpl_approve(rev.tpl_seq, by=2, session=s)
        assert (_st(s, t), _st(s, rev), rev.rev_no) == ("폐지", "유효", 1)
        assert [x["rev_no"] for x in ts.tpl_valid_list(session=s) if x["tpl_cd"] == "TG-A1"] == [1]


def test_approver_not_author_and_function(db):  # 5.9 규칙 ①·8.2: 작성한 사람은 승인하지 못한다, 기능 QI.ITP.APPROVE
    with db() as s:
        t = make_tpl(s, "TG-A2")
        t.created_by = 7
        ts.tpl_submit(t.tpl_seq, session=s)
        with pytest.raises(Forbidden, match="작성한 사람"):
            ts.tpl_approve(t.tpl_seq, by=7, session=s)
        ts.tpl_approve(t.tpl_seq, by=8, session=s)
    with db() as s:
        t2 = make_tpl(s, "TG-A3")
        ts.tpl_submit(t2.tpl_seq, session=s)
        from mes.modules.sy.services import has_func

        assert has_func(1, "QI.ITP.APPROVE", session=s) is False  # 작업자 키 1은 승인 기능이 없다(그룹 없음)
        with pytest.raises(Forbidden, match="QI.ITP.APPROVE"):
            ts.tpl_approve(t2.tpl_seq, 1, session=s)
        with pytest.raises(Forbidden, match="QI.ITP.APPROVE"):
            ts.tpl_reject(t2.tpl_seq, 1, session=s)
        with pytest.raises(Forbidden, match="QI.ITP.APPROVE"):
            ts.tpl_obsolete(t2.tpl_seq, 1, session=s)


def test_reject_back_to_in_progress(db):  # 4.3 [반려]: 검토 → 작성(다시 고칠 수 있다)
    with db() as s:
        t = make_tpl(s, "TG-R1")
        with pytest.raises(Conflict):
            ts.tpl_reject(t.tpl_seq, session=s)
        ts.tpl_submit(t.tpl_seq, session=s)
        assert _st(s, ts.tpl_reject(t.tpl_seq, session=s)) == "작성"
        ts.tpl_save(t.tpl_seq, {"tpl_name": "반려 뒤 수정"}, [], session=s)
        with pytest.raises(NotFound):
            ts.tpl_reject(999999, session=s)


def test_approve_rechecks_rules(db):  # 승인 때도 활동 규칙을 다시 검사한다
    with db() as s:
        t = make_tpl(s, "TG-R2")
        t.created_by = 1
        ts.tpl_submit(t.tpl_seq, session=s)
        a = ts.acts_of(t.tpl_seq, s)[0]
        a.block_target = code("5504", "없음", session=s)  # 검토 중에 DB를 직접 건드려 H + 없음을 만든다
        s.flush()
        with pytest.raises(Invalid):
            ts.tpl_approve(t.tpl_seq, by=2, session=s)
        assert _st(s, t) == "검토"


# ---------------------------------------------------------------- 개정·복사·폐지 (7.1)


def test_revise_copies_acts_and_needs_note(db):  # 7.1 개정: 확정 개정만, 바뀐 점 필수, 활동 행 복사, Rev + 1
    with db() as s:
        t = make_valid_tpl(s, "TG-V1", acts=[act(s, 10, "a", "공정검사", item="VT", self_="H", block="이음 단위"), act(s, 20, "b", "서류검토", proc=None)])
        with pytest.raises(Invalid):
            ts.tpl_revise(t.tpl_seq, " ", session=s)
        rev = ts.tpl_revise(t.tpl_seq, "b 활동 추가", session=s)
        assert (rev.rev_no, rev.tpl_cd, _st(s, rev), rev.change_note) == (1, "TG-V1", "작성", "b 활동 추가")
        assert [(a.sort_no, a.act_name) for a in ts.acts_of(rev.tpl_seq, s)] == [(10, "a"), (20, "b")]
        assert {a.tpl_act_seq for a in ts.acts_of(rev.tpl_seq, s)}.isdisjoint({a.tpl_act_seq for a in ts.acts_of(t.tpl_seq, s)})  # 행은 새로
        with pytest.raises(Conflict, match="진행 중"):
            ts.tpl_revise(t.tpl_seq, "또", session=s)
        with pytest.raises(Conflict):
            ts.tpl_revise(rev.tpl_seq, "작성 개정에서는 못 만든다", session=s)
        ts.tpl_save(rev.tpl_seq, {}, [{"_state": "U", "tpl_act_seq": ts.acts_of(rev.tpl_seq, s)[0].tpl_act_seq, "act_name": "바뀜"}], session=s)
        assert ts.acts_of(t.tpl_seq, s)[0].act_name == "a"  # 개정을 고쳐도 앞 Rev는 그대로
        with pytest.raises(NotFound):
            ts.tpl_revise(999999, "x", session=s)


def test_revise_seed_template(db):  # 3.3 견본 `ITPT-CWELD` Rev.1을 개정하면 Rev.2가 작성으로 생기고 규칙에 맞는 견본이라 검토 요청까지 된다
    with db() as s:
        src = s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == "ITPT-CWELD", QiItpTpl.rev_no == 1)).one()
        rev = ts.tpl_revise(src.tpl_seq, "취부 검사 합격 기준 보강", session=s)
        assert rev.rev_no == 2 and len(ts.acts_of(rev.tpl_seq, s)) == 7
        assert _st(s, ts.tpl_submit(rev.tpl_seq, session=s)) == "검토"


def test_copy_template(db):  # 5.9 [복사]: 활동 행까지 새 코드의 Rev 0, 작성
    with db() as s:
        t = make_valid_tpl(s, "TG-C1", acts=[act(s, 10, "a", "공정검사", item="VT")])
        c = ts.tpl_copy(t.tpl_seq, "TG-C2", "복사본", session=s)
        assert (c.tpl_cd, c.rev_no, _st(s, c), c.tpl_name, c.approved_at) == ("TG-C2", 0, "작성", "복사본", None)
        assert [a.act_name for a in ts.acts_of(c.tpl_seq, s)] == ["a"]
        assert ts.tpl_copy(t.tpl_seq, "TG-C3", session=s).tpl_name == t.tpl_name
        with pytest.raises(Conflict):
            ts.tpl_copy(t.tpl_seq, "TG-C2", session=s)
        with pytest.raises(Invalid):
            ts.tpl_copy(t.tpl_seq, " ", session=s)
        with pytest.raises(NotFound):
            ts.tpl_copy(999999, "TG-C9", session=s)


def test_obsolete(db):  # 5.9 [폐지]: 템플릿코드의 모든 개정이 폐지. 유효가 없으면 409
    with db() as s:
        t = make_valid_tpl(s, "TG-O1")
        rev = ts.tpl_revise(t.tpl_seq, "개정", session=s)
        assert ts.tpl_obsolete(t.tpl_seq, session=s) == 2
        assert (_st(s, t), _st(s, rev)) == ("폐지", "폐지")
        assert not [x for x in ts.tpl_valid_list(session=s) if x["tpl_cd"] == "TG-O1"]
        with pytest.raises(Conflict):
            ts.tpl_obsolete(t.tpl_seq, session=s)
        draft = make_tpl(s, "TG-O2")
        with pytest.raises(Conflict):
            ts.tpl_obsolete(draft.tpl_seq, session=s)
        with pytest.raises(NotFound):
            ts.tpl_obsolete(999999, session=s)


# ---------------------------------------------------------------- 기본값 채우기 (5.9 아래 탭)


def test_fill_default_from_proc_insp_items(db):  # 5.9 [기본값 채우기]: 공정흐름의 공정마다 md_proc_insp_items → 활동 행(입회구분 → 그 주체 칸의 포인트)
    with db() as s:
        rows = ts.tpl_fill_default("MODULE", session=s)
        names = [(r["sort_no"], r["proc_cd"], r["act_name"], code_name(r["act_kind"], session=s)) for r in rows]
        assert names == [(10, "P40", "취부", "공정검사"), (20, "P50", "용접부 육안(VT)", "공정검사"), (30, "P70", "방사선투과(RT)", "비파괴검사"),
                         (40, "P70", "초음파(UT)", "비파괴검사"), (50, "P70", "자분(MT)", "비파괴검사"), (60, "P70", "침투(PT)", "비파괴검사"),
                         (70, "P80", "수압시험", "수압시험"), (80, "P90", "도막 두께", "최종검사"), (90, "P90", "명판", "최종검사")]
        hydro = rows[6]
        assert code_name(hydro["pt_ai"], session=s) == "H" and hydro["pt_self"] is None and hydro["pt_owner"] is None  # 공인검사원 H
        assert code_name(hydro["block_target"], session=s) == "다음 공정 시작"  # H가 있으면 막는대상 기본값
        assert code_name(rows[0]["block_target"], session=s) == "없음" and rows[0]["insp_item_seq"] == item_seq(s, "FIT")
        assert set(rows[0]) == set(ts.ACT_FIELDS)
        # 채운 행은 그대로 저장할 수 있다(규칙에 맞는다)
        t = ts.tpl_save(None, {"tpl_name": "기본값", "routing_cds": "MODULE"}, [{"_state": "A", **r} for r in rows], tpl_cd="TG-F1", session=s)
        assert len(ts.acts_of(t.tpl_seq, s)) == 9


def test_fill_default_multi_routing_and_unknown(db):
    with db() as s:
        rows = ts.tpl_fill_default("HWELD,CWELD,NOPE", session=s)  # 같은 공정은 한 번만, 없는 유형은 건너뜀
        assert [r["proc_cd"] for r in rows if r["proc_cd"] == "P50"] == ["P50"] and {r["proc_cd"] for r in rows} == {"P50", "P70"}
        assert ts.tpl_fill_default("NOPE", session=s) == []
        assert ts.tpl_fill_default(["CWELD"], start=100, step=5, session=s)[1]["sort_no"] == 105


def test_fill_default_uses_plan_routing_rev_not_latest(db):  # 7.1: 생산계획 ITP의 기본값은 그 생산계획의 공정흐름 개정을 쓴다(최신 개정이 아니다)
    from sqlalchemy import select

    from mes.modules.md.models import MdProc, MdRouting, MdRoutingStep

    with db() as s:
        old = s.scalars(select(MdRouting).where(MdRouting.routing_cd == "CWELD").order_by(MdRouting.routing_rev.desc())).first()
        p80 = s.scalars(select(MdProc).where(MdProc.proc_cd == "P80")).one()
        new = MdRouting(routing_cd="CWELD", routing_name=old.routing_name, routing_rev="99", rev_name="시험 최신 개정", use_yn=True)
        s.add(new)
        s.flush()
        s.add(MdRoutingStep(routing_seq=new.routing_seq, step_no=10, proc_seq=p80.proc_seq, is_last=True))
        s.flush()
        latest = ts.tpl_fill_default("CWELD", session=s)
        pinned = ts.tpl_fill_default("CWELD", routing_seq=old.routing_seq, session=s)
        assert {r["proc_cd"] for r in latest} == {"P80"}  # 코드만 주면 최신 개정
        assert {r["proc_cd"] for r in pinned} == {"P50", "P70"}  # 개정을 주면 그 개정의 공정


# ---------------------------------------------------------------- 읽기: 05-02가 쓴다 (7.1 템플릿 고르기)


def test_for_routing_returns_seed_template_with_acts(db):  # 7.1: 공정흐름유형을 routing_cds에 가진 유효 템플릿과 활동 행
    with db() as s:
        r = ts.tpl_for_routing("CWELD", session=s)
        assert (r["tpl_cd"], r["rev_no"], r["rev_status_name"]) == ("ITPT-CWELD", 1, "유효") and r["routing_cds"] == ["CWELD"]
        assert [a["sort_no"] for a in r["acts"]] == [10, 20, 30, 40, 50, 60, 70]
        a60 = r["acts"][5]
        assert (a60["act_name"], a60["act_kind_name"], a60["proc_cd"], a60["insp_item_cd"], a60["block_target_name"]) == (
            "방사선투과검사", "비파괴검사", "P70", "RT", "다음 공정 시작")
        assert (a60["pt_self_name"], a60["pt_ai_name"], a60["pt_owner_name"]) == ("H", "R", "R")
        a30 = r["acts"][2]
        assert a30["insp_item_seq"] is None and a30["pt_owner_name"] == "A"
        assert ts.tpl_for_routing("MODULE", session=s)["tpl_cd"] == "ITPT-MODULE" and ts.tpl_for_routing("HARP", session=s) is None
        assert ts.tpl_for_routing(" ", session=s) is None and ts.tpl_for_routing("NOPE", session=s) is None
        assert ts.tpl_get(r["tpl_seq"], session=s)["tpl_cd"] == "ITPT-CWELD" and ts.tpl_get(999999, session=s) is None


def test_valid_list_only_valid_and_by_routing(db):  # 5.9 규칙 ②: 유효 개정만 05-02에서 고를 수 있다
    with db() as s:
        all_valid = {x["tpl_cd"] for x in ts.tpl_valid_list(session=s)}
        assert {"ITPT-CWELD", "ITPT-HWELD", "ITPT-MODULE"} <= all_valid
        make_tpl(s, "TG-L1", "DRUM")  # 작성 중
        t = make_valid_tpl(s, "TG-L2", "DRUM")
        assert [x["tpl_cd"] for x in ts.tpl_valid_list("DRUM", session=s)] == ["TG-L2"]
        assert ts.tpl_valid_list("HARP", session=s) == []
        assert ts.tpl_for_routing("DRUM", session=s)["tpl_seq"] == t.tpl_seq
        make_valid_tpl(s, "TG-L0", "DRUM")  # 같은 유형의 템플릿이 여럿이면 템플릿코드가 앞선 것
        assert ts.tpl_for_routing("DRUM", session=s)["tpl_cd"] == "TG-L0"


def test_for_routing_at_date_history(db):  # 정함: at이 있으면 그날 유효했던 개정(승인일 기준), 폐지는 폐지한 날부터 없는 것
    with db() as s:
        clock.set_frozen(datetime(2027, 1, 10, 9))
        t = make_valid_tpl(s, "TG-H1", "DRUM", acts=[act(s, 10, "옛", "공정검사", item="VT", proc="P50")])
        clock.set_frozen(datetime(2027, 1, 14, 9))
        rev = ts.tpl_revise(t.tpl_seq, "개정", session=s)
        ts.tpl_save(rev.tpl_seq, {}, [{"_state": "U", "tpl_act_seq": ts.acts_of(rev.tpl_seq, s)[0].tpl_act_seq, "act_name": "새"}], session=s)
        rev.created_by = 3
        ts.tpl_submit(rev.tpl_seq, session=s)
        ts.tpl_approve(rev.tpl_seq, by=2, session=s)
        clock.set_frozen(datetime(2027, 1, 18, 9))
        name = lambda at: (ts.tpl_for_routing("DRUM", at, session=s) or {"acts": [{"act_name": None}]})["acts"][0]["act_name"]  # noqa: E731
        assert name(None) == "새" and name(date(2027, 1, 18)) == "새" and name(date(2027, 1, 14)) == "새"
        assert name(date(2027, 1, 13)) == "옛" and name(datetime(2027, 1, 10, 23, 0)) == "옛"
        assert name(date(2027, 1, 9)) is None  # 승인 전
        clock.set_frozen(datetime(2027, 1, 20, 9))
        ts.tpl_obsolete(t.tpl_seq, session=s)
        s.flush()
        s.refresh(rev)
        assert ts.tpl_for_routing("DRUM", session=s) is None
        assert name(date(2027, 1, 19)) == "새" and name(date(2027, 1, 20)) is None  # 폐지한 날부터 없다


def test_seed_templates_without_approval_date_are_valid_from_start(db):  # 견본은 승인일이 없어 처음부터 유효한 것으로 본다
    with db() as s:
        assert ts.tpl_for_routing("CWELD", date(2020, 1, 1), session=s)["tpl_cd"] == "ITPT-CWELD"


def test_template_acts_do_not_leak_into_other_template(db):
    with db() as s:
        a = make_tpl(s, "TG-X1")
        b = make_tpl(s, "TG-X2", acts=[act(s, 10, "b만", "공정검사", item="VT")])
        assert [r.act_name for r in ts.acts_of(a.tpl_seq, s)] == ["용접부 육안"] and [r.act_name for r in ts.acts_of(b.tpl_seq, s)] == ["b만"]


def test_seed_templates_pass_template_rules(db):  # 5.9 규칙 ④ 등 템플릿 활동 규칙: seed 견본 셋이 모두 검토 요청 검사를 통과한다
    from mes.modules.qi.seed.s700_base import TEMPLATES

    with db() as s:
        for tpl_cd, *_ in TEMPLATES:
            t = s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == tpl_cd)).first()
            assert t is not None, tpl_cd
            ts.validate_all(s, t)  # 어긋나면 Invalid
            for a in ts.acts_of(t.tpl_seq, s):
                if "H" in {code_name(v, session=s) for v in (a.pt_self, a.pt_ai, a.pt_owner) if v}:
                    assert code_name(a.block_target, session=s) != "없음", (tpl_cd, a.sort_no)
