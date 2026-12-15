# 메일 DLP 검사 서버(milter). 설계: docs/설계/50-AI/07-자료-유출-방지.md. 실습용이며 상용 DLP가 아니다.
# 기반 이미지와 패키지 버전을 고정한다(같은 결과가 다시 나오도록).
FROM debian:13.8-slim

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DLP_CONF_DIR=/etc/dlp

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3=3.13.5-1 python3-milter=1.0.6-3 python3-pypdf=5.4.0-1 tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin dlp

COPY dlpgate /app/dlpgate
WORKDIR /app
USER 10001

# 127.0.0.1 에서만 듣는다(compose 가 relay 의 네트워크 이름공간을 빌려 준다). 정책 파일은 /etc/dlp 로 읽기 전용 마운트
CMD ["python3", "-u", "-m", "dlpgate.milter"]
