"""그룹웨어 시연 seed가 손으로 만드는 문서 A·B-1·B-2·C의 IF-GW-02 본문은 ERP가 실제로 보내는 본문이다 (`gw/demo_fixture/erp_drafts.json`).

옛 seed는 설계서의 옛 모양(열 `type`이 한글, 수량이 숫자, 등급·출처가 글)을 손으로 지어 넣었다. ERP가 실제로 만드는 모양은
`tests/ex/fixture/erp_drafts.json`(ERP 시험이 지금 ERP의 본문과 같은지 본다)과 같은 내용이다.
"""

from __future__ import annotations

import json
from pathlib import Path

from gw.modules.ap.seed import s950_demo_docs as seed

TEST_FIXTURE = Path(__file__).resolve().parents[1] / "ex" / "fixture" / "erp_drafts.json"


def test_seed_copy_is_the_erp_sample_file():
    got = json.loads((seed.DEMO_FIXTURES / "erp_drafts.json").read_text(encoding="utf-8"))
    want = json.loads(TEST_FIXTURE.read_text(encoding="utf-8"))
    assert got["drafts"] == want["drafts"]


def test_hand_made_documents_use_the_erp_bodies():
    erp = {d["doc_kind_cd"]: d for d in json.loads(TEST_FIXTURE.read_text(encoding="utf-8"))["drafts"]}
    assert seed._budget() == erp["PjtBudget"] and seed._slip() == erp["Slip"] and seed._purchase(2) == erp["ApprovalReqPMS"]
    b1 = seed._purchase(1)
    assert b1["appr_round"] == 1 and b1["attachments"] == []
    assert {i["key"]: i["value"] for i in b1["body"]["head"]}["remark"] == ""  # 회차 1은 특이사항이 비어 있다
    # ERP 모양: 열 type은 영어, 수량·단가·금액은 문자열, 등급·출처는 정수
    b2 = seed._purchase(2)
    assert {c["type"] for c in b2["body"]["spec"]["cols"]} == {"int", "text", "qty", "price", "date"}
    assert all(isinstance(r["qty"], str) and isinstance(r["price"], str) and isinstance(r["amount"], str) for r in b2["body"]["spec"]["rows"])
    assert (b2["sec_grade"], b2["data_origin"]) == (3, 1) and (seed._slip()["sec_grade"], seed._slip()["data_origin"]) == (2, 1)


def test_hand_made_replies_are_the_erp_replies():
    """문서 A·B-2의 IF-GW-04 본문은 ERP가 실제로 보낸 것이다(`result` 칸까지)."""
    rows = json.loads((seed.DEMO_FIXTURES / "erp_outbox.json").read_text(encoding="utf-8"))
    for doc_id in (seed.ID_A, seed.ID_B2):
        want = next(r["payload"] for r in rows if r["if_no"] == "IF-GW-04" and r["if_key"] == doc_id)
        assert {"appr_doc_id": doc_id, **seed._erp_reply(doc_id)} == want
