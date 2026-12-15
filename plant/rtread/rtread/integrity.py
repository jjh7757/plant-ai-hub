"""모델 파일 무결성(설계서 04 5.3절 방식). 승인 기록의 SHA-256과 대조한다.

- 기동 때: 하나라도 다르거나 없으면 IntegrityError(기동 거부).
- 실행 중: recheck()가 다시 재어 다르면 '중지'로 바꾼다. 다시 맞아도 자동으로 풀지 않는다(재기동해야 한다).
"""
import hashlib
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

CHUNK = 1024 * 1024


class IntegrityError(RuntimeError):
    pass


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass(frozen=True)
class ModelFile:
    role: str  # "seg" | "band"
    path: str
    expected: str


class ModelGuard:
    def __init__(self, files):
        self.files = list(files)
        self._lock = threading.Lock()
        self._stopped = False
        self._verified_at = None
        self._actual = {}

    def startup(self):
        """파일을 한 번만 읽어 해시를 대조하고, 검사를 통과한 바로 그 바이트를 돌려준다(검사 뒤 바뀌어도 모델은 검사한 것)."""
        blobs = {}
        for f in self.files:
            try:
                data = Path(f.path).read_bytes()
            except OSError:
                raise IntegrityError(f"모델 파일({f.role})을 읽을 수 없습니다: {Path(f.path).name}") from None
            actual = sha256_bytes(data)
            if actual != f.expected:
                raise IntegrityError(f"모델 파일({f.role})의 해시가 승인 기록과 다릅니다: {Path(f.path).name}")
            blobs[f.role] = data
            self._actual[f.role] = actual
        with self._lock:
            self._verified_at = _now()
        return blobs

    def recheck(self):
        """다시 재어 비교한다. 하나라도 다르면 중지 상태로 바뀐다. 돌려주는 값은 통과 여부."""
        ok = True
        for f in self.files:
            try:
                actual = sha256_file(f.path)
            except OSError:
                actual = None
            if actual != f.expected:
                ok = False
        with self._lock:
            if not ok:
                self._stopped = True
            elif not self._stopped:
                self._verified_at = _now()
        return ok

    @property
    def ok(self):
        with self._lock:
            return not self._stopped

    @property
    def verified_at(self):
        with self._lock:
            return self._verified_at

    def describe(self):
        """/v1/rt/model용. 파일 이름만 낸다(전체 경로 아님)."""
        return [{"role": f.role, "name": Path(f.path).name, "sha256": f.expected} for f in self.files]
