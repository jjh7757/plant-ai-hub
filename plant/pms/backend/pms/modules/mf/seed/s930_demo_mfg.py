"""시연 seed의 05(제조 확장) 쪽 이름표 (설계서 05 1.5·7.9절).

ERP가 IF-PMS-08(자재·품질)·IF-PMS-09(납품)로 보낸 본문은 손으로 만들지 않는다. ERP 시연 DB의 연동 대기열에서 뽑은 **실제 본문**(`pms/demo_fixture/erp_outbox.json`)을
`rp/seed/s990_demo_timeline.py`가 ERP가 보낸 때(`created_at`)에 수신 처리에 넣는다(`demo.receive_fixture`). 그래서 ERP 시연 seed를 고치면 견본만 다시 뽑으면 된다:

    python plant/tools/export_if_fixture.py --db plant/erp/backend/data/erp_demo.db --if IF-PMS --out plant/pms/backend/pms/demo_fixture/erp_outbox.json

(`plant/docs/시연-자료-대조.md` 4.3절.) 이 파일은 타임라인이 PMS 쪽 사건(자재 연결, Over-run 근거)에서 쓰는 이름표만 둔다. `run`은 하는 일이 없다.

ERP가 보낸 본문의 모양(견본에서 확인):
- 자재 `{kind: "materials", batch_id: "PU{날짜}-{실행순번}", pjt_no, rows[16], batch_end}`: 프로젝트의 자재 16줄 전부(2호기 네 줄 + 3·4호기·공통 줄). 배치는 11-20·11-30·12-21·01-07·01-17.
- 품질 `{kind: "quality", pjt_no, rows[검사 줄 + 부적합 줄]}`: 그 프로젝트의 살아 있는 줄 전부. 부적합 줄에 통지 순번 `notice_no`.
- 납품 `{inv_no, inv_serl, seq_no, ship_kind, erp_pjt_no, erp_unit_no, item_no, ...}`: 봉투 없이 행 하나가 본문이다(요청 하나 = 행 하나).
"""

from __future__ import annotations

ORDER = 930

PJT_NO = "HRS-260302-001"
UNIT1, UNIT2 = f"{PJT_NO}-01", f"{PJT_NO}-02"
NCR_NO = "NCR-2027-0031"
INSP_NO = "QI-2027-00118"  # MES의 검사번호(원천 MES). 결함 유형(융합불량)은 ERP가 보낸 본문 값이다
HEADER_NAME = "고압 헤더 가공품"  # 2호기 가공품 두 줄의 품명 앞부분(`item_name like`로 두 줄을 함께 찾는다)


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None
