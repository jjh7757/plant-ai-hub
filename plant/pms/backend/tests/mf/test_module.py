"""05 7.2 모듈: 등록·번호·해제·완료 수·삭제 뒤 정리·검색, 4.5 모듈 표시, 8.3 MF_EDIT."""

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms import pending as pending_mod
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfMat, MfMatLink, MfModule, MfUnit
from pms.modules.pj.models import WbTask
from pms.modules.sy.search import run_search

from ..pj.pjkit import mk, root
from .mfkit import D, unit


def _mod(s, p_seq, name, parent, unit_seq, **kw):
    t = mk(s, p_seq, name, parent, typ="모듈", unit_seq=unit_seq, **kw)
    t.is_leaf = False
    return t


def test_7_2_register_unit_required(db, mfw):
    """# 05 7.2 2: 호기가 비면 거부(reason unit_required, 02가 그대로 보이는 문구). 그 프로젝트의 호기가 아니어도 거부."""
    with db() as s:
        out = mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=1, task_key="K-X", unit_seq=None, task_name="모듈")
        assert out == {"ok": False, "module_seq": None, "module_no": None, "reason": "unit_required",
                       "message": "모듈 작업에는 호기를 지정해야 합니다"}
        assert mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=1, task_key="K-X", unit_seq=99999, task_name="모듈")["reason"] == "unit_not_found"
        assert s.scalars(select(MfModule).where(MfModule.task_key == "K-X")).first() is None


def test_7_2_numbering_per_unit_and_never_reused(db, mfw):
    """# 05 7.2 3·5: 번호는 호기 안에서 가장 큰 순번 + 1(MOD-01…). 지움 표시 행도 세어 지워진 번호를 다시 쓰지 않는다."""
    with db() as s:
        r = s.scalars(select(WbTask).where(WbTask.pjt_seq == mfw["pjt"], WbTask.parent_seq.is_(None))).one()
        st = s.scalars(select(WbTask).where(WbTask.pjt_seq == mfw["pjt"], WbTask.parent_seq == r.task_seq)).first()
        existing = s.get(MfModule, mfw["module_seq"])
        assert existing.module_no == "MOD-01"                      # 2호기의 첫 모듈
        m2 = _mod(s, mfw["pjt"], "[2호기] 중압 모듈", st, mfw["u2"])
        out = mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=m2.task_seq, task_key=m2.task_key, unit_seq=mfw["u2"], task_name=m2.task_name)
        assert out["ok"] and out["module_no"] == "MOD-02"
        m1 = _mod(s, mfw["pjt"], "[1호기] 고압 모듈", st, mfw["u1"])
        assert mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=m1.task_seq, task_key=m1.task_key, unit_seq=mfw["u1"])["module_no"] == "MOD-01"
        assert mf.release_module(s, task_key=m2.task_key) == {"released": True}
        assert mf.release_module(s, task_key=m2.task_key) == {"released": False}   # 이미 지움 표시
        assert mf.release_module(s, task_key="없는 키") == {"released": False}
        row = s.scalars(select(MfModule).where(MfModule.task_key == m2.task_key)).one()
        assert row.is_deleted and row.deleted_at is not None
        m3 = _mod(s, mfw["pjt"], "[2호기] 저압 모듈", st, mfw["u2"])
        assert mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=m3.task_seq, task_key=m3.task_key, unit_seq=mfw["u2"])["module_no"] == "MOD-03"


def test_7_2_register_again_and_unit_change(db, mfw):
    """# 05 7.2 4: 이미 있으면 호기만 맞춘다. 호기가 바뀌면 새 호기 안에서 번호를 새로 붙인다."""
    with db() as s:
        t = s.scalars(select(WbTask).where(WbTask.task_key == mfw["mod_key"])).one()
        same = mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=t.task_seq, task_key=t.task_key, unit_seq=mfw["u2"])
        assert same["module_seq"] == mfw["module_seq"] and same["module_no"] == "MOD-01"
        moved = mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=t.task_seq, task_key=t.task_key, unit_seq=mfw["u1"])
        assert moved["module_seq"] == mfw["module_seq"] and moved["module_no"] == "MOD-01"      # 1호기에는 아직 모듈이 없어 01
        assert s.get(MfModule, mfw["module_seq"]).unit_seq == mfw["u1"]


def test_7_2_release_then_register_again_clears_mark(db, mfw):
    """# 05 4.5: 작업유형을 모듈에서 바꿨다가 되돌리면 지움 표시를 걷는다(같은 행, 번호 그대로)."""
    with db() as s:
        mf.release_module(s, task_key=mfw["mod_key"])
        t = s.scalars(select(WbTask).where(WbTask.task_key == mfw["mod_key"])).one()
        out = mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=t.task_seq, task_key=t.task_key, unit_seq=mfw["u2"])
        assert out["module_no"] == "MOD-01" and not s.get(MfModule, mfw["module_seq"]).is_deleted


def test_7_2_module_no_format_setting(db, mfw):
    """# 05 3.2 `MF_MODULE_NO_FMT`: 형식 설정을 따른다."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("MF_MODULE_NO_FMT", "M{nn}", session=s)
        st = s.scalars(select(WbTask).where(WbTask.task_key == mfw["mod_key"])).one()
        parent = s.get(WbTask, st.parent_seq)
        m = _mod(s, mfw["pjt"], "[2호기] 저압 모듈", parent, mfw["u2"])
        assert mf.register_module(s, pjt_seq=mfw["pjt"], task_seq=m.task_seq, task_key=m.task_key, unit_seq=mfw["u2"])["module_no"] == "M02"


def test_7_2_counts(db, mfw):
    """# 05 7.2 완료 수: 모듈 작업은 아래 말단 중 `완료` / 말단 수, 호기·프로젝트는 지움 표시 없는 모듈 중 완료 / 모듈 수. 0개면 `—`."""
    done = code("3010", "완료")
    with db() as s:
        assert mf.module_counts(s, task_key=mfw["mod_key"]) == {"done_cnt": 0, "total_cnt": 4, "text": "0/4"}
        s.scalars(select(WbTask).where(WbTask.task_key == mfw["keys"][1])).one().status_cd = done
        assert mf.module_counts(s, task_key=mfw["mod_key"])["text"] == "1/4"
        assert mf.module_counts(s, unit_seq=mfw["u2"]) == {"done_cnt": 0, "total_cnt": 1, "text": "0/1"}
        s.scalars(select(WbTask).where(WbTask.task_key == mfw["mod_key"])).one().status_cd = done
        assert mf.module_counts(s, pjt_seq=mfw["pjt"])["text"] == "1/1"
        assert mf.module_counts(s, unit_seq=mfw["u1"]) == {"done_cnt": 0, "total_cnt": 0, "text": "—"}   # 모듈 없는 호기
        assert mf.module_counts(s, task_key="없는 키")["text"] == "—"
        assert mf.module_counts(s)["text"] == "—"


def test_7_2_on_tasks_deleted_unlinks_without_notice(db, mfw):
    """# 05 7.2 표·12절: 삭제된 작업을 조달·소요 작업으로 건 자재 연결을 비운다. 알림은 규칙이 없어 보내지 않는다(notified_cnt 0)."""
    with db() as s:
        m = MfMat(pjt_seq=mfw["pjt"], erp_bom_serl=1, erp_unit_no="", sec_grade=code("1008", "사내"), item_name="고압 헤더 가공품")
        s.add(m)
        s.flush()
        s.add(MfMatLink(mat_seq=m.mat_seq, proc_task_key=mfw["keys"][1], use_task_key=mfw["keys"][2], linked_by=mfw["pm"]))
        s.flush()
        assert mf.on_tasks_deleted(s, task_keys=[mfw["keys"][1], "없는 키"]) == {"unlinked_cnt": 1, "notified_cnt": 0}
        link = s.get(MfMatLink, m.mat_seq)
        assert link.proc_task_key is None and link.use_task_key == mfw["keys"][2]
        assert mf.on_tasks_deleted(s, task_keys=[]) == {"unlinked_cnt": 0, "notified_cnt": 0}


def test_9_1_search_modules_visible_only(db, mfw, make_user):
    """# 05 9.1 `search_modules`·8.2: 번호·모듈명·호기번호·프로젝트 이름으로 찾고 보이는 프로젝트만. 모듈명은 `[2호기] ` 머리를 뗀다. 01 통합 검색 `모듈` 종류로 붙는다."""
    with db() as s:
        rows = mf.search_modules(s, query="고압", user_seq=mfw["pm"])
        assert len(rows) == 1 and rows[0]["module_name"] == "고압 모듈" and rows[0]["module_no"] == "MOD-01"
        assert rows[0]["link"] == {"program_id": "05-03", "key": {"module_seq": mfw["module_seq"]}} and rows[0]["erp_unit_no"] == "MFW-1-02"
        assert mf.search_modules(s, query="MOD-01", user_seq=mfw["pm"]) and mf.search_modules(s, query="MFW-1-02", user_seq=mfw["pm"])
        assert mf.search_modules(s, query="청솔", user_seq=mfw["pm"])
        assert mf.search_modules(s, query="고압", user_seq=mfw["out"]) == []          # 프로젝트에 참여하지 않은 사람
        assert mf.search_modules(s, query="", user_seq=mfw["pm"]) == []
        res = run_search(s, mfw["pm"], "고압 모듈", kind="모듈")
        assert [r["title"] for r in res["모듈"]] == ["MOD-01 고압 모듈 (MFW-1-02)"] and res["모듈"][0]["kind"] == "모듈"


def test_pending_gone_for_module_functions():
    """본문을 쓴 처리는 `@pending`이 아니다."""
    for name in ("register_module", "release_module", "on_tasks_deleted", "module_counts", "search_modules", "task_blockers", "list_ncr", "mf_receive_pq"):
        assert not getattr(getattr(mf, name), "__pending__", False), name
