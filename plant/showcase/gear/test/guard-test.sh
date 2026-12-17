#!/bin/bash
# host-guard.sh 를 서버 대신 망이 없는 컨테이너 묶음 안에서 시험한다. 호스트·Docker Desktop VM 의 규칙은 건드리지 않는다.
#   gg-host : 서버 흉내(다리 gear-vdi·gear-server·pod-br, 바깥 쪽 uplink 192.0.2.1). host-guard.sh 를 여기서 돌린다
#   gg-c1   : 데스크톱(10.92.20.11, gear-vdi). NET_ADMIN 이 있는 장비가 경로를 꾸며 호스트로 보내는 것을 흉내 낸다
#   gg-fw   : 장비 방화벽(.254 두 다리 + 파드 망 172.30.0.2), gg-c2: 업무 서버(10.92.40.11), gg-hub: 파드의 허브(172.30.0.3)
#   gg-out  : 바깥(192.0.2.50 + 8.8.8.8·169.254.169.254·10.92.99.99 를 자기 주소로)
# 모두 --network none, 권한은 NET_ADMIN 하나. 서로 PID 이름공간만 나눠 veth 를 옮긴다.
#   bash gear/test/guard-test.sh      (끝나면 컨테이너를 지운다)
set -u
export MSYS_NO_PATHCONV=1
HERE=$(cd "$(dirname "$0")/.." && { pwd -W 2>/dev/null || pwd; })  # Git Bash 에서는 docker 가 알아듣는 C:/ 꼴
IMG=gear-guardtest:test
N=10.92
fail=0
ok() { printf '  %-58s %s\n' "$1" "$2"; }
x() { docker exec "$@"; }

docker build -q -t $IMG -f "$HERE/test/guard.Dockerfile" "$HERE/test" >/dev/null || exit 1
docker rm -f gg-host gg-c1 gg-c2 gg-fw gg-hub gg-out >/dev/null 2>&1
common=(--network none --cap-drop ALL --cap-add NET_ADMIN --security-opt no-new-privileges --memory 32m)
# rp_filter 를 끈다: 켜져 있으면(Ubuntu 기본 2) 주소 없는 다리로 들어온 것을 커널이 경로에서 버려 규칙 없이도 막힌다. 가장 나쁜 경우로 잰다
docker run -d --name gg-host "${common[@]}" -e ROLE=host \
	--sysctl net.ipv4.ip_forward=1 --sysctl net.ipv4.conf.all.rp_filter=0 --sysctl net.ipv4.conf.default.rp_filter=0 \
	--sysctl net.ipv6.conf.all.disable_ipv6=0 --sysctl net.ipv6.conf.default.disable_ipv6=0 \
	--sysctl net.bridge.bridge-nf-call-iptables=1 --sysctl net.bridge.bridge-nf-call-ip6tables=1 \
	-v "$HERE/host-guard.sh:/gear/host-guard.sh:ro" $IMG sleep infinity >/dev/null || exit 1
for r in c1 c2 fw hub out; do
	extra=()
	[ $r = fw ] && extra=(--sysctl net.ipv4.ip_forward=1)
	docker run -d --name gg-$r "${common[@]}" --pid container:gg-host -e ROLE=$r --sysctl net.ipv6.conf.all.disable_ipv6=0 "${extra[@]}" $IMG sleep infinity >/dev/null || exit 1
done
x gg-host sh -c 'cat /proc/sys/net/bridge/bridge-nf-call-iptables' | grep -q 1 && echo "다리 넘는 패킷도 iptables 를 지난다(br_netfilter 켜짐, 도커와 같다)"
echo "iptables: $(x gg-host iptables -V)"

# 서버의 다리와 장비를 꾸민다
x gg-host sh -ec '
pid() { for p in /proc/[0-9]*; do tr "\0" "\n" < $p/environ 2>/dev/null | grep -qx "ROLE=$1" && { echo ${p#/proc/}; return; }; done; }
for b in gear-vdi gear-server pod-br uplink; do ip link add $b type bridge; ip link set $b up; done
ip addr add 192.0.2.1/24 dev uplink; ip route add default via 192.0.2.50
leg() { ip link add h-$2 type veth peer name $2; ip link set h-$2 master $1 up; ip link set $2 netns $(pid $3); }
leg gear-vdi c1e c1; leg gear-server c2e c2; leg gear-vdi fwv fw; leg gear-server fws fw; leg pod-br fwp fw; leg pod-br hube hub; leg uplink oute out
iptables -N DOCKER-USER; iptables -A FORWARD -j DOCKER-USER; ip6tables -N DOCKER-USER; ip6tables -A FORWARD -j DOCKER-USER  # 도커가 하는 것
'
x gg-c1 sh -ec "ip link set c1e name eth0; ip addr add $N.20.11/24 dev eth0; ip link set eth0 up; ip route add default via $N.20.254"
x gg-c2 sh -ec "ip link set c2e name eth0; ip addr add $N.40.11/24 dev eth0; ip link set eth0 up; ip route add default via $N.40.254"
x gg-fw sh -ec "ip addr add $N.20.254/24 dev fwv; ip addr add $N.40.254/24 dev fws; ip addr add 172.30.0.2/24 dev fwp; for i in fwv fws fwp; do ip link set \$i up; done"
x gg-hub sh -ec "ip addr add 172.30.0.3/24 dev hube; ip link set hube up"
x gg-out sh -ec "ip addr add 192.0.2.50/24 dev oute; ip link set oute up; for a in 8.8.8.8 169.254.169.254 $N.99.99; do ip addr add \$a/32 dev lo; done; ip route add $N.0.0/16 via 192.0.2.1"
sleep 3  # 링크 로컬 주소가 붙기를 기다린다

# 받는 쪽: 받은 표시를 파일에 쌓는다
x -d gg-c2 socat TCP-LISTEN:80,fork,reuseaddr SYSTEM:'echo ok'
x -d gg-fw socat TCP-LISTEN:8700,fork,reuseaddr SYSTEM:'echo ok'
x -d gg-fw socat TCP-LISTEN:53,fork,reuseaddr SYSTEM:'echo ok'
x -d gg-host sh -c 'socat -u UDP4-RECV:9999 STDOUT >> /tmp/got'
x -d gg-host sh -c 'socat -u UDP6-RECV:9998 STDOUT >> /tmp/got6'
x -d gg-out sh -c 'socat -u UDP4-RECV:5000 STDOUT >> /tmp/got'
x -d gg-c1 sh -c 'socat -u UDP4-RECV:5001 STDOUT >> /tmp/got'
sleep 1
BRMAC=$(x gg-host cat /sys/class/net/gear-vdi/address)
LL6=$(x gg-host ip -6 addr show dev gear-vdi scope link | awk '/inet6/{sub("/.*","",$2); print $2}')

tcp() { x "$1" socat -T2 - TCP:$2,connect-timeout=2 </dev/null 2>/dev/null | grep -q ok && echo 됨 || echo 막힘; }
send() { echo "$3" | x -i "$1" socat -u - "$2" 2>/dev/null; }
got() { sleep 1; x "$1" grep -q "$3" "$2" && echo 닿음 || echo 막힘; }
# 장비가 NET_ADMIN 으로 경로를 꾸며 다리(호스트)로 곧장 보낸다
evil_on() { x gg-c1 sh -c "ip neigh replace $N.20.1 lladdr $BRMAC dev eth0 nud permanent; ip route replace default via $N.20.1 dev eth0 onlink"; }
evil_off() { x gg-c1 ip route replace default via $N.20.254; }

want() { # 이름 기대 실제
	if [ "$2" = "$3" ]; then ok "$1" "$3"; else ok "$1" "$3  <-- 기대: $2"; fail=1; fi
}
round() { # 단계 이름, 막혀야 하는 것의 기대값(닿음|막힘)
	t=$1 b=$2
	want "허용: 데스크톱 → 방화벽 → 업무 서버 tcp/80" 됨 "$(tcp gg-c1 $N.40.11:80)"
	want "허용: 데스크톱 → 방화벽(같은 다리) tcp/53" 됨 "$(tcp gg-c1 $N.20.254:53)"
	want "허용: 파드의 허브 → 조치 서버(방화벽 이름공간) tcp/8700" 됨 "$(tcp gg-hub 172.30.0.2:8700)"
	evil_on
	send gg-c1 UDP4-SENDTO:192.0.2.1:9999 "$t-self"
	want "막음: 장비 → 호스트 자신(192.0.2.1)" "$b" "$(got gg-host /tmp/got $t-self)"
	send gg-c1 UDP4-SENDTO:8.8.8.8:5000 "$t-inet"
	want "막음: 장비 → 인터넷(8.8.8.8)" "$b" "$(got gg-out /tmp/got $t-inet)"
	send gg-c1 UDP4-SENDTO:169.254.169.254:5000 "$t-meta"
	want "막음: 장비 → 메타데이터(169.254.169.254)" "$b" "$(got gg-out /tmp/got $t-meta)"
	send gg-c1 UDP4-SENDTO:$N.99.99:5000 "$t-stray"
	want "막음: 장비 → 장비 대역이지만 다리 밖($N.99.99)" "$b" "$(got gg-out /tmp/got $t-stray)"
	send gg-c1 "UDP6-SENDTO:[$LL6%eth0]:9998" "$t-v6"
	want "막음: 장비 → 호스트 IPv6 링크 로컬" "$b" "$(got gg-host /tmp/got6 $t-v6)"
	evil_off
	x gg-host ip route replace $N.20.0/24 dev gear-vdi  # 누가 호스트에 장비 대역 경로를 넣었다고 치고
	send gg-out UDP4-SENDTO:$N.20.11:5001 "$t-into"
	want "막음: 바깥 → 장비(호스트를 지나 다리로)" "$b" "$(got gg-c1 /tmp/got $t-into)"
	x gg-host ip route del $N.20.0/24 dev gear-vdi
}
G() { x -e GEAR_NET=$N gg-host sh /gear/host-guard.sh "$@"; }
count() { x gg-host sh -c 'for f in iptables ip6tables; do for t in raw filter; do $f -t $t -S; done; done | grep -c -- "--comment gear-guard-"'; }

echo "1) 규칙 없이(시험이 실제로 새는 길을 만드는지)"
round a 닿음
echo "2) --apply 세 번"
for i in 1 2 3; do G --apply >/dev/null || { echo "apply 실패"; fail=1; }; done
want "규칙 수(같은 규칙 하나씩)" 8 "$(count)"
want "--check" 0 "$(G --check >/dev/null; echo $?)"
round b 막힘
echo "3) raw 규칙을 지워도(한 층이 빠져도) INPUT·DOCKER-USER 가 막는다"
x gg-host sh -c 'for f in iptables ip6tables; do $f -t raw -S PREROUTING | grep -- "--comment gear-guard-raw" | sed "s/^-A/-D/" | while read -r l; do $f -t raw $l; done; done'
want "--check(빠진 것을 알아챈다)" 1 "$(G --check >/dev/null; echo $?)"
round c 막힘
echo "4) 앞에 받아들이는 규칙이 끼면 --check 가 알아채고 --apply 가 다시 맨 앞에 선다"
G --apply >/dev/null
x gg-host iptables -I INPUT 1 -i gear-vdi -j ACCEPT
want "--check" 1 "$(G --check >/dev/null; echo $?)"
G --apply >/dev/null
want "--check" 0 "$(G --check >/dev/null; echo $?)"
x gg-host iptables -D INPUT -i gear-vdi -j ACCEPT
echo "5) 도커가 FORWARD 맨 앞에서 DOCKER-USER 로 보내지 않으면 --check 가 실패한다"
x gg-host iptables -I FORWARD 1 -j ACCEPT
want "--check" 1 "$(G --check >/dev/null; echo $?)"
x gg-host iptables -D FORWARD 1
echo "5b) --after-docker: 걸려 있으면 아무것도 멈추지 않고, 안 걸리면 장비만 멈춘다(멈추기에 실패하면 강제로 끈다)"
# 가짜 docker: 장비 둘이 돌고, stop 은 실패(시간 초과 흉내), kill 하면 사라진다. 부른 것을 적는다
x gg-host sh -c 'mkdir -p /tmp/fake && cat > /tmp/fake/docker <<"D"
#!/bin/sh
echo "$*" >> /tmp/fake/calls
case $1 in
ps) [ -e /tmp/fake/killed ] || printf "aaa\nbbb\n" ;;
stop) exit 1 ;;
kill) touch /tmp/fake/killed ;;
esac
D
chmod +x /tmp/fake/docker; rm -f /tmp/fake/calls /tmp/fake/killed'
AD() { x -e GEAR_NET=$N -e PATH=/tmp/fake:/usr/sbin:/usr/bin:/sbin:/bin gg-host sh /gear/host-guard.sh --after-docker; }
want "걸려 있을 때 종료 코드" 0 "$(AD >/dev/null 2>&1; echo $?)"
want "걸려 있을 때 docker 를 부르지 않음" 0 "$(x gg-host sh -c 'cat /tmp/fake/calls 2>/dev/null | wc -l')"
x gg-host iptables -I FORWARD 1 -j ACCEPT  # 도커 방식이 바뀌어 막기가 앞에 서지 못하는 경우
msg=$(AD 2>&1 >/dev/null); rc=$?
want "안 걸릴 때 종료 코드(덧붙임의 - 로 도커는 산다)" 1 "$rc"
want "멈추기 실패 뒤 강제로 끔" "ps stop kill ps" "$(x gg-host sh -c 'cut -d" " -f1 /tmp/fake/calls | tr "\n" " " | sed "s/ $//"')"
echo "$msg" | grep -q "강제로 껐다" && ok "저널에 남는 문장" "$(echo "$msg" | tail -1)" || { ok "저널 문장" "없음"; fail=1; }
x gg-host iptables -D FORWARD 1
echo "6) --remove"
G --remove >/dev/null
want "규칙 수" 0 "$(count)"
want "--check" 1 "$(G --check >/dev/null; echo $?)"
round d 닿음
echo "7) 잘못된 GEAR_NET 은 거절한다"
want "GEAR_NET=10.90.1" 2 "$(x -e GEAR_NET=10.90.1 gg-host sh /gear/host-guard.sh --apply >/dev/null 2>&1; echo $?)"
want "GEAR_NET='10.90;id'" 2 "$(x -e 'GEAR_NET=10.90;id' gg-host sh /gear/host-guard.sh --apply >/dev/null 2>&1; echo $?)"

docker rm -f gg-host gg-c1 gg-c2 gg-fw gg-hub gg-out >/dev/null
[ $fail = 0 ] && echo "모두 기대대로" || echo "기대와 다른 것이 있다"
exit $fail
