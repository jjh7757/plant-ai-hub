"""필름 한 장 판독(설계서 50-AI/09 3.3절). 검증된 plant-rt/code/rtread.py의 Reader.

torch는 이 모듈 안에서만 import한다(서버의 나머지와 시험은 torch 없이 돈다).
칸 자르기·상자 만들기는 windows.py의 순수 함수를 부른다. 판정(합격·불합격)은 내지 않는다.
"""
import cv2
import numpy as np
import torch
import torch.nn.functional as F

from .model import Seg, norm
from .windows import CH, CW, FH, FW, film_score, marks, too_flat, windows


class Reader:
    def __init__(self, band_ckpt, seg_ckpt, threshold, device="xpu"):
        """band_ckpt·seg_ckpt: 파일 경로 또는 이미 읽어 해시를 확인한 바이트 스트림(BytesIO)"""
        self.dev, self.th = device, float(threshold)
        self.band = Seg("resnet18", nc=1, pretrained=False)
        self.band.load_state_dict(torch.load(band_ckpt, map_location="cpu"))
        self.seg = Seg("resnet50", pretrained=False)
        self.seg.load_state_dict(torch.load(seg_ckpt, map_location="cpu"))
        self.band = self.band.to(device).eval()
        self.seg = self.seg.to(device).to(memory_format=torch.channels_last).eval()

    @torch.no_grad()
    def find_band(self, gray):
        """용접부 띠 표시(영상과 같은 크기, bool)"""
        h, w = gray.shape
        x = torch.from_numpy(cv2.resize(gray, (FW, FH), interpolation=cv2.INTER_AREA))[None, None].to(self.dev)
        with torch.autocast(self.dev, dtype=torch.bfloat16):
            z = self.band(norm(x))
        p = F.interpolate(z.float(), size=(h, w), mode="bilinear").sigmoid()[0, 0].cpu().numpy()
        return p > 0.5

    @torch.no_grad()
    def score(self, gray, wins):
        """칸마다 지도 5장(칸 크기 = 필름 화소 그대로)"""
        x = np.stack([cv2.resize(gray[y:y + CH, x:x + CW], (2 * CW, 2 * CH), interpolation=cv2.INTER_CUBIC) for x, y in wins])
        out = []
        for a in range(0, len(x), 16):
            t = norm(torch.from_numpy(x[a:a + 16])[:, None].to(self.dev)).contiguous(memory_format=torch.channels_last)
            with torch.autocast(self.dev, dtype=torch.bfloat16):
                out.append(self.seg(t).float().sigmoid().cpu().numpy())
        return np.concatenate(out)  # [칸, 5, CH, CW]

    def read(self, gray, band=None):
        """gray: 필름 전체 흑백 영상(uint8, 세로 x 가로). band를 주면 그 띠를 쓴다."""
        if too_flat(gray):  # 노출 과다·부족처럼 밝기 폭이 거의 없으면 띠 찾기 모델이 띠를 지어내지 않게 먼저 거른다
            return {"status": "확인불가", "reason": "띠없음", "film_score": None, "marks": [], "windows": 0}
        band = self.find_band(gray) if band is None else band
        wins = windows(band)
        if not wins:
            return {"status": "확인불가", "reason": "띠없음", "film_score": None, "marks": [], "windows": 0}
        q = self.score(gray, wins)
        fs = film_score(q)
        ms = marks(wins, q, gray.shape, self.th)
        return {"status": "흔적있음" if fs > self.th else "흔적없음", "reason": None, "film_score": round(fs, 4),
                "marks": ms, "windows": len(wins)}
