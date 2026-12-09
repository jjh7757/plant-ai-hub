"""04 6.0절 보관 — 기록 테이블(`wd_qual_hist`·`wd_joint_hist`·`wd_weld_edit`)은 `wd.log_years`(10년)가 지나면 `SY.LOG.PURGE`(01)가 지운다.

이음·용접 기록·WPQ는 06 데이터북이 가리키므로 지우지 않고 상태로만 둔다(6.0절). 차지 기록 `ht_charge_log`는 `ht/jobs/purge.py`가 등록한다.
"""

from __future__ import annotations

from ...sy.job_services import purge

purge("wd_qual_hist", "at", "wd.log_years", default=10)
purge("wd_joint_hist", "at", "wd.log_years", default=10)
purge("wd_weld_edit", "at", "wd.log_years", default=10)
