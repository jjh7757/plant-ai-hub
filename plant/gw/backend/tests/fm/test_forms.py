"""02 7.1 양식 규칙: 종류·이름·사용 여부·지우기·사용 범위·자주 쓰는 양식·복사·기본 등급·보존 연한·제목·결재 금액·번호 머리, 9.2절 읽는 처리."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.fm import services as fm
from gw.modules.fm.models import FmForm, FmNoHeadHist
from gw.modules.sy.services import env_set
from sqlalchemy import select

from .conftest import PURCHASER, SYSTEM_DRAFTER, new_form

SYS = 1  # 저장 처리의 user_seq 자리(기록용)


def test_form_get_shape_92(db):  # 02 9.2: form_get 출력 모양(form_seq도, form_cd도 받는다), 없으면 None
    with db() as s:
        g = fm.form_get("GEN_APPR", session=s)
        assert fm.form_get(g["form_seq"], session=s) == g and fm.form_get("NOPE", session=s) is None
        assert {"form_seq", "form_cd", "form_name", "form_kind", "doc_type", "use_yn", "phase", "no_head", "default_grade",
                "retain_years", "title_tpl", "title_editable", "edit_scope", "amount_src", "allow_copy", "guide_text", "seal",
                "tpl"} <= set(g)
        assert {"tpl_seq", "tpl_cd", "tpl_rev", "parts"} <= set(g["tpl"])
        assert {"part_no", "kind", "title", "src", "required", "head_cols", "row_min", "row_max", "sum", "fields"} <= set(g["tpl"]["parts"][0])
        assert g["tpl"]["parts"][0]["head_cols"] == 2


def test_kind_and_name_rules_71(db):  # 02 7.1 종류·이름: 연동 양식은 화면에서 만들 수 없고, 이름 끝 `(연동)`은 연동만
    with db() as s:
        with pytest.raises(Forbidden):
            fm.form_save(new_form(form_kind="연동", form_name="시험(연동)", tpl_cd="TPL_ERP_SLIP", amount_src="erp",
                                  title_tpl="{erp_title}"), user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="연동"):
            fm.form_save(new_form(form_name="시험(연동)"), user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="연동"):
            fm.form_save(new_form(form_kind="연동", form_name="시험", tpl_cd="TPL_ERP_SLIP", amount_src="erp",
                                  title_tpl="{erp_title}"), user_seq=SYS, system=True, session=s)
        with pytest.raises(Invalid, match="같은 종류"):  # 본문 틀은 같은 양식종류만
            fm.form_save(new_form(tpl_cd="TPL_ERP_SLIP"), user_seq=SYS, session=s)
        f = fm.form_save(new_form(), user_seq=SYS, session=s)
        assert f["form_kind"] == "일반" and f["use_yn"] is True and f["doc_type"] == "BASIC"
        with pytest.raises(Conflict):  # 양식코드·종류는 저장 뒤 바꿀 수 없다(6.2)
            fm.form_save({"form_cd": "OTHER"}, user_seq=SYS, form_seq=f["form_seq"], session=s)
        with pytest.raises(Conflict):
            fm.form_save({"form_kind": "연동"}, user_seq=SYS, form_seq=f["form_seq"], session=s)
        assert fm.form_save({"form_name": "고친 이름", "guide_text": "안내"}, user_seq=SYS, form_seq=f["form_seq"],
                            session=s)["form_name"] == "고친 이름"


def test_erp_forms_not_copyable_nor_title_editable_71(db):  # 02 7.1 복사하여 작성·제목: 연동 양식은 막음
    with db() as s:
        f = fm.form_save(new_form(form_cd="TST_ERP", no_head="TE1", form_kind="연동", form_name="시험 연동(연동)", tpl_cd="TPL_ERP_SLIP",
                                  amount_src="erp", title_tpl="{erp_title}", allow_copy=True, title_editable=True),
                         user_seq=SYS, system=True, session=s)
        assert f["allow_copy"] is False and f["title_editable"] is False


def test_set_use_locks_71(db):  # 02 7.1 사용 여부: 진행 중 문서가 있으면 못 끄고, 연동은 열린 작성 건도 본다. 켜기는 막지 않는다
    with db() as s:
        a = fm.form_get("GEN_APPR", session=s)["form_seq"]
        e = fm.form_get("ERP_SLIP", session=s)["form_seq"]
        fm.register_form_usage_check("doc_counts", lambda q: {"open": 2, "total": 5})
        with pytest.raises(Conflict, match="진행 중"):
            fm.form_set_use(a, False, session=s)
        with pytest.raises(Conflict, match="진행 중"):
            fm.form_set_use(e, False, session=s)
        fm.register_form_usage_check("doc_counts", lambda q: {"open": 0, "total": 5})
        fm.register_form_usage_check("open_drafts", lambda q: {"drafts": 1})
        with pytest.raises(Conflict, match="연동 작성 건"):
            fm.form_set_use(e, False, session=s)
        assert fm.form_set_use(a, False, session=s)["use_yn"] is False  # 일반 양식은 작성 건을 보지 않는다
        fm.register_form_usage_check("open_drafts", lambda q: {"drafts": 0})
        assert fm.form_set_use(e, False, session=s)["use_yn"] is False
        assert fm.form_set_use(e, True, session=s)["use_yn"] is True


def test_set_use_without_other_modules_71(db):  # 02 7.1: 03·04 등록이 없으면 0건으로 본다(자리만 있는 단계)
    with db() as s:
        assert fm.form_usage(1) == {"open": 0, "total": 0, "drafts": 0, "is_erp": False, "doc_kind_cd": None, "map_use": None}
        with pytest.raises(ValueError):
            fm.register_form_usage_check("nope", lambda q: None)


def test_delete_rules_71(db):  # 02 7.1 지우기: 연동은 안 지움, 일반은 문서가 한 번도 없을 때만, 규칙·규정이 가리키면 안 됨
    with db() as s:
        with pytest.raises(Conflict, match="연동"):
            fm.form_delete(fm.form_get("ERP_SLIP", session=s)["form_seq"], session=s)
        f = fm.form_save(new_form(), user_seq=SYS, session=s)
        fm.register_form_usage_check("doc_counts", lambda q: {"open": 0, "total": 1})
        with pytest.raises(Conflict, match="문서가 1건"):
            fm.form_delete(f["form_seq"], session=s)
        fm.register_form_usage_check("doc_counts", lambda q: {"open": 0, "total": 0})
        with pytest.raises(Conflict, match="전결 규정"):  # seed 양식(기안서)은 결재선 규칙·전결 규정이 쓴다
            fm.form_delete(fm.form_get("GEN_DRAFT", session=s)["form_seq"], session=s)
        fm.form_delete(f["form_seq"], session=s)
        assert fm.form_get("TST_ONE", session=s) is None
        assert s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.no_head == "TS1")).first() is None  # 쓴 적 없는 양식이라 이력도 지운다


def test_draft_scope_71(db, uid):  # 02 7.1 사용 범위: 일반 · 사용 · 전사 또는 소속 부서(아래 포함)가 범위 안. 연동은 목록에 없다
    with db() as s:
        kim, ha = uid(SYSTEM_DRAFTER), uid(PURCHASER)  # 김도윤 D310(상위 D300), 이하늘 D500(독립 팀)
        names = lambda u: [x["form_name"] for x in fm.form_list_for_draft(u, session=s)]  # noqa: E731
        assert names(kim) == ["기안서", "품의서"] == names(ha)
        a = fm.form_save(new_form(form_cd="TST_A", no_head="TA1", draft_all=False, scope=[{"dept_cd": "D300", "include_sub": True}]),
                         user_seq=SYS, session=s)
        b = fm.form_save(new_form(form_cd="TST_B", no_head="TB1", form_name="시험 B", draft_all=False,
                                  scope=[{"dept_cd": "D300", "include_sub": False}]), user_seq=SYS, session=s)
        assert "시험 양식" in names(kim) and "시험 B" not in names(kim)  # D310은 D300 아래라 A만(B는 아래 포함 아님)
        assert "시험 양식" not in names(ha) and "시험 B" not in names(ha)
        fm.form_set_use(a["form_seq"], False, session=s)
        assert "시험 양식" not in names(kim)  # 사용 안 함은 빠진다
        with pytest.raises(Invalid):
            fm.form_save(new_form(form_cd="TST_C", no_head="TC1", draft_all=False, scope=[{"dept_cd": "ZZZ"}]), user_seq=SYS, session=s)
        assert fm.form_list_for_draft(10**6, session=s) == []  # 소속을 모르는 사용자
        one = fm.form_list_for_draft(kim, session=s)[0]
        assert set(one) == {"form_seq", "form_name", "guide_text"}


def test_quick_list_71(db, uid):  # 02 7.1 자주 쓰는 양식: 개인 설정이 있으면 그것, 없으면 전사 양식을 순서대로, 범위 밖·사용 안 함은 뺀다
    with db() as s:
        kim = uid(SYSTEM_DRAFTER)
        assert fm.form_quick_list(kim, session=s) == [
            {"form_seq": fm.form_get("GEN_DRAFT", session=s)["form_seq"], "form_name": "기안서"},
            {"form_seq": fm.form_get("GEN_APPR", session=s)["form_seq"], "form_name": "품의서"}]
        appr = fm.form_get("GEN_APPR", session=s)["form_seq"]
        got = fm.form_quick_set(kim, [appr], session=s)
        assert [q["form_name"] for q in got] == ["품의서"]
        assert [q["form_name"] for q in fm.form_quick_list(uid(PURCHASER), session=s)] == ["기안서", "품의서"]  # 다른 사람은 그대로
        with pytest.raises(Invalid, match="사용할 수 없는"):  # 연동 양식은 넣을 수 없다
            fm.form_quick_set(kim, [fm.form_get("ERP_SLIP", session=s)["form_seq"]], session=s)
        fm.form_set_use(appr, False, session=s)
        assert fm.form_quick_list(kim, session=s) == []  # 개인 설정이 있어도 사용 안 함은 빠진다


def test_quick_max_71(db, uid):  # 02 6.2: 사람마다 fm.quick_max개까지
    with db() as s:
        kim = uid(SYSTEM_DRAFTER)
        env_set("fm.quick_max", "1", session=s)
        both = [fm.form_get(c, session=s)["form_seq"] for c in ("GEN_DRAFT", "GEN_APPR")]
        with pytest.raises(Invalid, match="1개까지"):
            fm.form_quick_set(kim, both, session=s)
        assert len(fm.form_quick_list(kim, session=s)) == 1  # 전사 목록도 상한을 따른다


def test_form_list_filters_92(db):  # 02 9.2: form_list(kind, use)
    with db() as s:
        assert [f["form_cd"] for f in fm.form_list(session=s)][:2] == ["GEN_DRAFT", "GEN_APPR"] and len(fm.form_list(session=s)) == 7
        assert [f["form_cd"] for f in fm.form_list("일반", session=s)] == ["GEN_DRAFT", "GEN_APPR"]
        assert [f["form_cd"] for f in fm.form_list("연동", True, session=s)] == ["ERP_PJT_PUR", "ERP_PJT_BGT", "ERP_SLIP"]
        assert [f["form_cd"] for f in fm.form_list(use=False, session=s)] == ["ERP_PUR", "ERP_PJT_OSC"]
        assert set(fm.form_list(session=s)[0]) == {"form_seq", "form_cd", "form_name", "form_kind", "use_yn", "phase"}


def test_default_grade_71(db):  # 02 7.1 기본 등급: 1508의 값만(이름이나 코드값)
    with db() as s:
        f = fm.form_save(new_form(default_grade="대외비"), user_seq=SYS, session=s)
        assert f["default_grade_name"] == "대외비" and f["default_grade"] == "1508003"
        with pytest.raises(Invalid, match="등급"):
            fm.form_save(new_form(form_cd="TST_G", no_head="TG1", default_grade="없는등급"), user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="등급"):
            fm.form_save(new_form(form_cd="TST_G", no_head="TG1", default_grade="2005001"), user_seq=SYS, session=s)


def test_retain_years_71(db):  # 02 7.1 보존 연한: NULL이면 sy.doc_retain_years, 99 영구, 01의 값보다 작게 둘 수 없다
    with db() as s:
        seq = fm.form_save(new_form(retain_years=None), user_seq=SYS, session=s)["form_seq"]
        assert fm.form_retain_years(seq, session=s) == 10
        env_set("sy.doc_retain_years", "12", session=s)
        assert fm.form_retain_years(seq, session=s) == 12 and fm.form_get(seq, session=s)["retain_years"] == 12
        assert fm.form_retain_years(fm.form_get("GEN_APPR", session=s)["form_seq"], session=s) == 10  # 값이 있으면 그 값
        with pytest.raises(Invalid, match="보존 연한"):
            fm.form_save({"retain_years": 11}, user_seq=SYS, form_seq=seq, session=s)
        assert fm.form_save({"retain_years": 99}, user_seq=SYS, form_seq=seq, session=s)["retain_years"] == 99
        assert fm.form_save({"retain_years": 15}, user_seq=SYS, form_seq=seq, session=s)["retain_years"] == 15


def test_title_default_71(db):  # 02 3.3·7.1 제목: 일반은 틀을 채우고, 연동은 ERP 제목 그대로(없으면 오류)
    with db() as s:
        a = fm.form_get("GEN_APPR", session=s)["form_seq"]
        assert fm.form_title_default(a, {"dept_name": "PM팀", "d": date(2027, 1, 14)}, session=s) == "품의서_PM팀_20270114"
        assert fm.form_title_default(a, {"dept_name": "PM팀", "d": datetime(2027, 1, 14, 9, 0)}, session=s) == "품의서_PM팀_20270114"
        e = fm.form_get("ERP_PJT_PUR", session=s)["form_seq"]
        assert fm.form_title_default(e, {"erp_title": "구매품의_구매팀_PUApproReq1"}, session=s) == "구매품의_구매팀_PUApproReq1"
        with pytest.raises(Invalid):
            fm.form_title_default(e, {}, session=s)
        with pytest.raises(NotFound):
            fm.form_title_default(10**6, {}, session=s)
        with pytest.raises(Invalid, match="자리표시자"):
            fm.form_save(new_form(title_tpl="{form_name}_{nope}"), user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="erp_title"):  # 연동 틀에는 {erp_title}이 있어야 한다
            fm.form_save(new_form(form_cd="TST_E", no_head="TE1", form_kind="연동", form_name="시험(연동)", tpl_cd="TPL_ERP_SLIP",
                                  amount_src="erp", title_tpl="고정 제목"), user_seq=SYS, system=True, session=s)


def test_amount_src_71(db):  # 02 7.1 결재 금액: amount_src는 틀의 숫자·금액 칸(명세표는 합계 칸, 머리표는 칸)을 가리킨다. 연동은 erp
    with db() as s:
        for bad in ("body:2:item:sum", "body:2:amount", "body:1:exec_date", "body:9:amount:sum", "erp", "garbage"):
            with pytest.raises(Invalid):
                fm.form_save(new_form(form_cd="TST_M", no_head="TM1", tpl_cd="TPL_APPR", amount_src=bad), user_seq=SYS, session=s)
        assert fm.form_save(new_form(tpl_cd="TPL_APPR", amount_src="body:2:amount:sum"), user_seq=SYS, session=s)["amount_src"]
        with pytest.raises(Invalid, match="erp"):
            fm.form_save(new_form(form_cd="TST_E", no_head="TE1", form_kind="연동", form_name="시험(연동)", tpl_cd="TPL_ERP_SLIP",
                                  amount_src="body:2:amount:sum", title_tpl="{erp_title}"), user_seq=SYS, system=True, session=s)


def test_form_code_format_71(db):  # 02 6.2: 양식코드는 영문 대문자로 시작하는 영문 대문자·숫자·_, 유일
    with db() as s:
        for bad in ("gen", "1ABC", "A", "HAS SPACE", "A" * 21):
            with pytest.raises(Invalid):
                fm.form_save(new_form(form_cd=bad), user_seq=SYS, session=s)
        with pytest.raises(Conflict, match="이미"):
            fm.form_save(new_form(form_cd="GEN_APPR"), user_seq=SYS, session=s)


# ---------------------------------------------------------------- 번호 머리

@pytest.mark.parametrize("head", ["a1", "A", "ABCDEFGHIJK", "AB-1", "한글", "ab", "A B"])
def test_no_head_format_71(db, head):  # 02 7.1 번호 머리 형식: 영문 대문자·숫자 2~10자(`-` 없음)
    with db() as s:
        with pytest.raises(Invalid, match="번호 머리"):
            fm.form_save(new_form(no_head=head), user_seq=SYS, session=s)


@pytest.mark.parametrize("head", ["AB", "A1", "1234567890", "ABCDEFGHIJ"])
def test_no_head_format_ok_71(db, head):
    with db() as s:
        assert fm.form_save(new_form(no_head=head), user_seq=SYS, session=s)["no_head"] == head


def test_no_head_unique_71(db):  # 02 7.1 번호 머리 유일: 지금 머리와 이력의 머리 모두에서 두 양식이 같은 머리를 쓸 수 없다
    with db() as s:
        with pytest.raises(Conflict, match="다른 양식"):
            fm.form_save(new_form(no_head="GDR"), user_seq=SYS, session=s)  # 지금 머리
        a = fm.form_save(new_form(), user_seq=SYS, session=s)
        fm.form_change_no_head(a["form_seq"], "TS2", "머리 나누기", user_seq=SYS, on=date(2027, 1, 2), session=s)
        with pytest.raises(Conflict, match="다른 양식|쓴 적"):  # 옛 머리 TS1은 이력에만 있다
            fm.form_save(new_form(form_cd="TST_B", no_head="TS1"), user_seq=SYS, session=s)
        with pytest.raises(Conflict):  # 바꾸기도 같다
            b = fm.form_save(new_form(form_cd="TST_B", no_head="TB1"), user_seq=SYS, session=s)
            fm.form_change_no_head(b["form_seq"], "TS1", "되돌리기", user_seq=SYS, session=s)
        with pytest.raises(Conflict):  # 지금 다른 양식의 머리
            fm.form_change_no_head(b["form_seq"], "GAP", "시험", user_seq=SYS, session=s)


def test_no_head_change_history_71(db):  # 02 7.1 바꾸기: 지금 이력 행의 종료일 = 어제, 새 행 시작일 = 오늘, form_no_head는 날짜의 행
    with db() as s:
        a = fm.form_save(new_form(), user_seq=SYS, since=date(2026, 3, 2), session=s)
        seq = a["form_seq"]
        got = fm.form_change_no_head(seq, "TS2", "머리 나누기", user_seq=SYS, on=date(2027, 1, 2), session=s)
        assert got["no_head"] == "TS2"
        rows = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == seq).order_by(FmNoHeadHist.hist_seq)).all()
        assert [(r.no_head, r.valid_from, r.valid_to, r.reason) for r in rows] == [
            ("TS1", date(2026, 3, 2), date(2027, 1, 1), "양식 만들기"), ("TS2", date(2027, 1, 2), None, "머리 나누기")]
        assert fm.form_no_head(seq, date(2026, 12, 31), session=s) == "TS1"
        assert fm.form_no_head(seq, date(2027, 1, 1), session=s) == "TS1"
        assert fm.form_no_head(seq, date(2027, 1, 2), session=s) == "TS2"
        assert fm.form_no_head(seq, datetime(2030, 5, 5, 9, 0), session=s) == "TS2"
        assert fm.form_no_head(seq, date(2020, 1, 1), session=s) == "TS1"  # 이력의 맨 처음보다 이르면 맨 처음 머리
        with pytest.raises(Conflict, match="하루에 한 번"):
            fm.form_change_no_head(seq, "TS3", "또", user_seq=SYS, on=date(2027, 1, 2), session=s)
        fm.form_change_no_head(seq, "TS3", "다음 날", user_seq=SYS, on=date(2027, 1, 3), session=s)
        assert fm.form_no_head(seq, date(2027, 1, 2), session=s) == "TS2" and fm.form_no_head(seq, date(2027, 1, 3), session=s) == "TS3"


def test_no_head_change_rules_71(db):  # 02 7.1: 사유 필수, 형식, 같은 머리 거절. 양식 저장으로는 못 바꾼다
    with db() as s:
        seq = fm.form_save(new_form(), user_seq=SYS, session=s)["form_seq"]
        with pytest.raises(Invalid, match="사유"):
            fm.form_change_no_head(seq, "TS2", " ", user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="번호 머리"):
            fm.form_change_no_head(seq, "ts-2", "사유", user_seq=SYS, session=s)
        with pytest.raises(Invalid, match="같습니다"):
            fm.form_change_no_head(seq, "TS1", "사유", user_seq=SYS, session=s)
        with pytest.raises(Conflict, match="번호 머리 바꾸기"):
            fm.form_save({"no_head": "TS9"}, user_seq=SYS, form_seq=seq, session=s)


def test_form_no_head_seed_92(db):  # 02 9.2: seed 양식의 번호 머리(개요 10.3 견본 PBG·PPR) — 완료일 기준
    with db() as s:
        assert fm.form_no_head(fm.form_get("ERP_PJT_PUR", session=s)["form_seq"], date(2026, 11, 19), session=s) == "PPR"
        assert fm.form_no_head(fm.form_get("ERP_PJT_BGT", session=s)["form_seq"], date(2026, 3, 12), session=s) == "PBG"
        assert fm.form_get("ERP_SLIP", session=s)["no_head"] == "SLP"
