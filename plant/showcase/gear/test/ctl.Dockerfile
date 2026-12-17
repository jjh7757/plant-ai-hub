# 로컬 확인용 조치 서버 대역(시연 서버에는 올리지 않는다)
FROM alpine:3.22
RUN apk add --no-cache python3 nftables postgresql16-client
