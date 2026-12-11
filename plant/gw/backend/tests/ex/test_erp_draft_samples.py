"""IF-GW-02 계약 견본 받기 (그룹웨어 04 7.2절, 연동 계약 4.1절).

`fixture/erp_drafts.json`은 ERP가 시연 자료로 실제로 만든 요청 본문이다(만드는 법은 `fixture/README.md`). 손으로 옮긴 `samples.py`와 달리
ERP 본문이 바뀌면 같이 바뀐다. 받는 처리가 모두 200으로 받아야 한다. 실연동에서 회계전표가 등급이 비어 422(`등급이(가) 없습니다.`)로
거절된 일을 막는다(ERP는 등급 칸이 없는 문서에 기본값 사내·자사를 싣는다).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from gw.modules.ex.models import ExDraft

SAMPLES = json.loads((Path(__file__).parent / "fixture" / "erp_drafts.json").read_text(encoding="utf-8"))["drafts"]


def test_samples_cover_used_kinds():
    assert [p["doc_kind_cd"] for p in SAMPLES] == ["ApprovalReqPMS", "PjtBudget", "Slip"]


@pytest.mark.parametrize("payload", SAMPLES, ids=[p["doc_kind_cd"] for p in SAMPLES])
def test_erp_sample_is_accepted(post, db, payload):
    r = post(payload)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["result"] == "ok" and b["reissued"] is False and b["draft_no"]
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == b["draft_no"])).one()
        assert (d.doc_kind_cd, d.erp_doc_no, d.appr_round) == (payload["doc_kind_cd"], payload["erp_doc_no"], payload["appr_round"])
        assert d.title == payload["title"]
        if payload["doc_kind_cd"] == "Slip":  # 시연 seed 문서 C와 같은 등급·출처(s950_demo_docs.py: 사내·자사)
            assert (code_name(d.erp_sec_grade, session=s), code_name(d.data_origin, session=s)) == ("사내", "자사")


def test_slip_without_grade_is_rejected_as_before(post):
    """ERP가 등급을 비워 보내면 그룹웨어는 지금처럼 422로 거절한다(받는 쪽 규칙은 그대로, 04 7.2절 ⑥)."""
    p = json.loads(json.dumps(SAMPLES[2]))
    p["sec_grade"] = None
    p["erp_doc_no"] = "20270115-9999"
    r = post(p)
    assert r.status_code == 422 and r.json()["code"] == "본문형식" and "등급" in r.json()["message"]
