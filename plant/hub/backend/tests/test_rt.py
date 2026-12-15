"""RT 필름 선판독 중계(AI 09): IF-AI-26 받기, 등급·스위치·모델 확인, IF-AI-28 영상 가져오기, 판독 서버 호출, IF-AI-27 보내기.

판독 서버(`FakeReader`)와 MES(`FakeMes`)는 모두 httpx MockTransport다. 영상은 어디에도 남지 않아야 한다.
"""

import base64
import hashlib
import json
import logging
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration import client as ifclient
from plant_common.integration.signing import H_ACCOUNT

from hub import cli
from hub.config import Settings
from hub.db import Base
from hub.main import create_app
from hub.modules.au.models import AuEvent
from hub.modules.ifm import keys
from hub.modules.ifm.models import IfAccount, IfLog
from hub.modules.lg import intake as lgintake
from hub.modules.lg.models import LgModel, LgSwitch
from hub.modules.rt import config as rtconfig
from hub.modules.rt import services as rt
from hub.modules.rt.config import RtConfig, RtConfigError
from hub.modules.rt.models import RtImg, RtReq
from hub.modules.sy.models import SyJob

from .helpers import issue_inbound_key, signed
from .test_gateway import itops  # noqa: F401  (픽스처: IT-OPS 사용자 120015)

NOW = datetime(2027, 1, 18, 9, 0, 0)
KEY = "rtread-secret-key-0123456789abcdef"
MES_RAW = "mes-peer-key-0123456789abcdefghij"
URL26 = "/if/v1/hub/rt/requests"
MODEL_CD, THRESHOLD_CD = "rt-r50-20261215", "miss_low"
SEG = {"role": "seg", "name": "r50_best.pt", "sha256": "a" * 64}
BAND = {"role": "band", "name": "band_best.pt", "sha256": "b" * 64}
IMG = b"\xff\xd8\xffUNIQUE-RT-IMAGE-MARKER-0042" + bytes(range(256)) * 4
IMG_SHA = hashlib.sha256(IMG).hexdigest()
IMG_B64 = base64.b64encode(IMG).decode()


def listing(files) -> str:
    by = {f["role"]: f for f in files}
    return hashlib.sha256("".join(f"{by[r]['sha256']}  {by[r]['name']}\n" for r in ("band", "seg")).encode()).hexdigest()


class FakeReader:
    """판독 서버(`plant/rtread`)의 가짜: /v1/rt/model, /v1/rt/read."""

    def __init__(self):
        self.model_calls = 0
        self.reads: list[httpx.Request] = []
        self.model = {"model_cd": MODEL_CD, "threshold_cd": THRESHOLD_CD, "threshold": 0.0366, "files": [SEG, BAND], "ok": True}
        self.read_status = 200
        self.read_error: Exception | None = None
        self.body = {"status": "흔적있음", "reason": None, "film_score": 0.7123,
                     "marks": [{"x": 10, "y": 20, "w": 30, "h": 40, "score": 0.81, "kind": "기공", "kind_cd": "pore"}],
                     "windows": 3, "image": {"w": 640, "h": 352}, "model_cd": MODEL_CD, "threshold_cd": THRESHOLD_CD,
                     "elapsed_ms": 120}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.headers.get("authorization") != f"Bearer {KEY}":
            return httpx.Response(401, json={"error": "unauthorized", "message": "인증에 실패했습니다."})
        if req.url.path == "/v1/rt/model":
            self.model_calls += 1
            return httpx.Response(200, json=self.model)
        if req.url.path == "/v1/rt/read":
            self.reads.append(req)
            if self.read_error is not None:
                raise self.read_error
            if self.read_status != 200:
                return httpx.Response(self.read_status, json={"error": "server_error", "message": "판독 중 오류가 발생했습니다."})
            return httpx.Response(200, json={"request_id": req.headers["x-request-id"], "sha256": req.headers["x-image-sha256"],
                                             **self.body})
        return httpx.Response(404)


class FakeMes:
    """MES의 가짜: IF-AI-28(영상 내주기)과 IF-AI-27(결과 받기). 어느 계정으로 불렀는지 기록한다."""

    def __init__(self):
        self.media: dict[int, bytes] = {}
        self.media_calls: list[tuple[str, int]] = []
        self.results: list[dict] = []
        self.result_accounts: list[str] = []
        self.result_status = 200

    def __call__(self, req: httpx.Request) -> httpx.Response:
        acct = req.headers[H_ACCOUNT]
        path = req.url.path
        if req.method == "GET" and path.startswith("/if/v1/mes/ai/nde-media/"):
            n = int(path.rsplit("/", 1)[1])
            self.media_calls.append((acct, n))
            data = self.media.get(n)
            if data is None:
                return httpx.Response(404, json={"code": "not_found", "message": "첨부가 없습니다."})
            return httpx.Response(200, json={"attach_seq": n, "sha256": hashlib.sha256(data).hexdigest(),
                                             "content_type": "image/jpeg", "data_b64": base64.b64encode(data).decode()})
        if req.method == "POST" and path == "/if/v1/mes/ai/rt-results":
            self.result_accounts.append(acct)
            if self.result_status != 200:
                return httpx.Response(self.result_status, json={"code": "error", "message": "MES 오류"})
            self.results.append(json.loads(req.content))
            return httpx.Response(200, json={"result": "ok", "processed": 1})
        return httpx.Response(404)


class Rig:
    def __init__(self, app, db, reader, mes):
        self.app, self.db, self.reader, self.mes = app, db, reader, mes
        self.database = app.state.system.database

    def process(self, limit: int = 10):
        return rt.process_pending(self.database, limit)

    def send(self):
        return rt.send_results(self.database)

    def imgs(self) -> list[RtImg]:
        with self.db() as s:
            rows = list(s.scalars(select(RtImg).order_by(RtImg.img_seq)))
            s.expunge_all()
            return rows

    def result(self, i: int = 0) -> dict:
        return json.loads(self.imgs()[i].result)

    def tick(self, seconds: int):
        clock.set_frozen(clock.now() + timedelta(seconds=seconds))


def make_model(db, *, status="승인", sha=None, model_cd=MODEL_CD):
    with db() as s:
        s.add(LgModel(model_cd=model_cd, source_repo="자체 학습", source_revision="local", upstream_files="[]",
                      artifact_name=f"{model_cd}(band,seg)", artifact_sha256=sha or listing([SEG, BAND]), artifact_bytes=1,
                      eval=json.dumps({"result": "통과"}), status=status, requested_by="130001", requested_at=NOW))


@pytest.fixture()
def rig(app, db, monkeypatch):
    clock.set_frozen(NOW)
    monkeypatch.setenv("HUB_RTREAD_KEY", KEY)
    rtconfig.set_override(RtConfig(enabled=True, max_tries=3))
    reader, mes = FakeReader(), FakeMes()
    mes.media[501] = IMG
    mes.media[502] = IMG
    rt.set_rtread_transport(httpx.MockTransport(reader))
    ifclient.set_transport(httpx.MockTransport(mes))
    with db() as s:
        keys.ifkey_input(s, "hub-to-mes", MES_RAW)
        keys.ifkey_input(s, "hubr-to-mes", MES_RAW)
    make_model(db)
    yield Rig(app, db, reader, mes)
    rtconfig.set_override(None)
    rt.set_rtread_transport(None)


def img(attach=501, sha=IMG_SHA, grade=2, origin=1) -> dict:
    return {"attach_seq": attach, "sha256": sha, "sec_grade": grade, "data_origin": origin}


def body(rid="RT-20270118-001", images=None) -> dict:
    return {"request_id": rid, "insp_seq": 7, "joint_seq": 3, "joint_no": "J-0012", "repair_rev": 0, "stage": "용접후",
            "images": images if images is not None else [img()]}


@pytest.fixture()
def mes_key(db):
    return issue_inbound_key(db, "mes-to-hub")


def post26(client, key, b=None, rid=None):
    return signed(client, "mes-to-hub", key, URL26, b if b is not None else body(), rid=rid)


def events(db, name="RT선판독"):
    with db() as s:
        return list(s.scalars(select(AuEvent).where(AuEvent.event == name).order_by(AuEvent.seq)))


def receive(rig, client, key, b=None):
    r = post26(client, key, b)
    assert r.status_code == 200, r.text
    return r


# ---------------------------------------------------------------- IF-AI-26 받기


def test_receive_stores_request_and_images_and_audits(rig, client, mes_key):
    r = receive(rig, client, mes_key, body(images=[img(501), img(502, grade=None)]))
    assert r.json()["processed"] == 2 and r.json()["skipped"] == 0
    with rig.db() as s:
        rq = s.scalars(select(RtReq)).one()
        assert (rq.account_id, rq.request_id, rq.insp_seq, rq.joint_seq, rq.joint_no, rq.repair_rev, rq.stage) == \
               ("mes-to-hub", "RT-20270118-001", 7, 3, "J-0012", 0, "용접후")
        rows = list(s.scalars(select(RtImg).order_by(RtImg.attach_seq)))
        assert [(i.attach_seq, i.status, i.sec_grade, i.data_origin, i.tries, i.result) for i in rows] == \
               [(501, "대기", 2, 1, 0, None), (502, "대기", None, 1, 0, None)]
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-26")).one()
        assert log.if_key == "RT-20270118-001"
    ev = events(rig.db)
    assert len(ev) == 1 and ev[0].result == "접수" and ev[0].actor_id == "mes-to-hub"
    assert json.loads(ev[0].detail)["stage"] == "접수"


def test_receive_same_request_id_is_skipped(rig, client, mes_key):
    receive(rig, client, mes_key)
    r = receive(rig, client, mes_key)
    assert r.json()["skipped"] == 1 and r.json()["processed"] == 0
    with rig.db() as s:
        assert len(list(s.scalars(select(RtReq)))) == 1 and len(list(s.scalars(select(RtImg)))) == 1
    assert len(events(rig.db)) == 1


@pytest.mark.parametrize("mut", [
    lambda b: b.update(images=[]),
    lambda b: b.update(images=[img(1000 + i) for i in range(21)]),
    lambda b: b.update(images="x"),
    lambda b: b["images"].append(img(502, sha=IMG_SHA.upper())),  # 소문자 hex만
    lambda b: b["images"].append(img(502, sha="abc")),
    lambda b: b["images"].append(img(502, grade=5)),
    lambda b: b["images"].append(img(502, grade=True)),
    lambda b: b["images"].append(img(502, origin=0)),
    lambda b: b["images"].append(img(502, origin="자사")),
    lambda b: b["images"].append(img(501)),  # attach_seq 겹침
    lambda b: b["images"].append({"sha256": IMG_SHA}),
    lambda b: b.pop("joint_no"),
    lambda b: b.update(insp_seq="7"),
    lambda b: b.update(repair_rev=-1),
    lambda b: b.update(request_id="RT 1 /x"),
    lambda b: b.update(request_id="R" * 41),
    lambda b: b.pop("request_id"),
])
def test_receive_rejects_bad_format_as_a_whole(rig, client, mes_key, mut):
    b = body()
    mut(b)
    r = post26(client, mes_key, b)
    assert r.status_code == 422, r.text
    with rig.db() as s:  # 한 줄이라도 틀리면 통째로: 앞 줄도 남지 않는다
        assert not list(s.scalars(select(RtReq))) and not list(s.scalars(select(RtImg)))


def test_receive_only_for_mes_to_hub(rig, client, db):
    key = issue_inbound_key(db, "ops-to-hub")
    r = signed(client, "ops-to-hub", key, URL26, body())
    assert r.status_code == 403


# ---------------------------------------------------------------- 정상 흐름

def test_full_flow_reads_and_sends_result(rig, client, mes_key):
    receive(rig, client, mes_key)
    c = rig.process()
    assert c.done == 1
    assert rig.mes.media_calls == [("hub-to-mes", 501)]
    assert len(rig.reader.reads) == 1 and rig.reader.model_calls == 1
    rd = rig.reader.reads[0]
    assert rd.content == IMG  # 판독 서버에는 영상 바이트가 간다
    assert rd.headers["authorization"] == f"Bearer {KEY}" and rd.headers["x-request-id"] == "RT-20270118-001-501"
    assert rd.headers["x-image-sha256"] == IMG_SHA and rd.headers["content-type"] == "image/jpeg"
    im = rig.imgs()[0]
    assert im.status == "완료" and im.tries == 0
    res = json.loads(im.result)
    assert res["status"] == "흔적있음" and res["film_score"] == 0.7123 and res["model_cd"] == MODEL_CD
    assert res["threshold_cd"] == THRESHOLD_CD and res["read_at"] and res["marks"][0]["kind"] == "기공"
    assert set(res) == {"status", "reason", "film_score", "marks", "model_cd", "threshold_cd", "read_at"}
    # IF-AI-27: hubr-to-mes, 요청 단위
    s = rig.send()
    assert s.sent == 1
    assert rig.mes.result_accounts == ["hubr-to-mes"]
    out = rig.mes.results[0]
    assert out["request_id"] == "RT-20270118-001" and len(out["results"]) == 1
    assert out["results"][0] == {"attach_seq": 501, **res}
    im = rig.imgs()[0]
    assert im.status == "보냄" and im.sent_at is not None
    assert rig.send().sent == 0  # 다시 보내지 않는다
    # 감사: 접수 + 판독 한 건
    ev = events(rig.db)
    assert [e.result for e in ev] == ["접수", "흔적있음"]
    d = json.loads(ev[1].detail)
    assert d["request_id"] == "RT-20270118-001" and d["attach_seq"] == 501 and d["sha256"] == IMG_SHA
    assert d["model_cd"] == MODEL_CD and d["threshold_cd"] == THRESHOLD_CD and isinstance(d["ms"], int)
    assert "marks" not in d and "film_score" not in d
    # 연동 기록: IF-AI-28·27 모두 남고 영상 본문은 없다
    with rig.db() as s:
        nos = {l.if_no for l in s.scalars(select(IfLog))}
        assert {"IF-AI-26", "IF-AI-27", "IF-AI-28"} <= nos


def test_multiple_images_are_sent_together_once_all_are_read(rig, client, mes_key):
    receive(rig, client, mes_key, body(images=[img(501), img(502)]))
    rig.reader.read_status = 500
    rig.process()
    assert [i.status for i in rig.imgs()] == ["대기", "대기"]  # 서버가 안 되니 첫 장에서 멈춘다
    assert len(rig.reader.reads) == 1
    rig.reader.read_status = 200
    rig.tick(40)
    rig.process()
    assert [i.status for i in rig.imgs()] == ["완료", "완료"]
    assert rig.send().sent == 2
    assert len(rig.mes.results) == 1 and [r["attach_seq"] for r in rig.mes.results[0]["results"]] == [501, 502]


def test_marks_are_trimmed_to_50(rig, client, mes_key):
    rig.reader.body["marks"] = [{"x": i, "y": 0, "w": 1, "h": 1, "score": i / 100, "kind": "기공", "kind_cd": "pore"} for i in range(60)]
    receive(rig, client, mes_key)
    rig.process()
    marks = rig.result()["marks"]
    assert len(marks) == 50 and marks[0]["score"] == 0.59


# ---------------------------------------------------------------- 등급 (04 2절)


@pytest.mark.parametrize("grade,origin", [(4, 1), (2, 2), (2, 3), (None, 1), (2, None), (4, 2)])
def test_grade_rules_block_without_fetching_or_reading(rig, client, mes_key, grade, origin):
    receive(rig, client, mes_key, body(images=[img(grade=grade, origin=origin)]))
    rig.process()
    assert rig.mes.media_calls == [] and rig.reader.reads == [] and rig.reader.model_calls == 0
    im = rig.imgs()[0]
    res = json.loads(im.result)
    assert im.status == "완료" and res["status"] == "확인불가" and res["reason"] == "등급"
    assert res["film_score"] is None and res["marks"] == []
    rig.send()
    assert rig.mes.results[0]["results"][0]["reason"] == "등급"
    assert json.loads(events(rig.db)[-1].detail)["reason"] == "등급"


@pytest.mark.parametrize("grade,origin", [(1, 1), (3, 1), (2, 1)])
def test_allowed_grades_are_read(rig, client, mes_key, grade, origin):
    receive(rig, client, mes_key, body(images=[img(grade=grade, origin=origin)]))
    rig.process()
    assert rig.result()["status"] == "흔적있음"


# ---------------------------------------------------------------- 차단 스위치·설정


def test_screen_switch_off_returns_off_and_leaves_audit(rig, client, mes_key, itops):
    r = itops.post("/api/v1/lg/switch", json={"enabled": False, "reason": "RT 점검", "switch_cd": "rt"})
    assert r.status_code == 200 and r.json()["enabled"] is False
    sw = events(rig.db, "스위치")
    assert len(sw) == 1 and sw[0].result == "끔" and sw[0].actor_id == "120015" and "RT" in sw[0].target
    assert json.loads(sw[0].detail)["switch_cd"] == "rt"
    receive(rig, client, mes_key)
    rig.process()
    assert rig.mes.media_calls == [] and rig.reader.reads == [] and rig.reader.model_calls == 0
    res = rig.result()
    assert res["status"] == "꺼짐" and res["reason"] is None
    rig.send()
    assert rig.mes.results[0]["results"][0]["status"] == "꺼짐"
    # llm 스위치는 그대로다
    with rig.db() as s:
        assert s.get(LgSwitch, "llm") is None or s.get(LgSwitch, "llm").enabled
        assert s.get(LgSwitch, "rt").enabled is False
    # 다시 켜면 판독한다
    assert itops.post("/api/v1/lg/switch", json={"enabled": True, "switch_cd": "rt"}).json()["enabled"] is True
    receive(rig, client, mes_key, body("RT-2"))
    rig.process()
    assert rig.imgs()[1].status == "완료" and json.loads(rig.imgs()[1].result)["status"] == "흔적있음"
    assert [e.result for e in events(rig.db, "스위치")] == ["끔", "켬"]


def test_switch_default_target_is_still_llm_and_unknown_is_refused(rig, itops):
    r = itops.post("/api/v1/lg/switch", json={"enabled": False})
    assert r.status_code == 200
    with rig.db() as s:
        assert s.get(LgSwitch, "llm").enabled is False
        assert s.get(LgSwitch, "rt").enabled is True
    assert events(rig.db, "스위치")[0].target == "LLM 차단 스위치"
    assert itops.post("/api/v1/lg/switch", json={"enabled": False, "switch_cd": "x"}).status_code == 422


def test_screen_cannot_turn_on_what_the_file_turned_off(rig, itops):
    rtconfig.set_override(RtConfig(enabled=False))
    r = itops.post("/api/v1/lg/switch", json={"enabled": True, "switch_cd": "rt"})
    assert r.status_code == 409 and r.json()["code"] == "switch_locked_by_file"


def test_config_off_still_receives_and_answers_off(rig, client, mes_key):
    rtconfig.set_override(RtConfig(enabled=False))
    receive(rig, client, mes_key)
    rig.process()
    assert rig.mes.media_calls == [] and rig.reader.reads == [] and rig.reader.model_calls == 0
    assert rig.result()["status"] == "꺼짐"
    rig.send()
    assert rig.mes.results[0]["results"][0]["status"] == "꺼짐"


# ---------------------------------------------------------------- 모델 확인


def _stop_model(db):
    with db() as s:
        s.get(LgModel, MODEL_CD).status = "중지"


def _other_cd(rig):
    rig.reader.model = {**rig.reader.model, "model_cd": "rt-other-20261201"}


def _other_threshold(rig):
    rig.reader.model = {**rig.reader.model, "threshold_cd": "balanced"}


def _other_file(rig):
    rig.reader.model = {**rig.reader.model, "files": [{**SEG, "sha256": "c" * 64}, BAND]}


def _other_name(rig):
    rig.reader.model = {**rig.reader.model, "files": [{**SEG, "name": "evil.pt"}, BAND]}


def _missing_role(rig):
    rig.reader.model = {**rig.reader.model, "files": [SEG]}


def _unverified(rig):
    rig.reader.model = {**rig.reader.model, "ok": False}


def _not_approved(rig):
    _stop_model(rig.db)


def _no_record(rig):
    with rig.db() as s:
        s.delete(s.get(LgModel, MODEL_CD))


@pytest.mark.parametrize("breaker", [_other_cd, _other_threshold, _other_file, _other_name, _missing_role, _unverified,
                                     _not_approved, _no_record])
def test_model_mismatch_blocks_reading(rig, client, mes_key, breaker):
    breaker(rig)
    receive(rig, client, mes_key)
    rig.process()
    assert rig.mes.media_calls == [] and rig.reader.reads == []  # 영상을 가져오지도 보내지도 않는다
    res = rig.result()
    assert res["status"] == "실패" and res["reason"] == "모델불일치"
    assert rig.imgs()[0].status == "완료"
    ev = events(rig.db)[-1]
    d = json.loads(ev.detail)
    assert ev.result == "실패" and d["reason"] == "모델불일치" and d["why"]
    rig.send()
    assert rig.mes.results[0]["results"][0]["reason"] == "모델불일치"


def test_model_check_is_cached_for_a_few_minutes(rig, client, mes_key):
    receive(rig, client, mes_key, body(images=[img(501), img(502)]))
    rig.process()
    assert rig.reader.model_calls == 1 and len(rig.reader.reads) == 2
    receive(rig, client, mes_key, body("RT-2", images=[img(501)]))
    rig.process()
    assert rig.reader.model_calls == 1  # 캐시
    # 그래도 승인 상태는 매번 새로 본다: 화면에서 중지하면 바로 멈춘다
    _stop_model(rig.db)
    receive(rig, client, mes_key, body("RT-3", images=[img(501)]))
    rig.process()
    assert rig.imgs()[-1].status == "완료" and json.loads(rig.imgs()[-1].result)["reason"] == "모델불일치"
    assert rig.reader.model_calls == 1


def test_read_response_with_other_model_is_discarded(rig, client, mes_key):
    rig.reader.body = {**rig.reader.body, "model_cd": "rt-other-20261201"}
    receive(rig, client, mes_key)
    rig.process()
    res = rig.result()
    assert len(rig.reader.reads) == 1 and res["status"] == "실패" and res["reason"] == "모델불일치"
    assert res["marks"] == [] and res["film_score"] is None  # 받은 결과는 버린다


def test_reader_that_reports_unverified_model_is_a_mismatch(rig, client, mes_key):
    rig.reader.model_calls = 0
    orig = rig.reader.__call__

    def handler(req):
        if req.url.path == "/v1/rt/model":
            return httpx.Response(503, json={"error": "model_unverified", "message": "중지"})
        return orig(req)

    rt.set_rtread_transport(httpx.MockTransport(handler))
    receive(rig, client, mes_key)
    rig.process()
    assert rig.result()["reason"] == "모델불일치" and rig.mes.media_calls == []


# ---------------------------------------------------------------- 영상 해시·판독 서버 오류


def test_image_hash_mismatch_is_not_read(rig, client, mes_key):
    rig.mes.media[501] = IMG + b"tampered"
    receive(rig, client, mes_key)
    rig.process()
    assert rig.mes.media_calls == [("hub-to-mes", 501)] and rig.reader.reads == []
    res = rig.result()
    assert res["status"] == "실패" and res["reason"] == "해시불일치"
    assert rig.imgs()[0].status == "완료"


def test_reader_5xx_retries_with_backoff_then_fails_after_max_tries(rig, client, mes_key):
    rig.reader.read_status = 503
    receive(rig, client, mes_key)
    rig.process()
    im = rig.imgs()[0]
    assert im.status == "대기" and im.tries == 1 and im.result is None
    assert im.next_at == NOW + timedelta(seconds=30) and "503" in im.last_error
    assert rig.process().done == 0 and len(rig.reader.reads) == 1  # 아직 기다리는 중
    rig.tick(31)
    rig.process()
    im = rig.imgs()[0]
    assert im.status == "대기" and im.tries == 2 and im.next_at == clock.now() + timedelta(seconds=60)  # 지수 대기
    rig.tick(61)
    c = rig.process()
    im = rig.imgs()[0]
    assert c.failed_out == 1 and im.status == "완료" and im.tries == 0
    res = json.loads(im.result)
    assert res["status"] == "실패" and res["reason"] == "서버오류" and len(rig.reader.reads) == 3
    rig.send()
    assert rig.mes.results[0]["results"][0]["reason"] == "서버오류"
    assert json.loads(events(rig.db)[-1].detail)["reason"] == "서버오류"


def test_reader_that_does_not_answer_is_retried_and_recovers(rig, client, mes_key):
    rig.reader.read_error = httpx.ReadTimeout("timeout")
    receive(rig, client, mes_key)
    rig.process()
    assert rig.imgs()[0].status == "대기" and rig.imgs()[0].tries == 1
    rig.reader.read_error = None
    rig.tick(31)
    rig.process()
    assert rig.imgs()[0].status == "완료" and rig.result()["status"] == "흔적있음"


def test_reader_unreachable_for_model_check_is_retried(rig, client, mes_key):
    def down(req):
        raise httpx.ConnectError("refused")

    rt.set_rtread_transport(httpx.MockTransport(down))
    receive(rig, client, mes_key)
    rig.process()
    im = rig.imgs()[0]
    assert im.status == "대기" and im.tries == 1 and rig.mes.media_calls == []


def test_reader_4xx_is_a_final_failure_not_a_retry(rig, client, mes_key):
    rig.reader.read_status = 422
    receive(rig, client, mes_key)
    rig.process()
    assert rig.imgs()[0].status == "완료" and rig.result()["reason"] == "서버오류"


def test_mes_media_5xx_is_retried_and_missing_is_final(rig, client, mes_key):
    receive(rig, client, mes_key, body(images=[img(501), img(599)]))
    rig.process()
    assert [i.status for i in rig.imgs()] == ["완료", "완료"]
    assert [json.loads(i.result)["reason"] for i in rig.imgs()] == [None, "서버오류"]  # 404 → 끝난 실패
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(503, json={})))
    receive(rig, client, mes_key, body("RT-2", images=[img(501)]))
    rig.process()
    assert rig.imgs()[2].status == "대기" and rig.imgs()[2].tries == 1


def test_stale_reading_lease_is_picked_up_again(rig, client, mes_key):
    receive(rig, client, mes_key)
    with rig.db() as s:
        i = s.scalars(select(RtImg)).one()
        i.status, i.next_at = "판독중", NOW + timedelta(minutes=15)  # 집은 채 죽었다
    assert rig.process().done == 0
    rig.tick(16 * 60)
    assert rig.process().done == 1


# ---------------------------------------------------------------- IF-AI-27 보내기


def test_send_retries_with_backoff_then_gives_up(rig, client, mes_key):
    receive(rig, client, mes_key)
    rig.process()
    rig.mes.result_status = 500
    assert rig.send().send_retry == 1
    im = rig.imgs()[0]
    assert im.status == "완료" and im.tries == 1 and im.next_at == NOW + timedelta(seconds=30) and "500" in im.last_error
    assert rig.send().send_retry == 0  # 기다리는 중
    rig.tick(31)
    rig.send()
    assert rig.imgs()[0].tries == 2
    rig.tick(61)
    assert rig.send().send_failed == 1
    assert rig.imgs()[0].status == "보냄실패"
    rig.tick(3600)
    assert rig.send().send_failed == 0  # 더는 보내지 않는다


def test_send_recovers_after_failure(rig, client, mes_key):
    receive(rig, client, mes_key)
    rig.process()
    rig.mes.result_status = 503
    rig.send()
    rig.mes.result_status = 200
    rig.tick(31)
    assert rig.send().sent == 1
    assert rig.imgs()[0].status == "보냄" and rig.mes.result_accounts == ["hubr-to-mes"] * 2
    assert rig.mes.results[0]["request_id"] == "RT-20270118-001"


def test_send_uses_only_hubr_account_and_hub_to_mes_cannot_send(rig, db):
    with db() as s:
        acc = {a.account_id: a for a in s.scalars(select(IfAccount))}
        assert acc["hubr-to-mes"].allowed_if == "IF-AI-27" and acc["hubr-to-mes"].base_url == "http://127.0.0.1:8300"
        assert acc["hubr-to-mes"].key_wrap == "일반" and "IF-AI-28" in acc["hub-to-mes"].allowed_if
        assert acc["mes-to-hub"].allowed_if == "IF-AI-26"
        from hub.modules.tl import peers

        with pytest.raises(peers.PeerUnavailable):
            peers.call(s, "hub-to-mes", "IF-AI-27", "POST", rt.RESULT_PATH, payload={})
        with pytest.raises(peers.PeerUnavailable):
            peers.call(s, "hubr-to-mes", "IF-AI-28", "GET", "/if/v1/mes/ai/nde-media/1")


# ---------------------------------------------------------------- 영상·키가 남지 않는다


def _dump_everything(db) -> str:
    out = []
    with db() as s:
        for t in Base.metadata.sorted_tables:
            for row in s.execute(select(t)).all():
                out.append(f"{t.name}: {row!r}")
    return "\n".join(out)


def test_no_image_bytes_in_db_integration_log_or_audit(rig, client, mes_key, caplog):
    caplog.set_level(logging.DEBUG)
    receive(rig, client, mes_key)
    rig.process()
    rig.send()
    # 오류 경로도 한 번(해시 불일치)
    rig.mes.media[502] = IMG + b"x"
    receive(rig, client, mes_key, body("RT-2", images=[img(502)]))
    rig.process()
    text = _dump_everything(rig.db) + "\n" + caplog.text
    for needle in (IMG_B64, IMG_B64[:60], "UNIQUE-RT-IMAGE-MARKER-0042", repr(IMG[:30])):
        assert needle not in text
    with rig.db() as s:
        for l in s.scalars(select(IfLog).where(IfLog.if_no.in_(["IF-AI-27", "IF-AI-28"]))):
            assert not l.body  # 보낸 기록에 본문을 남기지 않는다
    assert IMG_SHA in text  # 해시는 남는다


def test_reader_key_never_in_logs_audit_or_errors(rig, client, mes_key, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    receive(rig, client, mes_key, body(images=[img(501)]))
    rig.reader.read_status = 500
    rig.process()
    rig.tick(31)
    rig.reader.read_status = 200
    rig.process()
    rig.send()
    # 키가 없을 때와 틀릴 때도
    monkeypatch.delenv("HUB_RTREAD_KEY")
    receive(rig, client, mes_key, body("RT-2"))
    rig.process()
    assert "HUB_RTREAD_KEY" in rig.imgs()[-1].last_error  # 이름만 있다
    monkeypatch.setenv("HUB_RTREAD_KEY", "wrong-" + KEY)
    rig.tick(31)
    rig.process()
    assert KEY not in (_dump_everything(rig.db) + caplog.text)
    assert "wrong-" + KEY not in (_dump_everything(rig.db) + caplog.text)


# ---------------------------------------------------------------- 설정


@pytest.mark.parametrize("raw", [
    {"base_url": "http://8.8.8.8:8610"},  # 공인 IP
    {"base_url": "http://rtread.internal.example:8610"},  # 도메인
    {"base_url": "https://api.example.com"},
    {"base_url": "http://localhost.evil.example:8610"},
    {"base_url": "http://172.32.0.1:8610"},
    {"base_url": "http://[::1]:8610"},
    {"base_url": "http://u:p@127.0.0.1:8610"},
    {"base_url": "ftp://127.0.0.1:8610"},
    {"base_url": "http://127.0.0.1:8610/v1"},  # 경로를 두지 않는다
    {"base_url": "http://127.0.0.1:8610?x=1"},
    {"provider": "gemini"},  # 외부 모델 경로를 여는 키는 없다
    {"external_url": "https://x.example"},
    {"api_key": "secret"},  # 키 값은 파일에 넣지 않는다
    {"api_key_env": "HUB_ENC_KEY"},
    {"api_key_env": "hub-key"},
    {"enabled": "yes"},
    {"max_tries": 0},
    {"timeout_sec": 0},
    {"model_cd": "RT R50"},
    {"threshold_cd": "Miss Low"},
])
def test_rt_config_refused(raw):
    with pytest.raises(RtConfigError):
        rtconfig.parse(raw)


@pytest.mark.parametrize("url,norm", [
    ("http://127.0.0.1:8610", "http://127.0.0.1:8610"),
    ("http://localhost:8610/", "http://localhost:8610"),
    ("http://10.20.30.40:8610", "http://10.20.30.40:8610"),
    ("http://192.168.0.5:8610", "http://192.168.0.5:8610"),
    ("http://172.16.9.9", "http://172.16.9.9"),
])
def test_rt_config_accepts_internal_addresses(url, norm):
    c = rtconfig.parse({"base_url": url})
    assert c.base_url == norm and c.enabled is False and c.api_key_env == "HUB_RTREAD_KEY"


def test_defaults_match_hub_toml():
    from hub.config import load_toml

    toml, _ = load_toml()
    c = rtconfig.parse(toml["rt"])
    assert c == RtConfig()  # hub.toml의 [rt]는 문서의 기본값이고 꺼져 있다


@pytest.mark.parametrize("url", ["http://8.8.8.8:8610", "http://rtread.example.com:8610"])
def test_server_refuses_to_start_with_public_rt_address(url):
    settings = Settings(database_url="sqlite://", secret_key="s", enc_key="e", admin_password="x", secure_cookie=False, mail_log="",
                        toml={"lg": {}, "rt": {"enabled": True, "base_url": url}})
    with pytest.raises(RtConfigError):
        create_app(settings)


# ---------------------------------------------------------------- hub rt model-intake


@pytest.fixture()
def boot(app, monkeypatch):
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    return app


@pytest.fixture()
def files(tmp_path):
    seg, band, ev = tmp_path / "r50_best.pt", tmp_path / "band_best.pt", tmp_path / "eval.json"
    seg.write_bytes(b"seg-weights" * 100)
    band.write_bytes(b"band-weights" * 50)
    ev.write_text(json.dumps({"result": "통과", "set": "test 10%", "miss_low": {"crack": 0.995}}, ensure_ascii=False), encoding="utf-8")
    return {"seg": seg, "band": band, "eval": ev}


def intake_args(f, **kw):
    args = ["rt", "model-intake", "--model-cd", "rt-new-20261216", "--seg", str(f["seg"]), "--band", str(f["band"]),
            "--eval", str(f["eval"]), "--requested-by", "130001"]
    for k, v in kw.items():
        args += [f"--{k}", v]
    return args


def test_model_intake_records_listing_hash(boot, db, files, capsys):
    assert cli.main(intake_args(files, note="그림자 운영 전")) == 0
    sh = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    want = hashlib.sha256(f"{sh(files['band'])}  band_best.pt\n{sh(files['seg'])}  r50_best.pt\n".encode()).hexdigest()
    with db() as s:
        m = s.get(LgModel, "rt-new-20261216")
        assert m.status == "심사중" and m.requested_by == "130001"
        assert m.artifact_sha256 == want and m.artifact_name == "rt-new-20261216(band,seg)"
        assert m.artifact_bytes == files["seg"].stat().st_size + files["band"].stat().st_size
        assert m.source_repo == "자체 학습" and m.source_revision == "local" and m.architecture == "ResNet-50+FPN / ResNet-18+FPN"
        assert "dataSetSn=71761" in m.license_note and "국외 반출·상업 이용 별도 협의" in m.license_note and "그림자 운영 전" in m.license_note
        up = json.loads(m.upstream_files)
        assert [(f["role"], f["name"], f["size"], f["sha256"]) for f in up] == [
            ("band", "band_best.pt", files["band"].stat().st_size, sh(files["band"])),
            ("seg", "r50_best.pt", files["seg"].stat().st_size, sh(files["seg"]))]
        assert json.loads(m.eval)["miss_low"] == {"crack": 0.995}
    ev = events(db, "모델반입")[-1]
    assert ev.result == "심사중" and ev.actor_id == "130001" and json.loads(ev.detail)["artifact_sha256"] == want
    assert want in capsys.readouterr().out
    # 같은 이름은 다시 받지 않는다
    assert cli.main(intake_args(files)) == 1
    assert events(db, "모델반입")[-1].result == "반입거부"


def test_model_intake_refuses_bad_inputs(boot, db, files, tmp_path):
    bad = dict(files, seg=tmp_path / "none.pt")
    assert cli.main(intake_args(bad)) == 1
    junk = tmp_path / "junk.json"
    junk.write_text("not json", encoding="utf-8")
    assert cli.main(intake_args(dict(files, eval=junk))) == 1
    assert cli.main(intake_args(files, **{"model-cd": "Bad Name"})) == 1
    with db() as s:
        assert s.get(LgModel, "rt-new-20261216") is None and s.get(LgModel, "Bad Name") is None


def test_model_intake_warns_without_result(boot, db, files, capsys):
    files["eval"].write_text(json.dumps({"note": "결과 없음"}), encoding="utf-8")
    assert cli.main(intake_args(files)) == 0
    assert "result" in capsys.readouterr().out


def test_intaken_model_goes_through_normal_approval_and_then_reads(boot, rig, client, mes_key, files, make_user):
    """반입 → (기존 승인 절차) → 판독. 파일 이름·해시를 판독 서버가 그대로 말해 주면 통과한다."""
    sh = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    assert cli.main(["rt", "model-intake", "--model-cd", MODEL_CD + "x", "--seg", str(files["seg"]), "--band", str(files["band"]),
                     "--eval", str(files["eval"]), "--requested-by", "130001"]) == 0
    # 설정이 이 모델을 가리키게 한다
    rtconfig.set_override(RtConfig(enabled=True, max_tries=3, model_cd=MODEL_CD + "x"))
    rig.reader.model = {"model_cd": MODEL_CD + "x", "threshold_cd": THRESHOLD_CD, "ok": True,
                        "files": [{"role": "seg", "name": "r50_best.pt", "sha256": sh(files["seg"])},
                                  {"role": "band", "name": "band_best.pt", "sha256": sh(files["band"])}]}
    rig.reader.body = {**rig.reader.body, "model_cd": MODEL_CD + "x"}
    receive(rig, client, mes_key)
    rig.process()
    assert rig.result()["reason"] == "모델불일치"  # 아직 심사중
    # 신청자 ≠ 승인자, 시험 통과 → 기존 승인 절차의 검사가 RT 모델에도 그대로 통과한다
    with rig.db() as s:
        row = s.get(LgModel, MODEL_CD + "x")
        with pytest.raises(Exception):
            lgintake.check_action(row, "approve", user_id="130001", emp_no="130001")
        out = lgintake.transition(s, row, "approve", user_id="120015", emp_no="120015", note=None)
        assert out["status"] == "승인"
    rt.reset_model_cache()
    receive(rig, client, mes_key, body("RT-2"))
    rig.process()
    assert json.loads(rig.imgs()[1].result)["status"] == "흔적있음"


# ---------------------------------------------------------------- seed·예약 작업


def test_seed_has_switch_and_job_and_job_runs(boot, rig, client, mes_key):
    with rig.db() as s:
        assert s.get(LgSwitch, "rt").enabled is True
        j = s.scalars(select(SyJob).where(SyJob.task_name == "RT.PREREAD")).one()
        assert j.interval_min == 1 and j.use_yn
    receive(rig, client, mes_key)
    assert cli.main(["job", "run", "RT.PREREAD"]) == 0
    assert rig.imgs()[0].status == "보냄" and rig.mes.results[0]["results"][0]["status"] == "흔적있음"
