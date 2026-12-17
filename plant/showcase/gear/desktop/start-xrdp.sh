#!/bin/bash
# 접속 계정을 만들고(관리 권한 없음) xrdp 를 포그라운드로 띄운다. box 가 이 명령을 감싼다.
# 데스크톱 비밀번호만 이 장비에 온다(다른 비밀값은 없다). 그것도 root 만 읽는 파일에서 읽고 바로 잊는다: 접속 계정(extworker)은 못 읽는다.
set -eu
PWFILE=${DESKTOP_SECRET:-/run/desktop-secret}/desktoppw
[ -r "$PWFILE" ] || { echo "데스크톱 비밀 파일이 없다: $PWFILE" >&2; exit 1; }
DESKTOP_USER=${DESKTOP_USER:-extworker}

id "$DESKTOP_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$DESKTOP_USER"
chpasswd < <(printf '%s:%s\n' "$DESKTOP_USER" "$(cat "$PWFILE")")

# 세션은 아무 일도 하지 않는 평범한 것으로 둔다(전체 데스크톱·창 관리자 없음). 탐색은 로그인한 사람이 상자 일 `scan` 으로 시작한다.
# startwm.sh 를 직접 바꾼다(데비안 Xsession 기계는 창 관리자가 없으면 바로 끝나 세션이 열리지 않는다). 끊기면 sesman 이 세션을 죽여 탐색도 함께 멈춘다.
printf '#!/bin/sh\nexec sleep infinity\n' > /etc/xrdp/startwm.sh
chmod +x /etc/xrdp/startwm.sh

# 끊긴 세션 설정도 켜 두지만 이 이미지에서는 세션을 끝내지 못했다(로컬 재현). 세션을 끝내는 것은 아래 session-guard 가 한다.
sed -i 's/^KillDisconnected=.*/KillDisconnected=true/; s/^DisconnectedTimeLimit=.*/DisconnectedTimeLimit=5/; s/^MaxSessions=.*/MaxSessions=5/' /etc/xrdp/sesman.ini
# 게이트웨이 연결이 SESSION_GRACE_SEC(기본 15초) 동안 없으면 접속 계정의 세션(과 그 안의 탐색)을 끝낸다
pgrep -f '[s]ession-guard.sh' >/dev/null || sh /opt/session-guard.sh &  # box 가 이 스크립트를 다시 띄워도 하나만

mkdir -p /var/run/xrdp && rm -f /var/run/xrdp/*.pid
[ -f /etc/xrdp/rsakeys.ini ] || xrdp-keygen xrdp auto >/dev/null 2>&1 || true
xrdp-sesman
exec xrdp --nodaemon
