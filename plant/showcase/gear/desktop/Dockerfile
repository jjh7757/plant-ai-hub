# 화면을 보지 않는 시연용 가벼운 원격 데스크톱(xrdp + Xorg 백엔드). netlab 의 xfce4 이미지(1.19GB)를 쓰지 않는다:
# 전체 데스크톱 환경 없이 xrdp·xorgxrdp 와 빈 세션만 둔다. 접속 계정은 관리 권한(sudo)이 없다.
# 빌드 문맥은 plant (도면 보내기가 netlab/dlp 의 도면 자료를 쓴다. 들어가는 파일은 Dockerfile.dockerignore 가 정한다).
FROM debian:12-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e
ENV DEBIAN_FRONTEND=noninteractive
# xrdp(게이트웨이가 3389 로 붙는다) + xorgxrdp(VNC 서버 없이 Xorg 로 세션을 연다) + python3(탐색 일, 도면 보내기의 smtplib·email).
# procps·util-linux: 상자 일 `scan` 이 열린 세션을 찾고(pgrep) 그 계정으로 띄운다(runuser). box.sh 가 쓰는 awk·timeout 은 base 에 있다.
RUN apt-get update && apt-get install -y --no-install-recommends \
      xrdp xorgxrdp python3 procps util-linux ca-certificates tzdata \
    && apt-get purge -y --auto-remove && rm -rf /var/lib/apt/lists/* \
    && rm -f /etc/xrdp/rsakeys.ini  # 켤 때 그 서버에서 새로 만든다(이미지에 열쇠를 담지 않는다)
COPY showcase/gear/box/box.sh /box/box.sh
COPY showcase/gear/desktop/jobs/ /box/jobs/
COPY showcase/gear/mail/desktop-jobs/ /box/jobs/
COPY showcase/gear/desktop/start-xrdp.sh showcase/gear/desktop/session-guard.sh /opt/
COPY netlab/dlp/fixtures.py /gear/mail/fixtures.py
COPY showcase/gear/mail/send.py /gear/mail/send.py
# box 로 감싸 상태·프로그램 목록·화면 글을 box-out 볼륨에 남긴다(도커 소켓 없이 수집기가 읽는다).
# 평소 세션은 비어 있어 로그인만으로는 프로그램 목록에 탐색이 보이지 않는다. 로그인한 사람이 `scan` 을 시작해야 보인다.
ENV BOX_NAME=desktop
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["bash", "/opt/start-xrdp.sh"]
