"""05 권한 점검(보안 검토 지적) 시험. 이름이나 주석의 "권한 점검 N"은 지적 번호다. 막힌 요청과 정상 요청을 둘 다 본다.

3 통합 검색 `모듈`의 동작 권한, 5 05-04 `link`의 권한 검사 순서, 7 코드도움의 동작 권한.
"""

import json

import pytest
from sqlalchemy import select

from pms.modules.mf import services as mf
from pms.modules.mf.models import MfNcr
from pms.modules.pj.models import PjProject

from ..gr.grkit import join
from .mfkit import insp_row, ncr_row, post

P4 = "/api/v1/pms/mf/05-04"
NCR_NO = "NCR-2027-9931"  # `ncr_row`의 기본 번호


@pytest.fixture()
def par(db, make_user, mfw):
    """프로젝트 `MFW-1`에 참여한 협력업체(프로젝트는 보이지만 `MF_VIEW`·`IS_VIEW`가 없다)."""
    uid = make_user("mfpar", ["PARTNER"], kind="협력업체")
    with db() as s:
        join(s, s.get(PjProject, mfw["pjt"]), uid, "협력업체")
    return uid


def test_perm3_module_search_needs_mf_view(db, mfw, par):
    """권한 점검 3: 프로젝트가 보여도 `MF_VIEW`가 없는 협력업체는 통합 검색에서 모듈 이름을 읽지 못한다. 팀원·PM은 그대로 찾는다."""
    with db() as s:
        assert mf.search_modules(s, query="고압", user_seq=par) == []
        assert len(mf.search_modules(s, query="고압", user_seq=mfw["pm"])) == 1
        assert len(mf.search_modules(s, query="고압", user_seq=mfw["dev"])) == 1


def test_perm5_ncr_link_checks_project_before_anything_else(client, key, db, mfw, login_as):
    """권한 점검 5: 05-04 `link`는 NCR을 읽은 직후 그 프로젝트의 권한부터 본다. 프로젝트 밖 사람은 어떤 입력이든 403이라 오류 종류로 남의 NCR 소속을 알 수 없다."""
    w = mfw
    post(client, key, "MFW-1", [insp_row(task_key=w["keys"][3], ncr_no=NCR_NO), ncr_row(task_key=None)])
    with db() as s:
        n = s.scalars(select(MfNcr).where(MfNcr.ncr_no == NCR_NO)).one().ncr_seq
    link = lambda c, rows, **p: c.post(f"{P4}/actions/link", json={"rows": rows, "params": p})  # noqa: E731
    out = login_as("mfout")
    assert link(out, [{"ncr_seq": n}], link_task_seq=999999).status_code == 403  # 고치기 전에는 작업이 없다는 422로 NCR이 있다는 것까지 알려 줬다
    assert link(out, [{"ncr_seq": n}], link_task_seq=w["tseq"][3]).status_code == 403
    assert link(out, [{"ncr_seq": 424242}], link_task_seq=w["tseq"][3]).status_code == 422  # 없는 NCR은 그대로
    pm = login_as("mfpm")
    assert link(pm, [{"ncr_seq": n}], link_task_seq=999999).status_code == 422
    ok = link(pm, [{"ncr_seq": n}], link_task_seq=w["tseq"][3])
    assert ok.status_code == 200, ok.text


def test_perm7_codehelps_need_mf_view(mfw, par, login_as):
    """권한 점검 7: 코드도움 `unit`·`mf_task`·`mat_proc_task`·`mat_use_task`는 `visible_projects`에 더해 그 프로젝트의 `MF_VIEW`를 본다. 협력업체는 빈 목록, PM·팀원은 그대로."""
    w = mfw
    help_rows = lambda who, kind, **ctx: login_as(who).get(f"/api/v1/pms/sy/codehelp/{kind}", params={"program_id": "02-01", "ctx": json.dumps(ctx)}).json()["rows"]  # noqa: E731  (협력업체는 화면을 밝혀야 한다)
    ctx = dict(pjt_seq=w["pjt"], all=True)
    for kind in ("unit", "mf_task", "mat_proc_task", "mat_use_task"):
        assert help_rows("mfpar", kind, **ctx) == [], kind
    assert {r["unit_cd"] for r in help_rows("mfpm", "unit", pjt_seq=w["pjt"])} == {"MFW-1-01", "MFW-1-02"}
    assert {r["unit_cd"] for r in help_rows("mfpm", "unit")} >= {"MFW-1-01", "MFW-1-02"}  # 프로젝트를 안 주면 보이는 프로젝트 가운데 권한 있는 것
    assert not {r["unit_cd"] for r in help_rows("mfpar", "unit")} & {"MFW-1-01", "MFW-1-02"}
    assert help_rows("mfpm", "mf_task", **ctx) and help_rows("mfdev", "mf_task", **ctx)
    assert help_rows("mfpm", "mat_use_task", **ctx)
