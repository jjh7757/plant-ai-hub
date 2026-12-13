#!/bin/sh
# 규칙을 올리고, 버린 패킷을 파일에 쌓는다(nflog 그룹 1 → drops.log, 출발지 위조인 그룹 2 → spoof.log).
# 운영 수집기가 이 두 파일을 읽는다(시각은 UTC).
set -eu
nft -f /etc/nftables.lab.conf
echo "방화벽 규칙 적용: $(nft list ruleset | grep -c 'accept comment') 개 허용 규칙"
mkdir -p /var/log/fw
tcpdump -l -n -tttt -i nflog:2 >> /var/log/fw/spoof.log &
exec tcpdump -l -n -tttt -i nflog:1 >> /var/log/fw/drops.log
