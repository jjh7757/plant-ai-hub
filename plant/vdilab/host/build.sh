#!/bin/bash
# 표준 이미지 만들기: build.sh <판>. Ubuntu 공식 클라우드 이미지를 켜서 image/setup.sh를 돌리고, 꺼진 디스크를 읽기 전용 표준 이미지로 굳힌다.
set -euo pipefail
V=$1 OUT=/images/golden-$1.qcow2 W=/images/build
[ ! -e "$OUT" ] || { echo "$V 는 이미 있습니다. 표준 이미지는 고치지 않고 새 판을 만듭니다"; exit 1; }
rm -rf $W && mkdir -p $W/seed
qemu-img convert -O qcow2 /base/ubuntu.img $W/disk.qcow2 && qemu-img resize -q $W/disk.qcow2 10G
cat > $W/seed/user-data <<U
#cloud-config
bootcmd:
  - [systemctl, mask, --now, --no-block, snapd.seeded.service, snapd.service, snapd.socket]   # 스냅 준비를 기다리다 멈춘다. 쓰지도 않는다
runcmd:
  # 따로 돌린다: 이 안에서 cloud-init을 지우므로 cloud-init의 자식이면 같이 죽는다. 기록은 ttyS1로(ttyS0은 getty가 잡으면서 쓰던 프로그램을 끊는다)
  - [systemd-run, --unit=vdi-setup, bash, -c, "mkdir -p /mnt/f && mount -o ro /dev/disk/by-label/VDIFILES /mnt/f && IMAGE_VERSION=$V bash /mnt/f/setup.sh > /dev/ttyS1 2>&1; poweroff"]
U
echo "instance-id: vdi-$V" > $W/seed/meta-data
genisoimage -quiet -J -r -V cidata -o $W/cidata.iso $W/seed
genisoimage -quiet -J -r -V VDIFILES -o $W/files.iso /image
# 클라우드용 커널은 CD 장치를 모른다. 씨앗도 virtio 디스크로 붙인다
qemu-system-x86_64 -machine q35,accel=kvm -cpu host -smp 6 -m 3072 -display none -serial file:$W/boot.log -serial file:$W/serial.log \
  -drive file=$W/disk.qcow2,if=virtio,discard=unmap -drive file=$W/cidata.iso,if=virtio,format=raw,readonly=on -drive file=$W/files.iso,if=virtio,format=raw,readonly=on \
  -nic user,model=virtio-net-pci
cp $W/serial.log /images/build-$V.log
grep -q VDI-IMAGE-OK $W/serial.log || { tail -40 $W/serial.log; echo "이미지 만들기 실패"; exit 1; }
qemu-img convert -O qcow2 -c $W/disk.qcow2 $W/golden.qcow2
chmod 444 $W/golden.qcow2 && mv $W/golden.qcow2 "$OUT"
H=$(sha256sum "$OUT" | cut -d' ' -f1)
printf '{"version":"%s","sha256":"%s","base_sha256":"%s","built_at":"%s"}\n' "$V" "$H" "$(sha256sum /base/ubuntu.img | cut -d' ' -f1)" "$(date -Is)" > "/images/golden-$V.json"
rm -rf $W
ls -lh "$OUT"; cat "/images/golden-$V.json"
