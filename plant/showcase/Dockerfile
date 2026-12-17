# syntax=docker/dockerfile:1.7
# 시연 서버(plant/showcase)의 앱 이미지 하나: 다섯 시스템(ERP·PMS·MES·그룹웨어·AI 허브)·에이전트 셋·승인 실행기·운영 수집기·백업 도구·시드 스크립트.
# 컨테이너는 서비스마다 따로 띄운다(같은 이미지, 다른 명령·메모리 상한·비밀값). 이미지를 하나로 한 까닭은 README "이미지".
# 빌드 맥락은 plant/ 이다:
#   docker build -f plant/showcase/Dockerfile -t plant-showcase-app:dev plant
# 비밀값·모델 파일은 넣지 않는다(Dockerfile.dockerignore가 *.local.env·.env·data·certs를 뺀다).
ARG PYTHON=python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3
ARG NODE=node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
ARG UV=ghcr.io/astral-sh/uv:0.12.17@sha256:10787c682e4184e4f290de1171fd4703dc63de99221f10fe1c99002ce7fa9acc

FROM ${UV} AS uv

# ---- 화면 앱 다섯 개(빌드 결과만 쓴다. 백엔드가 frontend/dist를 / 에서 준다) ----
FROM ${NODE} AS web
WORKDIR /src
COPY package.json package-lock.json tsconfig.base.json ./
COPY ui/package.json ui/
COPY erp/frontend/package.json erp/frontend/
COPY pms/frontend/package.json pms/frontend/
COPY mes/frontend/package.json mes/frontend/
COPY gw/frontend/package.json gw/frontend/
COPY hub/frontend/package.json hub/frontend/
RUN npm ci --no-audit --no-fund
COPY ui/ ui/
COPY erp/frontend/ erp/frontend/
COPY pms/frontend/ pms/frontend/
COPY mes/frontend/ mes/frontend/
COPY gw/frontend/ gw/frontend/
COPY hub/frontend/ hub/frontend/
RUN npm run build:erp && npm run build:pms && npm run build:mes && npm run build:gw && npm run build:hub

# ---- 파이썬: 프로젝트마다 가상 환경(uv.lock 고정). 같은 RUN 안에서 하드링크로 묶어 같은 패키지를 한 번만 담는다 ----
FROM ${PYTHON} AS app
COPY --from=uv /uv /uvx /usr/local/bin/
ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=hardlink \
    UV_CACHE_DIR=/tmp/uv-cache \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Seoul
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata nftables postgresql-client dnsmasq-base \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd -g 10500 plant && useradd -u 10500 -g plant -M -d /nonexistent -s /usr/sbin/nologin plant
WORKDIR /app/plant

# 1) 의존성(잠금 파일 그대로). 공용 패키지는 편집 설치라 소스가 먼저 있어야 한다
COPY common/ common/
COPY erp/backend/pyproject.toml erp/backend/uv.lock erp/backend/
COPY pms/backend/pyproject.toml pms/backend/uv.lock pms/backend/
COPY mes/backend/pyproject.toml mes/backend/uv.lock mes/backend/
COPY gw/backend/pyproject.toml gw/backend/uv.lock gw/backend/
COPY hub/backend/pyproject.toml hub/backend/uv.lock hub/backend/
COPY agents/ops_morning/pyproject.toml agents/ops_morning/uv.lock agents/ops_morning/
COPY agents/helpdesk/pyproject.toml agents/helpdesk/uv.lock agents/helpdesk/
COPY agents/incident/pyproject.toml agents/incident/uv.lock agents/incident/
COPY ops/collector/pyproject.toml ops/collector/uv.lock ops/collector/
COPY ops/backup/pyproject.toml ops/backup/uv.lock ops/backup/
COPY ops/responder/pyproject.toml ops/responder/uv.lock ops/responder/
RUN set -eu; export UV_CACHE_DIR=/tmp/uv-build; \
    for d in erp/backend pms/backend mes/backend gw/backend hub/backend; do \
      uv sync --frozen --no-dev --extra mssql --no-install-project --directory "$d"; done; \
    for d in agents/ops_morning agents/helpdesk agents/incident ops/collector ops/backup ops/responder; do \
      uv sync --frozen --no-dev --no-install-project --directory "$d"; done; \
    rm -rf /tmp/uv-build

# 2) 소스와 프로젝트 자체(편집 설치: 진입점 erp·pms·mes·gw·hub·ops-morning·helpdesk·incident·plantcollect·plantbackup·plantrespond)
COPY erp/backend/ erp/backend/
COPY pms/backend/ pms/backend/
COPY mes/backend/ mes/backend/
COPY gw/backend/ gw/backend/
COPY hub/backend/ hub/backend/
COPY hub/demo/ hub/demo/
COPY agents/ agents/
COPY ops/collector/ ops/collector/
COPY ops/backup/ ops/backup/
COPY ops/responder/ ops/responder/
COPY tools/ tools/
COPY db/ db/
RUN set -eu; export UV_CACHE_DIR=/tmp/uv-build; \
    for d in erp/backend pms/backend mes/backend gw/backend hub/backend; do \
      uv sync --frozen --no-dev --extra mssql --directory "$d"; done; \
    for d in agents/ops_morning agents/helpdesk agents/incident ops/collector ops/backup ops/responder; do \
      uv sync --frozen --no-dev --directory "$d"; done; \
    rm -rf /tmp/uv-build

COPY --from=web /src/erp/frontend/dist/ erp/frontend/dist/
COPY --from=web /src/pms/frontend/dist/ pms/frontend/dist/
COPY --from=web /src/mes/frontend/dist/ mes/frontend/dist/
COPY --from=web /src/gw/frontend/dist/ gw/frontend/dist/
COPY --from=web /src/hub/frontend/dist/ hub/frontend/dist/

# 3) 시연 서버 파일(시드, 허브 설정, compose·서버 스크립트: deploy.sh가 이미지에서 꺼내 쓴다)
COPY showcase/ showcase/
RUN set -eu; \
    # 수집기의 `docker` 자리(장비 상자를 읽는다). 저장소의 실행 비트는 Windows에서 사라질 수 있어 여기서 준다
    chmod 0755 showcase/gear/shim/docker; \
    python3 showcase/tools/make_hub_toml.py hub/backend/hub.toml showcase/hub.showcase.toml --bedrock-out showcase/hub.bedrock.toml --api-out showcase/hub.api.toml; \
    # 에이전트 비밀(.env)은 이미지 밖(볼륨 /run/agent-secrets/*)에 둔다. 에이전트는 자기 폴더의 .env를 읽으므로 그리로 잇는다
    ln -s /run/agent-secrets/ops_morning/.env agents/ops_morning/.env; \
    ln -s /run/agent-secrets/helpdesk/.env agents/helpdesk/.env; \
    ln -s /run/agent-secrets/incident/.env agents/incident/.env; \
    # 쓰기 자리: 시스템 data(첨부·DB 파일 아님), 점검 상태(.live), 운영 도구 상태, 에이전트 비밀, 시드 작업 폴더
    for d in erp pms mes gw hub; do mkdir -p "$d/backend/data"; chown plant:plant "$d/backend/data"; done; \
    mkdir -p .live /var/lib/plant/collector /var/lib/plant/backup /var/lib/plant/respond /var/lib/plant/rt-share /var/lib/plant/model-intake \
             /run/agent-secrets/ops_morning /run/agent-secrets/helpdesk /run/agent-secrets/incident /work; \
    chown plant:plant .live /var/lib/plant/collector /var/lib/plant/backup /var/lib/plant/respond /var/lib/plant/rt-share /var/lib/plant/model-intake \
             /run/agent-secrets/ops_morning /run/agent-secrets/helpdesk /run/agent-secrets/incident /work; \
    chmod 0700 /run/agent-secrets/ops_morning /run/agent-secrets/helpdesk /run/agent-secrets/incident; \
    # 이미지에 비밀값 파일이 들어오지 않았는지 마지막으로 본다(들어왔으면 빌드 실패)
    if find / -xdev \( -name '*.local.env' -o -name '.env' -type f -o -name '*.pvk' -o -name '*.gguf' -o -name 'showcase.env' -o -name '*.htpasswd' \) -print 2>/dev/null | grep -q .; then \
      echo "비밀값·모델 파일이 이미지에 들어 있습니다" >&2; find / -xdev \( -name '*.local.env' -o -name '.env' -type f -o -name '*.pvk' -o -name '*.gguf' -o -name 'showcase.env' -o -name '*.htpasswd' \) -print 2>/dev/null; exit 1; fi

ARG GIT_SHA=dev
# 실행 때 uv run(시드·점검 스크립트)은 이미지의 가상 환경을 그대로 쓴다(동기화·잠금 파일 갱신 없음)
ENV SHOWCASE_IMAGE_SHA=${GIT_SHA} UV_NO_SYNC=1 UV_FROZEN=1
LABEL org.opencontainers.image.title="plant-showcase-app" org.opencontainers.image.revision="${GIT_SHA}"
USER plant
CMD ["sleep", "infinity"]
