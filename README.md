# 언제충전 (eonje)

[![ci](https://github.com/jungyu333/eonje/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jungyu333/eonje/actions/workflows/ci.yml?query=branch%3Amain)

전기차 충전기의 **이력**을 쌓아 "이 충전소는 언제 비는가"에 답하는 서비스.

공식 API와 기존 앱은 충전기의 현재 상태만 보여준다. 언제충전은 전국 충전기 상태를
계속 수집해 충전소별 요일×시간대 점유 패턴, 장기 비정상 충전기, 빈 충전기가 있을 확률을
제공한다.

## 구조

```
환경부 EvCharger API → Airflow 수집 → 원본 Parquet (레이크) → Spark 정제 → Iceberg DW → 마트 (Postgres) → Django API → Next 웹
```

- 수집: 변경분 10분 주기 + 전체 1일 1회. 일 호출 한도 안에서 동작하도록 예산 관리
- 원본은 가공 없이 보존하고, 모든 정제·집계는 원본에서 재생성 가능
- DW는 SeaweedFS 위 Iceberg 테이블(팩트·디멘션), API가 읽는 집계와 현재 상태는 Postgres
- 파이프라인 코드 (`eonje/`)는 Airflow에 의존하지 않고, 태스크는 별도 컨테이너에서 실행

## 문서

- [요구사항](docs/requirements.md) — 무엇을 만들고 만들지 않는지, 수용 기준
- [설계](docs/design.md) — 아키텍처, 데이터 모델, 수집 전략, 기술 스택
- [화면 디자인](docs/web-design.md) — 화면 구조, 색, 글자, 부품, 말투. 그림은 `docs/web-design/`

## 로컬에서 수집 돌려 보기

필요한 것: [uv](https://docs.astral.sh/uv/), Docker, 공공데이터포털 EvCharger API 서비스 키.
날짜 차원(`make load-dim-date`)까지 돌리려면 같은 계정으로 "한국천문연구원_특일 정보"도 활용신청한다 (키는 같다).

**1. 설정**

```bash
make install
make hooks     # git 훅 설치 (아래 "자동 검사")
cp infra/.env.example .env
```

`.env`에서 `CHANGE_ME`와 빈 값을 채운다. 개발 PC에서는 호스트를 `127.0.0.1`로 바꾼다
(`localhost`는 Windows·Docker Desktop에서 IPv6로 먼저 붙어 멈출 수 있다).

```dotenv
EONJE_API_SERVICE_KEY=<발급받은 키>
EONJE_DATABASE_URL=postgresql+psycopg://eonje:<EONJE_DB_PASSWORD>@127.0.0.1:5432/eonje
EONJE_S3_ENDPOINT_URL=http://127.0.0.1:8333
EONJE_S3_ACCESS_KEY=<임의 값>
EONJE_S3_SECRET_KEY=<임의 값>
```

S3 키는 SeaweedFS가 이 값으로 계정을 만들므로 아무 값이나 정하면 된다. 비어 있으면 빈 키로 열린 저장소가
뜨지 않도록 compose가 멈춘다. 그래서 `make up SERVICES=postgres`처럼 S3를 안 쓰는 명령도 키를 먼저 채워야 한다.

**2. 인프라와 스키마**

```bash
make up        # Postgres + SeaweedFS
make migrate   # eonje DB에 테이블 생성
make buckets   # 원본·웨어하우스 버킷 생성 (이미 있으면 그대로 성공)
```

- SeaweedFS는 호스트의 8888 포트(filer UI)를 쓴다. Jupyter가 이 포트를 쓰고 있으면 SeaweedFS가 뜨지 못한다.
  Jupyter를 끄거나 다른 포트로 띄운 뒤 `make up`을 다시 한다
- 첫 `make up`이 실패했으면 볼륨을 지우고 다시 띄운다. Postgres 초기화 스크립트(`infra/postgres/init.sh`)는
  데이터 폴더가 비어 있을 때만 돌아서, 실패한 채로 남은 볼륨에서는 다시 돌지 않는다

  ```bash
  docker compose -f infra/compose.node-a.yaml --env-file .env down -v   # Postgres·SeaweedFS·Airflow 로그·Spark 작업 폴더 볼륨을 모두 지운다
  make up
  ```

  **개발 PC에서만 한다.** 운영 노드에서는 금지다: 수집한 원본과 DW가 함께 지워지고, 지나간 수집은 다시 받을 수 없다

**3. 수집 1회**

```bash
# RUN_AFTER는 지금 시각(UTC). PowerShell: (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ss+00:00")
make run JOB=fetch-delta RUN_ID=manual__1 RUN_AFTER=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)
```

- `RUN_AFTER`는 Airflow의 `run_after` 자리다. 수집 시각과 날짜 파티션(KST)이 이 값으로 정해진다
- API는 지금부터 최근 10분(`EONJE_STATUS_PERIOD_MIN`)만 주므로, `RUN_AFTER`가 지금과 그보다 멀면 받지 않는다
- 완료된 run은 다시 받지 않는다. 같은 `RUN_ID`로 다시 돌리면 호출 없이 끝나므로, 다시 수집하려면 새 `RUN_ID`를 쓴다
- 종료 코드: `0` 수집 완료 또는 이미 완료된 run, `99` 건너뜀(예산 소진, 늦은 `RUN_AFTER`), `1` 실패, `2` 사용법·설정 오류

**4. 결과 확인**

- 원본: `eonje-raw/charger_status/dt=<KST 날짜>/run=<run_key>/` 아래 `page=NNN.parquet`와
  `_manifest.json`. manifest가 있어야 완료된 run이다
- 호출 기록: `make psql` 후 `SELECT * FROM api_call_log ORDER BY id DESC LIMIT 5;`
- 로그 경고: `run truncated by budget cap`은 예산 때문에 페이지를 덜 받은 것,
  `totalCount drifted during paging`은 페이지 사이에 원본이 바뀐 것 ([설계 §5](docs/design.md#5-수집-전략))

DB 테스트는 `make up` 상태에서 `make test-db`로 돈다 (세션마다 임시 스키마를 만들고 지운다).

Spark 테스트는 `make build` 뒤 `make test-spark`로 돈다. `eonje-spark` 이미지 안에서 돌아 Java를 설치하지 않아도 된다.
일부만 돌리려면 `make test-spark ARGS="-k load_dims"`. 워커 2개로 나눠 돌고, 더 빨리 돌리려면
`SPARK_TEST_WORKERS=4`를 붙인다 (전체 550개가 워커 1개로 6분 반, 4개로 2분 40초).

### 자동 검사

빠른 검사는 손으로 돌리지 않아도 되게 걸어 두었다. 느린 검사(DB·Spark 테스트, DAG 검사)는 CI와 make 타깃에 둔다.

| 언제 | 무엇 | 어디에 |
|---|---|---|
| Claude Code 에이전트가 `.py`를 고친 직후 | 그 파일에 ruff (자동 수정, 남은 오류는 에이전트에게 알림) | `.claude/hooks/ruff_edited.py` |
| 에이전트가 셸 명령을 실행하기 전 | `.env`를 건드리는 명령 차단. 파일 도구는 `Read(./.env)` 거부 규칙이 막는다 | `.claude/hooks/guard_env.py`, `.claude/settings.json` |
| 커밋 | ruff, 포맷, 파일 정리, 개인 키 탐지. `eonje/`를 건드렸으면 레지스트리가 pyspark 없이 import되는지 | `.pre-commit-config.yaml` |
| push | `make check` (ruff, mypy, 단위 테스트) | `.pre-commit-config.yaml` |

- 커밋·push 훅은 `make hooks`로 한 번 설치한다. 급할 때는 `git push --no-verify`로 건너뛸 수 있고, 같은 검사를 CI가 다시 한다
- Claude Code hook은 에이전트의 작업에만 걸린다. 직접 고친 파일은 커밋 훅이 본다. 설정을 바꾸면 Claude Code에서 `/hooks`로 확인한다
- `.env` 차단은 명령 문자열을 보는 검사라 완벽하지 않다 (예: `.env`를 여는 스크립트 실행). 실수로 읽는 것을 막는 장치다

## Airflow로 돌려 보기

`make up`은 Airflow(api-server, scheduler, dag-processor)도 함께 띄운다. 먼저 `.env`에 Airflow 값을 채운다.

```dotenv
AIRFLOW_ADMIN_PASSWORD=<UI 비밀번호. " 와 \ 는 쓰지 않는다>
AIRFLOW_FERNET_KEY=<python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())">
AIRFLOW_JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(32))">
DOCKER_GID=0   # Docker Desktop. Linux는 getent group docker | cut -d: -f3
```

```bash
make build        # eonje-collector:dev, eonje-airflow:dev, eonje-spark:dev
make up
make dags-check   # DAG import 오류 확인. "No data found"면 정상
make dags-verify  # CI와 같은 DAG 무결성 검사 (Airflow 이미지만 있으면 됨, make up 불필요)
make spark-check  # Spark 경로 확인: executor 계산 + Iceberg 카탈로그. "catalog ok"면 정상
make ensure-iceberg-tables  # Iceberg 테이블 생성·컬럼 추가. 두 번째부터는 "unchanged=6"
make load-dims    # 마스터 full run을 차원 테이블에 반영. 반영하면 "applied run ...", 잘린 run뿐이면 건너뛰고 종료 코드 99
make load-dim-date  # 공휴일을 받아 날짜 차원을 맞춘다. 처음엔 "dim_date updated", 다시 돌리면 "dim_date unchanged"
make dedupe-load-obs  # 원본 run을 관측(stg.obs_status)으로 적재. 날짜 묶음마다 "loaded ...", 다시 돌리면 그 줄이 없다
make derive-transitions  # 관측에서 전이(core.evt_transition)를 만들고 charger_state 갱신. 날짜마다 "derived ...", 다시 돌리면 "nothing to derive"
make upsert-sessions  # 전이에서 세션(core.fact_session)을 만든다. 날짜마다 "sessions ...", 다시 돌리면 그 줄이 없다
make copy-dims    # 차원의 현재 버전을 마트(mart.station, mart.charger)로 복사. "mart dims replaced: N stations, M chargers"
                  # 먼저 make backend-migrate(마트 테이블)와 make load-dims(차원). 차원이 비었으면 EmptyStagingError로 끝나고 마트는 그대로다
make agg-occupancy RUN_AFTER=2026-11-09T00:00:00+00:00  # 점유 집계를 계산해 마트(mart.agg_*)를 통째로 바꾼다.
                  # 기간은 RUN_AFTER 전날(KST)로 끝나는 최근 4주. RUN_AFTER가 없으면 지금이다
                  # "occupancy replaced for ...: N charger rows, M station rows". 전이·세션이 기간의 끝까지
                  # 오지 않았으면 "skipping"과 종료 코드 99로 끝나고 마트는 그대로다
make lake-compact  # 관측·전이의 지난 날짜 파일을 합친다. 테이블마다 "compacted ... N files -> M"
make lake-expire   # 3일 넘은 Iceberg 스냅샷과 그 파일을 지운다. 테이블마다 "expired ..."
make lake-list-orphans  # 어느 스냅샷에도 없는 파일의 목록만 본다 (지우지 않는다)
make lake-remove-orphans  # 위 목록 중 3일 넘은 파일을 지운다
```

- UI: http://127.0.0.1:8080, `admin` / `AIRFLOW_ADMIN_PASSWORD`
- Spark master UI: http://127.0.0.1:8090 (Workers 1, Cores 2, Memory 4.0 GiB면 정상)
- 수집 DAG(`ev_status_10min`, `ev_master_daily`)는 **멈춘 상태(paused)로 등록**되고, 개발 PC에서는 켜지 않는다. 켜면 10분마다·매일 KST 03:11에 수집한다
- 운영에서 새 DAG도 멈춘 상태로 등록되므로, 첫 배포 후 Airflow UI에서 한 번 켠다 (가장 최근에 추가한 것은 `ev_aggregate_daily`. 켜기 전에 할 일이 있다: [설계 §12](docs/design.md#12-미결))
- 한 번 실행해 보려면 `airflow dags test`를 쓴다. 스케줄러를 거치지 않고 그 자리에서 끝까지 돌려서, DAG가 멈춰 있어도 된다

  ```bash
  make dag-test DAG=ev_status_10min
  ```

  UI의 Trigger나 `airflow dags trigger`는 쓰지 않는다. 멈춘 DAG의 run은 실행되지 않고 대기하고,
  UI Trigger는 기본으로 DAG를 함께 켠다(켜지는 순간 직전 스케줄 구간 run도 하나 더 돈다)
- 켜졌다면 끈다: `make dag-pause DAG=ev_status_10min`
- 개발 PC와 운영 노드는 같은 서비스 키, 즉 같은 하루 한도를 쓰지만 호출 기록은 각자의 DB에 있어 서로의 호출을 모른다.
  운영 수집이 돌기 시작하면 개발 PC `.env`의 `EONJE_API_DAILY_LIMIT`을 작게(예: 30) 두거나 개발용 키를 따로 쓴다
- 한도가 30이면 마스터는 9페이지에서 잘리고(전체는 53페이지) `make load-dims`는 그 run을 건너뛴다. 전체를 받아 적재까지 보려면
  그 터미널에서만 한도를 올린다: PowerShell `$env:EONJE_API_DAILY_LIMIT = "300"` 후 `make run JOB=fetch-master ...`,
  끝나면 `Remove-Item Env:EONJE_API_DAILY_LIMIT` (환경변수가 `.env`보다 우선한다)
- `AIRFLOW_ADMIN_PASSWORD`를 바꾸면 `make airflow-recreate`. 비밀번호 파일 내용만 바뀐 것은 `make up`이 반영하지 않는다
- DAG는 `dags/`가 마운트돼 있어 저장하면 바로 다시 읽힌다(이미지 재빌드 불필요). 태스크 코드(`eonje/`)를 바꾸면 `make build`
- 이미지 안의 마이그레이션을 운영과 같은 방식으로 적용하려면 `make migrate-image`

## 백엔드 돌려 보기

`backend/`는 조회 API의 Django 프로젝트다. 마트 테이블(모델·마이그레이션), `GET /healthz`,
API의 기반(로그 설정, 한 가지 모양의 오류 응답), 그리고 충전소 목록 `GET /v1/stations`와 상세 `GET /v1/stations/{stat_id}`,
목록을 거르는 선택지 `GET /v1/districts`(시군구)와 `GET /v1/facilities`(시설 유형)가 있다.
목록과 상세는 점유율과 함께 화면에 그대로 쓰는 값도 준다: 짙기의 단계(`level`), 빈 자리 문장(`free_text`, `summary`),
결론 문장(`conclusion`, `days`), 급속과 완속을 나눈 패턴(`by_speed`), 고장난 충전기의 수(`abnormal_count`, `out_of_service`)
([설계 §9](docs/design.md#9-서빙-초안)). `eonje/`와 의존성이 따로라 가상환경도 따로 쓴다 (`backend/.venv`).

```bash
make backend-install   # backend 의존성 설치
make up SERVICES=postgres   # Postgres. 마이그레이션과 테스트가 쓴다 (make up은 backend 컨테이너까지 띄운다. 아래)
make backend-migrate   # mart 스키마를 만들고 마이그레이션 적용
make backend-check     # ruff, mypy, manage.py check, 마이그레이션 누락 검사, pytest (CI와 같음)
make backend-schema    # API 스펙 파일(backend/schema.yaml)을 다시 만든다. API를 바꾸면 돌리고 함께 커밋한다
make backend-run       # 개발 서버. 저장하면 다시 읽는다. http://127.0.0.1:8000/healthz
                       # API 스펙은 /schema, Swagger 화면은 /docs (개발 서버에서만 열린다)
```

마트 테이블은 `eonje` DB의 `mart` 스키마에 생긴다 (파이프라인 테이블은 `public`, Alembic). 모델(`backend/mart/models.py`)을 바꾸면:

```bash
cd backend && uv run python manage.py makemigrations mart && cd ..
uv run ruff format backend/mart/migrations   # make format보다 먼저. 생성된 파일은 줄이 길어 검사에서 멈춘다
make format
make backend-migrate
```

- 테스트는 개발 DB 안의 임시 스키마(`test_<무작위>`)에서 돌고 끝나면 지운다. `mart`와 `public`의 데이터는 건드리지 않는다
- `migrate`를 직접 돌리지 않는다. `mart` 스키마가 없으면 테이블이 오류 없이 `public`에 생긴다. `make backend-migrate`가 스키마를 먼저 만든다
- 운영 배포와 같은 경로(이미지 안의 `manage.py`)로 돌려 보려면 `make build` 뒤에 `make backend-migrate-image`

이미지로 띄우려면 `.env`에 `DJANGO_DEBUG=1`을 넣는다 (또는 `DJANGO_SECRET_KEY`에 값).

```bash
make build             # eonje-backend:dev 포함
make up                # backend도 함께 뜬다. 헬스체크 대기
curl http://127.0.0.1:8000/healthz   # {"status": "ok"}
curl 'http://127.0.0.1:8000/v1/stations?sigungu_code=11110&speed=fast&page_size=5'   # 충전소 목록. 틀린 값은 400 invalid
curl http://127.0.0.1:8000/v1/stations/<stat_id>   # 충전소 하나. 마트에 없으면 404 station_not_found
curl 'http://127.0.0.1:8000/v1/stations?q=강남+이마트&restricted=false'   # 이름과 주소에서 찾기, 누구나 쓸 수 있는 곳만
curl http://127.0.0.1:8000/v1/districts    # 충전소가 있는 시군구와 그 수. code를 sigungu_code에 넣는다
curl http://127.0.0.1:8000/v1/facilities   # 충전소가 있는 시설 유형과 그 수. code를 facility에 넣는다
make backend-up        # 이미지를 다시 만든 뒤 backend만 다시 띄울 때
make backend-down      # backend만 내릴 때
```

- `make up`·`make down`이 backend도 띄우고 내린다. 이미지가 없거나 위 값이 없으면 `make up`이 실패한다
- 응답에 데이터가 나오려면 마트가 채워져 있어야 한다 (`make copy-dims`, `make agg-occupancy`)
- 운영 배포도 backend를 띄운다. 공개하지 않고 Tailscale 주소로만 연다 (`BACKEND_BIND`)
- `make up`이나 `make backend-up`이 `unhealthy`로 끝나면 `docker logs eonje-backend-1`을 본다. `DJANGO_SECRET_KEY is empty`면 `.env`에 위 값이 없는 것이다.
  그대로 두면 컨테이너가 재시작을 되풀이하므로 값을 넣고 다시 띄우거나 `make backend-down`으로 내린다
- `DJANGO_ALLOWED_HOSTS`는 JSON 목록이다: `["localhost","127.0.0.1","backend"]` (없으면 이 값)
- 로그는 표준 출력에 한 줄씩 나온다 (`docker logs eonje-backend-1`). 레벨은 `DJANGO_LOG_LEVEL`이고 대문자 이름만 받는다 (없으면 `INFO`)
- `/v1`의 응답은 성공이든 오류든 `{"code": 200, "message": "OK", "data": ...}` 모양의 JSON이다. `code`는 HTTP 상태 코드와 같은 숫자다.
  성공은 `data`가 결과이고 (목록은 `data.count`, `data.results`), 오류는 `data.reason`이 오류의 종류다 (`station_not_found`, `invalid` 등).
  500의 원인은 응답에 없고 로그에 스택으로 남는다. `/healthz`만 이 모양이 아니다 (`{"status": "ok"}`)
- 컨테이너로 띄운 backend는 쿼리가 5초를 넘으면 끊는다 (`DJANGO_DB_STATEMENT_TIMEOUT_MS`). `make backend-run`과 마이그레이션, 테스트에는 제한이 없다
- 루트 가상환경이 켜진 터미널에서는 uv가 `VIRTUAL_ENV ... does not match` 경고를 낸다. 무시해도 된다

## 웹 돌려 보기

`web/`은 화면이 들어 있는 Next 프로젝트다. 지금은 찾기 화면(`/`: 검색, 필터, 목록), 상세 화면(`/stations/{id}`: 결론, 히트맵, 충전기, 기본 정보), 내 충전소(`/my`: 최근 본 충전소)와 `GET /healthz`가 있다
([설계 §9](docs/design.md#9-서빙-초안)). Python 쪽과 따로 선 Node 프로젝트라 Node 26과 pnpm 12가 필요하다.

```bash
nvm install 26                 # 한 번. web/ 안에서는 nvm use (web/.nvmrc)
npm install -g pnpm@12.28.0    # 한 번. 버전은 web/package.json의 packageManager와 같게
make web-install               # 의존성 설치 (잠금 파일 그대로)
make web-check                 # ESLint, Prettier, 타입 검사, Vitest, 빌드 (CI와 같음)
make web-run                   # 개발 서버. 저장하면 바로 반영된다. http://127.0.0.1:3000 (make backend-run 먼저)
make web-types                 # API가 바뀌면: 스펙에서 타입을 다시 만든다 (make backend-run 먼저)
```

- `make web-check`가 Prettier에서 멈추면 `make web-format`으로 고친다
- pnpm 9 이하는 잠금 파일을 읽지 못한다 (`ERR_PNPM_BROKEN_LOCKFILE`). `pnpm -v`가 12인지 본다. Homebrew의 pnpm이 먼저 잡히면 `brew upgrade pnpm`
- Node 26에는 corepack이 없다. pnpm은 위처럼 npm으로 설치한다
- 의존성을 바꾸면 `cd web && pnpm install`로 잠금 파일을 함께 고쳐 커밋한다
- backend의 주소는 `API_BASE_URL`이다. 없으면 개발에서는 `http://127.0.0.1:8000`(`make backend-run`)을 부른다
- 운영의 실제 데이터로 화면을 보려면 `make web-run API=http://<노드의 Tailscale 주소>:8000`. 로컬 backend는 필요 없고 조회만 한다. 주소는 노드 `.env`의 `BACKEND_BIND`다
- 찾기 화면은 API를 부른다. backend가 떠 있지 않으면 "불러오지 못했어요" 화면이 나온다. 목록에 줄이 나오려면 마트에 데이터가 있어야 한다 (`make copy-dims`, `make agg-occupancy`)
- `web/src/api/schema.d.ts`는 만든 파일이다. 손으로 고치지 않고 `make web-types`로 다시 만들어 커밋한다
- 색과 크기는 정한 이름만 클래스가 된다 (`web/src/app/globals.css`). `p-5`는 24px이다 (Tailwind의 기본과 다르다)

이미지로 띄우려면:

```bash
make build             # eonje-web:dev 포함
make web-up            # 컨테이너 시작, 헬스체크 대기 (make web-run이 떠 있으면 3000번이 겹친다)
curl http://127.0.0.1:3000/healthz   # {"status":"ok"}
make web-down
```

- `make up`은 web 컨테이너를 띄우지 않는다 (`--scale web=0`). 개발 서버(`make web-run`)가 3000번을 쓰기 때문이다. 떠 있는 web 컨테이너는 `make up`이 내린다. 운영에서는 배포가 다른 서비스와 함께 띄운다
- 개발은 컨테이너 없이 `make web-run`으로 한다. 컨테이너는 배포될 이미지를 확인할 때만 쓴다

## 운영 노드 (eonje-a)

main에 머지되면 CI가 이미지를 GHCR에 푸시하고 eonje-a에 배포한다 ([설계 §8.3](docs/design.md#83-배포-cicd)).
서버 `~/eonje/.env`는 사람이 관리하고, 나머지는 CD가 덮어쓴다.

| 대상 | 접근 |
|---|---|
| Airflow UI | tailnet 안에서 `http://eonje-a:8080` |
| Spark master UI | tailnet 안에서 `http://eonje-a:8090` (worker·실행 중인 앱) |
| Postgres | SSH 터널 (`ssh -N -L 15432:127.0.0.1:5432 eonje-a` 또는 PyCharm Database의 SSH 탭). 읽기 전용으로 연결 |
| SeaweedFS S3 | SSH 터널 (`-L 18333:127.0.0.1:8333`, Big Data Tools의 터널 옵션). endpoint `127.0.0.1`, path-style |
| SeaweedFS filer UI | 필요할 때만 `-L 18888:127.0.0.1:8888` → `http://localhost:18888` (로그인 없이 삭제 가능하니 주의) |

- 배포 계정은 `deploy`(`ssh eonje-deploy`), 관리·터널은 개인 계정(`ssh eonje-a`). `deploy` 키는 포워딩이 막혀 터널에 못 쓴다
- 롤백: Actions → deploy → Run workflow에 `~/eonje/image.env.prev`의 sha
- 배포가 마트 마이그레이션도 적용한다 (Alembic 다음). 그래서 `~/eonje/.env`에 `DJANGO_SECRET_KEY`가 있어야 한다.
  서버에서 `openssl rand -hex 32`로 만들어 넣는다. 없거나 비어 있으면 배포가 맨 앞에서 멈추고 운영은 그대로다.
  `DJANGO_DEBUG`는 운영에 넣지 않는다
- 운영에서도 DAG는 멈춘 상태로 등록된다. 첫 배포 후 UI에서 한 번 켠다

## 상태

운영 노드(eonje-a)에서 상태 변경분(10분)과 마스터(1일 1회)를 수집하고, 마스터를 Iceberg 차원 테이블
(`core.dim_station`·`core.dim_charger`)에 SCD2로 적재한다. 날짜 차원(`core.dim_date`)은 공휴일과 함께
매일 맞춘다. 수집한 상태는 10분마다 관측 테이블(`stg.obs_status`)로 적재하고, 이어서 관측을 직전 상태와 비교해
상태 전이(`core.evt_transition`)를 만들고, 전이에서 충전기가 점유된 구간(`core.fact_session`)을 만든다.
Iceberg 테이블은 매일 정리한다(`lake_maintenance_daily`). 서빙 쪽은 Django 프로젝트(`backend/`)와 마트 테이블,
웹(`web/`)의 찾기, 상세, 내 충전소 화면까지 있다. 웹도 운영에서 돌고, 아직 공개하지 않아 Tailscale 주소로만 연다. 마트 테이블은 운영 DB에도 만들어져 있다 (배포가 마이그레이션을 적용한다).
충전소·충전기 정보의 복사와 점유 집계는 DAG(`ev_aggregate_daily`, KST 04:00)가 매일 돌린다 (2026.12.15에 켰다).
조회 API는 충전소 목록(`GET /v1/stations`)과 상세(`GET /v1/stations/{stat_id}`), 목록을 거르는 선택지(`GET /v1/districts`, `GET /v1/facilities`)가 있고, 운영에서는 Tailscale 주소로만 연다.
디자인 검토는 끝났다 ([화면 디자인](docs/web-design.md)). 화면 전에 API에 더할 것(속도별 패턴, 문장, 고장 표시)도 넣었다.
공개 전에 만든 화면을 검토했다 ([검토 결과](docs/web-review.md): 찾기 82건, 상세 65건. 제품 사실은 [PRODUCT.md](PRODUCT.md)).
그 목록을 묶음마다 고치는 중이다: 새로 디자인하지 않고 지금의 화면 위에서 다듬는다.
첫 묶음(찾기의 범례 줄과 필터 줄)을 고쳤다.
그 뒤가 공개다: 도메인, Cloudflare Tunnel, 방문 측정
([설계 §11](docs/design.md#11-구현-순서-우선순위)).

## 데이터 출처

한국환경공단 전기자동차 충전소 정보 (공공데이터포털)
