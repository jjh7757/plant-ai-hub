"""02 3절 기준 seed 중 양식 쪽: 코드·환경설정·화면·기능 권한·본문 틀·양식(3.1·3.2·3.3·3.4절, 8.1·8.2절)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from gw.modules.fm.models import FmBodyField, FmBodyPart, FmBodyTpl, FmForm, FmFormScope, FmNoHeadHist
from gw.modules.fm.services import form_get
from gw.modules.sy.models import (
    SyCode, SyCodeMajor, SyEnv, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProcMenu, SyProgExcept, SyProgram, SyUserGroup,
)

# 3.1절 표(대분류, 이름, [소분류], 고정)
CODES_31 = [
    ("2501", "양식종류", ["일반", "연동"], True),
    ("2502", "문서종류", ["BASIC"], True),
    ("2503", "본문조각", ["머리표", "명세표", "자유 본문"], True),
    ("2504", "칸형식", ["글", "긴 글", "숫자", "금액", "날짜", "코드", "사원", "부서", "체크"], True),
    ("2505", "결재선수정범위", ["고정", "더하기만", "자유"], True),
    ("2506", "결재선구분", ["기안", "결재", "협조", "수신", "열람"], True),
    ("2507", "결재자지정방식", ["기안자부서장", "상위부서장", "지정부서장", "직책", "위로찾는직책", "지정사원", "프로젝트PM"], True),
    ("2508", "찾지못함처리", ["위로 올리기", "건너뛰기", "기안자가 고름", "막기"], True),
    ("2509", "부재사유", ["휴가", "출장", "교육", "병가", "기타"], False),
    ("2510", "부재상태", ["예정", "진행", "끝남", "취소"], True),
    ("2511", "부재설정자", ["본인", "결재관리자"], True),
    ("2512", "전결규정상태", ["작성중", "확정", "대체됨"], True),
    ("2513", "점검종류", ["대결자 퇴직·휴직", "대결자 부서이동", "대결자 직책변경", "원결재자 퇴직", "규칙 사원 퇴직·휴직", "규칙 사원 부서이동",
                      "규칙 부서장 없음", "규칙 부서 종료", "즐겨찾기 사람 빠짐"], True),
    ("2514", "점검상태", ["열림", "처리됨", "무시"], True),
    ("2515", "검증수준", ["막음", "경고", "안내"], True),
    ("2516", "대상구분", ["사원", "부서"], True),
    ("2517", "직인허용대상", ["권한그룹", "사원"], True),
    ("2518", "직인사용결과", ["출력", "거부"], True),
]


def test_code_majors_2501_2518_31(db):  # 02 3.1: 대분류 18개, 소분류는 대분류 + 순서 3자리
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.owner_doc == "02"))}
        assert sorted(majors) == [c[0] for c in CODES_31]
        for major, name, minors, fixed in CODES_31:
            m = majors[major]
            assert (m.major_name, m.is_fixed, m.code_owner) == (name, fixed, "GW"), major
            rows = list(s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.sort_order)))
            assert [(r.code_cd, r.code_name) for r in rows] == [(f"{major}{i:03d}", n) for i, n in enumerate(minors, start=1)], major
        assert code("2512", "확정", session=s) == "2512002" and code("2514", "열림", session=s) == "2514001"  # al 모델 색인이 기대는 값


def test_env_items_32(db):  # 02 3.2: 환경설정 열여섯, 노드 `양식·결재선`
    want = {
        "fm.no_head_pattern": ("text", "^[A-Z0-9]{2,10}$"), "fm.quick_max": ("number", "8"), "fm.body_html_max_kb": ("number", "200"),
        "fm.spec_row_max": ("number", "100"), "fm.seal_reason_required": ("check", "1"),
        "al.max_approval_steps": ("number", "8"), "al.max_line_steps": ("number", "12"), "al.max_receivers": ("number", "50"),
        "al.max_viewers": ("number", "50"), "al.fav_max": ("number", "20"), "al.absence_max_days": ("number", "30"),
        "al.absence_backdate": ("check", "0"), "al.reg_need_doc": ("check", "1"), "al.reg_min_lead_days": ("number", "1"),
        "al.check_notify": ("check", "1"),
    }
    with db() as s:
        envs = {e.env_key: e for e in s.scalars(select(SyEnv).where(SyEnv.owner_doc == "02"))}
        assert set(envs) == set(want) | {"al.delegate_min_duty"} and len(envs) == 16
        for k, (typ, val) in want.items():
            assert (envs[k].value_type, envs[k].env_value) == (typ, val), k
        d = envs["al.delegate_min_duty"]
        assert d.value_type == "code" and d.env_value == code("2005", "파트장", session=s)
        assert {e.env_node for e in envs.values()} == {"양식·결재선"}


def test_screens_21_81(db):  # 02 2절: 1차 화면 여덟(02-09는 2차라 없다), 묶음·all_staff·자리
    with db() as s:
        progs = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("02-%")))}
        assert sorted(progs) == [f"02-0{i}" for i in range(1, 9)]
        seq = {m.proc_menu_cd: m.proc_menu_seq for m in s.scalars(select(SyProcMenu))}
        names = {"02-01": "양식관리", "02-02": "직인관리", "02-03": "결재선규칙", "02-04": "전결규정", "02-05": "부재관리",
                 "02-06": "부재설정", "02-07": "결재선 지정", "02-08": "결재선점검현황"}
        assert {k: p.program_name for k, p in progs.items()} == names
        for pid in ("02-01", "02-02", "02-03", "02-04", "02-05", "02-08"):
            assert progs[pid].proc_menu_seq == seq["SY-ORGFORM"] and not progs[pid].all_staff, pid
        for pid in ("02-06", "02-07"):  # 사원 누구나, 메뉴 밖
            assert progs[pid].all_staff and progs[pid].proc_menu_seq is None, pid
        # 02-01·02-02는 `설정` 묶음에 넣고 표시 자리만 전자결재 메뉴(route가 전자결재 아래)
        assert progs["02-01"].route.startswith("/approval/") and progs["02-02"].route.startswith("/approval/")
        assert progs["02-03"].route == "/settings/02-03"
        assert all(p.phase == 1 and p.use_yn and p.owner_doc == "02" for p in progs.values())


def test_screen_rights_81(db):  # 02 8.1: 묶음 값(— RW r R)과 화면 예외(02-02·02-05의 SYSADMIN `-`)
    with db() as s:
        g = {x.group_cd: x.group_seq for x in s.scalars(select(SyUserGroup))}
        m = s.scalar(select(SyProcMenu.proc_menu_seq).where(SyProcMenu.proc_menu_cd == "SY-ORGFORM"))
        bits = lambda r: (r.can_rw, r.can_read, r.can_excel, r.can_print)  # noqa: E731
        rows = {x.group_seq: x for x in s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.proc_menu_seq == m))}
        assert g["GENERAL"] not in rows
        assert bits(rows[g["APPRADMIN"]]) == (True, True, True, True)
        assert bits(rows[g["SYSADMIN"]]) == (False, True, False, False)
        assert bits(rows[g["AUDIT"]]) == (False, True, True, False)
        exc = {(p.program_id, x.group_seq): x for x, p in
               s.execute(select(SyProgExcept, SyProgram).join(SyProgram, SyProgram.program_seq == SyProgExcept.program_seq))
               if p.program_id.startswith("02-")}
        assert set(exc) == {("02-02", g["SYSADMIN"]), ("02-05", g["SYSADMIN"])}
        assert all(bits(x) == (False, False, False, False) for x in exc.values())


def test_funcs_82(db):  # 02 8.2: 기능 여섯과 부여 그룹, 화면 연결
    want = {"FM.FORM.NOHEAD": ("02-01", ["APPRADMIN"]), "FM.SEAL.MANAGE": ("02-02", ["APPRADMIN"]),
            "FM.SEAL.EXPORT": ("02-02", ["AUDIT"]), "AL.REG.CONFIRM": ("02-04", ["APPRADMIN"]),
            "AL.ABSENCE.OTHERS": ("02-05", ["APPRADMIN"]), "AL.CHECK.CLOSE": ("02-08", ["APPRADMIN"])}
    with db() as s:
        for cd, (pid, groups) in want.items():
            f = s.scalars(select(SyFunc).where(SyFunc.func_cd == cd)).one()
            assert s.get(SyProgram, f.program_seq).program_id == pid and f.owner_doc == "02", cd
            got = sorted(x.group_cd for x in s.scalars(select(SyUserGroup).join(
                SyGroupFuncAuth, SyGroupFuncAuth.group_seq == SyUserGroup.group_seq).where(SyGroupFuncAuth.func_seq == f.func_seq)))
            assert got == groups, cd


def _shape(tpl):
    """틀을 (조각 종류, 원천, [칸 키]) 목록으로."""
    return [(p["kind"], p["src"], [f["key"] for f in p["fields"]]) for p in tpl["parts"]]


def test_templates_34(db):  # 02 3.4: 본문 틀 일곱, 지금 판 1
    with db() as s:
        tpls = list(s.scalars(select(FmBodyTpl).order_by(FmBodyTpl.tpl_seq)))
        assert [(t.tpl_cd, t.tpl_rev, t.current_yn) for t in tpls] == [
            (c, 1, True) for c in ("TPL_DRAFT", "TPL_APPR", "TPL_ERP_PJT_PUR", "TPL_ERP_PJT_BGT", "TPL_ERP_SLIP", "TPL_ERP_PUR",
                                   "TPL_ERP_PJT_OSC")]
        kind = {t.tpl_cd: code("2501", "일반" if t.tpl_cd in ("TPL_DRAFT", "TPL_APPR") else "연동", session=s) for t in tpls}
        assert all(t.tpl_kind == kind[t.tpl_cd] for t in tpls)
        draft = form_get("GEN_DRAFT", session=s)["tpl"]
        assert _shape(draft) == [("머리표", "입력", ["enforce_date", "pjt_no", "coop_dept"]), ("자유 본문", "입력", [])]
        h = draft["parts"][0]["fields"]
        assert [(f["label"], f["type"], f["required"], f["max_len"]) for f in h] == [
            ("시행일자", "날짜", False, None), ("관련 프로젝트번호", "글", False, 20), ("협조 요청 부서", "부서", False, None)]
        assert draft["parts"][1]["required"] is True
        appr = form_get("GEN_APPR", session=s)["tpl"]
        assert _shape(appr) == [
            ("머리표", "입력", ["exec_date", "pjt_no", "vendor"]), ("명세표", "입력", ["item", "spec", "qty", "unit", "unit_price", "amount", "remark"]),
            ("자유 본문", "입력", [])]
        hf = appr["parts"][0]["fields"]
        assert [(f["label"], f["type"], f["required"], f["max_len"]) for f in hf] == [
            ("집행 예정일", "날짜", True, None), ("관련 프로젝트번호", "글", False, 20), ("거래처", "글", False, 50)]
        sp = appr["parts"][1]
        assert (sp["row_min"], sp["row_max"], sp["sum"]) == (1, 100, True)
        cols = {f["key"]: f for f in sp["fields"]}
        assert (cols["item"]["type"], cols["item"]["required"], cols["item"]["max_len"]) == ("글", True, 50)
        assert (cols["qty"]["type"], cols["qty"]["required"], cols["qty"]["decimals"]) == ("숫자", True, 2)
        assert (cols["unit"]["max_len"], cols["spec"]["max_len"], cols["remark"]["max_len"]) == (10, 50, 100)
        assert (cols["unit_price"]["type"], cols["unit_price"]["required"]) == ("금액", True)
        a = cols["amount"]
        assert (a["type"], a["calc_expr"], a["sum"], a["amount"]) == ("금액", "qty*unit_price", True, True)  # 결재 금액 칸 하나
        assert sum(1 for f in sp["fields"] if f["amount"]) == 1
        assert appr["parts"][2]["title"] == "품의 사유" and appr["parts"][2]["required"] is True
        for cd in ("ERP_PJT_PUR", "ERP_PJT_BGT", "ERP_SLIP", "ERP_PUR", "ERP_PJT_OSC"):  # 연동 틀: 머리표(ERP)·명세표(ERP, 합계), 칸 없음
            t = form_get(cd, session=s)["tpl"]
            assert _shape(t) == [("머리표", "ERP", []), ("명세표", "ERP", [])] and t["parts"][1]["sum"] is True, cd
        assert s.query(FmBodyField).count() == 13 and s.query(FmBodyPart).count() == 15


# 3.3절 표: (코드, 이름, 종류, 번호 머리, 사용, 틀, 수정 범위, 결재 금액, 복사, 전사 자주 쓰는(순서), 차수)
FORMS_33 = [
    ("GEN_DRAFT", "기안서", "일반", "GDR", True, "TPL_DRAFT", "자유", None, True, 1, 1),
    ("GEN_APPR", "품의서", "일반", "GAP", True, "TPL_APPR", "자유", "body:2:amount:sum", True, 2, 1),
    ("ERP_PJT_PUR", "프로젝트 구매품의서(연동)", "연동", "PPR", True, "TPL_ERP_PJT_PUR", "더하기만", "erp", False, None, 1),
    ("ERP_PJT_BGT", "실행예산 품의서(연동)", "연동", "PBG", True, "TPL_ERP_PJT_BGT", "고정", "erp", False, None, 1),
    ("ERP_SLIP", "회계전표(연동)", "연동", "SLP", True, "TPL_ERP_SLIP", "더하기만", "erp", False, None, 1),
    ("ERP_PUR", "구매품의서(연동)", "연동", "PUR", False, "TPL_ERP_PUR", "더하기만", "erp", False, None, 2),
    ("ERP_PJT_OSC", "외주계약 품의서(연동)", "연동", "POC", False, "TPL_ERP_PJT_OSC", "더하기만", "erp", False, None, 2),
]


@pytest.mark.parametrize("row", FORMS_33, ids=[r[0] for r in FORMS_33])
def test_forms_33(db, row):  # 02 3.3: 양식 일곱(일반 둘·연동 다섯, 2차 둘은 꺼 둠)
    cd, name, kind, head, use, tpl, scope, amount, copy, quick, phase = row
    with db() as s:
        f = form_get(cd, session=s)
        assert (f["form_name"], f["form_kind"], f["no_head"], f["use_yn"], f["tpl"]["tpl_cd"], f["edit_scope"]) == \
               (name, kind, head, use, tpl, scope)
        assert (f["amount_src"], f["allow_copy"], f["phase"], f["doc_type"]) == (amount, copy, phase, "BASIC")
        assert (f["quick_yn"], f["quick_order"]) == (quick is not None, quick)
        assert f["default_grade"] == code("1508", "사내", session=s) and f["retain_years"] == 10
        # 사용 범위는 모두 전사. 직인(3.8절 seed, s630)은 기안서만 `SEAL01`(시행문 출력용)
        assert f["draft_all"] is True
        assert (f["seal"] and f["seal"]["seal_name"]) == ("대표이사 직인(사용인감)" if cd == "GEN_DRAFT" else None)
        if kind == "연동":
            assert f["title_tpl"] == "{erp_title}" and f["title_editable"] is False
        else:
            assert f["title_tpl"] == "{form_name}_{dept_name}_{yyyymmdd}" and f["title_editable"] is True
        row_db = s.scalars(select(FmForm).where(FmForm.form_cd == cd)).one()
        assert row_db.retain_years == 10  # NULL이 아니라 값으로 둔다(01의 값과 같다)
        first = s.scalars(select(FmNoHeadHist).where(FmNoHeadHist.form_seq == row_db.form_seq)).all()
        assert [(h.no_head, h.valid_from, h.valid_to) for h in first] == [(head, date(2026, 2, 2), None)]  # 첫 행


def test_form_list_order_and_heads_unique_33(db):  # 02 3.3: 번호 머리는 모든 양식에서 유일(7.1), 정렬은 표 순서
    with db() as s:
        forms = list(s.scalars(select(FmForm).order_by(FmForm.sort_order)))
        assert [f.form_cd for f in forms] == [r[0] for r in FORMS_33]
        assert len({f.no_head for f in forms}) == 7
        assert s.query(FmFormScope).count() == 0  # 설계서가 사용 범위 행을 정하지 않았다: 전부 전사
