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
for sub in "" erp. pms. mes. gw. hub. mail.; do
  host="${sub}${DOMAIN}"
if [ "$(val APPLOG_FS)" = none ]; then  # 서버: 로그 볼륨(조사 체험 disklog)이 루프로 붙어 있어야 한다. 로컬은 tmpfs라 건너뛴다
  dev=$(val APPLOG_DEV)
  if mountpoint -q "$dev"; then echo "  [통과] 로그 볼륨 $dev"; else echo "  [실패] 로그 볼륨 $dev이 붙어 있지 않습니다"; fail=1; fi
fi
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$host:$PORT:127.0.0.1" "$SCHEME://$host:$PORT/" || true)
  echo "  [바깥] $SCHEME://$host:$PORT/ → ${code:-연결 실패}(DNS·인증서 전이면 000)"
done
exit $fail
