#!/usr/bin/env bash
# 시연 서버(root): 장비를 켤지 정해 runtime.env 에 적는다. deploy.sh·reseed.sh 가 compose 를 부르기 전에 부른다.
#   guard-env.sh <runtime.env> [--install]
# - 장비 줄(COMPOSE_FILE·GEAR_NET·GEAR_REPO·GEAR_TAG_*)을 다시 쓴다. 태그는 앱 이미지에 담긴 images.env(Actions 가 images.sh tags 로 쓴다)
# - --install: host-guard 를 깔고 건다(docker.service 덧붙임 포함). 그다음 늘 --after-docker 로 걸고 확인하고, 안 걸리면 장비만 멈춘다
# - 막기가 걸렸고 images.env 가 있을 때만 GEAR_ON=1(그러면 server/profiles.sh 가 COMPOSE_PROFILES 에 gear 를 넣는다). 아니면 장비 없이 뜨고, 허브는 장비의 네 문제를 저장된 기록으로 하며 수집기는 장비를 읽지 않는다
set -euo pipefail
RT=${1:?runtime.env}
G=$(cd "$(dirname "$0")" && pwd)
N=10.90
repo=$(grep -E '^APP_IMAGE=' "$RT" | tail -1 | cut -d= -f2-)
repo=${repo%:*}
sed -i -E '/^(COMPOSE_FILE|COMPOSE_PATH_SEPARATOR|COMPOSE_PROFILES|GEAR_ON|GEAR_NET|GEAR_REPO|GEAR_TAG_[A-Z]+)=/d; /^# 장비/d' "$RT"
{
	echo "# 장비(gear/guard-env.sh 가 쓴다)"
	echo "COMPOSE_PATH_SEPARATOR=:"
	echo "COMPOSE_FILE=docker-compose.yml:gear/compose.yaml"
	echo "GEAR_NET=$N"
	echo "GEAR_REPO=$repo"
	[ -f "$G/images.env" ] && grep -E '^GEAR_TAG_[A-Z]+=gear-[a-z]+-[0-9a-f]{12}$' "$G/images.env"
} >>"$RT"
if [ "${2:-}" = --install ]; then
	GEAR_NET=$N sh "$G/host-guard.sh" --install >/dev/null || echo "  [경고] host-guard 설치 실패" >&2
fi
# shellcheck disable=SC2086 # 컨테이너 id 목록
stop_gear() { ids=$(docker ps -q --filter label=gear.guard=required); [ -z "$ids" ] || docker stop -t 10 $ids >/dev/null; }
if [ ! -f "$G/images.env" ]; then
	echo "  [경고] gear/images.env 가 없다(Actions 가 장비 이미지를 올리지 않았다): 장비 없이 띄운다" >&2
	stop_gear
elif ! command -v gear-host-guard >/dev/null; then
	echo "  [경고] host-guard 가 깔려 있지 않다: 장비 없이 띄운다" >&2
	stop_gear
elif GEAR_NET=$N gear-host-guard --after-docker; then
	echo "GEAR_ON=1" >>"$RT"  # 허브가 장비의 네 문제를 실제로 하고 수집기가 장비를 읽는다(docker-compose.yml)
	echo "  [통과] host-guard(장비 대역 $N.0.0/16): 장비를 켠다"
else
	echo "  [경고] host-guard 가 걸리지 않았다: 장비를 멈추고 장비 없이 띄운다" >&2  # 멈추기는 gear-host-guard 가 했다
fi
bash "$G/../server/profiles.sh" "$RT"  # 프로필 줄은 한 곳에서 다시 계산한다(외부 AI 의 bedrock 을 지우지 않게)
