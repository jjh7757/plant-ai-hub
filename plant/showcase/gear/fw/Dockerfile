# 구역 사이 방화벽. 규칙은 plant/netlab/fw/nftables.conf 원본을 그대로 담고, 켤 때 주소 앞부분과 표 이름만 바꿔 올린다.
# 빌드 문맥: plant
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache nftables tcpdump
COPY netlab/fw/nftables.conf /gear/nftables.netlab.conf
COPY showcase/gear/box/box.sh /box/box.sh
COPY showcase/gear/fw/run.sh /gear/run.sh
COPY showcase/gear/fw/jobs/ /box/jobs/
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["sh", "/gear/run.sh"]
