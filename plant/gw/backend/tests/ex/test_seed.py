"""04 3절 기준 seed: 코드(3.1), 환경설정(3.2), 매핑(3.3), 전표필드 연동정의(3.4), 등록하는 것(3.5), 화면(2절)·권한(8.1·8.2절), 알림 규칙(7.11절)."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name

from gw.modules.ex import mapping
from gw.modules.ex.models import ExDocMap, ExMapField
from gw.modules.ex.seed.s800_codes import MAJORS
from gw.modules.ex.seed.s810_base import ENV, FUNCS, PROGRAMS
from gw.modules.ex.seed.s820_map import FIELDS, MAPS
from gw.modules.fm.services import form_get
from gw.modules.nt.models import NtRule, NtRuleRole
from gw.modules.sy.models import (SyCode, SyEnv, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyJob, SyProcMenu, SyProgExcept, SyProgram,
                                  SyUserGroup)
from gw.modules.sy.services import env, next_no

from . import samples as sm


def test_31_codes_4501_to_4511(db):  # 3.1절: 대분류 11개, 소분류는 표의 순서 그대로. 4501의 순서는 ex_draft 필터 색인의 코드값 리터럴과 같다
    with db() as s:
        for major, name, minors, *_ in MAJORS:
            assert [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))] == minors
        assert len(MAJORS) == 11 and s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd.like("45%"))) == sum(
            len(m[2]) for m in MAJORS)
    assert code("4501", "작성중") == "4501001" and code("4501", "상신됨") == "4501002"  # models.py의 색인 `status IN ('4501001', '4501002')`
    assert [code_name(f"4509{i:03d}") for i in (1, 7, 12)] == ["문서종류없음", "금액불일치", "PM없음"]
    assert [code_name(f"4502{i:03d}") for i in range(1, 11)][-1] == "횟수초과"


def test_32_env_defaults(db):  # 3.2절: 환경설정 11개, 기본값
    want = {"ex.compose_valid_min": 30, "ex.submit_margin_min": 2, "ex.open_deny_max": 3, "ex.open_rate_per_min": 10,
            "ex.open_burst_count": 20, "ex.notify_warn_min": 10, "ex.fail_open_hours": 24, "ex.expired_body_keep_days": 7,
            "ex.body_max_kb": 1024, "ex.spec_row_max": 500, "ex.attach_max_files": 20}
    with db() as s:
        assert len(ENV) == 11
        for k, v in want.items():
            assert int(env(k, session=s)) == v
        assert {e.env_node for e in s.scalars(select(SyEnv).where(SyEnv.env_key.like("ex.%")))} == {"ERP 연동"}
        assert "/approval/compose/erp/" in env("acct.login_next_prefixes", session=s)  # 3.5절: 로그인 뒤 돌아갈 경로


def test_33_mappings(db):  # 3.3절: 문서 종류 다섯(1차 셋 사용, 2차 둘 끔), 양식·결재 금액 칸·PM·확정명
    with db() as s:
        rows = {m.doc_kind_cd: m for m in s.scalars(select(ExDocMap))}
        assert list(rows) and len(rows) == 5
        want = {"ApprovalReqPMS": ("ERP_PJT_PUR", "total_krw", "필수", "구매품의확정", True, 1),
                "PjtBudget": ("ERP_PJT_BGT", "total_amt", "필수", "예산확정", True, 1),
                "Slip": ("ERP_SLIP", "dr_total", "조건", "전표승인", True, 1),
                "ApprovalReq": ("ERP_PUR", "total_krw", "없음", "구매품의확정", False, 2),
                "PjtOSContract": ("ERP_PJT_OSC", "", "필수", "외주계약확정", False, 2)}
        for k, (form, amt, pm, confirm, use, phase) in want.items():
            m = rows[k]
            assert form_get(m.form_seq, session=s)["form_cd"] == form and form_get(form, session=s)["form_kind"] == "연동"
            assert (m.amount_key, m.pm_required, m.erp_confirm_name, bool(m.use_yn), m.phase) == (amt, pm, confirm, use, phase)
            assert m.title_tpl == "{erp_title}" and bool(m.send_coop_yn) and code_name(m.comment_mode) == "보냄"
            assert bool(m.erp_expect_use_yn) == use and m.erp_seen_at is None
        assert rows["Slip"].doc_kind_name == "회계전표" and rows["ApprovalReqPMS"].doc_kind_name == "(PMS)구매품의"
        assert len({m.form_seq for m in rows.values()}) == 5  # 7.1 한 줄 한 짝
        assert mapping.map_by_kind("Slip", session=s)["form_cd"] == "ERP_SLIP" and mapping.map_by_kind("없음", session=s) is None
        assert mapping.map_by_form(rows["PjtBudget"].form_seq, session=s)["doc_kind_cd"] == "PjtBudget"


def test_34_field_definitions(db):  # 3.4절: 조각마다 필드 정의(키·이름·형식·필수·역할), 결재금액 역할은 머리표에 하나이고 매핑의 결재 금액 칸과 같다
    with db() as s:
        m = {x["doc_kind_cd"]: x for x in (mapping.map_by_kind(k, session=s) for k, *_ in MAPS)}
        for kind, parts in FIELDS.items():
            for part, rows in parts.items():
                got = mapping.map_fields(m[kind]["map_seq"], part, session=s)
                assert [(g["key"], g["label"], g["type"], g["required"], g["role"], g["sum"]) for g in got] == [
                    (k, lb, ty, rq, ro, sm_) for k, lb, ty, rq, ro, sm_ in rows]
        for kind, info in m.items():
            amount_roles = [f["key"] for f in mapping.map_fields(info["map_seq"], "머리표", session=s) if f["role"] == "결재금액"]
            assert amount_roles == ([info["amount_key"]] if info["amount_key"] else [])
        slip = m["Slip"]["map_seq"]
        assert mapping.spec_setup(slip, session=s) == {"has_total": True, "row_max": 500}
        assert [f["key"] for f in mapping.map_fields(slip, "처리결과", session=s)] == ["acct_slip_no", "confirmer", "confirmed_at", "erp_status"]
        assert all(f["show_doc"] for f in mapping.map_fields(slip, "처리결과", session=s))
        assert mapping.map_fields(m["PjtOSContract"]["map_seq"], "머리표", session=s) == []  # 2차: ERP 03이 본문을 정하지 않았다
        assert "pjt_no" not in {f["key"] for f in mapping.map_fields(m["ApprovalReq"]["map_seq"], "명세표", session=s)}  # 제품 구매품의서(연동) 본문


def test_34_field_definitions_cover_erp_samples(db):  # 3.4절: ERP가 보내는 키는 모두 정의에 있다(정의 쪽이 ERP 본문 키와 어긋나면 이 시험이 먼저 깨진다)
    with db() as s:
        for sample in (sm.pur_pms(), sm.budget(), sm.slip()):
            m = mapping.map_by_kind(sample["doc_kind_cd"], session=s)
            head = {f["key"] for f in mapping.map_fields(m["map_seq"], "머리표", session=s)}
            spec = {f["key"] for f in mapping.map_fields(m["map_seq"], "명세표", session=s)}
            assert {i["key"] for i in sample["body"]["head"]} == head - ({"remark"} if "remark" not in {i["key"] for i in sample["body"]["head"]} else set())
            assert {c["key"] for c in sample["body"]["spec"]["cols"]} == spec


def test_2_programs_and_menu(db):  # 2절: 화면 5개(04-01~04-05). 묶음·종류·사원 화면
    with db() as s:
        rows = {p.program_id: p for p in s.scalars(select(SyProgram).where(SyProgram.program_id.like("04-%")))}
        assert sorted(rows) == ["04-01", "04-02", "04-03", "04-04", "04-05"] and len(PROGRAMS) == 5
        menu = {pid: (s.get(SyProcMenu, p.proc_menu_seq).proc_menu_cd if p.proc_menu_seq else None) for pid, p in rows.items()}
        assert menu == {"04-01": "SY-ERPMAP", "04-02": "SY-SLIPFLD", "04-03": None, "04-04": "SY-ERPMAP", "04-05": "SY-ERPMAP"}
        assert [bool(rows[k].all_staff) for k in sorted(rows)] == [False, False, True, False, False]  # 04-03은 사원 화면
        assert [code_name(rows[k].screen_kind) for k in sorted(rows)] == ["입력", "입력", "처리", "조회", "처리"]
        assert rows["04-03"].route == "/approval/compose/erp" and {p.owner_doc for p in rows.values()} == {"04"}


def test_81_screen_permissions(db):  # 8.1절: SY-ERPMAP·SY-SLIPFLD = GENERAL —, APPRADMIN RW, SYSADMIN r, AUDIT R. 화면 예외 04-04·04-05 SYSADMIN r
    with db() as s:
        for bundle in ("SY-ERPMAP", "SY-SLIPFLD"):
            seq = s.scalars(select(SyProcMenu.proc_menu_seq).where(SyProcMenu.proc_menu_cd == bundle)).one()
            got = {s.get(SyUserGroup, a.group_seq).group_cd: (bool(a.can_rw), bool(a.can_read), bool(a.can_excel))
                   for a in s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.proc_menu_seq == seq))}
            assert got == {"APPRADMIN": (True, True, True), "SYSADMIN": (False, True, False), "AUDIT": (False, True, True)}
        for pid in ("04-04", "04-05"):
            pseq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == pid)).one()
            ex = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == pseq)).all()
            assert [(s.get(SyUserGroup, e.group_seq).group_cd, bool(e.can_rw), bool(e.can_read)) for e in ex] == [("SYSADMIN", False, True)]


def test_82_function_permissions(db):  # 8.2절: EX.MAP.EDIT·EX.DRAFT.CANCEL = APPRADMIN, EX.EXPORT = APPRADMIN·AUDIT (s900_cross_auth와 겹쳐도 같은 값)
    want = {"EX.MAP.EDIT": {"APPRADMIN"}, "EX.DRAFT.CANCEL": {"APPRADMIN"}, "EX.EXPORT": {"APPRADMIN", "AUDIT"}}
    assert {f[0] for f in FUNCS} == set(want)
    with db() as s:
        for cd, groups in want.items():
            f = s.scalars(select(SyFunc).where(SyFunc.func_cd == cd)).one()
            assert f.owner_doc == "04" and s.get(SyProgram, f.program_seq).program_id in ("04-01", "04-04", "04-05")
            assert {s.get(SyUserGroup, a.group_seq).group_cd for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq))} == groups
        assert s.scalar(select(func.count()).select_from(SyFunc).where(SyFunc.func_cd.like("EX.%"))) == 3


def test_711_notification_rules(db):  # 7.11절: EX- 아홉 규칙. 시점·중요도·수신 역할·화면/메일·필수, 운영자 카드에는 문서 제목이 없다
    # (규칙코드, 시점, 중요도, 구성표 역할, 화면, 메일, 필수, 메일 묶음)
    want = [("EX-DRAFT-EXPIRED", "즉시", "보통", {"기안자"}, True, False, False, "단독"),
            ("EX-DRAFT-CANCELED", "즉시", "높음", {"기안자", "보안감사"}, True, True, True, "단독"),
            ("EX-OPEN-DENIED", "즉시", "높음", {"기안자", "보안감사"}, True, True, True, "단독"),
            ("EX-OPEN-BURST", "즉시", "높음", {"보안감사"}, True, True, True, "단독"),
            ("EX-SUBMIT-REJECTED", "즉시", "높음", {"기안자", "결재자", "협조자", "결재관리자"}, True, True, True, "단독"),
            ("EX-CONFIRM-FAIL", "즉시", "높음", {"결재관리자", "시스템관리자"}, True, True, False, "단독"),
            ("EX-CONFIRM-CANCEL", "즉시", "보통", {"결재관리자", "보안감사"}, True, False, False, "단독"),
            ("EX-MAP-MISMATCH", "즉시", "높음", {"결재관리자", "시스템관리자"}, True, True, False, "단독"),
            ("EX-DAILY-CHECK", "일일", "보통", {"결재관리자", "시스템관리자"}, True, True, False, "일일 알림 메일")]
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.rule_cd.like("EX-%")))}
        assert len(rules) == 9
        for cd, timing, imp, roles, scr, mail, must, grp in want:
            r = rules[cd]
            assert (code_name(r.timing), code_name(r.importance), bool(r.screen_yn), bool(r.mail_yn), bool(r.mandatory_yn),
                    code_name(r.mail_group), r.owner_doc) == (timing, imp, scr, mail, must, grp, "04"), cd
            got = {code_name(x.role_cd) for x in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == r.rule_seq))}
            assert got == roles, cd
            assert "토큰" not in (r.link_tpl or "") and "{token}" not in r.card_title_tpl + (r.card_head_tpl or "")
        for cd in ("EX-CONFIRM-FAIL", "EX-CONFIRM-CANCEL", "EX-MAP-MISMATCH", "EX-DAILY-CHECK"):
            assert "doc_title" not in rules[cd].card_head_tpl + rules[cd].card_lines + rules[cd].card_title_tpl  # 시스템관리자는 문서 제목을 보지 않는다


def test_35_registrations(db):  # 3.5절: 예약 작업 EX.DRAFT.EXPIRE(간격 5분)·EX.DAILY(매일 07:20), 채번 EX_DRAFT_NO
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "EX.DRAFT.EXPIRE")).one()
        assert j.interval_min == 5 and j.use_yn and s.scalars(select(SyJob).where(SyJob.task_name == "EX.DAILY")).one().run_time.hour == 7
        from datetime import date

        assert next_no("EX_DRAFT_NO", date(2026, 11, 18), session=s) == "EX20261118-0001"  # 4.10 견본
