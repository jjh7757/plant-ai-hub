# 업무 서버 자리(포트마다 작은 웹 서버). 빌드 문맥: plant/showcase/gear
FROM alpine:3.22@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
# httpd 는 busybox-extras 에 있다(같은 바탕 이미지의 패키지). 응답 글은 이미지에 넣어 읽기 전용 루트에서 쓰지 않고 돈다
RUN apk add --no-cache busybox-extras && mkdir -p /srv/www && printf 'app\n' > /srv/www/index.html
COPY box/box.sh /box/box.sh
COPY hosts /gear/hosts
COPY app/run.sh /gear/run.sh
COPY app/jobs/ /box/jobs/
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["sh", "/gear/run.sh", "app", "22 443 8100 8200 8300 8400"]
