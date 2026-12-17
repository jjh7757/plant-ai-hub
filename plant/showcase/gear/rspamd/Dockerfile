# 수신 서버의 메일 인증 검사기. 설정은 plant/netlab/rspamd 원본을 담고, 켤 때 주소 앞부분만 바꿔 local.d(tmpfs)에 놓는다. 빌드 문맥: plant
FROM rspamd/rspamd:4.3.3@sha256:03afc1fc363b96d4bfa54dabed7af312428dc1ceaf04761859f07ad047d07581
COPY netlab/rspamd/ /gear/rspamd/
COPY showcase/gear/box/box.sh /box/box.sh
COPY showcase/gear/rspamd/run.sh /gear/run.sh
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["sh", "/gear/run.sh"]
