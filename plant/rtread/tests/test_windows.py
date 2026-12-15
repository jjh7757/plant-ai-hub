import cv2
import numpy as np
import pytest

from rtread import windows as w
from rtread.windows import BadImage, decode, film_score, marks, windows


def _a():
    b = np.zeros((400, 1500), bool); b[150:230, 100:1300] = True; return b


def _b():
    b = np.zeros((500, 2000), bool)
    for x in range(50, 1900):
        if 900 < x < 1000:
            continue
        c = 100 + int(x * 0.15); b[c - 30:c + 30, x] = True
    return b


def _c():
    b = np.zeros((400, 1000), bool); b[100:200, 100:450] = True; return b


def _d():
    b = np.zeros((150, 1500), bool); b[50:100, 0:1500] = True; return b


def _e():
    b = np.zeros((300, 1000), bool); b[0:40, 10:900] = True; return b


# 기대값은 plant-rt/code/rtread.py의 Reader.windows를 같은 입력으로 돌려 얻은 값이다(원래 코드는 import하지 않는다).
@pytest.mark.parametrize("make,expected", [
    (_a, [(100, 101), (380, 101), (660, 101), (940, 101)]),
    (_b, [(50, 42), (330, 84), (610, 126), (890, 168), (1170, 210), (1450, 252)]),
    (_c, []),  # 띠가 칸보다 짧음
    (_d, []),  # 필름 높이가 칸보다 작음
    (_e, [(10, 0), (290, 0), (570, 0)]),  # 위 가장자리에서 잘림
])
def test_windows가_원래_코드와_같은_좌표(make, expected):
    assert windows(make()) == expected


def test_marks_상자와_종류():
    q = np.zeros((1, 5, 176, 320), np.float32)
    q[0, 0, 10:20, 30:50] = 0.8
    q[0, 3, 10:20, 30:50] = 0.9  # 융합불량(종류 지도 3번째)이 가장 높음
    q[0, 1, 10:20, 30:50] = 0.2
    out = marks([(100, 50)], q, (400, 600), 0.5)
    assert out == [{"x": 130, "y": 60, "w": 20, "h": 10, "score": 0.8, "kind": "융합불량", "kind_cd": "DT03"}]


def test_marks_작은_덩어리는_버림():
    q = np.zeros((1, 5, 176, 320), np.float32)
    q[0, 0, 5:7, 5:7] = 0.9  # 4화소 미만이 아니라 정확히 4화소: 남는다
    q[0, 0, 50, 50:53] = 0.9  # 3화소: 버린다
    out = marks([(0, 0)], q, (200, 400), 0.5)
    assert len(out) == 1 and out[0]["w"] == 2


def test_film_score는_칸_상위12점_평균의_최고():
    q = np.zeros((2, 5, 176, 320), np.float32)
    q[0, 0, 0, :12] = 1.0
    q[1, 0, 0, :6] = 1.0
    assert film_score(q) == 1.0


def test_decode_8비트_흑백():
    img = np.full((100, 120), 7, np.uint8)
    ok, buf = cv2.imencode(".png", img)
    g = decode(buf.tobytes())
    assert g.dtype == np.uint8 and g.shape == (100, 120)


def test_decode_컬러는_흑백으로():
    img = np.zeros((100, 120, 3), np.uint8); img[..., 2] = 200
    ok, buf = cv2.imencode(".png", img)
    g = decode(buf.tobytes())
    assert g.ndim == 2 and g.dtype == np.uint8


def test_decode_16비트_PNG는_백분위수로_늘린다():
    rng = np.random.default_rng(1)
    img = rng.integers(20000, 40000, (100, 120)).astype(np.uint16)
    ok, buf = cv2.imencode(".png", img)
    g = decode(buf.tobytes())
    assert g.dtype == np.uint8 and g.shape == (100, 120)
    assert g.min() == 0 and g.max() == 255  # 양끝 0.5%가 잘려 0·255가 된다
    assert 100 < g.mean() < 155


def test_decode_16비트_평평한_영상은_0():
    img = np.full((100, 120), 5000, np.uint16)
    ok, buf = cv2.imencode(".png", img)
    assert decode(buf.tobytes()).max() == 0


@pytest.mark.parametrize("data", [b"", b"not an image", b"\x89PNG\r\n\x1a\nbroken"])
def test_decode_깨진_영상(data):
    with pytest.raises(BadImage):
        decode(data)


def test_decode_크기_한도():
    ok, buf = cv2.imencode(".png", np.zeros((100, 300), np.uint8))
    with pytest.raises(BadImage):
        decode(buf.tobytes(), max_side=200)
    ok, buf = cv2.imencode(".png", np.zeros((10, 300), np.uint8))
    with pytest.raises(BadImage):
        decode(buf.tobytes())


def test_too_flat_밝기_폭이_좁으면_판독하지_않는다():
    rng = np.random.default_rng(0)
    black = (14 + rng.normal(0, 1.2, (600, 2400))).clip(0, 255).astype(np.uint8)  # 노출 과다(거의 검음)
    assert w.too_flat(black)
    assert w.too_flat(np.full((600, 2400), 200, np.uint8))
    film = np.tile(np.linspace(60, 140, 600, dtype=np.float32)[:, None], (1, 2400)).astype(np.uint8)  # 폭 80
    assert not w.too_flat(film)
    edge = np.full((600, 2400), 100, np.uint8)
    edge[:, :1200] = 111  # 실제 자료의 최솟값(폭 11)과 같은 대비
    assert not w.too_flat(edge)
