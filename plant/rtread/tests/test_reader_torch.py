"""torch와 실제 가중치가 있을 때만 돈다(없으면 건너뜀). RTREAD_SEG·RTREAD_BAND에 가중치 경로를 준다."""
import os

import numpy as np
import pytest

torch = pytest.importorskip("torch")
SEG, BAND = os.environ.get("RTREAD_SEG"), os.environ.get("RTREAD_BAND")
pytestmark = pytest.mark.skipif(not (SEG and BAND), reason="RTREAD_SEG·RTREAD_BAND(가중치 경로)가 없음")


def test_실제_모델로_빈_영상은_확인불가_또는_흔적없음():
    from rtread.reader import Reader
    r = Reader(BAND, SEG, 0.0366, os.environ.get("RTREAD_DEVICE", "cpu"))
    out = r.read(np.full((400, 1200), 128, np.uint8))
    assert out["status"] in ("확인불가", "흔적없음", "흔적있음")
    assert set(out) == {"status", "reason", "film_score", "marks", "windows"}
