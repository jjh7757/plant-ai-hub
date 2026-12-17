#!/bin/sh
# 장비 망 다리(gear-*)에서 호스트 자신, 다른 다리·인터넷, 메타데이터(169.254.169.254)로 가는 길을 서버의 iptables 로 막는다.
# 장비 안의 방화벽·조치 서버는 NET_ADMIN 이 있어 자기 표를 지울 수 있으므로, 그것으로 풀 수 없는 층을 호스트에 하나 더 둔다.
#
#   host-guard.sh --apply     규칙을 건다(여러 번 돌려도 하나씩만 남고 맨 앞에 선다)
#   host-guard.sh --check     모두 걸려 있고 앞에 다른 규칙이 없으면 0, 아니면 1(빠진 것을 적는다)
#   host-guard.sh --remove    건 규칙을 지운다
#   host-guard.sh --after-docker  도커가 켜진 뒤: 걸고 확인하고, 안 되면 장비(표 gear.guard=required)만 멈춘다(안 되면 강제로)
#   host-guard.sh --install   이 파일과 docker.service 덧붙임(host-guard.conf)을 깔고 지금 건다(root)
#
# 환경 변수 GEAR_NET(기본 10.90): 장비 주소 앞 두 자리. 다리 이름은 compose 가 `gear-<구역>`으로 고정한다.
set -euf
N=${GEAR_NET:-10.90}
case $N in [0-9]*.[0-9]*) ;; *) echo "GEAR_NET 은 앞 두 자리(예: 10.90)" >&2; exit 2 ;; esac
case $N in *[!0-9.]* | *.*.*) echo "GEAR_NET 은 앞 두 자리(예: 10.90)" >&2; exit 2 ;; esac
IF=gear+
TAG=gear-guard

ipt() { if [ "$1" = 4 ]; then shift; iptables -w 5 "$@"; else shift; ip6tables -w 5 "$@"; fi; }

# 집안 주소 대역 안의 것만 다리를 지난다(raw: 도커의 어떤 규칙보다 먼저). 다리를 떠나 호스트로 들어오거나(INPUT) 다른 곳으로 나가는 것(DOCKER-USER)은 버린다.
# IPv6 은 쓰지 않으므로 다리에서 오가는 것을 모두 버린다.
rules() {
	cat <<-EOF
	4 raw PREROUTING raw -i $IF ! -d $N.0.0/16
	4 filter INPUT in -i $IF
	4 filter DOCKER-USER out -i $IF ! -o $IF
	4 filter DOCKER-USER into ! -i $IF -o $IF
	6 raw PREROUTING raw6 -i $IF
	6 filter INPUT in6 -i $IF
	6 filter DOCKER-USER out6 -i $IF
	6 filter DOCKER-USER into6 -o $IF
	EOF
}

v6_off() { [ "$(cat /proc/sys/net/ipv6/conf/all/disable_ipv6 2>/dev/null || echo 0)" = 1 ]; }
has6() { command -v ip6tables >/dev/null 2>&1 && ip6tables -w 5 -t filter -S INPUT >/dev/null 2>&1; }

# 사슬 안 규칙들 가운데 이 표시가 붙은 줄의 순번(1부터)
where() { ipt "$1" -t "$2" -S "$3" | grep '^-A ' | awk -v c="$TAG-$4" '{for (i = 1; i < NF; i++) if ($i == "--comment" && $(i + 1) == c) print NR}'; }

apply_one() {
	fam=$1 t=$2 ch=$3 id=$4; shift 4
	ipt "$fam" -t "$t" -S "$ch" >/dev/null 2>&1 || ipt "$fam" -t "$t" -N "$ch"  # DOCKER-USER 는 도커보다 먼저 만들어 둔다(도커는 있는 사슬을 비우지 않는다)
	ipt "$fam" -t "$t" -I "$ch" 1 "$@" -m comment --comment "$TAG-$id" -j DROP  # 새 것을 먼저 맨 앞에 넣고 옛 것을 지운다: 빈틈이 없다
	for n in $(where "$fam" "$t" "$ch" "$id" | sed 1d | sort -rn); do ipt "$fam" -t "$t" -D "$ch" "$n"; done
}

check_one() {
	fam=$1 t=$2 ch=$3 id=$4; shift 4
	first=$(where "$fam" "$t" "$ch" "$id" | head -1)
	[ -n "$first" ] || { echo "없음: IPv$fam $t $ch $TAG-$id"; return 1; }
	# 앞에 다른 규칙(받아들이는 것)이 끼면 소용없다. 앞의 줄은 모두 이 스크립트의 것이어야 한다
	ipt "$fam" -t "$t" -S "$ch" | grep '^-A ' | head -n "$first" | grep -qv -- "--comment $TAG-" && { echo "앞에 다른 규칙: IPv$fam $t $ch $TAG-$id"; return 1; }
	return 0
}

each() {
	rules | {
		bad=0
		while read -r fam t ch id spec; do
			if [ "$fam" = 6 ] && ! has6; then
				v6_off || { echo "ip6tables 가 없고 IPv6 도 켜져 있음"; bad=1; }
				continue
			fi
			# shellcheck disable=SC2086 # spec 은 위 rules 의 고정 낱말들이다
			"$1" $fam $t $ch $id $spec || bad=1
		done
		exit $bad
	}
}

case ${1:-} in
--apply)
	each apply_one
	each check_one >/dev/null || { each check_one; exit 1; }
	echo "걸었다: 다리 $IF, 장비 대역 $N.0.0/16"
	;;
--check)
	rc=0
	each check_one || rc=1
	# 도커가 FORWARD 맨 앞에서 DOCKER-USER 로 보내야 위 규칙이 먼저 본다(도커가 iptables 방식일 때. nftables 방식이면 여기서 걸린다)
	[ "$(iptables -w 5 -S FORWARD | grep '^-A ' | head -1)" = "-A FORWARD -j DOCKER-USER" ] || { echo "FORWARD 맨 앞이 DOCKER-USER 가 아님"; rc=1; }
	exit $rc
	;;
--remove)
	for fam in 4 6; do
		[ "$fam" = 6 ] && ! has6 && continue
		for t in raw filter; do
			for ch in PREROUTING INPUT DOCKER-USER; do
				ipt $fam -t $t -S $ch 2>/dev/null | grep -- "--comment $TAG-" | sed 's/^-A/-D/' | while read -r line; do
					# shellcheck disable=SC2086 # 이 스크립트가 넣은 줄이라 따옴표가 없다
					ipt $fam -t $t $line
				done
			done
		done
	done
	echo "지웠다"
	;;
--after-docker)
	# 도커가 켜진 뒤(docker.service 의 ExecStartPost). 막기가 걸려 있지 않으면 장비만 멈춘다. 도커와 다른 서비스는 그대로 둔다
	sh "$0" --apply >/dev/null 2>&1 || true
	sh "$0" --check && exit 0
	ids=$(docker ps -q --filter label=gear.guard=required) || { echo "gear-host-guard: 막기가 걸리지 않았는데 장비 목록을 읽지 못했다. 장비가 막기 없이 돌 수 있다" >&2; exit 1; }
	[ -z "$ids" ] && { echo "gear-host-guard: 막기가 걸리지 않았다. 도는 장비는 없다" >&2; exit 1; }
	echo "gear-host-guard: 막기가 걸리지 않아 장비를 멈춘다: $(echo $ids | wc -w)개" >&2
	# shellcheck disable=SC2086 # 컨테이너 id 목록
	docker stop -t 10 $ids >/dev/null 2>&1 && exit 1
	echo "gear-host-guard: 장비 멈추기에 실패해 강제로 끈다" >&2
	# shellcheck disable=SC2086
	docker kill $ids >/dev/null 2>&1 || true
	left=$(docker ps -q --filter label=gear.guard=required)
	[ -z "$left" ] && { echo "gear-host-guard: 장비를 강제로 껐다" >&2; exit 1; }
	echo "gear-host-guard: 장비를 끄지 못했다. 막기 없이 도는 장비 $(echo $left | wc -w)개, 손으로 끌 것: docker kill \$(docker ps -q --filter label=gear.guard=required)" >&2
	exit 1
	;;
--install)
	here=$(dirname "$0")
	install -m 0755 "$0" /usr/local/sbin/gear-host-guard
	install -d /etc/systemd/system/docker.service.d
	sed "s/@GEAR_NET@/$N/" "$here/host-guard.conf" >/etc/systemd/system/docker.service.d/gear-host-guard.conf
	chmod 0644 /etc/systemd/system/docker.service.d/gear-host-guard.conf
	systemctl daemon-reload
	/usr/local/sbin/gear-host-guard --apply
	;;
*)
	echo "쓰는 법: $0 --apply | --check | --remove | --after-docker | --install" >&2
	exit 2
	;;
esac
