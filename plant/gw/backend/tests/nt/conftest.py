"""알림(nt) 시험 공통 (필요한 것은 이 파일에만 둔다. 상위 `tests/conftest.py`는 고치지 않는다).

- `rule(...)`: 시험용 규칙 `AP-TST`(03의 영역 머리, 결재요청과 같은 모양)를 seed 도우미 `add_nt_rule`로 넣는다. 인자로 값을 바꾼다.
- `put(...)`: 새 세션에서 `nt_put`을 부르고 커밋한다. 만든 `item_seq` 목록.
- `items(rule_cd=None)`: 알림 행 목록. `mail_rows()`: 메일 기록 행 목록.
- 시험 안에서 등록한 `@nt_extractor`·`@nt_remind_check`는 끝나면 지운다. 월요일 09:00으로 시각을 고정하는 `monday` 픽스처.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock

from gw.modules.nt import hooks  # noqa: F401  (`IF-HOLD-AGED` 추출 처리를 시험 시작 전에 등록해 둔다)
from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtMail, NtRule, NtRuleRole
from gw.modules.nt.seed.s200_rules import add_nt_rule

MONDAY = datetime(2027, 1, 11, 9, 0, 0)  # 2027-01-11은 월요일


@pytest.fixture(autouse=True)
def _clean_registries():
    ex, rc = dict(nt.EXTRACTORS), dict(nt.REMIND_CHECKS)
    yield
    nt.EXTRACTORS.clear()
    nt.EXTRACTORS.update(ex)
    nt.REMIND_CHECKS.clear()
    nt.REMIND_CHECKS.update(rc)


@pytest.fixture()
def monday():
    clock.set_frozen(MONDAY)
    return MONDAY


@pytest.fixture()
def rule(db):
    def make(rule_cd="AP-TST", **kw):
        spec = dict(name="시험 결재요청", owner="03", importance="보통", mail_group="단독", screen=True, mail=True,
                    roles=["결재자", "대결자", "열람자", "기안자"], title="(전자결재) 결재요청",
                    head="[결재요청] {drafter_name} - {doc_title}",
                    lines=[("문서 제목", "{doc_title}"), ("기안자", "{drafter_name}"), ("의견", "{opinion}")],
                    link="/approval/docs/{doc_id}", subject="[결재요청] {doc_title}",
                    params={"drafter_name": "기안자", "doc_title": "문서 제목", "doc_id": "문서 ID", "opinion": "의견"})
        spec.update(kw)
        with db() as s:
            return add_nt_rule(s, rule_cd, spec.pop("name"), spec.pop("owner"), **spec).rule_seq

    return make


PARAMS = {"drafter_name": "황지민", "doc_title": "일반전표 0012", "doc_id": "GW20270115-000003", "opinion": "금액 확인 바람"}


@pytest.fixture()
def put(db):
    def _put(rule_cd, recipients, *, target=None, params=None, dedup="D1", **kw):
        with db() as s:
            return nt.nt_put(rule_cd, recipients, target, PARAMS if params is None else params, dedup, session=s, **kw)

    return _put


@pytest.fixture()
def items(db):
    def _items(rule_cd=None):
        with db() as s:
            q = select(NtItem).order_by(NtItem.item_seq)
            if rule_cd:
                q = q.join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd)
            rows = list(s.scalars(q))
            s.expunge_all()
            return rows

    return _items


@pytest.fixture()
def mail_rows(db):
    def _rows():
        with db() as s:
            rows = list(s.scalars(select(NtMail).order_by(NtMail.mail_seq)))
            s.expunge_all()
            return rows

    return _rows
