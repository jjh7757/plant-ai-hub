"""05 테스트 공통 픽스처: `mfw`(시연 모양 프로젝트 하나와 사람들), `key`(IF-PMS-08을 보내는 연동 키)."""

import pytest
from sqlalchemy import select

from plant_common.integration import accounts

from pms.modules.sy.models import IfAccount

from .mfkit import build


@pytest.fixture()
def key(db):
    with db() as s:
        return accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())


@pytest.fixture()
def mfw(db, make_user):
    """PM·PMO·용접 담당 팀원(dev)·검사 담당 팀원(qa)·프로젝트 밖 사람(out)과 프로젝트 `MFW-1`."""
    u = dict(pm=make_user("mfpm", ["PM"]), pmo=make_user("mfpmo", ["PMO"]), dev=make_user("mfdev", ["GENERAL"]), qa=make_user("mfqa", ["GENERAL"]),
             out=make_user("mfout", ["GENERAL"]), pm2=make_user("mfpm2", ["PM"]))
    with db() as s:
        w = build(s, "MFW-1", pm=u["pm"], pmo=u["pmo"], dev=u["dev"], qa=u["qa"])
        u.update(w)
        u["mod_key"] = w["mod"].task_key
        u["keys"] = {i: t.task_key for i, t in w["tasks"].items()}
        u["tseq"] = {i: t.task_seq for i, t in w["tasks"].items()}
        u["final_key"] = w["final"].task_key
        u["gate_seq"] = {k: g.gate_seq for k, g in w["gates"].items()}
        for k in ("p", "mod", "tasks", "final", "gates"):
            u.pop(k)
    return u
