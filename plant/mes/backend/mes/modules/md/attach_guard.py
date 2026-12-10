"""01 표준류·도면 개정의 첨부 묶음의 문서 범위 (sy `attach_guard`). 공장 칸이 없어 등급만 본다.
표준류의 발췌본 묶음은 발췌본 등급으로 본다(발췌본은 본문보다 낮은 등급으로 열기 위한 것, 7.10절)."""

from __future__ import annotations

from ..sy.attach_guard import DocScope, register_attach_guard


def _std_doc_rev(s, doc) -> DocScope:
    grade = doc["sec_grade"]
    if doc.get("_group_seq") and doc["_group_seq"] == doc.get("extract_attach_group_seq") and doc.get("extract_grade"):
        grade = doc["extract_grade"]
    return DocScope(sec_grade=grade)


register_attach_guard("md_std_doc_rev", _std_doc_rev)
register_attach_guard("md_drawing_rev")  # 등급 칸으로 자동 판정
