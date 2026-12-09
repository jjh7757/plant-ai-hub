"""IF-PMS-04 WBS 통지 송신 경로 (PMS 02 9.1절). 본문은 `pms.modules.pj.baseline.build_wbs_payload`. 수신 처리는 같은 폴더에 다음 묶음이 더한다."""

from plant_common.integration.outbox import outbound

outbound("IF-PMS-04", path="/if/v1/erp/pms-wbs")
