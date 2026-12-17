#!/bin/sh
# 게이트웨이 연결이 닫히면 접속 계정의 세션을 끝낸다. xrdp 의 KillDisconnected 설정은 이 이미지에서 세션을 끝내지 못했다(로컬 재현):
# 그래서 설정에 기대지 않고, 3389 에 맺힌 연결이 GRACE 초 동안 하나도 없을 때만 그 계정의 프로세스(Xorg·chansrv·세션·탐색)를 끝낸다.
# 짧은 끊김(재접속)은 GRACE 안에 연결이 다시 맺히면 그대로 둔다. 다른 계정의 프로세스는 건드리지 않는다.
U=${DESKTOP_USER:-extworker}
GRACE=${SESSION_GRACE_SEC:-15}
STEP=3

rdp_up() { # 3389 로 맺힌(ESTABLISHED, 01) 연결이 있는가. xrdp 는 IPv6 소켓으로 들으므로 tcp6 도 본다
	cat /proc/net/tcp /proc/net/tcp6 2>/dev/null | awk '$2 ~ /:0D3D$/ && $4 == "01" { f = 1 } END { exit !f }'
}

gone=0
while :; do
	if pgrep -u "$U" -x Xorg >/dev/null 2>&1 && ! rdp_up; then
		gone=$((gone + STEP))
		if [ "$gone" -ge "$GRACE" ]; then
			echo "게이트웨이 연결이 ${gone}초째 없어 $U 세션을 끝낸다"
			pkill -TERM -u "$U"
			sleep 3
			pkill -KILL -u "$U" 2>/dev/null
			gone=0
		fi
	else
		gone=0
	fi
	sleep "$STEP"
done
