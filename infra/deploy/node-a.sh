#!/usr/bin/env bash
# eonje-a에서 스택을 주어진 커밋 sha의 이미지로 갱신한다.
# CD가 이 파일을 서버에 복사한 뒤 deploy 계정으로 실행한다:  ssh deploy@eonje-a "bash eonje/infra/deploy/node-a.sh <sha>"
# (bash -s로 표준입력에 흘려 넣지 않는다: docker compose run/exec가 남은 스크립트를 표준입력으로 먹어 버린다)
#
# 순서: 비밀 키 확인 → 이미지 받기 → backend 설정 확인 → 저장소 기동 → 실행 중인 태스크 대기
#       → 마이그레이션(Alembic, 마트) → 버킷(원본·웨어하우스) → 전체 기동(헬스체크 대기. backend 포함)
#       → Iceberg 테이블 → Spark 확인
# 마이그레이션이나 기동이 실패하면 여기서 멈추고 image.env는 직전 성공 sha를 유지한다.
# 롤백은 직전 sha(image.env.prev)로 다시 배포하면 된다.
set -euo pipefail

sha="${1:?usage: node-a.sh <40-char commit sha>}"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "not a full commit sha: $sha" >&2; exit 2; }

cd "$HOME/eonje"
[[ -f .env ]] || { echo "missing ~/eonje/.env (managed on the server by hand)" >&2; exit 2; }
# 마트 마이그레이션(backend-migrate)은 DJANGO_SECRET_KEY 없이는 설정을 읽지 못한다.
# 이미지를 받고 Alembic을 적용한 뒤에야 멈추지 않게 맨 앞에서 본다. 값은 출력하지 않는다
grep -Eq "^DJANGO_SECRET_KEY=[\"']?[^\"'[:space:]]" .env \
  || { echo "DJANGO_SECRET_KEY is missing or empty in ~/eonje/.env" >&2; exit 2; }

echo "EONJE_IMAGE_TAG=$sha" > image.env.next
compose=(docker compose
  -f infra/compose.node-a.yaml -f infra/compose.node-a.prod.yaml
  --env-file .env --env-file image.env.next)

# collector는 tools 프로필(migrate)에서만 쓰여 기본 pull 대상이 아니다
"${compose[@]}" --profile tools pull

# backend가 설정을 읽지 못하면 up --wait가 다른 서비스를 다 바꾼 뒤에야 unhealthy로 끝난다.
# 아무것도 바꾸기 전에 backend 서비스의 환경으로 설정을 읽혀 본다. 값은 출력되지 않는다
echo "backend settings check"
"${compose[@]}" run --rm -T --no-deps --entrypoint python backend manage.py check < /dev/null

"${compose[@]}" up -d --wait postgres seaweedfs

# Airflow가 띄운 태스크 컨테이너(compose 프로젝트 라벨이 없는 eonje 이미지)가 돌고 있으면 끝날 때까지 기다린다.
# 마이그레이션과 Airflow 재시작이 수집 중인 태스크를 끊지 않게 한다.
# 상태 변경분 수집의 execution_timeout(기본 5분)만큼 기다리고, 그래도 남아 있으면 그냥 배포한다.
# 마스터 수집(KST 03:11, 최대 20분)은 다 기다리지 못하므로 KST 03:05~03:35에는 배포하지 않는다.
running_tasks() {
  docker ps --format '{{.Image}} {{.Label "com.docker.compose.project"}}' \
    | awk '$2 == "" && $1 ~ /eonje-/' | wc -l
}
for _ in $(seq 60); do
  n=$(running_tasks)
  [[ "$n" -eq 0 ]] && break
  echo "waiting for $n running task container(s)"
  sleep 5
done
[[ "$(running_tasks)" -eq 0 ]] || echo "task containers still running after 5 min; deploying anyway" >&2

"${compose[@]}" run --rm -T migrate < /dev/null
# 마트(Django): mart 스키마를 만들고 migrate. Alembic과 스키마가 달라 서로 기대지 않는다
echo "mart migrations"
"${compose[@]}" run --rm -T backend-migrate < /dev/null

# 버킷이 이미 있으면 weed shell이 0이 아닌 코드로 끝날 수 있다. 판단은 출력으로 하고,
# set -e가 출력을 보여 주기도 전에 스크립트를 끝내지 않게 || true를 붙인다
echo "ensure buckets"
bucket_out=$("${compose[@]}" exec -T seaweedfs sh -c '
  for b in "${EONJE_RAW_BUCKET:-eonje-raw}" "${EONJE_WAREHOUSE_BUCKET:-eonje-warehouse}"; do
    echo "s3.bucket.create -name $b" | weed shell
  done' 2>&1 < /dev/null) || true
echo "$bucket_out"
ok=$(grep -cE "created bucket|already exists" <<< "$bucket_out" || true)
[[ "$ok" -eq 2 ]] || { echo "bucket check failed" >&2; exit 1; }

"${compose[@]}" up -d --wait --remove-orphans

echo "ensure iceberg tables"
timeout 300 "${compose[@]}" run --rm -T ensure-iceberg-tables < /dev/null

echo "spark check"
timeout 300 "${compose[@]}" run --rm -T spark-check < /dev/null

# 성공했을 때만 태그 파일을 갱신한다
[[ -f image.env ]] && cp image.env image.env.prev
mv image.env.next image.env
"${compose[@]/image.env.next/image.env}" ps

# 일주일 넘게 안 쓰인 이미지 정리 (지금 쓰는 이미지는 남는다)
docker image prune -af --filter "until=168h" >/dev/null
echo "deployed $sha"
