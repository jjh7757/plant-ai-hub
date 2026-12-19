"""IF-GW-02 계약 견본: ERP가 시연 자료로 실제로 만드는 결재상신 본문 (ERP 01 7.9절 4번, 연동 계약 4.1절, 그룹웨어 04 7.2절).

ERP에 등록되어 쓰는 결재 문서 종류(`전자결재문서설정`에서 사용이고 본문 만들기 처리가 있는 것: `ApprovalReqPMS`·`PjtBudget`·`Slip`)
마다 시연 문서 하나의 요청 본문을 만들어 그룹웨어 시험의 견본 파일과 견준다. 그룹웨어 시험(`tests/ex/test_erp_draft_samples.py`)은
같은 파일을 받는 처리에 넣어 모두 200으로 받는지 본다. ERP가 본문을 바꾸면 이 시험이 실패한다 — 견본을 다시 만들고 그룹웨어 시험도 돌린다.

견본 다시 만들기: `python plant/tools/refresh_fixtures.py --until-stable`(ERP를 새로 reset해 이 파일의 `build_samples`로 만든다. 그룹웨어 시연 seed가 읽는 `gw/demo_fixture/erp_drafts.json`도 같이 쓴다).
이 시험 하나만으로 쓰려면 (PowerShell):
    cd plant/erp/backend; $env:ERP_WRITE_GW_SAMPLES="1"; uv run pytest tests/demo/test_gw_draft_samples.py -q; Remove-Item Env:ERP_WRITE_GW_SAMPLES
(이 경우 `gw/demo_fixture/erp_drafts.json`은 따로 같은 내용으로 맞춰야 한다. 도구를 쓰면 둘이 같이 쓰인다.)

`ApprovalReq`(구매품의)·`PjtOSContract`(외주계약)는 2차라 사용이 꺼져 있고 본문 처리가 없어 견본이 없다(시험이 그것도 확인한다).
실행예산 A(202602090001)는 시연 seed에서 이미 확정되어 본문 처리가 상신을 막는다. 견본은 상신하던 때와 같게 확정 표시만 끈
버리는 세션에서 만든다(커밋하지 않는다).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from sqlalchemy import select

from plant_common import approval as reg
from plant_common.db import bind_session

from erp.demo.util import principal_of
from erp.modules.sy import appr
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyUser

SAMPLES = Path(__file__).resolve().parents[4] / "gw" / "backend" / "tests" / "ex" / "fixture" / "erp_drafts.json"

# (문서 종류, ERP 문서 번호, 회차): 그룹웨어 시연 문서와 같은 것(B-2 구매품의, A 실행예산, C 회계전표)
PICK = [("ApprovalReqPMS", "PUApproReq202610160002", 2), ("PjtBudget", "202602090001", 1), ("Slip", "20261215-0012", 1)]


def build_samples(database) -> list[dict]:
    """시연 문서의 IF-GW-02 요청 본문 목록. 버리는 세션에서 만들고 되돌린다(시연 DB를 고치지 않는다)."""
    from erp.modules.pj.models import PjBudget

    s = database.new_session()
    try:
        with bind_session(s):
            out = []
            for kind, no, rnd in PICK:
                c = appr.doc_cfg(s, kind)
                link = s.scalars(select(SyApprLink).where(SyApprLink.doc_kind_seq == c.doc_kind_seq, SyApprLink.erp_doc_no == no,
                                                          SyApprLink.appr_round == rnd)).one()
                if kind == "PjtBudget":
                    s.get(PjBudget, link.erp_doc_seq).is_confirmed = False  # 상신하던 때의 상태(이 세션은 되돌린다)
                user = principal_of(s, s.get(SyUser, link.drafter_user_seq))  # 로그인했을 때와 같은 권한 문맥
                doc = appr.SourceDoc(s, appr.doc_prog(s, c), link.erp_doc_seq)
                payload, _, _ = appr._draft_payload(s, c, doc, link.erp_doc_seq, user, rnd)
                out.append(json.loads(json.dumps(payload, ensure_ascii=False, default=str)))
            return out
    finally:
        s.rollback()
        s.close()


def test_registered_kinds_have_samples(demo_db):
    with demo_db() as s:
        cfgs = list(s.scalars(select(SyApprDocCfg)))
        used = sorted(c.doc_kind_cd for c in cfgs if c.use_yn and (c.print_service or "") in reg.BODY)
        off = sorted(c.doc_kind_cd for c in cfgs if not c.use_yn)
    assert used == sorted(k for k, _, _ in PICK)
    assert off == ["ApprovalReq", "PjtOSContract"]


def test_draft_bodies_match_gw_samples(demo_app):
    got = build_samples(demo_app.state.system.database)
    # 등급·출처는 비지 않는다(그룹웨어 04 7.2절 필수). 전표 C는 프로젝트가 없어 기본값 사내(2)·자사(1) — 그룹웨어 seed 문서 C와 같다
    assert [(p["doc_kind_cd"], p["sec_grade"], p["data_origin"]) for p in got] == [
        ("ApprovalReqPMS", 3, 1), ("PjtBudget", 3, 1), ("Slip", 2, 1)]
    if os.environ.get("ERP_WRITE_GW_SAMPLES") == "1":
        SAMPLES.parent.mkdir(parents=True, exist_ok=True)
        doc = {"_설명": "ERP가 시연 자료로 만든 IF-GW-02 요청 본문. 손으로 고치지 않는다. 만드는 방법은 옆 README.md",
               "drafts": got}
        SAMPLES.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    want = json.loads(SAMPLES.read_text(encoding="utf-8"))["drafts"]
    assert got == want, "ERP가 만드는 IF-GW-02 본문이 그룹웨어 견본과 다릅니다. 견본을 다시 만들고 그룹웨어 시험을 돌리십시오(파일 머리말)."
