"""판독 모델 구조. 검증된 plant-rt/code/model.py를 옮긴 것이다(동작 그대로).

달라진 곳은 pretrained 기본값뿐이다: 서버는 학습한 가중치 파일만 읽고 ImageNet 가중치 파일을 찾지 않는다.
"""
import os

import torch
import torch.nn as nn
import torch.nn.functional as F
import torchvision

CK = {"resnet18": "resnet18-f37072fd.pth", "resnet50": "resnet50-11ad3fa6.pth"}
CH = {"resnet18": (64, 64, 128, 256, 512), "resnet50": (64, 256, 512, 1024, 2048)}


class Seg(nn.Module):
    """ResNet + FPN. 출력은 입력의 절반 크기 지도 nc장."""

    def __init__(self, arch="resnet50", nc=5, pretrained=False):
        super().__init__()
        r = getattr(torchvision.models, arch)(weights=None)
        if pretrained:
            r.load_state_dict(torch.load(os.path.expanduser("~/.cache/torch/hub/checkpoints/" + CK[arch]), weights_only=True))
        self.st = nn.Sequential(r.conv1, r.bn1, r.relu)
        self.mp = r.maxpool
        self.l = nn.ModuleList([r.layer1, r.layer2, r.layer3, r.layer4])
        self.la = nn.ModuleList([nn.Conv2d(c, 96, 1) for c in CH[arch]])
        self.sm = nn.ModuleList([nn.Sequential(nn.Conv2d(96, 96, 3, 1, 1), nn.BatchNorm2d(96), nn.ReLU()) for _ in range(5)])
        self.hd = nn.Conv2d(96, nc, 1)
        nn.init.constant_(self.hd.bias, -4.0)  # 결함 화소는 드물다

    def forward(self, x):
        x = x.expand(-1, 3, -1, -1)
        f = [self.st(x)]
        y = self.mp(f[0])
        for m in self.l:
            y = m(y)
            f.append(y)
        z = self.sm[4](self.la[4](f[4]))
        for i in (3, 2, 1, 0):
            z = self.sm[i](self.la[i](f[i]) + F.interpolate(z, size=f[i].shape[2:], mode="nearest"))
        return self.hd(z)


def norm(x):
    """사진마다 밝기를 맞춘다. x: [B,1,H,W] uint8 또는 float"""
    x = x.float()
    return (x - x.mean((1, 2, 3), keepdim=True)) / (x.std((1, 2, 3), keepdim=True) + 5)
