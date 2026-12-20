"""RT 영상 AI 선판독의 MES 쪽(AI 09 4·5절, 연동 계약 IF-AI-26·27·28).

- 보내기(IF-AI-26): 촬영 기록 저장 때 영상마다 `qi_nde_ai` 행과 이음 단위 대기열 건. 설정 끔·중복·사진 아닌 파일.
- 내주기(IF-AI-28): 계정, 404, 등급·출처 403, 해시 불일치 409, 연동 기록에 영상 본문이 없음.
- 받기(IF-AI-27): 형식 422(통째 거절), 건너뜀, marks 50개, `qi_nde_ai` 말고는 안 바뀜, 계정 403.
- 엇갈림과 알림(5.4절), 화면(5.2·5.3절: 칸·정렬 순번·처음엔 표시 끔·무작위 확인).
허브는 가짜다(서명한 요청을 직접 만든다). 영상은 바이트를 만들어 쓴다.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re

import pymupdf
import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from mes.modules.ifm.models import IfAccount, IfLog, IfOutbox
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_ai
from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiNde, QiNdeAi, QiNdeJoint
from mes.modules.sy.models import SyAttachFile, SyEnv

from .helpers import item_seq, make_cert, outbox_rows, pop_env, pop_start, rec_scene

READ, RESULT, EXEC = "hub-to-mes", "hubr-to-mes", "hubx-to-mes"
U28 = "/if/v1/mes/ai/nde-media/{}"
U27 = "/if/v1/mes/ai/rt-results"
POP = "/api/v1/pop/qi/nde"


def png(w: int = 64, h: int = 32, fill: int = 90) -> bytes:
    px = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, w, h), False)
    px.set_rect(px.irect, (fill,))
    return px.tobytes("png")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def setenv(s, key: str, value: str) -> None:
    s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value


def _sys(worker=None, channel="관리화면"):
    return Actor(who=None, user_seq=1, worker_seq=worker, channel=channel)


@pytest.fixture()
def hub(db, client):
    """허브 계정들의 서명 키. `call(url, account=, body=)` — body가 있으면 POST, 없으면 GET."""
    keys = {}
    with db() as s:
        for acc in (READ, RESULT, EXEC):
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == acc)).one()
            keys[acc] = derive_sign_key(accounts.issue_key(a, overlap_min=0))
        e = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        keys["erp-to-mes"] = derive_sign_key(accounts.issue_key(e, overlap_min=0))

    def call(url: str, *, account: str = READ, body=None, rid: str | None = None):
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        h = sign_headers(account, keys[account], raw, method=method, url=url, request_id=rid)
        if method == "GET":
            return client.get(url, headers=h)
        h["Content-Type"] = "application/json; charset=utf-8"
        return client.post(url, content=raw, headers=h)

    return call


class Rig:
    """RT 묶음 하나: 이음 `n`개, 판독 자격이 있는 검사원, 촬영 기록 도우미."""

    def __init__(self, s, tag: str, n: int = 2):
        self.s = s
        self.sc = rec_scene(s, tag, n_joints=n)
        self.reader = make_reader_for(s, tag)
        b = nde.nde_batch_create({"wo_seq": self.sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"),
                                  "joints": [{"joint_seq": j.joint_seq} for j in self.sc.joints], "technique": "X선",
                                  "media_kind": "디지털(CR·DR)"}, actor=_sys(self.reader), session=s)
        self.insp = b["head"]["insp_seq"]
        self.joints = [j.joint_seq for j in self.sc.joints]
        self.data: dict[int, bytes] = {}

    def shoot(self, joint_seq: int, files: list[tuple[str, bytes]], *, media_no: str = "F-1", channel="관리화면"):
        rows = [{"joint_seq": joint_seq, "media_no": media_no, "files": [{"name": nm_, "data_b64": b64(d)} for nm_, d in files]}]
        return nde.nde_shots(self.insp, rows, actor=_sys(self.reader, channel), session=self.s)

    def ai(self, joint_seq: int | None = None) -> list[QiNdeAi]:
        q = select(QiNdeAi).where(QiNdeAi.insp_seq == self.insp).order_by(QiNdeAi.ai_seq)
        if joint_seq:
            q = q.where(QiNdeAi.joint_seq == joint_seq)
        return list(self.s.scalars(q))

    def read(self, joint_seq: int, judge: str, channel="관리화면"):
        row = {"joint_seq": joint_seq, "judge": judge}
        if judge == "불합격":
            row.update(defect_type_cd="DT03", ind_location="3시", ind_size_mm="5")
        return nde.nde_reads(self.insp, [row], actor=_sys(self.reader, channel), session=self.s)

    def confirm(self):
        return ins.insp_confirm(self.insp, actor=_sys(self.reader), session=self.s)


def make_reader_for(s, tag: str) -> int:
    from .helpers import make_reader

    return make_reader(s, f"TQAI{tag}")


def result_row(ai_seq: int, status: str = "흔적없음", *, marks=None, reason=None, score=0.1234):
    return {"attach_seq": ai_seq, "status": status, "reason": reason, "film_score": score, "marks": marks or [], "model_cd": "rt-r50-20261215",
            "threshold_cd": "miss_low", "read_at": "2027-01-18T09:01:02"}


def mark(x=10, y=20, w=30, h=40, score=0.8, kind="기공"):
    return {"x": x, "y": y, "w": w, "h": h, "score": score, "kind": kind, "kind_cd": "pore"}


def deliver(hub, rig, ai_rows, status_by: dict[int, tuple] | None = None, rid: str | None = None):
    """`rig.ai()` 중 지정한 영상의 결과를 IF-AI-27로 보낸다. `status_by` = {ai_seq: (상태, marks)}."""
    rid = rid or ai_rows[0].request_id
    results = []
    for a in ai_rows:
        st, mk = (status_by or {}).get(a.ai_seq, ("흔적없음", []))
        results.append(result_row(a.ai_seq, st, marks=mk))
    return hub(U27, account=RESULT, body={"request_id": rid, "results": results})


# ================================================================ IF-AI-26 보내기

def test_shots_make_rows_and_one_request_per_joint(db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "S1", 2)
        r.shoot(r.joints[0], [("a.png", png(64, 32)), ("b.png", png(64, 33))])
        r.shoot(r.joints[1], [("c.png", png(80, 40))])
        rows = r.ai()
        assert len(rows) == 3 and {code_name(a.status, session=s) for a in rows} == {"대기"}
        assert [a.joint_seq for a in rows] == [r.joints[0], r.joints[0], r.joints[1]]
        files = {(f.attach_group_seq, f.serl): f for f in s.scalars(select(SyAttachFile))}
        for a in rows:  # 행에 첨부 키와 해시가 있다
            f = files[(a.attach_group_seq, a.serl)]
            assert a.file_hash == f.file_hash and a.repair_rev == 0 and not (a.reader_viewed or a.sample_pick or a.zoom_viewed)
        ob = outbox_rows(s, if_no="IF-AI-26")
        assert len(ob) == 2 and {o["state"] for o in ob} == {"대기"} and all(o["path"] == "/if/v1/hub/rt/requests" for o in ob)
        b0 = ob[0]["body"]
        assert re.fullmatch(r"[\w.\-:]{1,40}", b0["request_id"]) and b0["request_id"] == ob[0]["if_key"]
        assert b0["insp_seq"] == r.insp and b0["joint_seq"] == r.joints[0] and b0["repair_rev"] == 0 and b0["joint_no"] == r.sc.joints[0].joint_no
        assert b0["stage"] and len(b0["stage"]) <= 20
        assert [im["attach_seq"] for im in b0["images"]] == [rows[0].ai_seq, rows[1].ai_seq]  # 연동의 attach_seq = ai_seq
        for im, a in zip(b0["images"], rows[:2]):
            assert set(im) == {"attach_seq", "sha256", "sec_grade", "data_origin"} and im["sha256"] == a.file_hash
            assert re.fullmatch(r"[0-9a-f]{64}", im["sha256"]) and im["sec_grade"] in (1, 2, 3, 4) and im["data_origin"] == 1
        assert "data_b64" not in json.dumps(b0)  # 영상은 보내지 않는다


def test_disabled_makes_nothing(db, d0118):
    with db() as s:
        r = Rig(s, "S2", 1)  # 기본은 끔
        assert nde_ai.enabled(s) is False
        r.shoot(r.joints[0], [("a.png", png())])
        assert r.ai() == [] and outbox_rows(s, if_no="IF-AI-26") == []


def test_reshoot_sends_only_new_files_with_new_request_id(db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "S3", 1)
        j = r.joints[0]
        r.shoot(j, [("a.png", png(64, 32))])
        r.shoot(j, [("a.png", png(64, 32))], media_no="F-1")  # 같은 파일을 다시 올리면 새 파일로 붙는다 → 새 요청
        assert len(r.ai()) == 2
        ob = outbox_rows(s, if_no="IF-AI-26")
        assert [o["if_key"] for o in ob] == [f"RT-{r.insp}-{j}-R0-1", f"RT-{r.insp}-{j}-R0-2"]
        assert [len(o["body"]["images"]) for o in ob] == [1, 1]
        # 새 파일 없이 다시 저장하면 아무것도 쌓지 않는다(이미 행이 있는 파일은 다시 보내지 않는다)
        before = len(r.ai())
        nde.nde_shots(r.insp, [{"joint_seq": j, "media_no": "F-2"}], actor=_sys(r.reader), session=s)
        assert len(r.ai()) == before and len(outbox_rows(s, if_no="IF-AI-26")) == 2


def test_non_image_files_are_left_out(db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "S4", 1)
        j = r.joints[0]
        r.shoot(j, [("note.pdf", b"%PDF-1.4 x"), ("a.png", png())])
        rows = r.ai()
        assert len(rows) == 1
        f = s.get(SyAttachFile, (rows[0].attach_group_seq, rows[0].serl))
        assert f.file_name == "a.png" and f.content_type == "image/png"
        assert len(outbox_rows(s, if_no="IF-AI-26")[0]["body"]["images"]) == 1
        r.shoot(j, [("only.pdf", b"%PDF-1.4 y")])  # 사진이 하나도 없으면 요청 자체가 없다
        assert len(outbox_rows(s, if_no="IF-AI-26")) == 1


def test_request_id_fits_for_large_numbers(db):
    rid = f"RT-{2**31 - 1}-{2**31 - 1}-R12-12"
    assert len(rid) <= 40 and re.fullmatch(r"[\w.\-:]{1,40}", rid)


# ================================================================ IF-AI-28 내주기

def _one(db, tag: str, data: bytes | None = None, **env):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, tag, 1)
        r.shoot(r.joints[0], [("a.png", data or png())])
        a = r.ai()[0]
        return r.insp, r.joints[0], a.ai_seq, a.attach_group_seq, a.serl


def test_media_served_to_hub_account_only(hub, db, d0118):
    data = png(70, 35)
    _insp, _j, ai, _g, _sl = _one(db, "M1", data)
    r = hub(U28.format(ai))
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"attach_seq", "sha256", "content_type", "data_b64"} and b["attach_seq"] == ai
    assert b["sha256"] == hashlib.sha256(data).hexdigest() and b["content_type"] == "image/png" and base64.b64decode(b["data_b64"]) == data
    assert hub(U28.format(ai), account=RESULT).status_code == 403  # 결과 쓰기 계정은 영상을 못 가져간다
    assert hub(U28.format(ai), account=EXEC).status_code == 403
    assert hub(U28.format(ai), account="erp-to-mes").status_code == 403


def test_media_unknown_number_and_deleted_file_are_404(hub, db, d0118):
    _insp, _j, ai, g, sl = _one(db, "M2")
    assert hub(U28.format(ai + 999)).status_code == 404
    assert hub(U28.format("abc")).status_code == 404
    with db() as s:
        s.get(SyAttachFile, (g, sl)).is_deleted = True
    r = hub(U28.format(ai))
    assert r.status_code == 404 and r.json()["code"] == "file_deleted"


def test_media_file_missing_on_disk_is_404(hub, db, app, d0118):
    from pathlib import Path

    _insp, _j, ai, g, sl = _one(db, "M3")
    with db() as s:
        key = s.get(SyAttachFile, (g, sl)).storage_key
    (Path(app.state.settings.attach_dir) / key).unlink()
    assert hub(U28.format(ai)).status_code == 404


def test_media_hash_mismatch_is_409(hub, db, app, d0118):
    from pathlib import Path

    _insp, _j, ai, g, sl = _one(db, "M4")
    with db() as s:
        key = s.get(SyAttachFile, (g, sl)).storage_key
    p = Path(app.state.settings.attach_dir) / key
    p.write_bytes(p.read_bytes() + b"tamper")  # 저장소의 바이트가 바뀌었다
    r = hub(U28.format(ai))
    assert r.status_code == 409 and r.json()["code"] == "hash_mismatch" and "data_b64" not in r.text


@pytest.mark.parametrize("tag,grade,origin,ok", [("G1", "통제기술", "자사", False), ("G2", "대외비", "자사", True), ("G3", "사내", "발주처 제공", False),
                                                 ("G4", "사내", "라이선서 제공", False), ("G5", "공개", "자사", True)])
def test_media_grade_and_origin_gate(hub, db, d0118, tag, grade, origin, ok):
    _insp, _j, ai, g, sl = _one(db, tag)
    with db() as s:
        f = s.get(SyAttachFile, (g, sl))
        f.sec_grade = code("1511", grade, session=s)
        f.data_origin = code("1512", origin, session=s)
    r = hub(U28.format(ai))
    assert (r.status_code == 200) is ok, r.text
    if not ok:
        assert r.status_code == 403 and r.json()["code"] == "forbidden_grade" and "data_b64" not in r.text


def test_media_body_never_lands_in_if_log(hub, db, d0118):
    data = png(90, 45, fill=200)
    _insp, _j, ai, *_ = _one(db, "L1", data)
    from mes.modules.ifm.services import IN_BY_IF

    assert IN_BY_IF["IF-AI-28"].log_summary is True  # 등급과 상관없이 본문은 요약만 남기는 장치(`log_body`의 always_summary)
    assert hub(U28.format(ai)).status_code == 200
    secret = b64(data)
    with db() as s:
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-28")))
        assert logs and all(lg.http_status == 200 and lg.account_id == READ and lg.if_key == str(ai) for lg in logs)
        for lg in logs:  # 어느 칸에도 영상 본문(base64)이 없다
            dump = json.dumps({c.key: str(getattr(lg, c.key)) for c in lg.__mapper__.column_attrs}, ensure_ascii=False)
            assert secret[:60] not in dump and "data_b64" not in dump and "iVBOR" not in dump
        assert all(lg.body is None or len(lg.body) < 500 for lg in logs)


# ================================================================ IF-AI-27 받기

def test_results_update_only_qi_nde_ai(hub, db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "R1", 2)
        r.shoot(r.joints[0], [("a.png", png()), ("b.png", png(65, 32))])
        r.shoot(r.joints[1], [("c.png", png(66, 32))])
        rows = r.ai(r.joints[0])
        snap = lambda: json.dumps([[{c.key: str(getattr(o, c.key)) for c in o.__mapper__.column_attrs} for o in s.scalars(select(m))]  # noqa: E731
                                   for m in (QiInsp, QiNde, QiNdeJoint)], ensure_ascii=False)
        before = snap()
        ids = (r.insp, r.joints[0], [a.ai_seq for a in rows], r.ai(r.joints[1])[0].ai_seq, rows[0].request_id)
    insp, j0, seqs, other, rid = ids
    body = {"request_id": rid, "results": [result_row(seqs[0], "흔적있음", marks=[mark(), mark(5, 6, 7, 8, 0.4, "균열")], score=0.7123),
                                           result_row(seqs[1], "확인불가", reason="띠없음", score=None)]}
    resp = hub(U27, account=RESULT, body=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["processed"] == 2 and resp.json()["skipped"] == 0
    with db() as s:
        a, b = (s.get(QiNdeAi, x) for x in seqs)
        assert code_name(a.status, session=s) == "흔적있음" and a.reason is None and float(a.film_score) == 0.7123
        assert [m["kind"] for m in json.loads(a.marks)] == ["기공", "균열"] and a.model_cd == "rt-r50-20261215" and a.threshold_cd == "miss_low"
        assert str(a.read_at) == "2027-01-18 09:01:02"
        assert code_name(b.status, session=s) == "확인불가" and b.reason == "띠없음" and b.film_score is None
        assert code_name(s.get(QiNdeAi, other).status, session=s) == "대기"  # 다른 요청의 영상은 그대로
        after = json.dumps([[{c.key: str(getattr(o, c.key)) for c in o.__mapper__.column_attrs} for o in s.scalars(select(m))]
                            for m in (QiInsp, QiNde, QiNdeJoint)], ensure_ascii=False)
        assert before == after  # 검사 기록(`qi_insp`·`qi_nde`·`qi_nde_joint`)은 한 칸도 안 바뀐다


def test_results_bad_shape_rejects_whole_request(hub, db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "R2", 1)
        r.shoot(r.joints[0], [("a.png", png()), ("b.png", png(65, 32))])
        rows = r.ai()
        seqs, rid = [a.ai_seq for a in rows], rows[0].request_id
    good = result_row(seqs[0], "흔적없음")
    bads = [
        {**result_row(seqs[1]), "status": "합격"},
        {**result_row(seqs[1]), "status": "대기"},
        {**result_row(seqs[1], "실패"), "reason": "이상한사유"},
        {**result_row(seqs[1]), "marks": [{"x": 1, "y": 2}]},
        {**result_row(seqs[1]), "marks": "많음"},
        {**result_row(seqs[1]), "film_score": "높음"},
        {**result_row(seqs[1]), "film_score": 7},
        {**result_row(seqs[1]), "read_at": "어제"},
        {**result_row(seqs[1]), "attach_seq": 0},
        {**result_row(seqs[1]), "attach_seq": seqs[0]},  # 겹침
    ]
    for bad in bads:
        resp = hub(U27, account=RESULT, body={"request_id": rid, "results": [good, bad]})
        assert resp.status_code == 422, (bad, resp.text)
    for body in ({"results": [good]}, {"request_id": rid}, {"request_id": rid, "results": []}, {"request_id": rid, "results": "x"}, {"request_id": 7, "results": [good]}):
        assert hub(U27, account=RESULT, body=body).status_code == 422, body
    with db() as s:  # 한 줄이라도 틀리면 좋은 줄도 적용하지 않는다
        assert {code_name(s.get(QiNdeAi, x).status, session=s) for x in seqs} == {"대기"}


def test_results_skip_unknown_numbers_and_wrong_request(hub, db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "R3", 2)
        r.shoot(r.joints[0], [("a.png", png())])
        r.shoot(r.joints[1], [("b.png", png(65, 32))])
        a, b = r.ai()
        ids = (a.ai_seq, a.request_id, b.ai_seq)
    a_seq, a_rid, b_seq = ids
    resp = hub(U27, account=RESULT, body={"request_id": a_rid, "results": [result_row(a_seq), result_row(b_seq), result_row(99999)]})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["processed"] == 1 and body["skipped"] == 2  # 다른 요청의 번호·모르는 번호는 건너뛴다
    with db() as s:
        assert code_name(s.get(QiNdeAi, a_seq).status, session=s) == "흔적없음" and code_name(s.get(QiNdeAi, b_seq).status, session=s) == "대기"


def test_results_keep_only_50_marks_highest_first(hub, db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "R4", 1)
        r.shoot(r.joints[0], [("a.png", png())])
        a = r.ai()[0]
        seq, rid = a.ai_seq, a.request_id
    marks = [mark(x=i, score=round(i / 100, 2)) for i in range(60)]
    assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq, "흔적있음", marks=marks)]}).status_code == 200
    with db() as s:
        kept = json.loads(s.get(QiNdeAi, seq).marks)
        assert len(kept) == 50 and kept[0]["score"] == 0.59 and min(m["score"] for m in kept) == 0.1


def test_results_account_and_replay(hub, db, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        r = Rig(s, "R5", 1)
        r.shoot(r.joints[0], [("a.png", png())])
        a = r.ai()[0]
        seq, rid = a.ai_seq, a.request_id
    body = {"request_id": rid, "results": [result_row(seq)]}
    for acc in (READ, EXEC, "erp-to-mes"):
        assert hub(U27, account=acc, body=body).status_code == 403, acc
    ok = "11111111-1111-4111-8111-111111111111"
    assert hub(U27, account=RESULT, body=body, rid=ok).status_code == 200
    assert hub(U27, account=RESULT, body=body, rid=ok).status_code == 409  # 같은 요청 ID
    assert hub(U27, account=RESULT, body=body).status_code == 200  # 같은 내용을 새 요청으로 다시 보내도 같은 결과(덮어쓰기)


# ================================================================ 엇갈림(5.4절)

def _qa_and_admin(db, make_user, make_plant):
    """품질책임자(그 공장을 읽는다)와 시스템 관리자 계정."""
    from ..md.helpers import grant_plants

    qa = make_user("tqaq", ["QAMGR"])
    grant_plants(db, qa.worker_seq, rw=[make_plant("P1")])  # 시연 공장 P1: 작업반 WC170-A가 있는 공장
    sa = make_user("tqas", ["SYSADMIN"])
    return qa.user_seq, sa.user_seq


def _check_alert(s, qa: int, sa: int, insp: int) -> None:
    from mes.modules.sy import services as _sy

    al = _alerts(s)
    got = sorted(a.recipient_user_seq for a in al)
    assert len(got) == len(set(got)) and {qa, sa} <= set(got)  # 한 사람에게 한 번
    allowed = set(_sy.group_members("QAMGR", session=s)) | set(_sy.group_members("SYSADMIN", session=s))
    assert set(got) <= allowed  # 품질책임자·시스템 관리자 밖의 사람에게는 가지 않는다
    assert all(a.link_url.startswith("#/s/05-09?insp_no=") and "AI는 흔적없음" in a.message and a.ref_seq == insp for a in al)


def _alerts(s):
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "QI-AI-MISS")).one()
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq).order_by(NtItem.item_seq)))


def test_mismatch_miss_and_trace_pass_with_alert(hub, db, d0118, make_user, make_plant):
    qa, sa = _qa_and_admin(db, make_user, make_plant)
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", "0")
        r = Rig(s, "X1", 4)
        for j in r.joints:
            r.shoot(j, [("a.png", png(64 + j % 7, 32))])
        rows = [r.ai(j)[0] for j in r.joints]
        info = (r.insp, r.joints, [a.ai_seq for a in rows], rows[0].request_id)
        rids = [a.request_id for a in rows]
    insp, joints, seqs, _ = info
    state = {0: "흔적없음", 1: "흔적있음", 2: "흔적없음", 3: "흔적있음"}  # 이음 → AI 분류
    for k, rid in enumerate(rids):
        assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seqs[k], state[k], marks=[mark()] if state[k] == "흔적있음" else [])]}).status_code == 200
    with db() as s:
        r = Rig.__new__(Rig)
        r.s, r.insp, r.joints = s, insp, joints
        r.reader = s.get(QiNde, insp).reader_seq or make_reader_for(s, "X1b")
        nde.nde_reads(insp, [{"joint_seq": joints[0], "judge": "불합격", "defect_type_cd": "DT03", "ind_location": "3시", "ind_size_mm": "5"},  # AI 없음 ↔ 불합격
                             {"joint_seq": joints[1], "judge": "합격"},  # AI 있음 ↔ 합격
                             {"joint_seq": joints[2], "judge": "합격"},  # 일치
                             {"joint_seq": joints[3], "judge": "보류"}],  # AI 있음 ↔ 보류: 일치
                      actor=_sys(r.reader), session=s)
        assert _alerts(s) == []  # 확정 전에는 엇갈림을 정하지 않는다
        ins.insp_confirm(insp, actor=_sys(r.reader), session=s)
        mm = {a.joint_seq: code_name(a.mismatch, session=s) if a.mismatch else None for a in s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq == insp))}
        assert mm == {joints[0]: "놓침", joints[1]: "흔적합격", joints[2]: None, joints[3]: None}
        _check_alert(s, qa, sa, insp)  # 놓침 하나에만 즉시 알림: 품질책임자와 시스템 관리자
        assert nde_ai.mismatch_counts(s, insp) == {"놓침": 1, "흔적합격": 1}
        # 검사 기록(IF-MES-07)에는 AI가 없다
        for o in outbox_rows(s, if_no="IF-MES-07"):
            assert not any(k.startswith("ai_") or k == "mismatch" for k in o["body"])


def test_mismatch_uses_all_images_of_a_joint(hub, db, d0118, make_user, make_plant):
    _qa_and_admin(db, make_user, make_plant)
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", "0")
        r = Rig(s, "X2", 2)
        r.shoot(r.joints[0], [("a.png", png(64, 32)), ("b.png", png(65, 32))])
        r.shoot(r.joints[1], [("c.png", png(66, 32)), ("d.png", png(67, 32))])
        a1, a2 = r.ai(r.joints[0]), r.ai(r.joints[1])
        seqs = ([x.ai_seq for x in a1], [x.ai_seq for x in a2])
        rids = (a1[0].request_id, a2[0].request_id)
        insp, joints = r.insp, r.joints
        reader = r.reader
    # 이음 0: 한 장은 흔적있음, 한 장은 흔적없음 → 흔적있음. 이음 1: 두 장 모두 흔적없음 → 흔적없음
    assert hub(U27, account=RESULT, body={"request_id": rids[0], "results": [result_row(seqs[0][0], "흔적있음", marks=[mark()]), result_row(seqs[0][1])]}).status_code == 200
    assert hub(U27, account=RESULT, body={"request_id": rids[1], "results": [result_row(seqs[1][0]), result_row(seqs[1][1])]}).status_code == 200
    with db() as s:
        nde.nde_reads(insp, [{"joint_seq": joints[0], "judge": "합격"},
                             {"joint_seq": joints[1], "judge": "불합격", "defect_type_cd": "DT03", "ind_location": "6시", "ind_size_mm": "4"}],
                      actor=_sys(reader), session=s)
        ins.insp_confirm(insp, actor=_sys(reader), session=s)
        got = {j: {code_name(a.mismatch, session=s) if a.mismatch else None for a in s.scalars(select(QiNdeAi).where(QiNdeAi.joint_seq == j))} for j in joints}
        assert got == {joints[0]: {"흔적합격"}, joints[1]: {"놓침"}}  # 영상마다가 아니라 이음 단위로 같은 값


def test_result_after_confirm_computes_mismatch_then(hub, db, d0118, make_user, make_plant):
    qa, sa = _qa_and_admin(db, make_user, make_plant)
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", "0")
        r = Rig(s, "X3", 1)
        r.shoot(r.joints[0], [("a.png", png())])
        a = r.ai()[0]
        seq, rid = a.ai_seq, a.request_id
        r.read(r.joints[0], "불합격")
        r.confirm()  # 결과가 오기 전에 확정
        assert a.mismatch is None and _alerts(s) == []
    assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq, "흔적없음")]}).status_code == 200
    with db() as s:
        assert code_name(s.get(QiNdeAi, seq).mismatch, session=s) == "놓침"
        _check_alert(s, qa, sa, s.get(QiNdeAi, seq).insp_seq)
        n_alerts = len(_alerts(s))
    assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq, "흔적없음")]}).status_code == 200  # 다시 와도 알림은 한 번
    with db() as s:
        assert len(_alerts(s)) == n_alerts


def test_cancel_clears_mismatch(db, hub, d0118):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", "0")
        r = Rig(s, "X4", 1)
        r.shoot(r.joints[0], [("a.png", png())])
        a = r.ai()[0]
        seq, rid = a.ai_seq, a.request_id
    assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq, "흔적없음")]}).status_code == 200
    with db() as s:
        r = Rig.__new__(Rig)
        r.s = s
        a = s.get(QiNdeAi, seq)
        reader = make_reader_for(s, "X4b")
        nde.nde_reads(a.insp_seq, [{"joint_seq": a.joint_seq, "judge": "불합격", "defect_type_cd": "DT03", "ind_location": "1시", "ind_size_mm": "3"}],
                      actor=_sys(reader), session=s)
        ins.insp_confirm(a.insp_seq, actor=_sys(reader), session=s)
        assert code_name(a.mismatch, session=s) == "놓침"
        ins.insp_cancel(a.insp_seq, "시험 취소", actor=_sys(reader), session=s)
        assert a.mismatch is None


# ================================================================ 화면(POP 5.2·5.3절)

def _pop_scene(db, monkeypatch, pop_worker, pop_login, tag: str, *, pct: str = "0", n: int = 3):
    pop_env(monkeypatch, db)
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", pct)
        sc = rec_scene(s, tag, n_joints=n)
        wo, rt = sc.wos["P70"].wo_seq, item_seq(s, "RT")
        joints = [j.joint_seq for j in sc.joints]
        nos = [j.joint_no for j in sc.joints]
    shooter = pop_worker(f"TQ{tag}1", groups=("WORKER",))
    reader = pop_worker(f"TQ{tag}2", groups=("INSPECTOR",))
    with db() as s:
        make_cert(s, reader, "RT", "Level II", no=f"TC-{tag}-RT")
    cs, cr = pop_login(f"TQ{tag}1"), pop_login(f"TQ{tag}2")
    k = cs.post(f"{POP}/batches", json={"wo_seq": wo, "insp_item_seq": rt, "all": True}).json()["head"]["insp_seq"]
    pop_start(db, wo, shooter, cs)
    pop_start(db, wo, reader, cr)
    for n_, j in enumerate(joints):
        r = cs.post(f"{POP}/batches/{k}/shots", json={"rows": [{"joint_seq": j, "media_no": f"{n_}-1",
                                                               "files": [{"name": f"{n_}.png", "data_b64": b64(png(64 + n_, 32))}]}]})
        assert r.status_code == 200, r.text
    return wo, k, joints, nos, cr


def _ai_by_joint(db, k):
    with db() as s:
        return {a.joint_seq: (a.ai_seq, a.request_id) for a in s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq == k))}


def test_pop_list_has_ai_column_and_rank(db, hub, monkeypatch, pop_worker, pop_login, d0118):
    wo, k, joints, nos, cr = _pop_scene(db, monkeypatch, pop_worker, pop_login, "UA")
    by = _ai_by_joint(db, k)
    # 결과 전: 영상이 있으면 대기
    v = cr.get(POP, params={"wo": wo}).json()
    assert [j["ai_text"] for j in v["batch"]["joints"]] == ["대기"] * 3
    send = lambda j, st, mk=(): hub(U27, account=RESULT, body={"request_id": by[j][1], "results": [result_row(by[j][0], st, marks=list(mk))]})  # noqa: E731
    assert send(joints[0], "흔적없음").status_code == 200
    assert send(joints[1], "흔적있음", [mark(), mark(1, 1, 5, 5, 0.3)]).status_code == 200
    assert send(joints[2], "확인불가").status_code == 200
    v = cr.get(POP, params={"wo": wo}).json()
    js = {j["joint_no"]: j for j in v["batch"]["joints"]}
    assert js[nos[0]]["ai_text"] == "없음" and js[nos[1]]["ai_text"] == "흔적 2" and js[nos[2]]["ai_text"] == "확인불가"
    assert [js[n]["ai_rank"] for n in nos] == [2, 0, 1]
    assert [j["joint_no"] for j in sorted(v["batch"]["joints"], key=lambda j: (j["ai_rank"], j["joint_no"]))] == [nos[1], nos[2], nos[0]]  # [선판독 순]
    assert js[nos[0]]["judge_name"] == "미판독"  # 판정 칸은 AI가 채우지 않는다
    off = send(joints[0], "꺼짐")
    assert off.status_code == 200
    assert {j["joint_no"]: j["ai_text"] for j in cr.get(POP, params={"wo": wo}).json()["batch"]["joints"]}[nos[0]] == "없음(꺼짐)"


def test_pop_joint_view_marks_first_view_and_draws_boxes_data(db, hub, monkeypatch, pop_worker, pop_login, d0118):
    wo, k, joints, nos, cr = _pop_scene(db, monkeypatch, pop_worker, pop_login, "UB", n=1)
    by = _ai_by_joint(db, k)
    seq, rid = by[joints[0]]
    assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq, "흔적있음", marks=[mark(10, 20, 30, 40, 0.81)])]}).status_code == 200
    v1 = cr.get(f"{POP}/joints/{joints[0]}", params={"batch": k}).json()
    ai = v1["ai"][0]
    assert ai["ai_seq"] == seq and ai["status"] == "흔적있음" and ai["first_view"] is True  # 처음 여는 영상: 화면이 표시를 끈 채로 연다
    assert (ai["img_w"], ai["img_h"]) == (64, 32)  # 상자는 원본 화소 기준이라 원본 크기도 준다
    assert ai["marks"][0]["x"] == 10 and ai["marks"][0]["kind"] == "기공" and ai["marks"][0]["score"] == 0.81
    with db() as s:
        assert s.get(QiNdeAi, seq).reader_viewed is True
    v2 = cr.get(f"{POP}/joints/{joints[0]}", params={"batch": k}).json()
    assert v2["ai"][0]["first_view"] is False  # 다시 열면 표시를 켠 채로


def test_pop_random_check_blocks_save_until_zoom_and_never_announces(db, hub, monkeypatch, pop_worker, pop_login, d0118):
    wo, k, joints, nos, cr = _pop_scene(db, monkeypatch, pop_worker, pop_login, "UC", pct="100", n=2)
    by = _ai_by_joint(db, k)
    for j in joints:
        assert hub(U27, account=RESULT, body={"request_id": by[j][1], "results": [result_row(by[j][0], "흔적없음")]}).status_code == 200
    with db() as s:
        assert all(a.sample_pick for a in s.scalars(select(QiNdeAi).where(QiNdeAi.insp_seq == k)))  # 100%면 모두 뽑힌다
    # 화면으로 가는 어느 응답에도 뽑힘 여부가 없다
    for url, params in ((POP, {"wo": wo}), (f"{POP}/batches/{k}", None), (f"{POP}/joints/{joints[0]}", {"batch": k})):
        text = cr.get(url, params=params).text
        assert "sample" not in text and "zoom" not in text and "pick" not in text, url
    r = cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[0], "judge": "합격"}]})
    assert r.status_code == 422 and "확대" in r.text and "뽑" not in r.text and "무작위" not in r.text and "표본" not in r.text
    with db() as s:
        assert code_name(s.get(QiNdeJoint, (k, joints[0], 0)).judge, session=s) == "미판독"  # 저장되지 않았다
    # 아직 확대 보기를 열지 않은 다른 이음은 영향이 없다(그 이음도 뽑혔으므로 막힌다). 확대 보기를 연 이음만 저장된다
    assert cr.post(f"{POP}/ai/{by[joints[0]][0]}/seen", json={"zoom": True}).json() == {"ok": True}
    assert cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[0], "judge": "합격"}]}).status_code == 200
    assert cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[1], "judge": "합격"}]}).status_code == 422
    # 그냥 영상을 연 것(zoom 없음)은 확대 보기가 아니다
    assert cr.post(f"{POP}/ai/{by[joints[1]][0]}/seen", json={}).status_code == 200
    assert cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[1], "judge": "합격"}]}).status_code == 422
    assert cr.post(f"{POP}/ai/{by[joints[1]][0]}/seen", json={"zoom": True}).status_code == 200
    assert cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[1], "judge": "합격"}]}).status_code == 200


def test_pop_no_random_check_when_pct_zero_or_trace_found(db, hub, monkeypatch, pop_worker, pop_login, d0118):
    wo, k, joints, nos, cr = _pop_scene(db, monkeypatch, pop_worker, pop_login, "UD", pct="0", n=2)
    by = _ai_by_joint(db, k)
    assert hub(U27, account=RESULT, body={"request_id": by[joints[0]][1], "results": [result_row(by[joints[0]][0], "흔적없음")]}).status_code == 200
    assert hub(U27, account=RESULT, body={"request_id": by[joints[1]][1], "results": [result_row(by[joints[1]][0], "흔적있음", marks=[mark()])]}).status_code == 200
    with db() as s:
        assert not any(a.sample_pick for a in s.scalars(select(QiNdeAi)))
    r = cr.post(f"{POP}/batches/{k}/reads", json={"rows": [{"joint_seq": joints[0], "judge": "합격"}, {"joint_seq": joints[1], "judge": "합격"}]})
    assert r.status_code == 200, r.text  # 한꺼번에 합격 버튼은 없지만 서버는 이음마다의 판독 행을 받는다 — AI 결과가 값을 채우지는 않는다
    assert [j["judge_name"] for j in r.json()["joints"]][:2] == ["합격", "합격"]


def test_sampling_draw_uses_pct_and_keeps_pick(db, hub, d0118, monkeypatch):
    with db() as s:
        setenv(s, "qi.ai_rt_enabled", "1")
        setenv(s, "qi.ai_sample_pct", "10")
        r = Rig(s, "SP", 3)
        for n_, j in enumerate(r.joints):
            r.shoot(j, [("a.png", png(64 + n_, 32))])
        rows = r.ai()
        info = [(a.ai_seq, a.request_id) for a in rows]
    draws = iter([5.0 / 100, 50.0 / 100, 0.0999 / 100 * 100 / 100])
    monkeypatch.setattr(nde_ai, "rng", type("Rng", (), {"random": lambda self: next(draws)})())
    for seq, rid in info[:2]:
        assert hub(U27, account=RESULT, body={"request_id": rid, "results": [result_row(seq)]}).status_code == 200
    with db() as s:
        picks = [s.get(QiNdeAi, x).sample_pick for x, _ in info[:2]]
        assert picks == [True, False]  # 5% < 10% 뽑힘, 50% 안 뽑힘
    # 같은 결과가 다시 와도 한 번 정한 것은 그대로(다시 뽑지 않는다)
    assert hub(U27, account=RESULT, body={"request_id": info[0][1], "results": [result_row(info[0][0])]}).status_code == 200
    with db() as s:
        assert s.get(QiNdeAi, info[0][0]).sample_pick is True
        # 흔적있음으로 바뀌면 뽑힘은 해제
    assert hub(U27, account=RESULT, body={"request_id": info[0][1], "results": [result_row(info[0][0], "흔적있음", marks=[mark()])]}).status_code == 200
    with db() as s:
        assert s.get(QiNdeAi, info[0][0]).sample_pick is False


def test_image_size_readers(app):
    assert nde_ai.image_size(png(123, 45)) == (123, 45)
    px = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 20), False)
    px.set_rect(px.irect, (10, 20, 30))
    assert nde_ai.image_size(px.tobytes("jpeg")) == (30, 20)
    assert nde_ai.image_size(b"not an image") is None


def test_seed_defaults_and_accounts(db):
    from mes.modules.sy.models import SyCodeMajor

    with db() as s:
        assert nde_ai.enabled(s) is False and nde_ai.sample_pct(s) == 10
        assert s.get(SyCodeMajor, "5532") is not None and s.get(SyCodeMajor, "5533") is not None
        rows = {a.account_id: (code_name(a.direction, session=s), a.allowed_if, a.base_url, code_name(a.peer_system, session=s))
                for a in s.scalars(select(IfAccount))}
        assert rows["hub-to-mes"][1] == "IF-AI-01,IF-AI-02,IF-AI-04,IF-AI-09,IF-AI-28"
        assert rows["hubr-to-mes"] == ("받음", "IF-AI-27", None, "허브")
        assert rows["mes-to-hub"] == ("보냄", "IF-AI-26", "http://127.0.0.1:8500", "허브")
