"""torch 없이 도는 순수 함수. 판독 로직(칸 자르기·상자 만들기)은 검증된 plant-rt/code/rtread.py를 그대로 옮겼다.

설계서 50-AI/09 3.3절. 좌표는 넣은 영상의 화소 기준이다.
"""
import cv2
import numpy as np

KINDS = (("기공", "DT01"), ("균열", "DT02"), ("융합불량", "DT03"), ("슬래그 혼입", "DT05"))
FW, FH = 768, 224  # 띠 찾기 입력
CW, CH, STEP = 320, 176, 280  # 칸 크기와 간격(필름 화소). 모델에는 두 배로 키워 640x352로 넣는다
MIN_BAND = CW + 40  # 띠가 이보다 짧으면 칸을 자를 수 없다
MIN_SIDE = 64  # 영상 한 변이 이보다 작으면 필름으로 보지 않는다(서버 검사, 설계서에 값 없음)
MIN_RANGE = 10  # 줄인 영상(768x224)의 밝기 1~99% 폭이 이보다 좁으면 용접부를 찾을 수 없는 것으로 본다(노출 과다·부족, 빈 영상).
# 실제 필름 사진 21,606장(모두 정상)의 최솟값이 11이고(그 필름에도 띠가 표시돼 있었다) 0.1% 값이 31이라 실제 필름은 걸리지 않는다. 띠 찾기 모델이
# 거의 검은 영상에서도 띠를 그려 `흔적없음`을 낸 것을 시연용 꾸민 필름에서 찾아 넣었다(2026-12-15).



def too_flat(gray) -> bool:
    """밝기 폭이 너무 좁아 판독할 수 없는 영상인가(→ `확인불가`, 사유 `띠없음`). 판독 서버가 `흔적없음`이라고 잘못 말하지 않게 한다."""
    small = cv2.resize(gray, (FW, FH), interpolation=cv2.INTER_AREA)
    lo, hi = np.percentile(small, (1, 99))
    return float(hi - lo) < MIN_RANGE


class BadImage(ValueError):
    """영상을 쓸 수 없음. 메시지는 한국어이고 내부 정보를 담지 않는다."""


def windows(band):
    """띠를 따라 자른 칸의 왼쪽 위 좌표. 학습·시험 때(prep.py)와 같은 방식.

    band: 영상과 같은 크기의 bool 배열(세로 x 가로). 원래 코드는 영상 높이만 따로 썼으나 띠와 크기가 같아 band.shape를 쓴다.
    """
    h, w = band.shape
    xs = np.where(band.any(0))[0]
    if h < CH or len(xs) < MIN_BAND:
        return []
    out = []
    for x0 in range(xs[0], max(xs[0] + 1, xs[-1] - CW + 1), STEP):
        ys = np.where(band[:, x0 + CW // 2])[0]
        if len(ys):
            out.append((int(x0), int(np.clip(ys.mean() - CH / 2, 0, h - CH))))
    return out


def film_score(q):
    """칸마다 '아무 흔적' 지도에서 가장 높은 12점의 평균 → 칸 점수, 그중 최고가 필름 점수. q: [칸, 5, CH, CW]"""
    top = np.sort(q[:, 0].reshape(len(q), -1), 1)[:, -12:].mean(1)
    return float(top.max())


def marks(wins, q, shape, th):
    """칸 지도들을 필름 크기로 합쳐 문턱을 넘는 덩어리마다 상자 하나. 점수 높은 순 50개까지."""
    h, w = shape
    full = np.zeros((5, h, w), np.float32)
    for (x, y), m in zip(wins, q):
        np.maximum(full[:, y:y + CH, x:x + CW], m, out=full[:, y:y + CH, x:x + CW])
    n, lab, box, _ = cv2.connectedComponentsWithStats((full[0] > th).astype(np.uint8))
    out = []
    for k in range(1, n):
        x, y, bw, bh, area = box[k]
        if area < 4:
            continue
        m = lab == k
        kind = int(np.argmax([full[c][m].mean() for c in range(1, 5)]))
        out.append({"x": int(x), "y": int(y), "w": int(bw), "h": int(bh), "score": round(float(full[0][m].max()), 4),
                    "kind": KINDS[kind][0], "kind_cd": KINDS[kind][1]})
    return sorted(out, key=lambda d: -d["score"])[:50]


def decode(data, max_side=30000):
    """영상 바이트 → 8비트 흑백(세로 x 가로). 쓸 수 없으면 BadImage.

    16비트는 0.5·99.5 백분위수로 잘라 0~255로 늘린다. 학습 자료가 8비트 JPEG였으므로 이 변환은 가정이다.
    """
    try:
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    except cv2.error:
        img = None
    if img is None:
        raise BadImage("영상을 읽을 수 없습니다.")
    if img.dtype not in (np.uint8, np.uint16):
        raise BadImage("지원하지 않는 영상 형식입니다(8비트·16비트만 가능).")
    if img.ndim == 3:
        c = img.shape[2]
        if c == 3:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        elif c == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        elif c == 1:
            img = img[:, :, 0]
        else:
            raise BadImage("지원하지 않는 영상 형식입니다.")
    elif img.ndim != 2:
        raise BadImage("지원하지 않는 영상 형식입니다.")
    h, w = img.shape
    if max(h, w) > max_side:
        raise BadImage(f"영상이 너무 큽니다(한 변 {max_side}화소 이하).")
    if min(h, w) < MIN_SIDE:
        raise BadImage(f"영상이 너무 작습니다(한 변 {MIN_SIDE}화소 이상).")
    if img.dtype == np.uint16:
        lo, hi = np.percentile(img, [0.5, 99.5])
        if hi <= lo:
            lo, hi = float(img.min()), float(img.max())
        if hi <= lo:
            return np.zeros((h, w), np.uint8)
        img = np.clip((img.astype(np.float32) - lo) / (hi - lo) * 255.0, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(img)
