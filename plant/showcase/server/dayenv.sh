# 시연 날짜 기준일 파일($BASE/day.env)과 docker compose 명령 만들기. 다른 server/*.sh가 `.`로 읽는다(BASE가 먼저 정해져 있어야 한다).
#
# day.env는 한 줄 `SHOWCASE_TODAY=<날>@<같은 날>`이다(비밀 아님, 꼴은 "시연 날짜@실제 기준일"). 두 날이 같아 날짜를 옮기는 폭이 0이므로
# 상시 앱의 `*_DEMO_TODAY`가 이 값을 받아도 실제 날짜로 돈다(2026-12-19부터. 그 전에는 `2027-01-19@<재시드한 날>`로 시연 날짜를 옮겼다).
# 파일이 없으면 compose 기본값(`2026-12-19`, @ 없음)이 뜬 날을 그 날짜로 옮기므로, 서버에서는 늘 이 파일을 둔다.
# compose를 부르는 곳은 모두 set_compose로 명령을 만든다: 한 곳이라도 이 파일을 빼면 그 명령이 컨테이너를 다시 만들 때 날짜가 기본값으로 돌아간다.
DAY_ENV=${SHOWCASE_DAY_ENV:-$BASE/day.env}

# C 배열에 `docker compose --env-file <runtime> --env-file <비밀값> [--env-file day.env]`를 만든다. day.env는 있을 때만 넣는다.
set_compose() {
  C=(docker compose --env-file "$1" --env-file "$2")
  if [ -f "$DAY_ENV" ]; then C+=(--env-file "$DAY_ENV"); fi
}

# write_day_env <runtime.env> <실제 KST 날짜 YYYY-MM-DD>: day.env를 통째로 바꿔 쓴다(임시 파일 → mv). 옮기는 폭 0(`날@같은 날`).
# 첫 인자(runtime.env)는 부르는 쪽과의 약속으로 받기만 한다. 시드의 시연 날짜(SHOWCASE_DAY)는 상시 앱 날짜에 쓰지 않는다.
write_day_env() {
  local tmp; tmp=$(mktemp "$DAY_ENV.XXXX")
  printf '%s\n' "# reseed.sh·deploy.sh가 쓴다(비밀 아님). 날@같은 날 = 옮기는 폭 0: 상시 앱은 실제 날짜로 돈다" "SHOWCASE_TODAY=$2@$2" > "$tmp"
  chmod 0644 "$tmp"; mv -f "$tmp" "$DAY_ENV"
}

kst_today() { TZ=Asia/Seoul date +%F; }
