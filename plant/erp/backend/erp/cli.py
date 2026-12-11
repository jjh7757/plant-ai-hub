"""`uv run erp reset | serve | worker | unlock <사용자ID> | ifkey issue|input <계정ID>`.

- reset: 스키마를 지우고 다시 만든 뒤 seed를 넣는다(구현 공통 지시 3절). `ERP_ENV=prod`에서는 `--yes-i-know`가 없으면, 또 `ERP_ADMIN_PASSWORD`가 없거나 약하면 데이터를 건드리기 전에 멈춘다.
- serve: http://127.0.0.1:8100 (`--host`, `--port`).
- unlock: 잠긴 사용자를 풀고 실패 횟수를 0으로 한다. 유일한 Administrator가 잠겼을 때 쓴다(서버에 들어갈 수 있는 사람만).
- ifkey: 서버에 들어갈 수 있는 사람만 쓰는 인증키 설치 길이다(화면 [인증키발급]·[인증키입력]과 같은 서비스 함수·기록, 작업자 `시스템/CLI`, 사유 `CLI ifkey`).
  `ifkey issue <계정ID>`는 받음 계정의 키를 발급(있으면 겹침 0으로 재발급)하고 표준 출력에 **키 원문 한 줄만** 쓴다(안내는 표준 오류).
  `ifkey input <계정ID> [--base-url URL]`은 보냄 계정에 상대가 발급한 키를 넣는다. 키는 환경 변수 `PLANT_IF_KEY`로만 받는다.
- worker: 예약 작업 실행기. 연동 대기열 송신(IF.OUTBOX.DISPATCH, 1분 간격)과 그 밖의 예약 작업을 돈다.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from plant_common.db import Database


def _reset(confirmed: bool = False, demo: bool = True) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings, resolve_admin_password
    from .db import Base
    from .seed import run_all
    from .system import build_system

    settings = load_settings()
    if settings.is_prod:
        # 데이터를 지우기 전에 막는다: 확인 인자와 관리자 비밀번호가 없으면 아무것도 건드리지 않는다
        if not confirmed:
            raise SystemExit("ERP_ENV=prod에서 reset은 모든 데이터를 지웁니다. 정말 지우려면 `erp reset --yes-i-know`로 다시 실행하십시오.")
        resolve_admin_password("prod")
    cfg = build_system(settings)
    autodiscover("erp.modules")
    db: Database = cfg.database
    if db.is_sqlite:
        # 부서 ↔ 사원(부서장)처럼 서로 가리키는 행이 있으면 SQLite는 외래 키를 켠 채로 테이블을 지울 수 없다.
        # SQL Server는 use_alter 제약을 먼저 지우므로 이 처리가 필요 없다.
        with db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            Base.metadata.drop_all(conn)
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
    else:
        Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    with db.session() as s:
        done = run_all(s)
    print(f"스키마 {len(Base.metadata.tables)}개 테이블을 다시 만들고 seed {len(done)}개 파일을 넣었습니다. ({settings.database_url.split('@')[-1]})")
    if demo:
        from . import demo as demo_seed

        with db.session() as s:
            steps = demo_seed.run_all(s)
        print(f"시연 seed {len(steps)}단계를 넣었습니다(끄려면 `erp reset --no-demo`).")
    return 0


def unlock_user(s, user_id: str) -> str:
    """잠긴 사용자를 풀고 실패 횟수를 0으로 한다. 계정 변경 기록에 작업자 `시스템/CLI`로 남긴다. 결과 문장을 돌려준다.

    유일한 Administrator가 비밀번호를 틀려 잠기면 화면에서는 풀 방법이 없다. 서버에 들어갈 수 있는 사람만 쓰는 길이다.
    """
    from sqlalchemy import select

    from plant_common import context as ctxmod
    from plant_common.codes import code, code_name

    from .modules.sy.models import SyUser
    from .modules.sy.services import account_log

    u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
    if u is None or u.is_deleted:
        raise LookupError(f"사용자 '{user_id}'이(가) 없습니다.")
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/CLI"):
        old, was = code_name(u.login_status), u.fail_count
        if old == "잠김":
            u.login_status = code("1001", "기간사용" if u.use_to else "영구사용", session=s)
        u.fail_count = 0
        account_log(s, "로그인상태변경", u.user_seq, {"login_status": [old, code_name(u.login_status)], "fail_count": [was, 0],
                                                     "by": "시스템/CLI", "reason": "CLI unlock"})
    return f"{user_id}: 상태 {old} → {code_name(u.login_status)}, 실패 횟수 {was} → 0"


def _unlock(user_id: str) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .system import build_system

    cfg = build_system(load_settings())
    autodiscover("erp.modules")
    try:
        with cfg.database.session() as s:
            print(unlock_user(s, user_id))
    except LookupError as e:
        print(e)
        return 1
    return 0


def _find_account(s, account_id: str):
    from sqlalchemy import select

    from .modules.ifm.models import IfAccount

    a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first()
    if a is None:
        raise LookupError(f"연동 계정 '{account_id}'이(가) 없습니다.")
    return a


def _check_url(base_url: str | None) -> str | None:
    from plant_common.errors import Invalid

    if base_url is None:
        return None
    url = base_url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise Invalid("상대주소는 http:// 또는 https://로 시작해야 합니다.")
    return url


def ifkey_issue(s, account_id: str) -> tuple[str, str]:
    """받음 계정의 인증키를 발급한다. 이미 키가 있으면 겹침 0으로 재발급한다(설치 명령이라 옛 키를 바로 버린다).
    (키 원문, 안내 문장)을 돌려준다. 기록에는 끝 4자리만 남는다. 화면 [인증키발급]과 같은 서비스 함수·기록을 쓴다.
    """
    from plant_common import context as ctxmod
    from plant_common.codes import code_name
    from plant_common.errors import Conflict
    from plant_common.integration import accounts

    from .modules.ifm.services import clear_expired_prev
    from .modules.sy.services import account_log

    a = _find_account(s, account_id)
    if code_name(a.direction) != "받음":
        raise Conflict(f"'{account_id}'은(는) 받음 계정이 아닙니다. 인증키 발급은 받음 계정만 합니다. 보냄 계정은 `ifkey input`을 쓰십시오.")
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/CLI"):
        clear_expired_prev(a)
        reissue = bool(a.key_enc)
        raw = accounts.issue_key(a, overlap_min=0, by_user=None)
        s.flush()
        account_log(s, "수정" if reissue else "생성", None,
                    {"work": "인증키재발급" if reissue else "인증키발급", "account_id": a.account_id, "key_hint": a.key_hint, "overlap_min": 0, "by": "시스템/CLI", "reason": "CLI ifkey"})
    return raw, f"{a.account_id}: 인증키를 {'재발급' if reissue else '발급'}했습니다(끝 4자리 {a.key_hint})."


def ifkey_input(s, account_id: str, raw: str, base_url: str | None = None) -> str:
    """보냄 계정에 상대가 발급한 키를 넣고, 주면 상대주소도 바꾼다. 안내 문장을 돌려준다(키 원문은 어디에도 남기지 않는다)."""
    from plant_common import context as ctxmod
    from plant_common.codes import code_name
    from plant_common.errors import Conflict
    from plant_common.integration import accounts

    from .modules.ifm.services import clear_expired_prev
    from .modules.sy.services import account_log

    a = _find_account(s, account_id)
    if code_name(a.direction) != "보냄":
        raise Conflict(f"'{account_id}'은(는) 보냄 계정이 아닙니다. 인증키 입력은 보냄 계정만 합니다. 받음 계정은 `ifkey issue`를 쓰십시오.")
    url = _check_url(base_url)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/CLI"):
        clear_expired_prev(a)
        changed = not (a.key_hash and accounts.same_key(a, raw))
        first = not a.key_enc
        if changed:
            accounts.input_key(a, raw, by_user=None)  # 너무 짧으면 여기서 막힌다
        url_changed = url is not None and url != a.base_url
        if url_changed:
            a.base_url = url
        s.flush()
        if changed or url_changed:
            account_log(s, "수정", None,
                        {"work": "인증키입력" if changed else "상대주소변경", "account_id": a.account_id, "key_hint": a.key_hint, "first": first, "base_url": a.base_url, "by": "시스템/CLI", "reason": "CLI ifkey"})
    out = f"{a.account_id}: " + (f"인증키를 넣었습니다(끝 4자리 {a.key_hint})." if changed else "이미 넣은 키와 같습니다. 바꾸지 않았습니다.")
    return out + (f" 상대주소를 {a.base_url}(으)로 바꿨습니다." if url_changed else "")


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def _ifkey(a) -> int:
    """`ifkey issue|input`의 공통 처리. 키 원문은 issue의 표준 출력 한 줄뿐이고, 그 밖의 문장은 모두 표준 오류로 나간다."""
    import os

    from plant_common.errors import AppError

    from .config import load_settings
    from .system import build_system

    raw_in = ""
    if a.ifkey_cmd == "input":
        raw_in = (os.environ.get("PLANT_IF_KEY") or "").strip()
        if not raw_in:
            return _fail("환경 변수 PLANT_IF_KEY에 인증키를 담아 실행하십시오(명령 인자로는 받지 않습니다).")
    cfg = build_system(load_settings())
    from plant_common.screen import autodiscover

    autodiscover("erp.modules")
    raw, msg = "", ""
    try:
        with cfg.database.session() as s:  # 블록을 나갈 때 커밋된다
            if a.ifkey_cmd == "issue":
                raw, msg = ifkey_issue(s, a.account_id)
            else:
                msg = ifkey_input(s, a.account_id, raw_in, a.base_url)
    except (LookupError, AppError) as e:
        return _fail(str(e))
    if raw:
        print(raw)  # 키 원문은 이 한 줄뿐이다(저장이 끝난 뒤에만 낸다)
    print(msg, file=sys.stderr)
    return 0


def _serve(host: str, port: int) -> int:
    import uvicorn

    from .main import create_app

    uvicorn.run(create_app(), host=host, port=port)
    return 0


def _worker(interval: int, once: bool) -> int:
    from plant_common.jobs import run_due
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .system import build_system

    build_system(load_settings())
    autodiscover("erp.modules")
    log = logging.getLogger("erp.worker")
    log.info("예약 작업 실행기를 시작합니다(%s초 간격).", interval)
    while True:
        try:
            runs = run_due()
            if runs:
                log.info("실행: %s", runs)
        except Exception:  # 실행기는 멈추지 않는다
            log.exception("예약 작업 실행 중 오류")
        if once:
            return 0
        time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="erp")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset", help="스키마를 다시 만들고 seed를 넣는다")
    rp.add_argument("--yes-i-know", action="store_true", dest="confirmed",
                    help="ERP_ENV=prod에서 모든 데이터를 지우는 것을 확인한다(운영에서는 이 인자가 없으면 멈춘다)")
    rp.add_argument("--no-demo", action="store_true", dest="no_demo", help="시연 seed(erp/demo)를 넣지 않는다(기준 seed만)")
    sp = sub.add_parser("serve", help="서버")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8100)
    up = sub.add_parser("unlock", help="잠긴 사용자를 풀고 실패 횟수를 0으로 한다(서버에서만)")
    up.add_argument("user_id")
    ikp = sub.add_parser("ifkey", help="연동 계정의 인증키를 발급(받음)하거나 넣는다(보냄)(서버에서만)")
    iks = ikp.add_subparsers(dest="ifkey_cmd", required=True)
    iki = iks.add_parser("issue", help="받음 계정의 인증키를 발급한다(이미 있으면 겹침 0으로 재발급). 표준 출력에 키 원문 한 줄")
    iki.add_argument("account_id")
    ikn = iks.add_parser("input", help="보냄 계정에 상대가 발급한 키를 넣는다. 키는 환경 변수 PLANT_IF_KEY로만 받는다")
    ikn.add_argument("account_id")
    ikn.add_argument("--base-url", dest="base_url", default=None, help="보냄 계정의 상대주소도 바꾼다(http:// 또는 https://)")
    wp = sub.add_parser("worker", help="예약 작업 실행기")
    wp.add_argument("--interval", type=int, default=20)
    wp.add_argument("--once", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "reset":
        return _reset(a.confirmed, demo=not a.no_demo)
    if a.cmd == "unlock":
        return _unlock(a.user_id)
    if a.cmd == "ifkey":
        return _ifkey(a)
    if a.cmd == "serve":
        return _serve(a.host, a.port)
    return _worker(a.interval, a.once)


if __name__ == "__main__":
    raise SystemExit(main())
