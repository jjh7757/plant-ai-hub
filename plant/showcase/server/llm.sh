#!/usr/bin/env bash
# 경보 조사 모델 바꾸기(서버, root). 기본은 사내 모델(local)이고, 원할 때만 Bedrock으로 켰다가 되돌린다. README "Bedrock 켜고 끄기".
#
#   llm.sh status    지금 방식, 중계·자격 증명 상태
#   llm.sh bedrock   단계별 조사만 Bedrock으로(중계와 임시 자격 증명을 준비하고 허브를 다시 띄운다). 준비가 안 되면 사내 모델로 되돌린다
#   llm.sh local     사내 모델만(중계를 내리고 자격 증명을 지운다)
#   llm.sh check     Bedrock에 아주 짧은 질문 하나(요금이 조금 난다)
#   llm.sh refresh   임시 자격 증명 새로 받기(systemd 타이머가 15분마다)
#   llm.sh write-env runtime.env에 지금 방식 적기(deploy.sh가 부른다)
#
# 헬프데스크·아침 점검·조사 요약은 어느 쪽이든 사내 모델이다(방문자가 부르는 것은 Bedrock으로 가지 않는다).
set -euo pipefail
BASE=${SHOWCASE_BASE:-/opt/plant-showcase}
APPDIR=${SHOWCASE_APPDIR:-$BASE/app/showcase}
RUNTIME=${SHOWCASE_RUNTIME_ENV:-$BASE/runtime.env}
SECRETS_ENV=${SHOWCASE_SECRETS_ENV:-$BASE/secrets/showcase.env}
MODE_FILE="$BASE/llm-mode"
CREDS="$BASE/bedrock-creds"
ROLE=plant-showcase-bedrock
UNIT=plant-showcase-bedrock-creds
HUBS=(hub hub-worker hub-executor)
REGION=ap-northeast-2

mode() { local m; m=$(cat "$MODE_FILE" 2>/dev/null || true); [ "$m" = bedrock ] && echo bedrock || echo local; }
dc() { (cd "$APPDIR" && docker compose --env-file "$RUNTIME" --env-file "$SECRETS_ENV" "$@"); }

write_env() {  # 방식에 따라 달라지는 줄만 바꿔 쓴다(나머지는 deploy.sh가 쓴 그대로)
  local tmp; tmp=$(mktemp "$RUNTIME.XXXX")
  grep -vE '^(HUB_TOML_NAME|HUB_HTTPS_PROXY|BEDROCK_CRED_DIR|COMPOSE_PROFILES)=' "$RUNTIME" > "$tmp" || true
  echo "BEDROCK_CRED_DIR=$CREDS" >> "$tmp"
  if [ "$(mode)" = bedrock ]; then
    printf '%s\n' "HUB_TOML_NAME=hub.bedrock.toml" "HUB_HTTPS_PROXY=http://bedrock-proxy:3128" "COMPOSE_PROFILES=bedrock" >> "$tmp"
  fi
  chmod 0644 "$tmp"; mv "$tmp" "$RUNTIME"
  install -d -m 0500 -o 10500 -g 10500 "$CREDS"  # 앱 계정(10500)만 읽는다
}

refresh() {  # 값은 화면·기록에 내지 않는다
  local acct tmp
  install -d -m 0500 -o 10500 -g 10500 "$CREDS"
  acct=$(aws sts get-caller-identity --query Account --output text)
  tmp=$(mktemp "$CREDS/.creds.XXXX")
  if ! aws sts assume-role --region "$REGION" --role-arn "arn:aws:iam::$acct:role/$ROLE" --role-session-name showcase-hub --duration-seconds 3600 \
        --query Credentials --output json | python3 -c 'import json,sys; print(json.dumps({"Version": 1, **json.load(sys.stdin)}))' 2>/dev/null > "$tmp"; then
    rm -f "$tmp"
    echo "역할 $ROLE 의 자격 증명을 받지 못했습니다(경계 정책 갱신과 up을 먼저 하십시오, README)." >&2
    return 1
  fi
  chown 10500:10500 "$tmp"; chmod 0400 "$tmp"; mv -f "$tmp" "$CREDS/creds.json"
}

timer_on() {
  cat > "/etc/systemd/system/$UNIT.service" <<UNITFILE
[Unit]
Description=plant showcase: Bedrock temporary credentials for the hub
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/bin/bash $APPDIR/server/llm.sh refresh
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
UNITFILE
  cat > "/etc/systemd/system/$UNIT.timer" <<UNITFILE
[Unit]
Description=plant showcase: refresh Bedrock credentials every 15 minutes
[Timer]
OnBootSec=20s
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
UNITFILE
  systemctl daemon-reload
  systemctl enable "$UNIT.timer" >/dev/null 2>&1
  systemctl restart "$UNIT.timer"
  systemctl start "$UNIT.service"
}

timer_off() {
  systemctl disable --now "$UNIT.timer" >/dev/null 2>&1 || true
  rm -f "/etc/systemd/system/$UNIT.timer" "/etc/systemd/system/$UNIT.service"
  systemctl daemon-reload
}

hub_ok() {
  for _ in $(seq 1 60); do
    dc exec -T caddy wget -q -O /dev/null http://pod:8500/api/v1/health 2>/dev/null && return 0
    sleep 2
  done
  echo "허브가 2분 안에 뜨지 않았습니다." >&2
  return 1
}

route_ok() {  # 허브 자리에서 중계를 거쳐 Bedrock 주소까지 TLS가 되는지만 본다(모델을 부르지 않는다, 요금 없음)
  dc exec -T hub /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/bedrock/check.py route
}

to_local() {
  echo local > "$MODE_FILE"
  write_env
  dc up -d --no-deps "${HUBS[@]}"
  dc --profile bedrock rm -sf bedrock-proxy >/dev/null 2>&1 || true
  timer_off
  rm -f "$CREDS"/creds.json "$CREDS"/.creds.*
  hub_ok
}

to_bedrock() {  # 어느 단계든 실패하면 실패를 돌려준다(부르는 쪽이 되돌린다). `if`·`||` 안에서는 set -e가 듣지 않아 &&로 잇는다
  refresh && timer_on \
    && echo bedrock > "$MODE_FILE" && write_env \
    && dc up -d --no-deps --wait --wait-timeout 60 bedrock-proxy \
    && dc up -d --no-deps "${HUBS[@]}" && hub_ok && route_ok
}

case "${1:-status}" in
  bedrock)
    if to_bedrock; then
      echo "경보의 단계별 조사: Bedrock(호출마다 요금). 되돌리기: llm.sh local"
    else
      echo "Bedrock을 켜지 못해 사내 모델로 되돌립니다." >&2
      to_local
      exit 1
    fi ;;
  local) to_local; echo "경보 조사: 사내 모델만(외부로 나가는 길 없음)" ;;
  check)
    [ "$(mode)" = bedrock ] || { echo "지금은 사내 모델 방식입니다. 먼저 llm.sh bedrock" >&2; exit 1; }
    dc exec -T hub /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/bedrock/check.py call ;;
  status)
    echo "방식: $(mode)"
    dc --profile bedrock ps --format 'table {{.Service}}\t{{.Status}}' hub bedrock-proxy
    if [ -f "$CREDS/creds.json" ]; then
      python3 -c 'import json,sys; print("임시 자격 증명 만료(UTC):", json.load(open(sys.argv[1]))["Expiration"])' "$CREDS/creds.json"
    else echo "임시 자격 증명: 없음"; fi ;;
  refresh) refresh ;;
  write-env) write_env ;;
  *) echo "사용: llm.sh status | bedrock | local | check" >&2; exit 2 ;;
esac
