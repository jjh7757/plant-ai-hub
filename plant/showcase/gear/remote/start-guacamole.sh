#!/bin/sh
# 게이트웨이 시작: DB 비밀번호를 DB 전용 볼륨의 파일에서 읽어 넘기고 상자 틀로 띄운다(명령줄·compose 에 남기지 않는다)
POSTGRESQL_PASSWORD="$(cat /run/db-secret/pgpw)"
export POSTGRESQL_PASSWORD
exec sh /box/box.sh run /opt/guacamole/bin/entrypoint.sh
