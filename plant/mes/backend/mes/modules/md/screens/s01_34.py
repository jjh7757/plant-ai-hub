"""01-34 기준정보수신현황 (MES 01 5.34절) — 조회. 위 시트는 묶음마다 한 행, 아래는 고른 묶음의 보류 중 행과 최근 경고.

- 조회조건 `기준일`(기본 오늘): 오늘 받은·건너뛴 행과 최근 7일 경고의 기준.
- 수신 현황은 `if_log`·`if_outbox`에서 읽는다(`md/recv_status.py`). 상태 `지연`은 마지막 수신이 `if.md_missing_hours`(26시간)를 넘은
  묶음이고, 행이 한 번도 없는 묶음(표준품 BOM 등)은 `지연`으로 보지 않는다.
- 위 시트의 행을 고르면 `key={bundle_name}`, `from="bundle"`로 다시 조회해 아래 두 시트만 준다.
- Jump [연동대기열조회](그 묶음의 보류 건), [연동내역조회](그 묶음의 받은 기록). 읽기 전용이다.
"""

from __future__ import annotations

from datetime import timedelta

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...ifm.services import dir_cd, state_cd
from ..receive import BUNDLES, IF_NO
from ..recv_status import bundle_stats, held_rows, recent_warnings

BUNDLE_COLS = [
    F("bundle_name", "묶음 주소", hidden=True),
    F("bundle", "기준정보묶음", readonly=True, width=150),
    F("use_count", "사용 건수", "int", readonly=True, width=80),
    F("total_count", "전체 건수", "int", readonly=True, width=80),
    F("last_recv_at", "마지막 수신 일시", "datetime", readonly=True, width=140),
    F("last_daily_at", "마지막 매일 송신 수신 일시", "datetime", readonly=True, width=160),
    F("today_processed", "오늘 받은 행", "int", readonly=True, width=90),
    F("today_skipped", "오늘 건너뛴 행", "int", readonly=True, width=100),
    F("held_rows", "보류 중 행", "int", readonly=True, width=80),
    F("warn_7d", "최근 7일 경고", "int", readonly=True, width=90),
    F("status", "상태", readonly=True, width=80),
]
HELD_COLS = [
    F("outbox_seq", "대기열", "int", hidden=True),
    F("if_key", "연동키", readonly=True, width=240),
    F("hold_reason", "보류사유", readonly=True, width=260),
    F("wait_parent", "기다리는 부모", readonly=True, width=200),
    F("held_rows", "보류 행 수", "int", readonly=True, width=80),
    F("created_at", "받은 일시", "datetime", readonly=True, width=140),
]
WARN_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=140),
    F("warn", "경고", readonly=True, width=520),
]


@screen("01-34")
class MdReceiveStatusScreen(Screen):
    module = "md"
    name = "기준정보수신현황"
    kind = "조회"
    cond = [F("base_date", "기준일", "date", default="today")]
    sheets = [
        Sheet(id="bundle", label="기준정보 묶음", key=["bundle_name"], columns=BUNDLE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="held", label="보류 중 행", key=["outbox_seq"], columns=HELD_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="warn", label="최근 경고", key=["log_seq", "warn"], columns=WARN_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    jumps = [Jump(id="to_outbox", label="연동대기열조회", target="01-32", **{"from": "bundle"}),
             Jump(id="to_log", label="연동내역조회", target="01-33", **{"from": "bundle"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        base = cond.get("base_date") or clock.today()
        if key and key.get("bundle_name"):
            b = BUNDLES.get(str(key["bundle_name"]))
            if b is None:
                raise NotFound("없는 묶음입니다. 다시 조회하십시오.")
            return {"head": None, "sheets": {"held": {"rows": held_rows(s, b.name)},
                                             "warn": {"rows": recent_warnings(s, b.kor, base)}}}
        return {"head": None, "sheets": {"bundle": {"rows": bundle_stats(s, base)}, "held": {"rows": []},
                                         "warn": {"rows": []}}}

    def _bundle(self, rows: list[dict]):
        if len(rows) != 1 or not rows[0].get("bundle_name"):
            raise Invalid("묶음 한 행을 고르십시오.")
        b = BUNDLES.get(str(rows[0]["bundle_name"]))
        if b is None:
            raise NotFound("없는 묶음입니다.")
        return b

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        b = self._bundle(rows)
        today = clock.today()
        return {"cond": {"if_no": IF_NO, "direction": dir_cd("받음"), "state": state_cd("보류"), "if_key": f"{b.kor} ",
                         "created_from": (today - timedelta(days=30)).isoformat(), "created_to": today.isoformat()}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        b = self._bundle(rows)
        today = clock.today()
        return {"cond": {"if_no": IF_NO, "direction": dir_cd("받음"), "if_key": f"{b.kor} ",
                         "log_from": (today - timedelta(days=7)).isoformat(), "log_to": today.isoformat()}}
