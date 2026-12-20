"""시연 서버용 허브 설정(`hub.showcase.toml`)을 저장소의 `hub.toml`에서 만든다. 이미지 빌드 때 한 번 돈다(표준 라이브러리만).

바꾸는 것은 시연 절차 스크립트(`plant/tools/live_ai_demo.py`의 `write_day_envs`)와 같다.
- `[lg.local] enabled = true`, `provider = "openai_compat"`, `base_url = "http://127.0.0.1:8600/v1"`(파드 안 루프백), `model_cd`
- `timeout_sec`: CPU 추론(t3.xlarge)은 GPU 시연 PC보다 느려서 120초 → 600초(허브가 받는 최댓값)
- `[lg.routing]` 세 목적 모두 `"local"`: `helpdesk.reply`(02 7.1절: 시연은 헬프데스크도 사내 모델), `incident.compose`(경보 조사 요약),
  `briefing.compose`(아침 점검 의견, 2026-12-17: 저장소 기본 `auto`는 대외비 본문이 없으면 외부 `stub`으로 가서 "[시험 응답 …]"이 나갔다)
- `[lg] provider = "stub"`은 그대로 둔다(위처럼 외부로 가는 목적이 없다)
- `[op.watch] remote_accounts = ["ext01"]`(AI 23 3.3절): 외부 업체 계정의 승인되지 않은 원격 접속 감시를 시연 서버에서만 켠다.
  저장소 `hub.toml`의 기본은 빈 목록(꺼짐)이다. 그 키는 허브가 받아야 하므로(모르는 키는 허브가 시작을 거절한다) 허브 코드와 같은 배포여야 한다.
- `[op.watch] change_hosts = ["erp", "fw", "dns"]`(AI 24 1.3절): 수집기가 설정 파일을 보는 서버(`docker-compose.yml`의 `REC_CONFIGS`)의 승인 없는 설정 변경을 시연 서버에서만 감시한다.
  `backup_ignore_dbs`는 비워 둔다: 시연 서버의 SQL Server DB는 erp·pms·mes·gw·hub뿐이고 모두 백업 대상이다(옛 실습용 `erp_hist`는 `sql/lab_db.sql`이 지운다).
- `[op.storm] depends = { mssql = ["erp", "pms", "mes", "gw", "hub", "erp-db", "pms-db", "mes-db", "gw-db", "hub-db"] }`(AI 25 1.3절): 공용 기반(SQL Server)의 경보와
  그에 기대는 서비스 경보(웹 다섯과 수집기의 DB까지 보는 생존 확인 다섯)가 한 묶음에 오면 알림이 공용 기반을 앞에 둔다. 저장소 `hub.toml`의 기본은 빈 표(꺼짐)다.
  그 키는 허브가 받아야 하므로(모르는 키는 허브가 시작을 거절한다) 허브 코드와 같은 배포여야 한다.
- `[lg.investigate] enabled = false`는 바꾸지 않고 확인만 한다(이 서버는 인터넷으로 나가지 않아 외부 모델을 부르지 않는다. 켜져 있으면 빌드 중단)
저장소 `hub.toml`의 모양이 바뀌어 위 줄을 찾지 못하면 빌드를 멈춘다(조용히 다른 설정으로 뜨지 않게).

    python make_hub_toml.py <hub.toml> <출력 파일> [--model-cd kanana-2-3b-instruct-q8] [--bedrock-out <파일>] [--api-out <파일>]

`--bedrock-out`(`server/llm.sh bedrock`)과 `--api-out`(`server/llm.sh api`)은 위 설정에서 외부 모델을 켠 둘째·셋째 파일이다.
서버는 기본으로 첫 파일을 쓰고, `llm.sh`로 켰을 때만 그 파일로 허브를 띄운다. 둘 다 바꾸는 것은 같은 두 군데뿐이다.
- 단계별 조사 `[lg.investigate]`: Bedrock(`BEDROCK_MODEL`) 또는 Anthropic API(`API_MODEL`, effort `API_EFFORT`)
- 아침 점검 의견: `[lg] provider`를 같은 공급자·모델로(`demo_data_only = true`), `[lg.routing] briefing.compose = "external"`.
  API 파일은 생각을 끌 수 없어 `[lg] effort = "low"`, 생각 토큰이 들어갈 자리로 `[lg.max_tokens] briefing.compose`를 상한 4000으로,
  읽기 시간 제한 `[lg] timeout_sec`을 120초로 둔다.
헬프데스크·조사 요약(`helpdesk.reply`·`incident.compose`)은 어느 파일에서도 `local`이다. `local`은 사내 모델을 못 쓰면 외부로 넘기지 않고
모델 없이 끝나므로, `[lg] provider`를 바꿔도 아침 점검 말고는 외부 모델로 가는 목적이 생기지 않는다(`tests/test_bedrock_switch.py`가 고정).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


def build(text: str, model_cd: str, timeout_sec: int) -> str:
    head, sep, tail = text.partition("\n[lg.local]\n")
    if not sep:
        raise SystemExit("hub.toml에 [lg.local]이 없습니다.")
    sect, sep2, rest = tail.partition("\n[lg.routing]")
    if not sep2:
        raise SystemExit("hub.toml에 [lg.routing]이 없습니다.")
    for key, value in (("enabled", "true"), ("provider", '"openai_compat"'), ("base_url", '"http://127.0.0.1:8600/v1"'),
                       ("model_cd", f'"{model_cd}"'), ("timeout_sec", str(timeout_sec))):
        sect, n = re.subn(rf"(?m)^{key}\s*=.*$", f"{key} = {value}", sect)
        if n != 1:
            raise SystemExit(f"hub.toml [lg.local]에 {key} 줄이 하나가 아닙니다({n}개).")
    out = head + "\n[lg.local]\n" + sect + "\n[lg.routing]" + rest
    for purpose in PURPOSES:  # 허브가 아는 목적 전부(hub/modules/lg/config.py PURPOSES). 빠진 목적은 허브 기본값 external이 된다
        out = _route(out, purpose, "local")
    if not re.search(r'(?m)^full_text_purposes\s*=\s*\[[^\]]*"incident\.compose"', out):
        raise SystemExit("hub.toml [lg.local] full_text_purposes에 incident.compose가 없습니다(사내 모델에 본문을 못 보냅니다).")
    if not re.search(r'(?m)^provider\s*=\s*"stub"\s*$', _section(out, "lg")):
        raise SystemExit('hub.toml [lg] provider가 "stub"이 아닙니다(사내 모델 파일은 외부 공급자를 부르지 않는다).')
    out = _remote_accounts(out, REMOTE_ACCOUNTS)
    out = _watch_list(out, "change_hosts", CHANGE_HOSTS)
    out = _storm_depends(out, STORM_DEPENDS)
    inv = re.search(r"(?ms)^\[lg\.investigate\]\s*$(.*?)(?=^\[|\Z)", out)
    if not inv or not re.search(r"(?m)^enabled\s*=\s*false\s*$", inv.group(1)):
        raise SystemExit("hub.toml [lg.investigate]는 enabled = false여야 합니다(시연 서버는 외부 모델을 부르지 않는다).")
    return "# 시연 서버(plant/showcase)용. 이미지 빌드 때 plant/showcase/tools/make_hub_toml.py가 저장소 hub.toml에서 만든다.\n" + out


STORM_DEPENDS = {"mssql": ("erp", "pms", "mes", "gw", "hub", "erp-db", "pms-db", "mes-db", "gw-db", "hub-db")}  # 경보의 asset 이름 그대로(수집기: sql:conn은 mssql, 서비스 점검은 이름 그대로)
REMOTE_ACCOUNTS = ("ext01",)  # 시연 서버의 외부 업체 계정(조사 체험의 원격 접속 게이트웨이 계정 ext01)
CHANGE_HOSTS = ("erp", "fw", "dns")  # 수집기가 설정 파일을 보는 서버(docker-compose.yml collector의 PLANTCOLLECT_REC_CONFIGS 앞 이름)


def _remote_accounts(out: str, accounts: tuple[str, ...]) -> str:
    """[op.watch]의 remote_accounts를 시연 서버 값으로 한다."""
    return _watch_list(out, "remote_accounts", accounts)


def _watch_list(out: str, key: str, values: tuple[str, ...]) -> str:
    """[op.watch]의 목록 키를 시연 서버 값으로 한다. 저장소 hub.toml에 줄이 있으면 바꾸고(기본 빈 목록), 없으면 표 끝에 더한다."""
    value = "[" + ", ".join(f'"{a}"' for a in values) + "]"
    m = _find(out, "op.watch")
    sect = m.group(1)
    if re.search(rf"(?m)^{re.escape(key)}\s*=", sect):
        return _set(out, "op.watch", ((key, value),))
    body = sect.rstrip("\n")  # 표 끝의 빈 줄은 새 줄 뒤에 그대로 둔다
    sect = body + f"\n{key} = {value}  # 시연 서버만(make_hub_toml.py)" + sect[len(body):]
    return out[: m.start(1)] + sect + out[m.end(1):]


def _storm_depends(out: str, depends: dict[str, tuple[str, ...]]) -> str:
    """[op.storm]의 depends(공용 기반 → 그에 기대는 자산들)를 시연 서버 값으로 한다. 줄이 있으면 바꾸고, 없으면 표 끝에 더한다. 표가 없으면 새로 만든다."""
    value = "{ " + ", ".join(f'{k} = [' + ", ".join(f'"{a}"' for a in v) + "]" for k, v in depends.items()) + " }"
    if not re.search(r"(?m)^\[op\.storm\]\s*$", out):
        return out.rstrip("\n") + f"\n\n[op.storm]\ndepends = {value}  # 시연 서버만(make_hub_toml.py)\n"
    m = _find(out, "op.storm")
    sect = m.group(1)
    if re.search(r"(?m)^depends\s*=", sect):
        return _set(out, "op.storm", (("depends", value),))
    body = sect.rstrip("\n")
    sect = body + f"\ndepends = {value}  # 시연 서버만(make_hub_toml.py)" + sect[len(body):]
    return out[: m.start(1)] + sect + out[m.end(1):]


BEDROCK_MODEL = "global.anthropic.claude-opus-4-6-v1"  # 이 계정에서 부를 수 있는 모델(허브 README "시연 전용: 글로벌 추론 프로필"). 꾸민 자료만 보낸다


API_MODEL, API_EFFORT = "claude-opus-5-5", "medium"  # 단계별 조사. 2026-12-16 실측과 같은 조건(plant/agents/incident/README.md 실측 4)
# 아침 점검 의견(API 파일): 우선순위 세 가지를 10줄 안으로 쓰는 짧은 일이라 effort는 low. 생각 토큰도 max_tokens에 들어가므로 상한(4000)으로
API_BRIEF_EFFORT, API_BRIEF_MAX_TOKENS, API_TIMEOUT_SEC = "low", 4000, 120
PURPOSES = ("briefing.compose", "helpdesk.reply", "incident.compose")  # 허브 hub/modules/lg/config.py PURPOSES와 같다(시험이 확인)


def build_bedrock(out: str, model_id: str = BEDROCK_MODEL) -> str:
    """단계별 조사와 아침 점검 의견만 Bedrock으로 켠 설정."""
    out = _set(out, "lg.investigate", (("enabled", "true"), ("provider", '"bedrock"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true")))
    out = _set(out, "lg", (("provider", '"bedrock"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true")))
    return _route(out, "briefing.compose", "external")


def build_api(out: str, model_id: str = API_MODEL) -> str:
    """단계별 조사와 아침 점검 의견만 Anthropic API로 켠 설정. 키는 여기 넣지 않는다(허브의 환경 변수 ANTHROPIC_API_KEY)."""
    out = _set(out, "lg.investigate", (("enabled", "true"), ("provider", '"anthropic"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true"),
                                       ("thinking", f'"{API_EFFORT}"')))
    out = _set(out, "lg", (("provider", '"anthropic"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true"),
                           ("timeout_sec", str(API_TIMEOUT_SEC))))
    out = _insert_after(out, "lg", "thinking", f'effort = "{API_BRIEF_EFFORT}"')
    out = _set(out, "lg.max_tokens", (('"briefing.compose"', str(API_BRIEF_MAX_TOKENS)),))
    return _route(out, "briefing.compose", "external")


def _find(out: str, name: str) -> re.Match:
    m = re.search(rf"(?ms)^\[{re.escape(name)}\]\s*$(.*?)(?=^\[|\Z)", out)
    if not m:
        raise SystemExit(f"hub.toml에 [{name}]가 없습니다.")
    return m


def _section(out: str, name: str) -> str:
    return _find(out, name).group(1)


def _set(out: str, name: str, values: tuple[tuple[str, str], ...]) -> str:
    """`build`가 만든 설정에서 [name] 표의 값만 바꾼다. 다른 표는 한 글자도 바꾸지 않는다. 줄이 하나가 아니면 멈춘다."""
    m = _find(out, name)
    sect = m.group(1)
    for key, value in values:
        sect, n = re.subn(rf"(?m)^{re.escape(key)}\s*=.*$", f"{key} = {value}", sect)
        if n != 1:
            raise SystemExit(f"hub.toml [{name}]에 {key} 줄이 하나가 아닙니다({n}개).")
    return out[: m.start(1)] + sect + out[m.end(1):]


def _insert_after(out: str, name: str, key: str, line: str) -> str:
    """[name] 표의 `key = …` 줄 다음에 새 줄을 넣는다(저장소 hub.toml에 없는 키). 같은 키가 이미 있으면 멈춘다."""
    m = _find(out, name)
    sect = m.group(1)
    new_key = line.split("=", 1)[0].strip()
    if re.search(rf"(?m)^{re.escape(new_key)}\s*=", sect):
        raise SystemExit(f"hub.toml [{name}]에 {new_key} 줄이 이미 있습니다.")
    sect, n = re.subn(rf"(?m)^({re.escape(key)}\s*=.*)$", lambda x: x.group(1) + "\n" + line, sect)
    if n != 1:
        raise SystemExit(f"hub.toml [{name}]에 {key} 줄이 하나가 아닙니다({n}개).")
    return out[: m.start(1)] + sect + out[m.end(1):]


def _route(out: str, purpose: str, mode: str) -> str:
    """[lg.routing]의 그 목적 줄만 바꾼다. 줄이 없으면 멈춘다(허브는 빠진 목적을 external로 본다)."""
    m = _find(out, "lg.routing")
    sect, n = re.subn(rf'(?m)^"?{re.escape(purpose)}"?\s*=\s*"\w+"', f'"{purpose}" = "{mode}"', m.group(1))
    if n != 1:
        raise SystemExit(f"hub.toml [lg.routing]에 {purpose} 줄이 하나가 아닙니다({n}개).")
    return out[: m.start(1)] + sect + out[m.end(1):]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--model-cd", default="kanana-2-3b-instruct-q8")
    ap.add_argument("--timeout-sec", type=int, default=600)
    ap.add_argument("--bedrock-out")
    ap.add_argument("--api-out")
    a = ap.parse_args()
    text = build(Path(a.src).read_text(encoding="utf-8"), a.model_cd, a.timeout_sec)
    Path(a.out).write_text(text, encoding="utf-8")
    if a.bedrock_out:
        Path(a.bedrock_out).write_text(build_bedrock(text), encoding="utf-8")
        print(f"{a.bedrock_out}: 위와 같고 [lg.investigate]와 아침 점검 의견([lg] provider, briefing.compose = external)만 "
              f"bedrock({BEDROCK_MODEL})", file=sys.stderr)
    if a.api_out:
        Path(a.api_out).write_text(build_api(text), encoding="utf-8")
        print(f"{a.api_out}: 위와 같고 [lg.investigate]만 anthropic({API_MODEL}, {API_EFFORT}), 아침 점검 의견도 anthropic"
              f"({API_MODEL}, effort {API_BRIEF_EFFORT}, max_tokens {API_BRIEF_MAX_TOKENS}, briefing.compose = external)", file=sys.stderr)
    print(f"{a.out}: [lg.local] 켬, briefing.compose·helpdesk.reply·incident.compose = local, [lg] provider = stub, [lg.investigate] 끔, "
          f"timeout_sec = {a.timeout_sec}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
