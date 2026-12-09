"""02-12 히스토리 (02 5.4절, 7.15절): 조회조건(기간 기본 30일·구분·처리자·작업·경로·묶음), 열, 묶음 Jump, [변경비교로 보기], 읽기 전용, 접근."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.screen import REGISTRY

from pms.modules.pj.models import PjHistory, PjProject, WbSnapshot
from pms.modules.sy.models import SyUser
from pms.modules.pj.screens.s0212 import prev_snapshot

from .screenkit import join, mkproj, query, rows, url

P = "02-12"


def line(s, pjt_seq, kind, item, *, at=None, batch=1, by, path="화면", label=None, before=None, after=None, snap=None, src=None):
    h = PjHistory(pjt_seq=pjt_seq, batch_no=batch, hist_at=at or clock.now(), kind_cd=code("2010", kind, session=s), task_label=label, item_name=item,
                  before_val=before, after_val=after, by_user_seq=by, path_cd=path, snap_seq=snap, src_kind=src)
    s.add(h)
    s.flush()
    return h


@pytest.fixture()
def hs(db, make_user):
    pm = make_user("s6pm", ["PM"], name="김도윤")
    mem = make_user("s6mem", ["GENERAL"], name="팀원이")
    out = make_user("s6out", ["GENERAL"])
    with db() as s:
        p = mkproj(s, "TS6-001", pm=pm)
        join(s, p, mem, "팀원")
        sysu = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "SYSTEM-ERP")).one()
        now = clock.now()
        snap1 = WbSnapshot(pjt_seq=p.pjt_seq, snap_at=now - timedelta(days=3), snap_by=pm, trigger_cd=code("2009", "편집 저장", session=s), task_count=3)
        snap2 = WbSnapshot(pjt_seq=p.pjt_seq, snap_at=now - timedelta(days=2), snap_by=pm, trigger_cd=code("2009", "편집 저장", session=s), task_count=4)
        s.add_all([snap1, snap2])
        s.flush()
        line(s, p.pjt_seq, "프로젝트 정보", "계획기간(ERP)", at=now - timedelta(days=90), batch=1, by=sysu, path="연동", before="a", after="b")  # 90일 전
        line(s, p.pjt_seq, "작업", "작업명", at=now - timedelta(days=3), batch=2, by=pm, label="1.1 설계 검토", before="가", after="나", snap=snap1.snap_seq)
        line(s, p.pjt_seq, "작업", "계획완료", at=now - timedelta(days=3), batch=2, by=pm, label="1.2 도면 승인", before="2027-01-10", after="2027-01-15", snap=snap1.snap_seq)
        line(s, p.pjt_seq, "작업", "행 추가", at=now - timedelta(days=2), batch=3, by=pm, label="1.3 신규", after="신규", snap=snap2.snap_seq)
        line(s, p.pjt_seq, "실적 반영", "완료율", at=now - timedelta(days=1), batch=4, by=mem, path="처리", label="1.1 설계 검토", before="0", after="50", src="승인")
        line(s, p.pjt_seq, "연동", "차수 변경 반영", at=now - timedelta(hours=5), batch=5, by=sysu, path="연동", after="차수 01")
        line(s, p.pjt_seq, "상태", "프로젝트 상태", at=now - timedelta(hours=1), batch=6, by=sysu, path="배치", before="시작전", after="진행중")
        return {"pjt": p.pjt_seq, "pm": pm, "mem": mem, "out": out, "sys": sysu, "snap1": snap1.snap_seq, "snap2": snap2.snap_seq}


def test_def_conditions_columns_and_read_only(login_as, hs):
    """# 02 5.4 02-12: 조회조건 기간·구분(여럿)·처리자·작업·경로, 표 열 일시·구분·대상·항목·변경 전·변경 후·처리자·경로·묶음. 읽기 전용(저장 버튼·저장 API 없음)."""
    c = login_as("s6pm")
    d = c.get(url(P, "def")).json()["def"]
    assert d["menu_cd"] == "PIN15" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [(f["label"], f["type"]) for f in d["cond"]] == [("프로젝트", "help"), ("기간", "date"), ("기간", "date"), ("구분", "multi"), ("처리자", "help"), ("작업", "text"), ("경로", "select")]
    assert d["cond"][0]["required"] and d["cond"][0]["help"] == "pjt" and d["cond"][3]["major"] == "2010"
    assert [o["value"] for o in d["cond"][6]["options"]] == ["화면", "연동", "배치", "처리"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["일시", "구분", "대상", "항목", "변경 전", "변경 후", "처리자", "경로", "묶음"]
    assert c.post(url(P, "save"), json={"head": None, "sheets": {}}).status_code == 403  # 기록은 고칠 수 없다
    assert c.post(url(P, "delete"), json={"key": {"hist_seq": 1}}).status_code == 403


def test_default_last_30_days_newest_first_and_explicit_period(login_as, hs):
    """# 02 5.4 기간(기본 최근 30일): 기간을 비우면 90일 전 줄은 빠진다. 최신이 먼저. 기간을 주면 그 날들의 줄만."""
    c = login_as("s6pm")
    rs = rows(query(c, P, {"pjt_seq": hs["pjt"]}))
    assert [r["item_name"] for r in rs][:4] == ["프로젝트 상태", "차수 변경 반영", "완료율", "행 추가"]
    assert len(rs) == 6 and "계획기간(ERP)" not in [r["item_name"] for r in rs]
    d90 = (date.today() - timedelta(days=95)).isoformat()
    rs = rows(query(c, P, {"pjt_seq": hs["pjt"], "hist_from": d90}))
    assert len(rs) == 7 and rs[-1]["item_name"] == "계획기간(ERP)"
    day = (clock.now() - timedelta(days=2)).date().isoformat()
    rs = rows(query(c, P, {"pjt_seq": hs["pjt"], "hist_from": day, "hist_to": day}))
    assert [r["item_name"] for r in rs] == ["행 추가"]
    r0 = rows(query(c, P, {"pjt_seq": hs["pjt"]}))[0]
    assert (r0["kind_cd"], r0["by_name"], r0["path_cd"], r0["batch_no"], r0["before_val"], r0["after_val"]) == (code("2010", "상태"), "시스템(ERP)", "배치", 6, "시작전", "진행중")


def test_filters_kind_user_task_path_and_batch(login_as, hs):
    """# 02 5.4 조회조건: 구분(여럿 선택), 처리자, 작업(대상 `ID 작업명` 일부), 경로, 묶음 번호."""
    c = login_as("s6pm")
    base = {"pjt_seq": hs["pjt"]}
    got = lambda **cond: [r["item_name"] for r in rows(query(c, P, {**base, **cond}))]  # noqa: E731
    assert sorted(got(kind_cd=f"{code('2010', '작업')},{code('2010', '상태')}")) == sorted(["작업명", "계획완료", "행 추가", "프로젝트 상태"])
    assert got(kind_cd=code("2010", "실적 반영")) == ["완료율"]
    assert sorted(got(by_user_seq=hs["pm"])) == ["계획완료", "작업명", "행 추가"]
    assert got(by_user_seq=hs["mem"]) == ["완료율"]
    assert sorted(got(task_q="설계")) == ["완료율", "작업명"]  # 대상 이름 일부
    assert got(task_q="도면") == ["계획완료"]
    assert sorted(got(path_cd="연동")) == ["차수 변경 반영"] and got(path_cd="처리") == ["완료율"] and got(path_cd="배치") == ["프로젝트 상태"]
    assert sorted(got(batch_no=2)) == ["계획완료", "작업명"]  # 묶음 번호: 그 저장으로 바뀐 줄만(기간 기본값은 적용하지 않는다)
    assert got(batch_no=1) == ["계획기간(ERP)"]  # 90일 전 묶음도 번호를 주면 나온다


def test_batch_jump_and_compare_jump(db, login_as, hs):
    """# 02 5.4 묶음 번호를 누르면 그 저장으로 바뀐 줄만 걸러지고(Jump → `{cond: {pjt_seq, batch_no}}`), 그 저장의 스냅샷이 있으면 [변경비교로 보기](02-11, 바로 앞 스냅샷과 비교)가 나온다."""
    c = login_as("s6pm")
    r = c.post(url(P, "jump/by_batch"), json={"rows": [{"pjt_seq": hs["pjt"], "batch_no": 2}]})
    assert r.status_code == 200 and r.json() == {"program_id": "02-12", "cond": {"pjt_seq": hs["pjt"], "batch_no": 2}}
    assert c.post(url(P, "jump/by_batch"), json={"rows": []}).status_code == 422
    scr = REGISTRY[P]
    assert [j.id for j in scr.jumps] == ["by_batch", "compare"] and scr.jumps[1].target == "02-11" and scr.sheets[0].dblclick_jump == "by_batch"
    rs = {r["item_name"]: r for r in rows(query(c, P, {"pjt_seq": hs["pjt"]}))}
    assert rs["행 추가"]["snap_seq"] == hs["snap2"] and rs["프로젝트 상태"]["snap_seq"] is None
    with db() as s:
        ctx = SimpleNamespace(session=s, user=SimpleNamespace(user_seq=hs["pm"]))
        # 두 번째 스냅샷의 묶음 → 바로 앞(첫 번째) 스냅샷과 비교
        out = scr.jump_compare(ctx, [{"pjt_seq": hs["pjt"], "snap_seq": hs["snap2"], "batch_no": 3}])
        assert out == {"program_id": "02-11", "cond": {"pjt_seq": hs["pjt"], "base_snap_seq": hs["snap2"], "compare_snap_seq": hs["snap1"]}}
        # snap_seq가 비어 있어도 같은 묶음의 스냅샷을 찾는다
        assert scr.jump_compare(ctx, [{"pjt_seq": hs["pjt"], "batch_no": 3}])["cond"]["base_snap_seq"] == hs["snap2"]
        with pytest.raises(Conflict):  # 첫 스냅샷은 앞이 없다
            scr.jump_compare(ctx, [{"pjt_seq": hs["pjt"], "snap_seq": hs["snap1"], "batch_no": 2}])
        with pytest.raises(Conflict):  # 스냅샷 없는 묶음
            scr.jump_compare(ctx, [{"pjt_seq": hs["pjt"], "batch_no": 6}])
        with pytest.raises(Invalid):
            scr.jump_compare(ctx, [])
        assert prev_snapshot(s, hs["pjt"], hs["snap2"]) == hs["snap1"] and prev_snapshot(s, hs["pjt"], hs["snap1"]) is None


def test_access_member_ok_outsider_and_partner_forbidden_and_excel(db, login_as, hs, make_user):
    """# 02 8.2 `PJ_VIEW`: 참여자는 본다. 못 보는 프로젝트는 403. # 01 8.3 협력업체는 요약정보·작업만이라 히스토리는 403. 엑셀 다운로드는 01 검사를 거친다."""
    assert query(login_as("s6mem"), P, {"pjt_seq": hs["pjt"]}).status_code == 200
    assert query(login_as("s6out"), P, {"pjt_seq": hs["pjt"]}).status_code == 403
    partner = make_user("s6par", ["PARTNER"], kind="협력업체")
    with db() as s:
        join(s, s.get(PjProject, hs["pjt"]), partner, "협력업체")
    assert query(login_as("s6par"), P, {"pjt_seq": hs["pjt"]}).status_code == 403
    assert query(login_as("s6pm"), P, {}).status_code == 422  # 프로젝트는 필수 조건
    c = login_as("s6pm")
    r = c.get(url(P, "excel"), params={"pjt_seq": hs["pjt"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    with db() as s:
        s.get(PjProject, hs["pjt"]).sec_grade_cd = code("1008", "대외비", session=s)
    r = c.get(url(P, "excel"), params={"pjt_seq": hs["pjt"]})
    assert r.status_code in (403, 409)  # 대외비 이상은 사유 또는 권한이 필요하다(01 7.4절)
