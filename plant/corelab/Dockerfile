# 사내망 이중화 실습: 스위치는 Open vSwitch, 라우터는 FRR, 장비마다 네트워크 이름 공간 하나
FROM debian:13-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      openvswitch-switch frr iproute2 iputils-ping nftables tcpdump python3 tini procps && rm -rf /var/lib/apt/lists/*
COPY . /lab
WORKDIR /lab
ENTRYPOINT ["tini", "--"]
CMD ["python3", "-u", "lab.py", "run"]
