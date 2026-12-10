"""03 출고 통지(`mt_issue`)의 첨부 묶음(성적서 사본). 공장·등급 칸이 있어 자동 판정하고, POP 수령 화면이 쓰므로 POP도 연다."""

from __future__ import annotations

from ..sy.attach_guard import register_attach_guard

register_attach_guard("mt_issue", pop=True)
