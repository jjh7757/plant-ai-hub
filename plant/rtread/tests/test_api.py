import hashlib
import logging

import pytest
from fastapi.testclient import TestClient

from rtread.app import create_app
from rtread.integrity import IntegrityError

from .conftest import KEY, FakeReader, headers, png_bytes


def post(client, data, **over):
    return client.post("/v1/rt/read", content=data, headers=headers(data, **over))


def test_정상_요청_200과_응답_칸(client, reader):
    data = png_bytes(200, 300)
    r = post(client, data)
    assert r.status_code == 200
    b = r.json()
    assert set(b) == {"request_id", "sha256", "status", "reason", "film_score", "marks", "windows", "image",
                      "model_cd", "threshold_cd", "elapsed_ms"}
    assert b["request_id"] == "req-1.a_b" and b["sha256"] == hashlib.sha256(data).hexdigest()
    assert b["status"] == "흔적있음" and b["reason"] is None and b["film_score"] == 0.9
    assert b["marks"][0]["kind_cd"] == "DT01" and b["windows"] == 3
    assert b["image"] == {"w": 300, "h": 200}
    assert b["model_cd"] == "rt-test" and b["threshold_cd"] == "miss_low" and isinstance(b["elapsed_ms"], int)
    assert reader.seen == [(200, 300)]


def test_16비트_PNG도_판독(client, reader):
    import numpy as np
    data = png_bytes(200, 300, np.uint16)
    assert post(client, data).status_code == 200
    assert reader.seen == [(200, 300)]


def test_확인불가_띠없음을_그대로_전달(cfg):
    fake = FakeReader({"status": "확인불가", "reason": "띠없음", "film_score": None, "marks": [], "windows": 0})
    c = TestClient(create_app(cfg, reader_factory=lambda *_: fake))
    b = post(c, png_bytes()).json()
    assert b["status"] == "확인불가" and b["reason"] == "띠없음" and b["film_score"] is None and b["marks"] == []


@pytest.mark.parametrize("auth", [None, "Bearer wrongkey", "Basic abc", "Bearer "])
def test_인증_실패_401(client, auth):
    data = png_bytes()
    r = post(client, data, Authorization=auth)
    assert r.status_code == 401 and r.json()["error"] == "unauthorized"


def test_model과_read_모두_인증_필요(client):
    assert client.get("/v1/rt/model").status_code == 401


@pytest.mark.parametrize("over", [
    {"X-Request-Id": None}, {"X-Request-Id": "a" * 41}, {"X-Request-Id": "a/b"}, {"X-Request-Id": "a b"},
    {"X-Image-Sha256": None}, {"X-Image-Sha256": "abc"}, {"X-Image-Sha256": "A" * 64},
])
def test_헤더_형식_400(client, over):
    r = post(client, png_bytes(), **over)
    assert r.status_code == 400 and r.json()["error"] == "bad_request"


def test_해시_불일치_409(client):
    r = post(client, png_bytes(), **{"X-Image-Sha256": "0" * 64})
    assert r.status_code == 409 and r.json()["error"] == "hash_mismatch"


def test_큰_본문_413(client, reader):
    data = b"x" * (1024 * 1024 + 1)
    r = post(client, data)
    assert r.status_code == 413 and r.json()["error"] == "too_large"
    assert reader.seen == []


def test_큰_본문은_본문을_읽기_전에_Content_Length로_거절(client):
    # 헤더가 한도를 넘으면 본문이 짧아도 거절한다(본문을 받기 전에 판단한다는 것의 확인)
    data = png_bytes()
    r = client.post("/v1/rt/read", content=data, headers={**headers(data), "Content-Length": str(2 * 1024 * 1024)})
    assert r.status_code == 413


def test_형식_415(client):
    data = png_bytes()
    for ct in ("text/plain", "image/gif", None):
        r = post(client, data, **{"Content-Type": ct})
        assert r.status_code == 415 and r.json()["error"] == "unsupported_type"


def test_Content_Type의_매개변수는_무시(client):
    assert post(client, png_bytes(), **{"Content-Type": "image/png; charset=binary"}).status_code == 200


def test_깨진_영상_422(client):
    r = post(client, b"this is not an image at all")
    assert r.status_code == 422 and r.json()["error"] == "bad_image"


def test_너무_큰_변_422(client):
    r = post(client, png_bytes(100, 6000))  # max_side_px=5000
    assert r.status_code == 422 and r.json()["error"] == "bad_image"


def test_추론_예외는_500이고_내부_정보가_없다(cfg):
    c = TestClient(create_app(cfg, reader_factory=lambda *_: FakeReader(boom=True)))
    r = post(c, png_bytes())
    assert r.status_code == 500 and r.json()["error"] == "server_error"
    assert "secret" not in r.text and "model.pt" not in r.text


def test_model은_전체_경로를_내지_않는다(client, cfg):
    r = client.get("/v1/rt/model", headers={"Authorization": f"Bearer {KEY}"})
    assert r.status_code == 200
    b = r.json()
    assert b["model_cd"] == "rt-test" and b["threshold_cd"] == "miss_low" and b["threshold"] == 0.0366 and b["ok"] is True
    assert b["verified_at"]
    assert [(f["role"], f["name"]) for f in b["files"]] == [("seg", "seg_best.pt"), ("band", "band_best.pt")]
    assert b["files"][0]["sha256"] == cfg.seg_sha256
    assert "/" not in r.text.replace("\\/", "/").replace(b["verified_at"], "") and "\\" not in r.text


def test_health는_인증_없이_ok만(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_기동_때_해시가_다르면_앱을_만들지_않는다(cfg, files):
    files[0].write_bytes(b"tampered")
    with pytest.raises(IntegrityError):
        create_app(cfg, reader_factory=lambda *_: FakeReader())


def test_기동_때_파일이_없으면_앱을_만들지_않는다(cfg, files):
    files[1].unlink()
    with pytest.raises(IntegrityError):
        create_app(cfg, reader_factory=lambda *_: FakeReader())


def test_Reader에는_검사한_바이트가_간다(cfg):
    got = {}
    create_app(cfg, reader_factory=lambda c, blobs: got.update(blobs) or FakeReader())
    assert got == {"seg": b"seg-weights", "band": b"band-weights"}


def test_실행_중_재검사_실패_뒤_503과_health_false(client, files):
    app = client.app
    assert app.state.guard.recheck() is True
    files[0].write_bytes(b"tampered")
    assert app.state.guard.recheck() is False
    data = png_bytes()
    r = post(client, data)
    assert r.status_code == 503 and r.json()["error"] == "model_unverified"
    assert client.get("/v1/rt/model", headers={"Authorization": f"Bearer {KEY}"}).status_code == 503
    assert client.get("/health").json() == {"ok": False}
    # 파일이 다시 맞아도 자동으로 풀리지 않는다
    files[0].write_bytes(b"seg-weights")
    assert app.state.guard.recheck() is True
    assert post(client, data).status_code == 503
    assert client.get("/health").json() == {"ok": False}


def test_503이어도_인증은_먼저_본다(client, files):
    files[1].write_bytes(b"x")
    client.app.state.guard.recheck()
    assert post(client, png_bytes(), Authorization="Bearer wrong").status_code == 401


def test_로그에_키와_영상이_나오지_않는다(client, caplog):
    caplog.set_level(logging.DEBUG)
    data = png_bytes()
    post(client, data)
    post(client, data, Authorization="Bearer wrong-zzz")
    post(client, data, **{"X-Image-Sha256": "0" * 64})
    text = caplog.text
    assert KEY not in text and "wrong-zzz" not in text
    assert "req-1.a_b" in text and hashlib.sha256(data).hexdigest() in text


def test_로그에_추론_예외_내용이_키를_싣지_않는다(cfg, caplog):
    c = TestClient(create_app(cfg, reader_factory=lambda *_: FakeReader(boom=True)))
    caplog.set_level(logging.DEBUG)
    post(c, png_bytes())
    assert KEY not in caplog.text
