"""히스토리 쓰기 (PMS 02 7.15절). 한 번의 저장·수신·처리에서 생긴 줄은 같은 묶음 번호(`batch_no`)를 가진다.

남기는 것(7.15절 표): 프로젝트 정보, 팀 구성, 작업(편집 저장·템플릿 생성·예상일정 반영 뒤 저장), 실적 반영(작업 실적 갱신 처리), 기준선(저장·삭제),
상태(프로젝트 상태 판정), 연동, 잠금(강제 해제·시간 초과 해제). 요약 행이 재계산으로 바뀐 값은 남기지 않는다.
경로 `path_cd`는 `화면` / `연동` / `배치` / `처리`(다른 문서가 부른 처리).
기록은 지우거나 고칠 수 없다(이 파일에는 쓰기뿐이다).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from .common import cd, fmt
from .models import PjHistory, WbTask


def next_batch_no(s: Session, pjt_seq: int) -> int:
    return (s.scalar(select(func.max(PjHistory.batch_no)).where(PjHistory.pjt_seq == pjt_seq)) or 0) + 1


class History:
    """한 묶음의 히스토리 쓰기. `add()`를 부를 때마다 한 줄이 생긴다."""

    def __init__(self, s: Session, pjt_seq: int, by_user_seq: int, path: str = "화면"):
        self.s = s
        self.pjt_seq = pjt_seq
        self.by = by_user_seq
        self.path = path
        self.batch_no = next_batch_no(s, pjt_seq)
        self.rows: list[PjHistory] = []

    def add(self, kind: str, item: str | None, before=None, after=None, *, task: WbTask | None = None, task_key: str | None = None,
            label: str | None = None, src_kind: str | None = None, src_key: str | int | None = None) -> PjHistory:
        r = PjHistory(pjt_seq=self.pjt_seq, batch_no=self.batch_no, hist_at=clock.now(), kind_cd=cd(self.s, "2010", kind),
                      task_key=task.task_key if task is not None else task_key, task_label=(label[:220] if label else None),
                      item_name=item, before_val=(fmt(before) or None) and fmt(before)[:1000],
                      after_val=(fmt(after) or None) and fmt(after)[:1000], by_user_seq=self.by, path_cd=self.path,
                      src_kind=src_kind, src_key=None if src_key is None else str(src_key)[:40])
        self.s.add(r)
        self.rows.append(r)
        return r

    def attach_snapshot(self, snap_seq: int) -> None:
        for r in self.rows:
            r.snap_seq = snap_seq

    def __len__(self) -> int:
        return len(self.rows)
