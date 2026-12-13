FROM alpine:3.22
RUN apk add --no-cache nftables tcpdump
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["sh", "/entrypoint.sh"]
