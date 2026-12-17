#!/usr/bin/env bash
# 배포·재시드 뒤 확인(서버, root). 파드 안 다섯 시스템·메일함 health를 Caddy 컨테이너에서 보고(실패면 종료 코드 1),
# 바깥 주소(<하위 도메인>)는 이 서버의 Caddy로 돌려 본다(DNS·인증서가 아직이면 000, 경고만).
# 로컬 확인은 SHOWCASE_APPDIR·SHOWCASE_RUNTIME_ENV·SHOWCASE_SECRETS_ENV로 경로를 바꾼다.
set -uo pipefail
BASE=${SHOWCASE_BASE:-/opt/plant-showcase}
APPDIR=${SHOWCASE_APPDIR:-$BASE/app/showcase}
RUNTIME=${SHOWCASE_RUNTIME_ENV:-$BASE/runtime.env}
SECRETS_ENV=${SHOWCASE_SECRETS_ENV:-$BASE/secrets/showcase.env}
val() { grep -E "^$1=" "$RUNTIME" | tail -1 | cut -d= -f2- | tr -d "'\"\r"; }
DOMAIN=$(val SHOWCASE_DOMAIN)
SCHEME=$(val SHOWCASE_SCHEME); SCHEME=${SCHEME:-https}
if [ "$SCHEME" = https ]; then PORT=$(val SHOWCASE_HTTPS_PORT); PORT=${PORT:-443}; else PORT=$(val SHOWCASE_HTTP_PORT); PORT=${PORT:-80}; fi
cd "$APPDIR"
# shellcheck disable=SC1091
. "$APPDIR/server/dayenv.sh"
set_compose "$RUNTIME" "$SECRETS_ENV"

fail=0
declare -A H=([erp]="8100/api/v1/health" [pms]="8200/api/v1/pms/health" [mes]="8300/api/v1/health"
              [gw]="8400/api/v1/health" [hub]="8500/api/v1/health" [mail]="8025/readyz")
for s in erp pms mes gw hub mail; do
  ok=0
  for _ in $(seq 1 60); do
    if "${C[@]}" exec -T caddy wget -q -O /dev/null "http://pod:${H[$s]}" 2>/dev/null; then ok=1; break; fi
    sleep 3
  done
  if [ $ok = 1 ]; then echo "  [통과] 파드 안 $s"; else echo "  [실패] 파드 안 $s (http://pod:${H[$s]})"; fail=1; fi
done
if [ "$(val APPLOG_FS)" = none ]; then  # 서버: 로그 볼륨(조사 체험 disklog)이 루프로 붙어 있어야 한다. 로컬은 tmpfs라 건너뛴다
  dev=$(val APPLOG_DEV)
  if mountpoint -q "$dev"; then echo "  [통과] 로그 볼륨 $dev"; else echo "  [실패] 로그 볼륨 $dev이 붙어 있지 않습니다"; fail=1; fi
fi
prof=",$(val COMPOSE_PROFILES),"  # 프로필 줄은 server/profiles.sh 가 GEAR_ON·HUB_HTTPS_PROXY 로 계산한다. 어긋나면 그 장치가 뜨지 않는다
if [ -n "$(val HUB_HTTPS_PROXY)" ]; then  # 외부 AI 방식(api·bedrock): 허브가 중계를 거쳐야 단계별 조사가 돈다
  if [[ "$prof" != *,bedrock,* ]]; then echo "  [실패] 외부 AI 방식인데 COMPOSE_PROFILES($(val COMPOSE_PROFILES))에 bedrock이 없습니다"; fail=1
  elif [ -n "$("${C[@]}" ps --status running -q bedrock-proxy 2>/dev/null)" ]; then echo "  [통과] 외부 AI 중계(bedrock-proxy)"
  else echo "  [실패] 외부 AI 방식인데 중계(bedrock-proxy)가 떠 있지 않습니다"; fail=1; fi
fi
if [ "$(val GEAR_ON)" = 1 ] && [[ "$prof" != *,gear,* ]]; then
  echo "  [실패] 장비를 켰는데(GEAR_ON=1) COMPOSE_PROFILES($(val COMPOSE_PROFILES))에 gear가 없어 장비가 뜨지 않습니다"; fail=1
elif [ "$(val GEAR_ON)" = 1 ]; then  # 조사 체험의 장비
  if [ "$(val APPLOG_FS)" = none ]; then  # 서버만: 호스트의 막기(로컬은 이 PC에 걸지 않는다)
    if gear-host-guard --check >/dev/null 2>&1; then echo "  [통과] host-guard"; else echo "  [실패] host-guard가 걸려 있지 않습니다(gear-host-guard --check)"; fail=1; fi
  fi
  ok=0
  for _ in $(seq 1 40); do  # 상자는 5초마다 프로그램 목록을 쓴다. 갓 다시 만든 장비는 1~2분 걸린다
    n=$("${C[@]}" exec -T respond sh -c 'find /run/gear-out/*/top.txt -mmin -1 2>/dev/null | wc -l' 2>/dev/null | tr -d '\r ')
    [ "${n:-0}" -ge 13 ] && { ok=1; break; }
    sleep 3
  done
  if [ $ok = 1 ]; then echo "  [통과] 장비 상자 13개"; else echo "  [실패] 장비 상자 중 살아 있는 것 ${n:-0}/13"; fail=1; fi
  # 장비에서 바깥(클라우드 메타데이터·인터넷)으로 나가지 못해야 한다. 막힘을 믿으려면 먼저 같은 방법으로 망 안(메일 중계 587, 방화벽 규칙 F21)에 닿아야 한다
  N=$(val GEAR_NET); N=${N:-10.90}
  tcp() { "${C[@]}" exec -T gear-pc python3 -c 'import socket,sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 4).close()' "$1" "$2" >/dev/null 2>&1; }
  in=0; for _ in $(seq 1 30); do tcp "$N.40.25" 587 && { in=1; break; }; sleep 3; done  # 메일 중계는 장비 가운데 늦게 뜬다(DLP·DB 를 기다린다)
  if [ $in = 0 ]; then echo "  [실패] 장비(pc)에서 망 안의 메일 중계($N.40.25:587)에 닿지 않아 바깥 차단을 확인할 수 없습니다"; fail=1
  else
    echo "  [통과] 장비(pc)에서 망 안의 메일 중계에 닿음"
    for to in "169.254.169.254 80" "1.1.1.1 80" "1.1.1.1 443"; do
      # shellcheck disable=SC2086 # 주소와 포트
      if tcp $to; then echo "  [실패] 장비(pc)에서 $to 에 닿습니다(막기가 뚫림)"; fail=1; else echo "  [통과] 장비(pc)에서 $to 막힘"; fi
    done
  fi
fi
for sub in "" erp. pms. mes. gw. hub. mail.; do
  host="${sub}${DOMAIN}"
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$host:$PORT:127.0.0.1" "$SCHEME://$host:$PORT/" || true)
  echo "  [바깥] $SCHEME://$host:$PORT/ → ${code:-연결 실패}(DNS·인증서 전이면 000)"
done
exit $fail
