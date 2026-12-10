"""05 첨부 묶음의 문서 범위 (sy `attach_guard`, 01 7.11절). 공장 칸이 없는 표를 ITP·요청·검사 기록·작업자로 푼다.
`qi_itp`·`qi_insp`는 공장·등급 칸이 있어 자동 판정한다."""

from __future__ import annotations

from ..sy.attach_guard import DocScope, register_attach_guard


def _trv_sign_doc(s, doc) -> DocScope | None:
    from .models import QiItp

    i = s.get(QiItp, doc["itp_seq"])
    return DocScope(plant_seq=i.plant_seq, sec_grade=i.sec_grade) if i else None


def _notice_doc(s, doc) -> DocScope | None:
    from .models import QiReq

    r = s.get(QiReq, doc["req_seq"])
    return DocScope(plant_seq=r.plant_seq) if r else None


def _cert_doc(s, doc) -> DocScope | None:
    from ..md.models import MdWorker

    w = s.get(MdWorker, doc["worker_seq"])
    return DocScope(plant_seq=w.plant_seq) if w else None


def _nde_joint_doc(s, doc) -> DocScope | None:
    from .models import QiInsp

    i = s.get(QiInsp, doc["insp_seq"])
    return DocScope(plant_seq=i.plant_seq, sec_grade=i.sec_grade) if i else None


register_attach_guard("qi_trv_sign", _trv_sign_doc)
register_attach_guard("qi_notice", _notice_doc)
register_attach_guard("qi_inspector_cert", _cert_doc)
register_attach_guard("qi_nde_joint", _nde_joint_doc, pop=True)  # POP 비파괴검사 판독 화면이 내준다
