# host-guard.sh 시험용: 망이 없는 컨테이너 안에 서버의 다리·이름공간을 꾸민다(iptables 는 Ubuntu 24.04 처럼 nf_tables 방식)
FROM alpine:3.22
RUN apk add --no-cache iptables ip6tables iproute2 socat
