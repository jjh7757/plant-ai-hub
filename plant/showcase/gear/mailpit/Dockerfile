# 메일함(mx 뒤)과 협력사 메일 서버(partner). 빌드 문맥: plant/showcase/gear
FROM axllent/mailpit:v1.35.0@sha256:e8e223dffcee725fc0e54371980e4c640a8994bcc38426a381f71988ef0749ec
COPY box/box.sh /box/box.sh
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["/mailpit"]
