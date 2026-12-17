#!/usr/bin/env bash
# 옛 판의 작은 실습망을 지운다(장비를 합치기 전 판에서 처음 올릴 때 한 번). deploy.sh 가 compose up 전에 부른다.
#   drop-old-lab.sh <compose 프로젝트 이름>
# `up --remove-orphans`는 컨테이너만 지우고 망은 남긴다. 옛 망 lab-outside·lab-dmz·lab-vdi·lab-server 가 장비 망(gear-*)과 같은 대역이라
# 남아 있으면 새 망을 만들지 못한다(Pool overlaps). 이 프로젝트의 그 네 망과, 거기 붙은 이 프로젝트의 respond·lab-* 컨테이너만 지운다.
# 없으면 아무것도 하지 않는다. 다른 프로젝트나 다른 이름의 컨테이너가 붙어 있으면 지우지 않고 멈춘다.
set -euo pipefail
P=${1:?프로젝트 이름}
for key in lab-outside lab-dmz lab-vdi lab-server; do
	net=$(docker network ls -q --filter "label=com.docker.compose.project=$P" --filter "label=com.docker.compose.network=$key")
	[ -n "$net" ] || continue
	ours=()
	for c in $(docker network inspect -f '{{range $id, $_ := .Containers}}{{$id}} {{end}}' "$net"); do  # 먼저 모두 본다: 하나라도 모르는 것이면 아무것도 지우지 않는다
		proj=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$c")
		svc=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$c")
		case "$proj:$svc" in
		"$P:respond" | "$P:lab-"*) ours+=("$c") ;;
		*) echo "옛 실습망 $key 에 모르는 컨테이너가 붙어 있다($proj/$svc). 지우지 않고 멈춘다" >&2; exit 1 ;;
		esac
	done
	for c in ${ours[@]+"${ours[@]}"}; do echo "  옛 실습망 컨테이너 지움: $c"; docker rm -f "$c" >/dev/null; done
	echo "  옛 실습망 지움: $key"
	docker network rm "$net" >/dev/null
done
