"""01-17 품질정보조회 (MES 01 5.17절, 6.6절 `md_insp_item`·`md_proc_insp_item`·`md_defect_type`·`md_defect_cause`).

- 모두 읽기다. 05의 검사·부적합 입력은 이 코드만 쓴다(ERP 04 11.7절 4번). 조회조건은 설계서에 없다(전부 보인다. 사용여부 열로 구분한다).
- 탭 [공정별검사항목]: 왼쪽 `proc`(공정검사여부가 켜진 공정)의 행을 고르면 `key={proc_seq}`, `from="proc"`으로 다시 조회해 오른쪽 `pinsp`만 준다.
  받은 목록에서 빠진 줄(`erp_deleted`)은 뺀다(7.8절).
- 판정방식은 `P` 합부, `N` 수치다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import NotFound
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, screen

from ..models import MdDefectCause, MdDefectType, MdInspItem, MdProc, MdProcInspItem

PID = "01-17"

INSP_COLS = [
    F("insp_item_seq", "검사항목", "int", hidden=True),
    F("insp_item_cd", "검사항목코드", readonly=True, width=90),
    F("insp_item_name", "검사항목명", readonly=True, width=170),
    F("is_incoming", "수입검사", "check", readonly=True, width=60),
    F("is_process", "공정검사", "check", readonly=True, width=60),
    F("is_final", "최종검사", "check", readonly=True, width=60),
    F("method", "검사방법", readonly=True, width=90),
    F("judge_kind", "판정방식", "select", readonly=True, width=70,
      options=[{"value": "P", "label": "합부"}, {"value": "N", "label": "수치"}]),
    F("std_value", "기준값", readonly=True, width=90),
    F("lower_limit", "하한", "qty", readonly=True, width=80),
    F("upper_limit", "상한", "qty", readonly=True, width=80),
    F("unit_name", "단위", readonly=True, width=60),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]
PROC_COLS = [
    F("proc_seq", "공정", "int", hidden=True),
    F("proc_cd", "공정코드", readonly=True, width=80),
    F("proc_name", "공정명", readonly=True, width=140),
]
PINSP_COLS = [
    F("sort_no", "순서", "int", readonly=True, width=60),
    F("insp_label", "검사항목", readonly=True, width=200),
    F("insp_party", "검사주체", "code", major="6032", readonly=True, width=90),
    F("witness_kind", "입회구분", "code", major="6033", readonly=True, width=90),
    F("is_required", "필수여부", "check", readonly=True, width=70),
    F("remark", "비고", readonly=True, width=200),
]
DTYPE_COLS = [
    F("defect_type_seq", "불량유형", "int", hidden=True),
    F("defect_type_cd", "불량유형코드", readonly=True, width=100),
    F("defect_type_name", "불량유형명", readonly=True, width=170),
    F("insp_label", "관련 검사항목", readonly=True, width=200),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]
DCAUSE_COLS = [
    F("defect_cause_seq", "불량원인", "int", hidden=True),
    F("defect_cause_cd", "불량원인코드", readonly=True, width=100),
    F("defect_cause_name", "불량원인명", readonly=True, width=170),
    F("use_yn", "사용여부", "check", readonly=True, width=60),
]


def _sheet(id_, label, key, cols, **kw) -> Sheet:
    return Sheet(id=id_, label=label, key=key, columns=cols, editable=False, row_add=False, row_delete=False, **kw)


@screen(PID)
class QualityInfoScreen(Screen):
    module = "md"
    name = "품질정보조회"
    kind = "조회"
    tabs = [Tab(id="insp", label="검사항목", blocks=["insp"]),
            Tab(id="pinsp", label="공정별검사항목", blocks=["pinsp"], left=["proc"]),
            Tab(id="dtype", label="불량유형", blocks=["dtype"]),
            Tab(id="dcause", label="불량원인", blocks=["dcause"])]
    sheets = [
        _sheet("insp", "검사항목", ["insp_item_seq"], INSP_COLS),
        _sheet("proc", "공정", ["proc_seq"], PROC_COLS, select_query=True),
        _sheet("pinsp", "공정별검사항목", ["sort_no", "insp_label", "insp_party"], PINSP_COLS),
        _sheet("dtype", "불량유형", ["defect_type_seq"], DTYPE_COLS),
        _sheet("dcause", "불량원인", ["defect_cause_seq"], DCAUSE_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        insps = list(s.scalars(select(MdInspItem).order_by(MdInspItem.insp_item_cd)))
        label = {i.insp_item_seq: f"{i.insp_item_cd} {i.insp_item_name}" for i in insps}
        if key and key.get("proc_seq"):
            p = s.get(MdProc, int(key["proc_seq"]))
            if p is None:
                raise NotFound("없는 공정입니다. 다시 조회하십시오.")
            q = (select(MdProcInspItem).where(MdProcInspItem.proc_seq == p.proc_seq, MdProcInspItem.erp_deleted == False)  # noqa: E712
                 .order_by(MdProcInspItem.sort_no, MdProcInspItem.insp_item_seq, MdProcInspItem.insp_party))
            rows = [{"sort_no": x.sort_no, "insp_label": label.get(x.insp_item_seq), "insp_party": x.insp_party,
                     "witness_kind": x.witness_kind, "is_required": x.is_required, "remark": x.remark} for x in s.scalars(q)]
            return {"head": None, "sheets": {"pinsp": {"rows": rows}}}
        insp_rows = [{"insp_item_seq": i.insp_item_seq, "insp_item_cd": i.insp_item_cd, "insp_item_name": i.insp_item_name,
                      "is_incoming": i.is_incoming, "is_process": i.is_process, "is_final": i.is_final, "method": i.method,
                      "judge_kind": i.judge_kind, "std_value": i.std_value, "lower_limit": i.lower_limit,
                      "upper_limit": i.upper_limit, "unit_name": i.unit_name, "use_yn": i.use_yn} for i in insps]
        procs = [{"proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_name": p.proc_name}
                 for p in s.scalars(select(MdProc).where(MdProc.is_proc_insp == True)  # noqa: E712
                                    .order_by(MdProc.sort_no, MdProc.proc_cd))]
        dtypes = [{"defect_type_seq": d.defect_type_seq, "defect_type_cd": d.defect_type_cd,
                   "defect_type_name": d.defect_type_name, "insp_label": label.get(d.insp_item_seq), "use_yn": d.use_yn}
                  for d in s.scalars(select(MdDefectType).order_by(MdDefectType.defect_type_cd))]
        dcauses = [{"defect_cause_seq": d.defect_cause_seq, "defect_cause_cd": d.defect_cause_cd,
                    "defect_cause_name": d.defect_cause_name, "use_yn": d.use_yn}
                   for d in s.scalars(select(MdDefectCause).order_by(MdDefectCause.defect_cause_cd))]
        return {"head": None, "sheets": {"insp": {"rows": insp_rows}, "proc": {"rows": procs},
                                         "dtype": {"rows": dtypes}, "dcause": {"rows": dcauses}}}
