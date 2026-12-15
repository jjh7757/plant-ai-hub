"""Postfix 와 이야기하는 milter. 127.0.0.1:11331 에서만 듣는다(relay 의 네트워크 이름공간을 빌려 쓴다).

처리 원칙: 검사하지 못했는데 그냥 내보내지 않는다.
- 설정을 못 읽음·뜻밖의 오류 → TEMPFAIL(451, 보내는 쪽이 나중에 다시 보낸다) + 오류 줄
- 검사 시간·메모리 초과, 검사 프로세스 죽음, 열 수 없는 파일 → 보류(quarantine, hold 큐)
- Postfix 쪽 설정(default_action=tempfail)이 이 서버가 죽었을 때도 내보내지 않게 한다

로그는 판정 JSON 한 줄과 시작·오류 줄뿐이다(표준 출력).
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import traceback

import Milter

from .config import ConfigStore
from .engine import Outcome, process, run_worker

CONF_DIR = os.environ.get("DLP_CONF_DIR", "/etc/dlp")
LISTEN = os.environ.get("DLP_LISTEN", "inet:11331@127.0.0.1")  # 127.0.0.1 에서만. 바꾸지 않는다

_store = ConfigStore(CONF_DIR)
_log_lock = threading.Lock()
_gate: threading.BoundedSemaphore | None = None
_gate_lock = threading.Lock()


def log(line: str) -> None:
    with _log_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def _slots(n: int) -> threading.BoundedSemaphore:
    global _gate
    with _gate_lock:
        if _gate is None:
            _gate = threading.BoundedSemaphore(n)
        return _gate


class Dlp(Milter.Base):
    def __init__(self) -> None:
        self.id = Milter.uniqueID()
        self.src: str | None = None
        self.envelope_sender: str | None = None
        self.rcpts: list[str] = []
        self.headers: list[tuple[str, str]] = []
        self.spool = None
        self.size = 0
        self.oversize = False
        self.cap = 64 * 1024 * 1024

    def _reset_message(self) -> None:
        self.envelope_sender, self.rcpts, self.headers, self.size, self.oversize = None, [], [], 0, False
        if self.spool is not None:
            self.spool.close()
        self.spool = None

    def connect(self, hostname, family, hostaddr):
        self.src = hostaddr[0] if isinstance(hostaddr, tuple) and hostaddr else None
        return Milter.CONTINUE

    def envfrom(self, mailfrom, *params):
        self._reset_message()
        self.envelope_sender = mailfrom
        return Milter.CONTINUE

    def envrcpt(self, to, *params):
        self.rcpts.append(to)
        return Milter.CONTINUE

    def header(self, name, value):
        self.headers.append((name, value))
        return Milter.CONTINUE

    def eoh(self):
        self.spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
        try:
            self.cap = _store.get().policy.limits.message_bytes
        except Exception:  # 설정 오류는 끝(eom)에서 tempfail 로 처리한다
            self.cap = 64 * 1024 * 1024
        return Milter.CONTINUE

    def body(self, chunk):
        self.size += len(chunk)
        if self.size > self.cap:
            self.oversize = True  # 더 쌓지 않는다. 끝에서 검사불가로 보류한다
        elif self.spool is not None:
            self.spool.write(chunk)
        return Milter.CONTINUE

    def eom(self):
        try:
            return self._decide()
        except Exception as e:  # 이 메일 하나 때문에 milter 가 죽거나 검사 없이 통과하지 않는다
            log(f"DLP 오류 {type(e).__name__}: {str(e)[:200]}")
            if os.environ.get("DLP_DEBUG"):
                traceback.print_exc(file=sys.stdout)
            self.setreply("451", "4.7.1", "Data loss prevention check is unavailable, try again later")
            return Milter.TEMPFAIL
        finally:
            self._reset_message()

    def _decide(self):
        cfg = _store.get()
        head = "".join(f"{n}: {v}\r\n" for n, v in self.headers).encode("utf-8", "surrogateescape") + b"\r\n"
        body = b""
        if self.spool is not None:
            self.spool.seek(0)
            body = self.spool.read()
        raw = head + body
        lim = cfg.policy.limits

        def run(raw_: bytes):
            if self.oversize:
                from .scan import Findings, quick_files
                files = quick_files(raw_, lim.name_chars)
                return Findings(files=files, bytes=self.size, unscannable=["크기 상한 초과"]), None
            with _slots(lim.concurrent):
                return run_worker(raw_, _store.dir, lim)

        out: Outcome = process(raw, cfg=cfg, run=run, src=self.src, envelope_sender=self.envelope_sender, rcpts=self.rcpts)
        for line in out.errors:
            log(line)
        for line in out.lines:
            log(line)
        if out.action == "차단":
            self.setreply("550", "5.7.1", out.reply)
            return Milter.REJECT
        if out.action == "보류":
            self.quarantine(out.hold_reason)
        return Milter.ACCEPT

    def close(self):
        self._reset_message()
        return Milter.CONTINUE

    def abort(self):
        self._reset_message()
        return Milter.CONTINUE


def main() -> int:
    try:
        cfg = _store.get()
    except Exception as e:
        log(f"DLP 오류 시작하지 못함: 설정을 읽지 못함 ({type(e).__name__}: {str(e)[:200]})")
        return 2
    p = cfg.policy
    log(f"DLP 시작 listen={LISTEN} 정책 사내도메인={','.join(p.internal_domains)} 협력사={len(p.partners)} "
        f"등록문서={len(cfg.registry.docs)} 반출승인={len(cfg.approvals)} 검사상한={p.limits.worker_seconds}초")
    Milter.factory = Dlp
    Milter.set_flags(Milter.QUARANTINE)
    Milter.runmilter("dlp", LISTEN, 600)
    log("DLP 멈춤")
    return 0


if __name__ == "__main__":
    sys.exit(main())
