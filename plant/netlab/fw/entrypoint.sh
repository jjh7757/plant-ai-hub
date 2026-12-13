#!/bin/sh
# 규칙을 올리고, 버린 패킷(nflog 그룹 1)을 파일에 쌓는다.
set -eu
nft -f /etc/nftables.lab.conf
echo "방화벽 규칙 적용: $(nft list ruleset | grep -c 'accept comment') 개 허용 규칙"
mkdir -p /var/log/fw
exec tcpdump -l -n -tttt -i nflog:1 >> /var/log/fw/drops.log
