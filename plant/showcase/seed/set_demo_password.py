"""시연 계정 비밀번호를 서버마다 바꾼다(시연 서버 시드의 마지막 단계). 그 시스템의 가상 환경에서 돈다::

    uv run --extra mssql --directory plant/<sys>/backend --env-file <환경 파일> python set_demo_password.py <sys>

- 대상: seed의 시연 비밀번호(`DEMO_PASSWORD`, 저장소에 공개된 값)로 지금 로그인되는 사용자 전부. 관리자 `admin`처럼 다른 비밀번호를 가진 계정은 건드리지 않는다.
- 새 값은 환경 변수 `SHOWCASE_DEMO_PASSWORD`, 예전 값은 `SEED_DEMO_PASSWORD`. 그 시스템의 `set_password`(정책 검사·이력·세션 끊기·계정 기록)를 그대로 부른다.
- 값은 출력하지 않는다. 바꾼 수와 정책에 걸린 사용자 수만 낸다.
"""

from __future__ import annotations

import importlib
import inspect
import os
import sys


def main() -> int:
    sysname = sys.argv[1]
    new, old = os.environ["SHOWCASE_DEMO_PASSWORD"], os.environ["SEED_DEMO_PASSWORD"]
    if new == old:
        print(f"{sysname}: 시연 비밀번호가 seed 값과 같아 바꾸지 않습니다.")
        return 0
    from sqlalchemy import select

    from plant_common import context as ctxmod
    from plant_common.security import verify_password

    cfgmod = importlib.import_module(f"{sysname}.config")
    sysmod = importlib.import_module(f"{sysname}.system")
    models = importlib.import_module(f"{sysname}.modules.sy.models")
    login = importlib.import_module(f"{sysname}.modules.sy.login")
    cfg = sysmod.build_system(cfgmod.load_settings())
    if sysname == "mes":  # MES CLI와 같은 범위를 등록한다(cli.py ifkey)
        from plant_common.screen import autodiscover

        from mes.main import MES_SUBPACKAGES

        autodiscover("mes.modules", MES_SUBPACKAGES)
    kw = {"temp": False} if "temp" in inspect.signature(login.set_password).parameters else {}
    changed, refused = 0, 0
    with cfg.database.session() as s, ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/시연 서버 시드"):
        users = list(s.scalars(select(models.SyUser)))
        for u in users:
            if getattr(u, "is_deleted", False) or not verify_password(u.pw_hash, old):
                continue
            errs = login.set_password(s, u, new, **kw)
            if errs:
                refused += 1
            else:
                changed += 1
    print(f"{sysname}: 시연 비밀번호를 바꾼 사용자 {changed}명, 정책에 걸려 못 바꾼 사용자 {refused}명")
    return 0 if refused == 0 else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
