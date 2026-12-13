# Windows Server를 KVM 가상머신으로 돌리는 컨테이너. Windows 이미지는 담지 않는다(ISO는 실행할 때 읽기 전용으로 붙인다).
FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      qemu-system-x86 qemu-utils genisoimage iproute2 socat tini tzdata && rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh autounattend.xml first.ps1 /vm/
ENTRYPOINT ["tini", "--", "bash", "/vm/entrypoint.sh"]
