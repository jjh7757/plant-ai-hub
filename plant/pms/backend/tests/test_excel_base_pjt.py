"""엑셀 다운로드 검사(01 7.4절)가 시트 행에 프로젝트 칸이 없는 화면에서도 걸리는가 (권한 점검 지적).

프로젝트 화면과 상세 창은 프로젝트가 머리나 조회조건에만 있고 시트 행에는 없다. 예전에는 그런 행을 "프로젝트 없는 행"(등급 공개)으로
봐서 대외비 프로젝트도 사유·기록 없이 나갔다. 지금은 머리 → 조회조건의 프로젝트로 판정한다(`pms/screenbase.py` `_excel_base_pjt`).
"""

from __future__ import annotations

import io

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code_name

from pms.modules.sy.models import SyDownloadLog
from pms.screenbase import _excel_base_pjt

from .sy.test_access import mk_project, mk_team

REASON = "감사 대응 자료 제출용 내려받기"


def _logs(db, user_seq: int) -> list[SyDownloadLog]:
    with db() as s:
        return list(s.scalars(select(SyDownloadLog).where(SyDownloadLog.user_seq == user_seq).order_by(SyDownloadLog.dl_seq)))


def _first_cells(resp) -> list[str]:
    wb = load_workbook(io.BytesIO(resp.content))
    return [str(ws.cell(row=1, column=1).value or "") for ws in wb.worksheets]


def test_base_project_comes_from_head_then_cond():
    assert _excel_base_pjt("pjt_seq", {"head": {"pjt_seq": 7}}, {"pjt_seq": 9}) == 7
    assert _excel_base_pjt("pjt_seq", {"head": {}}, {"pjt_seq": "9"}) == 9
    assert _excel_base_pjt("pjt_seq", {}, {}) is None
    assert _excel_base_pjt(None, {"head": {"pjt_seq": 7}}, {"pjt_seq": 9}) is None  # 프로젝트 칸이 아니라고 선언한 화면


def test_project_screen_with_cond_only_needs_reason_and_logs(db, make_user, login_as):  # 02-05: 시트 행에 pjt_seq가 없다
    pm = make_user("xb1", ["PM"])
    with db() as s:
        p = mk_project(s, "XB-1", "대외비")
        mk_team(s, p, pm, "PM")
    c = login_as("xb1")
    url = "/api/v1/pms/pj/02-05/excel"
    r = c.get(url, params={"pjt_seq": p})
    assert r.status_code == 409 and r.json()["code"] == "reason_required"  # 예전에는 사유 없이 200이었다
    r = c.get(url, params={"pjt_seq": p, "_reason": REASON})
    assert r.status_code == 200
    assert all(x.startswith("[대외비]") for x in _first_cells(r))
    log = _logs(db, pm)[-1]
    assert code_name(log.result_cd) == "허용" and log.reason == REASON and log.file_hash


def test_head_screen_denies_member_without_secret_excel_right(db, make_user, login_as):  # 02-03: 프로젝트가 머리에만 있다
    pm, member = make_user("xb2", ["PM"]), make_user("xb3", ["PM"])
    with db() as s:
        p = mk_project(s, "XB-2", "대외비")
        mk_team(s, p, pm, "PM")
        mk_team(s, p, member, "팀원")  # 대외비 엑셀은 PM·PMO·PL이거나 허용 그룹이어야 한다
    url = "/api/v1/pms/pj/02-03/excel"
    r = login_as("xb3").get(url, params={"pjt_seq": p, "_reason": REASON})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    log = _logs(db, member)[-1]
    assert code_name(log.result_cd) == "거부" and log.file_hash is None
    r = login_as("xb2").get(url, params={"pjt_seq": p, "_reason": REASON})
    assert r.status_code == 200 and _first_cells(r)[0].startswith("[대외비]")


def test_internal_project_still_downloads_without_reason(db, make_user, login_as):  # 사내 등급은 그대로다
    pm = make_user("xb4", ["PM"])
    with db() as s:
        p = mk_project(s, "XB-3", "사내")
        mk_team(s, p, pm, "PM")
    r = login_as("xb4").get("/api/v1/pms/pj/02-05/excel", params={"pjt_seq": p})
    assert r.status_code == 200 and not any(x.startswith("[") for x in _first_cells(r))
