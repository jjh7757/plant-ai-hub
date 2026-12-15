"""시연용 꾸민 RT 필름을 만든다(설계서 50-AI/09 10절 5단계). AI 허브 사진은 한 장도 쓰지 않는다.

    uv run python demo/make_films.py <출력 폴더>

- 정상 필름 무늬(필름 농도의 완만한 변화, 가로로 지나는 용접부 띠와 물결 무늬, 잔결, 납 글자판, 선형 투과도계)를
  난수 씨앗을 고정해 그리고, 그 위에 흔적(기공·슬래그·융합불량·균열, 필름 긁힘)을 그린다. 같은 코드·같은 씨앗이면 같은 그림이다.
- 크기·밝기는 실제 자료에서 **숫자로만** 뽑은 값에 맞췄다: 흔적은 주변보다 5~15 어둡고(영상에서 결함은 어둡게 보인다),
  기공은 지름 6~28화소, 슬래그는 길이 20~90화소, 융합불량은 띠 가장자리를 따라 길이 20~230화소다. 필름 바탕 밝기 30~150, 잔결 표준편차 1.3~4.4.
- 글자판의 공사·이음 표기는 가상 회사의 시연 자료(증발기 `HPEV-CW-031~037`)다.
- 이 그림으로 잰 판독 결과는 **성능이 아니다.** 시연 화면을 보이려는 것이다(성능은 설계서 7절).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np

W, H = 2400, 600
SEED = 20270118
TEX_MID, TEX_BROAD = 1.0, 0.7  # 중간(필름 화소 σ≈2)·넓은(σ≈6) 얼룩의 세기. texture_check()로 실제 칸 통계에 맞췄다

# (파일 이름, 이음번호, 그릴 흔적, 설명, 씨앗 번호, 시연에서의 역할)
# 씨앗 번호: 종류마다 씨앗 0~11로 그려 판독한 뒤(`demo/README.md`), 역할에 맞게 읽힌 가장 앞 번호를 골랐다. 고른 것이지 성능이 아니다.
FILMS = [
    ("HPEV-CW-031_1", "HPEV-CW-031", [], "정상", 4, "흔적없음"),
    ("HPEV-CW-032_1", "HPEV-CW-032", [("기공", 0.30), ("기공", 0.62)], "기공 무리 둘", 0, "짚음"),
    ("HPEV-CW-033_1", "HPEV-CW-033", [], "정상", 4, "흔적없음"),
    ("HPEV-CW-034_1", "HPEV-CW-034", [("슬래그", 0.45)], "슬래그 혼입", 2, "놓침(검사원이 찾는다)"),
    ("HPEV-CW-035_1", "HPEV-CW-035", [("융합불량", 0.55), ("균열", 0.25)], "융합불량과 균열", 0, "짚음"),
    ("HPEV-CW-036_1", "HPEV-CW-036", [("긁힘", 0.5)], "띠 밖 필름 긁힘(결함 아님)", 0, "흔적있음(긁힘을 잘못 짚음)"),
    ("HPEV-CW-037_1", "HPEV-CW-037", [("흐림", 0)], "노출 과다(띠가 안 보임)", 0, "확인불가"),
    ("HPEV-CW-038_1", "HPEV-CW-038", [], "정상", 1, "흔적있음(정상을 잘못 짚음)"),
]


def smooth(rng, shape, sigma):
    z = rng.standard_normal(shape).astype(np.float32)
    z = cv2.GaussianBlur(z, (0, 0), sigma)
    return z / (z.std() + 1e-6)


def blob(img, cx, cy, rx, ry, depth, angle=0.0, soft=1.2):
    """어두운 타원 하나(가장자리를 흐리게)."""
    m = np.zeros(img.shape, np.float32)
    cv2.ellipse(m, (int(cx), int(cy)), (max(1, int(rx)), max(1, int(ry))), angle, 0, 360, 1.0, -1, cv2.LINE_AA)
    m = cv2.GaussianBlur(m, (0, 0), soft)
    img -= depth * m


def band_geom(rng):
    """용접부 띠의 가운데 선(가로 위치마다)과 반 높이."""
    xs = np.arange(W, dtype=np.float32)
    center = H * 0.5 + 10 * np.sin(xs / W * 2 * np.pi * 0.7 + rng.uniform(0, 6)) + 4 * smooth(rng, (1, W), 60)[0]
    half = H * 0.16 + 4 * smooth(rng, (1, W), 80)[0]
    return center, half


def base_film(rng, center, half):
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    low = cv2.resize(smooth(rng, (H // 10, W // 10), 18), (W, H), interpolation=cv2.INTER_CUBIC)
    img = 112 + 14 * low + 22 * (xx / W - 0.5)  # 필름 농도의 완만한 변화(현상·노출 차이)
    d = (yy - center[None, :]) / half[None, :]
    inside = 1 / (1 + np.exp((np.abs(d) - 1) * 8))  # 띠 안 1, 밖 0(경계는 덧살이 줄어드는 만큼 완만하게)
    img -= 24 * inside  # 띠는 주변보다 어둡다(실제 필름 단면에서 띠 쪽이 10~40 어두웠다)
    ripple = np.sin((xx + 14 * d ** 2 * half[None, :] / 30) / 7.0)  # 덧살의 물결(반달 무늬)
    img += 3.0 * ripple * inside * (0.6 + 0.4 * np.cos(d * np.pi / 2) ** 2)
    img += 6 * cv2.resize(smooth(rng, (H // 10, W // 10), 4), (W, H), interpolation=cv2.INTER_CUBIC) * inside  # 띠 안의 고르지 않은 덧살(넓고 완만하게)
    img += TEX_MID * smooth(rng, (H, W), 2.0) + TEX_BROAD * smooth(rng, (H, W), 6.0)  # 금속·필름의 얼룩(세기는 실제 칸에서 잰 값에 맞춘다)
    return img


def lead_marks(img, film_no, joint_no, center, half, rng):
    def put(text, x, y, scale, thick=2):
        m = np.zeros(img.shape, np.uint8)
        cv2.putText(m, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, 255, thick, cv2.LINE_AA)
        img[:] += (m.astype(np.float32) / 255) * 60  # 납은 방사선을 막아 밝게 찍힌다
    top = int(center[:].min() - half.max() - 30)
    put(f"{joint_no}  R0", 60, max(40, top - 20), 1.1)
    put("GR-PLANT  EVAP-B  2027-01-18  HJ-NDT", 60, H - 30, 0.9)
    for k, x in enumerate(range(200, W - 100, 700)):  # 위치 표시 0 1 2 3
        put(str(k), x, int(center[x] + half[x] + 45), 1.0)
    # 선형 투과도계: 가늘어지는 철사 7가닥(띠를 가로질러)
    x0 = W - 330
    for k in range(7):
        w = max(1, 5 - k * 0.6)
        x = x0 + k * 22
        m = np.zeros(img.shape, np.float32)
        cv2.line(m, (x, int(center[x] - half[x] - 40)), (x, int(center[x] + half[x] + 20)), 1.0, int(round(w)), cv2.LINE_AA)
        img += 10 * cv2.GaussianBlur(m, (0, 0), 0.8)
    put("ISO 10 FE", x0 - 10, int(center[x0] - half[x0] - 50), 0.6, 1)


def draw(img, kind, at, center, half, rng):
    x = int(at * W)
    cy, hf = float(center[x]), float(half[x])
    if kind == "기공":
        for _ in range(rng.integers(4, 8)):
            r = rng.uniform(3, 11)
            blob(img, x + rng.uniform(-60, 60), cy + rng.uniform(-0.6, 0.6) * hf, r, r * rng.uniform(0.8, 1.1), rng.uniform(9, 16), soft=1.0)
    elif kind == "슬래그":
        for k in range(3):
            blob(img, x + k * 30 + rng.uniform(-5, 5), cy + 0.25 * hf + rng.uniform(-4, 4), rng.uniform(16, 28), rng.uniform(5, 8),
                 rng.uniform(12, 16), angle=rng.uniform(-10, 10), soft=1.4)
    elif kind == "융합불량":
        y = int(cy - hf * 0.92)
        m = np.zeros(img.shape, np.float32)
        cv2.line(m, (x - 110, y), (x + 110, y + 3), 1.0, 4, cv2.LINE_AA)
        img -= 12 * cv2.GaussianBlur(m, (0, 0), 1.2)
    elif kind == "균열":
        pts, px, py = [], x, cy - hf * 0.2
        for _ in range(18):
            pts.append((int(px), int(py)))
            px += rng.uniform(5, 9)
            py += rng.uniform(-4, 5)
        m = np.zeros(img.shape, np.float32)
        cv2.polylines(m, [np.array(pts, np.int32)], False, 1.0, 2, cv2.LINE_AA)
        img -= 13 * cv2.GaussianBlur(m, (0, 0), 0.7)
    elif kind == "긁힘":  # 필름 표면 긁힘: 띠 밖 위쪽에 비스듬한 가는 선(밝음·어두움이 섞임)
        m = np.zeros(img.shape, np.float32)
        y0 = int(cy - hf - 70)
        cv2.line(m, (x - 300, y0 + 25), (x + 300, y0 - 15), 1.0, 1, cv2.LINE_AA)
        img -= 10 * m
    elif kind == "흐림":  # 노출 과다: 필름이 거의 검고 대비가 없다
        img[:] = 14 + 0.08 * (img - img.mean())


def seed_of(k: int, seed: int) -> int:
    """FILMS의 k번째 그림, 씨앗 번호 seed의 난수 씨앗."""
    return SEED + k + 1000 * seed


def make(rng_seed: int, joint_no: str, kinds) -> np.ndarray:
    rng = np.random.default_rng(rng_seed)
    center, half = band_geom(rng)
    img = base_film(rng, center, half)
    lead_marks(img, None, joint_no, center, half, rng)
    for kind, at in kinds:
        draw(img, kind, at, center, half, rng)
    img += rng.normal(0, 1.8, img.shape).astype(np.float32)  # 잔결
    return np.clip(img, 0, 255).astype(np.uint8)


def main(argv=None) -> int:
    out = Path((argv or sys.argv[1:])[0])
    out.mkdir(parents=True, exist_ok=True)
    listing = []
    for k, (name, joint_no, kinds, note, seed, role) in enumerate(FILMS):
        g = make(seed_of(k, seed), joint_no, kinds)
        ok, buf = cv2.imencode(".jpg", g, [cv2.IMWRITE_JPEG_QUALITY, 88])
        assert ok
        (out / f"{name}.jpg").write_bytes(buf.tobytes())
        listing.append({"file": f"{name}.jpg", "joint_no": joint_no, "drawn": [[k_, a_] for k_, a_ in kinds], "note": note, "seed": seed,
                        "role": role, "sha256": hashlib.sha256(buf.tobytes()).hexdigest(), "bytes": len(buf)})
    (out / "films.json").write_text(json.dumps(listing, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(listing, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
