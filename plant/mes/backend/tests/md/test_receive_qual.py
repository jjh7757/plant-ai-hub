"""IF-MES-01 받는 처리 — 품질 묶음(검사항목·공정별검사항목·불량유형·불량원인) (MES 01 7.8절)."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdDefectCause, MdDefectType, MdInspItem, MdProc, MdProcInspItem

from .recv_util import TS, TS2, cv, get, held, plant_row, run_dispatch, send

TS3 = "2026-12-09T12:00:00"


def _insp(cd="TQ1", **kw):
    row = {"insp_item_cd": cd, "insp_item_name": "시험검사", "is_incoming": True, "is_process": False, "is_final": True,
           "method": "치수", "judge_kind": "N", "std_value": "10", "lower_limit": "9.50000", "upper_limit": "10.50000",
           "unit_name": "mm", "use_yn": True, "changed_at": TS}
    row.update(kw)
    return row


def test_insp_items_normal_null_and_reject(erp_call, db):  # 6.6 md_insp_item, 연동 요청 6번
    r = send(erp_call, "insp-items", _insp())
    assert r.status_code == 200
    x = get(db, MdInspItem, MdInspItem.insp_item_cd == "TQ1")
    assert (x.lower_limit, x.upper_limit, x.judge_kind, x.is_final) == (Decimal("9.5"), Decimal("10.5"), "N", True)
    send(erp_call, "insp-items", _insp(method=None, std_value=None, unit_name=None, lower_limit=None, upper_limit=None,
                                       judge_kind="P", changed_at=TS2))
    x = get(db, MdInspItem, MdInspItem.insp_item_cd == "TQ1")
    assert (x.method, x.std_value, x.unit_name, x.lower_limit) == ("", "", "", None)
    assert send(erp_call, "insp-items", _insp("TQ2", judge_kind=None)).status_code == 422
    send(erp_call, "insp-items", {"insp_item_cd": "TQ1", "deleted": True, "changed_at": TS3})
    assert get(db, MdInspItem, MdInspItem.insp_item_cd == "TQ1").use_yn is False


def _pii(proc="TQP1", items=None, **kw):
    row = {"proc_cd": proc, "items": items if items is not None else [
        {"sort_no": 1, "insp_item_cd": "TQ1", "insp_party": cv("6032", "자체"), "witness_kind": None, "is_required": True,
         "remark": None},
        {"sort_no": 2, "insp_item_cd": "TQ1", "insp_party": cv("6032", "발주처"), "witness_kind": cv("6033", "H"),
         "is_required": False, "remark": "입회"}], "changed_at": TS}
    row.update(kw)
    return row


def _prep(erp_call):
    send(erp_call, "processes", {"proc_cd": "TQP1", "proc_name": "검사공정", "proc_abbr": "검", "is_proc_insp": True,
                                 "is_last_default": False, "sort_no": 1, "remark": None, "use_yn": True, "changed_at": TS})
    send(erp_call, "insp-items", _insp("TQ1"))
    send(erp_call, "insp-items", _insp("TQ3", insp_item_name="다른검사"))


def test_proc_insp_items_list_replace(erp_call, db):  # 7.8 목록 단위: 줄의 키는 (검사항목, 검사주체), 받은 목록에 없는 줄은 erp_deleted
    _prep(erp_call)
    r = send(erp_call, "proc-insp-items", _pii())
    assert r.status_code == 200 and r.json()["processed"] == 1
    p = get(db, MdProc, MdProc.proc_cd == "TQP1")

    def lines():
        with db() as s:
            return {(x.insp_party, x.erp_deleted): x for x in s.scalars(select(MdProcInspItem).where(MdProcInspItem.proc_seq == p.proc_seq))}

    ln = lines()
    assert len(ln) == 2 and ln[(code("6032", "발주처"), False)].witness_kind == code("6033", "H")
    # 같은 검사항목의 한 검사주체 줄만 남기고, 다른 검사항목을 더한다
    new = [{"sort_no": 1, "insp_item_cd": "TQ1", "insp_party": cv("6032", "자체"), "witness_kind": None,
            "is_required": False, "remark": None},
           {"sort_no": 2, "insp_item_cd": "TQ3", "insp_party": cv("6032", "자체"), "witness_kind": None,
            "is_required": True, "remark": None}]
    send(erp_call, "proc-insp-items", _pii(items=new, changed_at=TS2))
    ln = lines()
    assert (code("6032", "발주처"), True) in ln and (code("6032", "발주처"), False) not in ln
    with db() as s:
        live = [x for x in s.scalars(select(MdProcInspItem).where(MdProcInspItem.proc_seq == p.proc_seq)) if not x.erp_deleted]
        assert len(live) == 2
    send(erp_call, "proc-insp-items", _pii(items=[], changed_at=TS3))  # 빈 목록 = 모두 지움
    with db() as s:
        assert all(x.erp_deleted for x in s.scalars(select(MdProcInspItem).where(MdProcInspItem.proc_seq == p.proc_seq)))


def test_proc_insp_items_order_skip_and_overwrite_same(erp_call, db):  # 7.8 순서: 줄들 중 가장 늦은 값보다 작을 때만 건너뜀
    _prep(erp_call)
    send(erp_call, "proc-insp-items", _pii(changed_at=TS2))
    r = send(erp_call, "proc-insp-items", _pii(items=[], changed_at=TS))
    assert r.json()["skipped"] == 1
    r = send(erp_call, "proc-insp-items", _pii(items=[], changed_at=TS2))  # 같으면 덮어쓴다
    assert r.json()["processed"] == 1


def test_proc_insp_items_parent_holds(erp_call, db):  # 7.8 부모: 공정, 검사항목(목록 전부)
    r = send(erp_call, "proc-insp-items", _pii())
    assert r.json()["held"] == 1 and len(held(db, "기준정보 대기 공정 TQP1")) == 1
    send(erp_call, "processes", {"proc_cd": "TQP1", "proc_name": "검사공정", "proc_abbr": "검", "is_proc_insp": True,
                                 "is_last_default": False, "sort_no": 1, "remark": None, "use_yn": True, "changed_at": TS})
    run_dispatch()  # 공정은 왔으나 검사항목이 없다 → 다시 보류
    assert len(held(db, "기준정보 대기 검사항목 TQ1")) == 1
    send(erp_call, "insp-items", _insp("TQ1"))
    run_dispatch()
    p = get(db, MdProc, MdProc.proc_cd == "TQP1")
    with db() as s:
        assert len(list(s.scalars(select(MdProcInspItem).where(MdProcInspItem.proc_seq == p.proc_seq)))) == 2


def test_proc_insp_items_party_null_rejected(erp_call, db):  # 연동 요청 6번: 코드 칸 null → 그 행 거절
    _prep(erp_call)
    bad = [{"sort_no": 1, "insp_item_cd": "TQ1", "insp_party": None, "witness_kind": None, "is_required": True, "remark": None}]
    assert send(erp_call, "proc-insp-items", _pii(items=bad)).status_code == 422


def test_defect_types_and_causes(erp_call, db):  # 7.8 불량유형: 관련 검사항목이 없으면 비우고 경고. 불량원인
    r = send(erp_call, "defect-types", {"defect_type_cd": "TDT1", "defect_type_name": "균열", "insp_item_cd": "TQ-NONE",
                                        "use_yn": True, "changed_at": TS})
    assert r.json()["processed"] == 1 and any("관련 검사항목 없음 TQ-NONE" in w for w in r.json()["warnings"])
    assert get(db, MdDefectType, MdDefectType.defect_type_cd == "TDT1").insp_item_seq is None
    send(erp_call, "insp-items", _insp("TQ-NONE"))
    send(erp_call, "defect-types", {"defect_type_cd": "TDT1", "defect_type_name": "균열2", "insp_item_cd": "TQ-NONE",
                                    "use_yn": True, "changed_at": TS2})
    assert get(db, MdDefectType, MdDefectType.defect_type_cd == "TDT1").insp_item_seq is not None
    send(erp_call, "defect-types", {"defect_type_cd": "TDT1", "deleted": True, "changed_at": TS3})
    assert get(db, MdDefectType, MdDefectType.defect_type_cd == "TDT1").use_yn is False
    r = send(erp_call, "defect-causes", {"defect_cause_cd": "TDC1", "defect_cause_name": "재료불량", "use_yn": True,
                                         "changed_at": TS})
    assert r.status_code == 200
    send(erp_call, "defect-causes", {"defect_cause_cd": "TDC1", "deleted": True, "changed_at": TS2})
    assert get(db, MdDefectCause, MdDefectCause.defect_cause_cd == "TDC1").use_yn is False
