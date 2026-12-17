#!/usr/bin/env bash
# runtime.env 의 COMPOSE_PROFILES 를 그 파일에 적힌 사실만 보고 다시 계산해 한 줄로 쓴다. 이 줄은 여기서만 쓴다.
#   profiles.sh <runtime.env>
# gear/guard-env.sh(장비)와 llm.sh write-env(외부 AI)가 자기 줄을 쓴 뒤 부른다. 둘이 이 줄을 따로 쓰면 나중 것이 앞의 것을 지운다
# (2026-12-17 배포: llm.sh 가 gear 를 지워 장비가 뜨지 않았고, 재시드는 거꾸로 bedrock 을 지워 중계가 빠진다). 어느 순서로 몇 번 불러도 결과가 같다.
#   GEAR_ON=1 → gear, HUB_HTTPS_PROXY(외부 AI 방식 api·bedrock 에서 llm.sh 가 쓴다. 중계 bedrock-proxy 를 거친다) → bedrock, 둘 다 → gear,bedrock, 없으면 줄 없음
set -euo pipefail
RT=${1:?runtime.env}
val() { { grep -E "^$1=" "$RT" || true; } | tail -1 | cut -d= -f2- | tr -d "'\"\r"; }
p=()
if [ "$(val GEAR_ON)" = 1 ]; then p+=(gear); fi
if [ -n "$(val HUB_HTTPS_PROXY)" ]; then p+=(bedrock); fi
tmp=$(mktemp "$RT.XXXX")
grep -vE '^COMPOSE_PROFILES=' "$RT" > "$tmp" || true
if [ ${#p[@]} -gt 0 ]; then (IFS=,; echo "COMPOSE_PROFILES=${p[*]}") >> "$tmp"; fi
chmod --reference="$RT" "$tmp"; mv -f "$tmp" "$RT"
