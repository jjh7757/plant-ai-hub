# 사내 DNS(dnsmasq). 설정은 볼륨(/run/gear-dns)의 것을 읽는다: 조치 서버가 되돌리고, 체험이 틀리게 한다. 빌드 문맥: plant/showcase/gear
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache dnsmasq
COPY box/box.sh /box/box.sh
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["dnsmasq", "--keep-in-foreground", "--conf-file=/run/gear-dns/dnsmasq.conf", "--user=", "--group=", "--pid-file="]
