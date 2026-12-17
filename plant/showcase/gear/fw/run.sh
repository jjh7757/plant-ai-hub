#!/bin/sh
# 규칙을 올리고 버린 패킷을 상자 폴더에 쌓는다(nflog 1 → drops.log, 출발지 위조 2 → spoof.log, 시각은 UTC).
# 원본은 `flush ruleset`으로 시작한다. 그러면 같은 이름공간의 조치 서버 표(inet hubctl)까지 지워지므로 표 `inet gear`만 갈아 끼운다.
set -eu
N=${GEAR_NET:?}
MAX=${FW_LOG_MAX:-8388608}
{
	echo "table inet gear"
	echo "delete table inet gear"
	sed -e '/^flush ruleset/d' -e 's/^table inet lab /table inet gear /' -e "s/10\.90\./$N./g" /gear/nftables.netlab.conf
	# 시연 서버에서 더하는 것: 방화벽(과 같은 이름공간의 조치 서버)이 장비 망 밖으로 새 연결을 열지 못한다(인터넷·호스트·메타데이터)
	cat <<-EOF
	table inet gear {
	    chain output {
	        type filter hook output priority filter; policy drop;
	        oif "lo" accept
	        ct state established,related accept
	        ip daddr $N.0.0/16 accept
	        counter drop comment "gear-out"
	    }
	}
	EOF
} > /tmp/gear.nft
nft -f /tmp/gear.nft
# 같은 이름공간의 조치 서버가 장비 망 밖(파드 망의 허브)에서 받는 포트. 장비 망에서는 여전히 닿지 않는다
for p in ${FW_INPUT_PORTS:-}; do
	case $p in *[!0-9]*) echo "FW_INPUT_PORTS 는 숫자만" >&2; exit 2 ;; esac
	nft insert rule inet gear input ip saddr != $N.0.0/16 tcp dport "$p" accept comment '"respond-in"'
done
cp /tmp/gear.nft "$BOX_OUT/conf/nftables.conf"
echo "방화벽 규칙 적용: $(nft list table inet gear | grep -c 'accept comment') 개 허용 규칙"
rm -f /tmp/drops /tmp/spoof
mkfifo /tmp/drops /tmp/spoof
sh /box/box.sh tee "$BOX_OUT/drops.log" "$MAX" fresh-drops < /tmp/drops & a=$!
sh /box/box.sh tee "$BOX_OUT/spoof.log" "$MAX" < /tmp/spoof & b=$!
tcpdump -l -n -tttt -i nflog:2 > /tmp/spoof 2>/dev/null & c=$!
tcpdump -l -n -tttt -i nflog:1 > /tmp/drops 2>/dev/null & d=$!
trap 'kill $a $b $c $d 2>/dev/null' TERM INT
wait $d
