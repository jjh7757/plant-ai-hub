"""IF-GW-03 송신 결과 듣기: 01의 송신 결과 알림(`@if_result_listener('IF-GW-03')`, 01 9.1절)이 시도마다 `ex_on_send_result`를 부른다 (그룹웨어 04 7.6절)."""

from __future__ import annotations

from gw.core import if_result_listener

from ..events import ex_on_send_result


@if_result_listener("IF-GW-03")
def on_send_result(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary):
    ex_on_send_result(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary)
