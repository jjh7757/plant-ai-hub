#!/bin/bash
# 접속 계정을 만들고 xrdp 를 띄운다. 계정은 관리 권한(sudo)이 없다.
set -euo pipefail
id "$DESKTOP_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$DESKTOP_USER"
echo "$DESKTOP_USER:$DESKTOP_PASSWORD" | chpasswd
unset DESKTOP_PASSWORD
echo "startxfce4" > "/home/$DESKTOP_USER/.xsession"
chown "$DESKTOP_USER:$DESKTOP_USER" "/home/$DESKTOP_USER/.xsession"
adduser xrdp ssl-cert >/dev/null 2>&1 || true
rm -f /var/run/xrdp/*.pid
mkdir -p /var/run/dbus && dbus-daemon --system --fork || true
xrdp-sesman
exec xrdp --nodaemon
