"""`uv run hub reset | serve | worker | executor | ifkey issue|input <계정ID> | audit verify | sync-employees | unlock <사용자ID> | model …`.

- reset: 스키마를 지우고 다시 만든 뒤 seed를 넣는다. DB는 `HUB_OWNER_DATABASE_URL`(SQL Server의 `hub_owner`, db_owner)이 있으면 그것,
  없으면 `HUB_DATABASE_URL`. SQL Server면 만든 뒤 런타임 로그인 `hub_app`에 `au_event`·`au_anchor`의 UPDATE·DELETE를 DENY 하고
  실행 로그인 `hub_exec`의 자리(실행 계정 보기 `v_exec_account`, 감사 기록 추가)를 만든다(01 6.2절·5.3절). `HUB_ENV=prod`는
  `--yes-i-know`가 없으면 멈춘다.
- serve: http://127.0.0.1:8500. 시작 때 `hub.toml`의 해시와 값을 감사 기록 `설정변경`(행위자 허브)에 남긴다(01 4.3절).
  서버 프로세스는 `HUB_EXEC_ENC_KEY`를 갖지 않는다: 환경에 있으면 지우고 경고한다(01 5.3절).
- worker: 예약 작업 실행기(`RT.PREREAD`·`SY.EMP.SYNC`·`AU.ANCHOR`·`AU.VERIFY`·`AU.BODY.PURGE`·`AP.EXPIRE`·`AP.NOTIFY`·`OP.ALERT.NOTIFY`·`OP.ALERT.INVESTIGATE`·`OP.CHECK.PURGE`·`OP.RECORD.PURGE`·`OP.WATCH`·`OP.ACCOUNTS`·`OP.RECON`·`SG.GRAPH.PURGE`).
- executor [--interval 2] [--once]: 승인 실행기(01 5.3절). `HUB_EXEC_ENC_KEY`가 있어야 뜬다. `승인` 건을 집어 실행 계정
  `hubx-to-{sys}`로 IF-AI-11·12를 한 번 부른다(재시도 없음). 조사 화면의 조치(02 9.8절)도 `hubx-to-ops`로 IF-AI-32를 한 번 부른다.
- ifkey: 다른 시스템과 같은 설치 길이다. `issue <받음 계정>`은 표준 출력에 키 원문 한 줄만, `input <보냄 계정>`은 환경 변수
  `PLANT_IF_KEY`로만 키를 받는다. 실행 계정(`hubx-to-*`)은 `HUB_EXEC_ENC_KEY`가 있어야 넣을 수 있다.
- audit verify [--from YYYY-MM-DD]: 해시 사슬·앵커·백업 구역 사본 대조. 실패면 종료 코드 1.
- sync-employees [--full]: 사원 동기화를 지금 한 번(IF-AI-03).
- unlock: 잠긴 허브 사용자를 푼다(서버에 들어갈 수 있는 사람만).
- op settle-alerts --reason R: 통지 줄 없는 상 경보에 `시드처리` 줄을 넣어 `OP.ALERT.NOTIFY`가 보내지 않게 한다(시연 시드의 끝 단계, 감사 `경보통지생략`).
- job run <작업> [--since]: 예약 작업 하나를 지금 수동 실행(`OPS.MORNING`은 에이전트에 `/run`을 통지한다).
- agent setup <매니페스트> --env-file <에이전트 .env>: 시연용 등록·설치. 비밀은 화면에 내지 않고 .env에만 쓴다(`agent_setup.py`).
- model upstream|intake|eval|verify: 사내 모델 반입 심사(AI 04 6.4절, `lg/intake.py`).
  - upstream --repo R --revision V [--out F]: (반입 단말) 저장소 API로 파일 목록·LFS 해시·라이선스 원문을 적는다. DB를 쓰지 않는다.
  - intake --manifest F --dir D [--artifact F] [--converter "…"] [--model-cd C] [--requested-by 사번]: 원본 해시를 모두 대조하고
    반입 기록을 `심사중`으로. 하나라도 다르면 기록을 만들지 않고 종료 코드 1.
  - eval MODEL_CD: 떠 있는 추론 서버(`[lg.local]`)로 반입 시험 묶음(4.2절). 실패면 종료 코드 1.
  - verify MODEL_CD --file F: 승인 해시와 비교. 다르면 `중지`·감사 `해시불일치`, 종료 코드 1.
- rt model-intake --model-cd C --seg F --band F --eval F [--note …] [--requested-by 사번]: RT 판독 모델 반입(AI 09 3.1절, `rt/intake.py`).
  파일 해시를 재고 `lg_model`에 `심사중`으로 넣는다. 승인은 사내 모델과 같은 화면 절차(재인증)다.
- graph show | apply <해시 앞 12자>: 시스템 그래프(AI 10 5.3절, `sg/graph.py`). IF-AI-29로 받은 판은 `대기`이고 사람이 적용해야 조회 도구가 쓴다.
  `show`는 대기 판마다 지금 적용된 판과의 차이를 보여 주고, `apply`는 차이를 먼저 찍은 뒤 적용한다(앞 판은 `지난`, 감사 `그래프적용`).
  `지난` 판을 다시 적용해 되돌릴 수도 있다.
- kb show | load --dir D --by 사번 | apply <해시 앞 8자 이상> --by 사번: 지식 검색 자료(AI 16 6절, `kb/release.py`). `load`는 pack_hash를 다시 계산하고
  카드마다 주입 의심 검사를 해 하나라도 걸리면 판 전체를 싣지 않는다(종료 코드 1). 실은 판은 `대기`이고, 실은 사람이 아닌 IT-OPS가 `apply`해야 쓴다.
- demo push-alerts [--file F] [--hub-url U]: 견본 운영 경보(`plant/hub/demo/alerts.json`, AI 02 4.2·7.2절)를 IF-AI-22로 서명해
  떠 있는 허브에 보낸다. 키는 `hub ifkey issue ops-to-hub`의 것을 환경 변수 `PLANT_IF_KEY`로만 받는다(수집기와 같은 키).
- demo load-investigations [--dir D]: 실습망에서 실제로 조사한 기록의 상세 화면 자료(`plant/hub/demo/investigations/*.json`)를
  DB에 직접 옮겨 싣는다(AI 02 9.7절, `modules/op/archive.py`). 이미 있으면 건너뛰고, 틀린 파일이 있으면 종료 코드 1.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from plant_common.db import Database

from .modules.ap.models import EXEC_COLUMNS
from .modules.op.models import ACTION_EXEC_COLUMNS

log = logging.getLogger("hub.cli")

MSSQL_PERMISSIONS = [
    # 런타임 로그인: 감사 표를 고치거나 지울 수 없다. TRUNCATE는 ALTER가 있어야 해서 원래 못 한다(01 6.2절)
    "IF USER_ID(N'hub_app') IS NOT NULL DENY UPDATE, DELETE ON dbo.au_event TO hub_app",
    "IF USER_ID(N'hub_app') IS NOT NULL DENY UPDATE, DELETE ON dbo.au_anchor TO hub_app",
    # 승인된 작업(AI 17 2절)은 취소해도 지우지 않는다. 승인·취소 칸을 채우는 UPDATE는 런타임이 하므로 DELETE만 막는다
    "IF USER_ID(N'hub_app') IS NOT NULL DENY DELETE ON dbo.op_work TO hub_app",
    # 실행 로그인 hub_exec(승인 실행기, 01 5.3절). 아래에 적은 것만 할 수 있다(db_datareader·db_datawriter 없음):
    # - 실행 계정 행만 보이는 보기 읽기(if_account 자체는 못 읽는다)
    "IF OBJECT_ID(N'dbo.v_exec_account', N'V') IS NOT NULL DROP VIEW dbo.v_exec_account",
    "CREATE VIEW dbo.v_exec_account AS SELECT acct_seq, account_id, peer_system, base_url, allowed_if, key_enc, key_wrap, "
    "use_yn, valid_from, valid_to FROM dbo.if_account WHERE key_wrap = N'실행'",
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT ON dbo.v_exec_account TO hub_exec",
    # - 감사 기록 추가(해시 사슬을 잇느라 마지막 줄을 읽는다). 고치기·지우기는 DENY
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT, INSERT ON dbo.au_event TO hub_exec",
    "IF USER_ID(N'hub_exec') IS NOT NULL DENY UPDATE, DELETE ON dbo.au_event TO hub_exec",
    # - 승인 건 읽기와 상태·실행 칸만 고치기(ap/models.py EXEC_COLUMNS). 승인자·근거 칸은 못 고친다
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT ON dbo.ap_request TO hub_exec",
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT UPDATE (" + ", ".join(EXEC_COLUMNS) + ") ON dbo.ap_request TO hub_exec",
    "IF USER_ID(N'hub_exec') IS NOT NULL DENY INSERT, DELETE ON dbo.ap_request TO hub_exec",
    # - 조사 화면의 조치(op_action, 02 9.8절): 읽기와 상태·결과 칸만. 대상은 못 고친다
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT ON dbo.op_action TO hub_exec",
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT UPDATE (" + ", ".join(ACTION_EXEC_COLUMNS) + ") ON dbo.op_action TO hub_exec",
    "IF USER_ID(N'hub_exec') IS NOT NULL DENY INSERT, DELETE ON dbo.op_action TO hub_exec",
    # - 보낸 기록(if_log) 추가와 코드 읽기(상태 코드·연동 방향)
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT, INSERT ON dbo.if_log TO hub_exec",  # INSERT의 OUTPUT(새 번호)에 SELECT가 필요하다
    "IF USER_ID(N'hub_exec') IS NOT NULL GRANT SELECT ON dbo.sy_minor_code TO hub_exec",
]


def apply_db_permissions(db: Database) -> int:
    if db.engine.dialect.name != "mssql":
        return 0
    with db.engine.begin() as conn:
        for sql in MSSQL_PERMISSIONS:
            conn.exec_driver_sql(sql)
    return len(MSSQL_PERMISSIONS)


def _reset(confirmed: bool = False, demo: bool = True) -> int:
    from .config import load_settings, resolve_admin_password
    from .db import Base
    from .main import discover
    from .seed import run_all
    from .system import build_system

    settings = load_settings()
    if settings.is_prod:
        if not confirmed:
            raise SystemExit("HUB_ENV=prod에서 reset은 모든 데이터(감사 기록 포함)를 지웁니다. `hub reset --yes-i-know`로 다시 실행하십시오.")
        resolve_admin_password("prod")
    db = Database(settings.owner_database_url or settings.database_url)
    build_system(settings, db)
    discover()
    if db.is_sqlite:
        with db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            Base.metadata.drop_all(conn)
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
    else:
        with db.engine.begin() as conn:
            conn.exec_driver_sql("IF OBJECT_ID(N'dbo.v_exec_account', N'V') IS NOT NULL DROP VIEW dbo.v_exec_account")
        Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    n_perm = apply_db_permissions(db)
    with db.session() as s:
        done = run_all(s, demo=demo)
    where = (settings.owner_database_url or settings.database_url).split("@")[-1]
    print(f"스키마 {len(Base.metadata.tables)}개 테이블을 다시 만들고 seed {len(done)}개 파일을 넣었습니다. ({where})")
    if n_perm:
        print(f"SQL Server 권한 {n_perm}건을 걸었습니다(hub_app 감사 표 UPDATE·DELETE DENY, hub_exec 실행기 권한).")
    return 0


def _boot():
    from .config import load_settings
    from .main import discover
    from .system import build_system

    cfg = build_system(load_settings())
    discover()
    return cfg


def record_startup(settings) -> None:
    from .modules.au import services as au

    lg = settings.toml.get("lg", {})
    detail = {"toml_sha256": settings.toml_hash, "lg": {k: lg.get(k) for k in sorted(lg)}}
    rt = settings.toml.get("rt")
    if rt:  # RT 선판독 설정(AI 09 4.2절). 키 값은 파일에 없고 환경 변수 이름만 있다
        detail["rt"] = {k: rt.get(k) for k in sorted(rt)}
    sg = settings.toml.get("sg")
    if sg:  # 시스템 그래프 설정(AI 10 5.3절)
        detail["sg"] = {k: sg.get(k) for k in sorted(sg)}
    kb = settings.toml.get("kb")
    if kb:  # 지식 검색 설정(AI 16 6절)
        detail["kb"] = {k: kb.get(k) for k in sorted(kb)}
    op_watch = (settings.toml.get("op") or {}).get("watch")
    if op_watch:  # 허브 감시 설정(AI 22)
        detail["op_watch"] = {k: op_watch.get(k) for k in sorted(op_watch)}
    op_notify = (settings.toml.get("op") or {}).get("notify")
    if op_notify:  # 긴급경보 다시 알림 설정(AI 23)
        detail["op_notify"] = {k: op_notify.get(k) for k in sorted(op_notify)}
    au.record("설정변경", actor_kind=au.HUB, actor_id="hub serve", target="hub.toml", result="시작", detail=detail)


def _serve(host: str, port: int) -> int:
    import uvicorn

    from .config import EXEC_KEY_ENV, load_settings
    from .main import create_app

    if os.environ.pop(EXEC_KEY_ENV, None):
        log.warning("%s가 서버 환경에 있어 지웠습니다. 이 키는 승인 실행기 환경에만 두십시오(01 5.3절).", EXEC_KEY_ENV)
    settings = load_settings()
    os.environ.pop(EXEC_KEY_ENV, None)  # .env에서 읽혔어도 지운다
    app = create_app(settings)
    record_startup(settings)
    uvicorn.run(app, host=host, port=port)
    return 0


def align_hourly(now: datetime | None = None) -> None:
    """`AU.ANCHOR`(간격 60분)의 다음 실행을 다음 정각으로 맞춘다. 공용 실행기는 실행이 끝난 시각에서 간격을 더하므로 조금씩 밀린다."""
    from sqlalchemy import select

    from plant_common import clock
    from plant_common.system import cfg

    from .modules.sy.models import SyJob

    t = now or clock.now()
    with cfg().database.session() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "AU.ANCHOR")).first()
        if j is None or j.next_run_at is None:
            return
        if j.next_run_at.minute or j.next_run_at.second:
            j.next_run_at = t.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def _worker(interval: int, once: bool) -> int:
    from .config import EXEC_KEY_ENV

    os.environ.pop(EXEC_KEY_ENV, None)
    from plant_common.jobs import run_due

    _boot()
    log.info("예약 작업 실행기를 시작합니다(%s초 간격).", interval)
    while True:
        try:
            runs = run_due()
            if runs:
                log.info("실행: %s", runs)
            align_hourly()
        except Exception:  # 실행기는 멈추지 않는다
            log.exception("예약 작업 실행 중 오류")
        if once:
            return 0
        time.sleep(interval)


def _executor(interval: int, once: bool) -> int:
    """승인 실행기(01 5.3절). `HUB_EXEC_ENC_KEY`를 받는 유일한 상주 프로세스다. 받는 포트가 없다."""
    from .config import exec_enc_key
    from .modules.ap.executor import serve_forever

    key = exec_enc_key()  # 없거나 HUB_ENC_KEY와 같으면 SystemExit
    _boot()
    return serve_forever(key, interval=interval, once=once)


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def _ifkey(a) -> int:
    from plant_common import context as ctxmod
    from plant_common.errors import AppError

    from .modules.ifm import keys

    raw_in = ""
    if a.ifkey_cmd == "input":
        raw_in = (os.environ.get("PLANT_IF_KEY") or "").strip()
        if not raw_in:
            return _fail("환경 변수 PLANT_IF_KEY에 인증키를 담아 실행하십시오(명령 인자로는 받지 않습니다).")
    cfg = _boot()
    raw, msg = "", ""
    try:
        with cfg.database.session() as s, ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/CLI"):
            if a.ifkey_cmd == "issue":
                raw, msg = keys.ifkey_issue(s, a.account_id)
            else:
                acct = keys.find(s, a.account_id)
                exec_key = None
                if acct.key_wrap == keys.WRAP_EXEC:
                    from .config import exec_enc_key

                    exec_key = exec_enc_key()
                msg = keys.ifkey_input(s, a.account_id, raw_in, a.base_url, exec_key=exec_key)
    except (LookupError, AppError) as e:
        return _fail(str(e))
    if raw:
        print(raw)  # 키 원문은 이 한 줄뿐이다(저장이 끝난 뒤에만 낸다)
    print(msg, file=sys.stderr)
    return 0


DEMO_ALERTS = Path(__file__).resolve().parents[2] / "demo" / "alerts.json"


DEMO_INVESTIGATIONS = Path(__file__).resolve().parents[2] / "demo" / "investigations"


def _captured_at(f: Path) -> tuple[str, str]:
    """조사한 때. 목록은 나중에 실은 것이 위라 최근 기록이 위에 온다. 못 읽는 파일은 앞에 두고 까닭은 싣는 쪽이 찍는다."""
    try:
        return str(json.loads(f.read_text(encoding="utf-8"))["meta"]["captured_at"]), f.name
    except (OSError, ValueError, KeyError, TypeError):
        return "", f.name


def _demo_load_investigations(dir_: str | None) -> int:
    """`plant/hub/demo/investigations/*.json`을 조사한 때 순으로 읽어 조사 기록으로 옮겨 싣는다(AI 02 9.7절).
    HTTP가 아니라 DB에 직접 넣는다. 틀린 파일은 이유를 찍고 건너뛰며 끝에 종료 코드 1."""
    from .modules.op import archive

    cfg = _boot()
    folder = Path(dir_) if dir_ else DEMO_INVESTIGATIONS
    files = sorted(folder.glob("*.json"), key=_captured_at) if folder.is_dir() else []
    if not files:
        print(f"실을 기록이 없습니다. ({folder})")
        return 0
    loaded = skipped = bad = 0
    for f in files:
        try:
            p = archive.parse(f.read_bytes())
        except archive.BadFile as e:
            print(f"거절 {f.name}: {e}")
            skipped += 1
            bad += 1
            continue
        with cfg.database.session() as s:
            seq, new = archive.load_one(s, p)
            title = p["view"].get("title")
        print(f"{'실음' if new else '이미 있음'} inv_seq={seq} case={p['meta']['case']} title={title}")
        if new:
            loaded += 1
        else:
            skipped += 1
    print(f"합계 실음 {loaded}건 · 건너뜀 {skipped}건")
    return 1 if bad else 0


def _demo_push_alerts(file: str | None, hub_url: str) -> int:
    """견본 운영 경보(AI 02 4.2·7.2절)를 IF-AI-22로 서명해 떠 있는 허브에 보낸다(계정 `ops-to-hub`).

    키는 `hub ifkey issue ops-to-hub`가 낸 것을 환경 변수 `PLANT_IF_KEY`로만 받는다(수집기와 같은 키를 쓴다. 여기서 새로 발급하면
    수집기의 키가 무효가 된다). `occurred_at`이 없으면 지금(시연 날짜)으로 채운다."""
    import json
    import urllib.error
    import urllib.request

    from plant_common import clock
    from plant_common.integration.signing import derive_sign_key, sign_headers

    raw = (os.environ.get("PLANT_IF_KEY") or "").strip()
    if not raw:
        return _fail("환경 변수 PLANT_IF_KEY에 ops-to-hub 인증키를 담아 실행하십시오(hub ifkey issue ops-to-hub).")
    _boot()  # 시연 날짜(HUB_DEMO_TODAY)를 시계에 건다
    path = Path(file) if file else DEMO_ALERTS
    data = json.loads(path.read_text(encoding="utf-8"))
    alerts = data["alerts"] if isinstance(data, dict) else data
    sign_key = derive_sign_key(raw)
    url = "/if/v1/hub/ops/alerts"
    bad = 0
    for a in alerts:
        a = {k: v for k, v in a.items() if not k.startswith("_")}
        a.setdefault("occurred_at", clock.now().isoformat())
        body = json.dumps(a, ensure_ascii=False).encode("utf-8")
        h = sign_headers("ops-to-hub", sign_key, body, method="POST", url=url)
        req = urllib.request.Request(hub_url.rstrip("/") + url, data=body, method="POST",
                                     headers={**h, "Content-Type": "application/json; charset=utf-8"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                st, out = r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            st, out = e.code, {"raw": e.read().decode("utf-8", "replace")[:300]}
        except OSError as e:
            st, out = 0, {"raw": str(e)}
        bad += st != 200
        what = "건너뜀(이미 받음)" if out.get("skipped") else ("받음" if st == 200 else f"거절 {st} {out}")
        print(f"[{a.get('source')}] {a.get('source_event_id')} {a.get('severity')}{' 견본' if a.get('sample') else ''}: {what}")
    return 1 if bad else 0


def _audit_verify(from_date: str | None) -> int:
    from .modules.au import services as au

    cfg = _boot()
    start = datetime.fromisoformat(from_date) if from_date else None
    with cfg.database.session() as s:
        r = au.verify_and_record(s, from_at=start, actor_kind=au.HUB, actor_id="CLI audit verify")
    print(f"무결성 검사: {'통과' if r.ok else '실패'} — 사건 {r.checked}건(마지막 순번 {r.last_seq}), "
          f"앵커 {r.anchors_checked}건, 백업 구역 사본 {r.external_checked}건")
    for p in r.problems:
        print(f"  ✗ 순번 {p['seq']}: {p['reason']}")
    for w in r.warnings:
        print(f"  ! {w}")
    return 0 if r.ok else 1


def _sync(full: bool) -> int:
    from .modules.sy.emp_sync import SyncFailed, sync_employees

    cfg = _boot()
    try:
        with cfg.database.session() as s:
            r = sync_employees(s, full=full)
    except SyncFailed as e:
        return _fail(f"사원 동기화 실패: {e}")
    print(r.text())
    for w in r.warnings:
        print(f"  ! {w}")
    return 0


def _agent_setup(a) -> int:
    from pathlib import Path

    from .agent_setup import setup_agent

    cfg = _boot()
    r = setup_agent(cfg.database, Path(a.manifest), Path(a.env_file), prefix=a.prefix, hub_url=a.hub_url)
    print(f"에이전트 {r['agent_cd']} {r['version']} 등록·설치(도구 {', '.join(r['tools'])}). 비밀은 {a.env_file}에만 썼습니다.")
    return 0


def _model(a) -> int:
    import getpass
    import json
    from pathlib import Path

    from plant_common.errors import AppError

    from .modules.lg import intake

    if a.model_cmd == "upstream":
        try:
            m = intake.upstream(a.repo, a.revision, developer=a.developer, country=a.country, architecture=a.architecture,
                                license_name=a.license_name)
        except intake.IntakeError as e:
            return _fail(f"upstream 실패: {e.message}")
        text = json.dumps(m, ensure_ascii=False, indent=2)
        if a.out:
            Path(a.out).write_text(text + "\n", encoding="utf-8")
            print(f"{a.repo}@{a.revision[:12]}: 파일 {len(m['files'])}개, 라이선스 {m['license']['file'] or '없음'} → {a.out}",
                  file=sys.stderr)
        else:
            print(text)
        return 0
    cfg = _boot()
    try:
        if a.model_cmd == "intake":
            manifest = json.loads(Path(a.manifest).read_text(encoding="utf-8-sig"))
            who = a.requested_by or getpass.getuser()
            r = intake.intake(cfg.database, manifest, Path(a.dir), artifact=Path(a.artifact) if a.artifact else None,
                              converter=a.converter, model_cd=a.model_cd, requested_by=who, license_note=a.license_note)
            print(f"반입 기록 {r.model_cd}: 심사중. 원본 {len(r.files)}개 대조 통과, 산출물 {r.artifact_name} "
                  f"sha256 {r.artifact_sha256} ({r.artifact_bytes:,} bytes). 신청자 {who}")
            for w in r.warnings:
                print(f"  ! {w}")
            return 0
        if a.model_cmd == "eval":
            ev = intake.run_eval(cfg.database, a.model_cd)
            print(f"반입 시험 {a.model_cd}: {ev['result']}")
            for t in ev["tests"]:
                print(f"  - {t['name']}: {t['result']} {json.dumps(t.get('detail'), ensure_ascii=False)[:200]}")
            return 1 if ev["result"] == intake.EVAL_FAIL else 0
        r = intake.verify(cfg.database, a.model_cd, Path(a.file))
        if r.ok:
            print(f"재검사 통과: {a.model_cd} sha256 {r.actual} (상태 {r.status_after})")
            return 0
        print(f"해시 불일치: {a.model_cd} 상태 {r.status_before} → {r.status_after}", file=sys.stderr)
        for p in r.problems[:20]:
            print(f"  ✗ {p}", file=sys.stderr)
        return 1
    except intake.IntakeError as e:
        print(e.message, file=sys.stderr)
        for p in e.problems:
            print(f"  ✗ {p}", file=sys.stderr)
        return 1
    except (AppError, OSError, ValueError) as e:
        return _fail(getattr(e, "message", None) or str(e))


def _rt(a) -> int:
    """`hub rt model-intake`: RT 판독 모델 파일의 해시를 재고 반입 기록을 `심사중`으로 만든다(AI 09 3.1절)."""
    import getpass
    from pathlib import Path

    from plant_common.errors import AppError

    from .modules.lg.intake import IntakeError
    from .modules.rt import intake as rt_intake

    cfg = _boot()
    who = a.requested_by or getpass.getuser()
    try:
        r = rt_intake.intake(cfg.database, model_cd=a.model_cd, seg=Path(a.seg), band=Path(a.band), eval_file=Path(a.eval),
                             note=a.note, requested_by=who)
    except IntakeError as e:
        print(e.message, file=sys.stderr)
        for p in e.problems:
            print(f"  ✗ {p}", file=sys.stderr)
        return 1
    except (AppError, OSError, ValueError) as e:
        return _fail(getattr(e, "message", None) or str(e))
    print(f"반입 기록 {r.model_cd}: 심사중. 파일 {len(r.files)}개({', '.join(f['role'] + ' ' + f['name'] for f in r.files)}), "
          f"파일 목록 해시 {r.artifact_sha256} ({r.artifact_bytes:,} bytes). 신청자 {who}")
    for w in r.warnings:
        print(f"  ! {w}")
    return 0


def _graph(a) -> int:
    """`hub graph show|apply`: 받은 시스템 그래프 판의 차이를 보고 적용한다(AI 10 5.3절)."""
    import getpass

    from plant_common.errors import AppError

    from .modules.sg import graph as sg

    cfg = _boot()
    try:
        with cfg.database.session() as s:
            cur = sg.active(s)
            curg = sg.open_graph(cur) if cur else None
            if a.graph_cmd == "show":
                print("적용된 판: " + (f"{cur.graph_hash[:12]} (만든 {cur.generated_at:%Y-%m-%d %H:%M}, 적용 {cur.applied_at:%Y-%m-%d %H:%M} {cur.applied_by})"
                                       + (" 꾸민 망" if cur.demo else "") if cur else "없음"))
                waiting = sg.pending(s)
                if not waiting:
                    print("대기 판 없음")
                for r in waiting:
                    print(f"대기 {r.graph_hash[:12]}: 노드 {r.node_count}·엣지 {r.edge_count}, 만든 {r.generated_at:%Y-%m-%d %H:%M}, "
                          f"받음 {r.received_at:%Y-%m-%d %H:%M}" + (" 꾸민 망" if r.demo else ""))
                    print("\n".join(sg.diff_text(sg.diff(curg, sg.open_graph(r)))))
                return 0
            row = sg.by_prefix(s, a.prefix)
            if row.status == "적용":
                return _fail("이미 적용된 판입니다.")
            print(f"{row.graph_hash[:12]}을(를) 적용합니다. 지금 적용된 판({cur.graph_hash[:12] if cur else '없음'})과의 차이:")
            print("\n".join(sg.diff_text(sg.diff(curg, sg.open_graph(row)))))
            row, d = sg.apply(s, a.prefix, f"CLI {getpass.getuser()}")
            print(f"적용했습니다: {row.graph_hash[:12]} (더함·뺌·바뀜 {d['summary']})")
            return 0
    except (AppError, LookupError) as e:
        return _fail(getattr(e, "message", None) or str(e))


def _kb(a) -> int:
    """`hub kb show|load|apply`: 지식 검색 자료의 판(AI 16 6절, `kb/release.py`)."""
    from pathlib import Path

    from plant_common.errors import AppError

    from .modules.kb import release as kbrel

    cfg = _boot()
    try:
        if a.kb_cmd == "load":
            row = kbrel.load(cfg.database, Path(a.dir), a.by)
            with cfg.database.session() as s:
                g = kbrel.graph_json(s, row)
            rel = (f", 관계 {g['edges']}개" + (f"·(기법, 기록 요소) 짝 {g['pairs']}개" if g.get("pairs") else "")
                   + f"(관계 해시 {g['graph_hash'][:12]}, 카드 해시 {g['card_hash'][:12]})") if g else ""
            print(f"실었습니다: {row.pack_hash[:12]} 대기, 카드 {row.card_count}장{rel} ({', '.join(kbrel.source_names(row))}). 실은 사람 {row.loaded_by}. "
                  f"다른 IT-OPS가 `hub kb apply {row.pack_hash[:12]} --by 사번`으로 적용해야 씁니다.")
            return 0
        with cfg.database.session() as s:
            if a.kb_cmd == "show":
                rows = kbrel.releases(s)
                for r in rows:
                    g = kbrel.graph_json(s, r)
                    rel = f", 관계 {g['edges']}개" if g else ""
                    print(f"{r.status} {r.pack_hash[:12]}: 카드 {r.card_count}장{rel}, {', '.join(kbrel.source_names(r))}, 실음 {r.loaded_by} {r.loaded_at:%Y-%m-%d %H:%M}"
                          + (f", 적용 {r.applied_by} {r.applied_at:%Y-%m-%d %H:%M}" if r.applied_at else ""))
                if not rows:
                    print("실은 판 없음")
                return 0
            row, prev = kbrel.apply(s, a.prefix, a.by, via="명령")
            before = f"앞 판 {prev.pack_hash[:12]}은 지난" if prev else "앞 판 없음"
            print(f"적용했습니다: {row.pack_hash[:12]} (카드 {row.card_count}장, {before}). 적용한 사람 {row.applied_by}")
            return 0
    except kbrel.KbLoadError as e:
        print(e.message, file=sys.stderr)
        for p in e.problems[:30]:
            print(f"  ✗ {p}", file=sys.stderr)
        return 1
    except AppError as e:
        return _fail(e.message)


def _job_run(task: str, since: str | None) -> int:
    from sqlalchemy import select

    from plant_common.jobs import run_job

    from .modules.sy.models import SyJob

    cfg = _boot()
    with cfg.database.session() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == task)).first()
        seq = j.job_seq if j else None
    if seq is None:
        return _fail(f"예약 작업 '{task}'이(가) 없습니다.")
    run_seq = run_job(seq, manual_by=0, params={"since": since} if since else None)
    print(f"{task} 수동 실행 끝(실행 번호 {run_seq})")
    return 0


def _op_settle(reason: str) -> int:
    from .modules.op import services as op

    cfg = _boot()
    with cfg.database.session() as s:
        r = op.settle_high(s, reason)
    print(f"시드처리 표시 {r['settled']}건 · 통지 대기 {r['pending']}건")
    return 0


def _unlock(user_id: str) -> int:
    from .modules.sy.login import unlock_user

    cfg = _boot()
    try:
        with cfg.database.session() as s:
            print(unlock_user(s, user_id))
    except LookupError as e:
        return _fail(str(e))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="hub")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset", help="스키마를 다시 만들고 seed를 넣는다")
    rp.add_argument("--yes-i-know", action="store_true", dest="confirmed")
    rp.add_argument("--no-demo", action="store_true", dest="no_demo", help="시연 seed를 넣지 않는다")
    sp = sub.add_parser("serve", help="서버(8500)")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8500)
    wp = sub.add_parser("worker", help="예약 작업 실행기")
    wp.add_argument("--interval", type=int, default=20)
    wp.add_argument("--once", action="store_true")
    ep = sub.add_parser("executor", help="승인 실행기(HUB_EXEC_ENC_KEY 필요)")
    ep.add_argument("--interval", type=int, default=2)
    ep.add_argument("--once", action="store_true")
    ikp = sub.add_parser("ifkey", help="연동 계정의 인증키를 발급(받음)하거나 넣는다(보냄)")
    iks = ikp.add_subparsers(dest="ifkey_cmd", required=True)
    iki = iks.add_parser("issue")
    iki.add_argument("account_id")
    ikn = iks.add_parser("input")
    ikn.add_argument("account_id")
    ikn.add_argument("--base-url", dest="base_url", default=None)
    ap = sub.add_parser("audit", help="감사 기록")
    aps = ap.add_subparsers(dest="audit_cmd", required=True)
    av = aps.add_parser("verify", help="무결성 검사")
    av.add_argument("--from", dest="from_date", default=None, help="이 날(YYYY-MM-DD)부터 검사한다(앞 줄 해시로 잇는다)")
    syp = sub.add_parser("sync-employees", help="사원 동기화(IF-AI-03)")
    syp.add_argument("--full", action="store_true")
    agp = sub.add_parser("agent", help="에이전트 시연 설정")
    ags = agp.add_subparsers(dest="agent_cmd", required=True)
    agset = ags.add_parser("setup", help="매니페스트로 등록·설치하고 비밀을 에이전트 .env에 쓴다")
    agset.add_argument("manifest")
    agset.add_argument("--env-file", dest="env_file", required=True)
    agset.add_argument("--prefix", default="OPS_MORNING")
    agset.add_argument("--hub-url", dest="hub_url", default="http://127.0.0.1:8500")
    mdp = sub.add_parser("model", help="사내 모델 반입 심사(AI 04)")
    mds = mdp.add_subparsers(dest="model_cmd", required=True)
    mup = mds.add_parser("upstream", help="(반입 단말) 저장소의 파일 목록·해시·라이선스를 적는다")
    mup.add_argument("--repo", required=True)
    mup.add_argument("--revision", required=True, help="커밋 해시 40자")
    mup.add_argument("--developer", default=None)
    mup.add_argument("--country", default=None, help="개발사 소재국")
    mup.add_argument("--architecture", default=None, help="없으면 config.json의 architectures")
    mup.add_argument("--license-name", dest="license_name", default=None)
    mup.add_argument("--out", default=None, help="파일로 쓴다(UTF-8). 없으면 표준 출력")
    mit = mds.add_parser("intake", help="원본 해시 대조 → 반입 기록 심사중")
    mit.add_argument("--manifest", required=True)
    mit.add_argument("--dir", required=True)
    mit.add_argument("--artifact", default=None, help="변환 결과 파일(GGUF). 없으면 원본 폴더를 그대로 쓴다")
    mit.add_argument("--converter", default=None, help="변환 도구와 판, 명령")
    mit.add_argument("--model-cd", dest="model_cd", default=None)
    mit.add_argument("--requested-by", dest="requested_by", default=None)
    mit.add_argument("--license-note", dest="license_note", default=None, help="라이선스 판단")
    mev = mds.add_parser("eval", help="반입 시험 묶음(떠 있는 추론 서버)")
    mev.add_argument("model_cd")
    mvf = mds.add_parser("verify", help="승인 해시 재검사")
    mvf.add_argument("model_cd")
    mvf.add_argument("--file", required=True, help="GGUF 파일 또는 원본 폴더")
    rtp = sub.add_parser("rt", help="RT 선판독(AI 09)")
    rts = rtp.add_subparsers(dest="rt_cmd", required=True)
    rti = rts.add_parser("model-intake", help="RT 판독 모델 파일 해시를 재고 반입 기록 심사중")
    rti.add_argument("--model-cd", dest="model_cd", required=True)
    rti.add_argument("--seg", required=True, help="판독 모델 파일")
    rti.add_argument("--band", required=True, help="용접부 찾기 모델 파일")
    rti.add_argument("--eval", required=True, help="시험 결과 JSON 파일(result: 통과·경고·실패)")
    rti.add_argument("--note", default=None)
    rti.add_argument("--requested-by", dest="requested_by", default=None)
    gp = sub.add_parser("graph", help="시스템 그래프(AI 10)")
    gps = gp.add_subparsers(dest="graph_cmd", required=True)
    gps.add_parser("show", help="적용된 판과 대기 판, 대기 판의 차이")
    gpa = gps.add_parser("apply", help="대기 판을 적용한다(차이를 먼저 보여 준다)")
    gpa.add_argument("prefix", help="판 해시의 앞 12자 이상")
    kbp = sub.add_parser("kb", help="지식 검색 자료(AI 16)")
    kbs = kbp.add_subparsers(dest="kb_cmd", required=True)
    kbs.add_parser("show", help="판 목록과 상태")
    kbl = kbs.add_parser("load", help="kb-pack을 대기 판으로 싣는다(pack_hash·주입 의심 검사)")
    kbl.add_argument("--dir", required=True, help="kb-pack 폴더")
    kbl.add_argument("--by", required=True, help="실은 사람의 사번")
    kba = kbs.add_parser("apply", help="대기 판을 적용한다(실은 사람과 다른 IT-OPS)")
    kba.add_argument("prefix", help="판 해시의 앞 8자 이상")
    kba.add_argument("--by", required=True, help="적용하는 IT-OPS 사용자의 사번")
    jp = sub.add_parser("job", help="예약 작업")
    jps = jp.add_subparsers(dest="job_cmd", required=True)
    jrun = jps.add_parser("run", help="작업을 지금 한 번 실행한다(수동)")
    jrun.add_argument("task")
    jrun.add_argument("--since", default=None, help="OPS.MORNING: 이 시각부터(ISO, 48시간 이하)")
    dmp = sub.add_parser("demo", help="시연 도구")
    dms = dmp.add_subparsers(dest="demo_cmd", required=True)
    dpa = dms.add_parser("push-alerts", help="견본 운영 경보를 IF-AI-22로 보낸다(키는 PLANT_IF_KEY)")
    dpa.add_argument("--file", default=None, help="경보 JSON(기본 plant/hub/demo/alerts.json)")
    dpa.add_argument("--hub-url", dest="hub_url", default="http://127.0.0.1:8500")
    dli = dms.add_parser("load-investigations", help="실습망에서 조사한 기록의 화면 자료를 DB에 옮겨 싣는다")
    dli.add_argument("--dir", default=None, help="자료 폴더(기본 plant/hub/demo/investigations)")
    opp = sub.add_parser("op", help="운영 자료")
    ops = opp.add_subparsers(dest="op_cmd", required=True)
    ost = ops.add_parser("settle-alerts", help="통지 줄 없는 상 경보를 `시드처리`로 표시해 즉시 알림 메일이 나가지 않게 한다(시연 시드용)")
    ost.add_argument("--reason", required=True, help="까닭(감사 기록에 남는다)")
    up = sub.add_parser("unlock", help="잠긴 허브 사용자를 푼다")
    up.add_argument("user_id")
    a = p.parse_args(argv)
    if a.cmd == "reset":
        return _reset(a.confirmed, demo=not a.no_demo)
    if a.cmd == "serve":
        return _serve(a.host, a.port)
    if a.cmd == "worker":
        return _worker(a.interval, a.once)
    if a.cmd == "executor":
        return _executor(a.interval, a.once)
    if a.cmd == "ifkey":
        return _ifkey(a)
    if a.cmd == "audit":
        return _audit_verify(a.from_date)
    if a.cmd == "sync-employees":
        return _sync(a.full)
    if a.cmd == "agent":
        return _agent_setup(a)
    if a.cmd == "rt":
        return _rt(a)
    if a.cmd == "graph":
        return _graph(a)
    if a.cmd == "kb":
        return _kb(a)
    if a.cmd == "op":
        return _op_settle(a.reason)
    if a.cmd == "job":
        return _job_run(a.task, a.since)
    if a.cmd == "model":
        return _model(a)
    if a.cmd == "demo":
        if a.demo_cmd == "load-investigations":
            return _demo_load_investigations(a.dir)
        return _demo_push_alerts(a.file, a.hub_url)
    return _unlock(a.user_id)


if __name__ == "__main__":
    raise SystemExit(main())
