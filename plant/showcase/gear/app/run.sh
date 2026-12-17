#!/bin/sh
# 업무 서버 자리: 적힌 TCP 포트마다 작은 웹 서버(busybox httpd)를 띄워 서버 이름(/srv/www/index.html, 이미지에 넣었다)을 돌려준다.
# 임시 폴더에 응답기를 쓰지 않는다: 프로그램 목록에 정상 서비스가 임시 폴더나 nc -e 로 보이면 심은 프로그램과 구별되지 않는다.
echo "$1: 포트 $2 에서 응답"
for port in $2; do
  httpd -f -p "$port" -h /srv/www &
done
trap 'kill $(jobs -p) 2>/dev/null' TERM
wait
