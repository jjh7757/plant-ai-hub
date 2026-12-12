"""에이전트 등록·설치·비밀 발급을 한 번에 하는 시연 설정 (`hub agent setup`).

IT-OPS 화면(등록 → 설치)이 하는 일과 같은 서비스(`modules/ag/services.py`)를 CLI가 부른다. 매니페스트의 요청 도구를 모두 허용하고
사용 대상도 매니페스트 그대로 둔다(시연용: 도구를 하나씩 줄이려면 화면에서 설치한다). 실행할 때마다 비밀을 **새로 발급**한다
(옛 비밀과 그 토큰은 바로 무효). 비밀은 화면에 내지 않고 `--env-file`의 `OPS_MORNING_*` 칸처럼 `{접두}_AGENT_SECRET`에만 쓴다.
"""

from __future__ import annotations

import json
from pathlib import Path

from plant_common import context as ctxmod
from plant_common.codes import code_name

from .modules.ag import services as ag
from .modules.au import services as au


def upsert_env(path: Path, values: dict[str, str]) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    done: set[str] = set()
    out = []
    for ln in lines:
        k = ln.split("=", 1)[0].strip() if "=" in ln and not ln.lstrip().startswith("#") else None
        if k in values:
            out.append(f"{k}={values[k]}")
            done.add(k)
        else:
            out.append(ln)
    out += [f"{k}={v}" for k, v in values.items() if k not in done]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def setup_agent(database, manifest_path: Path, env_file: Path, *, prefix: str, hub_url: str) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    with database.session() as s, ctxmod.use(user_seq=None, actor_kind="system", actor_label="시스템/CLI"):
        a, reconsent = ag.register(s, manifest, by_user=None)
        inst, first_secret = ag.install(s, a, granted=ag.split_list(a.requested_tools), audience=ag.split_list(a.audience),
                                        by_user=None) if code_name(a.status) != ag.ST_INSTALLED else (ag.current_install(s, a.agent_seq), None)
        secret = first_secret or ag.issue_secret(s, a)
        agent_cd, version, tools = a.agent_cd, a.version, ag.split_list(inst.granted_tools)
    upsert_env(env_file, {f"{prefix}_HUB_URL": hub_url, f"{prefix}_AGENT_CD": agent_cd, f"{prefix}_AGENT_SECRET": secret})
    au.record("설치", actor_kind=au.HUB, actor_id="hub agent setup", agent_cd=agent_cd, target=agent_cd, result="성공",
              detail={"version": version, "tools": tools, "reconsent": reconsent, "by": "CLI"})
    return {"agent_cd": agent_cd, "version": version, "tools": tools}
