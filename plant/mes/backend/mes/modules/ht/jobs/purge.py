"""04 6.0절 보관 — 차지 기록 `ht_charge_log`는 `wd.log_years`(10년)가 지나면 `SY.LOG.PURGE`(01)가 지운다. 차지·판독 행은 지우지 않는다."""

from __future__ import annotations

from ...sy.job_services import purge

purge("ht_charge_log", "at", "wd.log_years", default=10)
