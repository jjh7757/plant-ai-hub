# 시연 날짜 기준일 파일($BASE/day.env)과 docker compose 명령 만들기. 다른 server/*.sh가 `.`로 읽는다(BASE가 먼저 정해져 있어야 한다).
#
# day.env는 한 줄 `SHOWCASE_TODAY=<시연 날짜>@<실제(KST) 기준일>`이다(비밀 아님). 상시 앱의 `*_DEMO_TODAY`가 이 값을 받아,
# 컨테이너를 몇 번 다시 띄워도 같은 실제 날짜에는 같은 시연 날짜가 나오고 실제 하루마다 시연 날짜도 하루씩 넘어간다.
# compose를 부르는 곳은 모두 set_compose로 명령을 만든다: 한 곳이라도 이 파일을 빼면 그 명령이 컨테이너를 다시 만들 때 날짜가 기본값으로 돌아간다.
DAY_ENV=${SHOWCASE_DAY_ENV:-$BASE/day.env}

# C 배열에 `docker compose --env-file <runtime> --env-file <비밀값> [--env-file day.env]`를 만든다. day.env는 있을 때만 넣는다.
set_compose() {
  C=(docker compose --env-file "$1" --env-file "$2")
  if [ -f "$DAY_ENV" ]; then C+=(--env-file "$DAY_ENV"); fi
}

# 시연 날짜(시드의 기준 날짜). 환경 변수 SHOWCASE_DAY, 없으면 runtime.env, 없으면 2027-01-19(compose의 기본값과 같다).
showcase_day() {
  local d=${SHOWCASE_DAY:-}
  if [ -z "$d" ] && [ -r "${1:-}" ]; then d=$(grep -E '^SHOWCASE_DAY=' "$1" | tail -1 | cut -d= -f2- | tr -d "'\"\r" || true); fi
  echo "${d:-2027-01-19}"
}

# write_day_env <runtime.env> <실제 KST 기준일 YYYY-MM-DD>: day.env를 통째로 바꿔 쓴다(임시 파일 → mv).
write_day_env() {
  local tmp; tmp=$(mktemp "$DAY_ENV.XXXX")
  printf '%s\n' "# reseed.sh·deploy.sh가 쓴다(비밀 아님). 시연 날짜@실제 기준일: 실제 하루마다 시연 날짜도 하루씩 넘어간다" "SHOWCASE_TODAY=$(showcase_day "$1")@$2" > "$tmp"
  chmod 0644 "$tmp"; mv -f "$tmp" "$DAY_ENV"
}

kst_today() { TZ=Asia/Seoul date +%F; }
