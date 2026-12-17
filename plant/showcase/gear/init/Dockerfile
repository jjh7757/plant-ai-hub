# 장비 묶음의 열쇠·인증서·DNS 정상본·원격 접속 비밀값과 계정 seed 를 만드는 한 번 도는 컨테이너. 빌드 문맥: plant/showcase/gear
# Guacamole 표(01-schema.sql)는 빌드 때 공식 이미지의 initdb.sh 로 만들어 담는다(서버에서 따로 돌리지 않는다)
FROM guacamole/guacamole:1.6.0@sha256:f344085e618bb05e22b964b0208dbd06d3468275bac70206f93805245e067b40 AS schema
RUN /opt/guacamole/bin/initdb.sh --postgresql > /tmp/01-schema.sql

FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache openssl python3
COPY hosts /gear/hosts
COPY init/init.sh /gear/init.sh
COPY remote/gen_secrets.py /gear/gen_secrets.py
COPY remote/Caddyfile /gear/Caddyfile
COPY --from=schema /tmp/01-schema.sql /gear/01-schema.sql
ENTRYPOINT ["sh", "/gear/init.sh"]
