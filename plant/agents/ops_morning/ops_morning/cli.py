"""`ops-morning serve | run [--since ISO] [--no-model] [--dry-run] | setup`.

- serve: 포트 9510. 허브 예약 작업 `OPS.MORNING`(07:30)이 `/run`을 부른다.
- run: 지금 한 번 돌려 브리핑을 허브에 올린다(수동 실행). `--since`는 이 시각부터(허브 시각 기준, 48시간 이하).
  `--dry-run`은 허브에 올리지 않고 브리핑 본문만 화면에 낸다.
- setup: 허브 CLI(`hub agent setup`)를 불러 등록·설치하고 비밀을 이 폴더 `.env`에 쓴다. 허브 코드를 import 하지 않고 명령으로만 부른다.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from plant_common import clock

from .config import AGENT_DIR, load_rules, load_settings


def _print(sections: list[dict]) -> None:
    for i, s in enumerate(sections):
        print(s.get("title") if i == 0 else f"■ {s.get('title')}")
        for ln in s.get("lines") or []:
            print("  " + str(ln))
        t = s.get("table")
        if t:
            print("  " + " | ".join(map(str, t["columns"])))
            for row in t["rows"]:
                print("  " + " | ".join(map(str, row)))


def _run(a) -> int:
    from .hubclient import HubClient, HubError
    from .run import collect, run
    from . import compose
    from . import rules as rules_mod

    st = load_settings()
    if st.secret_missing():
        print("OPS_MORNING_AGENT_SECRET이 없습니다. `ops-morning setup`을 먼저 실행하십시오.", file=sys.stderr)
        return 1
    rules = load_rules(st.rules_path)
    client = HubClient(st.hub_url, st.agent_cd, st.secret, timeout=st.hub_timeout)
    run_id = a.run_id or f"m{clock.now():%Y%m%d-%H%M%S}"
    since = datetime.fromisoformat(a.since) if a.since else None
    try:
        if a.dry_run:
            data, now, since, errors = collect(client, rules, run_id, since)
            findings = rules_mod.evaluate(data, rules, now)
            model = compose.model_section(None, findings, run_id, rules["model"]["max_findings"])
            _print(compose.build(now, since, findings, data, errors, model, rules)[0])
            return 0
        out = run(client, rules, run_id, since, use_model=not a.no_model)
    except HubError as e:
        print(f"허브 호출 실패: {e}", file=sys.stderr)
        return 1
    print(f"브리핑 {out.briefing_seq}번 저장: 상 {out.counts['상']} · 중 {out.counts['중']} · 하 {out.counts['하']}, "
          f"모델 {'사용' if out.model_used else '쓰지 않음'}, 메일 {out.send_result}")
    for e in out.errors:
        print("  ! " + e)
    return 0


def _setup(a) -> int:
    hub_dir = Path(a.hub_dir).resolve()
    cmd = ["uv", "run", "--directory", str(hub_dir)]
    if a.hub_env:
        cmd += ["--env-file", a.hub_env]
    cmd += ["hub", "agent", "setup", str(AGENT_DIR / "manifest.json"), "--env-file", str(AGENT_DIR / ".env"),
            "--hub-url", a.hub_url]
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="ops-morning")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="서버(9510)")
    rp = sub.add_parser("run", help="지금 한 번 돌려 브리핑을 올린다")
    rp.add_argument("--since", default=None, help="이 시각부터(ISO, 허브 시각 기준)")
    rp.add_argument("--run-id", dest="run_id", default=None)
    rp.add_argument("--no-model", action="store_true", dest="no_model", help="모델을 부르지 않고 규칙 요약만")
    rp.add_argument("--dry-run", action="store_true", dest="dry_run", help="올리지 않고 본문만 보인다")
    sp = sub.add_parser("setup", help="허브에 등록·설치하고 비밀을 .env에 쓴다")
    sp.add_argument("--hub-dir", dest="hub_dir", default=str(AGENT_DIR.parent.parent / "hub" / "backend"))
    sp.add_argument("--hub-env", dest="hub_env", default="demo.env", help="허브 환경 파일(허브 폴더 기준)")
    sp.add_argument("--hub-url", dest="hub_url", default="http://127.0.0.1:8500")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        import uvicorn

        from .server import create_app

        st = load_settings()
        uvicorn.run(create_app(st), host="127.0.0.1", port=st.port)
        return 0
    if a.cmd == "run":
        return _run(a)
    return _setup(a)


if __name__ == "__main__":
    raise SystemExit(main())
