"""시연 서버의 백업 서비스: `plantbackup`을 일정대로 돌리고, 조치 서버의 로그 백업 부탁을 받는다(표준 라이브러리만).

시연 서버의 날짜는 매일 넘어가 허브의 아침 점검(07:30)이 매일 도는데, 백업은 재시드 때 시드가 한 번 하고 끝난다. 그러면 다음 날부터
"24시간 안에 성공한 전체 백업 없음"과 "허브 감사 앵커 백업 1시간 초과"가 늘 뜬다. 이 서비스가 그것을 메운다. 백업 체인은 이 서비스 한 곳만 만든다.

일정(시각은 시연 서버의 실제 시·분 = 시연 시각의 시·분, KST):
- 매일 01:00  `full` → `log` → `files` → `prune --days 14`. 전체가 실패하면 로그는 건너뛴다(받침이 없다).
- 매시 정각+5분  `anchors`. 허브가 매시 AU.ANCHOR로 앵커를 만들고, 수거하지 않은 채 1시간이 넘으면 아침 점검에 걸린다.
  `--report`는 주지 않는다: 시드는 같은 날 이미 보고했어도 목록을 다시 올려 확인하려고 쓰지만, 상시에는 `anchors`가 하루 한 번(그날 첫 실행)
  목록을 보고하는 기본 동작이 맞다(매시 보고하면 백업 기록 `op_backup_run`에 앵커 줄이 하루 24개씩 쌓인다).
- 매시 10분과 40분  `log`(정기 로그 백업). 설계 목표가 복구 시점 목표(RPO) 30분이고, 운영 수집기가 마지막 로그 백업이 1시간을 넘으면
  `sql:<DB>:logbackup`을 "중" 경보로 내기 때문이다. 정각·30분은 아침 점검(07:30)·앵커(05분)와 겹치지 않게 피했다.
  잠금은 5초만 기다린다(`PLANTBACKUP_LOCK_WAIT_SEC=5`). 다른 백업이 길게 돌고 있어 종료 코드 75(잠금 시간 초과)면 그 번은 건너뛰고 로그 한 줄만
  남긴다(다음 번이 30분 뒤에 이어서 받는다). 다른 실패도 로그에 남긴다. 이렇게 쌓이는 백업 기록(`op_backup_run`)은 하루 약 240줄이며,
  아침 점검 브리핑이 대상·종류별 요약으로 줄여 싣는다.
  01:00 체인 안의 `log`는 그대로 둔다: 전체 직후의 로그 백업이 새 전체를 받침으로 한 첫 로그 사슬을 곧바로 잇는다. 체인이 도는 동안(01:10 칸)과
  체인 직후에는 그 칸의 정기 로그를 다시 하지 않는다(체인의 로그가 그 칸을 채운 것으로 친다).
  조사 체험은 erp 로그를 채운 뒤 15초 안에 경보가 나므로 정기 로그 백업과 겹치는 일은 드물고, 겹치면 정상 백업이 로그를 비운 것이라 사실과 맞다.
- 켜질 때: 저장소의 마지막 전체 백업 목록 파일이 24시간(실제 시계)보다 오래되었으면 바로 체인을 한 번 돈다. 목록 파일의 수정 시각으로 판단하므로
  허브나 DB에 묻지 않는다.
- 켜질 때 재시드 표시(`<data_dir>/.reseed-chain`, 시드가 끝날 때 seeder가 쓴다)가 있으면 목록 파일의 나이와 상관없이 체인을 한 번 돌고 표시를 지운다.
  시드의 백업은 허브 시계를 시나리오 날짜(2026-12-19)로 옮긴 채 하므로 허브의 백업 기록(`op_backup_run`)이 시나리오 시각이다. 상시 앱은 실제 날짜로
  돌아(폭 0) 2026-12-19 뒤에 재시드하면 허브 감시(`OP.WATCH`)가 다섯 대상 모두 "전체 백업 24시간 초과"(상, 즉시 메일)를 내는데, 목록 파일은 방금 만들어져
  위 나이 판단으로는 체인을 돌지 않고 다음 01:00까지 경보가 남았다(2026-12-20 로컬 재시드). 이 체인이 실제 시각의 전체·로그·첨부 기록을 남긴다.
  `server/reseed.sh`는 표시가 지워질 때까지 기다린 뒤 허브 작업자(감시를 돌린다)를 띄운다. 체인 도중 멈추면(SIGTERM) 표시를 남겨 다음에 다시 돈다.
  수집기의 `sql:<DB>:logbackup`(1시간)은 SQL Server의 실제 시계로 재므로 이 문제가 없고, 앵커는 허브의 `AU.ANCHOR`가 실제 시각으로 만든다.

요청 받기(1초마다): `/run/backup-ask/want`(읽기 전용 마운트) 한 줄이 정확히 `<소문자 16진 8~32자> log erp`일 때만
`plantbackup log --only erp`를 `PLANTBACKUP_LOCK_WAIT_SEC=50`으로 돌리고 결과를 `/run/backup-out/ack`에 한 줄로 쓴다(`<id> ok` 또는
`<id> fail <잠금 시간 초과|백업 실패>`). 꼴이 다르면 아무것도 하지 않고 ack도 쓰지 않는다. 같은 id는 한 번만, 켜질 때 이미 있던 want의 id는 본 것으로 친다.
백업은 됐는데 허브 보고만 실패(대기열에 남음)하면 `ok`이고, 보고 실패는 서비스 로그에만 남긴다.
일정 작업과 요청은 서로 다른 스레드이고, 저장소를 같이 쓰지 않도록 plantbackup의 잠금(`.run.lock`)이 순서를 지킨다.
요청 쪽은 잠금을 50초만 기다리므로(조치 서버는 60초 기다린다) 긴 일정 작업과 겹치면 `fail 잠금 시간 초과`로 답한다.

서비스 로그는 표준 출력. 비밀값은 찍지 않는다(plantbackup 출력의 끝 몇 줄만, 줄마다 잘라서). SIGTERM이면 돌고 있는 명령을 멈추고 끝난다.
"""

from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9), "KST")
WANT_RE = re.compile(r"([0-9a-f]{8,32}) log (erp)")
EXIT_LOCK_TIMEOUT = 75  # plantbackup/lock.py와 같은 값
DAILY_HOUR, ANCHOR_MINUTE = 1, 5
LOG_MINUTES = (10, 40)
LOG_LOCK_WAIT = "5"
DAILY_CHAIN = (("full",), ("log",), ("files",), ("prune", "--days", "14"))
REQ_LOCK_WAIT = "50"
FRESH_FULL_SEC = 24 * 3600
RESEED_MARK = ".reseed-chain"  # 시드가 끝날 때 쓰는 표시(seed/seed.py mark_reseed_chain)


def log(msg: str) -> None:
    print(f"{datetime.now(KST):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def parse_want(raw: bytes) -> tuple[str, str] | None:
    """want 파일 내용 → (id, db). 한 줄(끝의 줄바꿈 하나만 허용)이 꼴과 정확히 같을 때만."""
    if len(raw) > 128:
        return None
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    if text.endswith("\n"):
        text = text[:-1]
    m = WANT_RE.fullmatch(text)
    return (m.group(1), m.group(2)) if m else None


def due_jobs(now: datetime, fired: set[str]) -> list[str]:
    """지금 해야 하는 일정 작업의 열쇠(`daily-날짜`, `anchors-날짜시`, `log-날짜시분`). 늦게 켜져도 같은 시(時) 안이면 따라잡고, 한 번 한 열쇠는 다시 하지 않는다.

    로그 백업은 시(時)마다 10분·40분 두 칸이고, 지금 시각 이전에 시작한 칸 중 가장 늦은 한 칸만 본다(예: 45분이면 40분 칸 하나).
    """
    out = []
    if now.hour == DAILY_HOUR and (k := f"daily-{now:%Y%m%d}") not in fired:
        out.append(k)
    if now.minute >= ANCHOR_MINUTE and (k := f"anchors-{now:%Y%m%d%H}") not in fired:
        out.append(k)
    if (k := log_slot_key(now)) and k not in fired:
        out.append(k)
    return out


def log_slot_key(now: datetime) -> str | None:
    """지금이 속한 정기 로그 백업 칸의 열쇠(`log-날짜시분`). 매시 10분 전이면 없다(그 시의 첫 칸이 아직 아니다)."""
    mins = [m for m in LOG_MINUTES if now.minute >= m]
    return f"log-{now:%Y%m%d%H}{max(mins):02d}" if mins else None


def last_full_age_sec(data_dir: Path, now_ts: float | None = None) -> float | None:
    """저장소의 마지막 전체 백업 목록 파일(`<대상>-전체-….json`)의 수정 시각으로부터 지난 초. 없으면 None."""
    d = data_dir / "store" / "mssql" / "manifests"
    try:
        ts = max(p.stat().st_mtime for p in d.glob("*-전체-*.json"))
    except (OSError, ValueError):
        return None
    return (time.time() if now_ts is None else now_ts) - ts


class Service:
    def __init__(self, pb: list[str], ask_dir: Path, out_dir: Path, data_dir: Path, clock=lambda: datetime.now(KST)):
        self.pb, self.ask_dir, self.out_dir, self.data_dir, self.clock = pb, ask_dir, out_dir, data_dir, clock
        self.stop = threading.Event()
        self.fired: set[str] = set()
        self.seen: set[str] = set()
        self._bad = None
        self._children: list[subprocess.Popen] = []
        self._cl = threading.Lock()

    # ---- plantbackup 실행 ----
    def run_pb(self, args: tuple[str, ...], lock_wait: str | None = None, timeout: float = 3600) -> tuple[int, str]:
        env = dict(os.environ)
        if lock_wait is not None:
            env["PLANTBACKUP_LOCK_WAIT_SEC"] = lock_wait
        try:
            p = subprocess.Popen([*self.pb, *args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        except OSError as e:
            log(f"plantbackup {args[0]} 실행 못함: {type(e).__name__}")
            return 1, ""
        with self._cl:
            self._children.append(p)
        try:
            out, _ = p.communicate(timeout=timeout)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            p.kill()
            out, _ = p.communicate()
            rc = 1
            log(f"plantbackup {args[0]} 시간 초과({int(timeout)}초)로 멈춤")
        finally:
            with self._cl:
                self._children.remove(p)
        text = out.decode("utf-8", errors="replace")
        for ln in text.strip().splitlines()[-6:]:
            log(f"  [{args[0]}] {ln[:200]}")
        return rc, text

    def terminate_children(self) -> None:
        with self._cl:
            for p in self._children:
                try:
                    p.terminate()
                except OSError:
                    pass

    # ---- 일정 ----
    def run_daily(self) -> None:
        log("매일 체인 시작: full → log → files → prune")
        full_rc = 0
        for args in DAILY_CHAIN:
            if self.stop.is_set():
                return
            if args[0] == "log" and full_rc != 0:
                log("전체 백업이 실패해 로그 백업은 건너뜀")
                continue
            rc, _ = self.run_pb(args)
            if args[0] == "full":
                full_rc = rc
            if args[0] == "log" and (k := log_slot_key(self.clock())):
                self.fired.add(k)  # 체인의 로그가 이 칸의 정기 로그 몫을 한다
            log(f"{args[0]} 종료 코드 {rc}")

    def run_log(self) -> None:
        """정기 로그 백업(잠금 5초). 잠금 시간 초과(75)는 다른 백업이 길게 도는 중이므로 건너뛰고 다음 칸에 맡긴다."""
        rc, _ = self.run_pb(("log",), lock_wait=LOG_LOCK_WAIT, timeout=600)
        if rc == 0:
            log("정기 로그 백업 종료 코드 0")
        elif rc == EXIT_LOCK_TIMEOUT:
            log("정기 로그 백업은 잠금 시간 초과로 건너뜀(다음 칸에서 이어서 받는다)")
        else:
            log(f"정기 로그 백업 실패: 종료 코드 {rc}")

    def tick(self) -> None:
        for k in due_jobs(self.clock(), self.fired):
            self.fired.add(k)
            if k.startswith("daily-"):
                self.run_daily()
            elif k.startswith("log-"):
                self.run_log()
            else:
                rc, _ = self.run_pb(("anchors",))
                log(f"anchors 종료 코드 {rc}")
        if len(self.fired) > 200:  # 오래된 열쇠를 버린다(열쇠에 날짜가 들어 있어 되살아나지 않는다)
            self.fired = set(sorted(self.fired)[-100:])

    def startup_catchup(self) -> None:
        now = self.clock()
        mark = self.data_dir / RESEED_MARK
        if mark.exists():
            log("재시드 표시가 있음: 시드의 백업 기록은 시나리오 시각이라 실제 시각으로 체인을 한 번 돈다")
            self.fired.add(f"daily-{now:%Y%m%d}")
            self.run_daily()
            if not self.stop.is_set():  # 도중에 멈췄으면 표시를 남겨 다음에 다시 돈다
                mark.unlink(missing_ok=True)
                log("재시드 표시를 지움")
            return
        age = last_full_age_sec(self.data_dir)
        if age is not None and age < 12 * 3600:  # 방금 만든 전체(재시드 직후 등)가 있으면 오늘 몫으로 친다
            self.fired.add(f"daily-{now:%Y%m%d}")
        if age is None or age > FRESH_FULL_SEC:
            log("마지막 전체 백업이 " + ("없음" if age is None else f"{int(age // 3600)}시간 전") + ": 지금 체인을 한 번 돈다")
            self.fired.add(f"daily-{now:%Y%m%d}")
            self.run_daily()

    def schedule_loop(self) -> None:
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                log(f"일정 처리 오류: {type(e).__name__}")
            self.stop.wait(1.0)

    # ---- 요청 ----
    def _read_want(self) -> bytes | None:
        try:
            with (self.ask_dir / "want").open("rb") as f:
                return f.read(129)
        except OSError:
            return None

    def init_seen(self) -> None:
        raw = self._read_want()
        if raw is not None and (w := parse_want(raw)):
            self.seen.add(w[0])
            log("켜질 때 이미 있던 요청은 하지 않음")

    def write_ack(self, id_: str, ok: bool, why: str = "") -> None:
        line = f"{id_} ok\n" if ok else f"{id_} fail {why}\n"
        tmp = self.out_dir / f".ack.{os.getpid()}.tmp"
        tmp.write_text(line, encoding="utf-8")
        os.replace(tmp, self.out_dir / "ack")

    def poll_want(self) -> bool:
        """want를 한 번 본다. 처리했으면 True."""
        raw = self._read_want()
        if raw is None:
            return False
        w = parse_want(raw)
        if w is None:
            sig = hash(raw)
            if sig != self._bad:  # 같은 내용은 한 번만 적는다. 내용은 남기지 않는다
                self._bad = sig
                log(f"want 꼴이 맞지 않아 무시({len(raw)}바이트)")
            return False
        self._bad = None
        id_ = w[0]
        if id_ in self.seen:
            return False
        self.seen.add(id_)
        log(f"로그 백업 요청 {id_[:8]}…: erp")
        rc, out = self.run_pb(("log", "--only", w[1]), lock_wait=REQ_LOCK_WAIT, timeout=300)
        if rc == 0:
            if "대기열에 남김" in out:
                log("백업은 됐고 허브 보고만 실패(대기열에 남김)")
            self.write_ack(id_, True)
        else:
            self.write_ack(id_, False, "잠금 시간 초과" if rc == EXIT_LOCK_TIMEOUT else "백업 실패")
        log(f"요청 {id_[:8]}… 종료 코드 {rc}")
        return True

    def request_loop(self) -> None:
        while not self.stop.is_set():
            try:
                self.poll_want()
            except Exception as e:  # noqa: BLE001
                log(f"요청 처리 오류: {type(e).__name__}")
            self.stop.wait(1.0)


def main() -> int:
    pb = shlex.split(os.environ.get("BACKUPD_PLANTBACKUP", "/app/plant/ops/backup/.venv/bin/plantbackup"))
    svc = Service(pb, Path(os.environ.get("BACKUPD_ASK_DIR", "/run/backup-ask")), Path(os.environ.get("BACKUPD_OUT_DIR", "/run/backup-out")),
                  Path(os.environ.get("PLANTBACKUP_DATA_DIR", "/var/lib/plant/backup")))

    def bye(*_):
        svc.stop.set()
        svc.terminate_children()

    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    log("백업 서비스 시작: 매일 01:00 체인, 매시 10·40분 로그 백업, 매시 05분 앵커, 요청은 1초마다 확인")
    svc.init_seen()
    ts = [threading.Thread(target=svc.request_loop, daemon=True)]
    for t in ts:
        t.start()
    svc.startup_catchup()
    sched = threading.Thread(target=svc.schedule_loop, daemon=True)
    sched.start()
    svc.stop.wait()
    sched.join(10)
    log("백업 서비스 끝")
    return 0


if __name__ == "__main__":
    sys.exit(main())
