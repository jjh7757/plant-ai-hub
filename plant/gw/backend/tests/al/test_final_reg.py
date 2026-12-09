"""02 7.5 전결 규정과 `can_final_approve`(표 일곱 줄), `reg_for`, 개정(새 판 만들기·고치기·확정·확정 취소), 7.13 전결 판정 견본."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.web.principal import Principal

from gw.modules.al import regs
from gw.modules.al.models import AlDutyRank, AlFinalReg, AlFinalRegRow
from gw.modules.al.services import (
    can_final_approve, reg_compare, reg_confirm, reg_delete_draft, reg_for, reg_get, reg_list, reg_new_draft, reg_save,
    reg_unconfirm,
)
from gw.modules.og.models import OgEmp

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, form_seq_of, mk_form, reg_row, set_duty, uid

M = Decimal
ON = date(2027, 1, 20)


def cfa(s, form, who, amount, rev=1, kind="결재", drafter=None, acting=None, on=ON):
    return can_final_approve(form, who, amount, rev, kind, drafter, acting, on, session=s)


# ---------------------------------------------------------------- 7.5 표 일곱 줄 (위에서부터 처음 맞는 줄)

def test_75_line1_no_row_in_reg(db):  # 7.5 표 1줄: 판에 그 양식의 행이 없음 → 규정 없음
    with db() as s:
        fs = mk_form(s, "TST_NOROW")
        r = cfa(s, "TST_NOROW", BAE, None)
        assert (r["ok"], r["reason"], r["row_no"]) == (False, "규정 없음", None)
        assert cfa(s, "GEN_DRAFT", BAE, None, rev=999)["reason"] == "규정 없음"  # 없는 판 번호도 같다
        assert fs


def test_75_line2_cooperation_line(db):  # 7.5 표 2줄: line_kind가 결재가 아님 → 협조 칸
    with db() as s:
        r = cfa(s, "ERP_SLIP", LIM, 4_620_000, kind="협조", drafter=HWANG)
        assert (r["ok"], r["reason"], r["row_no"]) == (False, "협조 칸", 5)


def test_75_line3_drafter_is_approver(db):  # 7.5 표 3줄: 원 결재자가 기안자 → 기안자 본인
    with db() as s:
        r = cfa(s, "GEN_DRAFT", BAE, None, drafter=BAE)
        assert (r["ok"], r["reason"]) == (False, "기안자 본인")


def test_75_line4_duty_not_in_rank_table(db):  # 7.5 표 4줄: 처리하는 날의 직책이 판의 서열 표에 없음 → 직책 서열 없음
    with db() as s:
        set_duty(s, JUNG, None)  # 직책이 없는 사람
        assert cfa(s, "GEN_DRAFT", JUNG, None)["reason"] == "직책 서열 없음"
        set_duty(s, JUNG, "팀장")
        reg_seq = s.scalars(select(AlFinalReg.reg_seq).where(AlFinalReg.reg_rev == 1)).one()
        s.query(AlDutyRank).filter_by(reg_seq=reg_seq, duty_cd=code("2005", "팀장", session=s)).delete()
        assert cfa(s, "ERP_SLIP", JUNG, 1_000_000)["reason"] == "직책 서열 없음"  # 표에서 팀장 서열을 지우면 팀장도 전결할 수 없다
        assert cfa(s, "GEN_DRAFT", "NOPE", None)["reason"] == "직책 서열 없음"  # 사원이 없으면 직책도 없다


def test_75_line5_short_of_min_duty(db):  # 7.5 표 5줄: 서열 < 행의 최소 서열 → 직책 부족. 최소가 대표면 전결 없는 구간
    with db() as s:
        r = cfa(s, "ERP_PJT_PUR", JUNG, 168_300_000, drafter=LEE)  # 팀장 30 < 본부장 50
        assert (r["ok"], r["reason"], r["row_no"], r["min_duty"]) == (False, "직책 부족", 2, "본부장")
        r = cfa(s, "ERP_PJT_PUR", BAE, 500_000_000, drafter=LEE)  # 행 3: 최소 대표 → 전결 없는 구간
        assert (r["ok"], r["reason"], r["row_no"], r["min_duty"]) == (False, "전결 없는 구간", 3, "대표")
        # 대표 본인도 전결 없는 구간에서는 전결이 아니라 승인으로 끝낸다(3.6절)
        assert cfa(s, "ERP_PJT_BGT", KANG, 3_280_000_000)["reason"] == "전결 없는 구간"


def test_75_line6_acting_not_allowed_by_row(db):  # 7.5 표 6줄: 대결자가 있고 행의 대결자 전결이 꺼짐 → 대결 전결 안 됨
    with db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        row = s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.row_no == 5)).one()
        row.delegate_final_yn = False
        r = cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG, acting=JO, on=date(2027, 1, 15))
        assert (r["ok"], r["reason"], r["row_no"]) == (False, "대결 전결 안 됨", 5)
        assert cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG)["ok"] is True  # 원 결재자 본인은 그대로


def test_75_line7_acting_is_not_the_delegate(db):  # 7.5 표 7줄: acting이 있고 delegate_of가 그 사람이 아님 → 대결자 아님
    with db() as s:
        r = cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG, acting=JO, on=date(2027, 1, 15))  # 부재 설정이 없다
        assert (r["ok"], r["reason"]) == (False, "대결자 아님")
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        assert cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG, acting=NOH, on=date(2027, 1, 15))["reason"] == "대결자 아님"
        # 부재 기간 밖의 날에 처리하면 대결자가 아니다(날짜로만 판정)
        assert cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG, acting=JO, on=date(2027, 1, 20))["reason"] == "대결자 아님"


def test_75_line8_ok(db):  # 7.5 표 8줄(그 밖): 참, reason 없음
    with db() as s:
        r = cfa(s, "ERP_SLIP", LIM, 4_620_000, drafter=HWANG)
        assert r == {"ok": True, "reason": None, "reg_rev": 1, "row_no": 5, "min_duty": "팀장", "band_label": "전 구간 · 팀장 전결"}


def test_75_amount_form_without_amount_is_an_error(db):  # 7.5 행 고르기: 금액 양식인데 결재 금액이 없으면 오류(03의 잘못)
    with db() as s:
        with pytest.raises(Invalid):
            cfa(s, "GEN_APPR", BAE, None)


# ---------------------------------------------------------------- 7.5 행 고르기: 구간 경계 (금액 이상 ≤ 금액 < 금액 미만)

@pytest.mark.parametrize("amount,row,duty", [
    (0, 7, "팀장"), (9_999_999, 7, "팀장"), (10_000_000, 8, "본부장"), (99_999_999, 8, "본부장"), (100_000_000, 9, "대표"),
])
def test_75_row_pick_boundaries_purchase_memo(db, amount, row, duty):  # 7.5 행 고르기, 3.6절 7~9행: 품의서 1천만·1억 경계
    with db() as s:
        r = cfa(s, "GEN_APPR", BAE, amount)
        assert (r["row_no"], r["min_duty"]) == (row, duty)


@pytest.mark.parametrize("amount,row,duty", [
    (49_999_999, 1, "팀장"), (50_000_000, 2, "본부장"), (499_999_999, 2, "본부장"), (500_000_000, 3, "대표"),
])
def test_75_row_pick_boundaries_project_purchase(db, amount, row, duty):  # 3.6절 1~3행: 프로젝트 구매품의서 5천만·5억 경계
    with db() as s:
        r = cfa(s, "ERP_PJT_PUR", BAE, amount)
        assert (r["row_no"], r["min_duty"]) == (row, duty)


def test_75_amount_decimal_input(db):  # 금액은 Decimal·문자열도 받는다
    with db() as s:
        assert cfa(s, "GEN_APPR", BAE, M("9999999.99"))["row_no"] == 7
        assert cfa(s, "GEN_APPR", BAE, "10000000")["row_no"] == 8


def test_75_band_labels(db):  # 7.4 출력 band_label
    with db() as s:
        assert cfa(s, "ERP_PJT_PUR", BAE, 168_300_000)["band_label"] == "5천만 원 이상 5억 원 미만 · 본부장 전결"
        assert cfa(s, "ERP_PJT_PUR", BAE, 1)["band_label"] == "5천만 원 미만 · 팀장 전결"
        assert cfa(s, "ERP_PJT_PUR", BAE, 500_000_000)["band_label"] == "5억 원 이상 · 전결 없음"
        assert cfa(s, "GEN_APPR", BAE, 50_000_000)["band_label"] == "1천만 원 이상 1억 원 미만 · 본부장 전결"
        assert cfa(s, "GEN_DRAFT", BAE, None)["band_label"] == "금액 없음 · 본부장 전결"
        assert regs.won(150_000_000) == "1억 5천만 원" and regs.won(1_234_000) == "123만 4,000 원"


# ---------------------------------------------------------------- 7.13 전결 판정 견본

def test_713_doc_a_no_final_for_budget(db):  # 7.13 문서 A: 배성훈의 전결 단추가 숨는다(전결 없는 구간, 행 4)
    with db() as s:
        r = can_final_approve("ERP_PJT_BGT", BAE, 3_280_000_000, reg_rev=1, line_kind="결재", drafter_emp_no=KIM,
                              on_date=date(2026, 3, 11), session=s)
        assert r == {"ok": False, "reason": "전결 없는 구간", "reg_rev": 1, "row_no": 4, "min_duty": "대표",
                     "band_label": "전 구간 · 전결 없음"}


def test_713_doc_b2_final_by_division_head(db):  # 7.13 문서 B-2: 배성훈의 전결(행 2)
    with db() as s:
        r = can_final_approve("ERP_PJT_PUR", BAE, 168_300_000, reg_rev=1, line_kind="결재", drafter_emp_no=LEE,
                              on_date=date(2026, 11, 19), session=s)
        assert r["ok"] is True and (r["row_no"], r["min_duty"]) == (2, "본부장")
        assert r["band_label"] == "5천만 원 이상 5억 원 미만 · 본부장 전결"
        assert can_final_approve("ERP_PJT_PUR", NOH, 168_300_000, 1, "결재", LEE, session=s)["reason"] == "직책 부족"  # 노은정은 팀장


def test_713_doc_c_acting_final_by_delegate(db):  # 7.13 문서 C: 조현우가 임수빈 칸을 대결로 전결
    with db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO, status="예정")  # 예정 상태라도 기간에 들면 대결자다
        r = can_final_approve("ERP_SLIP", LIM, 4_620_000, 1, "결재", HWANG, acting_emp_no=JO, on_date=date(2027, 1, 15), session=s)
        assert r["ok"] is True and r["row_no"] == 5


# ---------------------------------------------------------------- 7.5 판 고르기·상신 때 판·직책 변경

def _second_rev(db, *, start=date(2027, 2, 1), min_duty_for_row2="대표"):
    """2판(적용 시작일 start)을 확정까지 만든다: 프로젝트 구매품의서 행 2의 최소 직책을 바꾼다."""
    with db() as s:
        lim = uid(s, LIM)
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_new_draft(user=lim, session=s)
            rows = [{"form_seq": r["form_seq"], "no_amount_yn": r["no_amount_yn"], "amount_from": r["amount_from"],
                     "amount_to": r["amount_to"], "min_duty": min_duty_for_row2 if r["row_no"] == 2 else r["min_duty"],
                     "delegate_final_yn": r["delegate_final_yn"], "remark": r["remark"]} for r in reg_get(1, session=s)["rows"]]
            reg_save(2, {"rows": rows, "effective_from": start, "change_reason": "시험 개정", "basis_doc_id": "DOC-1"}, session=s)
    return 2


def test_75_reg_for_picks_latest_confirmed_not_after_date(db, ap):  # 7.5 판 고르기: 확정이고 적용 시작일 ≤ d인 판 중 가장 늦은 것
    ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": None, "status": "완료"}
    with db() as s:
        ap.briefs["DOC-1"]["form_seq"] = form_seq_of(s, "GEN_DRAFT")
    _second_rev(db)
    with db() as s:
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_confirm(2, user=uid(s, LIM), session=s)
        assert reg_for(date(2027, 1, 31), session=s)["reg_rev"] == 1
        assert reg_for(date(2027, 2, 1), session=s)["reg_rev"] == 2
        assert reg_for(date(2026, 3, 1), session=s) is None  # 1판 적용 시작일(2026-03-02) 전
        assert reg_for(date(2026, 3, 2), session=s) == {"reg_rev": 1, "reg_name": "위임전결 규정(결재 금액)",
                                                         "effective_from": date(2026, 3, 2), "reg_seq": reg_for(date(2026, 3, 2), session=s)["reg_seq"]}


def test_75_in_progress_doc_uses_filed_rev(db, ap):  # 7.5: 진행 중 문서는 상신 때 03이 저장한 판(reg_rev)으로 판정한다
    with db() as s:
        ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq_of(s, "GEN_DRAFT"), "status": "완료"}
    _second_rev(db)
    with db() as s:
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_confirm(2, user=uid(s, LIM), session=s)
        on = date(2027, 3, 1)  # 2판 적용 뒤
        assert can_final_approve("ERP_PJT_PUR", BAE, 168_300_000, 1, "결재", LEE, on_date=on, session=s)["ok"] is True  # 상신 때의 1판
        r2 = can_final_approve("ERP_PJT_PUR", BAE, 168_300_000, 2, "결재", LEE, on_date=on, session=s)
        assert (r2["ok"], r2["reason"], r2["reg_rev"]) == (False, "전결 없는 구간", 2)


def test_75_duty_is_the_one_on_processing_day(db):  # 7.5: 직책은 처리하는 날의 원 결재자 직책. 상신 뒤 직책이 내려가면 전결 불가
    with db() as s:
        assert cfa(s, "ERP_PJT_PUR", BAE, 168_300_000, drafter=LEE)["ok"] is True
        set_duty(s, BAE, "팀장")  # 직책이 내려갔다(03이 칸에 남긴 상신 때 직책은 표시용)
        r = cfa(s, "ERP_PJT_PUR", BAE, 168_300_000, drafter=LEE)
        assert (r["ok"], r["reason"]) == (False, "직책 부족")
        set_duty(s, BAE, "대표")
        assert cfa(s, "ERP_PJT_PUR", BAE, 168_300_000, drafter=LEE)["ok"] is True  # 대표(60) ≥ 본부장(50): 높아지면 전결한다


def test_75_function_is_pure_no_cache(db):  # 7.5: 같은 입력·같은 DB 상태면 같은 답. 결과를 캐시하지 않는다
    with db() as s:
        a = cfa(s, "GEN_DRAFT", BAE, None, drafter=KIM)
        assert a == cfa(s, "GEN_DRAFT", BAE, None, drafter=KIM)
        row = s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.row_no == 6)).one()
        row.min_duty_cd = code("2005", "대표", session=s)
        assert cfa(s, "GEN_DRAFT", BAE, None, drafter=KIM)["reason"] == "전결 없는 구간"


# ---------------------------------------------------------------- 7.5 개정: 새 판 만들기 → 고치기 → 확정 / 확정 취소 / 지우기

def test_75_new_draft_copies_current_rev(db):  # 4.4 [새 판 만들기](지금 판 복사): 작성중, 행 15·서열 6 복사
    with db() as s:
        d = reg_new_draft(user=uid(s, LIM), session=s)
        assert d["reg_rev"] == 2 and d["status"] == "작성중"
        assert len(d["rows"]) == 15 and len(d["ranks"]) == 6
        assert [r["row_no"] for r in d["rows"]] == list(range(1, 16))
        assert d["rows"][1]["min_duty"] == "본부장" and d["rows"][1]["amount_from"] == 50_000_000
        assert [x["status"] for x in reg_list(session=s)] == ["확정", "작성중"]


def test_75_confirmed_rev_cannot_be_edited(db):  # 5.4 ①: 확정 판은 고칠 수 없다
    with db() as s:
        with pytest.raises(Conflict):
            reg_save(1, {"reg_name": "x"}, session=s)
        with pytest.raises(Conflict):
            reg_delete_draft(1, session=s)
        with pytest.raises(NotFound):
            reg_save(99, {}, session=s)


def test_75_save_replaces_rows_and_ranks(db):  # 5.4: 작성중 판 고치기(행·직책 서열)
    with db() as s:
        reg_new_draft(session=s)
        d = reg_save(2, {"reg_name": "개정안", "rows": [{"form_cd": "GEN_DRAFT", "no_amount_yn": True, "min_duty": "대표",
                                                        "delegate_final_yn": False}],
                         "ranks": [{"duty": "팀원", "rank_no": 1}, {"duty": "대표", "rank_no": 9}]}, session=s)
        assert d["reg_name"] == "개정안" and len(d["rows"]) == 1 and d["rows"][0]["min_duty"] == "대표"
        assert [(x["duty_name"], x["rank_no"]) for x in d["ranks"]] == [("팀원", 1), ("대표", 9)]
        assert len(reg_get(1, session=s)["rows"]) == 15  # 1판은 그대로


def test_75_confirm_needs_function_and_2fa(db, ap):  # 7.5 개정: 기능권한 AL.REG.CONFIRM(+2단계 인증 세션)
    with db() as s:
        reg_new_draft(session=s)
        with pytest.raises(Forbidden):
            reg_confirm(2, user=uid(s, JUNG), session=s)  # 일반 사용자
        with pytest.raises(Forbidden):
            reg_unconfirm(2, "x", user=uid(s, JUNG), session=s)
        # 결재관리자라도 2단계 인증을 마치지 않은 세션이면 쓸 수 없다(APPRADMIN은 2단계 인증 필수 그룹)
        weak = Principal(user_seq=uid(s, LIM), user_id=LIM, extra={"mfa_done": False})
        with pytest.raises(Forbidden):
            reg_confirm(2, user=weak, session=s)
        strong = Principal(user_seq=uid(s, LIM), user_id=LIM, extra={"mfa_done": True})
        with pytest.raises(Invalid):  # 권한은 통과하고 검사에서 막힌다(개정 사유 없음)
            reg_confirm(2, user=strong, session=s)


def test_75_confirm_checks(db, ap):  # 5.4 ② [확정] 검사: 구간·적용 시작일·근거 문서
    with db() as s:
        lim = uid(s, LIM)
        gen = form_seq_of(s, "GEN_DRAFT")
        erp = form_seq_of(s, "ERP_SLIP")
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_new_draft(session=s)
            # 개정 사유·근거 문서가 비었다
            with pytest.raises(Invalid) as e:
                reg_confirm(2, user=lim, session=s)
            msg = str(e.value)
            assert "개정 사유" in msg and "근거 결재 문서 ID" in msg
            # 소급 적용: 적용 시작일 = 확정일(< 확정일 + 1일)
            reg_save(2, {"change_reason": "사유", "basis_doc_id": "DOC-1", "effective_from": date(2027, 1, 20)}, session=s)
            ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": gen, "status": "완료"}
            with pytest.raises(Invalid) as e:
                reg_confirm(2, user=lim, session=s)
            assert "소급" in str(e.value)
            reg_save(2, {"effective_from": date(2027, 1, 21)}, session=s)
            # 근거 문서: 완료가 아님 / 연동 양식 문서 / 확인 불가
            ap.briefs["DOC-1"]["status"] = "진행"
            with pytest.raises(Invalid) as e:
                reg_confirm(2, user=lim, session=s)
            assert "완료" in str(e.value)
            ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": erp, "status": "완료"}
            with pytest.raises(Invalid) as e:
                reg_confirm(2, user=lim, session=s)
            assert "일반 양식" in str(e.value)
            reg_save(2, {"basis_doc_id": "NO-DOC"}, session=s)
            with pytest.raises(Invalid) as e:
                reg_confirm(2, user=lim, session=s)
            assert "확인할 수 없습니다" in str(e.value)


def test_75_confirm_band_checks(db, ap):  # 5.4 ② 검사: 구간이 0원부터 빈틈·겹침 없이 끝까지, 금액 없는 양식은 행 하나, 사용 중 양식은 모두 행이 있음
    with db() as s:
        lim = uid(s, LIM)
        ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq_of(s, "GEN_DRAFT"), "status": "완료"}
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            d = reg_new_draft(session=s)
            base = {"change_reason": "사유", "basis_doc_id": "DOC-1", "effective_from": date(2027, 2, 1)}
            rows = [{"form_seq": r["form_seq"], "no_amount_yn": r["no_amount_yn"], "amount_from": r["amount_from"],
                     "amount_to": r["amount_to"], "min_duty_cd": r["min_duty_cd"], "delegate_final_yn": r["delegate_final_yn"]}
                    for r in d["rows"]]

            def tweak(fn):
                rs = [dict(r) for r in rows]
                fn(rs)
                reg_save(2, {**base, "rows": rs}, session=s)
                with pytest.raises(Invalid) as e:
                    reg_confirm(2, user=lim, session=s)
                return str(e.value)

            def gap(rs):  # 품의서 행 8의 구간이 1천만 → 1천 1만: 빈틈
                rs[6]["amount_to"] = M(9_000_000)
            assert "빈틈" in tweak(gap)

            def overlap(rs):
                rs[6]["amount_to"] = M(11_000_000)
            assert "겹칩니다" in tweak(overlap)

            def first(rs):
                rs[6]["amount_from"] = M(1)
            assert "0원부터" in tweak(first)

            def open_end(rs):
                rs[8]["amount_to"] = M(900_000_000)
            assert "끝이 없어야" in tweak(open_end)

            def dup_no_amount(rs):
                rs.append({**rs[5]})
            assert "금액 없는 양식은" in tweak(dup_no_amount)

            def drop_form(rs):
                del rs[3]  # 실행예산 행
            assert "행이 없습니다" in tweak(drop_form)


def test_75_confirm_ok_and_notice(db, ap, notices):  # 7.5 개정: 확정 → 상태 확정, 확정자·일시, AL-REG-CHANGE(결재관리자 + 보안감사)
    with db() as s:
        ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq_of(s, "GEN_DRAFT"), "status": "완료"}
    _second_rev(db)
    with db() as s:
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            d = reg_confirm(2, user=uid(s, LIM), session=s)
        assert d["status"] == "확정" and d["confirmed_by"] == uid(s, LIM) and d["confirmed_at"] == datetime(2027, 1, 20, 9, 0)
        n = [x for x in notices if x["rule_cd"] == "AL-REG-CHANGE"]
        assert len(n) == 1
        roles = dict(n[0]["recipients"])
        assert roles[uid(s, LIM)] == "결재관리자" and roles[uid(s, "110008")] == "보안감사"
        assert n[0]["params"]["reg_rev"] == 2 and n[0]["params"]["what"] == "확정" and n[0]["params"]["changed_rows"] == 1
        assert n[0]["params"]["basis_doc_id"] == "DOC-1"
        # 같은 적용 시작일의 확정 판은 둘이 될 수 없다
        reg_new_draft(session=s)
        reg_save(3, {"change_reason": "또", "basis_doc_id": "DOC-1", "effective_from": date(2027, 2, 1)}, session=s)
        with clock.freeze(datetime(2027, 1, 20, 9, 0)), pytest.raises(Invalid) as e:
            reg_confirm(3, user=uid(s, LIM), session=s)
        assert "같은 적용 시작일" in str(e.value)


def test_75_confirm_without_basis_when_env_off(db):  # al.reg_need_doc 해제 시 근거 문서 없이 확정
    from gw.modules.sy.services import env_set
    with db() as s:
        env_set("al.reg_need_doc", "0", session=s)
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_new_draft(session=s)
            reg_save(2, {"change_reason": "사유", "effective_from": date(2027, 1, 21)}, session=s)
            assert reg_confirm(2, user=uid(s, LIM), session=s)["status"] == "확정"


def test_75_unconfirm_rules(db, ap, notices):  # 4.4 [확정 취소]: 적용 시작일 전에만, 사유 필수, 작성중으로
    with db() as s:
        ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq_of(s, "GEN_DRAFT"), "status": "완료"}
    _second_rev(db)
    with db() as s:
        lim = uid(s, LIM)
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_confirm(2, user=lim, session=s)
            with pytest.raises(Invalid):
                reg_unconfirm(2, " ", user=lim, session=s)
            with pytest.raises(Forbidden):
                reg_unconfirm(2, "사유", user=uid(s, JUNG), session=s)
            with pytest.raises(Conflict):
                reg_unconfirm(1, "사유", user=lim, session=s)  # 이미 적용 중
            d = reg_unconfirm(2, "근거 문서 오류", user=lim, session=s)
        assert d["status"] == "작성중" and d["unconfirm_reason"] == "근거 문서 오류" and d["confirmed_by"] is None
        assert reg_for(date(2027, 3, 1), session=s)["reg_rev"] == 1  # 작성중 판은 적용되지 않는다
        assert [x["params"]["what"] for x in notices if x["rule_cd"] == "AL-REG-CHANGE"] == ["확정", "확정 취소"]
        # 적용 시작일이 된 판은 취소할 수 없다
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_confirm(2, user=lim, session=s)
        with pytest.raises(Conflict):
            reg_unconfirm(2, "사유", user=lim, on_date=date(2027, 2, 1), session=s)


def test_75_delete_draft_and_compare(db):  # 4.4 [작성중 판 지우기], [판 비교](더함·뺌·바뀜)
    with db() as s:
        reg_new_draft(session=s)
        rows = [{"form_cd": "GEN_DRAFT", "no_amount_yn": True, "min_duty": "대표"}]
        reg_save(2, {"rows": rows, "ranks": [{"duty": "팀원", "rank_no": 11}]}, session=s)
        diff = reg_compare(1, 2, session=s)
        kinds = {(d["scope"], d["change"]) for d in diff}
        assert ("행", "바뀜") in kinds and ("행", "뺌") in kinds and ("직책 서열", "뺌") in kinds and ("직책 서열", "바뀜") in kinds
        assert ("행", "더함") not in kinds
        assert reg_compare(1, 1, session=s) == []
        reg_delete_draft(2, session=s)
        assert [r["reg_rev"] for r in reg_list(session=s)] == [1]
        assert s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq != 1)).first() is None
