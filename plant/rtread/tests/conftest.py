import hashlib

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from rtread.app import create_app
from rtread.config import Config

KEY = "test-key-abc123"


class FakeReader:
    """torch 없이 쓰는 가짜 판독기. 넣어 준 결과를 그대로 낸다."""

    def __init__(self, result=None, boom=False):
        self.result = result or {"status": "흔적있음", "reason": None, "film_score": 0.9,
                                 "marks": [{"x": 1, "y": 2, "w": 3, "h": 4, "score": 0.9, "kind": "기공", "kind_cd": "DT01"}],
                                 "windows": 3}
        self.boom = boom
        self.seen = []

    def read(self, gray):
        self.seen.append(gray.shape)
        if self.boom:
            raise RuntimeError("내부 경로 C:/secret/model.pt 에서 실패")
        return self.result


@pytest.fixture
def files(tmp_path):
    seg = tmp_path / "seg_best.pt"
    band = tmp_path / "band_best.pt"
    seg.write_bytes(b"seg-weights")
    band.write_bytes(b"band-weights")
    return seg, band


@pytest.fixture
def cfg(files, tmp_path):
    seg, band = files
    return Config(api_key=KEY, api_key_file=str(tmp_path / "k.key"), max_body_mb=1, max_side_px=5000, device="cpu",
                  reverify_minutes=0, model_cd="rt-test", seg_file=str(seg), band_file=str(band),
                  seg_sha256=hashlib.sha256(seg.read_bytes()).hexdigest(),
                  band_sha256=hashlib.sha256(band.read_bytes()).hexdigest(),
                  threshold_cd="miss_low", threshold=0.0366)


@pytest.fixture
def reader():
    return FakeReader()


@pytest.fixture
def client(cfg, reader):
    return TestClient(create_app(cfg, reader_factory=lambda c, b: reader))


def png_bytes(h=200, w=300, dtype=np.uint8):
    rng = np.random.default_rng(0)
    top = 255 if dtype == np.uint8 else 65535
    img = rng.integers(0, top, (h, w)).astype(dtype)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def headers(data, **over):
    h = {"Authorization": f"Bearer {KEY}", "X-Request-Id": "req-1.a_b",
         "X-Image-Sha256": hashlib.sha256(data).hexdigest(), "Content-Type": "image/png"}
    h.update(over)
    return {k: v for k, v in h.items() if v is not None}
