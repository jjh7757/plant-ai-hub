"""06 계보 색인 시연 자료 (06 7.20절 "계보 색인 반영"): 시연 seed의 **맨 마지막** 파일. `uv run mes reset`에만 들어간다.

앞선 시연 seed(02~05)가 모두 끝난 뒤 증분 색인(`sync_drain`)을 한 번 돌려 마디·간선을 만든다. 설계서는 사건마다 증분 실행이 돌았다고 적었지만(11-30 09:25,
12-05 10:20, 12-11 11:10 …) 증분은 원천 행의 변경 번호부터 읽으므로 한 번에 읽어도 결과(마디·간선)가 같다 — 실행 기록(`tr_index_log`)은 한 줄이다(자체 판단).
이어 `RP.DAILY`의 색인 대조(`daily_check`)를 D 05:31에 한 번 돌려 차이 0을 남긴다(대상 호기 = 2호기·3호기).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from mes.demo_util import close_mail, close_outbox, freeze_at, unfreeze

ORDER = 890
DEMO = True


def run(s):
    from mes.modules.md.models import MdPlant
    from mes.modules.tr import index_services as ix

    freeze_at("2026-12-18 05:30")
    r = ix.sync_drain(s)
    assert r["errors"] == 0, r["warnings"]
    plant = s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()
    freeze_at("2026-12-18 05:31")
    d = ix.daily_check(s, date(2026, 12, 17), extra_units=[(plant, "HRS-260202-001-02"), (plant, "HRS-260202-001-03")])
    assert d["found"] == 0 and d["open"] == 0, d
    # D 06:30 `NT.DAILY`: 일일 알림(데이터북 막음·부적합 감시·계측기 교정 등)을 그날 기준으로 뽑는다
    from mes.modules.nc import ncr_services as ns
    from mes.modules.nt.services import nt_daily

    freeze_at("2026-12-18 05:40")
    ns.watch_run(session=s)  # NC.WATCH
    freeze_at("2026-12-18 06:30")
    nt_daily(date(2026, 12, 18), session=s)
    close_outbox(s)
    close_mail(s)
    unfreeze()
