#!/bin/sh
# 대역 서버: 적힌 TCP 포트를 열고 서버 이름을 돌려준다. 사용: serve.sh <이름> "<포트…>"
name=$1
printf '#!/bin/sh\nprintf "HTTP/1.0 200 OK\\r\\nContent-Type: text/plain; charset=utf-8\\r\\n\\r\\n%s\\n"\n' "$name" > /respond
chmod +x /respond
for port in $2; do
  nc -lk -p "$port" -e /respond &
done
wait
