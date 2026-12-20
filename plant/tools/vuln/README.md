# 취약점·지원 종료 대조: 자산 짝 표 (0단계)

설계서 `docs/설계/50-AI/32-취약점-지원종료-대조.md` 7절의 0단계 결과물입니다. `assets.toml`은 시연 서버 compose와 Dockerfile에 나오는 이미지마다 "제품과 실제 버전"을 적은 짝 표이고, 나중에 조건 B(온톨로지)가 받는 정의입니다. 정답은 이 표와 다른 길(스캐너와 사람 확인)로 만들기 때문에, 이 단계에서는 취약점 스캐너를 받거나 돌리지 않았고 NVD·OSV 같은 취약점 자료도 보지 않았습니다.

## 무엇을 어떻게 확인했는지

1. compose와 Dockerfile에서 이미지와 digest를 뽑았습니다(`plant/showcase/docker-compose.yml`, `plant/showcase/gear/compose.yaml`, `plant/showcase/Dockerfile`, `plant/showcase/llama/Dockerfile`, `plant/showcase/gear/*/Dockerfile*`). 감시 묶음(`plant/ops/monitoring/compose.yaml`)과 개발 PC `plant/docker-compose.yml`도 같은 방법으로 읽었습니다.
2. 서로 다른 digest 19개를 `docker pull <이름>@<digest>`로 받아 `docker image inspect`의 라벨·환경 변수를 읽고, 제품 이름이 나오는 버전 명령(`caddy version`, `mailpit version`, `node_exporter --version`, `prometheus --version`, `grafana --version`, `guacd -v`, `postgres --version`, `python --version`, `node --version`, `uv --version`)과 `/etc/os-release`, `/etc/alpine-release`, `/etc/debian_version`을 `docker run --rm --entrypoint ...`로 실행했습니다. 컨테이너는 남기지 않았습니다.
3. 우리가 빌드하는 이미지(방화벽, DNS, 메일 중계, 원격 데스크톱, 앱 이미지 등) 안에 apk나 apt로 깐 제품은 이 PC에 이미 있는 로컬 빌드 이미지(`plant-gear:*-local`, `plant-showcase-app:dev`)에서 `apk list -I`나 `dpkg -l`로 읽었습니다.
4. 제품 이름(CPE 꼴의 업체·제품)은 처음에는 공식 문서와 제품 이름만 보고 적었고, 2026-12-20에 NVD CPE 사전으로 확인해 고쳤습니다(아래 "2026-12-20 확인").
5. 노출 단서(`exposed_hint`)는 Caddyfile의 `reverse_proxy` 행, compose의 `ports`·`internal: true`·`network_mode`, `plant/netlab/lab.toml`의 `[[flow]]`에서 읽은 힌트입니다. 줄마다 근거 파일과 행을 `expose_source`/`expose_lines`로 적었습니다.
6. 근거 파일의 SHA-256(`checked`, `expose_checked`)은 줄 끝을 `\n`으로 맞춰 계산했습니다.

## 확인하지 못했거나 한계가 있는 것

- **개발 PC `plant/docker-compose.yml`의 `latest` 태그**(`mssql/server:2022-latest`, `boky/postfix:latest`, `axllent/mailpit:latest`): 태그가 움직여 판을 정할 수 없어 "알 수 없음(태그가 움직임)"으로 따로 적었고 받지 않았습니다. 시연 서버의 같은 이미지는 digest로 고정되어 있어 위의 판으로 적혀 있습니다.
- **SQL Server의 누적 업데이트(CU) 번호**: 라벨로 빌드 번호 `16.0.4335.5`까지만 읽었습니다. `sqlservr -version`은 지원하지 않는 옵션이라 실패했습니다. 번호와 CU의 대응은 공식 표와 대조하지 않았습니다.
- **llama.cpp**: 실행 파일의 `--version`이 `1.1.1-dev (build 0, commit unknown)`만 내서 판을 읽을 수 없었습니다. Dockerfile의 소스 태그 `b13171`(sha256로 대조해 빌드)을 판으로 적었습니다. Ubuntu 기반 이미지 하나만 받았고 소스는 다시 내려받지 않았습니다.
- **Guacamole 웹앱**: 이미지에 판 라벨이 없어 `WEB-INF/lib`의 `guacamole-common-1.6.0.jar`와 태그로 판을 정했습니다.
- **apk·apt 패키지의 판**: dlp 이미지만 Dockerfile에서 판을 고정합니다. 나머지는 고정하지 않아 같은 Dockerfile을 다른 날 빌드하면 판이 달라집니다(실제로 같은 날 만든 init 이미지의 openssl이 3.5.10, 나머지 장비는 3.5.9였습니다). 처음에는 이 PC의 로컬 빌드 값을 적었으나 2026-12-20에 시연 서버 컨테이너에서 다시 읽었습니다(아래 "2026-12-20 확인").
- **Debian 계열 패키지의 판 번호**: Debian은 보안 수정을 상류 판 번호를 올리지 않고 `+debNuN`으로 덧붙입니다. 상류 판 범위와 바로 견주면 틀릴 수 있습니다. 표에는 Debian이 낸 판 번호 그대로 적었습니다.
- **prometheus 이미지의 기반 OS**: busybox 변형이라 셸이 없어 `os-release`를 읽지 못했습니다.
- **플러그인·라이브러리**: Guacamole 확장 jar, Tomcat 안의 라이브러리, 이미지 안 Go 실행 파일의 의존 모듈은 읽지 않았습니다(제품 단위까지만).
- **netlab·gear/remote의 테스트용 compose**: `plant/netlab/compose.yaml`, `plant/showcase/gear/remote/compose.yaml`은 같은 제품을 태그만으로 쓰는 개발 PC 쪽 사본이라 표에 넣지 않았습니다(시연 서버에서 돌지 않습니다).

## 2차 범위

우리 앱의 파이썬 의존성(`uv.lock`: agents, common, erp, gw, hub, mes, netlab/dlp)과 화면 의존성(`package-lock.json`)은 이 표에 넣지 않았습니다(`[[second_scope]]` 두 줄).

## 받은 이미지

digest로 받은 이미지 19개의 크기 합계는 약 8.65GB입니다(`docker image inspect`의 Size 합). 이 가운데 mssql(2.2GB), grafana(2.0GB), guacamole(1.1GB)이 큽니다. 일부는 이 PC에 이미 있었습니다.

## 2026-12-20 확인

### 시연 서버 컨테이너에서 읽은 판(읽기 전용)

AWS Systems Manager로 시연 서버 인스턴스에 `docker ps`, `docker exec ... apk list -I` 또는 `dpkg -l`, `/etc/os-release`, `/etc/debian_version`, `docker image inspect`만 실행했습니다. 쓰기·재시작·pull은 하지 않았습니다. 컨테이너 이름은 모두 `plant-showcase-*`였습니다.

- 로컬 빌드 값으로 적었던 장비·앱 패키지 줄(nftables, tcpdump, dnsmasq, busybox-extras, python, xrdp, xorgxrdp, dlp의 python·milter·pypdf, 앱 이미지의 nftables·postgresql-client-15·dnsmasq-base)은 시연 서버 값이 로컬 값과 모두 같았습니다. 그래서 `version`은 바뀐 것이 없고 `how`와 `server_check`만 서버 기준으로 고쳤습니다.
- 서버에서 확인하지 못한 것: `init-openssl`, `init-python`(`plant-showcase-gear-init-1`은 일회성이라 종료된 컨테이너여서 `docker exec`를 쓸 수 없었습니다). 값은 로컬 빌드 값 그대로입니다. 같은 Alpine 3.22 계열인 `plant-showcase-gear-pc-1`의 openssl은 3.5.9-r0이어서 서버의 init 이미지도 3.5.10이 아닐 수 있습니다(추정).
- 이름만 같은 이미지(caddy, node-exporter, alpine, guacd, mssql, mailpit)는 서버 컨테이너의 이미지 digest가 표와 모두 같았습니다.
- 서버에서 빌드한 이미지(ECR의 `plant-showcase:gear-*`, `app-*`, `llama-*`)는 digest가 서버에서 만든 것이라 표의 기반 이미지 digest와 견줄 수 없어 견주지 않았습니다. 기반 OS 판(Alpine 3.22.8, Debian 12.15·13.8, Ubuntu 24.04.x)은 컨테이너 안에서 읽어 표와 같음을 확인했습니다.
- 표와 어긋나는 점: relay 컨테이너(`boky/postfix`)의 `/etc/debian_version`은 13.7이고 rspamd 컨테이너는 13.8입니다. 표는 `13(trixie)`로 적어 두었으므로 어긋나지는 않습니다.
- 서버에서 읽지 않은 것: llama-server 판(Dockerfile 태그 b13171을 그대로 둠), Guacamole 웹앱 jar의 판, SQL Server 빌드 번호(digest 일치로 대신함).

### CPE 이름 확인 방법

- NVD CPE API 2.0(`https://services.nvd.nist.gov/rest/json/cpes/2.0`)의 `cpeMatchString`(`cpe:2.3:a:<업체>:<제품>` 이름 질의와 `...:<판>` 판 질의)과 `keywordSearch`만 사용했습니다. CVE API(`/cves/2.0`)와 OSV는 열지 않았습니다.
- 열쇠 없이 요청마다 7초 넘게 쉬었고(30초 5건 제한), User-Agent는 일반 이름(`cpe-name-check/1.0`)만 썼습니다.
- 받은 응답은 scratchpad `cpe/` 폴더(요청마다 `*.json`, 요약 `_summary*.tsv`와 `_run*.log`)에 남겼습니다.
- `cpe_status`: 사전에 이름이 있으면 "사전 확인", 없으면 "사전에 없음"(이것도 결과)입니다. `cpe_version_in_dict`는 상류 판으로 줄인 값(예: 3.12.16-r0은 3.12.16)이 사전에 있는지입니다. 같은 제품의 다른 이름은 `cpe_alt`에 적었습니다.
- 줄마다 `scope`를 더했습니다. 개발 PC의 감시 묶음과 `latest` 태그 줄 7개는 "대상 아님(개발 PC)", 나머지 49개는 "대상"입니다.

### 결과로 남은 것

- 사전에 없음 6줄: `node-exporter`(prometheus:node_exporter 0건), `fw-nftables`·`app-nftables`(netfilter:nftables 0건, 키워드 nftables는 google:nftables 3건뿐이고 다른 제품), `guacd`(apache:guacamole_server 0건, 사전에는 apache:guacamole만 있음), `desktop-xorgxrdp`(0건), `dlp-milter`(pymilter 0건).
- 이름이 바뀐 것: `rspamd`의 업체 이름이 rspamd가 아니라 `rspamd_project`였습니다. 사전 확인 49줄 중 나머지 48줄은 처음 적은 이름이 그대로 사전에 있었습니다.
- 판이 사전에 없는 제품이 많습니다(예: caddy 2.11.9, mailpit 1.35.0, nodejs 22.24.0, postgresql 16.16, uv 0.12.17, grafana 13.4.0, llama.cpp b13171). 사전의 판 목록이 최신 판을 따라가지 못하는 것으로 보이며(추정), 이 경우 NVD가 판을 범위로 적는 CVE에서야 해당 여부가 나옵니다.
- OS는 사전에 큰 판(예: debian_linux 12.0·13.0, ubuntu_linux 22.04·24.04의 lts 항목)만 있고 점 판(12.15, 22.04.5)은 없습니다. Alpine은 3.18.12, 3.22.8, 3.24.4가 있고 3.25.1은 없습니다.
- 같은 제품에 이름이 둘인 것: Guacamole(`apache:guacamole`과 옛 `guac-dev:guacamole`), 마이크로소프트(`sql_server_2022`와 `sql_server`의 2022 판), xrdp(`neutrinolabs:xrdp`와 옛 `xrdp:xrdp`), pypdf(`pypdf_project:pypdf`와 `pypdf2_project:pypdf2`).

### 확인하지 못한 것

- `llama.cpp`의 `ggerganov`, `ggml-org` 업체 이름은 질의하지 않았습니다(`ggml:llama.cpp`는 사전에 있음).
- Debian 덧붙임 판(`+debNuN`)이 사전의 상류 판과 어떻게 대응하는지는 사전만으로 알 수 없어 보지 않았습니다.
- 사전의 deprecated 표시는 항목마다 있으나(예: pypdf 5.4.0) 어느 이름을 쓸지는 정하지 않았습니다.
