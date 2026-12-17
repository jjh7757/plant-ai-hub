#!/usr/bin/env bash
# 장비 이미지의 목록과 내용 해시 태그. 서버에서는 짓지 않는다: Actions 가 ECR 에 올리고 서버는 받기만 한다.
#   bash images.sh tags            GEAR_TAG_<이름>=gear-<이름>-<해시12> 줄(Actions 가 gear/images.env 로 써서 앱 이미지에 담는다)
#   bash images.sh build           로컬: plant-gear:<이름>-local 로 짓는다(compose 의 기본 이미지 이름)
#   bash images.sh push <저장소>    Actions: 그 저장소에 같은 태그가 없을 때만 짓고 올린다(태그 변경 불가 저장소)
# 태그는 들어가는 파일의 내용 해시다: 파일이 그대로면 태그도 그대로여서 다시 짓지 않는다. 바탕 이미지는 Dockerfile 에 판과 sha256 으로 고정했다.
set -euo pipefail
G=$(cd "$(dirname "$0")" && pwd)
P=$(cd "$G/../.." && pwd)  # plant

# 이름|Dockerfile|빌드 문맥|해시에 넣는 것(Dockerfile 이 COPY 하는 것 모두). 경로는 plant 기준
IMAGES='
init|showcase/gear/init/Dockerfile|showcase/gear|showcase/gear/init showcase/gear/hosts showcase/gear/remote/gen_secrets.py showcase/gear/remote/Caddyfile
fw|showcase/gear/fw/Dockerfile|.|showcase/gear/fw netlab/fw/nftables.conf showcase/gear/box/box.sh
app|showcase/gear/app/Dockerfile|showcase/gear|showcase/gear/app showcase/gear/hosts showcase/gear/box/box.sh
dns|showcase/gear/dns/Dockerfile|showcase/gear|showcase/gear/dns showcase/gear/box/box.sh
postfix|showcase/gear/postfix/Dockerfile|showcase/gear|showcase/gear/postfix showcase/gear/box/box.sh
dlp|showcase/gear/dlp/Dockerfile|.|showcase/gear/dlp netlab/dlp/dlpgate netlab/dlp/policy.toml netlab/dlp/approvals.toml netlab/dlp/registry.toml showcase/gear/box/box.sh
rspamd|showcase/gear/rspamd/Dockerfile|.|showcase/gear/rspamd netlab/rspamd showcase/gear/box/box.sh
mailpit|showcase/gear/mailpit/Dockerfile|showcase/gear|showcase/gear/mailpit showcase/gear/box/box.sh
client|showcase/gear/client/Dockerfile|.|showcase/gear/client netlab/dlp/fixtures.py showcase/gear/mail/send.py showcase/gear/box/box.sh
guacdb|showcase/gear/remote/Dockerfile.db|showcase/gear|showcase/gear/remote/Dockerfile.db showcase/gear/remote/pg_hba.conf showcase/gear/remote/pg_ident.conf
guacamole|showcase/gear/remote/Dockerfile.guacamole|showcase/gear|showcase/gear/remote/Dockerfile.guacamole showcase/gear/remote/start-guacamole.sh showcase/gear/box/box.sh
desktop|showcase/gear/desktop/Dockerfile|.|showcase/gear/desktop netlab/dlp/fixtures.py showcase/gear/mail showcase/gear/box/box.sh
attacker|showcase/gear/remote/Dockerfile.attacker|showcase/gear|showcase/gear/remote/Dockerfile.attacker showcase/gear/remote/breach.py showcase/gear/remote/attacker-jobs showcase/gear/box/box.sh
'

each() { echo "$IMAGES" | grep '|'; }

hash() {  # 들어가는 파일의 경로와 내용으로 만든 해시 12자리
	# shellcheck disable=SC2086 # 위 표의 경로들
	(cd "$P" && find $1 -type f ! -path '*/__pycache__/*' ! -name '*.pyc' | LC_ALL=C sort | while IFS= read -r f; do
		printf '%s %s\n' "$(sha256sum < "$f" | cut -c1-64)" "$f"
	done) | sha256sum | cut -c1-12
}

tag() { echo "gear-$1-$(hash "$2")"; }

case ${1:-} in
tags)
	each | while IFS='|' read -r n _ _ in; do echo "GEAR_TAG_$(echo "$n" | tr a-z A-Z)=$(tag "$n" "$in")"; done
	;;
build)
	each | while IFS='|' read -r n df ctx _; do
		echo "== $n"
		docker build -q -t "plant-gear:$n-local" -f "$P/$df" "$P/$ctx" >/dev/null
	done
	;;
push)
	repo=${2:?저장소 주소}
	name=${repo#*/}
	each | while IFS='|' read -r n df ctx in; do
		t=$(tag "$n" "$in")
		if aws ecr describe-images --repository-name "$name" --image-ids "imageTag=$t" >/dev/null 2>&1; then echo "있음: $t"; continue; fi
		echo "== 짓고 올림: $t"
		docker buildx build --platform linux/amd64 --provenance=false --push -t "$repo:$t" -f "$P/$df" "$P/$ctx"
	done
	;;
*)
	echo "쓰는 법: $0 tags | build | push <저장소>" >&2
	exit 2
	;;
esac
