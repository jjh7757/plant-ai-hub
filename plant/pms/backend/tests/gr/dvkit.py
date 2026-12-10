"""04 산출물 테스트 도우미: 사람·프로젝트·작업을 직접 만들고(`world`), 파일은 `tmp_path` 아래에만 쓰며, base64·행 도우미를 둔다."""

from __future__ import annotations

import base64

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.gr import deliv
from pms.modules.gr.models import DvDoc, DvKind
from pms.modules.sy.services import set_config

from .grkit import join, mkproj, mktask

L = "/api/v1/pms/gr"
P13, P14, P15, P16, P17, P18 = (f"{L}/04-{n}" for n in (13, 14, 15, 16, 17, 18))


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def kind_seq(s, name: str) -> int:
    return s.scalars(select(DvKind.kind_seq).where(DvKind.kind_name == name)).one()


@pytest.fixture()
def store(db, tmp_path):
    """첨부 저장 위치를 tmp_path로 바꾼다."""
    with db() as s:
        set_config("dv.store_root", str(tmp_path / "files"), session=s)
    return tmp_path / "files"


@pytest.fixture()
def world(db, make_user, store):
    """프로젝트 DV-1(사내)에 PM·PMO·팀원 둘·협력업체·조회·시스템 관리자 한 명씩, 프로젝트 밖의 사람 둘(일반, PMO 그룹).

    작업: `weld`(주요, 지정 종류 `용접 기록`, 담당 dev·par), `draw`(일반, 지정 `제작도면`, 담당 dev2), `free`(주요, 지정 없음), `key`(Key, 지정 `착수 검토 보고서`)."""
    u = dict(pm=make_user("dvpm", ["PM"]), pmo=make_user("dvpmo", ["PMO"]), dev=make_user("dvdev", ["GENERAL"]), dev2=make_user("dvdev2", ["GENERAL"]),
             par=make_user("dvpar", ["PARTNER"], kind="협력업체"), view=make_user("dvview", ["GENERAL"]), sysadm=make_user("dvsys", ["SYSADMIN"]),
             out=make_user("dvout", ["GENERAL"]), range=make_user("dvrange", ["PMO"]), pm2=make_user("dvpm2", ["PM"]))
    with db() as s:
        p = mkproj(s, "DV-1", pm=u["pm"], pmo=u["pmo"], name="청솔 산출물")
        join(s, p, u["dev"], "팀원")
        join(s, p, u["dev2"], "팀원")
        join(s, p, u["par"], "협력업체")
        join(s, p, u["view"], "조회")
        join(s, p, u["sysadm"], "조회")
        weld = mktask(s, p, "4.5.3 [2호기] 고압 모듈 용접", stage="제작", assignee=u["dev"], disp_id=453)
        weld.task_flag_cd, weld.deliv_kind_seq = code("2005", "주요", session=s), kind_seq(s, "용접 기록")
        from pms.modules.pj.models import WbTaskAssign

        s.add(WbTaskAssign(task_seq=weld.task_seq, user_seq=u["par"], unit_pct=100, is_main=False))
        draw = mktask(s, p, "제작도면 발행", stage="설계", assignee=u["dev2"], disp_id=210)
        draw.deliv_kind_seq = kind_seq(s, "제작도면")
        free = mktask(s, p, "열정산 검토", stage="설계", assignee=u["dev"], disp_id=211)
        free.task_flag_cd = code("2005", "주요", session=s)
        key = mktask(s, p, "착수 검토(GR1)", stage="착수", assignee=u["pm"], disp_id=101)
        key.task_flag_cd, key.deliv_kind_seq = code("2005", "Key", session=s), kind_seq(s, "착수 검토 보고서")
        o = mkproj(s, "DV-2", pm=u["pm2"], name="비공개 프로젝트")
        other = mktask(s, o, "남의 작업", stage="착수", assignee=u["pm2"])
        s.flush()
        u.update(pjt=p.pjt_seq, weld=weld.task_seq, draw=draw.task_seq, free=free.task_seq, key=key.task_seq, other=o.pjt_seq, other_task=other.task_seq)
    return u


def mkdoc(db, w, *, by: str = "pm", task: str | None = "weld", kind: str | None = None, title: str = "산출물", files: dict | None = None, **kw) -> int:
    """`deliv.create_doc`로 글을 만들고(선택) 파일을 올린다. `files`는 `{파일명: 바이트}`. 글의 `doc_seq`를 돌려준다."""
    with db() as s:
        tseq = w[task] if task else None
        if kind is None:
            from pms.modules.pj.models import WbTask

            t = s.get(WbTask, tseq) if tseq else None
            kind = "회의록"
            if t is not None and t.deliv_kind_seq:
                kind = s.get(DvKind, t.deliv_kind_seq).kind_name
        d = deliv.create_doc(s, user_seq=w[by], pjt_seq=w["pjt"], kind_seq=kind_seq(s, kind), title=title, task_seq=tseq, **kw)
        for name, data in (files or {}).items():
            deliv.add_file(s, user_seq=w[by], doc_seq=d.doc_seq, file_name=name, data=data)
        return d.doc_seq


def doc(db, doc_seq: int) -> DvDoc:
    with db() as s:
        d = s.get(DvDoc, doc_seq)
        s.expunge(d)
        return d


def q(c, base, cond=None, key=None, **kw):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    body.update(kw)
    return c.post(f"{base}/query", json=body)


def rows(r, sheet="sheet1"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


def act(c, base, action, key=None, rows_=None, **params):
    return c.post(f"{base}/actions/{action}", json={"key": key, "rows": rows_ or [], "params": params})


def codes(*pairs):
    """`("1008", "사내")` 목록 → 코드값 목록."""
    return [code(m, n) for m, n in pairs]
