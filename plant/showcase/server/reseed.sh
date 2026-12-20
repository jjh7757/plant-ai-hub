#!/usr/bin/env bash
# 재시드(서버, root): 방문자가 바꾼 것을 모두 처음 시연 상태로 되돌린다. 로컬 실측 9분, t3.xlarge는 CPU 추론이 느려 더 걸린다.
# 1. 수집기를 먼저 멈추고 조사 체험의 장비를 되돌린 뒤(gear/acts.py reset) 상시 앱 컨테이너와 장비를 멈춘다(시드가 같은 포트로 임시 서버를 띄운다. 조치 서버는 다시 뜨면서 방문자가 건 차단이 풀린다). DB·메일함·추론 서버·Caddy는 그대로.
# 2. 복구 시험 인스턴스(mssql-rt)와 그 준비(마스터 키·restore_rt·백업 인증서 넘기기)를 켠다.
# 3. 모델 원본 받기(model-fetch: 고정 revision 목록을 다시 받고, 없는 원본 파일만 받는다).
# 4. 시드(seeder): DB reset → 짝짓기 → 새 거래 → 경보 → 백업·복구 시험 → 수집기 → 모델 반입 → 에이전트 → 아침 점검 → 대조.
# 5. 복구 시험 인스턴스를 내리고 상시 앱 컨테이너를 다시 띄운다. 띄우기 전에 날짜 파일(day.env)을 쓴다:
#    `SHOWCASE_TODAY=<시드를 시작한 날>@<같은 날>`이라 옮기는 폭이 0이고 상시 앱은 실제 날짜로 돈다(시드 자료는 2026-12-19 기준. 아침 점검은 매일 돈다).
#    예전 꼴(`2027-01-19@…`)의 day.env도 여기서 덮어쓴다.
#    시드가 실패했으면 기존 day.env를 그대로 둔다(없을 때만 오늘로 만든다). 실패한 시드의 DB는 믿을 수 없어 어느 날짜에 맞춰도 뜻이 없고,
#    다시 시드하면 그때 새로 쓰이므로, 돌고 있는 시계를 괜히 옮기지 않는다.
#    허브 작업자(hub-worker, 허브 감시 OP.WATCH를 돌린다)만 빼고 띄운 뒤, 시드가 시나리오 시각으로 남긴 기록을 실제 시각으로 잇고 나서 작업자를 띄운다:
#    백업 서비스가 재시드 표시(.reseed-chain)를 보고 체인을 한 번 도는 것을 기다리고(backupd.py 머리 주석), 허브 예약 작업 가운데 감시가 늦음으로 볼 것을
#    실제로 한 번 돌린다(boot/catch_up_jobs.py, 그 전에 수집기 보고가 실제 시각으로 들어올 때까지 최대 7분 기다린다). 그래야 재시드한 날·시각과 상관없이 첫 감시가 시드 탓 경보(전체 백업 24시간 초과, 작업 늦음)를 내지 않는다.
# 로컬 확인은 SHOWCASE_APPDIR·SHOWCASE_RUNTIME_ENV·SHOWCASE_SECRETS_ENV·SHOWCASE_BASE로 경로를 바꾼다.
set -euo pipefail
# 전체 출력은 서버 로그 파일에 남기고, 끝날 때 잡음(이미지 받기 진행) 줄을 뺀 끝부분만 내보낸다.
# SSM은 출력 앞쪽 24,000자만 돌려주므로, 그대로 두면 실패한 뒷부분이 잘린다(2026-12-12 첫 배포에서 겪음).
# 바깥 스크립트가 이미 기록 중이면(SHOWCASE_LOGGING) 같은 파일에 이어 쓴다.
LOGDIR=${SHOWCASE_LOG_DIR:-/var/log/plant-showcase}
if [ -z "${SHOWCASE_LOGGING:-}" ] && mkdir -p "$LOGDIR" 2>/dev/null && [ -w "$LOGDIR" ]; then
  export SHOWCASE_LOGGING=1
  LOG="$LOGDIR/$(basename "$0" .sh)-$(date +%Y%m%dT%H%M%S).log"
  exec 3>&1 >"$LOG" 2>&1
  trap 'rc=$?; { echo "----- 전체 기록: $LOG (잡음 줄을 뺀 끝 150줄) -----"; grep -vE "Pulling|Pull complete|Download|Extracting|Waiting|Verifying|Already exists|Digest:|Status: " "$LOG" | tail -n 150; echo "종료 코드 $rc"; } >&3; exit $rc' EXIT
fi
BASE=${SHOWCASE_BASE:-/opt/plant-showcase}
APPDIR=${SHOWCASE_APPDIR:-$BASE/app/showcase}
RUNTIME=${SHOWCASE_RUNTIME_ENV:-$BASE/runtime.env}
SECRETS_ENV=${SHOWCASE_SECRETS_ENV:-$BASE/secrets/showcase.env}
cd "$APPDIR"
# shellcheck disable=SC1091
. "$APPDIR/server/dayenv.sh"
set_compose "$RUNTIME" "$SECRETS_ENV"
APPS=(erp erp-worker pms pms-worker mes mes-worker gw gw-worker hub hub-worker hub-executor respond ops-morning helpdesk incident collector backup)

t0=$(date +%s)
echo "== 1. 상시 앱 멈춤"
"${C[@]}" stop collector >/dev/null 2>&1 || true
# 체험 직후 재시드하면 남은 장비 기록(방화벽 5분·DLP 1시간 창)이 시드한 뒤 새 경보와 저절로 열린 조사가 된다.
# 수집기를 먼저 멈추고(되돌리는 동안 새 경보를 만들지 않게) 조치 서버 안에서 네 문제를 되돌리고 기록을 새로 시작한다. 장비가 꺼졌거나 조치 서버가 없으면 지나간다
if grep -qE '^GEAR_ON=1[[:space:]]*$' "$RUNTIME" && [ -n "$("${C[@]}" ps --status running -q respond 2>/dev/null)" ]; then
  timeout 300 "${C[@]}" exec -T respond python3 /app/plant/showcase/gear/acts.py reset || echo "장비 되돌리기 실패(재시드는 계속합니다)"
fi
"${C[@]}" stop "${APPS[@]}" >/dev/null 2>&1 || true
# 조사 체험의 장비도 멈춘다(약 2.5GB. 시드의 mssql-rt·seeder 몫). 다시 켜는 것은 5단계에서 막기를 본 뒤 up이 한다
mapfile -t GEAR < <("${C[@]}" --profile gear config --services 2>/dev/null | grep '^gear-' | grep -vx gear-ns || true)
if [ ${#GEAR[@]} -gt 0 ]; then "${C[@]}" --profile gear stop "${GEAR[@]}" >/dev/null 2>&1 || true; fi
echo "== 2. DB·메일함·추론 서버, 복구 시험 인스턴스"
"${C[@]}" --profile reseed up -d --wait --wait-timeout 900 mssql mailpit llama mssql-rt
"${C[@]}" run --rm mssql-init   # 운영 DB 로그인·백업 인증서(다시 돌려도 안전). 복구 시험 준비가 이 인증서를 넘긴다
"${C[@]}" --profile reseed run --rm mssql-rt-init
echo "== 3. 모델 원본 받기"
"${C[@]}" --profile fetch run --rm model-fetch
echo "== 4. 시드"
t1=$(date +%s)
seed_day=$(kst_today)  # 시드를 시작한 날(KST)
rc=0
"${C[@]}" --profile reseed run --rm seeder || rc=$?
echo "시드 $(( ($(date +%s) - t1) / 60 ))분, 종료 코드 $rc"
echo "== 5. 복구 시험 인스턴스 내림, 상시 앱 기동"
if [ $rc = 0 ]; then
  write_day_env "$RUNTIME" "$seed_day"
elif [ ! -f "$DAY_ENV" ]; then
  write_day_env "$RUNTIME" "$seed_day"
fi
echo "  $(tail -1 "$DAY_ENV")"
set_compose "$RUNTIME" "$SECRETS_ENV"  # day.env가 새로 생겼으면 이 명령부터 읽는다
"${C[@]}" --profile reseed rm -sf mssql-rt mssql-rt-init >/dev/null 2>&1 || true
if [ "$(id -u)" = 0 ] && [ -z "${SHOWCASE_APPDIR:-}" ]; then bash "$APPDIR/gear/guard-env.sh" "$RUNTIME"; set_compose "$RUNTIME" "$SECRETS_ENV"; fi  # 장비를 켜기 전에 막기를 다시 본다(서버만)
"${C[@]}" up -d --remove-orphans --scale hub-worker=0
echo "== 5-1. 백업 서비스의 재시드 체인(실제 시각) 기다림"
MARK=/var/lib/plant/backup/.reseed-chain
t2=$(date +%s); state=wait
while [ $(( $(date +%s) - t2 )) -lt 1800 ]; do
  # 표시가 없으면 done. 백업 서비스가 아직 안 떴으면(exec 실패) 빈 값이라 계속 기다린다
  state=$("${C[@]}" exec -T backup sh -c "if [ -e $MARK ]; then echo wait; else echo done; fi" 2>/dev/null | tr -d '\r' || true)
  [ "$state" = done ] && break
  sleep 10
done
if [ "$state" = done ]; then echo "  체인 끝($(( $(date +%s) - t2 ))초)"; else echo "  체인이 30분 안에 끝나지 않았습니다(재시드는 계속합니다)"; fi
"${C[@]}" logs --no-log-prefix --tail 8 backup 2>/dev/null || true
echo "== 5-2. 허브 예약 작업 따라잡기(실제 시각)"
"${C[@]}" exec -T hub python3 /app/plant/showcase/boot/wait_up.py --timeout 180 --url http://127.0.0.1:8100/api/v1/health --url http://127.0.0.1:8200/api/v1/pms/health --url http://127.0.0.1:8300/api/v1/health --url http://127.0.0.1:8400/api/v1/health --url http://127.0.0.1:8500/api/v1/health -- /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/boot/catch_up_jobs.py || echo "  따라잡기 실패(재시드는 계속합니다)"
"${C[@]}" up -d --remove-orphans  # 허브 작업자까지
bash "$APPDIR/server/health.sh" || rc=1
echo "재시드 $(( ($(date +%s) - t0) / 60 ))분, 종료 코드 $rc"
if [ $rc = 0 ]; then date -Is > "$BASE/.seeded" 2>/dev/null || true; fi
exit $rc
