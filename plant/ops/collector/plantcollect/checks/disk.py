"""디스크 여유율(1시간). 10% 미만 상, 20% 미만 중(AI 02 4.4절).

볼륨은 `PLANTCOLLECT_DISKS`로 정한다(데이터 볼륨, 백업 대기 볼륨, 백업 저장소 …). 기본은 수집기를 돌리는 작업 드라이브 하나다.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable

from ..config import Config
from ..model import SRC_SERVER, CheckResult

GB = 1024 ** 3


def level_of(free_pct: float) -> str:
    return "상" if free_pct < 10 else "중" if free_pct < 20 else "정상"


def check_disks(cfg: Config, *, usage: Callable = shutil.disk_usage) -> list[CheckResult]:
    out = []
    for label, path in cfg.disks:
        try:
            u = usage(path)
        except OSError as e:
            out.append(CheckResult(check_id=f"disk:{label}", source=SRC_SERVER, category="디스크", asset=label, level="중",
                                   failed=True, title=f"디스크 {label}을(를) 읽지 못함", ok_title=f"디스크 {label} 읽기",
                                   detail=f"{path}: {type(e).__name__}", metrics={}))
            continue
        pct = round(u.free / u.total * 100, 1) if u.total else 0.0
        lv = level_of(pct)
        out.append(CheckResult(
            check_id=f"disk:{label}", source=SRC_SERVER, category="디스크", asset=label, level=lv,
            title=f"디스크 {label} 여유 {pct}% ({'10% 미만' if lv == '상' else '20% 미만'})", ok_title=f"디스크 {label} 여유",
            detail=f"여유 {u.free / GB:.1f}GB / 전체 {u.total / GB:.1f}GB",
            metrics={"free_pct": pct, "free_gb": round(u.free / GB, 1), "total_gb": round(u.total / GB, 1)}))
    return out
