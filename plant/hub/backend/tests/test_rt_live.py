"""실제 판독 서버(`plant/rtread`)와 붙여 보는 시험(AI 09). 평소에는 건너뛴다.

MES만 가짜다. 반입(`hub rt model-intake`) → 승인 → IF-AI-26 → IF-AI-28(가짜 MES가 진짜 필름을 내줌) → 판독 서버 → IF-AI-27.
돌리려면 판독 서버를 띄우고 다음 환경 변수를 준다.

    RT_LIVE_URL    판독 서버 주소(예 http://127.0.0.1:8610)
    RT_LIVE_KEY    판독 서버 키 파일 경로
    RT_LIVE_SEG    판독 서버가 읽는 판독 모델 파일(반입 해시용)
    RT_LIVE_BAND   판독 서버가 읽는 띠 찾기 모델 파일
    RT_LIVE_FILMS  필름 JPEG 경로들(; 로 구분)
    RT_LIVE_EXPECT (선택) 필름마다 기대 분류(; 로 구분, 같은 순서)
"""

import base64
import hashlib
import json
import os
from pathlib import Path

import httpx
import pytest

from plant_common.integration import client as ifclient

from hub import cli
from hub.modules.lg import intake as lgintake
from hub.modules.lg.models import LgModel
from hub.modules.rt import config as rtconfig
from hub.modules.rt import services as rt
from hub.modules.rt.config import RtConfig

from .test_rt import MES_RAW, FakeMes, Rig, body, events, img, post26  # noqa: F401
from .test_rt import mes_key  # noqa: F401  (픽스처)
from hub.modules.ifm import keys

ENV = ("RT_LIVE_URL", "RT_LIVE_KEY", "RT_LIVE_SEG", "RT_LIVE_BAND", "RT_LIVE_FILMS")
pytestmark = pytest.mark.skipif(not all(os.environ.get(k) for k in ENV), reason="실제 판독 서버 환경 변수(RT_LIVE_*)가 없음")
MODEL_CD, THRESHOLD_CD = "rt-r50-20261215", "miss_low"


def test_실제_판독_서버와_허브를_잇는다(app, db, client, mes_key, monkeypatch, tmp_path):
    monkeypatch.setenv("HUB_RTREAD_KEY", Path(os.environ["RT_LIVE_KEY"]).read_text(encoding="utf-8").strip())
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    rtconfig.set_override(RtConfig(enabled=True, base_url=os.environ["RT_LIVE_URL"], model_cd=MODEL_CD, threshold_cd=THRESHOLD_CD,
                                   max_tries=3, timeout_sec=60))
    rt.set_rtread_transport(None)  # 판독 서버는 진짜
    films = [Path(p) for p in os.environ["RT_LIVE_FILMS"].split(";") if p]
    expect = [e for e in os.environ.get("RT_LIVE_EXPECT", "").split(";") if e]
    mes = FakeMes()
    for n, p in enumerate(films, start=9001):
        mes.media[n] = p.read_bytes()
    ifclient.set_transport(httpx.MockTransport(mes))
    try:
        with db() as s:
            keys.ifkey_input(s, "hub-to-mes", MES_RAW)
            keys.ifkey_input(s, "hubr-to-mes", MES_RAW)
        ev = tmp_path / "eval.json"
        ev.write_text(json.dumps({"result": "통과", "set": "같은 필름 묶음으로 나눈 시험 10%", "docs": "50-AI/09 7.2절"}, ensure_ascii=False),
                      encoding="utf-8")
        assert cli.main(["rt", "model-intake", "--model-cd", MODEL_CD, "--seg", os.environ["RT_LIVE_SEG"], "--band",
                         os.environ["RT_LIVE_BAND"], "--eval", str(ev), "--requested-by", "130001"]) == 0
        with db() as s:
            out = lgintake.transition(s, s.get(LgModel, MODEL_CD), "approve", user_id="120015", emp_no="120015", note=None)
            assert out["status"] == "승인"
        rt.reset_model_cache()
        images = [{**img(n, hashlib.sha256(mes.media[n]).hexdigest(), 2, 1)} for n in mes.media]
        r = post26(client, mes_key, body("RT-LIVE-1", images))
        assert r.status_code == 200, r.text
        rig = Rig(app, db, None, mes)
        while rig.process().done:
            pass
        assert rig.send().sent == len(films)
        sent = mes.results[0]["results"]
        for n, res in enumerate(sent):
            print(films[n].name, res["status"], res["reason"], res["film_score"], len(res["marks"]))
            assert res["status"] in ("흔적있음", "흔적없음", "확인불가"), res
            assert res["model_cd"] == MODEL_CD and res["threshold_cd"] == THRESHOLD_CD
            if expect:
                assert res["status"] == expect[n], (films[n].name, res["status"], expect[n])
        # 영상 바이트가 허브 DB 어디에도 없다: 감사 기록 본문에 base64 조각이 없는지 본다
        b64 = base64.b64encode(mes.media[9001]).decode()[:64]
        assert all(b64 not in (e.detail or "") for e in events(db))
    finally:
        rtconfig.set_override(None)
        rt.set_rtread_transport(None)
        ifclient.set_transport(None)
