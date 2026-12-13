#!/bin/bash
# 표준 이미지 안을 꾸민다(만들 때 한 번, 가상머신 안에서 root로). 끝나면 전원이 꺼지고 그 디스크가 표준 이미지가 된다.
# 이미지에는 비밀값도 컴퓨터 이름도 없다. 자리(vdi01 …)마다 다른 것은 켤 때 vdi-init이 씨앗 디스크에서 받는다.
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
HERE=$(dirname "$(readlink -f "$0")")

systemctl mask --now apt-daily.timer apt-daily-upgrade.timer apt-daily.service apt-daily-upgrade.service motd-news.timer || true   # 자동 업데이트 대신 이미지를 새로 만든다
rm -f /etc/dpkg/dpkg.cfg.d/excludes   # minimal 이미지는 번역 파일을 빼고 설치한다. 한국어 화면을 쓰려면 있어야 한다
apt-get update
apt-get -y upgrade   # 보안 업데이트는 데스크톱마다가 아니라 이미지를 새로 만들어 넣는다
apt-get install -y --no-install-recommends \
  xfce4 xfce4-terminal mousepad xrdp xorgxrdp dbus-x11 epiphany-browser fonts-nanum tzdata locales language-pack-ko xdg-user-dirs ca-certificates \
  sssd-ad sssd-tools libpam-sss libnss-sss libsasl2-modules-gssapi-mit krb5-user cifs-utils keyutils nftables acpid

timedatectl set-timezone Asia/Seoul
locale-gen ko_KR.UTF-8 en_US.UTF-8
update-locale LANG=ko_KR.UTF-8

# 켤 때: 자리마다 다른 설정. 로그인·로그아웃할 때: 개인 폴더 연결과 초기화
install -m 755 "$HERE/vdi-init" "$HERE/vdi-session" "$HERE/vdi-ready" /usr/local/sbin/
install -m 644 "$HERE/vdi-init.service" "$HERE/vdi-ready.service" /etc/systemd/system/
install -m 644 "$HERE/nftables.conf" /etc/nftables.conf
install -m 644 "$HERE/krb5.conf" /etc/krb5.conf
systemctl enable vdi-init vdi-ready nftables

# 도메인 로그인
sed -i 's/^Default: no/Default: yes/' /usr/share/pam-configs/mkhomedir
pam-auth-update --package --enable sss mkhomedir
echo 'session required pam_exec.so quiet /usr/local/sbin/vdi-session' >> /etc/pam.d/xrdp-sesman

# 원격 데스크톱: 한 대에 한 사람. 연결이 끊긴 채 10분이면 로그아웃(→ 초기화). 관리자 그룹·드라이브 연결 없음
sed -i 's/^MaxSessions=.*/MaxSessions=1/; s/^KillDisconnected=.*/KillDisconnected=true/; s/^DisconnectedTimeLimit=.*/DisconnectedTimeLimit=600/; s/^MaxLoginRetry=.*/MaxLoginRetry=3/; s/^AllowRootLogin=.*/AllowRootLogin=false/' /etc/xrdp/sesman.ini
sed -i '/^\[Chansrv\]/,/^\[/ s/^EnableFuseMount=.*/EnableFuseMount=false/' /etc/xrdp/sesman.ini
grep -q '^EnableFuseMount' /etc/xrdp/sesman.ini || sed -i 's/^\[Chansrv\]/[Chansrv]\nEnableFuseMount=false/' /etc/xrdp/sesman.ini
adduser xrdp ssl-cert
echo startxfce4 > /etc/skel/.xsession
# 문서를 저장하는 곳은 개인 폴더 하나로 모은다. 바탕화면 등 나머지는 로그아웃하면 사라진다
cat > /etc/xdg/user-dirs.defaults <<'E'
DESKTOP=Desktop
DOCUMENTS=개인폴더
DOWNLOAD=개인폴더
E

systemctl mask systemd-timesyncd sssd-{nss,pam,pam-priv,autofs,pac,ssh,sudo}.socket   # 시계는 호스트를 따르고(kvm-clock), sssd는 설정에 적은 것만 켠다
# 필요 없는 길을 닫는다: 원격 셸, 스냅
apt-get purge -y openssh-server snapd unattended-upgrades || true
passwd -l root
deluser --remove-home ubuntu 2>/dev/null || true
chmod 700 /usr/bin/sudo

# 이 이미지에서 찍어 낸 데스크톱마다 새로 만들어져야 하는 것을 지운다
dpkg-query -W -f '${Package} ${Version}\n' > /root/packages.txt
rm -f /etc/netplan/*.yaml /etc/xrdp/{rsakeys.ini,key.pem,cert.pem} /etc/ssl/private/ssl-cert-snakeoil.key /etc/ssl/certs/ssl-cert-snakeoil.pem
apt-get purge -y cloud-init
apt-get autoremove -y --purge
apt-get clean
rm -rf /var/lib/cloud /etc/cloud /var/lib/apt/lists/* /tmp/*
find /var/log -type f -name '*.log' -exec truncate -s 0 {} +   # 지우지 않는다: xrdp는 자기 로그 파일을 새로 만들 권한이 없다
rm -rf /var/log/journal/*
truncate -s 0 /etc/machine-id
echo "$IMAGE_VERSION" > /etc/vdi-image
fstrim -av || true
echo VDI-IMAGE-OK
