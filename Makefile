.DEFAULT_GOAL := help
.PHONY: help install hooks lint format typecheck test check build run ensure-iceberg-tables test-pdb test-debug up down psql migrate migration test-db migration-check buckets migrate-image airflow-recreate dags-check dag-test dag-pause dags-verify spark-check test-spark load-dims load-dim-date dedupe-load-obs derive-transitions upsert-sessions copy-dims agg-occupancy lake-compact lake-expire lake-list-orphans lake-remove-orphans backend-install backend-lint backend-typecheck backend-test backend-django-check backend-check backend-run backend-up backend-down backend-migrate backend-migrate-image backend-migration-check backend-schema web-install web-lint web-format web-typecheck web-test web-build web-check web-run web-up web-down web-types

TAG ?= dev
# Spark 테스트를 나눠 돌릴 워커 수. 0이면 나누지 않는다. CI는 러너의 코어 수에 맞춰 넘긴다
SPARK_TEST_WORKERS ?= 2
COMPOSE := docker compose -f infra/compose.node-a.yaml --env-file .env

help:            ## 타깃 목록
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-12s %s\n", $$1, $$2}'

install:         ## 의존성 설치 (dev, spark 포함)
	uv sync --all-extras

hooks:           ## git 훅 설치: 커밋 시 ruff 등, push 시 make check (clone 후 1회)
	uv run pre-commit install --hook-type pre-commit --hook-type pre-push

lint:            ## ruff 검사 + 포맷 확인
	uv run ruff check .
	uv run ruff format --check .

format:          ## ruff 자동 수정 + 포맷
	uv run ruff check --fix .
	uv run ruff format .

typecheck:       ## mypy
	uv run mypy

test:            ## pytest. 예: make test ARGS="-k cli"
	uv run pytest $(ARGS)

test-db:         ## DB 테스트 (make up 필요)
	uv run pytest -m db tests/db $(ARGS)

test-debug:      ## 첫 실패에서 멈추고 로컬 변수·전체 출력 표시
	uv run pytest -x -vv -l -s --tb=long $(ARGS)

test-pdb:        ## 첫 실패 지점에서 pdb 진입
	uv run pytest -x --pdb $(ARGS)

check: lint typecheck test   ## CI와 동일한 전체 검사

build:           ## eonje 이미지 빌드
	docker build -f docker/tasks/collector/Dockerfile -t eonje-collector:$(TAG) .
	docker build -f docker/airflow/Dockerfile -t eonje-airflow:$(TAG) docker/airflow
	docker build -f docker/tasks/spark/Dockerfile -t eonje-spark:$(TAG) .
	docker build -f docker/backend/Dockerfile -t eonje-backend:$(TAG) backend
	docker build -f docker/web/Dockerfile -t eonje-web:$(TAG) web

run:             ## job 실행. 예: make run JOB=fetch-delta RUN_ID=manual__x RUN_AFTER=2026-10-28T01:10:00+00:00
	$(if $(and $(JOB),$(RUN_ID),$(RUN_AFTER)),,$(error usage: make run JOB=<job> RUN_ID=<id> RUN_AFTER=<ISO 8601 with offset like 2026-10-28T01:10:00+00:00>))
	uv run python -m eonje.cli $(JOB) --run-id $(RUN_ID) --run-after $(RUN_AFTER)

# web 컨테이너는 make up이 띄우지 않는다: 개발은 make web-run(개발 서버)이 3000번을 쓴다.
# 운영의 배포 스크립트는 compose를 직접 불러 web까지 띄운다. 이 PC에서 컨테이너로 보려면 make web-up
up:              ## 로컬 인프라 시작 (web 컨테이너 제외: make web-up). 일부만: make up SERVICES=postgres
	$(COMPOSE) up -d --wait $(if $(strip $(SERVICES)),$(SERVICES),--scale web=0)

down:            ## 로컬 인프라 중지 (데이터 볼륨 유지)
	$(COMPOSE) down

psql:            ## eonje DB에 psql 접속
	$(COMPOSE) exec postgres psql -U eonje -d eonje

migrate:         ## 마이그레이션 적용 (head까지)
	uv run alembic upgrade head

migration:       ## 새 리비전 생성. 예: make migration MSG="add dim tables"
	uv run alembic revision --autogenerate -m "$(MSG)"

migration-check: ## models.py와 마이그레이션이 일치하는지 (DB 필요)
	uv run alembic check

buckets:         ## 원본·웨어하우스 버킷 생성 (이미 있으면 성공으로 봄)
	$(COMPOSE) exec -T seaweedfs sh -c 'for b in "$${EONJE_RAW_BUCKET:-eonje-raw}" "$${EONJE_WAREHOUSE_BUCKET:-eonje-warehouse}"; do out=$$(echo "s3.bucket.create -name $$b" | weed shell 2>&1); echo "$$out"; case "$$out" in *"created bucket"*|*"already exists"*) ;; *) exit 1 ;; esac; done'

migrate-image:   ## 이미지 안의 마이그레이션 적용 (CD와 같은 경로). make build 먼저
	$(COMPOSE) run --rm migrate

airflow-recreate: ## Airflow 서비스를 다시 만든다 (.env 변경, make build 후 새 이미지 반영)
	$(COMPOSE) up -d --force-recreate airflow-api-server airflow-scheduler airflow-dag-processor

dags-check:      ## Airflow 컨테이너에서 DAG import 오류 확인 (make up 필요)
	$(COMPOSE) exec airflow-dag-processor airflow dags list-import-errors

# MSYS_NO_PATHCONV: Windows Git Bash가 /opt/... 인자를 C:/Program Files/Git/opt/...로 바꾸지 않게 (Linux에선 무시됨)
dags-verify:     ## Airflow 이미지로 DAG 무결성 검사 (CI와 같음, DB 불필요). make build 먼저
	MSYS_NO_PATHCONV=1 docker run --rm -v "$(CURDIR)/dags:/opt/airflow/dags:ro" \
		-v "$(CURDIR)/docker/airflow/check_dags.py:/opt/airflow/check_dags.py:ro" \
		eonje-airflow:$(TAG) python /opt/airflow/check_dags.py /opt/airflow/dags

dag-test:        ## DAG를 켜지 않고 한 번 실행. 예: make dag-test DAG=ev_status_10min
	$(if $(DAG),,$(error usage: make dag-test DAG=<dag_id>))
	$(COMPOSE) exec airflow-scheduler airflow dags test $(DAG)

dag-pause:       ## DAG 끄기 (실수로 켰을 때). 예: make dag-pause DAG=ev_status_10min
	$(if $(DAG),,$(error usage: make dag-pause DAG=<dag_id>))
	$(COMPOSE) exec airflow-scheduler airflow dags pause $(DAG)

spark-check:     ## Spark 경로 확인: executor 계산 + Iceberg 카탈로그 (make build 후)
	$(COMPOSE) run --rm -T spark-check < /dev/null

ensure-iceberg-tables:  ## Iceberg 테이블 생성·컬럼 추가 (make build, make buckets 후)
	$(COMPOSE) run --rm -T ensure-iceberg-tables < /dev/null

load-dims:       ## 마스터 full run을 차원 테이블에 반영 (make build, make ensure-iceberg-tables 후)
	$(COMPOSE) run --rm -T load-dims < /dev/null

load-dim-date:   ## 공휴일을 받아 날짜 차원(core.dim_date)을 맞춘다 (make build, make ensure-iceberg-tables 후)
	$(COMPOSE) run --rm -T load-dim-date < /dev/null

# 레포를 마운트해 이미지 안의 Java·pyspark로 돌린다 (Windows에 Java가 필요 없다).
# pytest와 pytest-xdist는 이미지에 없어서 볼륨(eonje-pytest)에 한 번만 설치해 둔다.
# --python: 마운트한 레포의 .venv(Windows용)를 uv가 집지 않게 이미지의 파이썬을 지정한다.
# 워커마다 Spark(JVM)가 하나씩 뜨고 Iceberg 임시 폴더도 따로라 서로 섞이지 않는다
test-spark:      ## Spark 테스트 (make build 먼저). 예: make test-spark ARGS="-k dims" SPARK_TEST_WORKERS=4
	MSYS_NO_PATHCONV=1 docker run --rm --user root -e PYTHONDONTWRITEBYTECODE=1 \
		-v "$(CURDIR):/work" -w /work -v eonje-pytest:/opt/pytest \
		--entrypoint sh eonje-spark:$(TAG) -c \
		'[ -d /opt/pytest/xdist ] || uv pip install -q --python /app/.venv/bin/python --target /opt/pytest "pytest>=8" "pytest-xdist>=3"; \
		 PYTHONPATH=/opt/pytest python -m pytest -p no:cacheprovider -m spark -n $(SPARK_TEST_WORKERS) tests/spark $(ARGS)'

dedupe-load-obs: ## 원본 run을 관측(stg.obs_status)으로 적재 (make build, make ensure-iceberg-tables 후)
	$(COMPOSE) run --rm -T dedupe-load-obs < /dev/null

derive-transitions: ## 관측에서 전이(core.evt_transition)를 만들고 charger_state 갱신 (make dedupe-load-obs 후)
	$(COMPOSE) run --rm -T derive-transitions < /dev/null

upsert-sessions: ## 전이에서 세션(core.fact_session)을 만든다 (make derive-transitions 후)
	$(COMPOSE) run --rm -T upsert-sessions < /dev/null

copy-dims:	## 차원의 현재 버전을 마트(station, charger)로 복사한다 (make load-dims, make backend-migrate 후)
	$(COMPOSE) run --rm -T copy-dims < /dev/null

agg-occupancy:	## 점유 집계를 계산해 마트(agg_*)를 바꾼다. 기간의 기준: make agg-occupancy RUN_AFTER=2026-11-09T00:00:00+00:00
	$(COMPOSE) run --rm -T $(if $(RUN_AFTER),-e RUN_AFTER=$(RUN_AFTER)) agg-occupancy < /dev/null

lake-compact:    ## 관측·전이의 지난 날짜 파일을 합친다 (용량은 lake-expire까지 가야 준다)
	$(COMPOSE) run --rm -T -e LAKE_JOB=lake-compact lake-maintenance < /dev/null

lake-expire:     ## 보존 기간이 지난 Iceberg 스냅샷과 그 파일을 지운다
	$(COMPOSE) run --rm -T -e LAKE_JOB=lake-expire lake-maintenance < /dev/null

lake-list-orphans: ## 어느 스냅샷에도 없는 파일의 목록만 본다 (지우지 않는다)
	$(COMPOSE) run --rm -T -e LAKE_JOB=lake-list-orphans lake-maintenance < /dev/null

lake-remove-orphans: ## 어느 스냅샷에도 없는 3일 넘은 파일을 지운다
	$(COMPOSE) run --rm -T -e LAKE_JOB=lake-remove-orphans lake-maintenance < /dev/null

# backend는 별도 uv 프로젝트다 (backend/.venv). 검사가 Django 설정을 읽으므로 비밀 키가 필요하다.
# 아래 값은 검사용이고 비밀이 아니다. 환경에 이미 값이 있으면 그것을 쓴다
backend-typecheck backend-test backend-django-check backend-check backend-migrate backend-migrate-image backend-migration-check backend-schema: export DJANGO_SECRET_KEY ?= check-only-not-a-secret
# 개발 서버는 디버그로 띄운다 (비밀 키 없이 돌고, 코드를 저장하면 다시 읽는다)
backend-run: export DJANGO_DEBUG ?= 1

backend-install: ## backend 의존성 설치 (backend/.venv)
	cd backend && uv sync

backend-lint:    ## backend ruff 검사 + 포맷 확인
	cd backend && uv run ruff check . && uv run ruff format --check .

backend-typecheck: ## backend mypy
	cd backend && uv run mypy

backend-test:    ## backend pytest. 예: make backend-test ARGS="-k health"
	cd backend && uv run pytest $(ARGS)

backend-django-check: ## backend Django 설정·URL 검사 (manage.py check)
	cd backend && uv run python manage.py check

backend-migrate: ## backend 마이그레이션 적용: mart 스키마를 만들고 migrate (make up 필요)
	cd backend && uv run python manage.py ensure_schema && uv run python manage.py migrate

backend-migrate-image: ## 이미지 안의 backend 마이그레이션 적용 (CD와 같은 경로). make build, make up 먼저
	$(COMPOSE) run --rm -T backend-migrate < /dev/null

backend-migration-check: ## backend 모델과 마이그레이션이 일치하는지
	cd backend && uv run python manage.py makemigrations --check --dry-run

backend-schema:  ## backend API 스펙 파일을 다시 만든다 (backend/schema.yaml). API를 바꾸면 돌리고 함께 커밋한다
	cd backend && uv run python manage.py spectacular --validate --fail-on-warn --file schema.yaml

backend-check: backend-lint backend-typecheck backend-django-check backend-migration-check backend-test ## backend 검사 전부 (CI와 같음)

backend-run:     ## backend 개발 서버. http://127.0.0.1:8000/healthz
	cd backend && uv run python manage.py runserver

backend-up:      ## backend 컨테이너만 다시 시작 (make build 먼저). http://127.0.0.1:8000/healthz
	$(COMPOSE) up -d --wait backend

backend-down:    ## backend 컨테이너만 중지·삭제
	$(COMPOSE) rm -sf backend

# Next는 기본으로 사용 통계를 Vercel에 보낸다. 끈다
web-install web-lint web-format web-typecheck web-test web-build web-check web-run web-types: export NEXT_TELEMETRY_DISABLED ?= 1

web-install:     ## web 의존성 설치 (web/node_modules). Node 26, pnpm 12 필요
	cd web && pnpm install --frozen-lockfile

web-lint:        ## web ESLint + Prettier 확인
	cd web && pnpm lint && pnpm format:check

web-format:      ## web Prettier로 고쳐 쓰기
	cd web && pnpm format

web-typecheck:   ## web 타입 검사 (tsc)
	cd web && pnpm typecheck

web-test:        ## web 테스트 (Vitest). 예: make web-test ARGS="tests/app/healthz.test.ts"
	cd web && pnpm test $(ARGS)

web-build:       ## web 운영 빌드 (.next/standalone)
	cd web && pnpm build

web-check: web-lint web-typecheck web-test web-build ## web 검사 전부 (CI와 같음)

# backend의 개발 서버가 떠 있어야 한다 (make backend-run). 도구는 web/의 의존성이 아니다:
# TypeScript 5를 요구해서 웹의 6 고정과 부딪친다. dlx로 따로 돌린다
SCHEMA_URL ?= http://127.0.0.1:8000/schema

web-types:       ## web의 API 타입을 backend의 스펙에서 다시 만든다 (web/src/api/schema.d.ts). make backend-run 먼저
	cd web && pnpm dlx openapi-typescript@7.13.0 $(SCHEMA_URL) -o src/api/schema.d.ts

# web 개발 서버가 부를 backend. 비우면 web/src/env.ts의 기본값(http://127.0.0.1:8000)이다.
# 운영의 실제 데이터로 보려면 노드의 Tailscale 주소를 넘긴다 (조회만 한다). 주소는 저장소에 적지 않는다
API ?=
ifneq ($(strip $(API)),)
web-run: export API_BASE_URL := $(strip $(API))
endif

web-run:         ## web 개발 서버. http://127.0.0.1:3000. 부를 backend는 API=http://<주소>:8000 (없으면 make backend-run의 것)
	cd web && pnpm dev

web-up:          ## web 컨테이너 시작 (make up은 띄우지 않는다. make build 먼저). http://127.0.0.1:3000
	$(COMPOSE) up -d --wait web

web-down:        ## web 컨테이너만 중지·삭제 (make web-run이 3000번을 쓰려면 먼저 내린다)
	$(COMPOSE) rm -sf web
