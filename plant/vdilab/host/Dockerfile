# 가상 데스크톱 여러 대를 KVM으로 돌리는 컨테이너. 표준 이미지 만들기에도 쓴다
FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      qemu-system-x86 qemu-utils genisoimage iproute2 socat tini tzdata python3 adcli krb5-user && rm -rf /var/lib/apt/lists/*
COPY host/ /host/
COPY image/ /image/
ENTRYPOINT ["tini", "--"]
