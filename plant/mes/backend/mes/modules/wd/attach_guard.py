"""04 첨부 묶음의 문서 범위 (sy `attach_guard`, 01 7.11절). 공장 칸이 없는 표는 용접사의 작업자 공장으로 푼다."""

from __future__ import annotations

from ..sy.attach_guard import DocScope, register_attach_guard


def _welder_plant(s, welder_seq) -> int | None:
    from ..md.models import MdWorker
    from .models import WdWelder

    w = s.get(WdWelder, welder_seq)
    m = s.get(MdWorker, w.worker_seq) if w else None
    return m.plant_seq if m else None


def _wpq_doc(s, doc) -> DocScope | None:
    p = _welder_plant(s, doc["welder_seq"])
    return DocScope(plant_seq=p, sec_grade=doc.get("sec_grade")) if p is not None else None


def _welder_log_doc(s, doc) -> DocScope | None:
    p = _welder_plant(s, doc["welder_seq"])
    return DocScope(plant_seq=p) if p is not None else None


register_attach_guard("wd_wpq", _wpq_doc)
register_attach_guard("wd_welder_log", _welder_log_doc)
register_attach_guard("wd_wps_rev", pop=True)  # POP [WPS 보기]가 내준다(등급만 본다)
