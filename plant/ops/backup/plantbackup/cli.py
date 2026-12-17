"""종료 코드: 0 성공(허브 보고가 실패해 대기열에 남아도 0, 출력에 '대기열에 남김'), 1 백업·시험 자체 실패, 75 다른 백업 작업의 잠금을 기다리다 시간 초과.

`uv run plantbackup full|diff|log|files|restore-test|anchors|report|offsite|prune|status|cert-export|cert-import|ifkey`.

    full / diff / log [--only erp,pms]   암호화 백업(전체·차등·로그). 끝나면 IF-AI-21로 보고(`--no-report`면 대기열에만)
    files [--only erp,gw]                첨부 폴더 사본과 목록(같은 해시는 건너뜀)
    restore-test [--only hub]            복구 시험 ⓪~⑧(복구 시험 인스턴스에서). 하나라도 실패면 종료 코드 1
    anchors [--report] [--from-start]    IF-AI-23로 앵커 수거(추가 전용 파일). 하루 한 번 IF-AI-21 `kind=앵커` 보고
    report                               대기열에 남은 보고를 다시 보낸다
    offsite [--upload]                   오프사이트(S3) 업로드. 기본은 계획만(--dry-run), 실제 전송은 --upload
    prune [--days 14]                    백업 저장소 정리(대상별 가장 최근 전체 사슬은 남김). 대기 폴더(STAGING_DIR)의 오래된 .bak도 지움
    status                               저장소·앵커·대기열 현황
    cert-export / cert-import            백업 인증서 내보내기(운영 → 로컬 사본) / 들여오기(로컬 사본 → 복구 시험 인스턴스)
    ifkey input <계정ID>                 허브가 발급한 인증키를 환경 변수 PLANT_IF_KEY로 받아 암호화해 둔다
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

from . import anchors as anc
from . import files as filesmod
from . import mssql_engine, offsite
from .config import Config
from .hubclient import KeyMissing, SendReport, send_outbox, store_key
from .lock import EXIT_LOCK_TIMEOUT, LOCKED_CMDS, LockTimeout, run_lock
from .runner import anchors_run, backup_payload, engine, restore_payload, send
from .store import list_manifests, load_state
from .util import now


def _out(s: str = "") -> None:
    print(s, flush=True)


def _only(cfg: Config, a, default=None) -> list[str]:
    names = [x.strip() for x in (a.only or "").split(",") if x.strip()] or list(default or cfg.targets)
    return names


def _send_line(sr: SendReport) -> str:
    if sr.notes:
        return sr.notes[0]
    s = f"허브 보냄 {sr.sent}건, 건너뜀 {sr.skipped}건, 거절 {sr.dead}건"
    if sr.retry_later:
        s += f", 대기열에 남김({sr.error})"
    elif sr.dead:
        s += f" ({sr.error})"
    return s


def _backup(cfg: Config, kind: str, a) -> int:
    eng = engine(cfg)
    bad = 0
    if cfg.engine == "sqlite" and kind != "전체":
        _out(f"[{kind}] sqlite 엔진은 전체 사본만 만듭니다(차등·로그 백업 없음). 건너뜁니다.")
        return 0
    for t in _only(cfg, a):
        m = eng.backup(cfg, t, kind)
        if m["result"] == "성공":
            mb = m["size_bytes"] / 1024 / 1024
            _out(f"[{kind}] {t}: 성공 {mb:.2f} MB, 표 {len(m.get('rows') or {})}개 행 수 기록, 목록 해시 {m['manifest_hash'][:12]}…")
        else:
            bad += 1
            _out(f"[{kind}] {t}: 실패 — {m.get('message')}")
        _out("  " + _send_line(send(cfg, backup_payload(m), no_report=a.no_report)))
    return 1 if bad else 0


def _files(cfg: Config, a) -> int:
    bad = 0
    for t in _only(cfg, a, default=list(cfg.attach)):
        m = filesmod.backup_files(cfg, t)
        if m["result"] == "성공":
            _out(f"[첨부] {t}: {m['message']} ({m['size_bytes']} B)")
        else:
            bad += 1
            _out(f"[첨부] {t}: 실패 — {m.get('message')}")
        _out("  " + _send_line(send(cfg, backup_payload({**m, "target": t}), no_report=a.no_report)))
    return 1 if bad else 0


def _restore_test(cfg: Config, a) -> int:
    eng = engine(cfg)
    bad = 0
    for t in _only(cfg, a):
        r = eng.restore_test(cfg, t)
        _out(f"[복구시험] {t}: {r['result']} (rto_sec={r.get('rto_sec')})")
        for s in r.get("steps", []):
            _out("   " + s)
        if r["result"] != "성공":
            bad += 1
            _out("   사유: " + r["message"])
        _out("   " + _send_line(send(cfg, restore_payload(r), no_report=a.no_report)))
    return 1 if bad else 0


def _anchors(cfg: Config, a) -> int:
    try:
        res, sr, payload = anchors_run(cfg, force_report=a.report, from_start=a.from_start, no_report=a.no_report)
    except KeyMissing as e:
        _out(str(e))
        return 1
    _out(f"앵커: 가져옴 {res.fetched}개, 새로 쌓음 {res.added}개, 보관 총 {len(anc.read_all(cfg.anchor_path))}개")
    for x in res.problems + res.conflicts:
        _out("  어긋남: " + x)
    if res.error:
        _out("  가져오기 오류: " + res.error)
    if payload is not None:
        _out(f"  앵커 목록 보고({payload['result']}): " + (_send_line(sr) if sr else "대기열에만 둠"))
    else:
        _out("  오늘은 이미 목록을 보고했습니다(또는 보낼 앵커가 없습니다).")
    return 1 if (res.problems or res.conflicts or res.error) else 0


def _report(cfg: Config) -> int:
    try:
        sr = send_outbox(cfg)
    except KeyMissing as e:
        _out(str(e))
        return 1
    _out(_send_line(sr))
    return 1 if sr.dead or sr.retry_later else 0


def _offsite(cfg: Config, a) -> int:
    try:
        s = offsite.run(cfg, upload=a.upload and not a.dry_run)
    except (ValueError, ImportError) as e:
        _out(str(e))
        return 1
    _out(("(--dry-run: 전송하지 않았습니다)" if s["dry_run"] else "업로드했습니다") + f" 대상 {s['planned']}개, {s['bytes']} B, 올림 {s['uploaded']}개")
    for line in s["items"][:20]:
        _out("  " + line)
    if len(s["items"]) > 20:
        _out(f"  … 외 {len(s['items']) - 20}개")
    return 0


def _prune_staging(cfg: Config, days: int) -> int:
    """SQL Server가 BACKUP TO DISK로 쓰는 대기 폴더(STAGING_DIR)의 오래된 .bak을 지운다. 저장소로 가져온 뒤에도 거기 남기 때문에 치우지 않으면 쌓인다.
    저장소 쪽 사본은 위에서 목록 기준으로 정리하므로, 여기서는 파일 수정 시각만 본다(`<대상>_*.bak`만, 폴더를 읽거나 지울 수 없으면 건너뛴다)."""
    if not cfg.staging_dir:
        return 0
    d = Path(cfg.staging_dir)
    if not d.is_dir():
        return 0
    limit = time.time() - days * 86400
    n = 0
    for t in cfg.targets:
        for f in d.glob(f"{t}_*.bak"):
            try:
                if f.is_file() and f.stat().st_mtime < limit:
                    f.unlink()
                    n += 1
            except OSError:
                continue
    return n


def _prune(cfg: Config, a) -> int:
    cutoff = (now() - timedelta(days=a.days)).isoformat()
    removed = 0
    for t in cfg.targets:
        ms = [m for m in list_manifests(cfg, target=t) if m.get("engine") == cfg.engine and m["result"] == "성공"]
        keep_from = None
        fulls = [m for m in ms if m["kind"] == "전체"]
        if fulls:
            keep_from = fulls[-1]["started_at"]  # 가장 최근 전체 사슬은 남긴다
        for m in ms:
            if m["started_at"] < cutoff and (keep_from is None or m["started_at"] < keep_from):
                for f in m["files"]:
                    p = cfg.target_dir(t) / f["name"]
                    p.unlink(missing_ok=True)
                (cfg.manifest_dir / f"{m['run_id']}.json").unlink(missing_ok=True)
                removed += 1
    staged = _prune_staging(cfg, a.days)
    _out(f"{a.days}일 지난 백업 {removed}건을 정리했습니다." + (f" 대기 폴더의 .bak {staged}개도 지웠습니다." if staged else ""))
    return 0


def _status(cfg: Config) -> int:
    _out(f"엔진 {cfg.engine}, 저장소 {cfg.store}")
    for t in cfg.targets:
        ms = [m for m in list_manifests(cfg, target=t) if m.get("engine") in (cfg.engine, None)]
        last = {}
        for m in ms:
            last[m["kind"]] = m["started_at"]
        _out(f"  {t}: " + (", ".join(f"{k} {v[:16]}" for k, v in last.items()) or "백업 없음"))
    rows = anc.read_all(cfg.anchor_path)
    _out(f"앵커 보관 {len(rows)}개" + (f", 마지막 순번 {rows[-1]['anchor_seq']}" if rows else "") +
         (", 파일 문제: " + "; ".join(anc.verify_file(cfg.anchor_path)) if anc.verify_file(cfg.anchor_path) else ""))
    pend = len(list(cfg.outbox_dir.glob("*.json"))) if cfg.outbox_dir.exists() else 0
    dead = len(list((cfg.data_dir / "dead").glob("*.json"))) if (cfg.data_dir / "dead").exists() else 0
    _out(f"허브로 보낼 것(대기) {pend}건, 거절 {dead}건, 마지막 앵커 보고 {load_state(cfg).get('anchor_reported_on') or '없음'}")
    _out(f"연동 키 {cfg.account}: " + ("있음" if cfg.key_path.exists() else "없음"))
    return 0


def _cert_export(cfg: Config) -> int:
    sa, kp = os.environ.get("MSSQL_SA_PASSWORD", ""), os.environ.get("BACKUP_CERT_KEY_PASSWORD", "")
    if not (sa and kp):
        _out("환경 변수 MSSQL_SA_PASSWORD, BACKUP_CERT_KEY_PASSWORD가 필요합니다(plant/.env를 --env-file로).")
        return 1
    for p in mssql_engine.cert_export(cfg, sa, kp):
        _out(f"내보냄: {p}  ({p.stat().st_size} B)")
    _out("이 파일과 BACKUP_CERT_KEY_PASSWORD를 봉인해 두 사람이 나눠 보관하십시오(ops/README.md). 컨테이너 안의 파일은 지웠습니다.")
    return 0


def _cert_import(cfg: Config) -> int:
    sa, kp = os.environ.get("MSSQL_RT_SA_PASSWORD", ""), os.environ.get("BACKUP_CERT_KEY_PASSWORD", "")
    if not (sa and kp):
        _out("환경 변수 MSSQL_RT_SA_PASSWORD, BACKUP_CERT_KEY_PASSWORD가 필요합니다.")
        return 1
    _out(mssql_engine.cert_import(cfg, sa, kp))
    return 0


def _ifkey(cfg: Config, a) -> int:
    if a.account_id != cfg.account:
        _out(f"이 도구의 연동 계정은 {cfg.account}입니다.")
        return 1
    raw = (os.environ.get("PLANT_IF_KEY") or "").strip()
    if not raw:
        _out("환경 변수 PLANT_IF_KEY에 인증키를 담아 실행하십시오(명령 인자로는 받지 않습니다).")
        return 1
    try:
        _out(store_key(cfg, raw, a.base_url))
    except KeyMissing as e:
        _out(str(e))
        return 1
    return 0


def _dispatch(cfg: Config, a) -> int:
    match a.cmd:
        case "full" | "diff" | "log":
            return _backup(cfg, {"full": "전체", "diff": "차등", "log": "로그"}[a.cmd], a)
        case "files":
            return _files(cfg, a)
        case "restore-test":
            return _restore_test(cfg, a)
        case "anchors":
            return _anchors(cfg, a)
        case "report":
            return _report(cfg)
        case "offsite":
            return _offsite(cfg, a)
        case "prune":
            return _prune(cfg, a)
        case "status":
            return _status(cfg)
        case "cert-export":
            return _cert_export(cfg)
        case "cert-import":
            return _cert_import(cfg)
        case "ifkey":
            return _ifkey(cfg, a)
    return 0


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="plantbackup", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, only=True):
        if only:
            p.add_argument("--only", default="", help="쉼표로 구분한 대상(예: erp,hub)")
        p.add_argument("--no-report", action="store_true", help="허브로 보내지 않고 대기열에만 둔다")

    for name in ("full", "diff", "log", "files", "restore-test"):
        common(sub.add_parser(name))
    pa = sub.add_parser("anchors")
    common(pa, only=False)
    pa.add_argument("--report", action="store_true", help="오늘 이미 보고했어도 목록을 보고한다")
    pa.add_argument("--from-start", action="store_true", help="처음부터 받아 보관본과 대조한다")
    sub.add_parser("report")
    po = sub.add_parser("offsite")
    po.add_argument("--upload", action="store_true", help="실제로 보낸다(기본은 계획만)")
    po.add_argument("--dry-run", action="store_true", help="계획만 보여 준다(기본)")
    pp = sub.add_parser("prune")
    pp.add_argument("--days", type=int, default=14)
    sub.add_parser("status")
    sub.add_parser("cert-export")
    sub.add_parser("cert-import")
    pk = sub.add_parser("ifkey")
    ks = pk.add_subparsers(dest="sub", required=True)
    ki = ks.add_parser("input")
    ki.add_argument("account_id")
    ki.add_argument("--base-url", default=None)
    a = ap.parse_args(argv)

    cfg = Config.from_env()
    try:
        if a.cmd in LOCKED_CMDS:
            with run_lock(cfg.data_dir):  # 저장소를 바꾸는 명령끼리는 한 번에 하나(plantbackup/lock.py)
                return _dispatch(cfg, a)
        return _dispatch(cfg, a)
    except LockTimeout as e:
        _out(f"잠금 시간 초과: {e}")
        return EXIT_LOCK_TIMEOUT
    except mssql_engine.EngineError as e:
        _out(f"오류: {e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
