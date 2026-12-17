# 사내 중계(relay)와 수신 서버(mx). plant/netlab 과 같은 이미지에 상자 틀만 씌운다. 빌드 문맥: plant/showcase/gear
FROM boky/postfix:v5.2.1@sha256:0632783c64183446c4edeae9092a2e015fdc0c4e8a3976bdf8878a7fc2146361
# 원본은 rsyslog 설정을 /tmp 에 복사해 고쳐 쓴다(프로그램 목록에 rsyslogd -f /tmp/… 로 보인다). 같은 일을 /run 에서 하게 한다
RUN sed -i 's#/tmp/rsyslog.conf#/run/rsyslog.conf#g' /scripts/functions.sh /etc/supervisord.conf \
 && ! grep -rq '/tmp/rsyslog' /scripts /etc/supervisord.conf
COPY box/box.sh /box/box.sh
ENTRYPOINT ["sh", "/box/box.sh", "run"]
# 원본의 시작·상태 확인은 sh -c 로 감싼다. 스크립트를 바로 부른다(프로그램 목록에 sh -c 가 보이지 않게, 하는 일은 같다)
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --start-interval=2s --retries=3 CMD ["/scripts/healthcheck.sh"]
CMD ["/scripts/run.sh"]
