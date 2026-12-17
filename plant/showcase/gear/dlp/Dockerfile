# 메일 DLP 검사 서버. plant/netlab/dlp 의 코드와 정책을 그대로 담고 상자 틀을 씌운다. 판정 기록은 상자의 out.log 다. 빌드 문맥: plant
FROM debian:13.8-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DLP_CONF_DIR=/etc/dlp
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3=3.13.5-1 python3-milter=1.0.6-3 python3-pypdf=5.4.0-1 tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin dlp \
 && mkdir /box-out && chown 10001:10001 /box-out
COPY netlab/dlp/dlpgate /app/dlpgate
COPY netlab/dlp/policy.toml netlab/dlp/approvals.toml netlab/dlp/registry.toml /etc/dlp/
COPY showcase/gear/box/box.sh /box/box.sh
WORKDIR /app
USER 10001
ENTRYPOINT ["sh", "/box/box.sh", "run"]
CMD ["python3", "-u", "-m", "dlpgate.milter"]
