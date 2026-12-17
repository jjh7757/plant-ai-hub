#!/usr/bin/env bash
# 시연 서버의 명령 하나(/usr/local/bin/plant-showcase). EC2 user_data(bootstrap)가 설치하고, GitHub Actions가 SSM으로 부른다(root).
#
#   plant-showcase deploy <앱 이미지 태그> <추론 서버 이미지 태그>   이미지 받기 → 구성 파일 꺼내기 → server/deploy.sh
#   plant-showcase reseed                                             server/reseed.sh(시드를 처음 상태로)
#   plant-showcase status                                             컨테이너 상태·메모리
#
# 이 파일은 이미지 밖(서버)에 있으므로 하는 일을 최소로 둔다: ECR에서 이미지를 받아 그 안의 plant/showcase·plant/db를 꺼내고,
# 나머지는 꺼낸 스크립트(이미지와 같은 커밋)에 맡긴다. 설정은 /opt/plant-showcase/showcase.conf(비밀 아님, bootstrap이 씀).
set -euo pipefail

BASE=/opt/plant-showcase
CONF="$BASE/showcase.conf"
[ -r "$CONF" ] || { echo "설정 파일이 없습니다: $CONF" >&2; exit 1; }
# shellcheck disable=SC1090
. "$CONF"

ecr_login() {
  aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${ECR_REPO_URL%%/*}" >/dev/null
}

extract() {  # 이미지 안의 plant/showcase·plant/db를 $BASE/app으로(통째로 바꾼다)
  local image=$1 tmp cid
  tmp=$(mktemp -d "$BASE/.extract.XXXX")
  cid=$(docker create "$image")
  docker cp "$cid:/app/plant/showcase" "$tmp/showcase"
  docker cp "$cid:/app/plant/db" "$tmp/db"
  docker rm "$cid" >/dev/null
  rm -rf "$BASE/app.old"
  [ -d "$BASE/app" ] && mv "$BASE/app" "$BASE/app.old"
  mv "$tmp" "$BASE/app"
  rm -rf "$BASE/app.old"
  chmod -R go-w "$BASE/app"
}

case "${1:-}" in
  deploy)
    app_tag=${2:?앱 이미지 태그}
    llama_tag=${3:?추론 서버 이미지 태그}
    [[ "$app_tag" =~ ^[A-Za-z0-9._-]+$ && "$llama_tag" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "태그 형식이 아닙니다" >&2; exit 2; }
    ecr_login
    docker pull -q "$ECR_REPO_URL:$app_tag"
    docker pull -q "$ECR_REPO_URL:$llama_tag"
    extract "$ECR_REPO_URL:$app_tag"
    exec bash "$BASE/app/showcase/server/deploy.sh" "$ECR_REPO_URL:$app_tag" "$ECR_REPO_URL:$llama_tag"
    ;;
  reseed)
    exec bash "$BASE/app/showcase/server/reseed.sh"
    ;;
  status)
    cd "$BASE/app/showcase"
    # 다시 만들지 않는 명령이지만 다른 곳과 같게 day.env(시연 날짜 기준일)도 넘긴다(이 파일은 서버에 따로 설치되므로 dayenv.sh를 읽지 않는다)
    DAYARGS=(); [ -f "$BASE/day.env" ] && DAYARGS=(--env-file "$BASE/day.env")
    docker compose --env-file "$BASE/runtime.env" --env-file "$BASE/secrets/showcase.env" ${DAYARGS[@]+"${DAYARGS[@]}"} ps --format 'table {{.Service}}\t{{.Status}}'
    docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'
    ;;
  *)
    echo "사용: plant-showcase deploy <앱 태그> <추론 태그> | reseed | status" >&2
    exit 2
    ;;
esac
