"""시연 seed — RT 영상 AI 선판독 장면(`qi/seed/s950_demo_rt_ai.py`, AI 09 10절 5단계): 2026-12-18 아침 `QI-2026-00132`(증발기 0004 2차 RT, 이음 031~038).

묶음·이음 8개·선판독 8줄·분류·무작위 확인(034만)·IF-AI-26 대기열 상태·첨부 해시. 판독·확정은 seed에 없다(시연에서 검사원이 한다).
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.ifm.models import IfLog, IfOutbox
from mes.modules.qi import nde_ai
from mes.modules.qi.models import QiInsp, QiNde, QiNdeAi, QiNdeJoint, QiReq
from mes.modules.sy.models import SyAttachFile, SyEnv

FILMS = Path(nde_ai.__file__).resolve().parents[2] / "demo_fixture" / "rt_films"
WANT = {"HPEV-CW-031": "흔적없음", "HPEV-CW-032": "흔적있음", "HPEV-CW-033": "흔적없음", "HPEV-CW-034": "흔적없음",
        "HPEV-CW-035": "흔적있음", "HPEV-CW-036": "흔적있음", "HPEV-CW-037": "확인불가", "HPEV-CW-038": "흔적있음"}


def _batch(s) -> QiInsp:
    return s.scalars(select(QiInsp).where(QiInsp.insp_no == "QI-2026-00132")).one()


def _by_joint(s, i) -> dict[str, QiNdeAi]:
    j = {r.joint_seq: r.joint_no for r in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq))}
    return {j[a.joint_seq]: a for a in s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq == i.insp_seq))}


def test_batch_and_joints(demo):  # 묶음 번호·요청·이음 8개·촬영 기록, 판독·확정은 없음
    with demo() as s:
        i = _batch(s)
        assert code_name(i.status, session=s) == "작성" and i.confirmed_at is None
        req = s.scalars(select(QiReq).where(QiReq.req_no == "QR202612160003")).one()
        assert i.req_seq == req.req_seq
        rows = {r.joint_no: r for r in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq))}
        assert sorted(rows) == sorted(WANT)
        assert all(code_name(r.judge, session=s) == "미판독" and r.media_cnt == 1 and r.attach_group_seq for r in rows.values())
        assert [str(rows[n].shot_at) for n in sorted(rows)][0] == "2026-12-18 08:55:00"
        assert str(rows["HPEV-CW-038"].shot_at) == "2026-12-18 09:12:30"
        n = s.scalars(select(QiNde).where(QiNde.insp_seq == i.insp_seq)).one()
        assert n.shoot_result_seq


def test_ai_rows_and_classes(demo):  # qi_nde_ai 8줄, 이음 분류, 판독 서버가 읽은 값 그대로
    with demo() as s:
        i = _batch(s)
        ai = _by_joint(s, i)
        assert len(ai) == 8 and s.scalar(select(QiNdeAi.ai_seq).where(QiNdeAi.insp_seq == i.insp_seq).limit(1))
        for no, want in WANT.items():
            assert nde_ai.classify([ai[no]], s) == want, no
        expect = json.loads((FILMS / "ai_results.json").read_text(encoding="utf-8"))
        assert ai["HPEV-CW-037"].reason == "띠없음" and ai["HPEV-CW-031"].reason is None
        for no, a in ai.items():
            r = expect["results"][f"{no}_1.jpg"]
            assert (None if a.film_score is None else float(a.film_score)) == r["film_score"] and len(json.loads(a.marks)) == len(r["marks"])
            assert a.model_cd == expect["model_cd"] and a.threshold_cd == expect["threshold_cd"]
            assert a.read_at is not None and a.read_at.date().isoformat() == "2026-12-18"
            assert a.read_at > s.get(QiNdeJoint, (i.insp_seq, a.joint_seq, 0)).shot_at
            assert not a.reader_viewed and not a.zoom_viewed and a.mismatch is None  # 판독 전


def test_only_034_picked(demo):  # 무작위 확인: 흔적없음 031·033·034 중 034만. 그 밖은 뽑히지 않음
    with demo() as s:
        ai = _by_joint(s, _batch(s))
        assert [n for n, a in ai.items() if a.sample_pick] == ["HPEV-CW-034"]
        i = _batch(s)
        j34 = next(a.joint_seq for n, a in ai.items() if n == "HPEV-CW-034")
        assert nde_ai.zoom_pending(i.insp_seq, j34, 0, s)  # 확대 보기를 열기 전에는 저장이 막힌다
        assert "확대" in nde_ai.check_zoom(i.insp_seq, j34, 0, "HPEV-CW-034", s)


def test_queue_not_failed(demo):  # IF-AI-26 8건(이음당 1건)이 모두 보낸 것(성공)이고 실패·대기가 없다
    with demo() as s:
        i = _batch(s)
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-AI-26")))
        assert len(rows) == 8 and {r.src_seq for r in rows} == {a.ai_seq for a in _by_joint(s, i).values()}
        assert {code_name(r.state, session=s) for r in rows} == {"성공"}
        assert all(r.last_error is None and r.done_at for r in rows)
        assert not [r for r in s.scalars(select(IfOutbox)) if code_name(r.state, session=s) in ("대기", "실패")]
        # 연동 기록: 보낸 IF-AI-26 8줄 + 받은 IF-AI-27 8줄(계정 hubr-to-mes)
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no.in_(["IF-AI-26", "IF-AI-27"]))))
        assert sum(1 for g in logs if g.if_no == "IF-AI-26") == 8
        got = [g for g in logs if g.if_no == "IF-AI-27"]
        assert len(got) == 8 and {g.account_id for g in got} == {"hubr-to-mes"}


def test_attach_hash_matches_films(demo):  # 첨부 해시 = films.json의 sha256 = 선판독 행의 file_hash, 파일 이름은 그림 이름 그대로
    with demo() as s:
        ai = _by_joint(s, _batch(s))
        for f in json.loads((FILMS / "films.json").read_text(encoding="utf-8")):
            a = ai[f["joint_no"]]
            row = s.get(SyAttachFile, (a.attach_group_seq, a.serl))
            assert row.file_name == f["file"] and row.file_hash == f["sha256"] == a.file_hash
            assert row.content_type == "image/jpeg"
            assert (FILMS / f["file"]).stat().st_size == f["bytes"]


def test_placeholder_images_have_no_request(demo):  # 앞선 시연 영상(자리표시 PNG)에는 선판독 행·요청이 없다 — 켠 뒤 찍은 8장만
    with demo() as s:
        i = _batch(s)
        assert s.scalars(select(SyEnv).where(SyEnv.env_key == "qi.ai_rt_enabled")).one().env_value == "1"
        others = list(s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq != i.insp_seq)))
        assert others == []
        assert {a.insp_seq for a in s.scalars(select(QiNdeAi))} == {i.insp_seq}
