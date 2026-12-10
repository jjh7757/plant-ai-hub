"""IF-PMS-05 진척 통지 송신 경로 (PMS 03 7.13절). 본문은 `pms.modules.wk.report.build_payload`, 쌓는 곳은 `report.queue_report`.

ERP가 보고차수를 모르면 422 `no_report_period`로 거절하고 01 대기열이 실패로 둔다(ERP 담당자가 보고차수를 만든 뒤 01 연동 관리에서 재전송한다).
"""

from plant_common.integration.outbox import outbound

outbound("IF-PMS-05", path="/if/v1/erp/pms-progress")
