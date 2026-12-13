#!/bin/bash
# 망 실습의 업무 서버 구역에 Windows Server 가상머신 한 대를 붙인다.
#   - 이 컨테이너의 구역 주소($HOST_IP)를 다리(br0)로 옮기고, 가상머신은 자기 주소($VM_IP)로 같은 구역에 나타난다
#   - 디스크가 비어 있으면 ISO로 무인 설치한다(답안 파일은 켤 때마다 메모리(/run)에 만든다. 비밀번호가 들어 있다)
#   - INTERNET=1이면 NAT 카드를 하나 더 붙인다. 평가판 활성화·도구 받기에만 쓰고, 도메인 컨트롤러로 올린 뒤에는 뺀다
set -euo pipefail
: "${VM_NAME:?}" "${VM_IP:?}" "${HOST_IP:?}" "${GATEWAY:?}" "${DNS:?}" "${ADMIN_PASSWORD:?}"
DISK=/disk/$VM_NAME.qcow2
MAC=$(printf '52:54:0a:%02x:%02x:%02x' $(echo "$VM_IP" | cut -d. -f2- | tr . ' '))
NAT_MAC=52:54:00:aa:00:02

# 다리
DEV=$(ip -o -4 addr show | awk -v ip="$HOST_IP" '$4 ~ "^"ip"/" {print $2}')
[ -n "$DEV" ] || { echo "구역 주소 $HOST_IP 가 없습니다"; exit 1; }
if [ "$DEV" != br0 ]; then
  CIDR=$(ip -o -4 addr show dev "$DEV" | awk '{print $4}')
  ip link add br0 type bridge
  ip addr flush dev "$DEV"
  ip link set "$DEV" master br0
  # 도커 브리지는 hairpin이라 가상머신이 보낸 방송이 되돌아온다. 그러면 br0이 가상머신을 바깥쪽에 있다고 잘못 배워
  # 들어오는 패킷을 버린다. 바깥쪽 포트에서는 주소를 배우지 않는다
  bridge link set dev "$DEV" learning off
  ip addr add "$CIDR" dev br0
  ip link set br0 up
fi
ip tuntap add tap0 mode tap 2>/dev/null || true
ip link set tap0 master br0 up

# 답안 파일과 첫 로그온 스크립트
mkdir -p /run/seed
xml() { printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'; }
esc() { printf '%s' "$1" | sed 's/[\\&|]/\\&/g'; }
sed "s|@NAME@|$VM_NAME|g; s|@PASSWORD@|$(esc "$(xml "$ADMIN_PASSWORD")")|g" /vm/autounattend.xml > /run/seed/autounattend.xml
sed "s|@MAC@|$(echo "$MAC" | tr a-f: A-F-)|; s|@IP@|$VM_IP|; s|@GW@|$GATEWAY|; s|@DNS@|$DNS|; s|@HOST@|$HOST_IP|" /vm/first.ps1 > /run/seed/first.ps1
genisoimage -quiet -J -r -V SEED -o /run/seed.iso /run/seed
rm -rf /run/seed

# Windows는 하드웨어 시계를 현지 시각으로 읽는다(TZ=Asia/Seoul). UTC를 주면 9시간 어긋나 Kerberos 로그인이 모두 실패한다
ARGS=(-name "$VM_NAME" -machine q35,accel=kvm -cpu host,hv_relaxed,hv_spinlocks=0x1fff,hv_vapic,hv_time
  -smp "${CPUS:-4}" -m "${MEMORY_MB:-4096}" -rtc base=localtime -vga std -usb -device usb-tablet
  -drive "file=$DISK,if=none,id=d0,format=qcow2,cache=writeback,discard=unmap" -device ide-hd,drive=d0,bus=ide.0,bootindex=1
  -netdev tap,id=n0,ifname=tap0,script=no,downscript=no -device e1000e,netdev=n0,mac="$MAC"
  -monitor unix:/run/monitor.sock,server,nowait -display none)
if [ ! -f "$DISK" ]; then
  [ -r /iso/windows.iso ] || { echo "Windows ISO가 없습니다(ADLAB_ISO)"; exit 1; }
  qemu-img create -f qcow2 "$DISK" "${DISK_GB:-40}G" >/dev/null
fi
if [ ! -f "$DISK.installed" ]; then
  echo "무인 설치로 켭니다"
  ARGS+=(-drive "file=/iso/windows.iso,media=cdrom,if=none,id=cd0,readonly=on" -device ide-cd,drive=cd0,bus=ide.1,bootindex=2
         -drive "file=/run/seed.iso,media=cdrom,if=none,id=cd1,readonly=on" -device ide-cd,drive=cd1,bus=ide.2)
fi
if [ "${INTERNET:-0}" = 1 ]; then
  ARGS+=(-netdev user,id=n1 -device "e1000e,netdev=n1,mac=$NAT_MAC")
fi

# 이 PC에서 관리할 길(compose가 루프백에만 연다): WinRM, 원격 데스크톱, exporter
for port in 5985 3389 9182; do
  socat "TCP-LISTEN:1$port,fork,reuseaddr" "TCP:$VM_IP:$port" &
done

# 컨테이너를 멈추면 Windows를 정상 종료한다
stop() { echo "종료 신호: Windows를 끕니다"; echo system_powerdown | socat - UNIX-CONNECT:/run/monitor.sock >/dev/null || true; wait "$QEMU"; exit 0; }
trap stop TERM INT
qemu-system-x86_64 "${ARGS[@]}" &
QEMU=$!
wait "$QEMU"
