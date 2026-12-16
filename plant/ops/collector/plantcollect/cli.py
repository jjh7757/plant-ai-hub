"""`uv run plantcollect run | once | status | ifkey input <계정ID>`.

    run                   주기대로 계속 돈다(서비스·서버 5분·디스크 1시간·SQL Server 1시간·메일 중계·방화벽·메일 인증·원격 접속·DLP 15분, 매일 07:00 요약)
    once [--only …]       때와 상관없이 점검을 한 번 돌려 상태 변화를 보낸다. `--summary`는 요약도, `--dry-run`은 보내지도 저장하지도 않고 보여 준다
    records [--dry-run]   기록(IF-AI-25: 통신·로그인·로그·변경·프로세스·반출)만 모아 보낸다. `--dry-run`은 건수와 앞 몇 줄만 보여 준다
    status                지난 상태, 보낼 것(대기)과 거절된 것을 본다
    ifkey input <계정ID>  허브가 `hub ifkey issue ops-to-hub`로 발급한 인증키를 환경 변수 PLANT_IF_KEY로 받아 암호화해 둔다
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from . import records
from .config import Config, ConfigError
from .model import LEVELS, now_kst
from .runner import INTERVALS, run_cycle, run_forever
from .sender import KeyMissing, send_records, store_key
from .state import State


def _out(s: str = "") -> None:
    print(s, flush=True)


def _show_records(batch: records.Batch, head: int, kind: str = "") -> None:
    """모은 기록의 종류별 건수와 앞 몇 줄(보내는 그대로의 JSON)."""
    counts = batch.counts()
    _out("기록: " + (" · ".join(f"{k} {n}" for k, n in counts.items()) or "없음") + f" (모두 {len(batch.records)}건)")
    for n in batch.notes:
        _out("  기록 알림: " + n)
    for k in counts:
        if kind and k != kind:
            continue
        for r in [x for x in batch.records if x["kind"] == k][:head]:
            _out("  " + json.dumps(r, ensure_ascii=False)[:300])


def _once(cfg: Config, a) -> int:
    only = {x.strip() for x in a.only.split(",") if x.strip()} or None
    bad = (only or set()) - set(INTERVALS) - {"records"}
    if bad:
        _out(f"알 수 없는 점검: {', '.join(sorted(bad))} (가능: {', '.join([*INTERVALS, 'records'])})")
        return 1
    state = State.load(cfg.state_path)
    rep = run_cycle(cfg, state, only=only, force=True, summary_now=a.summary, send=not a.dry_run)
    _out("점검: " + (", ".join(rep.ran) or "없음"))
    for n in rep.notes:
        _out("알림: " + n)
    for ev in rep.new_events + rep.summary_events:
        _out(f"사건: [{ev['severity']}] {ev['source']} · {ev['title']}")
        if a.dry_run:
            _out("  " + json.dumps(ev, ensure_ascii=False))
    if rep.rec is not None:
        _show_records(rep.rec, 3 if a.dry_run else 0)
    if a.dry_run:
        _out("(--dry-run: 보내지도 상태를 저장하지도 않았습니다)")
        return 0
    if rep.rec_send:
        r = rep.rec_send
        _out(f"기록 보냄 {r.sent}건, 건너뜀(이미 받음) {r.skipped}건" + (f", 거절 {r.rejected}건({r.error})" if r.rejected else "")
             + (f", 다시 보낼 것 남음({r.error})" if r.retry_later else ""))
    if rep.send:
        s = rep.send
        _out(f"보냄 {s.sent}건, 건너뜀(이미 받음) {s.skipped}건, 거절 {s.dead}건" + (f", 다시 보낼 것 남음({s.error})" if s.retry_later else ""))
        if s.dead:
            _out(f"거절 사유: {s.error}")
    if rep.status_error:
        _out(f"지금 상태 보고 안 됨(IF-AI-24): {rep.status_error}")
    state.save()
    return 1 if (rep.send and (rep.send.dead or rep.send.retry_later)) or rep.notes else 0


def _records(cfg: Config, a) -> int:
    if not records.enabled(cfg):
        _out("기록을 보낼 설정이 없습니다(PLANTCOLLECT_FW_CONTAINER·REMOTE_CONTAINER·DLP_CONTAINER·REC_CONTAINERS·REC_FILES·REC_CONFIGS·FOLDERS·MSSQL_HOST와 MSSQL_PASSWORD 중 하나).")
        return 0
    state = State.load(cfg.state_path)
    batch = records.collect(cfg, state.data["rec"], now_kst())
    _show_records(batch, a.head, a.kind)
    if a.dry_run:
        _out("(--dry-run: 보내지도 상태를 저장하지도 않았습니다)")
        return 0
    try:
        r = send_records(cfg, batch.records)
    except KeyMissing as e:
        _out(str(e))
        return 1
    _out(f"보냄 {r.sent}건, 건너뜀(이미 받음) {r.skipped}건" + (f", 거절 {r.rejected}건({r.error})" if r.rejected else "")
         + (f", 다시 보내야 함({r.error})" if r.retry_later else ""))
    if r.advance:
        state.data["rec"].update(batch.commit)
        state.save()
    return 1 if r.retry_later or r.rejected else 0


def _status(cfg: Config) -> int:
    state = State.load(cfg.state_path)
    _out(f"상태 파일: {cfg.state_path}" + ("" if cfg.state_path.exists() else " (아직 없음)"))
    _out("마지막 점검: " + (", ".join(f"{k} {v}" for k, v in sorted(state.last_run.items())) or "없음"))
    counts = {lv: [k for k, v in state.levels.items() if v["level"] == lv] for lv in LEVELS}
    _out("단계: " + " · ".join(f"{lv} {len(ks)}" for lv, ks in counts.items()))
    for lv in ("상", "중", "하"):
        for k in counts[lv]:
            _out(f"  [{lv}] {k} (since {state.levels[k].get('since')})")
    _out(f"허브로 보낼 것(대기) {len(state.pending)}건, 거절된 것 {len(state.dead)}건, 마지막 요약 {state.data.get('last_summary') or '없음'}")
    for d in state.dead[-5:]:
        _out(f"  거절: {d['event']['source']} {d['event']['title']} — {d['reason']}")
    hint = ""
    if cfg.key_path.exists():
        hint = json.loads(cfg.key_path.read_text(encoding="utf-8")).get("key_hint", "")
    _out(f"연동 키 {cfg.account}: " + (f"있음(끝 4자리 {hint})" if hint else "없음"))
    return 0


def _ifkey(cfg: Config, a) -> int:
    if a.account_id != cfg.account:
        _out(f"이 수집기의 연동 계정은 {cfg.account}입니다.")
        return 1
    raw = (os.environ.get("PLANT_IF_KEY") or "").strip()
    if not raw:
        _out("환경 변수 PLANT_IF_KEY에 인증키를 담아 실행하십시오(명령 인자로는 받지 않습니다).")
        return 1
    try:
        print(store_key(cfg, raw, a.base_url), file=sys.stderr)
    except KeyMissing as e:
        _out(str(e))
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="plantcollect", description="운영 수집기(AI 02 4.4절)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="주기대로 계속 돈다")
    o = sub.add_parser("once", help="점검을 한 번 돌린다")
    o.add_argument("--only", default="", help=f"쉼표로 구분: {','.join(INTERVALS)},records")
    o.add_argument("--summary", action="store_true", help="매일 요약도 지금 보낸다")
    o.add_argument("--dry-run", action="store_true", help="보내지도 상태를 저장하지도 않고 사건을 보여 준다")
    r = sub.add_parser("records", help="기록(통신·로그인·로그·변경·프로세스·반출·용량)만 모아 보낸다")
    r.add_argument("--dry-run", action="store_true", help="보내지도 상태를 저장하지도 않고 건수와 앞 몇 줄을 보여 준다")
    r.add_argument("--head", type=int, default=5, help="종류마다 보여 줄 줄 수(기본 5)")
    r.add_argument("--kind", default="", help="이 종류만 보여 준다(통신·로그인·로그·변경·프로세스·반출·용량)")
    sub.add_parser("status", help="지난 상태와 대기를 본다")
    k = sub.add_parser("ifkey", help="연동 인증키를 넣는다")
    ks = k.add_subparsers(dest="ifkey_cmd", required=True)
    ki = ks.add_parser("input", help="환경 변수 PLANT_IF_KEY의 키를 암호화해 둔다")
    ki.add_argument("account_id")
    ki.add_argument("--base-url", default=None, help="허브 주소(기본: PLANTCOLLECT_HUB_URL)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # 요청마다 한 줄씩 나오는 것을 줄인다
    try:
        cfg = Config.from_env()
    except ConfigError as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        return 2
    if a.cmd == "run":
        try:
            run_forever(cfg)
        except KeyboardInterrupt:
            return 0
        return 0
    if a.cmd == "once":
        return _once(cfg, a)
    if a.cmd == "records":
        return _records(cfg, a)
    if a.cmd == "status":
        return _status(cfg)
    return _ifkey(cfg, a)


if __name__ == "__main__":
    raise SystemExit(main())
