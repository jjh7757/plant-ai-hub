"""엑셀 다운로드 검사 (01 7.4절)와 `require_project`. 처리 함수는 직접, 주소는 시험용 화면으로 부른다."""

from __future__ import annotations

import hashlib
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Forbidden
from plant_common.screen import F, Sheet, screen

from pms.modules.sy.access import check_excel_download, finish_excel_download
from pms.modules.sy.models import NtItem, SyDownloadLog
from pms.modules.sy.seed.s120_menus import grant_menu
from pms.screenbase import PmsScreen, require_project

from ..testscreens import add_test_menus
from .test_access import mk_project, mk_team

_COLS = [F("pjt_seq", "프로젝트", "int"), F("name", "이름")]


def _sheet():
    return [Sheet(id="s1", label="목록", key=["pjt_seq"], columns=list(_COLS), editable=False, row_add=False, row_delete=False)]


@screen("T9-X1")
class ProjectRows(PmsScreen):
    """시험 프로젝트 목록. 걸러 내지 않고 `RIDS`의 모든 프로젝트를 준다(엑셀 검사가 거르는지 보려고)."""

    module = "sy"
    menu_cd = "TST01"
    name = "시험 엑셀"
    kind = "조회"
    sheets = _sheet()
    RIDS: list = []

    def query(self, ctx, cond, key):
        rows = [{"pjt_seq": p, "name": f"행{p}"} for p in self.RIDS]
        return {"head": None, "sheets": {"s1": {"rows": rows}}}


@screen("T9-X2")
class AlwaysLogged(PmsScreen):
    module = "sy"
    menu_cd = "TST01"
    name = "시험 엑셀 기록"
    kind = "조회"
    excel_always_log = True
    excel_pjt_field = None
    sheets = _sheet()

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {"s1": {"rows": [{"pjt_seq": 1, "name": "참조 칸일 뿐"}, {"pjt_seq": 2, "name": "b"}]}}}


@screen("T9-X3")
class NoProjectRows(PmsScreen):
    module = "sy"
    menu_cd = "TST01"
    name = "시험 엑셀 비프로젝트"
    kind = "조회"
    sheets = [Sheet(id="s1", label="목록", key=["n"], columns=[F("n", "번호", "int")], editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx, cond, key):
        return {"head": None, "sheets": {"s1": {"rows": [{"n": 1}, {"n": 2}]}}}


@pytest.fixture()
def menus(db):
    with db() as s:
        add_test_menus(s)
        for g in ("PMO", "EXEC", "PM", "PARTNER", "AUDIT"):
            grant_menu(s, g, "TST01")


def _dl(db) -> list[SyDownloadLog]:
    with db() as s:
        return list(s.scalars(select(SyDownloadLog).order_by(SyDownloadLog.dl_seq)))


def _call(db, user, pjts, reason=None, **kw):
    with db() as s:
        out = check_excel_download(s, user, "TST01", pjts, reason, **kw)
    return out


# ---------------------------------------------------------------- 표의 줄마다 (check_excel_download)


def test_public_and_internal_are_allowed_without_reason_or_log(db, make_user):  # 01 7.4 표 1줄
    u = make_user("ex1", ["GENERAL"])
    with db() as s:
        a, b = mk_project(s, "EX-1", "공개"), mk_project(s, "EX-2", "사내")
        mk_team(s, a, u, "팀원")
        mk_team(s, b, u, "팀원")
    out = _call(db, u, [a, a, b])
    assert out["result"] == "허용" and out["dl_seq"] is None and out["header_line"] is None
    assert set(out["allowed_pjt_seqs"]) == {a, b} and out["row_count"] == 3
    assert _dl(db) == []


def test_secret_needs_pm_pmo_pl_or_group_and_a_reason(db, make_user):  # 01 7.4 표 2줄
    pm, pl, member, pmo_user, exec_user = (make_user(n, g) for n, g in
                                           [("ex2", ["PM"]), ("ex3", ["GENERAL"]), ("ex4", ["GENERAL"]), ("ex5", ["GENERAL"]),
                                            ("ex6", ["EXEC"])])
    with db() as s:
        p = mk_project(s, "EX-3", "대외비")
        mk_team(s, p, pm, "PM")
        mk_team(s, p, pl, "PL")
        mk_team(s, p, member, "팀원")
        mk_team(s, p, pmo_user, "PMO")
    # 사유 없이: 사유필요(기록하지 않는다)
    for who in (pm, pl, pmo_user):
        out = _call(db, who, [p])
        assert out["result"] == "사유필요" and out["dl_seq"] is None
        assert out["secret_projects"][0]["pjt_no"] == "EX-3" and out["min_reason"] == 10
    assert _dl(db) == []
    # 사유가 짧으면 사유필요
    assert _call(db, pm, [p], "짧은 사유")["result"] == "사유필요"
    # PM·PL·PMO 역할이면 허용, 기록·첫 줄
    for who in (pm, pl, pmo_user):
        out = _call(db, who, [p], "감사 대응 자료 제출 건입니다", row_count=1)
        assert out["result"] == "허용" and out["dl_seq"] and out["header_line"].startswith("[대외비]")
    # 팀원 역할만: 거부(대외비 이상 행이 있었으니 기록)
    out = _call(db, member, [p], "감사 대응 자료 제출 건입니다")
    assert out["result"] == "거부" and out["allowed_pjt_seqs"] == [] and out["excluded"] == [p]
    assert code_name(_dl(db)[-1].result_cd) == "거부" and _dl(db)[-1].deny_reason
    # 그룹의 `대외비 엑셀 허용`: 전사 범위 EXEC는 역할이 없어도 허용
    out = _call(db, exec_user, [p], "임원 보고 자료 확인용입니다")
    assert out["result"] == "허용"


def test_secret_partner_is_always_denied(db, make_user):  # 01 7.4 표: 협력업체가 아니고
    partner = make_user("ex7", ["PARTNER"], kind="협력업체")
    with db() as s:
        p = mk_project(s, "EX-4", "대외비")
        mk_team(s, p, partner, "협력업체", "PM")  # 역할이 있어도 협력업체 계정이다
    out = _call(db, partner, [p], "협력업체가 내려받기 시도")
    assert out["result"] == "거부"


def test_controlled_only_pm_with_reason_logs_and_alerts_audit_group(db, make_user):  # 01 7.4 표 3줄
    pm, pmo_member, auditor = make_user("ex8", ["PM"]), make_user("ex9", ["PMO"]), make_user("ex10", ["AUDIT"])
    with db() as s:
        p = mk_project(s, "EX-5", "통제기술")
        mk_team(s, p, pm, "PM")
        mk_team(s, p, pmo_member, "PMO", "PL")
    assert _call(db, pmo_member, [p], "PL과 PMO는 안 된다는 것 확인")["result"] == "거부"
    assert _call(db, pm, [p])["result"] == "사유필요"
    out = _call(db, pm, [p], "발주처 제출용 도면 목록 확인", row_count=1)
    assert out["result"] == "허용" and out["header_line"].startswith("[통제기술]")
    with db() as s:
        log = s.get(SyDownloadLog, out["dl_seq"])
        assert code_name(log.max_grade_cd) == "통제기술" and log.pjt_list == str(p) and log.reason
        alerts = list(s.scalars(select(NtItem).where(NtItem.recipient_seq == auditor)))
        assert len(alerts) == 1 and "EX-5" in alerts[0].message  # SY-SECRET-DOWNLOAD(보안감사 그룹)
        assert not list(s.scalars(select(NtItem).where(NtItem.recipient_seq == pm)))


def test_mixed_projects_are_judged_one_by_one(db, make_user):  # 01 7.4 "프로젝트마다 판정, n행 빠짐"
    u = make_user("ex11", ["GENERAL"])
    with db() as s:
        pub = mk_project(s, "EX-6", "공개")
        mine = mk_project(s, "EX-7", "대외비")
        theirs = mk_project(s, "EX-8", "대외비")
        hidden = mk_project(s, "EX-9", "사내")  # 보이지 않는 프로젝트의 행은 빠진다
        for p in (pub, mine):
            mk_team(s, p, u, "PM")
        mk_team(s, theirs, u, "팀원")
    pj = [pub, mine, mine, theirs, theirs, theirs, hidden]
    out = _call(db, u, pj, "자료 정리를 위한 내려받기입니다")
    assert out["result"] == "일부허용"
    assert set(out["allowed_pjt_seqs"]) == {pub, mine} and set(out["excluded"]) == {theirs, hidden}
    assert out["excluded_rows"] == 4 and out["row_count"] == 3
    log = _dl(db)[-1]
    assert code_name(log.result_cd) == "일부허용" and log.excluded_rows == 4 and log.row_count == 3
    assert set(log.pjt_list.split(",")) == {str(mine), str(theirs)}  # 대외비 이상 프로젝트만 적는다


def test_all_excluded_is_denied_but_only_public_exclusion_is_not_logged(db, make_user):  # 01 7.4 "모두 빠지면 거부"
    u = make_user("ex12", ["GENERAL"])
    with db() as s:
        a, b = mk_project(s, "EX-10", "사내"), mk_project(s, "EX-11", "사내")
    out = _call(db, u, [a, b])
    assert out["result"] == "거부" and out["row_count"] == 0
    assert _dl(db) == []  # 대외비 이상 행이 없었으니 기록하지 않는다


def test_secret_rows_excluded_leaves_public_rows_without_reason(db, make_user):  # 일부허용인데 사유가 필요 없는 경우
    u = make_user("ex13", ["GENERAL"])
    with db() as s:
        pub, secret = mk_project(s, "EX-12", "공개"), mk_project(s, "EX-13", "대외비")
        mk_team(s, pub, u, "팀원")
        mk_team(s, secret, u, "팀원")
    out = _call(db, u, [pub, secret])
    assert out["result"] == "일부허용" and out["allowed_pjt_seqs"] == [pub]
    assert _dl(db)[-1].excluded_rows == 1  # 대외비 행이 있었으니 기록


def test_rows_without_project_are_public(db, make_user):  # 01 7.4 끝: 프로젝트에 속하지 않는 목록은 등급 공개
    u = make_user("ex14", ["GENERAL"])
    out = _call(db, u, [None, None], row_count=2)
    assert out["result"] == "허용" and out["row_count"] == 2 and _dl(db) == []


def test_always_log_records_even_public_downloads(db, make_user):  # 01 7.4 끝: 감사 기록·사용자 관리
    u = make_user("ex15", ["GENERAL"])
    out = _call(db, u, [], row_count=5, always_log=True)
    assert out["result"] == "허용" and out["dl_seq"]
    log = _dl(db)[-1]
    assert code_name(log.max_grade_cd) == "공개" and log.menu_cd == "TST01" and log.row_count == 5 and log.act_dept_seq is None


def test_finish_excel_download_fills_hash_and_row_count(db, make_user):  # 01 7.4 "파일의 SHA-256을 기록"
    u = make_user("ex16", ["GENERAL"])
    out = _call(db, u, [], row_count=5, always_log=True)
    with db() as s:
        finish_excel_download(s, out["dl_seq"], "a" * 64, 4)
        finish_excel_download(s, None, "b" * 64, 1)  # 기록이 없으면 아무 일도 없다
    log = _dl(db)[-1]
    assert log.file_hash == "a" * 64 and log.row_count == 4


def test_reason_min_length_follows_config(db, make_user):
    from pms.modules.sy.services import set_config

    u = make_user("ex17", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "EX-14", "대외비")
        mk_team(s, p, u, "PM")
        set_config("01.excel.secret_reason_min", 20, session=s)
    assert _call(db, u, [p], "열 글자가 넘는 사유입니다만")["result"] == "사유필요"
    assert _call(db, u, [p], "스무 글자가 훨씬 넘는 아주 긴 사유를 적었습니다")["result"] == "허용"


# ---------------------------------------------------------------- 엑셀 주소


def _book(resp) -> list[list[list]]:
    wb = load_workbook(io.BytesIO(resp.content))
    return [[[c.value for c in row] for row in ws.iter_rows()] for ws in wb.worksheets]


def test_excel_url_reason_flow_logs_hash_and_header_line(db, make_user, login_as, menus):  # 01 7.4, 5.0 확인 창
    u = make_user("ey1", ["GENERAL"], name="김감사")
    with db() as s:
        pub, secret = mk_project(s, "EY-1", "공개"), mk_project(s, "EY-2", "대외비")
        mk_team(s, pub, u, "팀원")
        mk_team(s, secret, u, "PM")
    ProjectRows.RIDS = [pub, secret]
    c = login_as("ey1")
    r = c.get("/api/v1/pms/sy/T9-X1/excel")
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["code"] == "reason_required" and body["row_count"] == 2 and body["excluded_rows"] == 0
    assert body["secret_projects"][0]["pjt_no"] == "EY-2" and body["secret_projects"][0]["grade"] == "대외비"
    assert body["min_reason"] == 10
    assert _dl(db) == []  # 확인 창을 띄우는 409는 기록하지 않는다
    r = c.get("/api/v1/pms/sy/T9-X1/excel", params={"_reason": "짧다"})
    assert r.status_code == 409
    r = c.get("/api/v1/pms/sy/T9-X1/excel", params={"_reason": "감사 대응 자료 제출용 내려받기"})
    assert r.status_code == 200, r.text
    sheet = _book(r)[0]
    assert sheet[0][0].startswith("[대외비] ey1 김감사 ")  # 첫 줄: 등급, 사번, 이름, 일시
    assert [row[0] for row in sheet[2:]] == [pub, secret]
    log = _dl(db)[-1]
    assert log.file_hash == hashlib.sha256(r.content).hexdigest() and log.row_count == 2
    assert code_name(log.result_cd) == "허용" and log.reason == "감사 대응 자료 제출용 내려받기"
    assert log.menu_cd == "TST01"


def test_excel_url_reason_may_ride_in_cond_json(db, make_user, login_as, menus):  # `_reason` 약속: cond JSON 안에서도
    import json

    u = make_user("ey2", ["GENERAL"])
    with db() as s:
        secret = mk_project(s, "EY-3", "대외비")
        mk_team(s, secret, u, "PM")
    ProjectRows.RIDS = [secret]
    c = login_as("ey2")
    r = c.get("/api/v1/pms/sy/T9-X1/excel", params={"cond": json.dumps({"_reason": "이 사유는 충분히 길게 적었습니다"})})
    assert r.status_code == 200, r.text


def test_excel_url_partial_keeps_only_allowed_projects(db, make_user, login_as, menus):  # 일부허용
    u = make_user("ey3", ["GENERAL"])
    with db() as s:
        pub, others = mk_project(s, "EY-4", "공개"), mk_project(s, "EY-5", "통제기술")
        mk_team(s, pub, u, "팀원")
    ProjectRows.RIDS = [pub, others]
    c = login_as("ey3")
    r = c.get("/api/v1/pms/sy/T9-X1/excel")
    assert r.status_code == 200
    rows = _book(r)[0]
    assert [row[0] for row in rows[1:]] == [pub] and "[" not in str(rows[0][0])  # 공개만 나가면 첫 줄 문구가 없다
    log = _dl(db)[-1]
    assert code_name(log.result_cd) == "일부허용" and log.excluded_rows == 1


def test_excel_url_denied_is_403_and_logged(db, make_user, login_as, menus):  # 거부도 기록
    u = make_user("ey4", ["GENERAL"])
    with db() as s:
        secret = mk_project(s, "EY-6", "대외비")
        mk_team(s, secret, u, "팀원")
    ProjectRows.RIDS = [secret]
    c = login_as("ey4")
    r = c.get("/api/v1/pms/sy/T9-X1/excel", params={"_reason": "사유는 충분히 길지만 권한이 없다"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    log = _dl(db)[-1]
    assert code_name(log.result_cd) == "거부" and log.row_count == 0 and log.excluded_rows == 1 and log.file_hash is None


def test_excel_url_controlled_download_alerts_auditor(db, make_user, login_as, menus):
    pm, auditor = make_user("ey5", ["PM"]), make_user("ey6", ["AUDIT"])
    with db() as s:
        p = mk_project(s, "EY-7", "통제기술")
        mk_team(s, p, pm, "PM")
    ProjectRows.RIDS = [p]
    c = login_as("ey5")
    r = c.get("/api/v1/pms/sy/T9-X1/excel", params={"_reason": "발주처 감사 제출용 도면 목록입니다"})
    assert r.status_code == 200 and _book(r)[0][0][0].startswith("[통제기술]")
    with db() as s:
        assert len(list(s.scalars(select(NtItem).where(NtItem.recipient_seq == auditor)))) == 1


def test_excel_url_always_log_screen_and_non_project_screen(db, make_user, login_as, menus):  # 7.4 끝
    u = make_user("ey7", ["GENERAL"])
    c = login_as("ey7")
    assert c.get("/api/v1/pms/sy/T9-X3/excel").status_code == 200
    assert _dl(db) == []  # 프로젝트에 속하지 않는 목록은 공개로 보고 기록하지 않는다
    r = c.get("/api/v1/pms/sy/T9-X2/excel")  # 프로젝트 칸이 아니라고 선언한 화면은 pjt_seq를 프로젝트로 읽지 않는다
    assert r.status_code == 200
    log = _dl(db)[-1]
    assert log.row_count == 2 and code_name(log.max_grade_cd) == "공개" and log.file_hash == hashlib.sha256(r.content).hexdigest()


def test_excel_url_needs_screen_permission(db, make_user, login_as, menus):
    make_user("ey8", ["SYSADMIN"])  # TST01 권한이 없는 그룹
    c = login_as("ey8")
    assert c.get("/api/v1/pms/sy/T9-X3/excel").status_code == 403


# ---------------------------------------------------------------- require_project


class _Ctx:
    def __init__(self, s, user_seq):
        self.session = s

        class _U:
            pass

        self.user = _U()
        self.user.user_seq = user_seq


def test_require_project(db, make_user):  # 구현 안내 2절 · 01 7.2·8.3절
    u = make_user("rp1", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "RQ-1")
        mk_team(s, p, u, "팀원")
        ctx = _Ctx(s, u)
        acc = require_project(ctx, p)
        assert acc["visible"] and acc["roles"] == ["팀원"] and acc["reason"] == "참여"
        assert require_project(ctx, p, "WK_ACTUAL")["visible"]
        with pytest.raises(Forbidden):
            require_project(ctx, p, "PJ_EDIT")  # 볼 수는 있어도 그 동작은 못 한다
        other = mk_project(s, "RQ-2")
        with pytest.raises(Forbidden):
            require_project(ctx, other)
        with pytest.raises(Forbidden):
            require_project(ctx, None)
        # PmsScreen의 메서드로도 쓸 수 있다
        assert ProjectRows().require_project(ctx, p)["reason"] == "참여"
