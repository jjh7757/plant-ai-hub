"""02 테스트 도우미: 프로젝트·작업 행을 직접 만들고, 상대 모듈(03~06)의 처리를 가짜로 끼운다."""

from __future__ import annotations

import sys
import types
import uuid
from datetime import date, datetime

from plant_common.codes import code

from pms.modules.pj.models import PjProject, WbTask


def project(s, no: str, **kw) -> PjProject:
    base = dict(pjt_guid=str(uuid.uuid4()), erp_pjt_no=no, pjt_name=f"시험 {no}", kind_cd=code("2003", "국내 수주", session=s),
                mgmt_status_cd=code("2002", "진행", session=s), status_cd=code("2001", "시작전", session=s),
                sec_grade_cd=code("1008", "사내", session=s), data_origin_cd=code("1009", "자사", session=s))
    base.update(kw)
    p = PjProject(**base)
    s.add(p)
    s.flush()
    return p


def task(s, pjt_seq: int, name: str | None, *, typ: str = "TASK", flag: str | None = None, proc: str | None = None, parent=None,
         plan: tuple[date, date] | None = None, disp_id: int | None = None, **kw) -> WbTask:
    t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=pjt_seq, parent_seq=parent.task_seq if parent else None, sort_no=disp_id or 1,
               depth=0 if parent is None else 1, disp_id=disp_id, task_name=name, task_type_cd=code("2004", typ, session=s),
               task_flag_cd=code("2005", flag, session=s) if flag else None, proc_cd=code("2006", proc, session=s) if proc else None,
               plan_from=plan[0] if plan else None, plan_to=plan[1] if plan else None, **kw)
    s.add(t)
    s.flush()
    return t


def fake_service(monkeypatch, pkg: str, **funcs) -> None:
    """`pms.modules.{pkg}.services`를 가짜로 끼운다(상대 모듈이 아직 없어도 있어도 된다). 처리는 `funcs`."""
    root = types.ModuleType(f"pms.modules.{pkg}")
    root.__path__ = []
    svc = types.ModuleType(f"pms.modules.{pkg}.services")
    for k, v in funcs.items():
        setattr(svc, k, v)
    root.services = svc
    monkeypatch.setitem(sys.modules, root.__name__, root)
    monkeypatch.setitem(sys.modules, svc.__name__, svc)


def no_service(monkeypatch, pkg: str) -> None:
    """상대 모듈이 없는 것처럼 만든다(import가 ImportError)."""
    monkeypatch.setitem(sys.modules, f"pms.modules.{pkg}", None)
    monkeypatch.setitem(sys.modules, f"pms.modules.{pkg}.services", None)


NOW = datetime(2027, 1, 18, 9, 0)
