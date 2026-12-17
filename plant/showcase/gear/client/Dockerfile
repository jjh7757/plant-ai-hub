# 사용자 PC(pc)와 바깥 공격자(attacker)의 자리. 메일 보내기(gear/mail)와 상자 틀. 빌드 문맥: plant
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
RUN apk add --no-cache python3 \
 && adduser -D -u 10002 -h /home/user user \
 && mkdir /box-out && chown 10002:10002 /box-out
COPY netlab/dlp/fixtures.py /gear/mail/fixtures.py
COPY showcase/gear/mail/send.py /gear/mail/send.py
COPY showcase/gear/box/box.sh /box/box.sh
COPY showcase/gear/client/jobs/ /box/jobs/
USER 10002
WORKDIR /home/user
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["sleep", "infinity"]
