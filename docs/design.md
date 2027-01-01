# 언제충전 (eonje) — 설계

EV 충전기 점유 패턴 서비스. 2026.10.09 시작.
서비스명 **언제충전**, 레포·패키지명 **`eonje`**. 요구사항은 [requirements.md](./requirements.md).
공개 API 기반 개인 프로젝트. 구현하면서 이 문서를 갱신한다.
2026.10.25 갱신: Spark 단일 엔진, 런타임별 이미지, 홈서버 노드 A/B, 서버에 코드를 두지 않는 CI/CD, GitDagBundle.

## 1. 서비스 정의

전국 전기차 충전기 상태를 계속 수집해, 공식 데이터가 주지 않는 **이력 기반 정보**를 제공한다.

- 사용자: 전기차 차주
- 핵심 기능 (우선순위 순)
  1. 충전소·충전기별 요일×시간대 점유 패턴 (언제 비는가)
  2. 장기 비정상 충전기 추적 (통신이상·운영중지·점검중이 며칠째 지속)
  3. 시설 유형·지역·운영기관별 점유 통계 (고속도로 휴게소 급속의 주말 오후, 아파트 완속의 야간 등)
  4. 예측 — 남은 충전 시간, 도착 시점 빈자리 확률 등. 처음엔 같은 요일·시간대 평균(베이스라인), 데이터가 쌓이면 모델 (10장, 요구사항 FR-40~49)
  5. (3단계) 요청 기반 빈자리 알림 — 이력·예측과 결합. 상세는 요구사항 FR-60~63
- 하지 않는 것: 지도 검색·결제·리뷰·상시 감시 알림. 기존 앱(EV Infra, 모두의충전, ChargEV 등)이 이미 함. 차별점은 이력.

## 2. 아키텍처

### 2.1 전체 구조

```mermaid
flowchart LR
    API[환경부 EvCharger API] -->|getChargerInfo 1/일<br/>getChargerStatus 10분| COL

    subgraph AF[Airflow 3 · LocalExecutor · 지휘만]
        COL[수집 태스크<br/>eonje-collector · 순수 Python]
        SPK[변환·집계 태스크<br/>eonje-spark · Spark 드라이버]
        ML[학습·추론 태스크<br/>eonje-ml]
    end

    COL -->|원본 그대로| RAW[(레이크 · 원본 Parquet<br/>SeaweedFS eonje-raw)]
    RAW -->|s3a| SPK
    SPK <-->|Iceberg stg · core| DW[(DW · Iceberg 테이블<br/>SeaweedFS eonje-warehouse<br/>카탈로그: Postgres JDBC)]
    SPK -->|JDBC 스테이징 → upsert| DB[(Postgres eonje DB<br/>mart · ops)]
    DW --> ML
    ML -->|모델 파일| RAW
    ML -->|예측 테이블| DB
    DB --> SRV[Django 조회 API<br/>eonje-backend]
    SRV -->|Cloudflare Tunnel| WEB[Next 웹<br/>지도 + 히트맵]
    RAW -.->|탐색| DUCK[Jupyter + DuckDB · PyIceberg]
    DW -.->|탐색| DUCK
```

데이터는 한 방향으로만 흐른다: API → 원본(레이크) → 정제(`stg`) → 핵심(`core`: 팩트·디멘션) → 마트(`mart`) → 서빙. 역방향은 원본에서 재처리하는 경로 하나뿐이다.
수집은 순수 Python, **수집 이후의 모든 변환·집계는 Spark 단일 엔진**이다. 10분 증분과 백필이 같은 코드를 쓴다.

저장은 세 곳이고 역할이 겹치지 않는다 (2026.10.29 결정, 6장):
- **레이크** — SeaweedFS의 원본 Parquet. 받은 그대로 보존하고, 완료된 run은 바꾸지 않는다 (미완료 run만 비우고 다시 받음, 6장)
- **DW** — SeaweedFS 위 **Iceberg 테이블**(`stg`, `core`). 분석용 정제 데이터와 팩트·디멘션. Iceberg는 테이블 형식이라 새 상시 서비스가 없고, 카탈로그는 기존 Postgres에 둔다(JDBC 카탈로그)
- **서빙** — Postgres `eonje` DB(`mart`, `ops`). API가 읽는 집계, 10분마다 갱신되는 현재 상태, 호출 기록·품질 지표

DuckDB·PyIceberg는 원본과 Iceberg 테이블을 복사 없이 읽는 탐색용이고, 변환·서빙 경로에는 없다.

### 2.2 계층과 책임

| 계층 | 책임 | 하지 않는 것 |
|---|---|---|
| 수집 (ingest) | API 호출, 페이지 순회, 재시도, 호출 예산, 원본 저장. 순수 Python | 파싱·타입 변환·판단 |
| 원본 (raw) | 응답을 받은 그대로 보존. 전 컬럼 문자열. 재처리의 유일한 출발점 | 수정·삭제 |
| 정제 (transform) | 타입 변환, 중복 제거, 차원 SCD2, 전이 계산, 세션 복원, 보정. Spark | API 호출, 외부 I/O (Spark DataFrame in → DataFrame out) |
| DW (`stg`·`core`, Iceberg) | 정제 관측, 팩트(전이·세션), 디멘션(SCD2) 보관. 추가 위주이고, 기존 행을 바꾸는 건 세션 종료와 디멘션 버전 닫기뿐. 원본에서 언제든 다시 만든다 | 서빙 조회 (API는 마트만 읽음), 잦은 행 갱신 |
| 집계 (aggregate) | 요일×시간대 점유, 비정상 지속, 품질 지표. `core`(전이·세션·디멘션)와 `stg.obs_status`(관측, 결측 판정)에서 증분. Spark | 원본 접근 |
| 마트·운영 (`mart`·`ops`, Postgres) | API용 집계, 현재 상태(`charger_state`), 호출 기록, 품질 지표 | 이력 보관 (이력은 DW) |
| 예측 (ml) | 피처 생성(Spark), 학습(LightGBM 등), 배치 추론 → 예측 테이블 | 서빙 시점 추론 |
| 서빙 (serve) | 집계·예측 테이블 읽기 전용 API | 쓰기, 집계 계산 |
| 오케스트레이션 (Airflow) | 스케줄, 의존성, 재시도, 재실행 | 비즈니스 로직, 계산 분배 (Spark가 함) |

### 2.3 실행 모델 — 태스크는 런타임별 컨테이너에서

- **Airflow는 지휘만 한다.** 공식 이미지(DAG bundle용 git provider가 없으면 그것만 얹은 얇은 이미지). Airflow 이미지에 Spark·pandas·eonje 패키지를 넣지 않는다. DAG 파일은 `airflow`, 표준 라이브러리, `eonje_airflow`만 import. `eonje_airflow`(`docker/airflow/eonje_airflow/`)는 여러 DAG가 쓰는 공용 코드(`EonjeTask` 등)로, Airflow 이미지에 넣는다. DAG 폴더 안 공용 모듈은 개발 PC(폴더 마운트)와 운영(GitDagBundle)의 `sys.path` 기준이 달라 import가 어긋날 수 있어서다 (2026.11.09)
- **태스크 이미지는 런타임별로 나눈다.** Dockerfile은 `docker/` 아래 폴더 하나에 이미지 하나, 이미지 이름 = 폴더 이름

  | 이미지 | Dockerfile | 내용 | 쓰는 곳 |
  |---|---|---|---|
  | `eonje-collector` | `docker/tasks/collector/` | python:3.11-slim + uv + eonje (httpx, pyarrow, s3fs) | `fetch_*` |
  | `eonje-spark` | `docker/tasks/spark/` | Spark + PySpark + eonje + s3a·JDBC jar | Spark 드라이버(태스크), master, worker 공용 — 명령만 다름. Spark·Python 버전이 자동으로 일치 |
  | `eonje-ml` | `docker/tasks/ml/` | eonje + LightGBM 등 | 학습·배치 추론 (9단계) |
  | `eonje-backend` | `docker/backend/` | Django + DRF | 조회 API, 관리 화면 |
  | `eonje-web` | `docker/web/` | Node + Next | 웹 화면 (서버에서 그려 내보낸다) |

- 태스크는 `DockerOperator(image="<EONJE_IMAGE_REPO>-<runtime>:<EONJE_IMAGE_TAG>", command=["<job>", "--run-id", "{{ run_id }}", "--run-after", "{{ dag_run.run_after.isoformat() }}"])`. 이미지 진입점이 `python -m eonje.cli`라 명령에는 job과 인자만 준다. `--run-after`(ISO 8601, 오프셋 필수)가 수집 시각과 날짜 파티션을 정하므로 둘 다 필수다
  - `@task.docker`가 아니라 `DockerOperator`인 이유: `@task.docker`는 DAG 파일의 Python 함수를 직렬화해 컨테이너에서 실행한다. 우리 태스크는 이미지 안의 `eonje` 패키지와 CLI를 그대로 실행하므로 이미지 + 명령을 받는 `DockerOperator`가 맞다 (2026.10.31)
  - 설정 전달: `EONJE_*` 값(서비스 키 포함)은 scheduler 컨테이너만 `.env`에서 받고, 태스크가 **실행될 때** 그 환경에서 읽어 `private_environment`로 넘긴다(`dags/`의 `EonjeTask`). DAG 파싱 때 넘기면 직렬화된 DAG로 Airflow DB에 남는다. 컨테이너 네트워크 안 주소(`postgres`, `seaweedfs`)는 compose가 scheduler 환경에서 덮어쓴다
  - `skip_on_exit_code=99`(예산 소진·늦은 run은 skipped), `do_xcom_push=False`(컨테이너 마지막 로그 줄을 XCom에 쌓지 않음), `mount_tmp_dir=False`
- 태스크 간 데이터는 XCom이 아니라 SeaweedFS·DB를 거친다. XCom은 run_id·건수·페이지 상한 같은 작은 값만
- 네트워크: 수집 태스크는 compose 네트워크에 붙어 Postgres·SeaweedFS에 접근. Spark 드라이버 태스크도 A 단독일 때는 같은 compose 네트워크(executor가 드라이버 컨테이너 IP로 접속). B를 추가하면 Spark 쪽만 `network_mode: host`로 바꾼다 (8.2)
- 원격 실행: 모델 학습 등 Spark가 아닌 무거운 태스크는 `DockerOperator(docker_url=<B>)`로 B 노드의 Docker에서 실행 (8.1)
- 효과: Airflow와 파이프라인 의존성 완전 분리. "`eonje`는 Airflow 없이 돈다"는 경계가 런타임에서 강제됨. 이미지가 런타임별이라 수집 이미지에 Spark가 없고, Spark 이미지 크기가 수집 배포를 느리게 하지 않는다
- 비용: scheduler에 `/var/run/docker.sock` 마운트(호스트 root 상당 권한 — 1인 홈서버에서 감수), 태스크당 컨테이너 기동 수 초(10분 주기엔 무시)

### 2.4 모듈 경계 — 레포 구조

```
eonje/
  eonje/                  # 순수 Python 패키지. Airflow를 import하지 않는다
    cli/                  # 태스크 진입점: `python -m eonje.cli <job> --run-id ... --run-after ...`
      __main__.py         # app.main 위임만
      app.py              # 인자 파싱, 설정 로드, job 디스패치, 종료 코드
      registry.py         # job 이름 → 함수 매핑
      jobs/               # job 하나 = 모듈 하나 = DAG 태스크 하나. 의존성 생성과 결과 → 종료 코드 변환만, 로직 없음. 유지보수 잡 넷만 한 모듈(lake_maintenance.py)에 있다
    config.py             # 설정값 (한도·간격·지역·페이지 크기·Spark master 등). EONJE_ 환경변수·.env에서 로드
    client/               # API 클라이언트: 요청 조립, 페이지네이션, 재시도, 응답 검증
      holidays.py         # 특일 정보 API(공휴일) 클라이언트. EvCharger와 별개의 API라 호출 로그·예산에 넣지 않는다
    budget/               # 호출 예산: 오늘 사용량 조회, 실행 가능 여부·페이지 상한 판단
    collect/              # 수집 흐름: 완료·지연 확인 → 예산 판단 → 페이지 순회 → 원본 run 쓰기. client·budget·storage를 조합하고, HTTP·파일시스템·DB 세션은 주입받는다
    load/                 # 적재 흐름: 워터마크 뒤의 원본 run을 DW에 반영 (건너뛸 run 판단 → 변환 → MERGE → 워터마크). 원본 읽기와 워터마크 갱신은 주입받는다
      policy.py           # full run을 반영해도 되는지 판단 (0건·잘림·행 수 급감). 순수 함수
      dims.py             # 마스터 full run → dim_station·dim_charger (SCD2)
      dates.py            # dim_date 채우기: 공휴일 조회 → 날짜 행 → 지금 테이블과 다를 때만 전체 덮어쓰기
      pending.py          # 처리할 run 고르기: 워터마크 뒤이고 완료가 확정된 run을 날짜(dt)별 묶음으로. 순수 함수
      observations.py     # 원본 run(delta·full) → stg.obs_status. 묶음마다 변환 → MERGE → 워터마크
      transitions.py      # stg.obs_status → core.evt_transition, charger_state. 날짜 묶음마다 전이 MERGE → 상태·워터마크 반영
      sessions.py         # core.evt_transition → core.fact_session. 날짜 묶음마다 열린 세션 읽기 → 세션 MERGE → 워터마크
      mart_dims.py        # 차원의 현재 버전 → mart.station·mart.charger. 행 고르기 → 스테이징 쓰기 → 한 트랜잭션으로 교체. 워터마크 없음. 스테이징 쓰기와 교체는 주입받는다
    storage/              # 저장소마다 하위 패키지 하나 (2026.11.05 정리)
      postgres/
        models.py         # SQLAlchemy ORM 모델 (파이프라인 테이블의 단일 출처. Alembic autogenerate 대상. 마트는 backend/mart/models.py)
        db.py             # 엔진·세션
        call_log.py       # api_call_log 기록·조회 (예산 관리자가 읽음)
        watermark.py      # 변환 워터마크 읽기·올리기 (뒤로 가지 않는다)
        charger_state.py  # charger_state 반영: 임시 테이블에 COPY → 더 새로운 관측만 INSERT ... ON CONFLICT
        lock.py           # advisory lock (같은 잡의 동시 실행 방지)
        mart.py           # 마트 테이블 통째 교체: 스테이징 → 대상을 한 트랜잭션으로 (비우기, INSERT ... SELECT, 스테이징 삭제). 빈 스테이징이면 건드리지 않는다
      raw/                # 원본 (SeaweedFS Parquet) — pyarrow + s3fs
        fs.py             # S3 파일시스템, 접속 키 확인
        paths.py          # 원본 경로 규칙 (run 단위 prefix, 페이지·manifest 경로)
        writer.py         # 페이지 Parquet 쓰기 (수집)
        run.py            # run 쓰기와 manifest (완료 표시), 완료된 run 나열 (시작 날짜 지정 가능)
      lake/               # DW (Iceberg) — Spark
        spark.py          # SparkSession 생성(설정·Iceberg 카탈로그 주입), JDBC URL
        iceberg.py        # Iceberg 테이블 정의(스키마·파티션)의 단일 출처. 멱등한 생성·컬럼 추가로 적용 (3단계)
        dims.py           # 차원 적재의 읽기·쓰기: 원본 run 읽기(s3a), 현재 버전 수, 변경분 MERGE
        dates.py          # dim_date 읽기와 전체 덮어쓰기
        observations.py   # 관측 적재의 읽기·쓰기: run 여러 개 읽기(행마다 run_key·source), 없는 키만 넣는 MERGE
        merge.py          # MERGE 두 가지: 없는 키만 넣기(관측·전이), 없는 키는 넣고 조건이 맞는 행은 고치기(세션)
        maintenance.py    # Iceberg 유지보수 프로시저 호출: 합치기, 스냅샷 만료, 고아 파일 삭제
        transitions.py    # 전이 계산의 읽기·쓰기: 구간의 관측 고르기, 날짜별 워터마크, charger_state 읽기(JDBC), 전이 MERGE
        sessions.py       # 세션 적재의 읽기·쓰기: 구간의 전이 고르기, 열린 세션 읽기, 세션 MERGE
        mart.py           # 마트 복사의 읽기·쓰기: 차원 읽기, 마트 스키마의 스테이징 테이블에 JDBC로 쓰기 (대상 테이블은 건드리지 않는다)
    transform/            # 순수 함수. Spark DataFrame in → DataFrame out. I/O 없음
      dims.py             # 마스터 필드 → 차원 행(충전소·충전기: 내부 어휘, 타입, row_hash), SCD2 비교·갱신 행 생성
      dates.py            # 기간 + 공휴일 → dim_date 행 (요일·주말·공휴일). Spark를 쓰지 않는 순수 파이썬
      text.py             # 원본 문자열 값 정리 (앞뒤 공백 제거, 빈 값은 NULL). dims·observations가 같이 쓴다
      observations.py     # API 어휘 → 내부 어휘, 타입 변환, run 안 중복 제거 (observed_at = run의 collected_at)
      transitions.py      # charger_state보다 새로운 관측을 시간순으로 비교 → 전이 행, 새 상태 (마스터에서 찾은 전이는 reconciled)
      sessions.py         # 열린 세션 + 새 전이 → 세션 행 (3으로 들어오면 열고 나가면 닫는다)
      mart_dims.py        # 차원의 현재 버전 → 마트의 충전소·충전기 행 (서빙 지역만, 급속/완속 계산). 마트에 넣는 컬럼 목록을 가진다
      aggregate.py        # 점유·비정상·품질 지표
    codes/                # 코드표 (버전별 YAML) + 로더
  backend/                # Django + DRF. 서빙 테이블(마트)의 주인: 모델·마이그레이션. 파이프라인 테이블은 읽기만 한다. eonje 패키지와 서로 import하지 않고 Postgres 테이블로만 만난다
  dags/                   # 얇은 DAG. DockerOperator로 eonje.cli 호출만. 패키지가 아닌 폴더(__init__.py 없음). 개발 PC는 마운트, 운영은 GitDagBundle
    ev_master_daily.py
    ev_status_10min.py
    ev_transform_10min.py # 4단계 (분리 후보, 7장)
    ev_aggregate_daily.py
    lake_maintenance_daily.py
  docker/
    tasks/collector/Dockerfile
    tasks/spark/Dockerfile
    tasks/ml/Dockerfile   # 9단계
    backend/Dockerfile
    web/Dockerfile
  web/                    # Next (TypeScript). API만 호출하고 로직은 없다. 따로 선 Node 프로젝트 (pnpm). 지금은 골격만 있다 (9장)
  docs/                   # 이 문서들
  infra/
    compose.node-a.yaml   # 상시 노드: airflow, postgres, seaweedfs, spark master·worker, eonje-backend, eonje-web, cloudflared. 개발 PC도 이것을 사용
    compose.node-b.yaml   # 보조 노드: spark worker, 모니터링, 로컬 백업 (B 추가 시)
    postgres/init.sh      # 첫 기동 시 airflow·eonje DB와 역할 생성. 비밀번호는 .env (compose configs로 주입)
    migrations/           # Alembic — models.py에서 autogenerate, 검토 후 커밋
    .env.example
  tests/
    unit/                 # budget·client·cli·collect·load 정책 단위 테스트 (Airflow·네트워크·JVM 없이)
    db/                   # Postgres가 필요한 테스트 (`db` 마커, `make test-db`)
    spark/                # JVM이 필요한 테스트 (`spark` 마커): transform, storage/lake, load 흐름. eonje-spark 이미지 안에서 돈다 (`make test-spark`)
    fixtures/             # 실제 API 응답 샘플 (키 제거)
  .github/workflows/
    ci.yml                # ruff, mypy, pytest, 이미지 빌드 (PR)
    cd.yml                # GHCR 푸시 + 노드 배포 + deploy ref 이동 (main)
```

경계 규칙:
- **Airflow를 아는 코드는 `dags/`뿐.** `eonje`는 Airflow 없이 import·테스트되고, 런타임에서도 별도 컨테이너라 Airflow 패키지가 아예 없다. CLI로 백필할 때도 같은 진입점.
- **외부 I/O를 아는 코드는 `client/`와 `storage/`뿐.** SparkSession 생성, s3a 읽기, JDBC 쓰기도 `storage/`에 둔다. `transform/`은 DataFrame만 받는 순수 함수라 로컬 SparkSession과 fixture로 테스트한다 (`tests/spark`, 8.2).
- **API 어휘(`statId`, `chgerId`, `stat`…)는 `transform/`에서 내부 어휘(`stat_id`, `charger_id`, `status_code`)로 한 번 번역**하고(상태 변경분은 `observations.py`, 마스터는 `dims.py`), 그 아래로는 내부 어휘만 쓴다. 응답 필드가 바뀌어도 수정 지점은 한 곳.
- 설정값은 `config.py`에서만 읽는다. DAG 스케줄 간격도 거기서 가져온다 (DAG 파일은 환경변수를 직접 읽음 — eonje import 불가).
- **`__init__.py`에는 로직을 두지 않는다.** 전부 빈 파일. re-export도 하지 않아 import는 항상 모듈까지 적는다 (`from eonje.cli.app import main`). `__main__.py`는 위임 두 줄만.
- **스키마의 단일 출처는 저장소마다 하나.** Postgres는 주인에 따라 둘이다: 파이프라인 테이블은 `storage/postgres/models.py`(Alembic이 여기서 만든다), 마트 테이블은 `backend/mart/models.py`(Django 마이그레이션, 6장). Iceberg(`stg`·`core`)는 `storage/lake/iceberg.py` — Alembic 대상이 아니므로 정의를 코드로 두고 멱등한 생성(`CREATE TABLE IF NOT EXISTS`)·컬럼 추가 잡(`ensure-iceberg-tables`)으로 적용한다. 두 스키마 모두 CD가 배포 때 적용한다 (8.3).
- 대량 적재: Postgres는 Spark → JDBC 스테이징 테이블 → `INSERT ... ON CONFLICT`, Iceberg는 Spark `MERGE INTO`(키가 있는 테이블은 전부. 단순 `append`는 고유 제약이 없어 재실행 시 중복을 만든다). 행 단위 `session.add`는 금지. `charger_state`만 JDBC 스테이징을 쓰지 않는다: 워터마크와 한 트랜잭션이어야 해서 드라이버가 연결 하나로 임시 테이블에 `COPY`한 뒤 `INSERT ... ON CONFLICT`한다 (7장 "전이 계산"). JDBC 스테이징은 마트(6단계)에서 쓴다.
- **Spark 규칙 (처음부터 지킨다):** 데이터는 `s3a://`(SeaweedFS), Iceberg 카탈로그, JDBC로만 읽고 쓴다 — 로컬 경로 금지(다른 노드의 executor가 못 읽음). **Iceberg 테이블은 카탈로그 이름으로만** 읽고 쓴다 (경로로 Parquet을 직접 쓰면 테이블 메타데이터에 안 잡힌다). jar·패키지는 전부 이미지에 넣는다. 큰 데이터에 `collect()`·`toPandas()` 금지. `spark.sql.session.timeZone=Asia/Seoul`을 명시한다.

**레포는 하나로 가되 나눌 수 있게 둔다** (2026.12.08). 수집·변환(`eonje/`·`dags/`), 백엔드(`backend/`), 웹(`web/`)을 한 레포에 둔다. 혼자 개발하는 동안은 마트 테이블처럼 두 덩어리에 걸친 변경을 PR 하나로 올릴 수 있는 쪽이 편하다. 나중에 조직 계정으로 옮기고 덩어리별 레포로 나눌 수 있게 지금부터 지킨다.

- 덩어리끼리 import하지 않는다. `eonje/`와 `backend/`는 Postgres 테이블로, `web/`은 API로만 만난다 (9장)
- 의존성을 덩어리마다 따로 둔다. `backend/`는 자기 `pyproject.toml`, `web/`은 자기 `package.json`
- 이미지와 Dockerfile을 덩어리마다 따로 둔다 (2.3)
- CI는 바뀐 폴더의 검사만 돌린다 (8.3)

나눌 때 손이 가는 곳은 코드가 아니라 주변이다: 이미지 주소(계정 이름이 들어 있다), CI와 배포 워크플로, 운영 Airflow가 DAG를 읽어 오는 레포 주소, compose 파일을 어느 레포가 가질지, 전체를 다루는 이 문서. 그리고 마트 테이블의 변경을 두 레포에 순서를 맞춰 올려야 하게 된다. 나누는 때는 웹과 백엔드의 배포 주기가 갈라지거나, 모바일 앱이 생기거나, 다른 사람이 일부를 맡을 때로 본다. 조직 계정으로 옮기는 것은 나누는 것과 따로 할 수 있다.

### 2.5 런타임 토폴로지

```mermaid
flowchart TB
    subgraph A[노드 A · 상시 · compose.node-a]
        CF[cloudflared<br/>Cloudflare Tunnel]
        AS[airflow api-server]
        SC[airflow scheduler<br/>LocalExecutor + docker.sock]
        DP[airflow dag-processor<br/>GitDagBundle]
        TK[태스크 컨테이너<br/>collector · spark 드라이버]
        PG[(postgres 1 인스턴스<br/>DB: airflow · eonje)]
        MN[(seaweedfs · raw · 모델)]
        SM[spark master :7077]
        SWA[spark worker<br/>B 추가 전까지]
        FA[eonje-backend]
        WB[eonje-web]
    end
    subgraph B[노드 B · 추가 시 · compose.node-b]
        SWB[spark worker]
        MON[Prometheus · Grafana · Loki]
        BK[로컬 백업<br/>weed filer.sync · pg_dump]
        MLT[모델 학습 컨테이너<br/>docker_url=B]
    end
    SC -->|docker run| TK
    SC -.->|docker_url SSH| MLT
    TK --> PG
    TK --> MN
    TK -->|드라이버| SM
    SM --- SWA
    SM --- SWB
    SWB -->|s3a · JDBC| MN
    SWB --> PG
    FA --> PG
    CF --> FA
    U[사용자] -->|HTTPS| CF
    OP[운영자 · Tailscale] -.-> AS
    BK --> MN
    BK --> PG
    MON -.->|수집| A
```

- **원칙: 상태를 가진 것(Postgres·SeaweedFS)과 수집 경로·Airflow는 A에만 둔다.** B가 꺼져도 A의 수집은 계속되고, B는 A를 계산·감시·보관하는 보조 노드다. 서비스 배치는 고정 (8.1)
- **공유기 포트는 열지 않는다.** 공개 트래픽은 Cloudflare Tunnel(나가는 연결)로 `eonje-backend`와 `eonje-web`에만, 관리 접근(SSH·Airflow·Spark·SeaweedFS UI·Grafana)은 Tailscale로만
- 로컬 개발 PC는 `compose.node-a.yaml`을 그대로 쓴다. Spark master·worker도 같은 구성으로 띄워 클러스터 모드를 개발 PC에서 검증한다. 차이는 `.env`뿐
- **Postgres는 인스턴스 하나, 데이터베이스 둘**(`airflow`, `eonje`)에 역할도 둘. `init.sh`로 첫 기동 시 생성(역할 비밀번호는 `.env`에서 받아 레포에 남지 않음). Airflow 메타DB를 초기화·교체해도 `eonje` DB는 무관하고, 백업은 DB 단위 `pg_dump`
- 원본 저장소는 **SeaweedFS**(S3 호환, 단일 노드는 `weed server -s3` 컨테이너 하나). `storage/`는 S3 프로토콜만 쓰므로(s3fs 수집, s3a Spark) 다른 S3 호환 저장소로 옮겨도 엔드포인트만 교체. 작은 파일을 큰 볼륨 파일에 묶어 저장해서, run마다 작은 Parquet이 쌓이는 원본에 유리하다

### 2.6 처리 흐름 요약

```
[10분마다]  수집: 예산 확인 → period=10 전 페이지 → raw 저장                     (레이크)
            변환: 워터마크 뒤의 확정된 run을 수집 시각 순으로 (관측 적재는 delta·full 워터마크를 따로 둔다)
            → 타입 변환·run 안 중복 제거 → stg.obs_status                         (DW)
            → ops.charger_state와 비교 → core.evt_transition, charger_state 갱신   (DW → 서빙)
              (마스터 관측에서 찾은 변화는 source=reconciled)
            → 전이에서 상태 3이 이어진 구간을 묶어 core.fact_session MERGE         (DW)

[1일 1회]   53페이지 수집 → raw 저장 (위 변환 흐름이 순서대로 처리)
            → core.dim_station·dim_charger SCD2

[1일 1회]   Iceberg 유지보수 (별도 DAG): 작은 파일 합치기, 오래된 스냅샷·고아 파일 정리

[1일 1회]   변환이 어제의 끝을 지난 뒤, 최근 N주의 core.fact_session → mart.agg_occupancy_hourly, agg_station_hourly, agg_station_speed_hourly
            차원의 현재 버전 → mart.station, mart.charger
            → mart.agg_abnormal, ops.quality_metrics
```

역할: 10분 수집은 **움직임**(변경분), 일 1회 수집은 **전체 모습과 정답지**(마스터 + 보정), 일 1회 집계는 **사용자용 요약**. 집계는 API 호출 없음.
정제·전이·세션·집계는 Spark 태스크이고, 미처리 원본 run을 전부 처리하는 워터마크 방식이라 변환이 멈췄다 살아나도 따라잡는다 (7장).

## 3. 기술 스택

선택 기준: 1인 운영 가능, 개발 PC와 운영 노드가 같은 구성, 바꿀 때 한 곳만 바꾸면 될 것.

| 영역 | 선택 | 이유·비고 |
|---|---|---|
| 언어 | Python 3.11 (파이프라인·API), TypeScript (프론트) | |
| 패키지 관리 | uv (`pyproject.toml`, lock) | 설치 빠름. 모든 이미지 빌드에 사용 |
| 오케스트레이션 | Apache Airflow 3.3 공식 이미지 + docker·git provider를 constraints로 고정한 얇은 이미지(`docker/airflow/`), LocalExecutor | Airflow는 지휘만. 계산 분배는 Spark. 로그인은 SimpleAuthManager(비밀번호는 `.env`) |
| DAG 배포 | Airflow 3 DAG bundle (`GitDagBundle`) | Git `deploy` ref를 추적. run마다 DAG 버전 기록. 서버에 DAG 파일을 두지 않음 (8.3) |
| 태스크 실행 | Docker provider `DockerOperator`, 런타임별 이미지 | 기본은 A의 Docker, 학습 등은 `docker_url`로 B |
| HTTP 클라이언트 | httpx + tenacity | 동기로 충분(페이지 순차). 재시도·백오프는 tenacity |
| 설정 | pydantic-settings | `EONJE_` 환경변수 → 타입 검증된 설정 객체. `config.py` 하나 |
| 수집 저장 | pyarrow + s3fs | 수집은 Spark 없이 Parquet 쓰기만 |
| 변환·집계 | **Apache Spark (PySpark), standalone 클러스터, client 모드** | 단일 엔진. 10분 증분과 백필이 같은 코드. 노드 추가 시 worker만 붙임 (8.2) |
| 원본 저장 | Parquet, SeaweedFS (S3 호환, `weed server -s3`) | 수집은 s3fs, Spark는 s3a. S3 접속 키는 SeaweedFS S3 identity 설정(JSON)으로, 버킷은 `weed shell`의 `s3.bucket.create`로 만든다 |
| DW 테이블 | **Apache Iceberg** (SeaweedFS `eonje-warehouse` 버킷, JDBC 카탈로그는 Postgres `eonje` DB) | Parquet 파일 묶음을 원자적 커밋·스키마 변경·시간 여행·`MERGE`가 되는 테이블로. 새 상시 서비스 없음. Spark가 쓰고 DuckDB·PyIceberg가 복사 없이 읽는다. SeaweedFS 위 호환은 PoC로 확인(2026.11.03, 8.2) |
| 서비스 DB | PostgreSQL 16 (1 인스턴스, `airflow`·`eonje` 2 DB), SQLAlchemy 2 ORM (Declarative, `Mapped[]`), psycopg 3, Alembic | 마트·현재 상태·운영 테이블. 파이프라인 테이블은 이 모델이 스키마·마이그레이션의 단일 출처이고, 마트는 Django가 맡는다 (6장). 적재는 Spark JDBC 스테이징 → `INSERT ... ON CONFLICT` |
| 예측 | LightGBM, 생존분석 등 표 데이터 모델 | 주 1회 학습(B), 매시 배치 추론 → 예측 테이블. 서빙은 테이블 조회만 (10장) |
| 자연어 요약 | 외부 LLM API | 자체 호스팅 안 함. 생성한 문장만 저장 |
| 분석 | Jupyter + DuckDB, PyIceberg | 원본 Parquet·Iceberg 테이블 탐색·검증. 변환·서빙 경로에는 안 씀 |
| API | Django, Django REST framework | `/v1/` 버전 고정. 응답 스키마 = 웹·모바일 공통 계약. 선택 이유는 9장 |
| 프론트 | Next (React + TypeScript) | 공개 페이지는 서버에서 그린다(검색 노출). API만 호출, 로직 없음. 노드 A의 컨테이너로 돌린다 (9장) |
| 지도 | Kakao Maps JS SDK | 국내 지도 품질·무료 쿼터. 모바일은 네이티브 SDK로 교체, 데이터는 동일 |
| 차트 | 정하지 않았다 (초안은 Apache ECharts) | v1의 히트맵과 하루 띠는 도구 없이 그릴 수 있다 (시안이 그렇게 그렸다). 선과 막대가 필요한 화면이 생길 때 정한다 (12장, web-design.md 4장 "그림의 형식") |
| 공개·TLS | Cloudflare Tunnel + Cloudflare DNS (무료 플랜) | 포트포워딩·고정 IP·인증서 관리 없음. 집 IP 비노출, 기본 DDoS 방어 |
| 관리 접근 | Tailscale | SSH, Airflow·Spark·SeaweedFS·Grafana UI. CD 러너도 tailnet으로 접속 |
| 컨테이너 | Docker, docker compose (노드별 파일) | 개발 PC = 노드 A 구성 |
| 이미지 레지스트리 | GHCR (`ghcr.io/jungyu333/eonje-*:<git-sha>`) | Actions `GITHUB_TOKEN`으로 푸시. 공개 이미지라 서버 pull에 인증 불필요. compose와 DAG는 이미지 이름을 `${EONJE_IMAGE_REPO}-<runtime>:${EONJE_IMAGE_TAG}`로 만든다: 개발 PC `eonje`·`dev`(`make build`), 운영 `ghcr.io/jungyu333/eonje`·git sha |
| 운영 노드 | 집 미니PC (A 상시, B는 부족 신호 시 추가) | 8.1 |
| 테스트 | pytest, 실제 응답 fixture, 로컬 SparkSession | `transform/`은 fixture로 커버. DB 테스트는 `db` 마커 + Actions `services:` Postgres. Spark 테스트는 `spark` 마커로 `eonje-spark` 이미지 안에서 돈다 (`make test-spark`, 8.2) |
| 품질 | ruff (lint·format), mypy strict, pre-commit | 커밋 훅: ruff(프로젝트 venv 버전), ruff-format, EOF·공백·YAML·TOML 검사, 대용량 파일·개인키 차단, `eonje/`를 건드리면 레지스트리 import 테스트. push 훅: `make check`(ruff, mypy, 단위 테스트). Claude Code hook: 에이전트가 고친 파일에 ruff, `.env` 접근 차단 (README "자동 검사"). DB·Spark 테스트는 CI |
| CI | GitHub Actions | PR: ruff + mypy + pytest, collector 이미지 스모크, Airflow 이미지 + DAG 무결성 검사, DB 테스트, Spark 이미지 스모크 + Spark 테스트. main: 테스트는 다시 돌리지 않고 이미지 빌드·스모크·DAG 검사만 한 뒤 GHCR에 `<sha>`로 푸시 (8.3) |
| CD | GitHub Actions + Tailscale + SSH | main: 이미지 GHCR 푸시 → 노드에 compose 배포 → 헬스체크 → `deploy` ref 이동 (8.3) |
| 알림·관측 | A 단독: 텔레그램 봇. B 추가 후: Prometheus + Grafana + Loki (B에서 실행) | A가 죽어도 B에서 알림 발송 |
| 백업 | 로컬: B로 버킷 동기화(`weed filer.sync` 또는 rclone)·`pg_dump`. 오프사이트: R2 또는 B2 | 8.5 |
| 시크릿 | 노드의 `.env`(서버에서 직접 관리), GitHub Secrets(배포 SSH 키, Tailscale OAuth) | 레포에는 `.env.example`만 |

보류한 것: Kubernetes·k3s(compose로 시작, B 추가 시 재검토 — 8.6), Celery/Redis(LocalExecutor로 충분), dbt(변환이 Spark 코드로 충분), Kafka 등 스트리밍(10분 배치면 됨), async SQLAlchemy(읽기 전용 API에 이득 적음), pandas·DuckDB 변환 경로(Spark 단일 엔진으로 통일), 포트포워딩 + certbot(Cloudflare Tunnel로 대체), self-hosted Actions runner(public 레포에서 fork PR 코드가 서버에서 돌 위험), LLM 자체 호스팅, Postgres 인스턴스 분리(DB 분리로 충분), MinIO(2025.10 커뮤니티 Docker 이미지·바이너리 배포 중단, 2026.04 저장소 아카이브 → 보안 패치 없음. 작은 파일 대량 저장에 유리하고 유지보수가 활발한 SeaweedFS로 대체, 2026.10.28), ClickHouse·Trino 같은 별도 조회 엔진(대화형 SQL이 필요해지면 B에 Iceberg를 읽는 엔진으로만 붙인다. 데이터는 갖지 않음, 2026.10.29), 관리형 DW(BigQuery·Snowflake — 비용, 홈서버 운영 원칙과 맞지 않음), Postgres 안의 `stg`·`core` 스키마(Iceberg 호환 확인이 실패할 때의 전환 경로, 11장).

## 4. 데이터 소스

한국환경공단 "전기자동차 충전소 정보" OpenAPI (공공데이터포털, 서비스 `B552584/EvCharger`). 활용가이드 v1.25 (2026.07.01). 개발계정 **일 1,000회**.

Base: `https://apis.data.go.kr/B552584/EvCharger/`

| 오퍼레이션 | 용도 | 주요 파라미터 | 응답 |
|---|---|---|---|
| `getChargerInfo` | 충전기 마스터 + 현재 상태 | `zcode`, `zscode`, `kind`, `kindDetail`, `statId`, `chgerId` | 40여 필드 |
| `getChargerStatus` | 상태만 (경량) | `period`(분, 1~10, 기본 5) + 위 필터 | `busiId statId chgerId stat statUpdDt lastTsdt lastTedt nowTsdt` |

공통: `serviceKey`, `pageNo`, `numOfRows`(10~9,999), `dataType=JSON`. 응답 `resultCode`, `totalCount`, `items.item[]`.

### 실측 (2026.10.09 금 14:00~14:20 KST)

| 호출 | totalCount | 비고 |
|---|---|---|
| `getChargerInfo` 전체 | **526,239** | 9,999건씩 53페이지 |
| `getChargerInfo zcode=11` (서울) | **76,005** | 14.5%, 8페이지 |
| `getChargerStatus period=10` | **13,668** | 전국의 2.6%, 2페이지 |
| `getChargerStatus period=1` | **0** | 비정상. 상류 배치 반영 지연 또는 하한 미준수로 추정. 짧은 period 사용 안 함 |

### 필드에서 확인된 사실

- `statUpdDt`는 운영기관마다 의미가 다르다. 환경부(ME) 충전기는 상태 변화 없이도 15분쯤마다 갱신됨(주기 보고). 전체 2.6%만 10분 내 갱신이므로 다른 기관은 변경 시만 올리는 것으로 보임. → **`statUpdDt`만 보고 전이라고 판단하지 않는다.** 관측으로 저장하고 전이는 직전 상태와 비교해 계산한다. 상태가 바뀐 것으로 판정된 관측에서는 `statUpdDt`를 전이 시각으로 쓴다 (2026.11.22 운영 데이터로 확인, 7장 "전이 계산").
- 실제 전이도 잡힌다: `stat=3`이 되며 `nowTsdt`와 `statUpdDt`가 1초 차이로 기록됨.
- `lastTsdt`/`lastTedt`(마지막 충전 시작·종료)와 `nowTsdt`(지금 충전 시작)는 **운영기관마다 뜻이 다르다** (2026.11.22 운영 데이터로 확인. 기관은 충전소 ID 앞 두 글자로 나눴다). 초안은 "충실히 채워져 있어 세션을 복원할 수 있다"고 봤다. 채워져 있는 것은 맞지만 뜻이 하나가 아니다
  - 환경부(ME): 충전 중일 때 `nowTsdt`가 지금 충전의 시작이고 `lastTsdt`/`lastTedt`는 직전 충전이다(99.7%). 끝나면 `lastTsdt`가 앞서 본 `nowTsdt`와 같아진다(95%). 끝난 충전이 필드에 나타나기까지 중간값 7분. 급속이라 충전 길이는 중간값 32분
  - 그 밖의 기관: 충전 중에 `lastTsdt`가 직전 충전을 가리키는 곳, 지금 충전을 가리키는 곳, `nowTsdt`보다 뒤의 값인 곳이 섞여 있다. 한 기관 안에서는 대체로 일관된다. 끝난 뒤 `lastTsdt`가 `nowTsdt`와 이어지는 비율(60초 오차 허용)이 95% 이상인 기관은 충전기 기준 36%, 50% 미만인 기관이 19%다. 충전기가 가장 많은 기관은 같은 값으로 이어지는 경우가 없다. 끝난 충전이 필드에 나타나기까지 중간값 10분이지만 상위 25%는 104분 이상이다
  - → **세션의 뼈대로 쓰지 않는다.** 세션은 전이로 만든다 (7장 "세션"). 필드는 기관별 보정값으로 남겨 둔다 (12장)
- `nowTsdt`는 충전 중(상태 3)인 관측의 99.7% 이상에 값이 있고, 다른 상태에서는 대부분 비어 있다.
- `statId`는 숫자 8자리가 아니라 `ME174013`처럼 기관 코드 접두 문자열.
- `maker`(제조사) 필드가 문서에 없는데 옴. `powerType`은 빈 값. → 원본은 가공 없이 저장.
- 상태 코드가 문서 두 곳에서 다름. 필드 설명: 0 알수없음 / 1 통신이상 / 2 사용가능 / 3 충전중 / 4 운영중지 / 5 점검중. 공통코드표: 2 충전대기, 6 예약중, 9 상태미확인 추가. → enum 고정 금지. 미지 코드도 저장, 집계 시 매핑.
- 요청 명세에 `statId`·`chgerId`가 필수로 표기돼 있으나 없어도 호출됨 (표기 오류).
- 정렬이 기관·등록 순이라 한 페이지로 분포 추정 불가.
- 지역 코드가 2026년에도 계속 변경됨(v1.25, "12 전남광주통합특별시"). 코드표는 버전 관리되는 참조 데이터로.
- 키: 브라우저는 Encoding 키, `requests params=`는 Decoding 키.

### 차원으로 쓸 수 있는 마스터 필드

`kind`/`kindDetail`(시설 유형 10/70여 종), `zcode`/`zscode`(시도/시군구), `busiId`(운영기관 140여), `chgerType`(11종, NACS 포함), `output`(kW), `method`(단독/동시), `limitYn`/`limitDetail`, `parkingFree`, `useTime`, `year`(설치년도), `floorType`/`floorNum`, `delYn`/`delDetail`(철거 이력), `maker`.

실측(2026.11.10 마스터): `maker`가 비어 있던 충전기 약 20만 대(전체의 38%)가 하루 사이에 제조사 이름으로 채워져 왔다. 수집 코드는 그대로였고 그 뒤 run에서는 다시 바뀌지 않았다. 차원에는 그날 20만 건의 새 버전으로 남았다 (운영 `load_dims` 첫 실행에서 확인, 2026.11.16). 마스터 필드는 이렇게 한꺼번에 바뀔 수 있다.

### 공휴일: 특일 정보 API (2026.11.15)

한국천문연구원 "특일 정보" OpenAPI (공공데이터포털, 서비스 `B090041/openapi/service/SpcdeInfoService`). `core.dim_date`의 공휴일 출처다. EvCharger와 같은 계정의 서비스 키를 쓰고, 활용신청은 API마다 따로 한다.

- 오퍼레이션 `getRestDeInfo`(공휴일 정보). 파라미터 `serviceKey`, `solYear`, `numOfRows`, `pageNo`, `_type=json`. `solMonth`를 빼면 한 해 전체가 한 번에 온다 (2026년 22건)
- 응답은 `response.header.resultCode`, `response.body.items.item[]`, `totalCount`로 EvCharger와 모양이 다르다. 항목은 `locdate`(숫자 `20260101`), `dateName`, `isHoliday`(Y/N), `dateKind`, `seq`
- 대체공휴일(`대체공휴일(삼일절)`)과 선거일(`전국동시지방선거`)이 들어 있다. 어떤 날이 공휴일인지는 코드에 규칙으로 두지 않고 `isHoliday`만 따른다
- `seq`가 2인 항목이 있다 (같은 날짜의 다른 특일과의 순번으로 보인다). 같은 날짜에 공휴일 항목이 둘 이상 오면 `seq` 순으로 이름을 잇는다 (2026년 응답에는 그런 날짜가 없어 실제 응답으로 확인하지는 못했다)
- 다음 해 공휴일은 미리 발표된다 (2026.11.15에 2027년 조회 가능)
- 지난 연도도 다시 받을 수 있어 원본을 따로 저장하지 않는다. 호출도 `api_call_log`에 남기지 않는다 (그 테이블의 행 수가 EvCharger 하루 한도 계산이다)
- 확인하지 못한 것: 하루 호출 한도(하루에 몇 번만 부른다), 0건·1건일 때의 응답 모양(파서는 빈 값과 객체 하나를 모두 받는다)
- 다른 후보였던 파이썬 `holidays` 패키지와 CSV 직접 관리는 임시공휴일 반영이 사람 손에 달려 있어 택하지 않았다

## 5. 수집 전략

호출 한도가 설계를 결정한다. 한도·간격·지역은 전부 설정값이고, 운영계정 전환 시 설정만 바꾼다.

| 수집 | 주기 | 호출/일 | 내용 |
|---|---|---|---|
| 마스터 전체 | 1일 1회 (KST 03:11) | 53 | `getChargerInfo` 전 페이지 (2026.11.09 실측 528,892건 = 53페이지, 컨테이너 안에서 페이지당 약 1~8초). 차원 갱신 + 그날의 전체 상태 기준점 |
| 상태 변경분 | 10분 | 144 × 2~3 = 288~432 | `getChargerStatus period=10 numOfRows=9999` 전 페이지 |
| 여유 | | ~500 | 재시도, 수동 조회, (3단계) 알림용 집중 폴링 |

- 초기값 10분 간격. 며칠 `totalCount` 분포(특히 저녁 피크)를 쌓은 뒤 간격 조정. 5분 간격은 최대 917회로 한도에 붙어 보류.
- `period=10`에 10분 간격이면 겹침이 없다. 호출 실패 시 그 사이에 갔다가 돌아온 변화는 잃는다. `lastTsdt`/`lastTedt`로 메우는 것은 기관마다 필드의 뜻이 달라 보류했다 (4장, 12장). 겹침(5분 간격)으로 가면 같은 보고(`statUpdDt`가 같음)가 두 run에 보인다. 관측은 run마다 남기고(그 시각에도 그 상태였다는 사실이라 결측 판단에 쓰임), 전이는 상태가 같으면 생기지 않으므로 중복이 생기지 않는다 (6장).
- **예산 관리자** (`budget/policy.py`, 순수 함수):
  - 모든 HTTP 시도(재시도 포함)를 시도마다 독립 트랜잭션으로 `api_call_log`에 기록한다. 태스크가 롤백돼도 기록은 남는다 (기록이 사라지면 사용량을 적게 센다)
  - "오늘"은 KST 자정 기준 하루 `[00:00, 다음 날 00:00)`
  - 상한 = `floor(EONJE_API_DAILY_LIMIT × EONJE_BUDGET_SAFETY_RATIO) − EONJE_BUDGET_RESERVE_CALLS`. 기본 1000 × 0.95 − 0 = 950 (NFR-01: 한도 95% 전에 멈춤)
  - 남은 호출 = 상한 − 오늘 사용량. 페이지마다 최대 `api_max_attempts`번 시도하므로 **페이지 상한 = 남은 호출 // api_max_attempts**. 재시도가 몰려도 한도를 넘을 수 없다. 1페이지도 안 되면 그 run은 호출 없이 건너뛴다
  - 첫 버전(2단계)의 단순화: 남은 호출을 지금 run에 모두 허용한다. 평소 사용량(하루 약 485회)이 상한보다 한참 낮아서다. **잔여 실행 횟수에 맞춘 배분은 5단계**, 마스터 DAG 몫 예약(`EONJE_BUDGET_RESERVE_CALLS`를 마스터 1회분 = 53 × api_max_attempts 이상으로)은 **3단계에서 하지 않기로 했다** (2026.11.09): 마스터가 한도가 리셋된 직후(KST 03:11)에 돌아 그때까지 쓴 호출이 수십 회뿐이라, 최악의 경우(159회)도 상한 안에 든다. 운영에서 잘린 마스터 run이 보이면 다시 검토한다
  - 동시 실행 경쟁: 판단(`count_calls` → `decide`)과 호출 사이에 다른 수집 잡이 호출하면 두 잡이 같은 사용량을 보고 각자 상한만큼 쓸 수 있다. **상태 변경분(`fetch_delta`)은 직렬화하지 않는다** (2026.11.09 리뷰로 결정): API가 호출 시각 기준 최근 N분만 주므로, 다른 수집을 기다리느라 늦게 부르면 지연 허용치 안이라도 앞쪽 변경분을 잃는다. 예산 경쟁은 delta 1회가 최대 3페이지 × 3회 = 9회라 상한 여유가 흡수한다. 지연에 둔감한 API 태스크(마스터, 앞으로의 코드 갱신 등)만 Airflow pool `evcharger_api`(슬롯 1, `airflow-init`이 `airflow pools set`으로 만든다)에 넣어 서로 겹치지 않게 한다. pool은 Airflow 태스크에만 걸리므로 수동 CLI 실행(`make run`)은 막지 못한다. 그것까지 막아야 하면 수집 동안 Postgres advisory lock(`pg_advisory_lock`)을 잡는다
- 페이지 사이 상태 변화: 한 수집 안에서 페이지가 다른 시각에 조회되므로, 관측 시각은 페이지 응답 시각이 아니라 **수집 시작 시각(버킷)**으로 통일. 원본에는 페이지 응답 시각도 남김.
- 페이징 드리프트 (2026.10.29 첫 실수집에서 확인): 페이지를 받는 사이에 최근 N분 창이 움직여 `totalCount`가 바뀐다. 실측 1페이지 13,297 → 0.9초 뒤 2페이지 13,290, 받은 행 13,290 (모두 고유, 중복 없음). 응답이 `statUpdDt` 순으로 정렬돼 있지 않아서, 행이 빠지면 페이지 경계의 행이 어느 페이지에도 안 들어갈 수 있다 (누락).
  - manifest에 `page_size`, `expected_pages`를 남긴다. 받은 페이지 < `expected_pages`면 **예산 잘림**, 다 받았는데 `row_count ≠ total_count`면 **드리프트** (`drift = total_count − row_count`, 양수는 누락, 음수는 중복 가능성)로 구분해 경고한다
  - 드리프트 크기를 4단계 품질 지표(`ops.quality_metrics`)로 쌓는다. 누락은 마스터 대조(스냅샷 보정)로 메운다. `lastTsdt`/`lastTedt`로 세션을 복원하는 것은 보류했다 (12장)
  - 간격 재검토 (2단계 `ev_status_10min` DAG 작업 때): 10분 간격 + `period=10`은 겹침이 0이라 스케줄 지연만큼 창 사이에 틈이 생긴다. 피크 `totalCount` 실측 후 5분~8분 간격(겹침)을 예산과 함께 결정
- 스냅샷 보정: 마스터 전체 조회의 `stat`를 기준점으로 삼아, 변경분으로 추적 중인 상태와 불일치하는 충전기를 찾아 보정 이벤트를 만든다 (놓친 전이의 사후 기록). 불일치 비율을 지표로 남긴다. full run도 delta run과 같은 변환 흐름에서 수집 시각 순서대로 처리해, 보정이 밀린 delta보다 먼저 일어나지 않게 한다 (7장).

## 6. 데이터 모델

### 원본 (Parquet, SeaweedFS, run 단위)

경로 (`storage/raw/paths.py`). 버킷은 `EONJE_RAW_BUCKET`, 접속은 `EONJE_S3_ENDPOINT_URL`·`EONJE_S3_ACCESS_KEY`·`EONJE_S3_SECRET_KEY`. 경로에는 스킴이 없고, 수집기(s3fs)는 그대로, Spark는 `s3a://`를 붙여 쓴다.

```
{bucket}/charger_status/dt=YYYY-MM-DD/run=<run_key>/page=NNN.parquet
{bucket}/charger_status/dt=YYYY-MM-DD/run=<run_key>/_manifest.json
{bucket}/charger_info/...   (같은 구조)
```

- **`dt`는 수집 시각(`collected_at`)의 KST 날짜**(`partition_date`). 기록기가 `run.dt`와 맞지 않으면 거부한다 → 같은 run이 두 날짜 파티션에 생기지 않는다
- `run_key`는 경로에 안전한 문자만(`[0-9A-Za-z_.-]`). Airflow run_id에서 결정적으로 만든다 (`run_key_from_run_id`)
  - 이미 안전한 run_id는 그대로 쓴다. 문자를 `-`로 바꾸거나 앞에 `r`을 붙였다면 끝에 `-<원문 sha256 앞 8자>`를 붙인다
  - 이유: 치환만 하면 서로 다른 run_id(`a:b`, `a/b`, `a-b`)가 같은 `run=` 폴더가 되어, 한 run이 다른 run의 원본을 덮어쓴다
  - 예: `scheduled__2026-10-26T01:10:00+00:00` → `scheduled__2026-10-26T01-10-00-00-00-<hash8>`
- 컬럼: 응답 item의 필드 전부를 **string**으로 받은 그대로(미지 필드 유지, 문자열이 아닌 JSON 값은 JSON 표기 그대로) + 메타 `collected_at`(timestamp UTC), `page_fetched_at`(timestamp UTC), `page_no`(int32). 타입 변환은 정제 단계에서
- 스키마는 페이지에 나온 필드로 정해져 페이지·run마다 컬럼 구성이 다를 수 있다. Spark는 `mergeSchema`로 읽는다 (전부 string이라 타입 충돌 없음)
- 시각은 모두 시간대가 있어야 하고 UTC로 저장한다. 시간대 없는 시각은 거부

쓰기 규칙 (`storage/raw/writer.py`, `storage/raw/run.py`):
- 페이지는 메모리 버퍼에 Parquet(zstd)으로 다 쓴 뒤 한 번에 올린다 → 실패하면 객체가 생기지 않는다
- run은 `start → write × N → finish`. `start`는 **manifest를 먼저 지우고** run 폴더를 비운다(재실행 때 지난 페이지가 남지 않음). `finish`는 모든 페이지를 쓴 뒤 **`_manifest.json`을 마지막에** 쓴다
- **manifest가 있는 run만 완료된 run이다.** 읽는 쪽(Spark 워터마크)은 manifest가 없는 run을 건너뛴다. 중간 실패·정리 실패 모두 manifest가 없는 상태로 남는다
- manifest: `version, dataset, operation, dt, run_key, collected_at(UTC), total_count(1페이지 값), row_count, page_size, expected_pages, pages`. 완료 시각처럼 재실행마다 바뀌는 값은 넣지 않는다. 받은 페이지 < `expected_pages`면 예산 상한으로 잘린 run, 페이지를 다 받았는데 `row_count ≠ total_count`면 페이징 드리프트 (5장)
- **완료된 run은 다시 받지 않는다** (2026.10.29). API는 '지금부터 최근 N분'만 주므로, 같은 run을 나중에 받으면 다른 데이터에 예전 `collected_at`이 붙고 `start`가 원래 원본을 지운다. 원본은 다시 받을 수 없다
  - manifest가 있으면 호출 없이 성공 (종료 코드 0)
  - `run_after`가 지금과 지연 허용치보다 멀면 호출 없이 건너뜀 (99). 밀린 run, catchup. 허용치는 데이터셋마다 다르다: 상태 변경분은 `EONJE_FETCH_MAX_LAG_MIN`(기본 = `EONJE_STATUS_PERIOD_MIN`, 그보다 클 수 없음. API 창이 최근 N분이라), 마스터는 `EONJE_MASTER_MAX_LAG_MIN`(기본 60. 응답이 '지금 전체'라 창 제약은 없지만 늦게 받은 run에 예전 시각이 붙지 않게)
  - 이 규칙은 `collect/run.py`의 공통 흐름 하나에 있고, 데이터셋별 차이(API, 데이터셋, 파라미터, 지연 허용치)만 `RunSpec`으로 넘긴다 (`collect/delta.py`, `collect/master.py`)
  - manifest가 없는 run(중간 실패)만 run 폴더를 비우고 다시 받는다. 다시 수집하고 싶으면 새 run_id
- 원본은 run 단위로 덮어쓸 수 있지만, 한 번 완료된 run의 내용은 같은 입력이면 같다 (멱등)

### DW (Iceberg `stg`·`core`, `storage/lake/iceberg.py`)

- 위치: SeaweedFS `eonje-warehouse` 버킷(`s3a://eonje-warehouse/`). 카탈로그는 Iceberg JDBC 카탈로그로 Postgres `eonje` DB의 `iceberg` 스키마에 둔다. Spark 카탈로그 이름은 `lake` (`lake.stg.obs_status`)
- 카탈로그 테이블(`iceberg_tables` 등)은 Iceberg가 만든다. Alembic이 지우려 들지 않도록 마이그레이션 비교에서 `iceberg` 스키마를 뺀다
- 스키마 정의는 `storage/lake/iceberg.py` 하나(`TABLES`). 적용은 멱등한 잡 `ensure-iceberg-tables`(`CREATE TABLE IF NOT EXISTS`, 없는 컬럼만 `ADD COLUMNS`). 컬럼 삭제·타입 변경은 하지 않고 새 컬럼으로 옮긴다. 기존 테이블에 추가하는 컬럼은 nullable이어야 한다(NOT NULL은 데이터가 있는 테이블에 추가할 수 없어 잡이 거부한다). 그래서 타입은 처음 만들 때 실제 응답으로 확인하고 정한다
- 테이블 속성 기본값: `format-version=2`, 쓰기(merge·update·delete)는 `copy-on-write`. 차원은 작고 하루 한 번 바뀌어 읽기가 단순한 쪽을 택했다. 10분마다 쓰는 팩트 테이블은 4단계에서 따로 정한다
- 날짜 파티션은 KST 날짜 컬럼(`*_date`)을 따로 두고 그 값으로 나눈다. Iceberg의 `days()` 변환은 UTC 기준이라 KST 날짜와 어긋난다

| 테이블 | 한 행 (grain) | 키 | 쓰기 방식 | 파티션 | 주요 컬럼 |
|---|---|---|---|---|---|
| `stg.obs_status` | 충전기 1대가 한 run에서 관측된 1회 (`observed_at` = run의 `collected_at`) | `stat_id, charger_id, run_key` | 추가만. 키가 이미 있으면 무시 (`MERGE ... WHEN NOT MATCHED INSERT`). 적재 전 run 안 중복(페이징 드리프트)은 키당 하나로 줄이고, 고르는 기준은 결정적이어야 한다: `stat_upd_dt`가 늦은 행 → `page_no`가 큰 행(나중에 받은 페이지) → 그래도 같으면 나머지 컬럼 값의 사전순. 원본에서 다시 만들어도 같은 행이 남는다. run이 달라 같은 보고가 다시 보이면 별개의 관측으로 남긴다. 키에 `observed_at`이 아니라 `run_key`를 쓰는 이유: `collected_at`은 Airflow 논리 시각(`run_after`)이라 delta run과 full run이 같은 시각을 가질 수 있다 | `observed_date` | `status_code`, `stat_upd_dt`, `last_ts`, `last_te`, `now_ts`, `source`(delta/full), `run_key` |
| `core.evt_transition` | 충전기 1대의 상태 변화 1회 (그것을 발견한 run 하나에 속함) | `stat_id, charger_id, at, run_key` | 추가만. 키가 이미 있으면 무시 (`MERGE ... WHEN NOT MATCHED INSERT`). 마스터 관측에서 찾은 전이는 `source=reconciled` | `at_date` | `from_status`, `to_status`, `at`(바뀐 상태가 보고된 시각. 정확한 전이 시각이 아니다, 7장), `detected_at`(발견한 관측의 `observed_at`), `source`(observed/reconciled) |
| `core.fact_session` | 충전기 1대의 점유 1회 (상태 3이 이어진 구간, 7장 "세션") | `stat_id, charger_id, started_at` | `MERGE`: 없는 키는 넣고, 진행 중인 행(`ended_at`이 NULL)은 닫는 전이가 오면 갱신 | `started_date` | `ended_at`(진행 중이면 NULL), `start_from_status`·`end_to_status`(어디서 들어왔고 어디로 나갔나), `start_source`·`end_source`(observed/reconciled), `start_run_key`·`end_run_key`(경계가 된 전이의 run). 길이는 저장하지 않는다 (`ended_at - started_at`) |
| `core.dim_station` | 충전소 1곳의 한 버전 | `stat_id, valid_from` | SCD2, 하루 1번 (`MERGE`: 바뀐 행은 현재 버전을 닫고 새 버전 추가) | 없음 | 이름·주소·좌표·시설 유형·지역·운영기관·이용시간·주차료·이용제한·교통약자 표시, `valid_to`, `is_current`, `row_hash`(속성 해시, 바뀐 행 판단), `source_run_key`(이 버전을 만든 full run) |
| `core.dim_charger` | 충전기 1대의 한 버전 | `stat_id, charger_id, valid_from` | SCD2, 하루 1번 (`MERGE`) | 없음 | 타입·출력·방식·전원 유형·제조사·설치년도·층·삭제 여부, `valid_to`, `is_current`, `row_hash`, `source_run_key` |
| `core.dim_date` | 날짜 1일 | `date` | 하루 1번 다시 만들어 지금 테이블과 다를 때만 전체 덮어쓰기 (작은 테이블이라 `MERGE` 규칙의 예외) | 없음 | `year`·`month`·`day`, `day_of_week`(ISO, 1=월), `is_weekend`, `is_holiday`, `holiday_name` |

- 팩트는 **추가만** 한다. 고칠 일은 새 행으로 남긴다 (보정 전이). 예외는 세션 종료 갱신 하나
- **키가 있는 테이블은 단순 `append`로 쓰지 않는다.** Iceberg에는 고유 제약이 없어 재실행하면 중복 행이 생긴다. 키 충돌 무시는 `MERGE ... WHEN NOT MATCHED INSERT`로 구현한다. 단순 `append`는 키가 없는 테이블에만
- **`MERGE`의 `ON` 절에 파티션 컬럼 범위를 함께 건다.** 키만 쓰면 매번 대상 테이블 전체를 읽어 비용이 데이터와 함께 계속 커진다. 파티션 컬럼(`observed_date`·`at_date`·`started_date`)은 키 시각에서 파생되므로, 소스에 나온 날짜만 대상으로 좁혀도 결과는 같다 (예: `t.observed_date IN (date'2026-11-03', ...) AND t.stat_id = s.stat_id AND ...`). Spark는 `MERGE`의 `ON` 절에 서브쿼리를 받지 않으므로, 소스에서 날짜를 먼저 모아 **리터럴로** 넣는다(PoC에서 확인)
- 디멘션 연결: 팩트 시각이 디멘션의 `[valid_from, valid_to)`에 들어가는 버전. 현재 버전은 `valid_to = 9999-12-31`, `is_current = true`
- **차원 SCD2 규칙 (`transform/dims.py`, 2026.11.15).** 마스터 run 하나는 그 시점의 전체 스냅샷이다. 현재 버전(`is_current`)과 `row_hash`를 비교해 바뀐 것만 반영한다
  - 속성이 바뀐 키: 현재 버전을 닫고(`valid_to` = run의 `collected_at`, `is_current = false`) 새 버전을 연다(`valid_from` = `collected_at`)
  - 스냅샷에 없는 키: 현재 버전을 닫기만 한다. 다시 나타나면 새 버전을 연다 (그 사이 구간에는 버전이 없다)
  - 바뀐 게 없으면 변경분이 0행이다. 같은 run을 다시 반영해도 결과가 같다
  - 값 정리: 앞뒤 공백(탭·전각 공백 포함)을 지우고 빈 값은 NULL, 숫자는 `try_cast`(숫자가 아니면 NULL). `row_hash`는 원문이 아니라 이렇게 정리·변환한 저장값으로 계산한다 (원문으로 계산하면 `"050"`과 `"50"`이 저장값은 같은데 다른 버전이 된다)
  - 키당 한 행: 충전소 속성은 충전기 행마다 반복되므로 `chgerId`가 가장 작은 행의 값을 쓴다. 같은 충전기가 두 번 나오면(페이징 드리프트) 나중 페이지의 행을 쓴다. 키가 빈 행은 버린다
  - 반영은 테이블마다 `MERGE` 한 번(Iceberg 커밋 하나): `(키, valid_from)`이 같으면 `valid_to`·`is_current`만 갱신하고, 없으면 추가한다. 두 차원은 서로 다른 커밋이라 사이에 실패하면 다시 돌려 맞춘다 (변경분을 현재 테이블에서 다시 계산하므로 결과가 같다)
- **날짜 차원 규칙 (`load/dates.py`, 2026.11.15).** `EONJE_DIM_DATE_FIRST_YEAR`(2026)의 1월 1일부터 공휴일이 발표된 마지막 해의 12월 31일까지 하루 한 행
  - 요일·주말은 계산하고 공휴일은 특일 정보 API의 `isHoliday`를 따른다 (4장). `is_holiday`는 공휴일 목록에 있는 날만 참이고 보통의 토·일은 거짓이다. 쉬는 날은 `is_weekend OR is_holiday`로 판단한다
  - 해마다 한 번씩 조회한다 (첫 해 ~ 내년). 올해까지의 해에 공휴일이 0건이면 응답이 잘못된 것으로 보고 실패하고 테이블은 그대로 둔다. 내년은 발표됐을 때만 넣는다
  - 새로 만든 행을 지금 테이블과 날짜별로 비교해 **다를 때만** `INSERT OVERWRITE`로 전체를 바꾼다 (커밋 하나). 같으면 쓰지 않아 스냅샷이 쌓이지 않고, 바뀐 날짜(임시공휴일 등)는 로그에 남는다
  - 쓰이는 곳: 집계에서 요일을 붙이고 공휴일을 평일 패턴에서 빼거나 따로 묶는다(6단계). 예측의 입력(9단계). 지금은 읽는 곳이 없다
- **관측 규칙 (`transform/observations.py`, 2026.11.23).** 원본 한 행(충전기 1대가 run 1회에 나온 것)이 `stg.obs_status` 한 행이다
  - 상태 변경분(delta)과 마스터(full) 응답의 상태 필드(`stat`, `statUpdDt`, `lastTsdt`, `lastTedt`, `nowTsdt`)만 쓴다. 마스터 응답에도 같은 필드가 있어 `source`만 다르다
  - 값 정리는 차원과 같은 함수를 쓴다(`transform/text.py`): 앞뒤 공백을 지우고 빈 값은 NULL. 키를 양쪽에서 똑같이 정리해야 차원과 조인이 맞는다
  - 시각(`yyyyMMddHHmmss`)은 시간대 표시가 없는 KST라 Spark 세션 시간대(`Asia/Seoul`)로 읽는다. 읽을 수 없는 값은 실패하지 않고 NULL이다. `observed_date`는 `observed_at`의 KST 날짜로, 원본의 `dt`와 같다
  - 키(`statId`, `chgerId`)가 빈 행은 버린다. `status_code`는 받은 값 그대로 두고 해석하지 않는다
  - 잘린 run(예산 상한)도 넣는다. 차원과 달리 관측은 행 하나하나가 유효하다. 행이 없는 run은 읽지 않고 워터마크만 넘긴다
- 유지보수 (하루 1번): 작은 파일 합치기(`rewrite_data_files`), 오래된 스냅샷 정리(`expire_snapshots`), 고아 파일 정리(`remove_orphan_files`). 10분마다 커밋해 작은 파일이 계속 생기므로 필수

### 서빙·운영 (Postgres `eonje` DB, `storage/postgres/models.py`)

| 테이블 | 키 | 쓰기 방식 | 내용 |
|---|---|---|---|
| `ops.charger_state` | `stat_id, charger_id` | 10분마다 갱신 | 충전기별 마지막으로 알려진 상태 (전이 계산용 현재 상태). `status_code`와, 그 상태를 알려 준 관측의 `observed_at`·`run_key`. 더 새로운 관측으로만 바뀐다. `run_key`는 `"C"` 콜레이션. 갱신이 잦아 DW가 아니라 Postgres. 지금은 기본 스키마에 있다 (`charger_state`, `storage/postgres/charger_state.py`) |
| `ops.api_call_log` | `id` (PK), 인덱스 `called_at` | 추가만 | EvCharger API HTTP 시도 1회 = 1행 (재시도 포함, 일일 한도 계산 기준). `called_at`, `job`, `run_id`(Airflow 원문), `operation`, `page_no`, `attempt`, `params`(JSONB, serviceKey 제외), `http_status`, `result_code`, `total_count`, `elapsed_ms`. 지금은 기본 스키마에 있다 (아래) |
| `ops.transform_watermark` | `task` | 태스크가 자기 쓰기를 커밋한 뒤 갱신 | 변환 태스크별로 처리한 마지막 원본 run (`collected_at`, `run_key`). 더 뒤의 run으로만 갱신된다(뒤로 가지 않는다). `run_key`는 `"C"` 콜레이션이라 DB의 비교 순서가 Python·Spark의 코드포인트 순서와 같다. 지금은 기본 스키마에 있다 (`transform_watermark`, `storage/postgres/watermark.py`, 아래). 7장 |
| `ops.quality_metrics` | `metric, at` | 추가만 | 결측 구간, 불일치 비율, 미지 코드 수, 페이징 드리프트 |
| `mart.agg_occupancy_hourly` | `stat_id, charger_id, dow, hour` | 하루 한 번 전체 재계산 | 최근 N주(기본 4)의 요일×시간 칸마다: 점유된 시간(`occupied_seconds`), 볼 수 있었던 시간(`observable_seconds`), 볼 수 있었던 주 수(`observable_weeks`), 세션 수(`session_count`), 평균 세션 길이(`avg_session_seconds`, 세션이 없으면 NULL). 점유율 = 점유된 시간 ÷ 볼 수 있었던 시간 (저장하지 않는다) |
| `mart.agg_station_hourly` | `stat_id, dow, hour` | 하루 한 번 전체 재계산 | 충전소 단위 (충전기의 시간을 합산해서 나눈다. 충전기 점유율의 평균이 아니다) |
| `mart.agg_station_speed_hourly` | `stat_id, speed, dow, hour` | 하루 한 번 전체 재계산 | 충전소의 급속과 완속을 따로 합친 것 (FR-13). 값의 정의는 `agg_station_hourly`와 같다 (아래 "속도별 충전소 집계") |
| `mart.agg_period` | 한 행 | 집계 테이블과 같은 트랜잭션에서 교체 | 집계 기간의 시작·끝 날짜, 주 수, 계산 시각, "부족" 기준값 (아래 "집계 규칙") |
| `mart.station`·`mart.charger` | `stat_id` / `stat_id, charger_id` | 하루 한 번 통째로 교체 (잡 `copy-dims`) | 서빙하는 지역의 충전소·충전기 정보 (이름, 주소, 좌표, 운영기관, 타입, 출력, 급속/완속). 차원(`core.dim_*`)의 현재 버전을 복사한 것이다. API는 Postgres만 읽는데 차원은 Iceberg에 있어서 둔다 |
| `mart.agg_abnormal` | `stat_id, charger_id` | 하루 한 번 재계산 | 비정상 상태(1·4·5·9) 시작 시각, 지속 일수 |
| `mart.pred_*` | 대상별 | 매시 재계산 | 배치 추론 결과. API는 이 테이블만 읽음 (9단계) |
| `ops.ml_model` | `name, version` | 추가 | 모델 파일 경로(SeaweedFS), 학습 구간, 정확도, 운영 버전 여부 (9단계) |
| `ref_code_*` | 코드, 버전 | 버전 추가 | 상태·충전기타입·지역·시설·기관 코드표. Spark는 JDBC로 읽는다 |

**마트만 `mart` 스키마에 둔다** (2026.12.09 결정). 주인이 둘이라 경계도 둘로 한다: `mart`는 Django가 만들고 고치고, 파이프라인 테이블(`api_call_log`, `transform_watermark`, `charger_state`)은 SQLAlchemy·Alembic이 맡아 지금 자리(기본 스키마 `public`)에 그대로 둔다. 표의 `ops.`는 여전히 목표 이름이다.
- 파이프라인 테이블을 `ops`로 옮기지 않은 이유: 얻는 것은 이름 정리뿐인데 모델에 스키마 이름을 적고, 10분마다 쓰이는 운영 테이블을 옮기고, DB 테스트 하네스(임시 스키마 + `search_path`)를 다시 짜야 한다. 필요해지면 따로 한다 (12장)
- Alembic은 고치지 않는다. 기본 스키마만 비교하므로 `mart`의 테이블은 `alembic check`에 보이지 않는다
- 계정은 `eonje` 하나를 같이 쓴다. DB의 주인이라 스키마와 테이블을 만들 수 있고, Spark도 같은 계정으로 마트에 쓴다. `init.sh`와 운영 DB의 역할을 건드리지 않는다
- Django 쪽의 방법(`search_path`, 스키마를 만드는 명령, 테스트)은 9장

처음 결정(2026.12.01)은 "스키마를 나누지 않고 6단계에서 나눈다"였다.

**마트 테이블의 모양** (2026.12.09 확정, `backend/mart/models.py`). `station`, `charger`, `agg_occupancy_hourly`, `agg_station_hourly`, `agg_period` 다섯이다 (`agg_period`는 2026.12.14에 더했다. 아래 "집계 규칙의 세부"). 여섯째 `agg_station_speed_hourly`를 2026.12.20에 더한다 (아래 "속도별 충전소 집계"). `agg_abnormal`·`pred_*`는 쓰는 잡과 함께 만든다.
- **테이블 이름과 컬럼이 `eonje/`와 `backend/`가 만나는 유일한 지점이다.** 그래서 이름을 모델의 `db_table`로 고정한다 (Django의 기본 이름은 `mart_station`처럼 앱 이름이 붙는다). 컬럼 이름은 DW의 내부 이름(`stat_id`, `charger_id`, `stat_nm`…)을 그대로 쓴다. Spark가 차원을 복사할 때 이름을 바꾸지 않는다
- **코드 값은 받은 그대로 둔다** (`kind`, `chger_type`, `parking_free`의 `Y`/`N`). 뜻은 응답을 만들 때 붙인다. 문자 컬럼은 길이 제한이 없는 `text`다. 모르는 코드나 긴 값이 와도 쓰기가 실패하지 않는다
- `station`: 키는 `stat_id`. 이름·주소(`stat_nm`, `addr`, `addr_detail`, `location`), 좌표(`lat`, `lng`), 지역·시설(`zcode`, `zscode`, `kind`, `kind_detail`), 운영기관(`busi_id`, `busi_nm`, `busi_call`), 이용 조건(`use_time`, `parking_free`, `limit_yn`, `limit_detail`, `note`). 키 말고는 NULL을 허용한다. `zscode`와 `kind`에 인덱스. 차원에서 뺀 것: `bnm`, `traffic_yn`, SCD2 컬럼 (요구사항에 쓰는 곳이 없다)
- `charger`: `(stat_id, charger_id)`가 유일. `chger_type`, `output_kw`, `method`, `floor_type`, `floor_num`, `del_yn`, 그리고 출력에서 계산한 `speed`(`fast`/`slow`/NULL, 아래 "`copy-dims` 규칙"). 차원에서 뺀 것: `power_type`, `maker`, `install_year`, `del_detail`
- 집계 둘: `dow`는 1=월 … 7=일(`core.dim_date.day_of_week`와 같은 ISO), `hour`는 KST 0~23. 범위는 DB의 체크 제약으로 막는다. 초와 건수는 0 이상이다
- **키는 대리 키(`id`) + 자연 키의 유니크 제약이다** (`station`만 `stat_id`가 기본 키). Django 5.2의 복합 기본 키는 관리 화면이 지원하지 않는다. `id`는 테이블을 교체할 때마다 바뀌므로 밖으로 내보내지 않는다. 주소에는 `stat_id`·`charger_id`를 쓴다
  - `agg_period`는 예외다. 행이 하나뿐이라 자연 키가 없다. 대신 상수 식에 유니크 인덱스를 걸어 두 번째 행을 DB가 막는다 (`agg_period_single_row`). 다른 테이블에서 자연 키의 유니크 제약이 하는 일, 곧 잡이 행을 겹쳐 넣으면 교체가 실패하고 마트가 이전 내용으로 남는 것을 이 제약이 맡는다
- **테이블 사이에 DB 외래 키 제약을 두지 않는다.** `stat_id`는 Django에서 `station`으로 가는 관계로 선언하되 `db_constraint=False`다. ORM의 조인은 그대로 쓰고, 집계 잡이 테이블을 통째로 교체할 때 순서와 `TRUNCATE`가 제약에 걸리지 않는다. 없는 충전소를 가리키는 행을 DB가 막아 주지 않으므로, 차원의 현재 버전과 조인해서 쓰는 집계 잡이 그 일관성을 맡는다 (아래 "마트 규칙")

규칙:
- 시각: 저장은 UTC, 날짜 파티션과 요일·시간대 계산은 KST
- 결측: 관측이 없는 구간은 "모름"이다. "비어 있음"이 아니며 점유율 분모에서 뺀다
- 멱등성: 정제는 중복 키 무시, 전이는 키 기준 추가(같은 키면 무시), 세션은 `MERGE`, 마트는 최근 N주를 통째로 재계산. 변환 워터마크는 태스크마다 따로 둔다 (7장). 모든 계층은 아래 계층에서 다시 만들 수 있다 (원본 → `stg` → `core` → `mart`)

관측과 세션은 전국 기준으로 쌓고, 집계와 서빙은 설정된 지역(처음엔 서울)만. 나중에 전국으로 열 때 백필 가능.

**마트 규칙 (2026.12.08 확정, 구현은 6단계).**
- **마트 테이블의 주인은 Django다** (모델·마이그레이션, 9장). 다섯 테이블의 이름과 컬럼은 확정했다 (위 "마트 테이블의 모양"). 표의 나머지(`agg_abnormal`, `pred_*`)는 방향이다. Spark는 JDBC로 쓴다. 파이프라인 테이블(`api_call_log`·`transform_watermark`·`charger_state`)은 SQLAlchemy·Alembic에 그대로 둔다
- **점유율은 관측 수가 아니라 시간으로 잰다.** 상태 변경분은 바뀐 충전기만 알려 주므로 관측 수의 비율은 자주 바뀌는 충전기를 더 많이 센다. 그래서 세션(7장)이 차지한 시간을 쓴다. 재는 것은 충전이 아니라 점유다
- **지금 차원에 있는 충전기만 집계한다.** 마스터에 없는 충전기는 위치·출력을 몰라 보여 줄 수 없고, 닫히지 않는 세션을 남긴다 (7장 "검증"). 차원의 현재 버전과 조인하면 둘 다 빠진다
- **긴 세션은 그대로 넣는다.** 완속 세션의 4.9%가 하루를 넘는데 실제 점유인지 가릴 수 없다. 임의로 자르지 않는다. 화면에 점유 기준임을 밝힌다
- **패턴은 하루 한 번 다시 계산한다.** 4주 평균은 한 시간 사이에 거의 바뀌지 않는다. "지금 상태"(FR-08·09)는 집계가 아니라 `charger_state`에서 읽는다 (10분마다 갱신)
- **"부족"은 볼 수 있었던 주 수로 정한다** (기본 2주 미만, 설정값). 2주는 근거 없이 고른 출발값이다. 실제 히트맵을 보고 고친다 (12장)

**마트에 쓰는 방법 (2026.12.09 결정, 구현은 `copy-dims`부터).**
- **Spark는 스테이징 테이블에만 쓰고, 교체는 드라이버가 한 트랜잭션으로 한다.** Spark가 JDBC로 스테이징 테이블(`<테이블>__stg`)을 새로 만들어 쓴다. 그 뒤 드라이버가 접속 하나로 `TRUNCATE 대상` → `INSERT INTO 대상 (컬럼들) SELECT 컬럼들 FROM 스테이징` → 스테이징 삭제를 한 트랜잭션에 한다. 중간에 실패하면 마트는 이전 내용 그대로다. Spark의 JDBC 쓰기는 파티션마다 따로 커밋하므로, 대상 테이블에 바로 쓰면 반만 바뀐 테이블이 조회에 보인다
- `id`는 `INSERT`의 컬럼 목록에 넣지 않는다. DB가 채운다. 스테이징 테이블에는 `id`가 없다
- 한 잡이 쓰는 테이블은 같은 트랜잭션에서 함께 바꾼다 (`station`과 `charger`). 조회가 새 충전소와 옛 충전기를 같이 보지 않는다
- **마트 스키마는 설정값이다** (`EONJE_MART_SCHEMA`, 기본 `mart`). Spark의 JDBC 주소(`currentSchema`)와 드라이버 접속의 `search_path`에 이 값을 준다. SQL의 테이블 이름에는 스키마를 붙이지 않는다 (파이프라인 테이블과 같은 규칙). 테스트는 이 값을 임시 스키마로 돌린다
- **교체 트랜잭션에 `lock_timeout`을 건다** (`EONJE_MART_LOCK_TIMEOUT_SEC`). `TRUNCATE`는 진행 중인 조회가 끝나기를 기다리고, 그동안 새로 들어온 조회는 모두 그 뒤에 줄을 선다. 오래 걸리는 조회 하나가 조회 API 전체를 멈출 수 있다. 시간 안에 잠금을 얻지 못하면 잡이 실패하고 마트는 어제 내용으로 남는다
- **빈 결과로는 교체하지 않는다.** 쓸 행이 0이면 잡이 실패하고 마트를 그대로 둔다. 차원이 비었거나 지역 설정이 틀렸을 때 서빙 테이블을 비우지 않기 위해서다
- 테스트의 한계: `tests/db`의 임시 스키마에는 Alembic만 적용되어 마트 테이블이 없다. 픽스처가 대상 테이블을 직접 만든다 (`eonje/`는 `backend/`를 import할 수 없다). Django 모델과 어긋나도 테스트는 알지 못하므로, 실제 `mart`에 쓰는 개발 실행이 그 확인을 맡는다. Spark가 JDBC로 스테이징에 쓰는 부분은 어느 하네스에도 걸리지 않는다 (Spark 테스트에는 Postgres가 없고 DB 테스트에는 Spark가 없다)

교체 방식을 잰 값 (2026.12.09, 개발 PC에서 측정. Postgres 16.13, `agg_occupancy_hourly`와 같은 컬럼·제약의 테이블, 서울 충전기 76,005대 × 168칸 = 12,768,840행. 교체하는 동안 다른 접속이 충전소 하나를 50ms마다 조회했다):

| | `TRUNCATE` + `INSERT` | `DELETE` + `INSERT` |
|---|---|---|
| 전체 시간 | 61.5초 | 145.3초 |
| 조회가 기다린 최대 시간 | 61.0초 | 0초 (2,403회 조회) |
| 빈 결과를 본 조회 | 없음 | 없음 |
| 교체 뒤 테이블 크기 | 1,930MB | 3,859MB |

- `TRUNCATE`는 커밋까지 조회를 막는다. `TRUNCATE` 자체는 0.24초였고 나머지는 `INSERT`다. 제약이 있는 테이블에 넣는 속도는 초당 약 21만 행이다 (첫 적재 58.8초에서 계산)
- **`station`·`charger`는 `TRUNCATE` + `INSERT`로 한다.** 큰 쪽이 7만 6천 행이라 같은 속도면 0.4초쯤 막는다고 계산했고, 실제 교체에서 조회가 기다린 최대 시간은 0.39초였다 (아래 "행이 있는 차원으로 돌린 결과")
- 큰 집계 테이블의 방식은 따로 정했다 (아래 "큰 테이블의 교체"). 비우는 방식은 교체 함수 한 곳에만 둔다
- `DELETE` 뒤의 `VACUUM`은 `could not resize shared memory segment ... No space left on device`로 실패했다. 디스크가 아니라 컨테이너의 `/dev/shm`(Docker 기본 64MB)이 모자란 것이었다 (요청 67,128,704바이트). 그래서 이날은 `DELETE`를 되풀이했을 때의 크기를 재지 못했다. 2026.12.14에 `shm_size`를 256MB로 올려 고쳤다 (8.1 "postgres의 `/dev/shm`"). 되풀이했을 때의 크기는 집계 잡 PR에서 잰다 (12장)

**큰 테이블의 교체 (2026.12.14 결정).** `agg_occupancy_hourly`와 `agg_station_hourly`는 **새 테이블에 넣고 이름을 바꿔 교체한다** (`agg_station_speed_hourly`도 같다, 2026.12.20). `TRUNCATE`는 넣는 동안 조회를 막고, `DELETE`는 테이블을 2배로 키운다.

세 방법을 잰 값 (개발 PC에서 측정. Postgres 16.13, `agg_occupancy_hourly`와 같은 컬럼·제약의 테이블 12,768,840행, 다른 접속이 충전소 하나를 50ms마다 조회. `TRUNCATE`는 2026.12.09, 나머지는 2026.12.14):

| | `TRUNCATE` + `INSERT` | `DELETE` + `INSERT` | 새 테이블 + 이름 바꾸기 |
|---|---|---|---|
| 조회가 기다린 최대 시간 | 61.0초 | 0.01초 | 0.00초, 1.01초 (두 번) |
| 걸린 시간 | 61.5초 | 79~108초 (세 번) | 48~52초 (두 번) |
| 교체 뒤 크기 | 1,930MB | 2,910~4,044MB | 1,930MB |
| 틀린 행 수를 본 조회, 조회 오류 | 없음 | 없음 | 없음 |

- **`DELETE`를 되풀이하면 약 2.1배에서 멈춘다.** 세 번 되풀이하며 매번 `VACUUM`을 돌렸다 (하루 사이에 자동 정리가 돈 것을 흉내 냈다). 교체 직후는 3,859 → 4,044 → 4,044MB, `VACUUM` 뒤는 3,859 → 2,910 → 4,044MB다. 지운 자리를 다음 회차가 다시 쓴다. 테이블 본체는 1배와 2배를 오가고 인덱스는 796MB에서 1,776MB로 커진 뒤 그대로다. 12월 9일의 145초는 이번에 다시 나오지 않았다 (이유는 보지 않았다)
- **이름 바꾸기**: 넣는 46~50초 동안은 원래 테이블을 건드리지 않아 조회를 막지 않는다. 교체 트랜잭션은 1.0초와 1.5초였다. 교체 뒤 인덱스·제약·시퀀스의 이름과 정의가 원래와 같았고 (교체 전후를 조회해 비교), 두 번 연달아 해도 이름이 부딪히지 않았다
- 두 번째 교체에서 조회가 1.01초 기다린 원인은 확인하지 않았다. 그때 자동 `VACUUM`이 원래 테이블에서 돌고 있었고 교체가 그것을 `deadlock_timeout`(기본 1초)만큼 기다린 뒤 밀어낸 것으로 추정한다 (12장)

교체하는 순서 (`storage/postgres/mart.py`):

1. **준비** (조회를 막지 않는다): 앞선 실행이 남긴 `<테이블>__new`가 있으면 지운다. `CREATE TABLE <테이블>__new (LIKE <테이블> INCLUDING ALL)`로 만들고 스테이징에서 옮겨 넣은 뒤 `ANALYZE`한다. 교체 트랜잭션 밖이다
2. **교체** (한 트랜잭션, `lock_timeout`): `<테이블>`을 `<테이블>__old`로, `<테이블>__new`를 `<테이블>`로 이름을 바꾸고 옛 테이블을 지운다. 인덱스가 딸린 제약(기본 키, 유니크)과 `id`의 시퀀스는 이름이 새로 지어져 있으므로 원래 이름으로 되돌린다. 체크 제약은 베낄 때 이름이 그대로 따라온다. 같은 트랜잭션에서 `agg_period`를 `TRUNCATE` + `INSERT`로 바꾸고 스테이징을 지운다. **큰 테이블을 먼저 바꾸고 `agg_period`를 나중에 비운다.** 큰 테이블의 잠금은 오래 걸리는 조회 뒤에서 `lock_timeout`까지 기다릴 수 있는데, `agg_period`를 먼저 비우면 그동안 `agg_period`를 읽는 모든 조회가 함께 막힌다 (처음에 그 순서로 썼다가 리뷰에서 고쳤다)

- **구조는 지금 테이블에서 베낀다.** 파이프라인은 컬럼 타입이나 제약을 따로 알지 않는다. Django 마이그레이션이 테이블을 바꾸면 다음 교체가 그대로 따라간다. 마트 테이블의 주인은 여전히 Django다. 파이프라인이 하는 DDL은 "같은 모양의 테이블로 바꿔 끼우기"뿐이다
- **`LIKE`가 베끼지 못하는 것은 마트 테이블에 두지 않는다**: 다른 테이블이 이 테이블을 가리키는 외래 키, 이 테이블을 읽는 뷰, 역할별 권한, 이 테이블에서 나가는 외래 키, 트리거, 테이블 저장 옵션(자동 정리 설정 등), 행 수준 보안과 그 정책. 지금은 하나도 없다 (외래 키 제약을 두지 않고 역할이 하나다). 넣어야 하면 교체 코드가 그것을 다시 만들어야 한다. 권한을 뺀 나머지는 있으면 잡이 멈춘다 (나가는 외래 키·트리거·저장 옵션·행 수준 보안은 준비 단계의 검사가, 들어오는 외래 키와 뷰는 옛 테이블을 지울 때 Postgres가 막는다). 큰 테이블에 자동 정리 설정을 붙이고 싶어지면 교체 코드가 그 옵션을 새 테이블에 옮기게 고친 뒤에 한다
- 교체하는 동안 옛 테이블과 새 테이블이 함께 있다. 디스크를 잠깐 2배 쓴다. 스테이징은 새 테이블에 옮겨 넣은 직후(준비 끝)에 지운다. 교체까지 두면 셋이 함께 있어 2.6배쯤이 된다 (1.9GB + 1.1GB + 1.9GB)
- `id`는 교체할 때마다 1부터 다시 시작한다 (새 시퀀스). 밖으로 내보내지 않는다는 규칙 그대로다
- 준비와 교체 사이에 죽으면 `__new` 테이블이 남고 마트는 이전 내용 그대로다. 다음 실행이 지우고 다시 만든다
- 오래 걸리는 조회가 있으면 이름 바꾸기도 그 뒤에서 기다리고 새 조회가 줄을 선다. `TRUNCATE`와 같은 성질이라 같은 `lock_timeout`으로 막는다
- **교체의 시간은 구간으로 나눠 로그에 남긴다** (2026.12.21). 잡의 `mart tables replaced in N s`는 네 가지의 합이라 조회가 얼마나 멈췄는지를 말해 주지 않는다. `replace_tables`가 `mart replace: counted in A s, waited B s for locks (longest L s), worked C s under them`을 남긴다
  - A는 새 테이블의 행 수를 세는 시간이다. 잠그기 전이라 조회에 영향이 없다
  - B는 잠금을 기다린 시간의 합이다: 바꿔 끼울 테이블마다의 `LOCK TABLE`과 작은 테이블의 `TRUNCATE` 문장이 걸린 시간. 진행 중인 조회가 끝나기를 기다린 시간이고, 그동안 새 조회는 뒤에 줄을 선다. `TRUNCATE`는 작은 테이블을 비우는 일도 하지만 그 문장의 시간은 거의 전부 기다린 시간이다
  - L은 그 가운데 가장 길었던 한 번이다. **`lock_timeout`(10초)과 견줄 값은 합이 아니라 이것이다**: 제한은 문장마다 따로 걸린다. 4초씩 세 번 기다리면 B는 12초지만 실패와 멀고, L이 10초에 가까우면 그날 집계가 실패할 뻔한 것이다 (처음에는 B를 견주라고 적었다. 리뷰에서 고쳤다)
  - C는 잠근 채 구조를 비교하고, 이름을 바꾸고, 옛 테이블을 지우고, 작은 테이블에 넣은 시간이다
  - 커밋은 부르는 쪽이 하므로 `N - (A + B + C)`다. 잠금은 커밋에서 풀리고, 지운 옛 테이블의 파일이 실제로 없어지는 것도 커밋 때다
  - **조회가 영향을 받은 시간은 `N - A`다.** 조회 서버의 쿼리 제한(5초, 9장)과 견줄 값이 이것이다. 여기서는 합으로 본다: 다음 테이블의 잠금을 기다리는 동안에도 먼저 잠근 테이블의 조회는 줄을 서 있다
  - **세기 뒤에 실패하면 `WARNING`으로 남긴다**: `mart replace failed T s after the count: counted in A s, waited B s for the locks it got (longest L s)`. 둘째나 셋째 테이블의 잠금을 얻지 못한 날에 첫 테이블을 얼마나 잠그고 있었는지가 T다 (얻지 못한 잠금을 기다린 시간은 B에 없고 T에 들어 있다). 구조가 달라 실패한 경우(`MartShapeError`)도 잠근 뒤라 이 줄이 남는다. 스테이징이 비어 실패한 경우는 잠그기 전이라 남지 않는다
- `station`·`charger`(`copy-dims`)는 `TRUNCATE` + `INSERT` 그대로다. 0.39초로 쟀고 바꿀 이유가 없다

`copy-dims`의 첫 실행에서 확인한 것 (2026.12.10, 차원이 비어 있는 개발 PC에서 `make copy-dims`. 수집과 적재를 한 번도 하지 않은 DB다):
- **빈 차원에서는 멈추고 마트를 건드리지 않는다.** 잡이 `EmptyStagingError: station__stg is empty: station is left unchanged`로 끝났고 종료 코드는 1이다. `mart.station`은 0행 그대로였다 (실행 뒤 조회)
- **Spark는 `currentSchema=mart` 접속으로 스테이징 테이블을 `mart`에 만든다.** `mart.station__stg`와 `mart.charger__stg`가 생겼고 `public`에는 생기지 않았다 (조회해서 확인)
- Spark가 정한 스테이징의 컬럼 타입은 문자가 `text`, `output_kw`가 `integer`다. 대상 테이블과 같다 (`information_schema`에서 읽음)
- 실패한 실행은 빈 스테이징 테이블 둘을 남긴다. 교체 단계에 가지 못해 지우는 문장이 돌지 않기 때문이다. 다음 실행이 덮어쓰므로 그대로 둔다
- 행이 있는 실행은 이 실행으로는 보지 못했다. 아래에서 따로 돌렸다

`copy-dims`를 행이 있는 차원으로 돌린 결과 (2026.12.10, 2026.11.12의 마스터까지 적재된 개발 PC에서 `make copy-dims` 세 번. `EONJE_SERVE_ZCODES=["11"]`):
- **넣은 행은 충전소 13,077곳, 충전기 76,390대다** (잡 로그 `mart dims replaced`). 두 번째 실행도 같은 수였다. 4장의 서울 76,005대는 다른 날 API로 센 값이다
- 충전소는 모두 `zcode = 11`이고 `stat_id`가 겹치지 않는다. 충전소가 없는 충전기도, 충전기가 없는 충전소도 0건이다 (실행 뒤 조회)
- **급속/완속**: `fast` 5,782대(40~400kW), `slow` 70,600대(3~30kW), NULL 8대(출력을 모른다). 삭제 표시(`del_yn = 'Y'`)인 755대도 들어 있다 (조회)
- `id`는 두 번째 실행 뒤 76,391~152,780이다. 교체할 때마다 새 번호를 받는다. 스테이징 테이블은 남지 않았고 `public`에 생긴 테이블도 없다 (조회)
- 걸린 시간은 Spark가 뜬 뒤 교체 로그까지 약 10초다 (잡 로그의 시각에서 읽음. 두 실행 모두). 테이블 크기는 `station` 5.2MB, `charger` 10MB다 (조회)
- **교체가 조회를 막은 시간은 최대 0.39초다** (측정). 세 번째 실행 동안 다른 접속이 충전소 하나의 `station`·`charger` 행을 50ms마다 읽었다. 786회 중 가장 오래 걸린 조회가 0.394초였고, 행 수가 다르게 보인 조회(빈 결과 포함)는 없었다. 계산값 0.4초와 같다

`copy-dims`를 운영에서 처음 돌린 결과 (2026.12.14 KST 19:18, 노드 A에서 손으로 `docker compose run --rm -T copy-dims`. 배포된 이미지는 #44의 것이다. 운영의 `mart.station`·`mart.charger`는 그날 아침 배포로 생긴 빈 테이블이었다):
- **넣은 행은 충전소 13,157곳, 충전기 76,948대다** (잡 로그 `mart dims replaced`). 개발 PC보다 충전소 80곳, 충전기 558대가 많다. 운영의 차원이 한 달 뒤의 것이다
- 충전소는 모두 `zcode` 한 종류이고 `stat_id`가 겹치지 않는다. 충전소가 없는 충전기도, 충전기가 없는 충전소도 0건이다. 스테이징 테이블은 남지 않았다 (실행 뒤 조회)
- **급속/완속**: `fast` 5,914대(40~400kW), `slow` 71,026대(3~30kW), NULL 8대. 40kW 기준이 운영 데이터에서도 겹치는 곳 없이 나뉜다 (조회)
- 삭제 표시(`del_yn = 'Y'`)는 705대다. 개발 PC의 755대보다 적다. 충전기는 늘었는데 삭제 표시는 줄어든 이유는 확인하지 않았다. 충전소 합계가 이 충전기들을 빼므로 (아래 "집계 규칙의 세부") 수가 날마다 움직이는지 집계 잡을 돌릴 때 본다
- 걸린 시간은 Spark가 뜬 뒤 교체 로그까지 18초, 컨테이너를 만드는 것부터는 24초다 (잡 로그의 시각과 실행한 스크립트의 시계에서 읽음). 테이블 크기는 `station` 5.1MB, `charger` 11MB다 (조회). `id`는 1~76,948이다
- **운영 `.env`에 `EONJE_SERVE_ZCODES`가 없었다.** `.env.example`에는 있었지만 운영의 파일은 서버에서 사람이 고치므로 따라가지 못했다. 실행 전의 확인에서 드러나 `["11"]`을 넣고 돌렸다. 없이 돌렸다면 잡이 실패하고 마트는 그대로였을 것이다 (빈 목록은 거부한다, 아래 규칙). 이 값을 읽는 잡은 `copy-dims`뿐이다
- 변환 DAG와 겹치지 않는 때에 돌렸다 (돌고 있는 태스크 컨테이너가 없는 것을 보고 시작했다). Spark 앱 둘이 겹쳤을 때 어떻게 되는지는 보지 못했다
- 이때는 스케줄이 없었다. 2026.12.15에 `ev_aggregate_daily`를 켠 뒤로는 매일 KST 04:00에 다시 복사된다 (7장)
- **두 번째 실행 (2026.12.15 KST 20:19, 같은 방법. 이미지는 #51의 것)**: 충전소 13,137곳, 충전기 76,930대 (잡 로그). 하루 사이에 충전소 20곳, 충전기 18대가 줄었다. `fast` 5,924대, `slow` 70,998대, NULL 8대, 삭제 표시 659대, 고아 행 0건 (조회). 컨테이너를 만드는 것부터 25초였다 (스크립트의 시계). 집계와 차원을 맞춰 보려고 돌렸다 (아래 "`agg-occupancy`를 운영에서 처음 돌린 결과")

**`copy-dims` 규칙 (2026.12.09 결정).** 차원의 현재 버전을 `mart.station`·`mart.charger`로 복사한다. 집계는 하지 않는다.
- 대상: `is_current`인 충전소 중 `zcode`가 `EONJE_SERVE_ZCODES`에 있는 것과, 그 충전소의 `is_current`인 충전기. 목록이 비어 있으면 잡이 실패한다 (빈 목록을 전국으로 읽으면 설정이 빠졌을 때 52만 행을 조용히 복사한다)
- 충전기는 복사되는 충전소의 것만 넣는다. 마트에는 외래 키 제약이 없어 잡이 이 일관성을 맡는다. 그래서 고른 충전소를 한 번만 계산해 고정하고(`freeze`), 스테이징에 쓸 때와 충전기를 고를 때 같은 결과를 쓴다. 고정하지 않으면 두 번의 Spark 작업이 차원을 따로 읽어, 그 사이에 `load-dims`가 커밋하면 마트에 없는 충전소의 충전기가 들어갈 수 있다 (리뷰에서 지적, 2026.12.10. 그 상황을 재현해 보지는 않았다)
- 삭제 표시(`del_yn = 'Y'`)는 거르지 않고 그대로 복사한다
- **급속/완속(`speed`)은 출력으로 나눈다.** `output_kw`가 40 이상이면 `fast`, 40 미만이면 `slow`, NULL이면 NULL. 기준값은 설정이다 (`EONJE_FAST_CHARGER_MIN_KW`, 기본 40). 근거는 환경친화적 자동차의 개발 및 보급 촉진에 관한 법률 시행령 제18조의7이다. 7장 "검증"에서 쓴 구분(11kW 이하 / 12~49kW / 50kW 이상)과 경계가 다르다. 출력을 모르는 충전기는 전국 57대였다 (7장 "검증")
- `chger_type` 코드표(커넥터 이름)는 쓰지 않는다. 조회 API에서 커넥터 이름을 보여 줄 때 다룬다. `eonje/codes/`는 아직 비어 있다
- 실행은 하루 한 번이다 (차원이 하루 한 번 바뀐다). 스케줄은 `ev_aggregate_daily`가 붙인다 (KST 04:00, 7장). 통째로 교체하므로 몇 번 돌려도 결과가 같다

**충전소 이름의 정리 (2027.01.01 결정, 브랜치 `fix/station-name-cleanup`).** `mart.station.stat_nm`은 차원의 이름을 그대로 복사하지 않고 아래 규칙으로 다듬은 것이다. 복사하면서 값을 바꾸는 컬럼은 `speed`와 이것 둘이다.

운영의 이름 13,163개를 목록 API로 모두 받아 셌다 (2027.01.01, 조회). 기호로 시작하는 이름이 163곳이고 모양은 다섯이다. 운영기관은 그 충전소들의 상세 API에서 읽었다.

| 모양 | 수 | 운영기관 | 예 | 처리 |
|---|---|---|---|---|
| 앞의 밑줄 | 97 | 모두 휴맥스이브이 | `_더피나클강남`, `_94빌딩` | 뗀다 |
| 앞의 연도 `(NN년)` | 28 | 모두 SG생활안전 | `(23년) 금천구청`, `(22년) 은평공영차고지(버스전용)` | 뗀다 |
| 앞의 `(출입제한)` | 9 | 모두 이브이시스 | `(출입제한)대한항공 P1주차장` | 뗀다 |
| 앞의 `(임시중단 …)` | 1 | 이브이시스 | `(임시중단 8/9까지) 강남차병원` | 둔다 (아래) |
| 법인 표시 `(주)`, `㈜`, `(사)`, `(학)` | 28 | 여럿 | `(주)우리은행 홍제동지점`, `㈜문화방송방송센터` | 둔다 |

이름의 가운데에 밑줄이 든 곳은 310곳이다 (`강남구_대치4동주민센터`, `구로 온수힐스테이트_104동 B1F`). 그 가운데 4곳은 위 표의 앞 표시도 함께 있다 (`_광화문 D타워_급속충전소`, `(23년) 홍제교통_백련사(버스전용)` 등). 같은 이름의 충전소는 513가지 이름에 1,109곳이다 (고치지 않는다. 목록은 주소를 함께 보여 준다). 이 수는 모두 목록 API가 주는 충전소의 것이다: 목록은 살아 있는 충전기가 없는 충전소를 빼므로 (9장) 마트에는 세지 않은 이름이 더 있다.

- **규칙.** 순서대로 적용한다. ① 앞의 밑줄을 뗀다 ② 앞의 `(NN년)`이나 `(출입제한)`을 하나 뗀다 ③ 남은 밑줄을 공백으로 바꾼다 ④ 이어진 공백을 하나로 줄이고 앞뒤 공백을 뗀다 ⑤ 남는 것이 없으면 받은 이름을 그대로 둔다
- **앞의 표시는 하나만 뗀다.** `(23년)(출입제한)이름`은 `(출입제한)이름`이 된다. 표시가 둘 겹친 이름은 운영의 목록에 없다. 생기면 그때 본다
- **정한 모양만 뗀다.** "앞의 괄호는 모두 뗀다"가 아니다. 법인 표시는 이름의 일부이고, 떼면 `우리은행 홍제동지점`처럼 다른 곳의 이름이 된다. 뒤쪽 괄호(`(버스전용)`, `(B1층)`)도 건드리지 않는다. 새 모양이 들어오면 그대로 보이고, 그때 목록에 더한다
- **이름 뒤에 붙은 같은 표시도 남는다.** 운영의 목록에 네 곳이다: `방화로 노상공영주차장(임시중단)`, `인헌운수(26년)`, `리센츠 (201동-236동)(23년 서울시 보조금)`, `리센츠 (237동-265동)(23년 서울시 보조금)`. 뒤쪽 괄호에는 진짜 이름의 일부가 많아 (1,164곳이 `)`로 끝난다) 모양으로 가르지 않았다
- **`(출입제한)`을 떼도 정보가 남는다.** 그 9곳은 모두 이용 제한으로 표시된다 (2027.01.01, 상세 API: 직원과 관계자 7곳, 거주자 1곳, 시설 사정 1곳). 지금의 9곳에서 확인한 것이다: 새로 들어온 곳이 제한 표시 없이 이 글만 달고 오면 정보가 사라진다 (12장)
- **`(임시중단 …)`은 떼지 않는다** (리뷰에서 지적, 2027.01.01. 처음에는 떼기로 했다). 지금의 한 곳(`(임시중단 8/9까지) 강남차병원`)은 제한 표시가 없고 충전기 4대가 모두 정상이라 지난 표시로 보인다. 그러나 아직 유효한 중단 표시가 들어왔을 때 그것을 떼면, 충전기가 정상으로 보고되는 한 중단을 알릴 자리가 없다. 한 곳의 이름이 깔끔해지는 것보다 쓸 수 없는 곳이 쓸 수 있어 보이는 쪽이 나쁘다
- **마트로 복사할 때 고친다.** 목록의 정렬과 검색은 DB에서 이 컬럼으로 돈다 (9장). API나 화면에서 고치면 보이는 이름만 바뀌고 순서와 검색은 그대로다. 차원 적재(`transform/dims.py`)에서 고치면 받은 이름이 DW에 남지 않고, 규칙을 고칠 때마다 이름이 바뀐 충전소의 이력 행이 새로 쌓인다 (원본이 바뀐 것이 아닌데도). 마트는 매일 통째로 바꾸므로 규칙을 고치면 다음 실행에 반영되고 되돌리는 것도 같다. `core.dim_station.stat_nm`은 받은 그대로다
- 컬럼 이름, 모델, 마이그레이션, API의 응답은 바뀌지 않는다. 함수는 `transform/text.py`에 두고 `transform/mart_dims.py`가 부른다
- 가운데 밑줄을 공백으로 바꾸는 것은 보이는 이름을 위한 것이다. 검색은 낱말을 따로 맞추므로 (9장) "강남구 대치4동"은 전에도 `강남구_대치4동주민센터`에 걸렸다. 달라지는 것은 밑줄을 적어 찾는 검색(`강남구_대치`)이 걸리지 않게 되는 것뿐이다
- 운영의 이름은 머지한 뒤 첫 `copy_dims` 실행(04:00)부터 바뀐다. 그 뒤 다시 세어 적는다

**충전소 이름의 정리로 만든 것 (2027.01.01).** `transform/text.py`의 `clean_station_name`(컬럼을 받아 컬럼을 돌려주는 함수)과 그것을 부르는 `transform/mart_dims.py`의 `mart_stations`다. 떼는 괄호 표시는 `_NAME_MARKS` 한 줄에 모았다: 새 모양은 거기에 더한다.

- **앞의 밑줄을 떼는 식은 문자 묶음 하나다** (`^[_\s\p{Z}]+`. 리뷰에서 지적, 2027.01.01). 처음의 식은 묶음을 되풀이하는 모양(`^(?:_|공백+)+`)이었는데, 자바의 정규식이 그것을 재귀로 풀어 앞의 밑줄이 3,000자인 값에서 JVM의 스택이 넘쳤다 (리뷰가 `eonje-spark` 이미지에서 재현했다. 2,000자는 통과했다). 그런 이름이 올 일은 드물지만 밖에서 오는 값이고, 한 행이 잡 전체를 죽인다
- **규칙을 운영의 이름에 미리 적용해 봤다** (계산. 운영에서 받은 13,163개에 같은 규칙을 파이썬 정규식으로 옮겨 돌렸다. Spark가 아니다): 바뀌는 이름이 443개 (앞의 표시 134곳 + 가운데 밑줄 310곳 − 둘 다인 4곳 + 공백만 바뀌는 3곳), 기호로 시작하는 이름이 163곳에서 29곳으로 (법인 표시 28곳과 `(임시중단 …)` 한 곳), 밑줄이 남는 이름과 빈 이름은 0개
- **같은 이름의 충전소가 는다**: 513가지 이름의 1,109곳에서 520가지 이름의 1,124곳으로 (같은 계산). 연도만 다르던 이름이 같아진다 (`(23년) 드림운수`와 `(25년) 드림운수`). 목록은 주소를 함께 보여 주므로 그대로 둔다
- **개발 PC에서 돌렸다** (2027.01.01, `make build` 뒤 `make copy-dims`. 잡 로그: 충전소 13,077곳, 충전기 76,390대). **리뷰로 규칙을 고치기 전의 코드다**: `(임시중단 …)`도 떼던 때이고 앞의 밑줄을 떼는 식도 처음의 것이다. 고친 뒤에는 Spark 테스트만 돌렸고 이 실행은 다시 하지 않았다. 고친 규칙이면 아래의 28곳이 한 곳 늘어야 한다 (개발 PC에 그 이름이 있다면. 추정). 그 뒤 개발 PC의 목록 API로 이름 12,971개를 모두 받아 셌다 (조회): 밑줄이 든 이름 0개, 공백이 이어진 이름 0개, 기호로 시작하는 이름 28곳 (`(주)` 등 21곳, `㈜` 7곳). 받은 이름에 규칙을 다시 적용해도 바뀌는 것이 0개다. 이름순의 맨 앞은 `(사) 경찰공제회 마포`, `(사)한국전기자동차협회`, `(주)농협유통창동농산물종합`이고, "강남"으로 찾은 1,105곳의 첫 줄은 `㈜에스엘플랫폼 강남지웰홈스(SP)`, 그 다음이 `강남 가락빌딩`이다 (전에는 밑줄로 시작하는 다섯 곳이었다). "더피나클"은 `더피나클강남` 한 곳, "드림운수"는 같은 이름 세 곳이다
- 개발 PC의 차원은 운영보다 오래된 마스터까지만 적재돼 있어 수가 운영과 다르다. 운영의 값은 머지 뒤 첫 실행에서 센다 (12장)
- 테스트: `tests/spark/transform/test_text.py`(이름 하나하나의 입력과 결과), `tests/spark/transform/test_mart_dims.py`(이름만 바뀌고 다른 컬럼은 그대로)

**충전소 이름의 정리를 운영에서 본 것 (2027.01.01, #78).** 머지 뒤의 배포(13:34~13:38 KST)는 이름을 바꾸지 않는다. 04:00을 기다리지 않고 노드 A에서 손으로 `docker compose run --rm -T copy-dims`를 돌렸다 (13:46 KST. 배포된 이미지는 #78의 것이다).

- 잡 로그: 충전소 13,258곳, 충전기 77,472대. 교체는 잠금 대기 0.0초, 잠근 채 0.6초다
- 그 뒤 운영의 목록 API로 13,163곳을 모두 받아, 정리 전에 받아 둔 것과 충전소 ID로 견줬다 (조회). 두 번 사이에 사라지거나 새로 생긴 충전소는 없다

  | | 예상 (위의 계산) | 운영 |
  |---|---|---|
  | 바뀐 이름 | 443 | 443 |
  | 기호로 시작하는 이름 | 29 | 29 (`(주)` 18, `(사)` 2, `(학)` 1, `㈜` 7, `(임시중단 …)` 1) |
  | 밑줄이 든 이름 | 0 | 0 |
  | 공백이 이어진 이름 | 0 | 0 |
  | 같은 이름 | 520가지, 1,124곳 | 520가지, 1,124곳 |

- 예상과 다른 것이 없다. 파이썬으로 옮긴 규칙과 Spark의 규칙이 운영의 이름에서 같은 결과를 냈다
- 이름순의 맨 앞은 `(사) 경찰공제회 마포`, `(사)한국전기자동차협회`, `(임시중단 8/9까지) 강남차병원`, `(주)농협유통창동농산물종합`이다. "강남"으로 찾은 1,128곳의 첫 줄은 `(임시중단 8/9까지) 강남차병원`, 다음이 `㈜에스엘플랫폼 강남지웰홈스(SP)`, `강남 가락빌딩`이다. "더피나클"은 `더피나클강남` 한 곳이다
- **떼지 않기로 한 한 곳이 검색의 첫 줄이 됐다.** 전에는 밑줄로 시작하는 다섯 곳 뒤에 있었다. 떼지 않는 까닭은 그대로라 규칙은 두었다. 기호로 시작하는 29곳(괄호 22곳, `㈜` 7곳)을 제자리로 보내려면 이름은 두고 정렬할 때만 앞의 표시를 건너뛰는 길이 있다 (12장)
- 화면으로는 보지 않았다. API가 준 이름만 읽었다

**집계 규칙 (2026.12.09 결정, 구현은 집계 잡 PR).**
- **볼 수 있었던 시간은 완료된 변경분 run이 있는 10분 구간이다.** 출처는 원본의 manifest다. `observable_seconds` = 본 구간 수 × 600초. 예산 상한으로 잘린 run은 일부 충전기를 놓쳤으므로 세지 않는다. 마스터만 있고 변경분이 빠진 시간도 세지 않는다 (마스터는 한 시점의 값이라 길이가 없다)
- 점유된 시간(분자)도 볼 수 있었던 구간 안의 것만 센다. 점유율이 1을 넘지 않는다
- 충전기가 차원에 처음 나타나기 전의 시간은 그 충전기의 볼 수 있었던 시간에서 뺀다
- `observable_weeks`는 그 칸을 절반(1,800초, 설정값) 이상 본 주만 센다
- 감수하는 것: run이 빠진 동안 바뀐 충전기는 다음 변화나 다음 마스터까지(최대 하루) 틀린 상태로 계산된다. 빠진 구간 수를 잡 로그에 남겨 실제 크기를 보고 더 엄격하게 할지 정한다 (12장)
- **집계 기간은 한 행짜리 테이블 `agg_period`에 적는다** (FR-10): 기간의 시작과 끝, 주 수, 계산 시각, 그리고 계산에 쓴 "부족" 기준값. API가 같은 값을 읽는다. 집계 테이블과 같은 트랜잭션에서 바꾼다
- 충전소의 급속/완속별 히트맵(FR-13)은 **파이프라인이 속도별 충전소 집계를 만든다** (2026.12.20 결정, 아래 "속도별 충전소 집계"). 처음(2026.12.09)에는 집계 테이블을 늘리지 않고 API가 `agg_occupancy_hourly`와 `charger.speed`를 조인해 시간을 합산하기로 했다. 바꾼 이유: 집계는 파이프라인의 일이고, 합친 묶음의 `observable_weeks`와 평균 세션 길이를 API가 따로 정의하게 된다

**속도별 충전소 집계 (2026.12.20 결정, `agg_station_speed_hourly`).** 급속과 완속이 함께 있는 충전소에서 급속을 찾는 사람에게 완속이 섞인 패턴은 틀린 답이다 (완속은 밤에, 급속은 낮에 찬다).
- **새 테이블이다.** 키는 `stat_id, speed, dow, hour`. `agg_station_hourly`에 `speed` 컬럼을 더하지 않는다: 배포는 마이그레이션이 먼저라, 그 사이에 옛 API 이미지가 속도별 행까지 충전소의 행으로 읽는다. 새 테이블은 더하기만 하므로 지금의 조회와 교체가 그대로다
- **그 속도의 충전기(삭제 표시 아님)가 하나라도 있는 충전소마다 행을 둔다.** 섞인 곳만 두지 않는다: 한 종류뿐인 곳도 같은 테이블에서 읽으면 API가 갈라지지 않고, 목록에서 `speed`로 걸렀을 때의 하루 띠도 이 테이블로 준다 (12장). 한 종류뿐이고 출력을 모르는 충전기가 없는 곳은 `agg_station_hourly`와 값이 같다
- **출력을 모르는 충전기(`speed`가 NULL)는 어느 쪽에도 넣지 않는다.** 충전소 전체(`agg_station_hourly`)에만 들어 있다. 그래서 급속과 완속의 합이 전체와 다를 수 있다
- **값의 정의는 `agg_station_hourly`와 같다.** 초와 세션 수는 더하고, `observable_weeks`는 묶음의 충전기 가운데 가장 큰 값이고, 평균 세션 길이는 끝난 세션의 초 ÷ 끝난 세션 수다. 삭제 표시인 충전기는 뺀다. "부족" 판정이 전체와 같은 방식으로 된다
- **급속과 완속을 가르는 기준은 `mart.charger.speed`와 같다** (`EONJE_FAST_CHARGER_MIN_KW`, 위). 한 함수로 가른다. 두 곳이 다르게 가르면 대수와 패턴이 어긋난다. 다만 두 잡(`copy_dims`, `agg_occupancy`)은 따로 돌므로 그날 출력이 바뀐 충전기는 하루 동안 어긋날 수 있다
- **이름을 바꿔 교체한다** (`swap=True`). 다른 집계 테이블과 같은 트랜잭션이다: 조회가 새 전체와 옛 속도별을 같이 보지 않는다
  - 교체는 테이블을 적힌 순서(충전기, 충전소, 속도별)대로 하나씩 잠근다. 그래서 `agg_station_hourly`를 잠근 채로 `agg_station_speed_hourly`의 잠금을 기다린다. 지금은 새 테이블을 읽는 조회가 없어 기다림이 0이다. API가 이 테이블을 읽기 시작하면 거기서 진행 중인 조회만큼(조회 제한 5초 안쪽) `agg_station_hourly`의 조회가 더 막힌다. 덜 읽히는 테이블을 먼저 바꾸도록 순서를 바꿀지는 API PR에서 정한다 (리뷰에서 지적, 2026.12.20). 정했다 (2026.12.21, 9장 "패턴에 더한 것"): 충전기, 속도별, 충전소 순서로 바꾼다. 바꿨다 (2026.12.22, `load/occupancy.py`의 `TABLES`). 바꾸기 전과 뒤의 잠금 대기는 운영의 `mart replace:` 줄에서 읽는다 (12장)
- 조회 API가 이 테이블을 읽는 것은 다음 PR이다. 배포하면 빈 테이블이 먼저 생기고 다음 집계가 채운다. 행 수, 크기, 잡의 시간과 메모리는 운영에서 잰다 (12장)
- **개발 PC에서 돌린 결과 (2026.12.20, 기간 2026-10-12 ~ 11-08. 행 수와 시간은 잡 로그에서 읽었다)**: `agg_station_speed_hourly` 2,303,280행 = (충전소, 속도) 13,710쌍 × 168. 다른 테이블은 전과 같다 (`agg_occupancy_hourly` 12,833,520행, `agg_station_hourly` 2,179,128행 = 12,971곳 × 168). 새 테이블 준비 157.2초, 교체 1.8초, 잡 전체 약 278초
  - 계산한 것: 속도별 테이블은 충전소 테이블의 1.057배다. 쌍이 충전소 수보다 739 많으므로 급속과 완속이 함께 있는 충전소는 적어도 739곳(약 6%)이다 (출력을 모르는 충전기뿐인 충전소가 있으면 그만큼 더 많다. 세지 않았다)
  - 이 실행이 보인 것은 넷째 테이블이 스테이징, 준비, 이름 바꾸기 교체를 통과하고 마이그레이션의 모양과 파이프라인의 컬럼이 맞는다는 것까지다. 값은 보지 못했다: 개발 DB는 기간 안에 본 시간이 3,277초뿐이라 거의 모든 칸이 0이다. 값의 정의는 Spark 테스트가 맡는다
  - 시간은 개발 PC의 것이라 운영과 견줄 수 없고, 같은 PC에서 이 테이블 없이 돌린 값도 없다. 테이블의 크기는 재지 않았다

집계 규칙의 세부 (2026.12.14 결정, 잡 `agg_occupancy`). 위 규칙을 코드로 옮기려면 정해야 했던 것들이다.
- **기간은 어제(KST)로 끝나는 `EONJE_AGG_WEEKS`(기본 4)×7일이다.** 오늘은 넣지 않는다 (하루가 다 지나지 않았다). 요일마다 정확히 N번 들어간다. 기준 날짜는 잡의 `run_after`에서 얻는다
- **"주"는 기간의 첫날부터 7일씩 끊은 묶음이다.** 달력의 주(월~일)와 무관하다. 한 묶음에는 요일×시간 칸이 한 번씩 들어 있어서 "그 칸을 본 주"를 세는 단위가 된다
- **run 하나가 본 시간은 `[collected_at − API 창, collected_at)`이다** (`load/observed.py`). API 창은 `EONJE_STATUS_PERIOD_MIN`(10분)이다. 겹치거나 맞닿은 시간은 하나로 합쳐 "본 시간의 토막"으로 다룬다. 빠진 run이 없는 날은 하루가 토막 하나다. `observable_seconds`는 토막과 칸이 겹친 초다 (위의 "구간 수 × 600초"와 같은 값이다)
  - 처음에는 "`collected_at`이 들어 있는 10분 구간을 본 것으로 친다, 최대 10분 어긋난다"고 정했는데 틀렸다 (같은 날 수집 코드를 읽고 고쳤다). `collected_at`은 수집한 시각이 아니라 예정 시각(`run_after`)이라 항상 10분 경계에 놓이고, 그 run이 알려 주는 것은 직전 10분이다. 그 규칙대로면 항상 한 칸씩 뒤로 밀린다
  - 실제 호출은 예정 시각보다 조금 늦어서 본 시간도 그만큼 뒤에 있다. 수집의 지연 허용치 안이라 감수한다
  - manifest에는 그 run이 쓴 창의 길이가 없어서 지금의 설정값을 쓴다. 설정을 바꾸면 옛 run에도 새 값이 적용된다. 10분에서 바뀐 적이 없다
  - 기간의 끝 시각(다음 날 KST 0시)에 예정된 run이 기간의 마지막 10분을 본다. 그래서 잡은 끝 날짜 다음 날의 원본 폴더까지 읽는다
- **잘린 run은 manifest로 가린다**: 쓴 페이지 수(`pages`)가 필요한 페이지 수(`expected_pages`)보다 적으면 잘린 것이다. 그 run의 시간은 보지 못한 것으로 친다 (`RunManifest.truncated`). manifest가 없는(끝나지 않은) run도 같다
  - 본 시간은 변경분(`charger_status`) run에서만 나온다. `observed_intervals`는 마스터의 manifest가 섞여 있으면 `ValueError`로 멈춘다. 걸러 내고 넘어가지 않는 것은, 섞였다면 부르는 쪽이 잘못 읽은 것이기 때문이다 (리뷰에서 지적, 2026.12.14)
- **세션은 기간의 경계에서 자른다.** 기간 전에 시작한 세션은 기간의 시작부터, 아직 끝나지 않은 세션은 기간의 끝까지만 센다. 자르는 것은 점유된 시간을 셀 때뿐이다
- **세션 수와 평균 길이는 세션이 시작한 칸에 넣는다.** 기간 안의 본 구간에서 시작한 세션만 센다. 평균 길이는 끝난 세션의 전체 길이로 낸다 (칸이나 기간의 경계에서 자르지 않은 값). 아직 끝나지 않은 세션은 수에는 들어가고 평균에는 들어가지 않는다. 그래서 `occupied_seconds` ÷ `session_count`는 평균 길이가 아니다
  - **세션 수를 셀 때는 본 시간의 끝 시각도 넣는다** (`obs_start <= 시작 <= obs_end`). 점유된 시간은 끝 시각을 넣지 않는다. 전이의 시각은 `stat_upd_dt`를 쓸 수 없으면 수집 시각(`collected_at`)인데 (7장 "전이 계산"), 그 run이 본 시간이 바로 그 시각에서 끝난다. 끝을 빼면 다음 run이 빠졌을 때 그 run이 알려 준 세션을 세지 못한다. 처음에는 끝을 뺐고 리뷰에서 드러나 고쳤다 (2026.12.14). 맞닿은 토막은 하나로 합쳐져 있어 두 번 세지 않는다. 기간이 끝나는 시각에 시작한 세션은 그대로 세지 않는다
  - 수집 시각으로 대체된 전이가 얼마나 되는지, 그 바로 뒤의 run이 빠지는 일이 얼마나 잦은지는 재지 않았다
- **충전소 합계에서는 삭제 표시(`del_yn = 'Y'`)인 충전기를 뺀다.** 충전기 표(`agg_occupancy_hourly`)에는 넣는다. `copy-dims`는 삭제 표시를 거르지 않지만(위), 합계는 사정이 다르다: 없어진 충전기의 "비어 있던 시간"이 충전소의 점유율을 낮춘다. 서울에 755대다 (2026.12.10)
- 충전기가 차원에 처음 나타난 때는 그 충전기의 `valid_from` 중 가장 이른 값이다. **그 시각이 속한 한 시간 칸은 세지 않고 다음 정각부터 본다** (정각에 나타났으면 그 칸부터). 00:30에 나타난 충전기는 01:00부터다. 볼 수 있었던 시간도, 세션을 자르는 곳도, 세션 수를 세기 시작하는 곳도 이 정각이다
  - 칸 안을 나눠 세지 않는 이유: `valid_from`은 충전기가 실제로 생긴 시각이 아니라 그 충전기가 처음 들어 있던 마스터 run의 시각이다 (하루 한 번). 분 단위까지 맞춰도 실제에 더 가까워지지 않는다. 잃는 것은 충전기마다 한 번, 한 시간 미만이다
  - 기간 전부터 있던 충전기는 볼 수 있었던 시간이 모두 같아서 168칸을 한 번만 계산해 붙인다. 기간 중에 나타난 충전기만 따로 센다 (`transform/occupancy.py`)
- 설정: `EONJE_AGG_WEEKS`(4), `EONJE_AGG_MIN_OBSERVABLE_WEEKS`(2, "부족" 기준. 잡은 계산에 쓰지 않고 `agg_period`에 적기만 한다. 판정은 API가 한다), `EONJE_AGG_WEEK_MIN_SECONDS`(1800)
- `agg_period`의 컬럼: `period_start`·`period_end`(KST 날짜, 끝 날짜 포함), `weeks`, `computed_at`, `min_observable_weeks`. 행은 하나뿐이다
  - DB가 막는 것: 두 번째 행(위 "마트 테이블의 모양"), 시작이 끝보다 뒤인 기간, 1보다 작은 `weeks`, 1보다 작거나 `weeks`보다 큰 `min_observable_weeks`. 마지막 것은 설정 검증과 같은 조건이다. API가 이 값으로 "부족"을 판정하므로 잡의 버그가 틀린 값을 남기지 못하게 한다 (리뷰에서 지적, 2026.12.14. 개발 DB에서 넣어 보고 확인했다)
- **둘로 나눠 만든다.** 계산(규칙 문서, `agg_period` 모델, 설정, 본 구간 고르기, 계산 함수)을 먼저 넣고, 잡과 교체(세션·차원 읽기, 큰 테이블의 교체 방식, 실제 실행)를 그다음에 한다. 뒤의 것은 실제 크기의 데이터로 재야 정할 수 있다 (12장)

집계 잡의 규칙 (2026.12.14 결정, 잡 `agg-occupancy`). 계산은 위에서 만들었고, 여기는 무엇을 읽고 언제 도는가다.
- **충전기는 `copy-dims`와 같은 기준으로 고른다**: 서빙하는 지역(`EONJE_SERVE_ZCODES`)의 현재 충전소에 딸린 현재 충전기. 지역 목록이 비어 있으면 잡이 실패한다. 처음 나타난 때는 그 충전기의 모든 버전 중 가장 이른 `valid_from`이다
- **세션은 기간에 걸친 것만 읽는다**: 기간이 끝나기 전에 시작했고, 기간이 시작한 뒤에 끝났거나 아직 끝나지 않은 것. 기간 전에 시작한 세션을 놓치지 않으면서 파일을 줄이려면 날짜 조건을 나눠 읽어야 한다 (`storage/lake/sessions.py`와 같은 이유)
- manifest는 기간의 첫날부터의 변경분 run을 읽는다 (위 "세부"). 목록 함수가 시작 날짜만 받아 기간이 끝난 뒤의 것도 읽지만, 본 시간을 고를 때 기간 밖은 잘라 내므로 결과는 같다. **워터마크보다 뒤의 run은 뺀다.** 그 run의 전이는 아직 세션에 없어, 넣으면 그 run이 덮는 시간이 "점유 없는 본 시간"이 된다. 10분 일정에서는 기간 안의 run이 모두 워터마크 앞이라 달라지는 것이 없고, 자정 직후에 손으로 수집한 run이 변환되기 전에 집계가 돌 때만 걸린다
- **기간 안에 본 시간이 하나도 없으면 실패한다** (`NothingObservedError`). 충전기 행은 있어서 "쓸 행이 0이면 실패"에 걸리지 않고, 그대로 두면 모든 칸이 0인 집계로 마트를 덮는다
- **변환이 기간의 끝까지 오지 않았으면 건너뛴다.** 전이와 세션의 변경분 워터마크 중 이른 쪽이 기간의 끝(어제의 끝)을 지나야 돈다 (7장). 아니면 건너뛰는 종료 코드로 끝내고 마트를 그대로 둔다. 실패로 하지 않는 것은 변환이 밀린 날마다 경고가 나지 않게 하기 위해서다. 마트는 하루 전 내용으로 남고 `agg_period`가 그 날짜를 말해 준다. 워터마크가 하나라도 없으면 건너뛴다. 마스터 쪽 워터마크는 보지 않는다. 세션의 워터마크는 run의 시각이 아니라 마지막 전이의 시각이라, 자정 직전의 run들에 전이가 하나도 없으면 끝에 닿지 않는다. 잡이 도는 새벽에는 자정 뒤의 run이 처리돼 있어 문제가 되지 않을 것으로 본다 (추정. 닿지 않으면 건너뛸 뿐이다)
- 쓰는 테이블은 넷이고 한 트랜잭션에서 함께 바뀐다: `agg_occupancy_hourly`, `agg_station_hourly`, `agg_station_speed_hourly`(2026.12.20에 더했다), `agg_period`. 조회가 새 집계와 옛 기간을 같이 보지 않는다
- 쓸 행이 0이면 실패하고 마트를 그대로 둔다 (`copy-dims`와 같다)
- 도는 동안 advisory lock을 잡는다. 이름은 `copy-dims`와 다르다. 스테이징 이름이 서로 달라 두 잡은 함께 돌아도 된다
- **감수하는 것: `agg_*`와 `mart.charger`는 다른 잡이 다른 때에 쓴다.** 그 사이에 차원이 바뀌면 집계에는 있는데 `charger`에는 없는 충전기(또는 그 반대)가 잠깐 생긴다. 스케줄에서 두 잡을 연달아 돌리면 틈이 줄지만 없어지지는 않는다. 조회 API가 조인으로 걸러 낸다
- 개발 실행으로 볼 수 있는 범위: 개발 PC의 원본은 손으로 드문드문 받은 run이다 (`api_call_log` 123건, 2026.10.29~11.15. 조회). 잡이 끝까지 도는지와 마트에 실제 크기의 행을 쓰는 시간·메모리는 볼 수 있다. 값이 말이 되는지는 운영에서 손으로 돌려 본다

집계 계산으로 만든 것 (2026.12.14):
- `load/observed.py` (순수 Python): `agg_window`(기간), `observed_intervals`(manifest → 본 시간의 토막), `hour_cells`(기간의 모든 한 시간과 그중 본 초. 4주면 672개)
- `transform/occupancy.py` (Spark): `occupancy`(충전기 × 칸의 중간 결과), `charger_rows`(→ `agg_occupancy_hourly`), `station_rows`(→ `agg_station_hourly`), `station_speed_rows`(→ `agg_station_speed_hourly`)
- **달력표(`hour_cells`)는 Spark가 아니라 Python으로 만든다.** 672행이라 Spark가 필요 없고 JVM 없이 테스트된다. Spark 함수는 이것을 작은 표로 받아 요일·시·주를 붙이는 데 쓴다. 요일과 시를 Spark의 세션 시간대 설정에 맡기지 않게 된다
- **평균 길이는 맨 끝에서 나눈다.** 중간 결과가 끝난 세션의 수와 길이의 합을 들고 간다. 충전소의 평균은 충전기 평균의 평균이 아니라 끝난 세션 전체의 평균이어야 해서다 (1,000초 하나와 100초 셋이면 325초)
- 초는 마이크로초까지 더한 뒤 버린다. 충전기가 모두 삭제 표시인 충전소는 충전소 표에 행이 없다
- 충전소의 `observable_weeks`는 충전기 중 가장 큰 값이다. 새로 생긴 충전기 하나가 충전소를 "부족"으로 만들지 않는다
- 세션 수는 본 시간에 시작한 세션만 세므로, 점유된 시간은 있는데 세션 수가 0인 칸이 나온다. 규칙의 결과다. **드물지 않다.** 운영 첫 실행에서 전체 칸의 34%였다 (아래 운영 결과). 처음에는 "드물게 나온다"고 적었는데 (기간 전이나 run이 빠진 동안 시작한 세션만 생각했다) 틀렸다. 세션 하나가 여러 시간 칸에 걸치면 시작한 칸에만 세어지고, 완속 세션은 몇 시간씩 이어진다. 그래서 이 값은 "이 시간에 점유한 세션 수"가 아니라 "이 시간에 시작한 세션 수"다. API와 화면은 그 뜻으로만 쓴다. API는 세션 수가 0이면 평균 길이를 보여 주지 않는다
- 반대로 본 시간이 0인데 세션 수가 있는 칸도 드물게 나온다: 본 시간의 끝 시각에 시작한 세션이고 그 뒤의 run이 빠진 경우다 (위 "세부"). 점유율은 분모가 0이라 "부족"으로 보인다
- Spark 식(`F.expr` 등)은 모듈 맨 위에 두지 않는다. Spark가 뜨기 전에는 만들 수 없어 import에서 실패한다 (처음에 그렇게 써서 실패했다)

확인한 범위 (2026.12.14, 맥의 `eonje-spark:dev` 이미지에서 실행):
- Spark 테스트 34개, 단위 테스트(`test_observed.py`) 26개가 통과한다. 표본은 충전기 넷, 세션 여덟, 빠진 한 시간이다. 기대값은 구현이 아니라 이 장의 규칙에서 따로 계산했다
- 그 과정에서 문서와 구현이 다른 곳이 하나 드러났다: 구현은 충전기가 나타난 시각을 다음 정각으로 올리는데 문서에는 그 말이 없었다. 구현을 두고 문서에 규칙과 이유를 적었다 (위 "세부")
- 이때는 실제 데이터로 돌리지 않았다. 실제 크기로 돌린 결과는 아래 "집계 잡으로 만든 것"에 있다

집계 잡으로 만든 것 (2026.12.14):
- `storage/postgres/mart.py`: `MartTable`의 `swap`, `prepare_tables`(새 테이블에 넣어 두기), `replace_tables`(이름 바꾸기와 비우고 넣기를 한 트랜잭션에), `MartShapeError`
- `storage/lake/mart.py`의 `read_sessions`(기간에 걸친 세션), `transform/occupancy.py`의 `known_chargers`(집계할 충전기와 처음 나타난 때)
- `load/occupancy.py`의 `aggregate_occupancy`(흐름), `cli/jobs/agg_occupancy.py`(잡), compose 도구 서비스 `agg-occupancy`, `make agg-occupancy`
- **제약이 딸리지 않은 인덱스도 원래 이름으로 되돌린다.** 탐침은 기본 키와 유니크 제약만 다뤘다. 정의가 같은 인덱스끼리 짝지어 이름을 돌려주므로, 조회 API가 인덱스를 더해도 교체 코드를 고치지 않는다. 정의가 같은 인덱스가 둘이면 짝을 정할 수 없어 실패한다
- **베끼지 못하는 것이 있으면 멈춘다.** 대상에 밖으로 나가는 외래 키나 트리거가 있으면 준비 단계에서 `MartShapeError`를 낸다. `LIKE`가 베끼지 않아 모르고 바꾸면 조용히 사라진다. 이 테이블을 가리키는 외래 키와 뷰는 옛 테이블을 지울 때 Postgres가 막는다
- **준비한 뒤에 대상의 구조가 바뀌었으면 교체가 실패한다** (그 사이에 마이그레이션이 돈 경우). 교체 트랜잭션은 대상을 먼저 잠그고(`ACCESS EXCLUSIVE`, `lock_timeout`이 걸린다) 새 테이블과 컬럼(이름, 타입, NOT NULL, identity, 기본값)·체크 제약·인덱스를 비교한다. 다르면 `MartShapeError`이고 마트는 그대로다. 다음 실행이 새 구조로 다시 만든다. 비교하지 않고 끼우면 마이그레이션의 변경이 조용히 사라지고, 다음 실행은 그 테이블을 베끼므로 돌아오지 않는다
- **인덱스는 컬럼 번호가 아니라 컬럼 이름으로 비교한다.** 컬럼을 지운 테이블은 그 번호가 빈자리로 남는데 `LIKE`로 베낀 테이블은 번호를 다시 매긴다. 번호로 비교하면 같은 인덱스가 다르게 보여 교체가 매번 실패한다
- 고른 충전기와 계산 결과는 한 번 계산해 고정한다 (`freeze`). 계산 결과가 충전기 행과 충전소 행에 두 번 쓰여서다
- 스테이징 셋 → 준비 → 교체 순서다. 준비와 교체에 걸린 시간을 잡 로그에 남긴다 (`mart tables prepared in`, `mart tables replaced in`)
- 개발에서 기간을 정하려고 compose 서비스가 `RUN_AFTER`를 받는다 (`make agg-occupancy RUN_AFTER=2026-11-09T00:00:00+00:00`). 없으면 지금 시각이다

교체 코드를 임시 스키마에서 확인한 것 (2026.12.14, 개발 PC의 Postgres 16.13. 버리는 스크립트로 실행. 기본 키, 유니크 제약, 일반 인덱스, 연산자 클래스가 붙은 인덱스, 부분 유니크 인덱스, 식 인덱스가 섞인 테이블 하나와 비우고 넣는 테이블 둘):
- 두 번 연달아 교체해도 행 수가 맞고 세 테이블의 인덱스·제약·시퀀스·컬럼이 처음과 같았다. `__new`·`__old`·`__stg`가 남지 않았다
- 준비만 하고 끝난 실행 뒤의 다음 실행이 남은 새 테이블을 치우고 정상으로 교체했다
- 실패하는 경우는 모두 마트가 이전 내용으로 남았다: 빈 스테이징, 준비 뒤에 추가된 인덱스, 교체 중 제약 위반(기간 테이블에 두 행), 나가는 외래 키, 테이블을 읽는 뷰, 조회가 쥔 잠금(`lock_timeout` 뒤 실패)
- **리뷰에서 드러난 두 가지를 고쳤다 (처음 코드에서는 둘 다 재현됐다).** 대상에 지운 컬럼이 있으면 교체가 매번 `MartShapeError`로 실패했다 (인덱스를 컬럼 번호로 비교했다). 준비 뒤에 대상에 컬럼이나 체크 제약을 추가하면 교체가 성공하면서 그것을 지웠다 (인덱스와 시퀀스만 비교했다. 위에 "실패한다"고 적은 것은 인덱스가 바뀐 경우만 시험하고 쓴 말이었다). 고친 뒤에는 지운 컬럼이 있어도 두 번 연달아 교체되고, 준비 뒤의 컬럼 추가와 체크 제약 추가는 `MartShapeError`로 끝나며 추가한 것이 대상에 남는다
- 고친 코드로 `make agg-occupancy`를 한 번 더 돌렸다 (2026.12.14, 같은 `RUN_AFTER`): 준비 116.3초, 교체 3.1초 (잡 로그). 행 수, 크기, 인덱스·시퀀스 이름, 제약 28개가 앞의 두 번과 같고 `__new`·`__old`·`__stg`가 남지 않았다 (조회). 교체가 앞의 2.0~2.1초보다 1초 길었다. 늘어난 것은 잠금 하나와 카탈로그 조회 둘이라 1초가 될 일이 아닌데, 한 번의 값이라 원인은 모른다 (12장의 1.01초와 같은 것일 수 있다)
- 두 번째 리뷰에서 셋을 더 고쳤다: 교체의 순서(위 "교체하는 순서"), 워터마크 뒤의 run 빼기(위 "집계 잡의 규칙"), 모양 비교에 collation을 넣고 저장 옵션·행 수준 보안이 있으면 멈추기. 임시 스키마에서 확인했다: 조회가 큰 테이블을 쥐고 있어 교체가 3초 기다리다 실패하는 동안 `agg_period`는 바로 읽혔다. 저장 옵션, 정책, 행 수준 보안이 있는 대상은 준비가 `MartShapeError`로 끝났고, 준비 뒤에 컬럼의 collation을 바꾸면 교체가 `MartShapeError`로 끝났다. 이 수정 뒤에 `make agg-occupancy`를 한 번 더 돌렸다 (같은 `RUN_AFTER`): 준비 109.8초, 교체 2.1초, 본 시간 3,277초 (잡 로그). 행 수, 크기, 인덱스·시퀀스 이름, 제약 28개가 앞의 세 번과 같고 남은 테이블이 없다 (조회). 교체가 다시 2.1초라, 앞의 3.1초는 그때 한 번의 값이었다
- 전체 테스트 (2026.12.14, 개발 PC): 두 번의 리뷰 수정을 넣은 코드에서 단위 1,670개, DB 180개가 통과했다. Spark 테스트는 리뷰 수정 전의 코드에서 673개가 통과했고 그 뒤로 다시 돌리지 않았다 (수정은 Postgres 교체 코드와 잡의 연결에만 있다)

`agg-occupancy`를 개발 PC에서 돌린 결과 (2026.12.14, `make agg-occupancy` 두 번. `RUN_AFTER=2026-11-09T00:00:00+00:00`이라 기간은 2026.10.12~11.08이다. `EONJE_SERVE_ZCODES=["11"]`):

| | 첫 실행 (빈 테이블을 교체) | 두 번째 (찬 테이블을 교체) | 출처 |
|---|---|---|---|
| 전체 | 211초 | 214초 | `Measure-Command` |
| Spark 시작 ~ 준비 시작 (계산, 스테이징 쓰기) | 약 99초 | 약 95초 | 로그 시각의 차이 |
| 준비 (새 테이블 둘에 넣기) | 103.5초 | 109.7초 | 잡 로그 |
| 교체 트랜잭션 | 2.0초 | 2.1초 | 잡 로그 |

- 행 수는 두 번 모두 같다 (잡 로그와 조회): `agg_occupancy_hourly` 12,833,520행 (충전기 76,390대 × 168), `agg_station_hourly` 2,179,128행 (충전소 12,971곳 × 168), `agg_period` 1행 (2026-10-12 ~ 2026-11-08, 4주, 기준값 2)
- 충전소가 `mart.station`의 13,077곳보다 106곳 적다. 삭제 표시가 아닌 충전기가 하나도 없는 충전소가 106곳이다 (조회). 규칙대로다
- 크기 (조회): `agg_occupancy_hourly` 1,905MB (테이블 1,140 + 인덱스 765), `agg_station_hourly` 337MB (194 + 143). 두 번째 뒤에도 같다. 늘지 않는다
- 교체 뒤 인덱스 이름은 테이블마다 `_pkey`와 `_key_uniq`, 시퀀스는 `<테이블>_id_seq` 그대로이고 제약은 세 테이블에 28개다. `__new`·`__old`·`__stg`가 남지 않았다. `id`는 1부터 12,833,520까지다 (조회)
- Spark의 `int`·`bigint`가 마트의 `smallint`·`integer`·`bigint` 컬럼으로 옮겨졌다
- **값은 전부 0이다.** 개발 PC의 충전기는 2026.11.09 이후의 마스터에서 처음 나타났는데 기간은 그 전에 끝난다. 볼 수 있었던 시간이 없으니 점유된 시간도 세션 수도 0이다 (합계를 조회). 돌리기 전에 그렇게 예상했다. 그래서 이 실행은 계산이 맞는지를 말해 주지 않는다. 계산은 Spark 테스트가, 실제 값은 운영 실행이 본다 (12장)
- 본 시간은 3,277초였다 (기간 2,419,200초 중. 변경분 run 8개. 잡 로그)
- **준비가 예상의 두 배쯤 걸렸다.** 탐침에서 1,277만 행을 새 테이블에 넣는 데 46.5초였으므로 충전소 테이블을 더해 55초쯤으로 봤는데 104~110초였다. 원인은 확인하지 않았다. 조회를 막지 않는 단계라 잡이 그만큼 길어질 뿐이다
- 교체 2초에는 새 테이블 둘의 행 수를 세는 시간이 들어 있다 (대상에 잠금을 걸기 전이다). 찬 테이블 (1.9GB)을 지우는 두 번째도 같았다
- 건너뛰는 경우: `RUN_AFTER=2026-11-10T00:00:00+00:00`이면 기간의 끝(11.10 0시 KST)이 워터마크(11.09 22:11 KST)보다 뒤라, Spark를 띄우지 않고 종료 코드 99로 끝났다
- 메모리 (두 번째 실행의 스테이징 쓰기 중 `docker stats` 한 번): Spark worker 1.31GiB (상한 5GiB), 잡 컨테이너(드라이버) 1.01GiB, postgres 1.98GiB. 준비 단계의 값과 최댓값은 재지 않았다
- 재지 않은 것: 교체하는 동안 조회가 기다린 시간, 세션 조건이 Iceberg 파일을 실제로 거르는지 (12장)

`agg-occupancy`를 운영에서 처음 돌린 결과 (2026.12.15 KST 20:08, 노드 A에서 손으로 `docker compose run --rm -T agg-occupancy`. 이미지는 #51의 것이다. 집계 테이블 셋은 비어 있었다. 변환 회차가 끝난 직후, 돌고 있는 태스크 컨테이너가 없을 때 시작했다. 설정은 기본값이다: 4주, 기준 2주, 1,800초, 주기 10분. `EONJE_SERVE_ZCODES=["11"]`):

| | 값 | 출처 |
|---|---|---|
| 전체 | 444초 | 실행한 스크립트의 시계 |
| 컨테이너 시작 ~ Spark 시작 (manifest 읽기) | 약 80초 | 스크립트 시각과 Spark 첫 로그의 차이 |
| Spark 시작 ~ 준비 시작 (계산, 스테이징 쓰기) | 약 234초 | 로그 시각의 차이 |
| 준비 (새 테이블 둘에 넣기) | 119.4초 | 잡 로그 |
| 교체 트랜잭션 | 5.5초 | 잡 로그 |

- 기간은 2026.11.17~12.14다. 실행 전의 변환 워터마크는 12.15 19:50 KST로 기간의 끝(12.15 0시 KST)을 지나 있었다 (조회)
- 행 수 (잡 로그와 조회): `agg_occupancy_hourly` 12,924,240행 (충전기 76,930대 × 168), `agg_station_hourly` 2,192,232행 (충전소 13,049곳 × 168), `agg_period` 1행
- **본 시간은 기간 전체다** (2,419,200초 중 2,419,200초. 잡 로그). 4주 동안 변경분 run이 빠진 10분 구간이 없다. manifest는 약 4,000개다 (계산: 하루 144개 × 28일)
- 크기 (조회): `agg_occupancy_hourly` 1,953MB (테이블 1,136 + 인덱스 817), `agg_station_hourly` 332MB (190 + 142). 인덱스 이름은 테이블마다 `_pkey`와 `_key_uniq` 그대로이고 `__new`·`__old`·`__stg`가 남지 않았다
- **메모리의 최댓값** (10초마다 `docker stats`): Spark worker 1.78GiB (상한 5GiB), 잡 컨테이너(드라이버) 931MiB, postgres 733MiB. 손으로 돌린 컨테이너에는 상한이 없었다. DAG의 상한 2g 안이다
- **걸린 시간은 개발 PC(211~214초)의 두 배다.** 3분 반쯤으로 봤는데 7분 24초였다. 개발 실행에 없던 것이 둘이다. manifest 약 4,000개를 읽는 약 80초(추정. Spark가 뜨기 전의 시간이고 따로 재지 않았다. 개발 PC는 manifest가 8개였다)와, 실제 세션이 있는 계산이다 (계산과 스테이징 쓰기가 95~99초에서 234초로 늘었다). 준비는 개발 PC(104~116초)와 비슷하다
- 교체는 5.5초로 개발 PC(2.0~3.1초)보다 길다. 행 수를 세는 시간이 들어 있어 조회가 기다린 시간은 아니다. 이때 마트를 읽는 서비스가 없었다

값 (실행 뒤 조회):

- **규칙을 어긴 칸이 없다.** 점유된 시간이 볼 수 있었던 시간보다 큰 칸 0개, 볼 수 있었던 시간이 0인데 세션이 있는 칸 0개
- 전체 점유율은 18.6%다 (점유 34,453,626,267초 / 볼 수 있었던 185,007,513,600초). 세션은 1,441,865개로 충전기 한 대에 하루 0.67개다 (계산)
- 볼 수 있었던 시간은 충전기 수 × 기간의 99.4%다 (계산). 나머지는 기간 안에 처음 나타난 충전기다
- 볼 수 있었던 주: 4주인 칸이 12,794,792개(99.0%), 3주 34,104개, 2주 30,724개, 1주 48,048개, 0주 16,572개다. "자료 부족"(2주 미만)은 64,620칸(0.5%)이다
- **시간대의 모양이 완속과 급속의 성격과 맞는다** (`mart.charger`의 `speed`로 나눠 합친 값). 완속은 밤에 높고 낮에 낮다 (1~2시 23.9%, 14시 14.7%). 급속은 반대다 (12시 15.7%, 4시 6.6%). 세션은 19시에 가장 많이 시작하고 (105,016개) 4시에 가장 적다 (14,817개)
- 요일은 금요일(19.4%)과 토요일(19.5%)이 높고 화요일(17.5%)이 낮다. 세션 시작은 금요일이 가장 많고 (226,372개) 일요일이 가장 적다 (181,629개)
- **점유된 시간은 있는데 세션 수가 0인 칸이 4,397,033개(34%)다.** 드물 것으로 봤는데 틀렸다 (위 "집계 규칙의 세부"에 고쳐 적었다)
- 충전소 몇 곳의 히트맵을 눈으로 보는 일은 하지 않았다. 디자인 검토에서 본다 (11장 7-2)

차원과 맞춰 본 것:

- 실행 직후에는 맞지 않았다. 집계에 있는데 `mart.charger`에 없는 충전기가 30대였고, 충전소 표의 점유 합계가 "삭제 표시가 아닌 충전기"의 합계보다 167,878초 작았다. `mart.charger`가 전날 저녁에 복사한 것이었기 때문이다 (집계는 그날 새벽의 차원을 읽었다)
- `copy-dims`를 다시 돌린 뒤에는 **정확히 같다** (조회). 집계에만 있는 충전기 0대, `mart.charger`에만 있는 충전기 0대. 충전소 표와 살아 있는 충전기의 합계는 점유된 시간, 볼 수 있었던 시간, 세션 수 모두 차이가 0이다. 집계의 충전소 13,049곳은 삭제 표시가 아닌 충전기가 있는 충전소의 수와 같다 (`mart.station` 13,137곳 중 88곳은 그런 충전기가 없다)
- 두 잡이 다른 때에 쓰면 이만큼 어긋난다는 것도 함께 봤다 (7장 `ev_aggregate_daily`의 규칙에 적은 불일치다). 하루 차이에 충전기 30대였다
- 변환은 잡이 끝난 뒤 이어서 돌았다. 관측 적재의 워터마크가 잡이 끝나고 27초 뒤에 올라갔다 (조회). 변환 회차가 잡 뒤에서 얼마나 기다렸는지는 재지 않았다
- 재지 않은 것: 세션 조건이 Iceberg 파일을 실제로 거르는지 (Spark가 읽은 파일 수를 보지 않았다), 교체하는 동안 조회가 기다린 시간 (12장)

## 7. DAG 구성

Airflow 3, LocalExecutor, `DockerOperator`. 각 태스크 = 컨테이너 1개 = `python -m eonje.cli <job> --run-id <run_id> --run-after <dag_run.run_after>`. 이미지는 태스크의 런타임으로 정한다 (C = `eonje-collector`, S = `eonje-spark`). 모든 태스크는 **파티션 키(run_id) 기준 멱등** — 같은 구간을 다시 돌리면 결과가 같다.

Spark 태스크는 pool `spark`(A 단독일 때 슬롯 1, `airflow-init`이 만든다)로 한 번에 하나만 돈다. 변환은 **워터마크** 방식이다: 자기 run의 원본만이 아니라 아직 처리하지 않은 원본 run을 전부 처리한다. 그래서 변환이 멈췄다 살아나면 자동으로 따라잡고, 수집은 변환 상태와 무관하게 계속된다.

### `ev_master_daily` (1일 1회)
KST 03:11 (cron `11 18 * * *`, UTC). 한도가 리셋된 직후라 예산이 넉넉하고 배포와 겹칠 일이 적다. 이 DAG가 도는 KST 03:05~03:35에는 배포하지 않는다: 배포 스크립트는 실행 중인 태스크를 5분까지만 기다려서, 마스터(최대 20분)가 중간에 끊기면 호출을 버리고 재시도한다.

1. `fetch_master` (C, pool `evcharger_api`. 상태 변경분은 이 pool에 넣지 않으므로 마스터가 도는 동안에도 delta는 제때 돈다) — 53페이지 순회, 원본 `charger_info` 저장. 페이지 단위 재시도, 호출 로그 기록. `execution_timeout` 20분(약 7분 소요), 재시도 2회 5분 간격(지연 허용치 60분 안에 든다). **0건이거나 예산으로 잘린 run(`truncated`)도 원본과 manifest는 그대로 남긴다** (API가 실제로 준 것을 남기는 원칙). 차원에 반영할지는 `load_dims`가 정한다 (2026.11.09)
2. `load_dims` (S) — 미처리 full run을 `collected_at` 순서대로 `core.dim_station`·`dim_charger`에 SCD2 반영 (바뀐 행만 새 버전, `valid_from` = run의 `collected_at`). 워터마크 태스크다 (`ops.transform_watermark`): 처리한 run보다 이른 run은 다시 반영하지 않으므로, 늦게 재실행된 옛 run이 현재 버전을 닫아 구간이 뒤집히지 않는다. `getChargerInfo`도 지금 상태만 주므로 마스터 수집에도 같은 재실행·지연 규칙(6장)을 적용한다. **반영하지 않는 full run**: 0건, 예산으로 잘린 run(`truncated`), 행 수가 지금 차원의 현재 충전기 수 × `EONJE_MASTER_MIN_ROW_RATIO`(기본 0.9)보다 적은 run(차원이 비어 있는 첫 적재는 비교하지 않는다). 이런 run을 반영하면 받지 못한 충전소가 철거된 것처럼 현재 버전이 닫힌다. 건너뛴 run은 경고를 남기고 **워터마크를 올리지 않는다**. 뒤에 온 run이 반영되면 워터마크가 그 run까지 넘어가고, 그때까지는 `load_dims`가 돌 때마다 다시 판정한다. 행 수 급감이 실제 변화라면 이후 run도 계속 건너뛰므로, 사람이 확인한 뒤 `EONJE_MASTER_MIN_ROW_RATIO`를 낮추고 다시 돌린다. 그러면 건너뛴 run부터 순서대로 반영돼 버전 구간이 실제 날짜로 남는다 (2026.11.12). 변환 흐름과 달리 지연 여유를 두지 않고 방금 받은 run을 바로 처리한다. 그 결과 워터마크보다 늦게 완료된 옛 full run은 디멘션에 반영하지 않고 버린다 (다음 날 full run이 같은 정보를 다시 준다). 구현은 흐름 `eonje/load/dims.py`와 잡 `load-dims`(연결만 한다). DAG 태스크는 `trigger_rule="none_failed"`라 수집이 건너뛰어진 날에도 돌아 밀린 run을 처리하고, 수집이 실패하면 돌지 않는다. `execution_timeout` 15분, 재시도 2회 5분 간격, 드라이버 컨테이너 `mem_limit` 2g. 종료 코드는 마지막으로 본 run을 건너뛰었으면 99(Airflow skipped), 볼 run이 없거나 마지막 run을 반영했으면 0. run마다 닫은·연 버전 수를 로그에 남긴다. 실측(2026.11.12, 개발 PC): 529,300행 첫 적재 26초(충전소 101,167곳, 충전기 529,300대), 다시 돌리면 변경 0건 (2026.11.15)
3. `refresh_codes` (C) — 응답에서 본 미지 코드 보고
4. `load_dim_date` (S, pool `spark`) — 특일 정보 API에서 공휴일을 받아 `core.dim_date`를 맞춘다 (6장, 잡 `load-dim-date`). 상류가 없는 독립 태스크라 특일 API가 실패해도 수집과 차원 적재는 돈다. `execution_timeout` 10분, 재시도 2회 5분 간격, 드라이버 `mem_limit` 2g. 평소에는 `dim_date unchanged`로 끝난다. 실측(2026.11.15, 개발 PC): 730행(2026~2027) 첫 적재가 Spark 기동을 포함해 10초 안쪽, 다시 돌리면 쓰지 않음

전체 상태의 관측 적재와 보정(`charger_state`와 비교해 `source=reconciled` 전이)은 이 DAG에서 하지 않는다. full run도 원본 run이므로 변환 흐름(`ev_transform_10min`)이 delta run과 함께 **수집 시각 순서대로** 처리한다. 따로 돌리면 변환이 밀려 있을 때 시각 T의 전체 스냅샷이 T보다 오래된 `charger_state`와 비교되고, 그 뒤 처리되는 과거 delta가 더 새 상태와 비교돼 가짜·역방향 전이가 생긴다.

### `ev_status_10min` (10분)
1. `fetch_delta` (C) — 예산 판단 후 `period=10` 전 페이지, 원본 저장. 예산이 없거나 run이 늦었으면 호출 없이 종료 코드 99 → `skip_on_exit_code=99`로 skipped. 이미 완료된 run은 호출 없이 0 (6장)

예산 판단을 별도 태스크(`check_budget` → XCom으로 상한 전달)로 두지 않는다 (2026.10.29). 별도 태스크면 판단과 호출 사이가 컨테이너 기동만큼 벌어져 상한이 낡기 쉽다. 호출하는 잡이 시작할 때 직접 판단해 그 구간을 줄이고, 남는 경쟁은 수집 잡 직렬화로 막는다 (5장). 남은 예산은 `fetch_delta` 로그와 `api_call_log`로 본다.

2단계에서는 이 태스크 하나다. 수집 DAG의 태스크는 쪼개지 않는다: 페이지별 태스크는 페이지 사이 간격이 컨테이너 기동만큼 벌어져 드리프트가 커지고, 재시도는 클라이언트(페이지 단위)와 멱등 재실행으로 충분하다. 수집 후 검증·품질 지표 태스크는 4단계에서 뒤에 붙인다.

> **7장의 아래 세 DAG(`ev_transform_10min`, `ev_aggregate_daily`, `lake_maintenance_daily`)는 초안이다.** 방향(워터마크, 쓰기 순서, 테이블 역할)만 정하고, 세부 규칙은 4단계 이후 구현과 테스트로 확정한다. `ev_transform_10min`의 `dedupe_load_obs`만 확정했다 (2026.11.23). `lake_maintenance_daily`는 구현했다 (2026.12.07). `ev_aggregate_daily`는 태스크 둘(`agg_occupancy`, `copy_dims`)의 규칙을 정했다 (2026.12.15). 운영에서의 측정은 첫 실행 뒤에 적는다 (12장).

### `ev_transform_10min` (4단계. 매시 5·15·25…분)
1. `dedupe_load_obs` (S, pool `spark`) — 미처리 원본 run(delta·full)을 타입 변환, run 안 중복 제거 후 `stg.obs_status` 적재 (`source=delta|full`). **구현 완료(2026.11.23)**, 세부는 아래 "관측 적재"
2. `derive_transitions` (S, pool `spark`) — `stg.obs_status`를 관측 순서대로 `ops.charger_state`와 비교해 `core.evt_transition` 추가, `charger_state` 갱신. 마스터 관측에서 찾은 변화는 보정 전이(`source=reconciled`). **구현 완료(2026.12.01)**, 세부는 아래 "전이 계산"
3. `upsert_sessions` (S, pool `spark`) — `core.evt_transition`에서 상태 3이 이어진 구간을 `core.fact_session`으로 `MERGE`. **구현 완료(2026.12.06)**, 세부는 아래 "세션"

**관측 적재 (`dedupe_load_obs`, 2026.11.23 확정).** 잡 `dedupe-load-obs`, 흐름 `load/observations.py`.
- **워터마크는 데이터셋마다 따로 둔다** (`dedupe_load_obs:charger_status`, `dedupe_load_obs:charger_info`). 초안은 delta와 full을 한 줄로 세워 워터마크 하나로 처리했는데, 그러면 늦게 끝난 마스터 run을 놓친다. 마스터 run의 `collected_at`은 03:11이지만 타임아웃 뒤 재시도하면 03:40을 넘겨 끝날 수 있고, 그 사이 상태 변경분이 워터마크를 03:11 뒤로 넘긴다. 관측은 키에 `run_key`가 있어 run끼리 순서가 상관없으므로 따로 두어도 결과가 같다. 순서가 필요한 것은 전이 계산이고, 거기서는 "더 새로운 관측만" 규칙으로 푼다 (아래 "전이 계산")
- **완료가 확정된 run만 처리한다.** 확정 시간은 데이터셋마다 다르다: 상태 변경분은 `EONJE_FETCH_MAX_LAG_MIN` + `EONJE_COLLECT_TIMEOUT_MIN`(기본 10 + 5 = 15분), 마스터는 `EONJE_MASTER_MAX_LAG_MIN` + `EONJE_MASTER_TIMEOUT_MIN`(기본 60 + 20 = 80분). 타임아웃 값은 수집 DAG의 `execution_timeout`과 같은 환경 변수에서 읽는다 (`config.py`의 `status_settle`·`master_settle`. 고르는 함수는 `load/pending.py`)
- **날짜(`dt`)별로 묶어 처리한다.** 묶음 하나가 `MERGE` 한 번이고 `observed_date` 파티션 하나다. `MERGE` 뒤에 워터마크를 그 묶음의 마지막 run으로 올린다. 평소에는 run 1개짜리 묶음이고, 밀렸을 때만 하루치(run 144개)가 한 묶음이 된다. run마다 커밋하면 밀린 만큼 스냅샷이 쌓인다
- 원본은 묶음의 run 폴더를 한 번에 읽는다. `run_key`는 원본 행에 없어 파일 경로의 `run=...`에서 꺼낸다 (`storage/lake/observations.py`). manifest는 워터마크의 날짜부터만 나열한다
- **스케줄은 매시 5·15·25…분** (`5-59/10 * * * *`). 수집은 정각 10분 단위이고 그 run은 15분 뒤에 확정되므로, 10:00 run을 10:15에 집는다. 수집 직후에 Asset으로 깨우면 그때는 아직 확정 전이라 한 회차 늦어진다. `execution_timeout` 30분, 재시도 1회 1분 간격, 드라이버 `mem_limit` 2g
- 실측(2026.11.23, 개발 PC): run 18개(상태 변경분 12, 마스터 6) → 1,079,612행, Spark 기동을 포함해 26초. 62만 행 묶음이 약 6초. 다시 돌리면 아무것도 하지 않는다. 하루치 묶음(run 144개, 원본 203만 행)은 개발 환경에 데이터가 없어 힙 1g·코어 2개의 로컬 Spark로 따로 쟀다: 약 62초(`MERGE` 대신 Parquet 쓰기로 잰 근사치), 메모리 문제 없음. 운영 첫 실행은 밀린 날짜 수만큼 분 단위로 걸리고, 도중에 끊겨도 날짜별 워터마크부터 이어서 한다
- 운영 첫 실행(2026.11.23 20:58~21:15 KST, eonje-a): 11/1부터 밀린 run을 16분 32초에 처리했다. 상태 변경분은 날짜 묶음 24개(run 3,334개, 46,813,211행), 마스터는 묶음 14개(7,411,993행), 합쳐 54,225,204행. 상태 변경분 하루치 묶음이 약 33초, 마스터 run 하나가 약 10초였다. 11/1~11/22 사이에 빠진 수집 run은 없었다. 그 뒤로는 회차마다 30초쯤 걸린다

**전이 계산 (`derive_transitions`, 2026.12.01 확정).** 잡 `derive-transitions`, 흐름 `load/transitions.py`, 계산 `transform/transitions.py`. 규칙은 2026.11.22 하루치 운영 관측을 들여다보고 정했다.
- **전이 판정.** 충전기마다 관측을 `(observed_at, run_key)` 순서로 놓고, 직전 상태와 `status_code`가 다르면 전이다. 첫 비교 대상은 `charger_state`다. 같은 상태가 다시 보고된 관측은 전이가 아니다 (상태 변경분 관측 2,027,230건 중 58%가 그랬고, 상태가 바뀐 것은 843,274건)
- **`at`은 "바뀐 상태가 보고된 시각"이다.** 그 관측의 `stat_upd_dt`가 직전 관측의 `observed_at`보다 뒤이고 자기 `observed_at`을 넘지 않으면 `stat_upd_dt`, 아니면 `observed_at`을 쓴다. 상태가 바뀐 관측의 99.2%가 앞 조건에 들었고, `stat_upd_dt`는 99.5% 이상이 수집 0~10분 전이었다. 정확한 전이 시각은 아니다: 충전 시작(`now_ts`)과 5초 안으로 맞는 비율이 환경부 18%, 그 밖 44%였다. `detected_at`은 발견한 관측의 `observed_at`이다. `at_date`가 `observed_date`보다 하루 앞일 수 있다 (자정 직후에 본 전날 23시대의 변화)
- **더 새로운 관측만 반영한다.** `charger_state`는 상태와 함께 그 상태를 알려 준 관측의 `(observed_at, run_key)`를 갖고, 그보다 뒤의 관측만 비교에 쓴다. 상태 변경분과 마스터의 워터마크가 따로 움직여도 이 규칙 하나로 순서가 정해진다. 마스터는 80분 뒤에야 확정되므로, 그 사이 상태 변경분으로 이미 갱신된 충전기에는 그 마스터 관측이 쓰이지 않는다. 잘린 마스터 run도 그대로 쓴다. 행 하나하나가 유효한 관측이기 때문이다
- **마스터 관측(`source=full`)에서 찾은 전이는 `source=reconciled`**, 상태 변경분에서 찾은 것은 `observed`다. 하루에 마스터가 먼저 알려 준 변화는 19,359건(약 2%)이었다
- **알려진 손실.** 상태 변경분이 놓친 변화가, 마스터가 확정되기 전(80분 안)에 원래 상태로 돌아오고 그 뒤의 변경분이 먼저 반영되면 그 왕복은 전이로 남지 않는다. 그 크기는 잴 수 없다(데이터에 남지 않는다). 변경분이 놓치고 마스터가 잡아 준 변화의 크기는 쟀다 (아래 "검증")
- **워터마크는 데이터셋마다 따로 둔다** (`derive_transitions:charger_status`, `derive_transitions:charger_info`). 종류별 처리 구간은 자기 워터마크 초과, 관측 적재의 같은 데이터셋 워터마크 이하다. 워터마크 값은 관측의 `(observed_at, run_key)`이고 이는 원본 run의 `(collected_at, run_key)`와 같다. 행이 없는 run은 관측이 없어서 이 워터마크가 관측 적재보다 한 run 뒤에 머물 수 있다 (정상)
- **날짜(`observed_date`)별로 묶고, 두 종류를 한 묶음에서 함께 본다.** 묶음마다 ① 전이와 새 상태를 계산하고 ② 전이를 `MERGE`한 뒤 ③ 새 상태와 그 날짜의 종류별 워터마크를 Postgres 트랜잭션 하나로 반영한다 (아래 "저장소를 넘는 쓰기"). 전이와 새 상태는 같은 계산 결과에서 나와야 해서 그 결과를 `persist`해 둔다
- **상태는 드라이버가 반영한다.** 읽기는 Spark JDBC(`spark.read.jdbc`), 쓰기는 드라이버가 새 상태 행을 가져와(`toLocalIterator`) 연결 하나로 임시 테이블에 `COPY`한 뒤 `INSERT ... ON CONFLICT ... WHERE (기존 observed_at, run_key) < (새 값)`으로 넣는다. executor가 쓰는 JDBC 스테이징은 파티션마다 트랜잭션이 따로라 워터마크와 묶을 수 없다. 새 상태는 많아야 충전기 수(약 53만 행)다. Spark가 드라이버로 넘기는 시각은 시간대가 없어 마이크로초 정수로 꺼내 UTC로 되살린다
- 할 일이 없으면 Spark를 띄우지 않고 끝난다. 스케줄·타임아웃·재시도·메모리 상한은 관측 적재 태스크와 같다
- 실측(2026.12.01, 개발 PC): 관측이 있는 5일을 날짜순으로 처리, Spark 기동 포함 77초, 날짜 묶음 하나에 약 13초. 마스터 전체 run이 있는 날은 상태 529,300행을 갱신했고 그 묶음도 13초 안이었다. 전이는 합쳐 80,292건. 다시 돌리면 아무것도 하지 않는다. `COPY` + `ON CONFLICT`만 따로 재면 53만 행에 약 7초다.
- 운영 첫 실행(2026.12.01 22:25~22:44 KST, eonje-a): 10/31부터 밀린 관측을 19분 22초에 처리했다. 타임아웃(30분)에 걸리지 않고 실행 한 번으로 끝났다. 날짜 묶음 32개, 전이 합쳐 26,446,131건(11월 하루 평균 약 85만 건), 묶음 하나에 29~44초. 마스터 관측이 있는 11/10부터는 묶음마다 상태 약 53만 행을 갱신하고, 그 전(약 29만 행)보다 묶음당 5초쯤 더 걸렸다
- **규칙을 정할 때 손으로 센 값과 같다.** 2026.11.22의 전이는 862,633건으로, 탐색 쿼리로 센 상태 변경분 843,274건 + 마스터가 먼저 알려 준 19,359건과 정확히 맞는다
- 운영 평소 회차(2026.12.02 20:45 KST): Spark 기동 포함 55초. 10분 동안 상태 14,760행을 갱신했고 그중 전이가 6,399건이었다. 셔플 단계가 기본값인 200조각으로 돈다. 10분치(약 1만 5천 행)에는 지나치게 많아 줄일 여지가 있다 (12장)

**세션 (`upsert_sessions`, 2026.12.06 확정).** 잡 `upsert-sessions`, 흐름 `load/sessions.py`, 계산 `transform/sessions.py`. 초안은 관측의 `last_ts`/`last_te`/`now_ts`로 세션을 만들었다. 2026.11.22 하루치 운영 데이터를 세 번 들여다보고 전이로 바꿨다.
- **세션은 "상태 3(충전중)이 이어진 구간"이다.** 3으로 들어오는 전이에서 열고(`started_at` = 그 전이의 `at`), 3에서 나가는 전이에서 닫는다(`ended_at`). 그래서 세션이 재는 것은 충전이 아니라 **점유**다. "언제 비나"에 답하는 데는 이쪽이 맞다
- **필드를 뼈대로 쓰지 않는 이유.** 기관마다 필드의 뜻이 달라(4장) 기관별 규칙표가 있어야 하고, 그 표는 기관이 시스템을 바꾸면 조용히 틀린다. 전이는 상태 코드 하나에서 나와 모든 기관에 같은 규칙이 통한다
- **전이 세션은 거의 다 실제 세션이다.** 필드로 복원한 세션과 대조하면(전이의 시작이 필드의 시작 −2분 ~ +20분 안이면 같은 세션) 전이 세션의 환경부 99.5%, 그 밖 97.2%가 겹친다. 시작 시각 차이는 중간값 환경부 4.1분·그 밖 0.0분, 95% 값이 8.8분·5.5분이다
- **알려진 손실.**
  - 연달아 꽂은 세션을 하나로 센다. 필드 세션 중 전이 세션과 겹치지 않는 것이 환경부 15.7%, 그 밖 18.8%이고, 환경부에서는 대부분 10~60분짜리다. 충전이 끝나자마자 다음 충전이 시작돼 상태가 3인 채로 넘어간 것으로 본다(추정). 점유 시간은 그대로이고 세션 수와 평균 길이가 영향을 받는다
  - 관측 간격(10분) 안에 시작해서 끝난 점유는 잡히지 않는다
  - 경계 시각은 전이의 `at`(바뀐 상태가 보고된 시각)이라 분 단위로 정확하지 않다. 마스터에서 찾은 경계(`reconciled`)는 훨씬 거칠다. 그래서 `start_source`·`end_source`를 남긴다
- **점유와 충전은 끝이 다를 수 있다.** 겹친 세션에서 전이의 끝 − 필드의 끝은 중간값 환경부 2.3분·그 밖 4.0분으로 잘 맞지만, 그 밖 기관의 95% 값은 735분이다. 길이의 중간값도 그 밖 기관에서 필드 153분, 전이 282분으로 갈린다. 완속 충전기에서 충전이 끝난 뒤에도 차가 꽂혀 있는 것으로 해석한다. 보고가 늦은 것일 가능성은 아직 배제하지 못했다
- **3에서 나가면 어디로 가든 닫는다.** 나가는 곳은 2(대기) 96.2%, 9(상태 미확인) 2.9%, 1(통신 이상) 0.6%, 5(점검) 0.2%다
  - 2를 거쳐 3으로 돌아오면 `now_ts`가 96~99% 다르다. 10분 안에 돌아와도 그렇다. 새 세션이 맞다
  - 9를 거쳐 돌아오면 `now_ts`가 80~94% 같다 (60분 넘게 머물러도 79%). 같은 충전이 이어진 것이다. 그래도 지금은 끊는다. 이어도 세션 수가 1% 줄 뿐이고(369,422 → 365,869), 이으려면 닫은 세션을 다시 여는 처리가 필요하다
  - 대신 `start_from_status`·`end_to_status`를 남긴다. "9로 끝난 세션 바로 뒤에 9에서 시작한 세션"을 테이블에서 바로 찾을 수 있어 나중에 다시 계산하지 않고 이을 수 있다 (12장)
- 3에서 나가는 전이가 왔는데 그 충전기에 열린 세션이 없으면 세션을 만들지 않는다. 충전 중인 상태로 처음 관측된 충전기가 그렇다 (시작을 모른다)
- 진행 중인 세션은 `ended_at`이 NULL인 행이다. 닫는 전이가 오면 그 행을 갱신한다. DW에서 기존 행을 바꾸는 두 가지 예외 중 하나다 (6장). 그날 시작한 세션의 98%가 다음 날 끝까지 닫혔다
- **계산은 한 가지다.** 열린 세션을 "3으로 들어온 전이" 모양으로 되돌려 새 전이와 함께 충전기마다 `(at, run_key)` 순으로 세우고, 3으로 들어온 줄마다 바로 다음 줄을 끝으로 붙인다(`lead`). 그러면 새 세션 만들기와 열린 세션 닫기가 같은 계산이 된다. 전이는 앞뒤가 이어지므로(운영 하루치에서 어긋난 것 0건) 다음 줄은 3에서 나가는 전이다. 새 전이가 있는 충전기의 열린 세션만 읽어 세우고, 그대로 열려 있는 세션은 결과에 넣지 않는다
- **쓰기는 조건이 붙은 `MERGE`다** (`storage/lake/merge.py`의 `upsert`). 키가 없는 세션은 넣고, 키가 있으면 "테이블의 행이 열려 있고 새 행이 닫혀 있을 때만" 끝 쪽 네 컬럼을 고친다. 이미 닫힌 세션은 건드리지 않는다. 그래서 같은 묶음을 다시 돌려도 테이블이 같고, 닫힌 세션이 열린 행으로 되돌아가지 않는다. 세션 행은 대상 테이블(열린 세션)을 읽어 만든 것이라 `MERGE` 전에 계산을 끝내 고정한다 (`localCheckpoint`, 차원 적재와 같은 이유)
- **워터마크는 데이터셋마다 따로 둔다** (`upsert_sessions:charger_status`, `upsert_sessions:charger_info`). 전이의 `source`가 `observed`면 앞의 것, `reconciled`면 뒤의 것이다. 마스터에서 찾은 전이는 80분쯤 늦게 써지므로 하나로 두면 그 사이 지나가 버린다. 처리 구간은 자기 워터마크 초과, 전이 계산의 같은 데이터셋 워터마크 이하이고, 순서는 전이의 `(detected_at, run_key)`다. 마지막 관측이 전이를 만들지 않았으면 이 워터마크가 전이 계산보다 한 run 뒤에 머문다 (정상. 그 구간을 다시 보지만 전이가 없다)
- **새 전이는 종류마다 따로 골라 합친다.** 전이는 `at_date`로 파티션돼 있어 `detected_at` 조건으로는 파티션을 고르지 못하고 파일의 최솟값·최댓값으로 걸러야 한다. 두 종류의 조건을 한 `where`에서 OR로 묶으면 그 조건이 스캔까지 내려가지 않아 테이블 전체를 읽는다
- **발견한 날짜(`detected_at`의 KST 날짜)별로 묶는다.** 묶음마다 열린 세션을 새로 읽고 → 세션을 `MERGE`하고 → 워터마크를 올린다. 앞 묶음이 연 세션을 뒤 묶음이 닫는다. Postgres에 쓰는 것은 워터마크뿐이라 전이 계산 같은 저장소 간 순서 규칙은 없다. advisory lock은 같은 방식으로 잡는다
- 실측(2026.12.06, 개발 PC): 전이가 있는 5일을 Spark 기동 포함 16초에 처리, 날짜 묶음 하나에 약 1.5초, 세션 행 39,050건. 다시 돌리면 테이블과 워터마크가 그대로다
- 운영 첫 실행(2026.12.06 19:26 KST, eonje-a): **한 번에 끝나지 못했다.** 첫 시도는 10/31~11/07의 묶음 8개(묶음당 세션 행 4만~52만)를 2분 반에 처리한 뒤 11/08 묶음을 쓰다가 executor가 `OutOfMemoryError`로 죽었다. 묶음 시간은 9초에서 19초로 계속 늘고 있었다. 그 뒤의 재시도와 다음 회차들이 워터마크부터 이어서 처리해 끝까지 따라잡았다. 실패한 쓰기는 커밋되지 않았고, 다시 처리한 구간은 "닫힌 세션은 건드리지 않는다"로 같은 결과가 됐다
- 원인은 둘이다. ① `MERGE` 소스를 고정한 결과(`localCheckpoint`)가 기본값으로 executor 메모리에 남는데, Spark는 이것을 드라이버가 GC할 때에야 치운다. 한 프로세스가 묶음 8개를 도는 동안 그대로 쌓였다. 40만 행 묶음 8개로 재 보면 수백 MB다 (executor 힙은 1GB) ② 묶음이 뒤로 갈수록 더 많은 날짜의 파일을 다시 쓴다. 앞선 날짜에 열려 있던 세션을 닫으면 그 날짜의 파일을 통째로 다시 쓰고(copy-on-write), 날짜 파티션마다 쓰기 버퍼가 메모리에 올라간다. 죽은 자리가 그 버퍼였다
- ①은 고쳤다 (2026.12.07): 고정한 결과를 executor의 디스크에 두고(`storage/lake/merge.py`의 `freeze`), `MERGE`가 끝나면 임시 뷰를 지운다. 같은 조건에서 메모리에 남는 양이 0이 된다. 차원 적재도 같은 모양이라 함께 고쳤다. ②는 쓰기 방식을 바꾸는 일이라 유지보수 잡과 함께 정한다 (12장). 그래서 큰 묶음을 여러 개 연달아 처리하는 경우(변환이 오래 멈췄다 살아날 때, 세션을 다시 만들 때)가 다시 안전한지는 아직 확인하지 못했다
- 운영 평소 회차(2026.12.07 18:26 KST): Spark 기동 포함 38초, 세션 행 8,460건

**워터마크는 태스크마다 따로 둔다** (`ops.transform_watermark`: 태스크 → 처리한 마지막 run. `dedupe_load_obs`·`derive_transitions`·`upsert_sessions`는 데이터셋마다 하나씩이다, 위). 각 태스크는 자기 쓰기를 커밋한 뒤 자기 워터마크를 올린다. 앞 태스크의 워터마크가 뒤 태스크가 처리할 수 있는 상한이다 (`derive_transitions`는 `dedupe_load_obs`가 끝낸 run까지만). 그래서 3번만 실패해 3번만 재시도해도 자기 워터마크부터 이어서 처리한다. 1~3을 한 Spark 앱으로 묶어도 워터마크는 태스크별로 같은 규칙을 따른다. run 순서는 `collected_at` 오름차순(같으면 `run_key`). 단, 아직 완료될 수 있는 run을 지나치지 않도록 `collected_at`이 지금보다 수집 지연 허용치(`EONJE_FETCH_MAX_LAG_MIN`)와 수집 태스크 최대 실행 시간(`EONJE_COLLECT_TIMEOUT_MIN`, 수집 태스크의 Airflow `execution_timeout`과 같은 값) 이상 지난 run까지만 처리한다 (마스터 run은 `EONJE_MASTER_MAX_LAG_MIN`과 `EONJE_MASTER_TIMEOUT_MIN`). 그렇지 않으면 실패 후 재시도로 늦게 완료된 이른 run이 워터마크 뒤에 남아 영영 처리되지 않는다.

**검증 (2026.12.08, 운영 전체 기간 2026.10.31~12.08).** 전이 31,917,106건, 세션 14,039,340건을 읽기 전용 조회로 확인했다. 조회 스크립트는 레포에 두지 않았다.

- **A. 어긋나면 버그인 것: 전부 0.**
  - 세션 키 중복 0, 끝이 시작보다 앞서거나 같은 세션 0
  - 열린 세션이 둘 이상인 충전기 0, 같은 충전기에서 겹치는 세션 0
  - 끊긴 전이 0 (앞 전이의 `to_status` ≠ 다음 전이의 `from_status`). `(at, run_key)` 순서와 `(detected_at, run_key)` 순서 둘 다에서 0이다. 세션 계산이 기대는 "전이는 `at` 순서로 이어진다"가 전체 기간에서 성립한다
  - 3으로 들어온 전이 14,039,340건이 세션 14,039,340건과 하나씩 짝이 맞는다. 세션의 끝이 그 충전기의 다음 전이와 다른 것 0, 다음 전이가 있는데 열려 있는 세션 0 (최근 3시간 제외)
  - `charger_state` 539,414대가 충전기별 마지막 전이의 상태와 모두 같다. 한 번도 상태가 바뀌지 않은 충전기는 65,300대다
  - 그래서 세션 잡의 운영 첫 실행이 메모리 부족으로 죽고 여러 번에 걸쳐 따라잡은 것(위)이 빠지거나 두 번 들어간 세션을 남기지 않았다
- **B. 숫자가 말이 되는가.** 충전기를 출력으로 나눴다: 완속(11kW 이하) 467,351대, 중속(12~49kW) 9,301대, 급속(50kW 이상) 56,209대, 출력을 모르는 것 57대

  | | 완속 | 급속 |
  |---|---|---|
  | 닫힌 세션 | 9,164,620건 | 4,519,502건 |
  | 점유 시간 중간값 / 90% / 99% | 562분 / 1,084분 / 2,718분 | 35분 / 90분 / 618분 |
  | 10분 미만 | 0.8% | 5.6% |
  | 하루 초과 | 4.91% | 0.17% |
  | 충전기 한 대의 하루 세션 수 (세션이 있던 날) | 평균 1.28회 | 평균 3.62회 |
  | 점유된 충전기 비율이 높은 때 (어제까지 7일, KST) | 0시 32.5% | 12시 23.2% |
  | 낮은 때 | 13~14시 15.8% | 4시 7.1% |

  - 완속은 밤새 꽂아 두고 급속은 낮에 잠깐 쓰는 모양이다. 시간대 곡선이 매끄럽고 두 종류가 반대로 움직인다. 시간대 비율은 "그 시간에 한 번이라도 점유된" 기준이라 세션이 짧은 급속은 실제 점유율보다 높게 나온다
  - 열린 세션은 130,143건(20:20 KST). 3일 넘게 열린 것은 약 1,900건(충전기의 0.35%)이고 운영기관별로 대체로 충전기 수에 비례한다. 한두 기관의 보고 방식 문제로 보이지 않는다
  - 긴 꼬리(완속의 4.9%가 하루 초과, 급속의 상위 1%가 10시간 초과)가 실제 점유인지 닫는 변화를 놓친 것인지는 이 데이터로 가릴 수 없다
  - 세션이 한 번도 없는 충전기는 82,680대(15.5%)다. 서비스에서 "늘 비어 있음"과 "데이터 없음"을 구분해야 한다
  - 정답과 견준 것이 아니다. 그럴듯한지만 봤다
- **C. 변경분이 놓치고 마스터가 잡아 준 변화 (`source=reconciled`).**
  - 전체의 1.89%(604,996건). 마스터 수집이 자리 잡은 11/10 뒤로는 날마다 2.1~2.9%(하루 약 2만 건)로 일정하다. 2026.11.22 하루치에서 본 값이 전체 기간에서도 맞는다
  - 85%가 충전의 시작과 끝이다 (2→3 44.2%, 3→2 41.1%)
  - 늦게 안다. `detected_at − at`의 중간값이 변경분은 6분, 마스터는 421분(90% 값 1,051분)이다. 과거 패턴에는 영향이 작고 "지금 비었나"에는 영향이 있다: 놓친 변화는 다음 마스터 수집까지 모른다
  - 세션의 3.77%가 시작이나 끝을 마스터에서 알았다 (시작 2.06%, 끝 1.79%). `reconciled` 전이 중 상태 갱신 시각을 쓸 수 없어 수집 시각을 `at`으로 쓴 것은 16.6%다. 둘을 곱하면 경계 시각을 모르는 세션은 0.6%쯤이다 (계산값)
  - 영영 놓친 왕복(시작과 끝을 둘 다 놓치고 마스터도 그 사이를 못 본 것)은 셀 수 없다. 놓칠 확률 2.4%가 서로 무관하다고 가정하면 세션의 0.06%쯤이지만, 같은 충전기가 연달아 놓칠 수 있어 이것은 하한 추정이다
- **지금 차원에 없는 충전기의 세션.** 2,912대, 세션 50,071건, 열린 세션 488건. 그중 예전에 차원에 있었던 것은 977대뿐이고 **1,935대는 마스터에 한 번도 나온 적이 없다** (상태 변경분에만 나온다). 열린 세션은 거의 전부(약 485건) 이쪽이고 대부분 7일 넘게 열려 있다. 마스터에 없으니 놓친 변화를 잡아 줄 것이 없어 닫히지 않는다. 처음에는 "마스터에서 빠진 충전기"로 해석했는데 조회해 보니 아니었다. 이 충전기들은 위치·출력 정보가 없어 서비스에 보여 줄 수도 없다 (12장)

**`charger_state`는 Postgres에 둔다** (2026.12.02 운영 수치로 확정). 초안은 10분 갱신 비용이 크면 Iceberg로 옮기는 것을 열어 뒀다. 운영에서 53만 행 갱신이 묶음당 5초쯤이고 평소 회차 전체가 55초라, 옮길 이유가 없다. Iceberg에 두면 전이 계산이 한 저장소 안에서 끝나 아래 쓰기 순서 규칙이 필요 없어지지만, 10분마다 행 단위로 고치는 테이블은 Iceberg에 맞지 않는다 (갱신할 때마다 파일을 다시 쓴다).

**`ops.charger_state`를 쓰는 건 `derive_transitions` 하나뿐이고, 동시에 두 개가 돌지 않게 한다.** 변환 DAG `max_active_runs=1`과 pool `spark` 슬롯 수와 무관하게, 태스크가 Postgres advisory lock을 잡고 돈다 (`storage/postgres/lock.py`, `pg_try_advisory_lock`). 수동 CLI 실행도 같은 lock에 걸린다. 이미 잡혀 있으면 기다리지 않고 건너뛴다(종료 코드 99, Airflow에서는 skipped). 못 한 일은 다음 회차가 워터마크부터 이어서 한다. 잡은 프로세스가 죽으면 연결이 끊기면서 Postgres가 잠금을 푼다.

**저장소를 넘는 쓰기 — 전이 계산 (`derive_transitions`).** 입력 비교는 `ops.charger_state`(Postgres), 결과는 `core.evt_transition`(Iceberg)이라 한 트랜잭션으로 묶을 수 없다. 그래서 순서와 복구 규칙으로 멱등을 지킨다.
- **Iceberg 먼저, Postgres 나중.** `core.evt_transition`을 `MERGE`(키 충돌 무시)로 커밋한 뒤에, `ops.charger_state` 갱신과 이 태스크의 워터마크 기록을 **하나의 Postgres 트랜잭션**으로 한다. 다른 태스크도 같은 순서(Iceberg 커밋 → 워터마크)를 따른다
- Iceberg 커밋이 실패하면 아무것도 바뀌지 않는다 → 그대로 재실행
- Iceberg는 커밋됐는데 Postgres가 실패하면, 재실행 때 `charger_state`가 예전 상태라 같은 전이를 다시 계산하고 `MERGE`가 중복을 무시한다 → 결과가 같다
- 반대 순서(`charger_state` 먼저)는 금지: 갱신 후 Iceberg가 실패하면 재실행이 새 상태와 비교해 전이를 영구히 잃는다
- `ops.charger_state`는 파생 캐시다. 충전기별 `core.evt_transition` 마지막 `to_status`(+ 이후 관측)에서 언제든 다시 만들 수 있고, 지난 구간을 다시 변환(백필)할 때는 `charger_state`가 아니라 그 시점의 전이 이력에서 상태를 재구성한다

- `charger_state`에 없는 충전기는 첫 관측이 전이 없이 상태만 만든다

수집 DAG 뒤에 붙이지 않고 별도 DAG로 둔다 (2026.11.23 확정). 변환은 워터마크라 이번 수집이 skipped여도 밀린 run을 처리해야 하는데, 같은 DAG면 skip이 뒤로 전파된다(`trigger_rule="none_failed"`로 우회해야 함). 별도 DAG면 수집과 변환이 서로 막지 않는다. 실행은 자체 10분 스케줄이다 (위 "관측 적재"). 1~3을 한 Spark 앱(드라이버 컨테이너 하나)으로 묶을지는 전이와 세션을 만든 뒤 소요 시간을 재 보고 정한다.

### `ev_aggregate_daily` (1일 1회, 04:00 KST)

초안은 매시간이었다. 패턴이 4주 평균이라 하루 한 번으로 바꿨다 (2026.12.08, 6장 "마트 규칙"). 아래 1·2번 태스크의 규칙은 정했다 (2026.12.15). 3·4번은 잡이 아직 없어 초안 그대로다.

DAG의 규칙 (2026.12.15 결정):

- **시각은 KST 04:00이다** (`0 19 * * *`). 마스터 수집과 차원 적재(03:11~)가 끝난 뒤라 그날의 차원으로 집계하고 복사한다. 배포를 막는 시간(03:05~03:35)도 지났다. 집계의 기간은 어제(KST)로 끝나므로 변환 워터마크가 자정을 지나야 하는데, 그 뒤로 4시간의 여유가 있다
- **두 태스크(`agg_occupancy`, `copy_dims`)는 서로 기다리지 않는다.** 의존을 두지 않았다. pool `spark`가 1칸이라 어차피 하나씩 돈다. 한쪽이 실패하거나 건너뛰어도 다른 쪽은 돈다. 초안은 집계 다음에 복사하는 순서였지만 두 잡은 서로의 결과를 읽지 않는다 (둘 다 차원을 직접 읽는다)
- 그래서 두 태스크 사이에 차원이 바뀌면 마트의 충전소 목록과 집계가 서로 다른 날의 차원에서 나올 수 있다. 04:00에는 차원 적재가 끝나 있어 평소에는 일어나지 않는다. 한쪽만 실패한 날에도 같은 차이가 생긴다. 목록에 있는데 집계가 없는 충전소는 API가 "자료 없음"으로 답하면 되고, 집계에만 있는 충전소는 목록에 없어 보이지 않는다 (9장의 API에서 다룬다)
- **건너뛴 날은 다시 시도하지 않는다.** `agg-occupancy`가 종료 코드 99로 끝나면 `skipped`가 되고 마트는 전날 내용으로 남는다 (6장 "집계 잡의 규칙"). 04:00에 워터마크가 자정에 못 미쳤다면 변환이 몇 시간째 멈춘 것이라 몇 분 뒤의 재시도로 풀리지 않는다. 다음 날 실행이 이틀치를 한 번에 따라잡는다 (기간을 통째로 다시 계산한다)
- 실패는 한 번 다시 해 본다 (`retries=1`). 통째로 교체하므로 다시 돌려도 결과가 같다
- 지난 회차는 따로 돌리지 않는다 (`catchup=False`). 집계는 언제나 "어제까지의 최근 N주"다
- 제한 시간은 `agg_occupancy` 30분, `copy_dims` 10분이고 드라이버 컨테이너의 메모리 상한은 다른 Spark 태스크와 같은 2g다. 운영 실행을 보기 전에 정한 값인데, 손으로 돌린 결과와 맞아 그대로 둔다 (2026.12.15). 집계는 444초였고 드라이버는 931MiB까지 썼다. 복사는 25초였다 (6장). 첫 자동 실행도 그 안이었다 (아래 "첫 자동 실행")
- 04:30의 `lake_maintenance_daily`와 pool을 나눠 쓴다. 집계가 30분을 넘기면 유지보수가 그만큼 기다린다. 손으로 돌린 집계는 7분 24초였으므로 평소에는 04:30 전에 둘 다 끝난다 (추정. 7분 24초 + 25초). 변환도 같은 pool이라 집계가 도는 동안 기다렸다가 워터마크부터 이어서 한다
- 운영에는 멈춘 상태로 등록됐고, **2026.12.15에 켰다.** 켜기 전에 `agg-occupancy`를 손으로 돌려 결과를 봤고 (6장 "`agg-occupancy`를 운영에서 처음 돌린 결과"), 두 잡에 필요한 설정이 운영 설정 파일에 있는지 봤다 (`EONJE_SERVE_ZCODES`는 있고 나머지는 기본값이다). 첫 자동 실행은 2026.12.16 04:00 KST였다 (아래 "첫 자동 실행")

확인한 범위 (2026.12.15, 데이터가 없는 개발 PC에서 `make dags-verify`와 `make dag-test DAG=ev_aggregate_daily`. 수집과 적재를 하지 않은 DB다):

- 무결성 검사를 통과했다 (`ok ev_aggregate_daily.py: ev_aggregate_daily (2 task(s))`)
- **종료 코드 99가 `skipped`로 표시된다.** `agg_occupancy`는 변환 워터마크가 없어 3초 만에 건너뛰었다 (Airflow의 태스크 상태 조회)
- **한쪽이 실패해도 다른 쪽은 돈다.** `copy_dims`가 먼저 17초 만에 실패했고 `agg_occupancy`는 그 뒤에 돌았다. 두 태스크의 시각이 겹치지 않았다 (22:50:05~22, 22:50:23~26 UTC). pool이 하나씩 돌린 것이다
- `copy_dims`는 실패 뒤 5분을 기다렸다가 다시 도는 상태(`up_for_retry`)가 됐다. 실패의 원인은 빈 차원이다. DAG 실행의 로그는 읽지 않았고, 같은 DB에서 `make copy-dims`를 따로 돌려 확인했다: `EmptyStagingError: station__stg is empty: station is left unchanged`, 종료 코드 1
- **보지 못한 것**: 두 태스크가 DAG로 성공하는 실행 (잡 자체는 운영에서 손으로 돌려 성공했다. 6장). 스케줄러가 04:00에 실제로 시작하는 것(`dag-test`는 스케줄러를 거치지 않는다). 변환·유지보수와 pool을 두고 기다리는 것. 드라이버가 상한 2g 안에서 도는 것 (손으로 돌린 컨테이너에는 상한이 없었다). 켠 뒤의 실행에서 본다 (12장)

첫 자동 실행 (2026.12.16 04:00 KST, eonje-a. Airflow의 태스크 로그에서 읽었다. 이미지는 `75983af`):

| 태스크 | 시작 ~ 끝 (KST) | 걸린 시간 | 결과 |
|---|---|---|---|
| `agg_occupancy` | 04:00:01 ~ 04:07:03 | 약 422초 | 기간 2026.11.18~12.15, 충전기 행 12,945,408 (77,056대 × 168), 충전소 행 2,193,240 (13,055곳 × 168), 관측 2,419,200 / 2,419,200초 |
| `copy_dims` | 04:08:30 ~ 04:08:52 | 22초 | 충전소 13,143곳, 충전기 77,056대 |

- **스케줄러가 04:00에 시작했고 두 태스크가 DAG로 성공했다.** 건너뛰지 않았다: 04:00에 변환 워터마크가 자정을 지나 있었다
- 집계의 안쪽: 컨테이너 시작부터 Spark의 첫 로그까지 79초(04:00:01 → 04:01:20), 준비 105.5초, 교체 2.2초. 손으로 돌렸을 때는 각각 약 80초(추정이었다), 119.4초, 5.5초였다 (6장). Spark가 뜨기 전의 80초는 이번에 로그의 시각으로 확인됐다
- **같은 날 돈 두 잡은 어긋나지 않았다.** 집계의 충전기 수와 복사한 충전기 수가 77,056대로 같다. 충전소는 복사가 88곳 많은데, 살아 있는 충전기가 없는 충전소의 수다 (전날 손으로 맞춰 본 값과 같다. 6장)
- `copy_dims`는 집계가 끝나고 87초 뒤에 시작했다. 의존이 없으므로 pool을 기다린 것이다. 집계가 끝난 뒤의 87초는 04:00대의 변환 실행이 먼저 칸을 쓴 것으로 본다 (추정. 그 실행의 시각은 보지 않았다)
- 둘 다 04:09 전에 끝나 04:30의 유지보수를 기다리게 하지 않았다 (유지보수의 시작 시각은 보지 않았다)
- 드라이버의 메모리는 재지 않았다. 상한 2g에서 실패 없이 끝났다는 것만 안다
- 하루의 값이다. 며칠을 더 본다 (12장)

속도별 집계를 넣은 뒤의 첫 자동 실행 (2026.12.21 04:00 KST, eonje-a. Airflow의 태스크 로그에서 읽었다. 이미지는 `2e97a91`, #61):

| 항목 | 값 | 앞선 값 (테이블 셋) |
|---|---|---|
| 기간 | 2026.11.23~12.20, 관측 2,419,200 / 2,419,200초 | |
| 충전기 행 | 12,934,488 (76,991대 × 168) | 12,945,408 |
| 충전소 행 | 2,194,080 (13,060곳 × 168) | 2,193,240 |
| 속도별 충전소 행 | 2,319,744 (13,808쌍 × 168) | 없었다 |
| 준비 | 136.0초 | 105.5초 |
| 교체 | **11.9초** | 2.2초 (손으로 돌렸을 때 5.5초) |
| Spark의 첫 로그 ~ 끝 | 419초 (04:01:20 → 04:08:19) | 약 343초 (04:01:20 → 04:07:03) |

- 성공했다. 04:08:19에 끝나 04:30의 유지보수 전이고 제한(30분) 안이다. 태스크의 시작 시각과 드라이버의 메모리는 보지 않았다 (상한 2g에서 실패하지 않았다는 것만 안다)
- 급속과 완속이 함께 있는 충전소는 적어도 748곳이다 (계산: 13,808 - 13,060. 출력을 모르는 충전기뿐인 충전소가 있으면 그만큼 더 많다). 약 6%로 개발 PC에서 본 비율과 같다 (6장)
- 준비가 30초 늘었다. 새 테이블 하나에 넣는 시간이다 (추정)
- **교체가 2.2초에서 11.9초가 됐다.** 개발 PC에서는 1.8초였다 (6장). 이 값은 세기, 잠금 대기, 잠근 채 한 일, 커밋의 합이라 조회가 얼마나 멈췄는지는 이 로그로 알 수 없다. 세는 테이블이 둘에서 셋이 됐고 커밋 때 지우는 옛 테이블도 셋이 됐다는 것까지만 안다. 조회의 제한이 5초이므로 잠근 시간이 그것을 넘으면 그때의 조회는 `500`이다. 구간을 나눠 남기게 고쳤다 (6장 "큰 테이블의 교체"). 다음 실행의 로그에서 본다 (12장)

구간을 나눠 남긴 뒤의 첫 자동 실행 (2026.12.22 04:00 KST, eonje-a. Airflow의 태스크 로그에서 읽었다. 이미지는 `810c75b`, #63. 잠그는 순서를 바꾸기 전이다):

| 항목 | 값 | 2026.12.21 |
|---|---|---|
| 기간 | 2026.11.24~12.21, 관측 2,419,200 / 2,419,200초 | |
| 충전기 행 | 12,939,696 (77,022대 × 168) | 12,934,488 |
| 충전소 행 | 2,195,424 (13,068곳 × 168) | 2,194,080 |
| 속도별 충전소 행 | 2,321,256 (13,817쌍 × 168) | 2,319,744 |
| 준비 | 122.5초 | 136.0초 |
| 교체 | **1.7초** | 11.9초 |
| 교체: 세기 | 1.0초 | |
| 교체: 잠금 대기 | 0.1초 (가장 긴 것 0.1초) | |
| 교체: 잠근 채 한 일 | 0.4초 | |
| 교체: 커밋 | 0.2초 (계산: 1.7 - 1.5) | |

- **조회가 영향을 받은 시간은 0.7초다** (계산: 교체 1.7초에서 세기 1.0초를 뺀 값). 조회의 제한 5초에 한참 못 미친다. 가장 긴 잠금 대기는 0.1초로 `lock_timeout`(10초)과 멀다
- **12.21의 11.9초는 다시 나오지 않았다.** 원인은 모른다. 속도별 테이블을 처음 넣은 실행 한 번뿐이고 그 실행에는 구간의 로그가 없었다. 다시 나오면 그때의 `mart replace:` 줄이 어느 구간인지를 말해 준다
- 잠그는 순서를 바꾼 뒤(#64)의 값은 다음 실행에서 본다 (12장). 봤다: 아래

잠그는 순서를 바꾼 뒤의 자동 실행 (2026.12.26 04:00 KST, eonje-a. Airflow의 태스크 로그에서 읽었다. 이미지는 `9556d54`, #66: 잠그는 순서를 충전기, 속도별, 충전소로 바꾼 #64가 들어 있다):

| 항목 | 값 | 2026.12.22 |
|---|---|---|
| 기간 | 2026.11.28~12.25, 관측 2,419,200 / 2,419,200초 | |
| 충전기 행 | 12,986,064 (77,298대 × 168) | 12,939,696 |
| 충전소 행 | 2,203,656 (13,117곳 × 168) | 2,195,424 |
| 속도별 충전소 행 | 2,329,320 (13,865쌍 × 168) | 2,321,256 |
| 준비 | 125.7초 | 122.5초 |
| 교체 | **6.7초** | 1.7초 |
| 교체: 세기 | **5.8초** | 1.0초 |
| 교체: 잠금 대기 | 0.1초 (가장 긴 것 0.1초) | 0.1초 |
| 교체: 잠근 채 한 일 | 0.5초 | 0.4초 |
| 교체: 커밋 | 0.3초 (계산: 6.7 - 6.4) | 0.2초 |
| Spark의 첫 로그 ~ 끝 | 407초 (04:01:20 → 04:08:07) | |

- **잠그는 순서를 바꾼 뒤에도 잠금 대기와 잠근 채 한 일은 그대로다** (0.1초와 0.5초). 조회가 영향을 받은 시간은 0.9초다 (계산: 교체 6.7초에서 세기 5.8초를 뺀 값). 12.22에는 0.7초였다
- **순서를 바꾼 효과는 이 실행으로 알 수 없다.** 바꾼 까닭은 가장 많이 읽히는 충전소 테이블을 쥔 채 다른 잠금을 기다리지 않게 하려는 것인데, 04:00에는 막는 조회가 없어 전에도 뒤에도 대기가 0.1초다. 나빠지지 않았다는 것까지만 안다
- **늘어난 것은 세기 하나다** (1.0초 → 5.8초). 행의 수는 0.4% 늘었을 뿐이다. 세기는 잠그기 전에 새 테이블의 행을 `count(*)`로 세는 단계라 조회를 막지 않는다. 교체의 전체 시간만 보면 1.7초가 6.7초가 된 것으로 보인다: 전체 시간으로 조회의 영향을 가늠하지 않는다
- **12.21의 11.9초도 세기였을 수 있다** (추정). 그 실행에는 구간의 로그가 없어 확인할 수 없다. 구간을 나눈 뒤 흔들린 것이 본 것은 세기뿐이다 (두 번의 실행에서 1.0초와 5.8초)
- 세기가 왜 흔들리는지는 모른다 (12장). 방금 써 넣은 1,300만 행의 테이블을 처음 읽는 것이라 캐시나 같은 시각의 다른 일에 따라 달라진다고 보지만 재지 않았다

태스크:

1. `agg_occupancy` (S) — `core.fact_session` + 차원의 현재 버전 → `mart.agg_occupancy_hourly`·`agg_station_hourly`·`agg_station_speed_hourly`. 어제까지의 최근 N주를 통째로 다시 계산한다. **변환 워터마크(`derive_transitions`·`upsert_sessions` 중 이른 쪽)가 어제의 끝을 지난 뒤에만 돈다.** 아직 변환되지 않은 구간을 "비어 있음"으로 세지 않기 위해서다. 조건에 맞지 않으면 실패가 아니라 건너뛴다 (6장 "집계 잡의 규칙")
2. `copy_dims` (S) — 서빙 지역의 충전소·충전기 정보를 `mart.station`·`mart.charger`로 복사 (잡 `copy-dims`, 6장 "`copy-dims` 규칙")
3. `agg_abnormal` (S) — `mart.agg_abnormal` 갱신. 기준이 "3일 이상 지속"이라 하루 한 번으로 충분하다
4. `quality_metrics` (S) — 결측 구간, 불일치 비율, 미지 코드 수, 페이징 드리프트 → `ops.quality_metrics`

"볼 수 있었던 시간"은 완료된 변경분 run이 있는 10분 구간으로 판정한다 (2026.12.09 결정, 6장 "집계 규칙"). 구현은 집계 잡 PR이다.

### `lake_maintenance_daily` (1일 1회, 04:30 KST 무렵)

Iceberg는 커밋마다 스냅샷을 하나 만들고, 스냅샷은 그때의 파일 목록을 잡고 있다. 스냅샷을 지우지 않으면 다시 쓰여서 더는 읽지 않는 파일도 디스크에 남는다. 이 DAG가 그것을 치운다. 순서가 중요하다.

1. `compact` (S) — `rewrite_data_files`로 작은 파일 합치기
   - 대상: `stg.obs_status`, `core.evt_transition`. 붙이기만 하는 테이블이라 10분마다 작은 파일이 하나씩 쌓인다
   - **어제까지의 날짜 파티션만** 합친다. 오늘 파티션은 변환이 계속 쓰고 있어서 건드리지 않는다
   - `core.fact_session`과 차원은 합치지 않는다. 쓸 때마다 그 날짜의 파일을 통째로 다시 써서(copy-on-write) 작은 파일이 쌓이지 않는다
   - 합친 직후에는 용량이 줄지 않는다. 합치기 전의 파일을 이전 스냅샷이 잡고 있어서다. 2번이 지나야 줄어든다
2. `expire` (S) — `expire_snapshots`로 오래된 스냅샷 정리
   - 대상: 테이블 6개 전부
   - 보존 기간 3일(`EONJE_ICEBERG_SNAPSHOT_RETENTION_DAYS=3`), 그리고 최근 10개는 항상 남긴다(`retain_last => 10`, 코드 상수). **둘 다에 해당해야 지워진다**: 3일보다 오래됐고 최근 10개에도 들지 않는 스냅샷만 지운다
   - 지운 스냅샷만 잡고 있던 파일이 이때 함께 지워진다
3. `remove_orphans` (S) — `remove_orphan_files`로 어느 스냅샷에도 없는 파일 정리
   - 대부분은 옛 `metadata.json`이다. Iceberg는 커밋마다 하나씩 쓰고 최근 100개만 추적해서, 그보다 오래된 것은 어느 스냅샷에도 속하지 않는다. 실패한 쓰기와 재시도가 남긴 파일도 여기서 지워진다 (8.2의 PoC, 세션 잡의 운영 첫 실행)
   - 기본값(3일보다 오래된 파일)으로 쓴다. 쓰는 중인 파일을 지우지 않게 하는 여유다
   - 지우지 않고 목록만 보는 옵션(`dry_run`)을 둔다. **운영 첫 실행은 이 옵션으로 돌려 목록을 본 뒤에 실제로 지운다**

변환 태스크와 같은 pool `spark`(1칸)를 써서 겹치지 않게 한다. 유지보수가 도는 동안 변환은 기다렸다가 워터마크부터 이어서 처리한다.

**구현 (2026.12.07).**

- 프로시저 호출은 `storage/lake/maintenance.py`의 `compact`·`expire`·`remove_orphans`다. 어느 테이블에 무엇을 할지는 잡(`cli/jobs/lake_maintenance.py`)이 정한다
- 잡은 넷이다: `lake-compact`, `lake-expire`, `lake-remove-orphans`, 그리고 지우지 않고 목록만 보는 `lake-list-orphans`. DAG는 앞의 셋을 순서대로 돌리고, 목록 보기는 손으로만 돌린다 (`make lake-list-orphans`)
- "오늘"과 "지금"은 다른 잡처럼 `run_after`에서 구한다. 합치기는 `run_after`의 KST 날짜보다 앞선 파티션이 대상이고, 만료의 기준 시각은 `run_after`에서 보존 기간을 뺀 값이다. 기준 시각은 시간대를 붙여 넘긴다. 붙이지 않으면 Spark 세션의 시간대로 읽힌다
- 워터마크도 advisory lock도 쓰지 않는다. 세 작업 모두 다시 돌려도 결과가 같다
- 합치기에는 옵션을 넘기지 않는다. Iceberg 기본값이 파일이 5개 이상 모인 묶음만 다시 쓰므로, 이미 합친 날짜는 건너뛴다 (테스트로 확인: 바로 다시 부르면 다시 쓴 파일 0, 스냅샷도 늘지 않는다)
- `expire` 태스크는 `compact`가 실패해도 돈다(`trigger_rule="all_done"`). 세션의 옛 버전을 지우는 일은 합치기와 무관하다. `remove_orphans`는 `expire`가 성공해야 돈다
- 개발 PC에서 넷 다 돌렸다. 합친 파일 0(날짜마다 파일이 적다), 지운 스냅샷 0(3일이 안 됐다), 고아 파일 0. SeaweedFS에서 호출이 오류 없이 끝나는 것까지 본 것이고, 실제로 합치고 지우는 양은 운영 첫 실행에서 본다
- 고아 파일 잡은 지운(또는 찾은) 파일을 테이블 폴더의 어느 쪽에 있었는지로 세어 로그에 남긴다(`metadata=`, `data=`, `other=`). 운영 첫 실행에서 개수만 남아 무엇이 지워졌는지 추론해야 했다. `data`가 0이 아니면 들여다본다

**운영 첫 실행 (2026.12.07 22:27 KST, DAG를 켜자 그날 04:30 회차가 돌았다).** 세 태스크 합쳐 4분 30초.

| 태스크 | 걸린 시간 | 결과 |
|---|---|---|
| `compact` | 1분 20초 | 관측 1,903개 → 14개, 전이 736개 → 6개 |
| `expire` | 1분 51초 | 스냅샷 만료: 관측 1,531개, 전이 355개, 충전소·충전기 차원 각 18개. 세션과 날짜 차원은 0 |
| `remove_orphans` | 1분 4초 | 관측 1,641개, 전이 464개 삭제. 나머지 테이블은 0 |

- 관측과 전이에서 `expire`가 지운 데이터 파일은 0이다. 합치기 전 파일을 최근 3일의 스냅샷이 아직 잡고 있다. 3일 뒤 실행에서 지워진다
- 세션은 만료된 것이 없다. 스냅샷이 전부 12월 6일 이후에 생겼다. 디스크가 실제로 주는 것은 12월 9~10일 실행부터다 (12장)
- **`remove_orphans`가 지운 2,105개는 예상에 없던 것이다.** 실패한 쓰기가 남긴 파일만 생각해 0에 가까울 것으로 봤다. 지워진 것은 옛 `metadata.json`으로 판단한다. 개수가 맞는다: 관측은 만료된 스냅샷 1,531개에 두 기준 시각의 차이(18시간, 커밋 약 108개)를 더한 1,639개와 2개 차이, 전이는 355 + 108 = 463개와 1개 차이다. 커밋이 100개가 안 되는 차원과 3일이 안 된 세션은 0이었다. 경로를 직접 본 것은 아니다. 당시 잡은 개수만 남겼다
- 다음 날 테이블 6개를 전부 읽어 확인했다 (2026.12.08). 지금 테이블과 남아 있는 가장 오래된 스냅샷 양쪽에서 모든 데이터 파일이 읽혔고, 읽은 행 수가 메타데이터의 행 수와 같았다 (관측 92,522,101행, 전이 31,872,232행, 세션 14,004,132행). 추적 중인 메타데이터 파일은 관측·전이·세션 모두 101개였다
- 배운 것: 지우는 작업은 운영에서 목록(`make lake-list-orphans`)부터 본다. 첫 실행 전에 목록을 봤다면 경로로 바로 알 수 있었다

**왜 3일인가 (운영 측정, 2026.12.07).** 세션 테이블이 디스크를 가장 빨리 쓴다.

| 테이블 | 스냅샷 | 지금 읽는 파일 | 스냅샷이 잡고 있는 파일 | 하루 증가 |
|---|---|---|---|---|
| `stg.obs_status` | 2,065 | 2,065개 (평균 0.55MB) | 같음 | 약 145개, 41MB |
| `core.evt_transition` | 885 | 931개 | 같음 | 약 145개, 6MB |
| `core.fact_session` | — | 38개, 148MB | 1,394개, 4,938MB | 약 2.5GB |
| 차원 | 28 | 2개 | 56개 | 마스터 run마다 |

- 세션은 10분마다 파일 4~6개(14~21MB)를 다시 쓴다. 다시 쓰기 전의 파일이 전부 남아 하루에 약 2.5GB씩 는다. 그대로 두면 디스크(466GB)가 몇 달 안에 찬다
- 3일을 남기면 옛 버전은 약 7.5GB에서 멈춘다. 잘못된 변환을 알아채고 그 전 상태를 들여다보기에 3일이면 된다. 원본이 따로 있어서 더 오래된 상태는 원본에서 다시 만든다 (2.2)
- 관측과 전이는 용량보다 파일 수가 문제다. 파일이 날짜마다 약 145개라 읽을 때 파일을 여는 비용이 쌓인다

**세션 쓰기 방식은 copy-on-write로 둔다.** 평소 회차가 38초로 돌고, 옛 버전은 이 DAG가 치우므로 용량이 한정된다. `merge-on-read`는 바뀐 행만 쓰지만 지운 행 목록 파일이 쌓여 그것을 합치는 작업이 하나 더 필요하고, 읽을 때마다 그 목록을 적용해야 한다.

**프로시저 동작 (이미지의 Iceberg 1.12에서 직접 확인, 2026.12.07).** 문서 대신 임시 Spark 테스트로 확인했다. 로컬 파일 카탈로그에서 한 것이라 SeaweedFS에서의 동작은 운영 첫 실행에서 본다.

- `rewrite_data_files(table, where, options)`: `where => "d < DATE '2026-12-06'"` 꼴의 날짜 조건이 듣는다. 조건에 든 날짜는 파일 6개가 1개가 됐고 조건 밖의 날짜는 그대로였다. 행은 바뀌지 않는다. `replace` 스냅샷이 하나 생긴다
- `expire_snapshots(table, older_than, retain_last)`: `older_than`을 3일 전으로 주면 `retain_last => 1`이어도 아무것도 지우지 않았다. `older_than`을 지금으로 주면 `retain_last`개만 남았다
- `remove_orphan_files(table, older_than, dry_run)`: 기본값으로 5일 된 파일만 잡고 방금 만든 파일은 잡지 않았다. `dry_run => true`는 목록만 돌려준다. `older_than`이 24시간 안쪽이면 거절한다
- 테이블 이름은 카탈로그까지 붙여 넘긴다(`table => 'lake.core.fact_session'`). `'core.fact_session'`처럼 빼면 결과는 같지만, Iceberg가 `core`를 카탈로그로 먼저 찾다가 실패해서 호출마다 `Failed to load catalog` 경고와 스택 트레이스 90줄이 찍힌다 (개발 PC 실행에서 확인)

### 예측 (9단계, 10장)
- `ml_train_weekly` — 피처 생성(S) → 학습(`eonje-ml`, `docker_url`=B) → 모델 파일 SeaweedFS 저장, 운영 버전 Postgres 기록
- `ml_infer_hourly` — 운영 버전 모델로 배치 추론 → 예측 테이블

재실행 규칙: 원본은 완료된 run을 다시 받지 않고, 중간 실패한 run만 run 폴더를 비우고 다시 받는다 (6장). `stg.obs_status`와 `core.evt_transition`은 키 충돌 시 무시. 세션은 `MERGE`. 집계는 구간 단위 삭제 후 재계산. 변환·집계의 백필은 Airflow 없이 `eonje.cli`를 직접 호출해도 같은 결과. 수집은 지난 구간을 받을 수 없어 백필이 없다.

## 8. 인프라·운영

### 8.1 노드

미니PC 한 대(A)로 시작하고, 부족 신호가 보이면 한 대(B)를 추가한다. 서비스 배치는 고정이고, 노드 추가는 Spark worker를 붙이고 보조 역할을 옮기는 것뿐이다.

| 노드 | 역할 | 올라가는 것 |
|---|---|---|
| A (상시) | 수집·저장·지휘·서빙 | Airflow, Postgres, SeaweedFS, 수집 태스크, eonje-backend, eonje-web, cloudflared, **Spark master(고정)**, Spark worker(B 전까지), Spark 드라이버(job마다 뜨는 태스크 컨테이너) |
| B (추가 시) | 계산·감시·보관 | **Spark worker**, **모니터링**(Prometheus·Grafana·Loki·알림), **로컬 백업**(원본 버킷 동기화, `pg_dump`), **모델 학습**(Spark가 아닌 무거운 태스크) |

노드 A 사양: AMD Ryzen 3 4300U (Zen 2, 4코어 4스레드), LPDDR4 16GB(온보드, 증설 불가), M.2 SSD 512GB, 유선 1GbE. Ubuntu Server 26.04 LTS, Docker(로그 로테이션 10m×3), 스왑 8GB(swappiness 10), SSH 키 로그인만, 공유기 DHCP 예약으로 고정 내부 IP. B는 필요해지는 시점의 가격으로 고른다 (로컬 백업을 받으니 SSD 512GB 이상).

메모리 배분 (16GB):
- A (B 전): OS·Docker 1~1.5, Airflow 2~2.5, Postgres 1.5~2, SeaweedFS·API·cloudflared ~1, collector ~0.3, Spark master 0.5 + worker 데몬 0.7 + executor 3~4 + 드라이버 1 → 피크 12.5~14GB. 메모리는 증설할 수 없으므로 부족하면 B 추가로 해결
- B: OS·Docker 1, 모니터링 1.5~2, worker 데몬 ~1, 나머지를 executor에. 모델 학습은 Spark 큰 배치와 시간대를 겹치지 않게 스케줄

**postgres의 `/dev/shm` (2026.12.14).** compose의 postgres에 `shm_size: 256m`을 둔다. Docker의 기본값은 64MB다.
- **원인**: 손으로 돌린 `VACUUM`은 인덱스가 둘 이상이면 인덱스를 병렬로 정리하고, 그때 `maintenance_work_mem`(기본 64MB)만큼을 `/dev/shm`에 잡는다 (`dynamic_shared_memory_type = posix`). 잡으려는 크기(67,128,704바이트 = 64MB + 19,840바이트)가 `/dev/shm` 전체보다 커서 `could not resize shared memory segment ... No space left on device`로 끝난다. 디스크와는 상관없다
- 확인한 것 (개발 PC에서 측정. Postgres 16.13, `agg_occupancy_hourly` 모양의 테이블 12,768,840행을 모두 지운 뒤 `VACUUM`. `/dev/shm` 사용량은 0.3초마다 `df`로 읽었다):

  | | 64MB (고치기 전) | 256MB (고친 뒤) |
  |---|---|---|
  | `VACUUM` | 실패, 1.0초 | 성공, 43.5초 |
  | `/dev/shm`을 가장 많이 쓴 때 | 1.0MB (잡기 전에 실패) | 65.2MB |
  | `VACUUM (PARALLEL 0)` | 성공, 36.6초 | 재지 않음 (앞의 `VACUUM`이 이미 치웠다) |

- **병렬을 끄면(`PARALLEL 0`) 64MB에서도 된다.** 원인이 병렬 정리라는 것이 여기서 확인된다. 자동 `VACUUM`은 병렬로 돌지 않는다고 알고 있어서 날마다 도는 자동 정리는 이 오류를 내지 않을 것으로 본다 (자동 정리가 이 테이블에서 도는 것을 보지는 못했다)
- 256MB로 정한 이유: 병렬 `VACUUM` 하나(65MB)와 병렬 쿼리 몇 개가 함께 들어가야 한다. 병렬 쿼리의 해시 조인도 여기를 쓰는데 얼마나 쓰는지는 재지 않았다. 이 값은 상한이라 쓴 만큼만 메모리를 차지하고, 위 배분의 Postgres 몫(1.5~2GB) 안이다. **`maintenance_work_mem`을 올리면 이 값도 그보다 크게 올린다**
- **고친 이유는 속도가 아니라 실패를 없애는 것이다.** 이 측정에서 병렬 정리(43.5초)는 병렬을 끈 것(36.6초)보다 빠르지 않았다. 한 번씩 잰 값이라 차이에 뜻을 두지는 않는다
- Postgres의 설정(`maintenance_work_mem`, 병렬 작업자 수)은 기본값 그대로 뒀다. 병렬 정리를 끄는 것(`max_parallel_maintenance_workers = 0`)으로도 이 오류는 사라지지만 고르지 않았다: 병렬 쿼리가 쓰는 `/dev/shm`은 그대로 64MB로 남고, Postgres의 기본 동작을 바꾸는 설정을 하나 더 들고 가게 된다
- **이 설정을 바꾸면 postgres 컨테이너가 새로 만들어진다.** 개발 PC에서 `make up`으로 다시 만드는 동안 0.2초마다 접속해 보니 1.4~1.8초 동안 접속이 되지 않았다 (84번 중 5번 실패. 측정). 다른 컨테이너는 다시 만들어지지 않았다. 운영에서는 배포 스크립트가 돌고 있는 태스크를 기다리기 전에 postgres부터 올리므로 (8.3), 그 순간 돌던 태스크와 Airflow가 접속을 잃는다. 10분마다 도는 수집과 변환이 걸릴 가능성이 가장 높고, 재시도(수집 2회, 변환 1회, 1분 간격)로 넘어갈 것으로 본다. 하루 한 번 도는 것도 같다: 마스터 수집은 배포하지 않는 시간대(KST 03:05~03:35)라 겹치지 않지만, Iceberg 유지보수(`lake_maintenance_daily`, KST 04:30)는 그 밖이라 이때 배포하면 카탈로그 접속을 잃는다 (재시도 1회, 5분 간격)
- 운영에 배포한 결과 (#47, 2026.12.14 KST 20:16~20:21. 배포 뒤 노드 A에서 조회): `/dev/shm`이 256MB다. postgres와 Airflow가 다시 떴고, 10분마다의 수집은 19:40부터 20:30까지 한 번도 빠지지 않았다 (`api_call_log`에 회차마다 호출 2회, 성공 2회. 재시도로 호출이 더 찍힌 회차도 없다). 변환은 다시 뜨기 전의 20:15 회차와 뒤의 20:25 회차가 모두 2분 안에 끝났다 (`transform_watermark`의 갱신 시각). **접속이 몇 초 끊겼는지는 운영에서 재지 않았다**

**B 추가 신호** (처음부터 Spark 태스크 소요 시간·메모리를 기록한다): 10분 변환 소요 시간이 계속 늘어 주기를 위협, Spark pool 대기가 잦음, A의 메모리·스왑 사용이 상시 높음. 구현 단계가 아니라 측정으로 결정한다.

### 8.2 Spark 실행

- **운영은 처음부터 standalone 클러스터, client 모드.** PySpark는 standalone에서 cluster 모드를 지원하지 않는다. 개발 PC도 같은 클러스터 구성이고, `local[*]`은 테스트·빠른 확인용
- 역할: master = 클러스터 자원 관리자(상시, 하나). 드라이버 = 앱 하나의 지휘자(job마다 생성·소멸, 우리 태스크 컨테이너). worker = executor를 띄우는 노드 데몬. executor = 앱에 배정된 계산 프로세스, 드라이버와 직접 통신
- master는 A에 고정. 앱마다 `spark.cores.max`·`spark.executor.memory`로 자원을 나눈다
- **네트워크 (2026.11.03 결정): A 단독일 때는 compose 기본 네트워크(bridge).** master·worker·드라이버가 모두 `eonje_default`에 붙고, `EONJE_SPARK_MASTER=spark://spark-master:7077`, Postgres·SeaweedFS도 collector와 같은 서비스 이름으로 접근. executor가 드라이버에 직접 접속하므로 `spark.driver.host` = 드라이버 컨테이너 IP(`storage/lake/spark.py`가 구함, 컨테이너 hostname은 다른 컨테이너에서 이름으로 찾지 못할 수 있음), `spark.driver.bindAddress=0.0.0.0`
  - host 모드를 처음부터 쓰지 않는 이유: Docker Desktop(Windows)에서 host 네트워크가 제대로 동작하지 않아 드라이버 ↔ executor 연결을 운영에서 처음 검증하게 되고, 호스트에 드라이버·executor·UI 포트가 열린다. B는 측정으로 결정하므로(8.1) 그 전까지는 collector와 같은 방식으로 통일한다
- A 단독일 때 (`compose.node-a.yaml`): `spark-master`(UI 8090. Airflow api-server의 8080과 겹치지 않게, Airflow UI와 같은 `AIRFLOW_BIND` 주소에만 바인드: 운영은 Tailscale IP, 개발 PC는 127.0.0.1)와 `spark-worker`(코어 2, executor용 메모리 4g, worker UI는 호스트에 열지 않음). 데몬 힙은 각 512m, 컨테이너 `mem_limit`은 master 768m·worker 5g. 셔플·스필(`SPARK_LOCAL_DIRS`)과 worker 작업 폴더는 `spark-work` 볼륨(RAM이 아닌 디스크). 작업 폴더에는 앱마다 executor 로그가 남고 기본으로 지워지지 않으므로, worker 정리를 켜서 끝난 앱의 폴더를 3일 뒤 지운다(`spark.worker.cleanup.enabled`, `appDataTtl=259200`, 검사 주기 30분). 앱은 이 4g 안에서 `spark.executor.memory`를 요청한다(오버헤드를 감안해 3g 정도). Spark 앱은 pool 슬롯 1. scheduler는 Spark에 의존하지 않는다(Spark가 내려가도 수집은 돈다)
- B 추가 시: B의 executor는 A의 bridge 안 드라이버에 닿을 수 없으므로 Spark 쪽만 host 모드로 전환한다. 바뀌는 것은 spark 서비스와 Spark 태스크의 `network_mode`, `EONJE_SPARK_MASTER=spark://<A 주소>:7077`, `spark.driver.host` = A의 랜 IP, Postgres·SeaweedFS 주소(호스트 포트). 코드 구조는 그대로. B에 worker를 붙이고, 이후 A의 worker를 줄이거나 내린다(미결)
- 이미지(`docker/tasks/spark`, 빌드 컨텍스트는 레포 루트): `python:3.11-slim-trixie` + Java 21 + eonje를 `uv sync --extra spark`로 설치(`pyspark` 4.1.3은 `pyproject.toml`의 `spark` extra, collector 이미지에는 없음). pip pyspark에 master·worker 실행 파일까지 들어 있어 드라이버·master·worker가 이미지 하나를 쓴다(드라이버는 `eonje <job>`, master·worker는 entrypoint를 `spark-class`로). jar는 빌드 때 Maven에서 받아 sha1로 확인하고 pyspark의 `jars/`에 넣는다(실행 중 내려받지 않음). 의존성 → jar → eonje 코드 순서로 층을 쌓아 코드만 바뀌면 jar 층은 캐시를 쓴다
  - `iceberg-spark-runtime-4.1_2.13` 1.12.0, `iceberg-aws-bundle` 1.12.0 (Iceberg 테이블은 S3FileIO)
  - `hadoop-aws` 3.4.2 (Spark 4.1.3의 Hadoop과 같은 버전. 원본 Parquet을 `s3a://`로 읽음, 고아 파일 목록)
  - AWS SDK v2는 **Iceberg 번들의 것 한 벌(2.54.17)**만 둔다. hadoop-aws가 추가로 요구하는 `s3-transfer-manager`, `apache-client`만 같은 버전으로 더한다. Hadoop용 SDK 전체 번들(2.29.x)을 따로 넣으면 같은 클래스가 두 버전으로 섞인다
  - Postgres JDBC 42.7.13 (JDBC 카탈로그)
- Iceberg 카탈로그 설정(`spark.sql.catalog.lake.*`)은 `storage/lake/spark.py`가 설정값으로 주입한다. PoC로 확인한 필수 값: `catalog-impl=JdbcCatalog`, `jdbc.schema-version=V1`(1.12는 없으면 거부), `io-impl=S3FileIO`, `s3.endpoint`, `s3.path-style-access=true`, 키 이름은 `s3.access-key-id`·`s3.secret-access-key`(짧은 이름은 조용히 무시됨), `client.region`(아무 값이나, SDK가 요구). Hadoop 쪽은 `fs.s3a.*`(endpoint, path style, endpoint가 `https`일 때만 SSL, Simple 자격 증명)와 `fs.s3.impl=S3AFileSystem`(Iceberg의 `s3://` 경로를 Hadoop이 다룰 때). JDBC 비밀번호는 URL에 넣지 않고 `jdbc.password`로 따로 넘긴다. 설정 계산(`spark_conf`)은 순수 함수라 키 이름을 단위 테스트로 지킨다
- **카탈로그 스키마 `iceberg`는 Alembic 마이그레이션이 만들고**, 그 안의 테이블(`iceberg_tables`, `iceberg_namespace_properties`)은 Iceberg가 처음 연결될 때 만든다. Alembic은 `env.py`의 `include_name`으로 이 스키마를 비교 대상에서 뺀다
  - **`eonje` DB 전체에 `iceberg_tables`는 하나만 있어야 한다.** JDBC 카탈로그는 장부 테이블이 있는지 스키마를 지정하지 않고 확인해서, 다른 스키마(예: PoC의 `iceberg_poc`)에 같은 이름이 있으면 만들지 않고 넘어간 뒤 `iceberg` 스키마에서 찾지 못해 실패한다 (2026.11.05 개발 DB에서 확인, `iceberg_poc` 삭제로 해결). 테스트용 카탈로그가 필요하면 다른 DB에 둔다
- **`spark-check` 잡**: 드라이버 → master → executor 계산(`range` 후 파티션을 나눠 count)과 카탈로그 조회(`SHOW NAMESPACES IN lake`)만 하고 쓰지 않는다. 개발 PC는 `make spark-check`, 운영은 배포 마지막 단계(8.3). 실패하면 Spark 쪽 인프라(네트워크, jar, 카탈로그 설정) 문제다. 원본 `s3a://` 읽기는 원본을 읽는 첫 변환 잡이 검증한다
- **`MERGE`의 소스는 대상 테이블을 참조하지 않게 한다 (2026.11.12).** 차원 변경분은 대상 테이블을 읽어 만든 DataFrame이다. 이것을 그대로 임시 뷰로 등록해 `MERGE`의 소스로 쓰면 Spark 4.1.3 + Iceberg 1.12에서 실행 계획을 세우지 못한다 (`No plan for TableReference ... lake.core.dim_charger`. 4.1의 임시 뷰가 테이블 참조를 남겨 두는 동작과 `MERGE` 내부 서브쿼리가 맞물린 것으로 추정). `storage/lake/dims.py`의 `merge_changes`는 `localCheckpoint()`로 변경분을 먼저 계산해 고정한 뒤 뷰로 등록한다. 변경분은 한 번만 계산되고, 닫은·연 행 수도 고정된 결과에서 센다
- **Spark 테스트 (`tests/spark`, `spark` 마커).** 레포를 마운트해 `eonje-spark` 이미지 안의 Java·pyspark로 돌린다 (`make test-spark`, 개발 PC에 Java 불필요. pytest와 pytest-xdist는 볼륨 `eonje-pytest`에 한 번 설치). 워커 여러 개로 나눠 돈다 (`SPARK_TEST_WORKERS`, 기본 2, CI는 러너의 코어 수). 워커마다 Spark와 Iceberg 임시 폴더가 따로라 같은 테이블 이름을 써도 섞이지 않는다. 테스트 하나가 0.7초쯤이고 고르게 퍼져 있어(2026.12.07: 545개 391초, 느린 30개가 22%) 몇 개를 고쳐서는 줄지 않았고, 개발 PC에서는 워커 4개로 159초가 됐다. CI 러너(가상 코어 4개)에서는 워커 4개로 551개가 289초였다. 같은 방식의 예전 속도로 치면 364초쯤이라 약 20% 줄어든 데 그쳤다. Spark 하나가 코어를 하나보다 많이 써서 워커들이 서로 다투는 것으로 보고 워커를 2개로 줄여 봤는데 393초로 오히려 느려졌다. 그래서 CI는 코어 수만큼(4개) 띄운다. 워커 수를 바꿀 때는 추론하지 말고 재 본다. 테스트를 러너 여러 대에 나누면(폴더별 잡) 더 줄지만 설정이 복잡해져 하지 않았다. 워커만 늘리면 JVM의 백그라운드 스레드가 코어를 두고 다퉈 효과가 없어서 JIT를 가벼운 단계까지만 쓰고 GC를 한 스레드로 돌린다 (`tests/spark/conftest.py`). 코드 생성이나 AQE를 끄면 더 빨라지지만 운영과 다른 실행 경로를 타게 돼 쓰지 않는다. 세션은 `local[1]`, 시간대 `Asia/Seoul`, Iceberg는 임시 폴더의 hadoop 카탈로그 `lake`(운영의 JDBC 카탈로그·S3와 무관). `load_dims` 흐름은 원본 읽기와 워터마크 갱신을 주입받아 S3·Postgres 없이 여기서 테스트한다. CI는 spark 이미지 잡에서 같은 명령을 돌린다 (8.3)
- **SeaweedFS + Iceberg 호환성 PoC (2026.11.03, #15의 `scripts/poc/iceberg_seaweedfs.py`, 이후 삭제): 11/11 통과.** 테이블 생성(KST 날짜 파티션), `MERGE` 키 충돌 무시와 재실행 멱등, 날짜 리터럴로 범위를 건 `MERGE`, 행을 갱신하는 `MERGE`, 동시 커밋 2개(JDBC 카탈로그가 한쪽을 거절 → Iceberg가 재시도해 둘 다 반영, 로그로 확인), 시간 여행, `rewrite_data_files`, `expire_snapshots`, 고아 파일 정리, 원본 Parquet `s3a://` 읽기, PyIceberg → DuckDB 읽기. Postgres 스키마로 전환하지 않는다
  - 고아 파일 정리: `CALL remove_orphan_files`는 24시간보다 최근 파일을 대상으로 삼지 못한다(동시 쓰기 중인 파일을 지우지 않게 하는 안전장치). 운영은 기본값(3일 이전)으로 쓴다. PoC에서는 심어 둔 파일 외에 4개가 더 지워졌다: 재시도된 동시 커밋 같은 실패한 쓰기가 남긴 파일로 보이며, 정리 작업이 실제로 필요하다는 근거다
- 노드 간 통신 (B 추가 후): B → A는 SeaweedFS S3 8333, Postgres 5432, Spark master 7077, 모니터링 수집 대상. A → B는 Docker 데몬(학습 태스크, SSH 방식 권장), 드라이버 ↔ executor 포트. 전부 집 내부망·Tailscale에서만, 필요하면 `spark.authenticate`

### 8.3 배포 (CI/CD)

**서버에 코드를 두지 않는다.** 노드에는 실행 명세와 비밀값, 데이터만 있다. 정확히는 "사람이 서버에서 코드를 관리하지 않는다"는 뜻이다: `git pull`·`pip install`을 하지 않는다. 태스크 코드는 이미지에 들어 있고, DAG는 GitDagBundle이 Airflow 볼륨에 받아 두지만 그 버전은 CD가 옮기는 `deploy` ref가 정한다

```
/home/deploy/eonje/            # 배포 전용 사용자 deploy (docker 그룹, 비밀번호 잠금, 키 로그인만)
  .env                         # 서비스 키·비밀번호. 서버에서 사람이 직접 관리 (chmod 600)
  image.env                    # EONJE_IMAGE_TAG=<sha>. CD가 성공한 배포만 기록
  image.env.prev               # 직전 성공 sha (롤백용)
  infra/compose.node-a.yaml    # CD가 배포마다 덮어씀
  infra/compose.node-a.prod.yaml  # 운영 덮어쓰기 (GitDagBundle)
  infra/postgres/init.sh       # compose configs가 참조
+ docker 볼륨                   # Postgres·SeaweedFS·Airflow 로그
```

배치를 개발 PC와 같게 둔 이유: compose가 `../.env`(scheduler `env_file`)와 `../dags`를 상대 경로로 쓴다. 운영에서 `dags/`는 빈 폴더이고 DAG는 GitDagBundle로 온다.

- 코드는 이미지에, DAG는 Git에, 설정 파일(`init.sh` 등)은 compose `configs:`에 넣는다
- **CI** (PR): ruff, mypy, pytest, collector 이미지 스모크(`--help`, `alembic heads`), Spark 이미지 스모크(`--help`에 잡 목록, `spark-class` Master 실행)와 그 이미지 안에서 Spark 테스트(`make test-spark`), Airflow 이미지 빌드 + DAG 무결성 검사(`docker/airflow/check_dags.py`: DB 없이 모든 DAG를 import하고 규칙·`DockerOperator._private_environment` 확인), DB 테스트(compose의 Postgres), backend 검사(`make backend-check`)와 backend 이미지 스모크(컨테이너를 띄워 `/healthz` 요청, 키 없이는 `--check-config`가 실패하는지, 배포가 쓰는 `manage.py ensure_schema`·`migrate` 명령이 이미지 안에서 불리는지. 마지막 것은 DB 없이 `help`로 본다: 명령이 이미지에서 빠졌거나 `manage.py`가 돌지 않으면 실패한다. 2026.12.14). PR에서만 새 push가 진행 중인 실행을 취소한다 (main 실행은 배포 도중 끊기지 않게)
- **바뀐 파일에 따라 job을 고른다** (`changes` job, `dorny/paths-filter`): Python 검사는 `.py`·의존성이 바뀔 때, collector 이미지는 `eonje/`·마이그레이션·Dockerfile, Airflow 이미지는 `dags/`·`docker/airflow/`, DB 테스트는 `eonje/`·`tests/`·`infra/`가 바뀔 때만, backend 검사와 이미지는 `backend/`·`docker/backend/`·`Makefile`, 그리고 backend 검사가 띄우는 Postgres의 정의(`infra/compose.node-a.yaml`·`infra/postgres/`)가 바뀔 때만. backend 이미지 잡은 다른 이미지 잡처럼 배포가 있는 main 실행에서도 돈다 (2026.12.14): `publish`가 이 이미지를 올리는데, PR에서 만든 빌드 캐시는 main에서 읽히지 않는다 (GitHub 캐시의 범위 규칙으로 알고 있다. 측정하지 않았다). #44의 main 실행에서 49초였다 (스모크 포함, 잡의 시작·종료 시각에서 계산). backend 검사(테스트)는 PR에서만 돈다. backend 검사는 `db` 잡처럼 compose의 Postgres를 띄우고 `make backend-migrate`를 돌린 뒤 `make backend-check`를 돈다: `init.sh`가 방금 만든 DB에서 스키마 만들기와 마이그레이션이 처음부터 되는지를 여기서 본다 (2026.12.09). 건너뛴 job은 통과로 친다. `ci.yml`이 바뀌면 전부 돈다
- **테스트는 PR에서만 돈다** (2026.12.07). main에 올라갈 때는 Python 검사·DB 테스트·Spark 테스트를 건너뛰고 이미지 빌드, 스모크 테스트, DAG 무결성 검사만 한 뒤 푸시·배포한다. 같은 테스트가 PR과 main에서 두 번 돌던 것을 줄였다. 전제는 main에 PR(squash merge)로만 들어간다는 것이다. main에 직접 push하면 검사 없이 배포되므로 하지 않는다. PR 브랜치가 최신 main을 따라가지 않은 채 머지되면 합쳐진 결과는 테스트된 적이 없는 코드가 된다. 혼자 PR을 하나씩 올리는 동안은 감수한다
- **배포할 것이 없으면 배포하지 않는다**: main push가 `eonje/`·`dags/`·`docker/tasks/`·`docker/airflow/`·backend 이미지에 들어가는 파일·`docker/backend/`·`infra/`·의존성·`deploy.yml`을 건드릴 때만 이미지를 전부 빌드해 푸시하고 배포한다. backend 쪽은 배포가 마트 마이그레이션을 적용하게 되면서 넣었다 (2026.12.14. 그전에는 backend 이미지를 PR에서만 빌드했다). `backend/` 전체가 아니라 Dockerfile이 복사하는 것만 나열한다 (`manage.py`, `config/`, `mart/`, `pyproject.toml`, `uv.lock`): 처음에는 폴더 전체를 넣어 `backend/tests/`만 고친 머지도 배포를 일으켰고, 리뷰에서 발견했다. 새 Django 앱을 넣으면 Dockerfile의 `COPY`와 함께 이 필터에도 더한다. 빠뜨려도 그 마이그레이션은 다음 배포에서 적용된다. 웹도 같다 (2026.12.29, 9장 "웹을 운영에 띄우기"): 웹 이미지에 들어가는 파일과 `docker/web/`이 바뀌면 배포한다. `web/tests/`만 고친 머지는 배포하지 않는다 (`web/.dockerignore`가 이미지에서 빼는 것이다). 그전에는 `web/`을 넣지 않았다: 웹 이미지를 PR에서만 빌드했다. 문서·테스트만 바뀐 머지는 검사만 돌고 끝난다 (배포마다 Airflow 컨테이너가 새 sha로 다시 만들어지므로 불필요한 재시작을 줄인다). 배포 job은 `publish` 성공만 본다. 조건이 없으면 기본 `success()`가 skipped된 조상 job(예: `.py` 변경이 없어 건너뛴 `check`) 때문에 배포를 건너뛴다 (2026.11.05 #18에서 발견, 그 배포는 수동 실행)
- **이미지 푸시** (main, CI 전부 통과 후): `ghcr.io/jungyu333/eonje-collector`·`eonje-airflow`·`eonje-spark`·`eonje-backend`·`eonje-web`을 `<sha>`와 `main` 태그로 (`eonje-backend`는 2026.12.14부터, `eonje-web`은 2026.12.29부터). 배포는 항상 sha로 고른다. 워크플로 기본 권한은 `contents: read`, 푸시 잡만 `packages: write`. 패키지는 서버가 인증 없이 pull하도록 public이어야 한다. 공개 레포에서 워크플로가 처음 푸시한 패키지는 레포를 따라 public으로 생성된다(`eonje-spark`에서 확인, 2026.11.05). private으로 생기면 Package settings에서 public으로 바꾼다
- **CD** (`.github/workflows/deploy.yml`, CI가 이미지 푸시 뒤 호출. 수동 실행도 가능):
  1. sha 형식을 확인하고, 그 sha를 체크아웃한 뒤 이미지가 GHCR에 있는지 확인. **필요한 이미지는 그 sha의 compose 파일로 정한다**: `backend-migrate` 서비스가 있을 때만 `eonje-backend`를 요구하고 (2026.12.14. 이유는 아래 롤백), `web` 서비스에 `profiles`가 없을 때만 `eonje-web`을 요구한다 (2026.12.29. 프로필 아래에 있던 sha에는 그 이미지가 없다)
  2. 러너가 Tailscale 임시 노드(`tag:ci`, OAuth 클라이언트)로 tailnet에 접속. ACL은 `tag:ci → eonje-a:22`만 허용하고, 저장할 때마다 정책 테스트로 확인한다
  3. `deploy` 계정으로 compose 파일 두 개, `init.sh`, 배포 스크립트를 `scp`
  4. 서버에 복사한 `infra/deploy/node-a.sh <sha>`를 ssh로 실행(표준입력으로 흘려 넣지 않음: `docker compose run`이 남은 스크립트를 먹는다): **`.env`에 `DJANGO_SECRET_KEY`가 있는지 확인**(아래) → 모든 이미지 pull(collector 포함, `--profile tools`) → **backend 설정 확인**(`manage.py check`. 2026.12.16, 9장 "운영에 띄우려고 바꾼 것") → Postgres·SeaweedFS 기동 → **실행 중인 태스크 컨테이너 대기**(Airflow가 띄운 eonje 이미지 컨테이너, 최대 5분. 마이그레이션과 Airflow 재시작이 수집 중인 태스크를 끊지 않게) → `migrate`(Alembic) → **`backend-migrate`**(마트: `ensure_schema` 다음 Django `migrate`. 아래) → 원본·웨어하우스 버킷 확인(둘 다 "만들었음" 또는 "이미 있음"이어야 통과) → `up -d --wait`(헬스체크 대기. backend도 여기서 뜬다) → **`ensure-iceberg-tables`**(Iceberg 테이블 생성·컬럼 추가. Spark 클러스터가 떠 있어야 하므로 `up` 뒤) → **`spark-check`**(둘 다 `timeout 300`. worker가 없으면 executor를 기다리며 멈추므로). 실패하면 그 자리에서 멈추고 `image.env`는 직전 성공 sha를 유지하며 `deploy` 브랜치도 옮기지 않는다. 컨테이너는 이미 새 이미지로 떠 있지만 수집은 Spark와 무관해서 계속 돈다
  5. 성공하면 `deploy` 브랜치를 `<sha>`로 force 이동 → GitDagBundle이 새 DAG를 가져감 (`refresh_interval` 60초)
- **마트 마이그레이션도 배포가 적용한다** (2026.12.14). compose의 `backend-migrate` 서비스(`tools` 프로필, `eonje-backend` 이미지)가 `manage.py ensure_schema`와 `manage.py migrate`를 차례로 돌린다. 규칙:
  - **Alembic 다음, 전체 기동 앞에 둔다.** 두 마이그레이션은 스키마가 달라(`public`과 `mart`) 서로 기대지 않는다. 저장소를 준비하는 단계를 한곳에 모으려고 붙여 두었다. 태스크 대기 뒤라서 돌고 있는 마트 잡을 끊지 않는다
  - **실패하면 배포를 멈춘다.** Alembic과 같다: `image.env`는 직전 성공 sha를 유지하고 `deploy` 브랜치도 옮기지 않는다. 이때 Alembic은 이미 적용된 채로 남는다. 마이그레이션을 되돌리지 않는다는 규칙(아래 롤백)이 둘 모두에 적용된다
  - **비밀 키는 맨 앞에서 본다.** Django 설정은 `DJANGO_SECRET_KEY` 없이는 로드되지 않아 `migrate`도 돌지 않는다 (9장). 이것을 마이그레이션 단계에서야 알면 이미지를 받고 Alembic까지 적용한 뒤에 멈춘다. 그래서 스크립트가 무엇이든 하기 전에 `.env`에 그 줄이 있고 값이 비어 있지 않은지 본다. 값은 출력하지 않는다. compose에서 `${VAR:?}`로 걸지 않는 이유는 9장에 있다 (개발 PC의 모든 compose 명령이 키를 요구하게 된다)
  - 서비스(`backend`)는 전체 기동에서 함께 뜬다 (2026.12.16에 프로필 `backend`를 뺐다. 9장). 그 전에는 프로필 아래에 두어 띄우지 않았다
  - **첫 배포** (#44, 2026.12.14 KST 08:27. 아래 값은 모두 배포 로그에서 읽었다): `schema ready: mart`, `Applying mart.0001_initial... OK`, `Applying mart.0002_charger_speed... OK`. 뒤 단계(버킷, 전체 기동, Iceberg 테이블, Spark 확인)도 평소처럼 끝났고 `deploy` 브랜치가 옮겨졌다. `eonje-backend` 패키지는 public으로 생겼다 (서버가 로그인 없이 받았다). 키 확인도 통과했다
  - **배포 시간은 늘지 않았다.** 이미지 하나를 더 받고 컨테이너를 한 번 더 띄우니 늘 것이라고 예상했는데, 배포 잡 전체가 122초로 직전 배포(#41, 147초)보다 짧았다 (잡의 시작·종료 시각에서 계산). 더해진 몫은 backend 이미지 받기 약 4초와 마트 마이그레이션 단계 약 3초다 (로그의 시각 차이에서 계산. 마이그레이션 둘을 처음 적용한 값이고, 적용할 것이 없는 날은 더 짧을 것이다). 배포 시간은 그날 새로 받는 이미지의 양이 정한다. 단계 하나를 더할 때 몇 초를 걱정할 일이 아니다
  - 운영 DB를 직접 열어 테이블을 보지는 않았다. `mart`에 생겼다는 것은 위 로그에서 읽은 것이다
- **DAG 배포는 GitDagBundle**(`compose.node-a.prod.yaml`: `repo_url` 공개 레포, `tracking_ref=deploy`, `subdir=dags`, 연결·토큰 없음). `main`을 추적하지 않는 이유: 머지 직후 이미지가 아직 없을 때 새 DAG가 새 job을 부르면 실패한다. CD가 배포 성공 후 브랜치를 옮겨 순서를 보장한다. 운영에서도 DAG는 멈춘 상태로 등록되므로, 첫 배포 후 사람이 한 번 켜야 수집이 시작된다
- 시크릿 (GitHub Actions): `TS_OAUTH_CLIENT_ID`, `TS_OAUTH_SECRET`, `DEPLOY_SSH_KEY`(배포 전용 키, 서버 `authorized_keys`에서 `from="100.64.0.0/10"`과 포워딩 금지로 제한), `DEPLOY_KNOWN_HOSTS`(eonje-a 호스트 키, Tailscale 주소 기준)
- 롤백: Actions 탭에서 deploy 워크플로를 sha(`~/eonje/image.env.prev`의 값)로 수동 실행. 이미지와 DAG가 함께 되돌아간다. 마이그레이션은 되돌리지 않으므로, 스키마를 바꾸는 변경은 이전 코드와도 호환되게 만든다
  - **롤백 때 도는 워크플로 파일은 main의 것이고, 서버에서 도는 compose 파일과 스크립트만 그 sha의 것이다.** 그래서 워크플로가 요구하는 이미지 목록을 고정해 두면, 목록에 이미지가 더해지기 전의 sha는 전부 "이미지가 없다"로 막힌다. `eonje-backend`를 더할 때 이것을 놓쳐서, 처음에는 "옛 sha로 되돌려도 된다"고만 적었다 (서버 쪽만 본 것이다). 워크플로를 고치다 알았고, 이미지 확인을 체크아웃 뒤로 옮겨 그 sha의 compose 파일을 보게 했다. 이미지를 더하는 다음 변경도 같은 방식으로 한다
  - **서비스가 프로필 아래에 있던 sha로 되돌리면 그 컨테이너는 새 이미지로 계속 돈다.** 프로필이 걸린 서비스는 `up`의 대상도 아니고 `--remove-orphans`가 지우는 것도 아니다. `backend`(2026.12.16 전의 sha)와 `web`(2026.12.29 전의 sha)이 그렇다. 화면이 문제여서 되돌린 것이라면 노드에서 그 컨테이너를 직접 내린다
  - `eonje-backend`를 올리기 전의 sha(2026.12.14 이전)로 되돌려도 된다: 그 sha의 compose 파일과 스크립트에는 `backend-migrate` 단계가 없다. `mart`의 테이블은 남지만 옛 코드는 그 스키마를 보지 않는다. 이전 main의 compose 파일에 `backend-migrate`가 없어 확인에서 빠지는 것까지는 봤고, 실제 롤백은 해 보지 않았다
  - 롤백은 순서가 정방향과 반대가 된다: 옛 Airflow 이미지가 먼저 뜨고 `deploy` 브랜치는 배포가 끝난 뒤에 옮겨지므로, 그사이 새 DAG가 옛 이미지에서 import된다. 그래서 `eonje_airflow`는 추가만 한다(이름을 지우거나 바꾸지 않는다)
  - **`eonje_airflow`가 없던 sha(`feat/fetch-master` 머지 이전)로 되돌릴 때는 `deploy` 브랜치를 먼저 그 sha로 옮긴 뒤**(`git push --force origin <sha>:refs/heads/deploy`) deploy 워크플로를 실행한다. 옛 DAG는 새 이미지에서도 돈다
- 배포 시간대: KST 03:05~03:35(`ev_master_daily`)에는 머지·배포하지 않는다 (7장)
- 배포는 한 번에 하나씩 순서대로 돈다 (`concurrency: deploy-node-a`, 취소 없음)
- self-hosted runner는 쓰지 않는다 (public 레포)

### 8.4 공개와 접근

- 공유기 포트포워딩 없음. 외부에서 들어오는 포트는 0개
- 공개: Cloudflare Tunnel. `cloudflared`가 Cloudflare로 나가는 연결을 열어 두고, 요청은 그 터널로 `eonje-web`에 전달한다 (웹은 A의 컨테이너다, 9장. 2026.12.11). API는 같은 도메인의 `/v1`로 `eonje-backend`에 보낸다. DNS·HTTPS·기본 DDoS 방어·정적 캐시는 Cloudflare(무료 플랜). 도메인은 서비스 공개(8단계) 때 구입
- 관리: Tailscale. SSH, Airflow·Spark·SeaweedFS UI·Grafana는 tailnet 안에서만. 서버 노드는 키 만료를 끈다
- SSH: 키 로그인만 (비밀번호·root 로그인 차단)

### 8.5 백업·모니터링·복구

- 원본은 가공 없이 영구 보존. 어떤 정제 결과도 원본에서 재생성 가능
- 백업 대상은 원본 버킷과 Postgres. DW(`eonje-warehouse` 버킷)는 원본에서 다시 만들 수 있어 오프사이트 대상이 아니다. Iceberg는 카탈로그(Postgres)와 버킷이 같은 시점이어야 맞으므로, 복구 시 DW는 원본에서 재생성하는 것을 기본으로 한다
  - `pg_dump`는 `--exclude-schema=iceberg`로 카탈로그를 빼고 뜬다. 함께 뜨면 버킷 없이 복구했을 때 카탈로그가 없는 메타데이터 파일을 가리킨다
  - 복구 순서: Postgres 복원 → `eonje-warehouse` 버킷 비우기(남은 데이터·메타데이터 파일은 새 카탈로그에서 고아가 된다) → `ensure-iceberg-tables`로 빈 테이블 생성 → **한 트랜잭션으로 변환 워터마크 초기화 + `ops.charger_state` 비우기** → 원본 전체를 순서대로 변환 (백필). 덤프 시점의 `charger_state`를 남겨 두면 처음부터 다시 만드는 전이가 그 상태와 비교돼 어긋난다. 백필이 끝나면 `charger_state`는 마지막 run까지 반영된 상태가 되고, 10분 변환이 그대로 이어 쓴다
- 로컬 백업 (B): A의 원본 버킷을 B로 동기화(`weed filer.sync` 또는 rclone), `pg_dump`를 B에 일 단위 저장 — 빠른 복구용
- 오프사이트 백업: 원본 Parquet·`pg_dump`를 R2 또는 B2로 — 재해 대비. 노드가 A 하나뿐인 동안에도 오프사이트는 처음부터
- 복구 절차를 문서화하고 한 번은 실제로 연습한다
- 모니터링 (B): Prometheus(A·B 노드, Postgres·Airflow·Spark 지표) + Grafana + Loki(컨테이너 로그). 수집 중단·한도 근접·결측·디스크·메모리 알림을 B에서 발송 → A가 죽어도 알림이 나간다. B 전에는 텔레그램 알림만
- 홈서버 운영: UPS, BIOS 정전 후 자동 켜짐, 보안 업데이트 자동 설치

### 8.6 Kubernetes를 쓰지 않는 이유

compose로 시작하고 B 추가 시 k3s를 다시 검토한다 (2026.10.22 결정).
- 서비스 배치가 고정이고 계산 분배는 Spark standalone이 하므로 노드별 compose로 충분하다
- 처음부터 k3s는 메모리(A 16GB 고정), 인프라 선행 시간, Spark 설계 변경(standalone → spark-operator) 비용이 크다
- 검토 조건: 노드 간 서비스 이동·자동 failover(공유 스토리지 전제), 노드 셋 이상, PySpark cluster 모드, k8s 운영 경험 자체가 목표가 될 때. 옮기면 k3s + spark-operator
- 지금 구조(코드는 이미지, 설정은 선언 파일, DAG는 Git, 서버에는 compose와 `.env`만)는 k3s로 옮겨도 그대로 이어진다 — compose가 매니페스트로, `.env`가 Secret·ConfigMap으로

### 8.7 용량과 설정

- 용량 추정: 변경분 10분당 ~14k행 × 144 ≈ 200만 행/일(관측). Parquet 압축 시 수십 MB/일. 관측·팩트는 Iceberg(날짜 파티션)에 쌓여 Postgres 크기와 무관하고, Postgres에는 마트·현재 상태·운영 테이블만 남는다
- 설정값 (`EONJE_` 접두 환경변수, `config.py`): `EONJE_API_DAILY_LIMIT=1000`, `EONJE_STATUS_INTERVAL_MIN=10`, `EONJE_STATUS_PERIOD_MIN=10`, `EONJE_SERVE_ZCODES=["11"]`, `EONJE_PAGE_SIZE=9999`, `EONJE_RAW_BUCKET=eonje-raw`, `EONJE_WAREHOUSE_BUCKET=eonje-warehouse`, `EONJE_ICEBERG_SNAPSHOT_RETENTION_DAYS=3`(스냅샷 보존 기간, 7장 `lake_maintenance_daily`), `EONJE_COLLECT_TIMEOUT_MIN=5`(상태 변경분 수집 태스크의 `execution_timeout`. 1페이지 최악 30초 × 3회 + 백오프를 넘게), `EONJE_MASTER_TIMEOUT_MIN=20`(마스터 수집 태스크의 `execution_timeout`. 이 둘은 변환 잡도 읽어서, 지연 허용치에 더해 run의 완료가 확정되는 시간을 계산한다, 7장), `EONJE_FETCH_MAX_LAG_MIN`, `EONJE_MASTER_MAX_LAG_MIN=60`, `EONJE_MASTER_MIN_ROW_RATIO=0.9`(마스터 run의 행 수가 현재 충전기 수의 이 비율보다 적으면 차원에 반영하지 않는다, 7장), `EONJE_DIM_DATE_FIRST_YEAR=2026`(날짜 차원이 시작하는 해), `EONJE_HOLIDAY_API_BASE_URL`(특일 정보 API, 4장), `EONJE_MART_SCHEMA=mart`(마트 테이블이 있는 스키마. Django가 테이블을 만드는 곳과 같아야 한다, 6장), `EONJE_MART_LOCK_TIMEOUT_SEC=10`(마트 교체가 테이블 잠금을 기다리는 최대 시간. 10초는 근거 없이 고른 출발값이다, 6장), `EONJE_FAST_CHARGER_MIN_KW=40`(이 출력 이상이면 급속, 6장 "`copy-dims` 규칙"), `EONJE_SPARK_MASTER`, `EONJE_IMAGE_TAG`. Iceberg JDBC 카탈로그는 `EONJE_DATABASE_URL`의 `eonje` DB를 쓰고 스키마 이름(`iceberg`)과 Spark 카탈로그 이름(`lake`)은 코드 상수
- 시크릿: 서비스 키는 노드 `.env` → 태스크 컨테이너 환경변수로 주입. 레포에 넣지 않음

## 9. 서빙 (초안)

**Django + Django REST framework** (2026.12.08 확정). 초안은 FastAPI였다. 바꾼 이유:
- 공개해서 계속 운영하고, 계정·관심 충전소·알림처럼 사용자에 묶이는 기능이 이어진다 (요구사항 2·3단계). 사용자·로그인·권한이 기본으로 있다
- 운영 화면(요구사항 4.9)을 관리 화면으로 바로 쓴다. 수집 기록·워터마크·충전기 상태를 읽기 전용으로 올린다
- 1단계 API만 보면 FastAPI가 가볍다. 집계 테이블을 읽는 조회 몇 개가 전부다. 그 차이보다 위의 둘이 크다고 봤다

경계:
- **Django가 주인인 것**: 마트 테이블(6장), 나중의 계정·관심 충전소·알림 요청. 모델과 마이그레이션이 `backend/`에 있다
- **읽기만 하는 것**: 파이프라인 테이블. Django에서는 관리하지 않는 모델(`managed = False`)로 본다. 스키마는 SQLAlchemy·Alembic이 정한다
- **`eonje/`와 `backend/`는 서로 import하지 않는다.** 둘은 Postgres 테이블로만 만난다. `eonje/`가 Airflow를 모르는 것과 같은 규칙이다
- 감수하는 것: 마이그레이션 도구가 둘이 된다. 스키마를 나눌 때 Django의 방식에 맞춰야 한다 (12장)

**폴더와 이미지 이름은 `backend`다** (2026.12.09). 처음에는 `api/`·`eonje-api`였다. 이 레포에서 "API"는 이미 EvCharger API를 가리키고(`EONJE_API_SERVICE_KEY`, `api_call_log`), Django가 맡는 일이 조회 API만이 아니다(관리 화면, 마트 모델, 로그인). 밖에서 보는 주소의 `/v1/`은 그대로다.

골격의 규칙 (2026.12.09):
- **설정은 `backend/config/settings.py`에서만 읽는다.** 환경 변수 접두사는 `DJANGO_`다 (`DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`). `EONJE_API_`는 EvCharger API 설정이 쓰고 있어 피했다. `DJANGO_SECRET_KEY`가 비어 있으면 시작할 때 멈춘다. `DJANGO_DEBUG`를 켠 개발 환경만 예외다 (고정된 개발용 키로 돈다)
  - 읽는 도구는 `eonje/config.py`와 같은 pydantic-settings다 (`Env` 클래스). 알 수 없는 값(`DJANGO_DEBUG=maybe`)은 꺼짐으로 넘어가지 않고 시작할 때 멈춘다. 빈 값은 없는 것으로 본다
  - 레포 루트의 `.env`도 읽는다. 개발 PC에서 `manage.py`를 바로 돌릴 때 값을 따로 넘기지 않아도 된다. 이미지에는 그 파일이 없어 환경 변수만 쓴다. `Env`를 직접 만드는 테스트는 `Env(_env_file=None)`으로 만들어 이 파일을 읽지 않는다. `config.settings`를 import하는 나머지(mypy, `manage.py check`, 뷰 테스트)는 개발 PC에서 이 파일을 읽는다. 그래서 파일에 틀린 값이 있으면 개발 PC의 `make backend-check`만 멈추고, 파일이 없는 CI에서는 재현되지 않는다
  - `127.0.0.1`은 `DJANGO_ALLOWED_HOSTS`에 없어도 항상 받는다. 컨테이너 헬스체크가 그 주소로 묻기 때문이다. 목록에 공개 도메인만 넣어도 헬스체크가 400으로 실패하지 않는다 (리뷰에서 발견, 2026.12.09)
  - `DJANGO_ALLOWED_HOSTS`는 JSON 목록이다 (`["localhost","127.0.0.1"]`, `EONJE_SERVE_ZCODES`와 같은 표기). 디버그가 꺼진 서버는 목록에 없는 Host에 400을 주므로 비워 두면 `/healthz`도 400이다. compose의 기본값은 `["localhost","127.0.0.1","backend"]`다
- **앱은 `mart` 하나다** (마트 테이블의 모델·마이그레이션, 스키마를 만드는 명령). `auth`·`admin`처럼 Django가 가져오는 테이블이 필요한 앱은 아직 넣지 않았다. 골격 때는 DB를 아예 쓰지 않았고, 마트 테이블 PR에서 붙였다 (아래 "DB 접속과 마트 스키마")
- **`GET /healthz`는 DB에 묻지 않고 200을 준다.** Postgres가 내려가 있어도 컨테이너는 healthy다. compose 헬스체크와 CI의 이미지 확인이 쓴다
- **포트는 8000이다.** 컨테이너 안에서 gunicorn이 `0.0.0.0:8000`에 붙고, 호스트에는 `${BACKEND_BIND:-127.0.0.1}:8000`으로 연다 (운영은 Tailscale IP, Airflow UI와 같은 방식). 공개 트래픽과 Next 서버는 compose 네트워크 안에서 `http://backend:8000`으로 붙는다. 호스트 포트를 거치지 않는다
- **조회 API가 생길 때까지는 운영에 띄우지 않았다.** compose 서비스를 프로필 `backend` 아래에 두어 운영의 `up`이 건드리지 않게 했고, 이미지는 GHCR에 올려 (2026.12.14) 마트 마이그레이션에만 썼다 (8.3). 프로필은 상세 조회를 만든 PR에서 뺐다 (2026.12.16, 아래 "운영에 띄우려고 바꾼 것"). compose에서 `DJANGO_SECRET_KEY`를 필수(`${VAR:?}`)로 걸지 않는다: 값이 없는 PC의 모든 compose 명령이 멈춘다
- 이미지의 빌드 컨텍스트는 `backend/`다. `eonje/`가 이미지에 들어갈 수 없으므로 서로 import하지 않는 규칙이 구조로 지켜진다
- 검사는 `backend/`의 환경(`backend/.venv`)에서 따로 돈다: `make backend-check` (ruff, mypy strict + django-stubs, `manage.py check`, 모델과 마이그레이션의 일치(`makemigrations --check`), pytest). 테스트가 DB를 쓰므로 Postgres가 떠 있어야 한다 (`make up`). 검사가 설정을 읽으므로 make 타깃이 검사용 키를 넣는다. 루트의 `make check`는 `eonje`만 본다 (ruff만 `backend/`의 파일도 본다)

골격에서 확인한 것 (2026.12.09, 개발 PC에서 측정):
- 이미지 `eonje-backend`는 364MB다. 안에는 `.venv`·`config/`·`manage.py`만 있고 `eonje`는 import되지 않는다
- 프로필 없이 도는 `up`은 backend를 띄우지 않고, 프로필 없는 `down`은 떠 있는 backend를 내리지 않는다 (backend 서비스 하나만 둔 compose 파일로 확인). 그래서 `make backend-up`·`make backend-down`을 따로 두었다. 2026.12.16에 프로필을 뺀 뒤로는 `make up`·`make down`이 backend도 다룬다
- 비밀 키와 `DJANGO_DEBUG`가 둘 다 비어 있으면 컨테이너는 끝나지 않고 재시작을 되풀이한다 (gunicorn이 `Worker failed to boot`로 끝나고 `restart: unless-stopped`가 다시 띄운다). `up --wait`는 `unhealthy`로 끝나고 이유는 컨테이너 로그에 있다
- gunicorn에 `--check-config`를 주면 키가 없을 때 종료 코드 1, 있을 때 0이다. CI의 이미지 확인이 이것으로 "키 없이는 뜨지 않는다"를 본다
- GitHub Actions의 backend 잡은 #38에서 처음 돌아 둘 다 통과했다 (로그에서 읽음): `backend-check` 12초, `backend-image` 33초. Postgres를 띄우고 마이그레이션과 DB 테스트를 돌리게 된 #39에서는 26초와 45초다 (로그에서 읽음)

DB 접속과 마트 스키마 (2026.12.09 결정, 6장 "마트만 `mart` 스키마에 둔다"):
- **Django의 접속은 `search_path`가 `mart,public`이다.** Django가 만드는 테이블은 전부 앞의 `mart`에 생긴다 (`django_migrations` 포함). 뒤의 `public`은 파이프라인 테이블을 읽기 전용 모델로 보기 위한 것이다. 모델에는 스키마 이름을 적지 않는다
- **`mart` 스키마는 backend가 만든다.** 관리 명령 `ensure_schema`(`CREATE SCHEMA IF NOT EXISTS`)를 `migrate` 앞에 돌린다. 스키마가 없으면 Postgres는 오류 없이 `search_path`의 다음 스키마(`public`)에 테이블을 만들기 때문에 순서가 중요하다. Alembic으로 만들지 않은 것은 backend의 스키마가 `eonje/` 쪽 마이그레이션에 기대지 않게 하려는 것이다
- **DB 주소는 `EONJE_DATABASE_URL`을 같이 읽는다.** 계정과 DB가 같으므로 주소를 한 곳에만 둔다. `DJANGO_` 접두사 규칙의 유일한 예외다
- **테스트는 임시 스키마에서 돈다.** 세션마다 `eonje` DB 안에 `test_<무작위>` 스키마를 만들어 마이그레이션을 적용하고 끝나면 지운다. `tests/db`의 하네스와 같은 방식이다. Django 기본 방식(테스트용 DB를 새로 만든다)을 쓰지 않는 것은 `eonje` 역할에 DB를 만들 권한이 없어서다 (개발 DB에서 확인: `rolcreatedb = false`). 권한을 주려면 `init.sh`를 고치고 이미 있는 DB마다 손으로 바꿔야 한다
  - 테스트 중의 `search_path`는 임시 스키마 하나뿐이다. `public`을 넣지 않아 개발 DB의 실제 데이터가 테스트에 보이지 않는다
- **운영 DB에는 배포가 적용한다** (2026.12.14). 배포 스크립트가 Alembic 다음에 `ensure_schema`와 `migrate`를 돌린다. 순서와 실패했을 때의 규칙은 8.3에 있다. 운영 `.env`의 `DJANGO_SECRET_KEY`는 서버에서 사람이 넣는다 (`openssl rand -hex 32`. 저장소에도 대화에도 남기지 않는다). 개발 PC에서는 지금처럼 `make backend-migrate`다
  - **모델을 바꾼 PR은 머지하면 운영 스키마가 바뀐다.** 그래서 마트 마이그레이션도 이전 이미지와 호환되게 만든다: 컬럼을 지우거나 이름을 바꾸는 변경은 쓰는 쪽(`eonje/`의 마트 잡, API)을 먼저 옮긴 뒤에 한다
  - 큰 테이블의 구조를 바꾸는 마이그레이션은 배포 중에 잠금을 오래 잡을 수 있다. 집계 테이블이 커진 뒤에 그런 변경이 필요해지면 방법을 따로 정한다
- **설정 오류는 입력값을 찍지 않는다** (`hide_input_in_errors`, 2026.12.14). 키를 비우고 `backend-migrate`를 돌렸더니 오류에 `input_value={'EONJE_DATABASE_URL': 'p...42@postgres:5432/eonje'}`가 찍혔다: pydantic이 입력을 줄여 보여 주는데 줄인 결과에 DB 비밀번호의 끝 글자가 남는다. 배포 로그는 공개 저장소의 Actions에 남으므로 막았다. 고친 뒤 같은 실행의 출력에 DB 주소가 없는 것을 봤다 (맥, `eonje-backend:dev`)
  - 테스트(`test_settings.py`)가 이 옵션을 지킨다: 옵션을 빼면 실패한다
  - `DJANGO_ALLOWED_HOSTS`의 형식 오류는 이 옵션과 무관하다. 검증 전 단계에서 다른 예외(`SettingsError`)가 나고, 그 메시지에는 원래 입력값이 없다. 닿지 않을까 걱정해 테스트를 넣었는데 반대였다. 그 테스트는 라이브러리의 지금 동작을 확인할 뿐이다
- 운영과 같은 경로를 개발 PC에서 돌려 봤다 (`make backend-migrate-image`, 2026.12.14, 맥): `schema ready: mart`와 `No migrations to apply.`, 종료 코드 0. 이미 적용된 DB라서 경로가 도는 것만 보여 준다. 키를 비우면 `DJANGO_SECRET_KEY is empty`로 멈추고 `migrate`는 돌지 않는다. 빈 DB에서 처음부터 만들어지는 것은 CI의 backend 검사(`make backend-migrate`, 이미지가 아닌 소스)가 보고, 이미지 경로로는 운영의 첫 배포가 처음이었다: 스키마와 마이그레이션 둘이 적용됐다 (8.3)
- 배포 스크립트의 키 확인은 "줄이 있고 값이 비어 있지 않다"만 본다. 따옴표로 감싼 값은 통과하고 빈 따옴표는 막는다 (샘플 일곱 줄로 확인). 값이 맞는지는 보지 않는다
- 나중에 넣을 `auth`·`admin` 테이블도 같은 접속이면 `mart`에 생긴다. 계정 기능(2단계)에서 접속을 하나 더 두어 나눌지 정한다 (12장)

마트 테이블에서 확인한 것 (2026.12.09):
- **스키마가 없으면 테이블이 조용히 `public`에 생긴다** (임시 Postgres에서 실행해 확인. 역할은 `init.sh`처럼 DB 생성 권한 없이 만들었다). `migrate`만 돌리면 `public.django_migrations`와 모델 테이블이 생기고 오류가 없다. `ensure_schema`를 먼저 돌리면 전부 `mart`에 생긴다
- 개발 DB에 적용한 결과 (개발 PC에서 조회): `mart`에 `station`, `charger`, `agg_occupancy_hourly`, `agg_station_hourly`, `django_migrations` 다섯이 있고 `public`에는 Django가 만든 테이블이 없다
- **테스트 하네스가 실수를 잡았다.** `conftest.py`에서 `search_path`를 임시 스키마로 바꾸는 한 줄이 빠진 채로 쓰였는데, 테스트는 오류 없이 개발 DB의 `mart`에서 돌았다. "현재 스키마가 `test_`로 시작하고 `search_path`에 `public`이 없다"를 보는 테스트가 실패해서 알았다. 마이그레이션이 없던 때라 남은 테이블은 없었다. 이 테스트(`test_ensure_schema.py`)는 하네스를 지키는 것이므로 지우지 않는다
- 테스트 뒤 개발 DB에 `test_` 스키마가 남지 않고 `mart.station`은 0행이다 (조회해서 확인). 테스트는 56개다 (`make backend-check`의 출력, 0.3초쯤)
- **이미지에 앱 폴더를 복사해야 한다.** Dockerfile이 `manage.py`와 `config/`만 복사하고 있어서, 설정에 `mart` 앱을 넣은 뒤의 이미지는 `ModuleNotFoundError: No module named 'mart'`로 뜨지 못했다 (개발 PC에서 빌드해 확인). 앱을 더할 때마다 `COPY` 한 줄이 따라간다. 고친 이미지는 385MB다 (psycopg가 더해졌다)
- **compose의 backend 서비스에 DB 주소를 넘겨야 한다.** 설정의 기본 주소는 개발 PC용(`localhost`)이라, compose가 `EONJE_DATABASE_URL`을 넘기지 않으면 컨테이너는 오류 없이 뜨고 자기 안의 `localhost`에 붙으려 한다. `/healthz`는 DB에 묻지 않아 헬스체크로는 드러나지 않고, DB를 쓰는 명령에서 처음 `Connection refused`로 끝난다 (리뷰에서 발견, 이미지에서 재현). 다른 서비스와 같은 주소(`@postgres:5432`)를 넘기도록 고친 뒤 컨테이너 안에서 `showmigrations`가 `[X] 0001_initial`을 보여 준다 (개발 PC에서 확인)
- 모델을 바꾸고 마이그레이션을 빠뜨리면 `makemigrations --check --dry-run`이 종료 코드 1로 끝나고 파일은 만들지 않는다 (임시 복사본에서 컬럼을 하나 더해 확인). `make backend-check`에 넣었다
- **새 마이그레이션은 `ruff format`을 먼저 돌린다.** Django가 만든 파일은 한 줄이 190~382자인데, `make format`은 검사를 먼저 하므로 줄 길이(E501)에서 멈추고 포맷까지 가지 못한다 (예상하지 못했고 실행해서 알았다). `uv run ruff format backend/mart/migrations` 뒤에 `make format`을 돌리면 통과한다
- Django는 문자 기본 키에 `LIKE` 검색용 인덱스를 하나 더 만든다 (`station_stat_id_…_like`). 그대로 둔다

API의 기반: 로그와 오류 응답 (2026.12.15 결정. 조회 API보다 먼저 만든다, 11장 6번). 조회 API의 PR이 조회만 다루게 하려는 것이다.

먼저 만드는 이유는 지금 설정 그대로 뷰를 불러 보고 확인했다 (2026.12.15, 개발 PC. 예외를 던지는 뷰와 DRF 뷰를 임시 URL에 걸고 `DJANGO_DEBUG=0`으로 호출):
- **500의 원인이 로그에 남지 않는다.** 뷰가 `RuntimeError`를 던지면 응답은 500인데 표준 출력과 표준 오류에 아무것도 찍히지 않았다. `LOGGING` 설정이 없으면 Django의 기본값이 쓰이고, 기본값은 디버그가 꺼져 있을 때 콘솔에 찍지 않는다. 운영 컨테이너에는 gunicorn 접근 로그의 `500` 한 줄만 남는다
- **DRF 뷰는 지금 하나도 돌지 않는다.** `{"ok": true}`만 돌려주는 뷰도 500이었다. 원인은 `Model class django.contrib.contenttypes.models.ContentType ... isn't in an application in INSTALLED_APPS`다: DRF의 기본 인증 설정이 `auth` 앱에 기대는데 그 앱을 넣지 않았다 (위 "앱은 `mart` 하나다"). 위의 문제 때문에 이 원인도 로그에는 없었고, 예외를 밖으로 내보내게 해서야 보였다
- 없는 주소의 404와 처리되지 않은 예외의 500은 HTML이다 (`<h1>Not Found</h1>`, `<h1>Server Error (500)</h1>`). 허용하지 않는 Host의 400도 HTML이다

규칙:
- **로그는 표준 출력으로 한 줄씩 쓴다** (시각, 레벨, 로거 이름, 메시지). 파일에 쓰지 않는다. 로그를 모으는 도구가 아직 없어 JSON으로 하지 않았다 (모니터링은 B, 2.3). 필요해지면 형식만 바꾼다
- 레벨은 설정이다 (`DJANGO_LOG_LEVEL`, 기본 `INFO`)
- **처리되지 않은 예외는 스택과 함께 로그에 남긴다.** DRF 뷰에서 난 것도, 그 밖에서 난 것도 같다
- 요청마다의 접근 로그는 gunicorn의 것을 쓴다 (이미 표준 출력으로 나온다). Django에서 한 번 더 찍지 않는다
- **DRF는 JSON만 주고받고 인증 클래스를 두지 않는다.** 1단계는 인증 없이 연다 (아래). 브라우저용 화면(browsable API)도 끈다. 계정 기능(2단계)에서 `auth` 앱과 함께 인증을 넣는다
- **오류 응답은 모양이 하나다.** DRF 뷰의 오류, 없는 주소의 404, 처리되지 않은 예외의 500이 모두 같다 (**모양을 바꿨다**, 2026.12.23: 아래 "응답의 틀". 여기 적힌 것은 그 전의 모양이다):
  ```json
  {"error": {"code": "not_found", "message": "Not found."}}
  ```
  - `code`는 웹이 분기하는 값이다. 바꾸면 웹이 깨지므로 한번 내보낸 값은 바꾸지 않는다
  - `message`는 개발자가 읽는 영어 한 줄이다. 화면의 문구는 웹이 `code`로 정한다 ([web-design.md](./web-design.md)의 말투 규칙)
  - 입력이 틀린 요청(400)에는 `fields`를 더한다: 어느 값이 왜 틀렸는지 (`{"zscode": ["..."]}`)
- **500의 응답에는 예외의 내용을 넣지 않는다.** `reason`은 `server_error`(2026.12.23 전에는 이 값을 담은 필드의 이름이 `code`였다. 아래 "응답의 틀"), `message`는 고정된 한 줄이다. 예외 메시지에는 SQL이나 DB 주소가 들어갈 수 있고, 응답은 공개된다. 내용은 로그에만 남긴다
- 요청 ID(요청마다 번호를 붙여 로그와 응답에 넣는 것)는 넣지 않았다. 부르는 쪽(Next)이 아직 없다. 화면을 만들 때 필요하면 넣는다
- 넣지 않은 것: 요청 수 제한, CORS, 페이지 나누기, 인증, 외부 오류 수집 서비스. 조회 API와 공개(8단계) 때 정한다

API의 기반으로 만든 것 (2026.12.15):
- `config/settings.py`: `logging_config()`가 만든 `LOGGING`, 설정 `DJANGO_LOG_LEVEL`, `REST_FRAMEWORK`. compose의 backend 서비스가 `DJANGO_LOG_LEVEL`을 넘긴다
- `config/errors.py`: 오류 본문을 만드는 `error_body`, DRF의 예외 처리기, DRF 밖의 400·403·404·500 처리기. `config/urls.py`가 처리기 넷을 건다
- **처리되지 않은 예외를 로그에 남기는 코드는 따로 없다.** Django의 `django.request` 로거가 스택과 함께 남기고 있었고, 기본 설정이 그것을 콘솔로 보내지 않았을 뿐이다. `LOGGING`에서 `django` 로거의 핸들러를 비우고 root(표준 출력)로 올리면 끝난다
- **DRF의 예외 처리기는 DRF가 모르는 예외를 잡지 않는다** (`None`을 돌려준다). 그러면 DRF가 다시 던지고 Django가 로그를 남긴 뒤 500 처리기가 답한다. DRF 안팎의 500이 같은 길을 탄다. 처리기에서 잡아 응답을 만들면 로그가 남지 않는다
- 상태 코드와 헤더는 DRF가 정한 것을 그대로 쓰고 본문만 바꾼다. `Retry-After` 같은 헤더가 남는다
- **`reason`의 값** (2026.12.23 전의 이름은 `code`다. 지금 `code`는 상태 코드의 숫자다): DRF 예외는 DRF의 코드를 쓴다 (`not_found`, `method_not_allowed`, `throttled`, `not_acceptable`, `parse_error` 등). 뷰가 코드를 직접 주면 그 값이 나간다 (`NotFound("...", code="station_not_found")`). 입력 오류는 `invalid`, 처리되지 않은 예외는 `server_error`, DRF 밖의 400·403·404는 `bad_request`·`permission_denied`·`not_found`다
- Django의 `Http404`와 `PermissionDenied`는 메시지를 고정한다 (`Not found.`, `Permission denied.`). `get_object_or_404`가 만드는 메시지에는 모델 이름이 들어 있다
- 필드와 무관한 입력 오류는 `fields`의 `non_field_errors` 아래에 둔다 (DRF의 키 이름)
- mypy가 DRF의 타입을 요구해 개발 의존성 `djangorestframework-stubs`를 더했다. 없으면 `module is installed, but missing library stubs`로 멈춘다. 이미지에는 들어가지 않는다

확인한 범위 (2026.12.15, 맥. 테스트와, 새로 빌드한 `eonje-backend:dev`를 gunicorn으로 띄워 `curl`로 호출한 것. 이미지 확인에는 예외를 던지는 뷰가 있는 임시 URL 파일을 컨테이너에 얹었다):
- **DRF 뷰가 돈다.** `{"ok": true}`를 주는 뷰가 200이다 (앞에서는 500이었다)
- DRF 뷰의 예외와 일반 뷰의 예외가 둘 다 `500 {"error": {"code": "server_error", "message": "Internal server error."}}`이고, 컨테이너의 표준 출력에 `2026-12-14T23:36:59+0000 ERROR django.request Internal Server Error: /crash`와 스택이 남았다. 예외 메시지에 넣은 가짜 DB 주소는 응답에 없고 로그에만 있었다
- 없는 주소는 `404`, 허용하지 않는 Host는 `400`이고 둘 다 같은 모양의 JSON이다
- 입력 오류는 `400`이고 `fields`에 필드별 오류가 있다. `Throttled`는 `429`에 `Retry-After`가 남는다 (테스트와 탐침)
- `DJANGO_LOG_LEVEL=info`(소문자)는 시작할 때 멈추고 오류에 입력값이 찍히지 않는다
- 테스트는 129개다 (`make backend-check`. 앞 PR에서는 75개). 오류 응답의 테스트(`test_errors.py`)는 테스트 안에서만 쓰는 URL 설정에 뷰를 걸어 부른다
- **예상하지 못한 것 하나**: `Accept: text/html`만 보내는 요청은 406이다. JSON만 주기로 했기 때문이다. 탐침에 이 헤더를 잘못 넣어 모든 호출이 406으로 나와서 알았다. 브라우저와 `curl`은 `*/*`를 함께 보내므로 영향이 없다
- **모양이 다른 오류 하나**: `/healthz`에 GET이 아닌 요청을 보내면 405이고 본문이 비어 있다. DRF 뷰가 아니라 Django의 `require_GET`이 답한다. 헬스체크만 쓰는 주소라 그대로 둔다
- **보지 못한 것**: 운영 노드에서의 동작 (backend 서비스를 아직 띄우지 않는다). 실제 조회 뷰에서의 모양 (지금은 `/healthz`뿐이다). 요청이 몰릴 때 로그의 양

응답의 틀 (2026.12.22 결정, 화면 전. 브랜치 `feat/api-envelope`). `/v1`의 모든 응답을 성공이든 오류든 같은 세 필드에 담는다.

```json
{"code": 200, "message": "OK", "data": {"id": "PL000809", "name": "..."}}
```
```json
{"code": 404, "message": "Station not found.", "data": {"reason": "station_not_found"}}
```
```json
{"code": 400, "message": "Invalid input.", "data": {"reason": "invalid", "fields": {"page": ["..."]}}}
```

- **맨 위는 `code`, `message`, `data` 셋뿐이다.** 필드를 더하지 않는다. 화면은 응답을 한 가지 코드로 푼다
- **`code`는 HTTP 상태 코드와 늘 같은 숫자다.** 응답의 실제 상태 코드도 그대로 쓴다: 오류에 200을 주지 않는다. 캐시와 모니터링, gunicorn의 접근 로그가 상태 코드를 본다
- **`message`는 개발자가 읽는 영어 한 줄이다** (앞의 규칙 그대로). 성공은 `"OK"`다. 화면이 그대로 보여 주지 않는다: 화면의 한국어 문장은 `data` 안에 있거나 (`conclusion.text`) 화면이 `reason`으로 정한다
- **`data`는 성공이면 결과이고 오류면 오류의 상세다.** 뜻이 둘이고 `code`가 2xx인지로 가른다. 성공의 `data`는 지금까지의 응답 본문 그대로다 (목록은 `data.count`, `data.results`)
- **오류의 `data`에는 `reason`이 늘 있다.** 지금까지 오류의 `code`였던 문자열이다 (`not_found`, `station_not_found`, `invalid`, `server_error` 등. 값은 "API의 기반으로 만든 것"). 상태 코드만으로는 가를 수 없는 것을 가른다: 없는 주소와 없는 충전소가 둘 다 404다. **웹이 분기하는 값이라 한번 내보낸 값은 바꾸지 않는다**는 약속이 `code`에서 이 필드로 옮겨 간다
- 입력이 틀린 요청(400)은 `data.fields`에 어느 값이 왜 틀렸는지를 적는다. 모양은 앞과 같다 (`{"page": ["..."]}`)
- 500의 `data`에도 예외의 내용을 넣지 않는다 (`{"reason": "server_error"}`뿐이다)
- **`/healthz`는 틀에 담지 않는다.** compose의 헬스체크와 CI가 쓰는 주소이고 `/v1`의 API가 아니다
- **성공의 틀은 한 곳에서 씌운다.** 뷰와 serializer는 `data`에 들어갈 것만 만든다 (지금 그대로). 새 주소가 생겨도 틀을 다시 적지 않는다. 씌우는 자리(DRF의 렌더러로 본다)는 만들 때 정한다. 오류의 틀은 `error_body` 하나가 만든다
- 처음에는 `code`를 문자열로 두고 성공을 `"ok"`로 하는 안, `fields`를 맨 위에 두는 안, 틀을 씌우지 않는 안(상태 코드로 이미 가른다)을 견줬다. 맨 위를 셋으로 고정하고 `code`를 상태 코드로 두는 쪽으로 정했다. 화면이 아직 없어 응답을 쓰는 쪽이 없다: 바꾸기 가장 싼 때다
- 만드는 순서: ① 이 규칙 ② 오류 응답 ③ 성공 응답 ④ 만든 것의 기록. 그 뒤가 API 스펙(OpenAPI)의 PR이고 그 뒤가 화면이다 (11장)

응답의 틀로 만든 것 (2026.12.23, 맥. 브랜치 `feat/api-envelope`):
- **맨 위의 세 필드는 `config/envelope.py`의 `envelope` 하나가 만든다.** 성공의 렌더러와 오류의 `error_body`가 둘 다 이것을 부른다. 세 필드의 이름이 코드에 한 번만 나온다
- **오류**: `error_body(status, reason, message, fields=)`가 상태 코드를 첫 인자로 받는다. DRF 뷰의 오류는 DRF가 정한 `response.status_code`를 그대로 넘기고, DRF 밖의 넷(`handler400`~`handler500`)은 `_answer` 하나가 본문의 `code`와 응답의 상태 코드에 같은 값을 쓴다. `reason`의 값은 앞의 `error.code` 그대로다: 하나도 바꾸지 않았다
- **성공을 씌우는 자리는 DRF의 렌더러로 정했다** (`EnvelopeRenderer`, `DEFAULT_RENDERER_CLASSES`). 뷰 넷과 serializer는 한 줄도 바뀌지 않았다. 견준 것: 뷰마다 감싸면 주소가 늘 때 빠뜨릴 수 있다. 미들웨어는 이미 JSON이 된 본문을 다시 풀어야 하고 `/healthz`까지 지난다
- **렌더러는 예외로 만들어진 응답을 건드리지 않는다.** DRF가 그런 응답에 붙이는 표시(`response.exception`)로 가른다. 그래서 **뷰는 오류를 `Response(..., status=404)`로 직접 돌려주면 안 된다**: 표시가 없어 성공으로 담긴다 (`{"code": 404, "message": "OK", ...}`). 오류는 늘 예외를 던진다 (앞의 규칙 그대로다)
- **204만 담지 않는다**: 본문이 없어야 하는 응답이다. 지금은 그런 주소가 없다. 빈 목록과 빈 사전은 담고 (`"data": []`), 204가 아닌데 `data`가 `None`이면 `"data": null`로 담는다. 처음에는 `data`가 `None`인지로 갈랐는데, 뷰가 실수로 `Response(None)`을 돌려주면 200에 빈 본문이 나갔다 (리뷰에서 찾았다. 임시 뷰로 확인). 상태 코드로 가르도록 고쳤다
- **내가 정한 것**: 201에도 `message`는 `"OK"`다. 규칙이 "성공은 `"OK"`"라고만 했고 지금은 201을 주는 주소가 없다. `data`가 세 필드와 같은 이름의 키를 가진 사전이어도 다시 담는다 (이미 담긴 것으로 보지 않는다)
- 돌려 본 것 (임시 뷰를 렌더러에 태웠다. 커밋 전의 초안): 사전, 목록, 빈 목록, 201은 규칙의 모양이고 204는 본문이 없다. 404, 400, 405, 406은 한 번만 담긴다. 429의 `Retry-After`가 남는다. HEAD는 200이다
- 테스트는 815개다 (`make backend-check`. ② 뒤에는 804개였다). 고친 테스트는 값을 읽는 자리만 옮겼다 (`body["data"]`). 값은 하나도 바뀌지 않았다. 새 파일은 `test_envelope.py`다
- **예상과 달랐던 것**: 고칠 곳을 글자로 세어 39곳(오류), 26곳(성공)이라고 했는데 실패한 테스트는 85개와 99개였다. 파라미터로 여러 번 도는 테스트와 공용 도우미를 거쳐 읽는 테스트가 많다. 고칠 줄의 수와 실패의 수는 다른 것이다
- **이 PR이 머지되면 `/v1`의 응답을 읽던 것이 모두 깨진다.** 지금은 읽는 쪽이 없다: 웹은 골격뿐이고 `/healthz`만 부른다. 운영 노드에서 손으로 부르는 `curl`은 이제 값을 `data` 아래에서 읽는다
- **보지 못한 것**: 운영에서의 응답. 실제 주소 넷은 테스트로만 봤고 개발 PC의 서버를 띄워 부르지 않았다 (이 PC의 마트는 비어 있다)

API 스펙 (2026.12.23 결정, 화면 전. 브랜치 `feat/api-schema`). backend가 `/v1`의 주소와 응답의 모양을 OpenAPI 문서로 내놓는다. 쓸모는 사람이 읽는 문서보다 타입이다: 웹이 이 문서에서 응답의 타입을 만들어 필드 이름을 TypeScript에 손으로 다시 적지 않는다.

정하기 전에 돌려 본 것 (2026.12.23, 맥. backend의 복사본과 버릴 가상환경. 저장소에는 넣지 않았다):
- `drf-spectacular` 0.30.0이 지금 버전(Django 5.2.20, DRF 3.18.3, Python 3.11)에서 돈다. 함께 들어오는 패키지는 `PyYAML`, `jsonschema`, `uritemplate`, `inflection`이다
- **뷰를 그대로 두면 응답이 모두 "본문 없음"으로 나온다.** 뷰가 `APIView`이고 serializer를 손으로 불러서 패키지가 찾지 못한다 (오류 16건). 뷰마다 `@extend_schema(responses=...)` 한 줄을 적으면 나온다 (스키마 26개). 목록의 쿼리 파라미터는 `StationListQuerySerializer`를 `parameters`에 주면 나온다. 직접 만든 필드 셋(`CommaSeparatedField`, `TrueFalseField`, `SearchTermsField`)은 패키지가 몰라서 경고와 함께 `string`이 된다
- **틀은 후처리 훅 하나로 씌울 수 있다** (`POSTPROCESSING_HOOKS`). 2xx 응답의 스키마를 `code`, `message`, `data`로 감싸고 오류 응답의 스키마를 붙이는 함수 하나로 주소 넷이 모두 틀에 담겨 나왔다. 뷰에 틀을 적지 않는다
- **지금 serializer로 뽑은 스펙은 틀리다.** `null`일 수 있는 필드가 "늘 값이 있다"로 나온다 (`CodeCount.label`, `Sentence.highlight` 등). serializer가 "없으면 null"을 설명글로만 적고 선언(`allow_null=True`)하지 않아서다. 결과 객체에서 `None`일 수 있는 값은 40개쯤인데 스펙에서 nullable로 나온 것은 2개였다. 이대로 타입을 만들면 화면이 `null`을 확인하지 않아도 컴파일된다
- 스펙을 내주는 뷰(`SpectacularAPIView`)는 자기 렌더러를 쓴다: 우리 틀에 담기지 않는다. 기본은 YAML(`application/vnd.oai.openapi`, 21,917바이트)이고 `Accept: application/json`이면 JSON이다(47,570바이트). 요청마다 새로 만들고 첫 요청이 71ms, 그 뒤는 5~6ms였다. 이 뷰는 OPTIONS에 200과 설명글로 답한다 (우리 뷰는 닫아 둔 것이다)
- 기본 설정으로는 스펙에 스펙의 주소 자신(`/schema`)이 들어간다
- **Swagger 화면(`SpectacularSwaggerView`)은 그대로는 500이다** (`TemplateDoesNotExist`). backend에는 Django의 템플릿 설정이 없다. 화면의 자바스크립트도 밖(CDN)에서 받는다
- `openapi-typescript` 7.13.0이 뽑은 스펙으로 타입 파일을 만든다 (15KB). **TypeScript 5를 요구한다** (`peerDependencies: typescript ^5.x`). 웹은 6으로 고정했다. `pnpm dlx`로 따로 돌리면 돌았다

규칙:
- **스펙은 backend가 주소로 내준다: `GET /schema`.** 웹은 이 주소에서 타입을 만든다. 파일이 아니라 주소인 까닭은 backend와 웹의 저장소를 나눌 것이기 때문이다: 나눈 뒤에도 같은 명령이다. `/v1` 밖에 둔다 (`/healthz`처럼): `/v1`의 응답은 모두 세 필드의 틀이고, 스펙은 틀에 담기지 않아야 도구가 읽는다
- **그래서 `drf-spectacular`는 정식 의존성이다.** 운영 이미지에 들어가고 운영에서도 `/schema`가 열린다. 스펙에 비밀은 없다 (주소, 필드 이름, 설명글). backend는 지금 Tailscale 주소로만 열려 있다. 서비스를 공개할 때 이 주소를 열어 둘지는 그때 정한다 (12장)
- **스펙 파일도 저장소에 둔다: `backend/schema.yaml`.** 웹이 읽는 것이 아니라 backend의 검사다. API를 바꾼 PR에서 무엇이 바뀌었는지가 diff로 보이고, `make backend-check`가 다시 뽑아 커밋된 것과 견준다 (`makemigrations --check`와 같은 방식. 견주는 것은 테스트다: 아래 "API 스펙으로 만든 것"). serializer만 고치고 스펙을 안 고친 PR은 CI에서 멈춘다. 주소와 파일은 같은 코드에서 나온다
- **`null`일 수 있는 필드는 serializer에 선언한다** (`allow_null=True`). 선언은 스펙을 위한 것이고 응답의 값을 바꾸지 않는다. serializer의 "없으면 null로 준다"는 규칙은 그대로다
- **스펙이 실제 응답과 맞는지는 테스트가 본다.** 주소 넷의 실제 응답(값이 다 있는 것과 `null`이 많은 것)을 스펙의 스키마에 대어 검사한다. nullable 하나를 빠뜨리면 여기서 걸린다. 사람 눈에 맡기지 않는다
- **값이 정해진 문자열은 값의 목록으로 적는다**: 문장의 `kind`(`sentences.Kind`), 오류의 `reason`, 속도(`fast`, `slow`). 웹의 타입이 `"busy" | "quiet" | ...`가 되어 빠뜨린 경우를 컴파일러가 잡는다. 목록에 값을 더하는 것은 웹이 모르는 값을 받게 되는 변경이다: 스펙의 diff에 보인다
- **틀은 스펙에서도 한 곳에서 씌운다** (후처리 훅). 뷰는 `data`에 들어갈 serializer만 적는다. 오류 응답의 스키마도 훅이 붙인다
- 뷰와 serializer의 설명글은 스펙에 그대로 나간다. 지금은 한국어이고 개발자가 읽는 글이다. 그대로 둔다
- **웹의 타입은 이 PR에서 만들지 않는다.** 화면 PR(7-3)의 첫 커밋이다: 쓰는 코드가 없는 타입 파일만 먼저 넣지 않는다. 웹의 CI는 `/schema`에 닿지 못하므로(backend가 공개되지 않는다) 만든 타입 파일을 웹 쪽에 커밋하고, API가 바뀌면 개발자가 다시 만든다. `openapi-typescript`와 TypeScript 6의 문제도 그때 정한다
- **Swagger 화면은 개발 PC에서만 연다: `GET /docs`** (2026.12.26에 바꿨다. 처음에는 이 PR에서 만들지 않기로 했다). 디버그일 때만 주소를 등록하고 운영에서는 404다. 화면의 자바스크립트를 밖(jsdelivr CDN)에서 받기 때문이다: 개발자의 브라우저가 받는 것은 괜찮고, 운영 서버가 외부 스크립트를 끼운 페이지를 내보내게 하지는 않는다. CDN의 버전은 5로 고정한다 (기본은 `@latest`이고, 5가 OpenAPI 3.1을 그린다). 패키지는 더하지 않고 템플릿 설정(`TEMPLATES`) 한 줄이 들어간다. 운영에서도 열려면 스크립트를 직접 싣는 패키지(`drf-spectacular-sidecar`)와 정적 파일 설정이 필요하다: 쓸 사람이 생길 때 정한다 (12장)
- 만드는 순서: ① 이 규칙 ② serializer의 nullable과 값의 목록 (응답은 그대로) ③ 패키지, 설정, 틀을 씌우는 훅, 뷰의 `@extend_schema`, `/schema` ④ `schema.yaml`과 어긋남 검사, 응답을 스펙에 대는 테스트 ⑤ 만든 것의 기록

API 스펙으로 만든 것 (2026.12.26, 윈도우. 브랜치 `feat/api-schema`):
- **serializer의 선언** (`stations/serializers.py`): `allow_null=True`가 56곳이다. `kind`(문장 셋), `group`, 충전기의 `speed`는 `ChoiceField`다. 값의 목록은 규칙 모듈의 enum에서 만든다 (`SENTENCE_KINDS`, `STATUS_GROUPS`). `kind`는 어디서나 여덟 값 전부다: 목록의 한마디는 실제로 셋만 나오지만 같은 이름의 필드가 다른 목록을 가지면 스펙에서 이름이 갈린다. 응답은 그대로다: 고치기 전과 후의 serializer에 같은 결과 객체를 넣어 JSON이 바이트까지 같았다 (상세 셋, 목록 둘, 선택지 하나. DB 없이)
- **틀을 씌우는 훅** (`config/schema.py`의 `wrap_in_envelope`): 2xx 응답의 스키마를 `code`, `message`, `data`에 담는다. `code`는 그 상태 코드 하나뿐인 값의 목록이다 (`200`). 오류는 모든 주소에 `4XX`와 `5XX` 둘로 붙인다: 어느 주소든 404, 405, 406, 500으로 답할 수 있고 모양이 하나라 상태 코드마다 적지 않았다. 웹은 `data.reason`으로 가른다
- **`reason`의 목록은 `config/schema.py`의 `REASONS`다** (여덟: `invalid`, `bad_request`, `permission_denied`, `not_found`, `station_not_found`, `method_not_allowed`, `not_acceptable`, `server_error`). 실제 응답의 `reason`은 DRF의 예외와 뷰가 정하므로 이 목록과 코드가 저절로 맞지는 않는다. 뷰가 새 값을 주고 던지면 여기에도 적는다. `not_acceptable`은 `Accept: text/html`로 불러 406이 나오는 것을 보고 넣었다. 지금 주소들이 낼 수 없는 DRF의 값(`throttled`, `parse_error` 등)은 넣지 않았다: 그런 응답이 생길 때 더한다
- **뷰마다 `@extend_schema` 한 줄**이다 (`responses=`, 목록은 `parameters=[StationListQuerySerializer]`도). `operation_id`를 적었다: 적지 않으면 목록과 상세가 둘 다 `stations_retrieve`가 되어 경고가 난다
- **직접 만든 입력 필드 셋은 `stations/schema.py`가 알려 준다**: `restricted`는 `boolean`, `q`는 길이 50의 `string`, 쉼표 목록은 `string`이다. 클래스를 정의하는 것으로 등록되므로 `stations/views.py`가 이 모듈을 import한다
- **enum에 이름을 붙였다** (`ENUM_NAME_OVERRIDES`): `SentenceKind`, `StatusGroup`, `ChargerSpeed`. 그대로 두면 필드 이름에서 온 `KindEnum`, `GroupEnum`, `SpeedEnum`이다
- **설명글이 없는 serializer는 부모의 설명글이 스펙에 나간다** ("응답만 만드는 serializer. 입력을 받지 않는다."). 아홉 개에 설명글을 적었다. 새 serializer에도 적는다
- **`/schema`는 쿼리의 `version`과 `lang`을 읽지 않는다** (리뷰에서 찾았다, 2026.12.26). 패키지의 뷰는 `?version=` 값을 응답 헤더(`Content-Disposition`)에 그대로 넣는다: `/schema?version=%0a`가 500이었고 (저장소에서 재현) `?version=2`는 파일 이름이 `eonje API (2).yaml`로 바뀌어 나왔다. `config/views.py`의 `SchemaView`가 그 값을 읽는 자리를 막았다. 뷰에 `api_version="1"`을 주는 방법은 스펙의 `info.version`이 `1 (1)`로 바뀌어 쓰지 않았다 (스펙 파일과 달라진다). `?lang=`은 값마다 번역 객체가 프로세스에 남는다고 해서 (리뷰가 따로 재현했다. 여기서는 재지 않았다) `USE_I18N = False`로 껐다: backend는 번역을 쓰지 않는다. 고친 뒤 `version=%0a`, `version=2`, `lang=xx`, `lang=ko` 모두 200이고 본문이 스펙 파일과 같다
- **`/schema`는 GET과 HEAD만 받는다.** 패키지의 기본은 OPTIONS에 200과 설명글로 답한다. 이 주소를 잘못 부른 답(405, 406)은 세 필드의 틀이지만 YAML로 나간다: 이 뷰가 자기 렌더러를 쓴다. 그대로 두었다
- **규칙과 달라진 것 1: 스펙은 OpenAPI 3.1.0이다** (`OAS_VERSION`). 패키지의 기본은 3.0.3이고 ③까지는 그렇게 냈다. 3.0은 `null`을 `nullable: true`라는 자기만의 표시로 적어서, 응답을 스펙에 대려면 변환을 따로 짜야 한다. 3.1은 `type: [string, 'null']`이고 JSON Schema 그대로라 `jsonschema`로 바로 검사한다. 테스트용 의존성으로 `jsonschema`와 `types-jsonschema`를 적었다 (`jsonschema`는 패키지에 딸려 이미 들어온다)
- **규칙과 달라진 것 2: Swagger 화면을 넣었다** (`/docs`, 디버그일 때만. 위 규칙에 고쳐 적었다). 브라우저에서 열리는 것을 봤다 (2026.12.26, 개발 PC)
- **어긋남 검사는 테스트다** (`tests/test_schema_file.py`): 스펙을 다시 뽑아 `backend/schema.yaml`과 견준다. `make backend-check`에 pytest가 들어 있어 CI에서 멈추는 것은 규칙대로다. Makefile의 셸 명령으로 하지 않은 까닭은 `diff`가 PowerShell과 CI에서 다르게 돌 수 있어서다. 다시 뽑는 명령은 `make backend-schema`다
- **응답을 스펙에 대는 테스트** (`tests/test_schema_responses.py`): 주소 넷의 실제 응답과 오류 응답을 스펙의 스키마로 검사한다. 만들기 전에 손으로 해 봤다: serializer의 출력 넷이 모두 맞았고, 스펙에서 `name`의 `null` 허용을 일부러 지우니 `None is not of type 'string'`으로 걸렸다
- 잰 것 (2026.12.26, 개발 PC. drf-spectacular 0.30.0): 스펙은 21,983바이트(YAML, 909줄)이고 3.0일 때 21,722바이트였다. JSON은 44,944바이트였다 (3.0일 때 쟀다). 스키마는 31개, nullable로 나온 필드는 56개로 선언한 수와 같다. `/schema`는 첫 요청 뒤 7ms였다 (테스트 클라이언트, 3.0일 때). 스펙을 뽑을 때 경고와 오류는 0건이다 (`--validate --fail-on-warn`)
- 테스트는 895개다 (CI의 `backend-check`, 2026.12.26. 틀 PR 뒤에는 815개였다). 새 파일은 넷이다: `test_station_serializers.py`, `test_schema.py`, `test_schema_file.py`, `test_schema_responses.py`
- **예상과 달랐던 것**: 규칙을 정할 때 `None`일 수 있는 값을 "40개쯤"으로 어림했는데 56개였다. 어림은 세지 않고 낸 수다. 지금은 세는 방법이 있다: 스펙에서 nullable로 나온 필드의 수가 선언한 수와 같아야 한다
- 스펙에 `security: - {}`가 주소마다 나온다: 인증 클래스가 없다는 뜻이다. 그대로 두었다
- **그때 보지 못한 것은 둘 다 봤다**: ~~운영 이미지에서의 `/schema`~~ 200이고 본문이 `backend/schema.yaml`과 같다 (2026.12.29, #76의 배포 뒤 개발 PC에서 Tailscale 주소로 읽어 sha256을 견줬다. `/docs`는 404다). ~~`openapi-typescript`가 이 3.1 스펙에서 타입을 만드는지~~ 만들어진다 (2026.12.26, 9장 "화면의 기초로 만든 것")

조회 서버의 DB 접속 (2026.12.15 결정. 조회 API보다 먼저 만든다). 지금 접속 설정은 `search_path` 하나뿐이다. 조회가 시작되면 둘이 문제가 된다: 느린 조회 하나가 집계 잡의 교체를 막고 그 뒤로 다른 조회가 줄을 서는 것(6장 "큰 테이블의 교체"), 그리고 요청마다 접속을 새로 맺는 것.

규칙을 정하기 전에 돌려 본 것 (2026.12.15, 맥. gunicorn 워커 2개로 띄우고 DB를 읽는 임시 뷰를 `curl`로 호출. 임시 설정이 접속 옵션만 바꿨다):
- **접속 옵션의 `statement_timeout`은 그 접속에만 걸린다.** 서버의 접속에서는 `500ms`로 보였고, 옵션을 주지 않은 `manage.py`의 접속에서는 `0`이었다
- 2초 걸리는 쿼리는 0.61초 만에 끊겼다. 응답은 `500 server_error`이고 로그에 `QueryCanceled: canceling statement due to statement timeout`과 스택이 남았다
- **잠금을 기다린 시간도 제한에 들어간다.** 다른 접속이 테이블에 배타 잠금을 3초 쥔 동안 들어온 조회(제한 1초)는 1.14초 만에 500이었다
- 접속을 재사용하지 않으면 요청 6번에 DB 접속이 6개였다 (`pg_backend_pid`가 매번 달랐다). 재사용을 켜면 요청 8번을 접속 2개가 처리했다 (워커마다 하나. `pg_stat_activity`에서도 `idle` 2개)
- **재사용하는 접속이 이름 바꿔 교체한 테이블을 그대로 읽는다.** 조회 → 집계 잡과 같은 순서의 교체(새 테이블을 채우고 한 트랜잭션에서 이름을 바꾸고 옛 것을 지움) → 같은 접속으로 다시 조회: 3행이던 것이 7행으로 읽혔고 오류가 없었다
- DB가 재사용 중인 접속을 끊으면(`pg_terminate_backend`) 다음 요청 하나가 500이었다 (`terminating connection due to administrator command`). 접속 확인을 켜면 500 없이 새 접속으로 넘어갔다

규칙:
- **조회 서버의 쿼리에는 시간 제한을 건다.** 설정은 `DJANGO_DB_STATEMENT_TIMEOUT_MS`이고 기본값은 0(제한 없음)이다. compose의 `backend` 서비스만 값을 넘긴다 (5000). 마이그레이션(`backend-migrate`), 테스트, 손으로 돌리는 `manage.py`에는 걸리지 않는다: 큰 테이블의 마이그레이션이 제한에 걸려 죽으면 안 된다
- **이 값은 집계 잡이 잠금을 기다리는 시간(`EONJE_MART_LOCK_TIMEOUT_SEC`, 10초)보다 짧아야 한다.** 가장 느린 조회도 그 시간 안에 끊기므로 조회 때문에 교체가 실패하지 않는다. 두 값은 서로 다른 쪽(`backend/`와 `eonje/`)의 설정이라 코드로 묶지 못한다. 한쪽을 바꿀 때 다른 쪽을 본다
- **위의 보장은 조회가 쿼리마다 커밋될 때만 성립한다** (리뷰에서 지적, 2026.12.15). 시간 제한은 쿼리 하나에 걸리고, 테이블의 읽기 잠금은 트랜잭션이 끝나야 풀린다. 지금은 Django의 기본값대로 쿼리마다 커밋되어(`ATOMIC_REQUESTS`가 꺼져 있다) 잠금이 쿼리와 함께 풀린다. 요청 전체를 트랜잭션으로 묶거나 뷰가 여러 조회를 `transaction.atomic()`으로 묶으면, 쿼리 하나하나는 5초 안이어도 잠금은 그 합만큼 남아 10초를 넘길 수 있고 집계 잡의 교체가 실패한다. 그래서:
  - `ATOMIC_REQUESTS`를 켜지 않는다
  - 마트를 읽는 조회를 `transaction.atomic()`으로 묶지 않는다. 묶으면 얻는 것(여러 조회가 같은 시점의 데이터를 본다)보다 교체를 막는 값이 크다. 교체는 하루 한 번이고, 그 순간에 걸친 요청이 앞뒤 다른 날의 집계를 섞어 읽는 것은 감수한다
  - 트랜잭션 전체에 시간 제한을 거는 설정(`transaction_timeout`)은 Postgres 17부터 있다. 지금은 16이라 쓰지 못한다. `idle_in_transaction_session_timeout`은 쿼리 사이에 쉬는 시간만 재므로 이 문제를 막지 못한다. Postgres를 올리면 넣는다
- 5초는 실제 조회 시간을 보기 전의 임시 값이었다. **운영에서 상세와 목록을 잰 뒤 5초로 정했다** (2026.12.17, "목록 조회의 운영 측정"의 "고친 뒤"). 가장 느린 쿼리가 46ms라 값은 헐겁지만, 이 제한에는 잠금을 기다리는 시간이 들어가고 매일의 집계 교체 때 조회가 얼마나 기다리는지를 운영에서 재지 못했다. 줄이는 것은 그것을 잰 뒤다 (12장)
- 제한에 걸린 요청은 다른 처리되지 않은 예외와 같이 `500 server_error`다. 따로 코드를 두지 않았다. 웹이 구분해야 하면 그때 넣는다
- **감수하는 것**: 느린 조회가 교체를 막고 있으면 그 뒤에 들어온 조회는 교체가 끝날 때까지 기다리고, 기다린 시간이 제한에 들어가 500이 될 수 있다. 하루 한 번의 교체와 느린 조회가 겹칠 때만 생긴다
- **접속은 재사용한다** (`CONN_MAX_AGE` 600초). 워커가 둘이라 접속도 둘이다
- **재사용하기 전에 접속이 살아 있는지 확인한다** (`CONN_HEALTH_CHECKS`). 배포가 Postgres를 다시 띄우면 쥐고 있던 접속이 끊긴다
- 접속 풀은 두지 않는다. 워커마다 접속 하나로 충분하다. 워커나 스레드를 늘릴 때 다시 본다

만든 것과 확인한 범위 (2026.12.15, 맥):
- `Env.db_statement_timeout_ms`(기본 0)와 `database_config`의 인자 `statement_timeout_ms`. 0보다 크면 접속 옵션에 `-c statement_timeout=<ms>`를 더한다. 재사용 시간(600초)과 접속 확인은 설정으로 빼지 않고 함수 안에 두었다. 바꿀 일이 생기면 설정으로 뺀다
- 시간 제한과 달리 **재사용과 접속 확인은 모든 경로에 걸린다** (마이그레이션, 손으로 돌리는 `manage.py` 포함). 해가 없다: Django는 요청이 끝날 때 접속을 닫을지 남길지 정하는데, 요청이 없는 프로세스에서는 그 일이 일어나지 않고 프로세스가 끝나면 접속도 끝난다
- compose는 `backend` 서비스에만 `DJANGO_DB_STATEMENT_TIMEOUT_MS`를 넘긴다 (기본 5000). `backend-migrate`에는 그 줄이 없다
- **띄운 컨테이너에서 값을 읽었다** (`make build`, `make backend-up` 뒤 컨테이너 안의 Django 접속으로 `show statement_timeout`): `backend` 서비스는 `5s`, 같은 이미지에서 그 변수를 비우면 `0`이다. 재사용 600초와 접속 확인은 둘 다 같다
- `make backend-migrate-image`는 `No migrations to apply.`로 끝났다. 마이그레이션 경로가 새 설정으로 돈다
- `make backend-check`는 138개가 통과한다. `database_config`의 기존 테스트는 고치지 않았다 (새 인자의 기본값이 0이다)
- 테스트의 접속에는 제한이 걸리지 않는다. 하네스(`conftest.py`)가 접속 옵션을 임시 스키마의 `search_path` 하나로 통째로 바꾼다
- **보지 못한 것**: `backend-migrate` 서비스를 직접 띄워 값을 읽지는 않았다 (같은 이미지에 변수를 비워서 봤다). 실제 조회가 5초 안에 끝나는지. 운영 노드에서의 동작 (backend를 아직 띄우지 않는다). 배포가 Postgres를 다시 띄운 뒤의 첫 요청 (탐침에서는 접속을 손으로 끊었다)

**조회 API의 규칙 (2026.12.15 결정).** 주소는 `/v1/` 아래에 둔다. 1단계는 인증 없이 열고, 인증 헤더가 들어갈 자리를 비워 둔다.

REST로 만든다:

- **주소는 자원의 이름이다.** 복수 명사만 쓴다 (`/v1/stations`). 동사와 화면 이름을 쓰지 않는다. 끝에 `/`를 붙이지 않는다
- **식별자는 자연 키다.** 응답의 `id`는 충전소의 `stat_id`, 충전기의 `charger_id`다. 마트 테이블의 `id` 컬럼은 교체 때마다 바뀌므로 내보내지 않는다 (6장)
- 1단계는 읽기뿐이라 `GET`만 받는다. 그 밖의 메서드는 `405`다
- **상태 코드는 자원을 기준으로 정한다.** 있으면 `200`, 없으면 `404`, 입력이 틀리면 `400`, 서버 오류는 `500`. 본문은 "API의 기반"의 오류 모양이다. 집계가 아직 없는 충전소는 `200`이다: 자원은 있고 그 속성 하나가 비어 있는 것이다
- 목록을 거르고 정렬하고 나누는 것은 쿼리 문자열로 한다 (`?sigungu_code=`). 경로에 넣지 않는다
- **표현은 JSON이고 필드는 `snake_case`다. 필드 이름은 DB의 컬럼 이름과 따로 짓는다** (`stat_nm` → `name`, `busi_nm` → `operator.name`). 컬럼 이름은 원천 API의 줄임말에서 왔고 (`stat`, `chger`, `busi`, `zscode`) 부르는 쪽이 읽기 어렵다. 더 큰 이유는 묶임이다: 컬럼 이름을 그대로 내보내면 마트의 컬럼을 바꿀 때마다 API의 버전이 걸린다. 응답은 한번 내보내면 바꾸지 못하고 (NFR-21) 마트는 파이프라인과 맞춰 바뀐다
  - **옮기는 곳은 한 곳이다: DRF의 serializer.** 컬럼 이름과 응답 이름이 만나는 유일한 자리다. 뷰와 조회 코드는 모델의 이름만 쓰고, 응답용 dict를 손으로 만들지 않는다
  - 처음에는 내부 이름을 그대로 쓰기로 했다 (낱말을 한 번만 옮긴다는 2.4의 규칙을 응답까지 이으려 했다). 그 규칙은 파이프라인 안의 이름에 대한 것이고, 밖으로 내보내는 계약에는 맞지 않아 바꿨다 (2026.12.15)
  - 쿼리 문자열의 이름도 응답의 이름을 따른다 (`?sigungu_code=`)
  - 오류의 `fields`에 나오는 이름도 응답과 요청의 이름이다. 컬럼 이름이 나오지 않는다
- 없는 값은 필드를 빼지 않고 `null`로 준다. 부르는 쪽이 필드가 있는지 묻지 않아도 된다
- 서버는 요청 사이에 아무것도 기억하지 않는다
- 필드를 더하는 것은 같은 버전에서 한다. 지우거나 뜻을 바꾸는 것은 새 버전이다 (NFR-21)
- **상세는 하위 자원을 품는다.** 충전소 하나의 표현에 충전기 목록과 점유 패턴이 들어 있다. 요구사항이 상세 화면을 호출 1회로 받게 했다 (NFR-20. 모바일이 느린 회선에서 여러 번 왕복하지 않게 한다). 하위 자원을 따로 읽는 주소는 필요해질 때 같은 모양으로 연다 (`/v1/stations/{stat_id}/chargers/{charger_id}`)
- 응답에 다음 주소의 링크를 넣지 않는다 (HATEOAS). 부르는 쪽이 이 서비스의 웹과 앱뿐이라 얻는 것이 없고 응답만 커진다

주소:

- `GET /v1/stations/{stat_id}` — 충전소 하나: 기본 정보, 충전기 목록과 마지막 상태, 점유 패턴. **만들었다** (2026.12.16, 아래 "상세 조회로 만든 것")
- `GET /v1/stations?sigungu_code=&facility=&speed=&page=&page_size=` — 충전소 목록과 오늘의 점유 패턴. 만들었다 (2026.12.17, 아래 "충전소 목록의 규칙"과 "목록 조회로 만든 것"). 검색(`q`)과 `restricted`를 2026.12.20에 더한다. 지도 범위(`bbox`)는 같은 주소에 나중에 더한다
- `GET /v1/districts` — 충전소가 있는 시군구의 목록. 찾기의 지역 필터가 쓴다 (2026.12.21, "찾기에 더한 것")
- `GET /v1/facilities` — 충전소가 있는 시설 유형의 목록. 찾기의 시설 필터가 쓴다 (2026.12.21, 같은 곳)
- `GET /v1/stations/{stat_id}/chargers/{charger_id}` — 충전기 한 대의 패턴 (FR-12). 나중
- 초안의 `GET /v1/abnormal?zscode=&min_days=`(장기 비정상 충전기)와 `GET /v1/stats?by=kind|zscode|busi&dow=&hour=`(단면 통계)는 자원의 이름이 아니다. 만들 때 위 규칙으로 주소를 다시 정한다

backend의 층 (2026.12.15 결정). Django는 규칙을 어디에 둘지 정해 주지 않는다. 뷰나 serializer에 쌓이기 전에 자리를 정한다. 읽기와 쓰기를 나누는 구분(selector와 service)을 따른다.

| 층 | 파일 (앱 안) | 하는 일 | 하지 않는 일 |
|---|---|---|---|
| 뷰 | `views.py` | HTTP: 주소의 값을 받고, selector를 부르고, serializer로 답한다. 없으면 DRF 예외를 던진다 | 쿼리, 규칙, 응답 본문 조립 |
| 읽기 | `selectors.py` | 응답 하나에 필요한 행을 읽고 규칙을 적용해 결과 객체를 만든다 | HTTP, 응답의 이름 |
| 규칙 | 하는 일의 이름 (`occupancy.py`, `codes.py`) | "부족" 판정, 점유율, 지금 칸, 코드의 뜻. 같은 입력에 같은 결과 | DB, HTTP |
| 표현 | `serializers.py` | 결과 객체의 값을 응답의 이름과 모양으로 옮긴다 (위 "옮기는 곳은 한 곳이다") | 쿼리, 계산 |
| 쓰기 | `services.py` | DB에 쓰는 일. **1단계에는 없다.** 관심 충전소 같은 쓰기가 생길 때(2단계) 둔다 | |

- 의존은 한 방향이다: 뷰 → 읽기 → 규칙, 뷰 → 표현. 아래 층은 위 층을 import하지 않는다. 표현이 규칙 모듈에서 읽는 것은 enum(값의 목록)뿐이다: 스펙에 값의 목록을 적으려는 것이고 (2026.12.26, "API 스펙"), 규칙의 함수를 부르지 않는다
- **ORM 쿼리는 `selectors.py`에만 있다.** 요청 하나가 쿼리를 몇 번 보내는지 한 파일에서 보이고, 테스트가 그 수를 고정한다
- **serializer는 DB를 읽지 않는다.** selector가 다 읽은 객체만 받는다. DRF에서 serializer가 관계를 따라가며 행마다 쿼리를 보내는 것(N+1)이 가장 흔한 함정이다
- 규칙 모듈은 Django 모델을 import하지 않는다. 필요한 필드만 적은 `Protocol`로 받는다 (`occupancy.Measures`). 테스트가 DB 없이 돈다
- 파이프라인의 층과 같은 생각이다: `cli/jobs`(얇은 진입점) → `load`(엮기) → `transform`(순수한 규칙), `storage`(읽고 쓰기). 2.4
- 앱은 주인과 역할로 나눈다: `mart`(Django가 주인인 테이블의 모델), `pipeline`(파이프라인의 테이블을 읽기만 하는 모델), `stations`(`/v1/stations`를 답하는 코드. 모델이 없다). 모델과 API를 한 앱에 두지 않는 것은 주소가 늘 때 여러 API가 같은 마트 모델을 읽기 때문이다

충전소 상세의 응답 (`GET /v1/stations/{stat_id}`):

```json
{
  "id": "ME000001",
  "name": "…", "address": "…", "address_detail": null, "location": null,
  "lat": 37.5, "lng": 127.0, "sido_code": "11", "sigungu_code": "11680",
  "facility": {"code": "H0", "label": "공동주택", "detail_code": "H003"},
  "operator": {"id": "ME", "name": "…", "phone": "…"},
  "opening_hours": "24시간 이용가능", "free_parking": true,
  "restricted": false, "restriction": null, "restriction_detail": null, "note": null,
  "charger_count": {"total": 6, "fast": 2, "slow": 4},
  "output_kw": {"min": 7, "max": 100},
  "chargers": [
    {
      "id": "01", "connector": {"code": "06", "label": null}, "output_kw": 100, "speed": "fast",
      "charging_method": "단독", "floor": {"type": "B", "number": "2"},
      "status": {"code": "3", "label": "충전중", "group": "occupied", "observed_at": "2026-12-15T11:00:00Z"}
    }
  ],
  "now": {"dow": 2, "hour": 20},
  "occupancy": {
    "period": {"start": "2026-11-17", "end": "2026-12-14", "weeks": 4, "min_observable_weeks": 2, "computed_at": "2026-12-15T11:09:57Z"},
    "session_count": 412, "avg_session_seconds": 5310,
    "cells": [
      {"dow": 1, "hour": 0, "rate": 0.4167, "insufficient": false, "observable_weeks": 4, "session_count": 3, "avg_session_seconds": 5400}
    ]
  }
}
```

컬럼과 응답의 이름:

| 마트의 컬럼 | 응답 | |
|---|---|---|
| `station.stat_id` | `id` | |
| `stat_nm`, `addr`, `addr_detail`, `location` | `name`, `address`, `address_detail`, `location` | `location`은 상세 위치 설명이다 |
| `lat`, `lng`, `note` | 그대로 | |
| `zcode`, `zscode` | `sido_code`, `sigungu_code` | 값은 받은 그대로 |
| `kind`, `kind_detail` | `facility.code`, `facility.label`, `facility.detail_code` | |
| `busi_id`, `busi_nm`, `busi_call` | `operator.id`, `operator.name`, `operator.phone` | |
| `use_time` | `opening_hours` | 받은 글 그대로 |
| `parking_free` | `free_parking` | `Y`/`N` → `true`/`false` |
| `limit_yn`, `limit_detail` | `restricted`, `restriction_detail` | `Y`/`N` → `true`/`false` |
| `limit_yn`, `limit_detail` | `restriction` | 제한된 곳(`restricted`가 `true`)이면 `{kind, text}`, 아니면 `null`. 운영기관의 글을 여섯 묶음으로 가른 우리 문장이다 (2026.12.28, `stations/restrictions.py`, web-design.md 7장 "이용 제한의 문장"). 화면은 이것을 쓰고 `restriction_detail`은 쓰지 않는다 |
| `charger.charger_id` | `chargers[].id` | 충전소 안에서만 고유하다 |
| `chger_type` | `connector.code`, `connector.label` | `label`은 아직 `null` (아래 "코드의 뜻") |
| `output_kw`, `speed` | 그대로 | |
| `method` | `charging_method` | |
| `floor_type`, `floor_num` | `floor.type`, `floor.number` | |
| `charger_state.status_code`, `observed_at` | `status.code`, `status.observed_at` | |
| `occupied_seconds` ÷ `observable_seconds` | `cells[].rate` | |
| `dow`, `hour`, `observable_weeks`, `session_count`, `avg_session_seconds` | 그대로 | |
| `agg_period.period_start`, `period_end` | `period.start`, `period.end` | 나머지는 그대로 |

- 주소의 `stat_id`에 NUL 문자(`%00`)가 있으면 DB에 묻지 않고 `404`다. 그대로 보내면 Postgres가 글자 값으로 받지 않아 `500`이 된다
- **상세 하나에 쿼리는 다섯 번이다**: 충전소, 충전기, 충전기의 상태, 집계 기간, 집계 행. 조인하지 않고 키로 따로 읽는다. 집계 기간이 없으면 집계 행을 읽지 않아 네 번, 없는 충전소는 한 번이다. 테스트가 이 수를 고정한다
- selector는 읽는 함수(`station_detail`)와 엮는 함수(`_assemble`)로 나눈다. 엮는 쪽은 저장하지 않은 모델 객체로 DB 없이 테스트된다
- 없는 충전소는 `404`이고 `data.reason`은 `station_not_found`다 (`code`는 숫자 404다. "응답의 틀"). 서빙하지 않는 지역의 충전소도 `mart.station`에 없으므로 같다
- **시각은 초까지만 준다** (`2026-12-15T11:09:57Z`). DRF의 기본 형식은 마이크로초가 있는 값에만 소수를 붙여서 (`…57.185035Z`) 같은 필드의 모양이 값에 따라 달라진다. `REST_FRAMEWORK`의 `DATETIME_FORMAT`을 `%Y-%m-%dT%H:%M:%SZ`로 고정한다. `TIME_ZONE`이 `UTC`인 동안만 맞는 형식이다 (DRF는 그 시간대로 옮긴 뒤 찍는다)
- **시각은 UTC다** (ISO 8601, `Z`). 기간의 날짜는 KST의 날짜다 (`agg_period`가 그렇게 적는다). Django의 `TIME_ZONE`은 `UTC`로 둔다
- **요일과 시간은 KST다.** `dow`는 1=월 … 7=일, `hour`는 0~23이다 (마트와 같다, 6장)
- **`now`는 서버가 계산한 "지금 칸"이다** (KST의 요일과 시간). 웹과 앱이 시간대를 계산하지 않는다. 집계가 없어도 준다
- **`occupancy.cells`는 언제나 168개이고 요일, 시간 순서다.** 부르는 쪽이 자리를 계산하지 않고 `now`와 같은 칸을 찾으면 된다
- **칸의 `rate`는 점유된 시간 ÷ 볼 수 있었던 시간이다** (0~1, 소수 넷째 자리). 계산은 API가 한다. 마트는 두 시간을 따로 저장한다 (6장)
- **"부족"은 API가 판정한다** (FR-11). 칸의 `observable_weeks`가 `agg_period.min_observable_weeks`보다 작으면 `insufficient`가 `true`이고 `rate`는 `null`이다. 값을 주고 웹이 가리게 하지 않는다: 가리는 것을 잊은 화면이 믿을 수 없는 값을 보여 준다
- **칸의 `session_count`는 그 시간에 시작한 세션의 수다** (6장 "집계 규칙의 세부"). 점유된 시간이 있어도 0일 수 있다. 0이면 `avg_session_seconds`는 `null`이다
- `occupancy.session_count`와 `avg_session_seconds`는 칸을 합친 값이다 (FR-05의 평균 세션 길이). 평균은 칸의 평균을 세션 수로 가중한 것이라 초 단위의 반올림이 섞인다
- **집계가 없는 충전소는 `occupancy`가 `null`이다.** 삭제 표시가 아닌 충전기가 없는 충전소, 그리고 집계와 차원 복사 사이에 새로 생긴 충전소다 (2026.12.15에 13,137곳 중 88곳, 6장). `agg_period`가 비어 있을 때(집계를 한 번도 돌리지 않은 DB)도 같다
- **삭제 표시(`del_yn = 'Y'`)인 충전기는 `chargers`와 `charger_count`에서 뺀다.** 충전소의 집계가 그 충전기를 빼므로 (6장) 대수와 히트맵의 기준이 같아진다. 충전기가 하나도 남지 않아도 충전소는 `200`이다
- `charger_count`와 `output_kw`는 `chargers`에서 센 값이다 (FR-04). `speed`가 `null`인 충전기는 `total`에만 들어간다. 출력을 아는 충전기가 없으면 `output_kw`의 두 값이 `null`이다
- `free_parking`과 `restricted`는 `Y`/`N`을 `true`/`false`로 옮긴 것이다. 그 밖의 값과 빈 값은 `null`이다

충전기의 마지막 상태 (FR-08, FR-09):

- **`charger_state`에서 읽는다.** 마트가 아니라 파이프라인 테이블이다 (`public`, 10분마다 갱신). backend에서는 관리하지 않는 모델(`managed = False`)로 읽기만 한다 (위 "경계"). 초안의 "집계·예측 테이블만 읽는다"는 이 테이블을 빠뜨린 문장이었다
- `status.observed_at`은 그 충전기가 마지막으로 보고된 시각이다. 상태가 바뀌지 않아도 같은 상태가 다시 보고되면 갱신되고, 하루 한 번의 마스터에도 들어 있다 (7장 "전이 계산"). 그래서 조용한 충전기는 이 시각이 몇 시간 전일 수 있다. 그 사이에 바뀌었다면 변경분에 나왔을 것이므로 실제로는 더 최근까지 확인된 상태다. 그 "어디까지 확인했는지"(변환 워터마크)는 응답에 더하지 않는다 (2026.12.20): 화면이 충전기의 지금 상태와 기준 시각을 보여 주지 않기로 했다 (FR-09)
- 상태를 한 번도 보지 못한 충전기는 `status`가 `null`이다
- 조회는 `mart.charger`에서 시작한다. `charger_state`에는 전국의 충전기가 있고 마스터에 없는 충전기도 있다 (12장)

코드의 뜻:

- **코드 값과 뜻을 함께 준다** (`{"code", "label"}`). 뜻은 API가 붙인다. 웹에 표를 두면 앱이 같은 표를 또 만든다. 마트는 코드를 받은 그대로 저장한다 (6장)
- 표는 `backend/` 안에 둔다. `eonje/`를 import할 수 없고 (경계), `eonje/codes/`는 아직 비어 있다. 파이프라인이 코드표를 갖게 되면 같은 표가 두 곳에 있게 된다. 그때 한 곳(마트의 참조 테이블)으로 모을지 정한다 (12장)
- **이번에 뜻을 붙이는 것은 상태(`stat`)와 시설(`kind`)이다** (13장의 표). 커넥터(`chger_type`)는 `label`이 `null`이다. 표를 활용가이드에서 다시 옮겨야 한다. 자리는 미리 둔다: 나중에 값만 채우면 되고 모양이 바뀌지 않는다
- `label`은 활용가이드의 이름이다 (자료다). 화면의 문구는 웹이 `group`과 `code`로 정한다 ([web-design.md](./web-design.md)의 말투)
- **상태는 묶음(`group`)도 준다**: `available`(2), `occupied`(3, 6), `abnormal`(1, 4, 5, 9), `unknown`(0과 표에 없는 코드). 13장의 구분이다. 부르는 쪽은 `group`으로 분기한다
- **모르는 코드는 오류가 아니다.** `label`이 `null`이고 상태의 `group`은 `unknown`이다. 값은 받은 그대로 준다

이번에 넣지 않는 것:

- 충전기 한 대의 패턴(FR-12), 급속/완속별 히트맵(FR-13), 비는 시간대 요약(FR-07): 그때는 뒤의 둘이 P2였고 지금은 둘 다 P1이다 (2026.12.20). 화면 전에 더한다 (web-design.md 4장 "화면 전에 API에 더할 것")
- 비정상 지속 일수(FR-20): 집계(`agg_abnormal`)가 없다. 지금은 마지막 상태의 `group`이 `abnormal`인 것까지만 보인다
- 빈 충전기가 있을 확률(FR-40): 9단계
- **"여유 있어요, 보통이에요, 붐벼요"의 단계와 결론 문장** (단계의 이름은 처음에 "가기 좋아요"였다): 규칙을 정했다 (2026.12.20, [web-design.md](./web-design.md) 7장 "데이터 그림의 규칙"). 계산은 API의 몫이므로 화면 전에 응답에 필드로 더한다
- "보통 6대 중 4대"처럼 대수로 옮긴 값: 위와 같다. 칸마다, 목록의 줄마다, 속도마다 API가 문장으로 준다
- 요청 수 제한, CORS, 캐시 헤더, 요청 ID: 부르는 쪽이 아직 없다. 화면과 공개(8단계) 때 정한다

운영에 띄우는 범위:

- **이 PR에서 `eonje-backend`를 운영에 처음 띄운다.** compose의 프로필 `backend`를 빼고 배포 스크립트가 띄운다. 공개하지 않는다: 호스트에는 Tailscale 주소로만 연다 (`BACKEND_BIND`). 공개는 8단계다
- **운영 `.env`의 `DJANGO_ALLOWED_HOSTS`에 부르는 주소를 넣는다**: Tailscale IP, 그리고 이름으로 부를 것이면 그 호스트 이름. compose의 기본값(`localhost`, `127.0.0.1`, `backend`)에는 없어서, 넣지 않으면 그 주소로 온 요청이 모두 400이다. 배포는 이것을 잡지 못한다: 헬스체크는 늘 허용되는 `127.0.0.1`로 묻고, 배포의 설정 확인은 형식만 본다. 배포가 성공해도 띄운 뒤에 Tailscale 주소로 한 번 불러 봐야 안다 (리뷰에서 지적, 2026.12.16. 값은 2026.12.15에 넣었다. 11장)
- 쿼리 시간 제한은 5초 그대로 두고, 운영에서 상세 조회의 시간을 잰 뒤 고친다 (12장)
- 파이프라인 테이블을 읽는 코드의 테스트: 테스트의 임시 스키마에 픽스처가 `charger_state`를 만든다 (읽는 컬럼만). 실제 테이블의 정의는 `eonje/`의 모델에 있어 가져올 수 없다. 컬럼이 바뀌면 이 픽스처와 backend의 모델을 손으로 맞춰야 한다. 감수한다: 읽는 컬럼이 넷이고, 바뀌면 운영의 조회가 바로 실패해 드러난다

상세 조회로 만든 것 (2026.12.16. 개발 PC에서 확인했다. 운영에서 본 것은 아래 "운영 첫 기동"):

- **`GET /v1/stations/{stat_id}`를 만들었다.** `stations/`의 `selectors.py`(조회와 조립), `serializers.py`(이름 옮기기), `views.py`, `urls.py`, 그리고 `config/urls.py`의 `/v1/`. 응답의 모양과 이름은 위 규칙 그대로다. 테스트는 `tests/test_station_selectors.py`(DB)와 `tests/test_station_detail_api.py`(HTTP)다. `make backend-check`는 테스트 304개로 통과한다
- **쿼리 수는 정한 대로다** (테스트가 센다): 상세 한 번에 5번, 집계 기간(`agg_period`)이 없으면 4번, 없는 충전소는 1번, `stat_id`에 NUL이 있으면 0번
- **`charger_state`는 충전소 단위로 한 번에 읽는다.** `stat_id`로 그 충전소의 행을 모두 읽고 충전기와는 파이썬에서 맞춘다. 충전기마다 묻지 않는다. 실행 계획은 보지 않았다 (12장)
- **`OPTIONS`는 405다.** 규칙에는 "GET만"이라고만 적었는데, DRF는 `OPTIONS`에 기본으로 200과 뷰의 설명글(docstring)을 내보낸다. 뷰에서 받는 메서드를 `GET`과 `HEAD`로 좁혔다. `HEAD`는 200이다. 브라우저가 API를 직접 부르게 되면 CORS 사전 요청이 `OPTIONS`로 오므로 그때 다시 정한다 (12장)
- 시각 형식은 DRF 설정(`DATETIME_FORMAT`)으로 한 번에 정했다. `TIME_ZONE`이 UTC인 동안만 끝의 `Z`가 맞다
- serializer의 필드 이름 `label`은 DRF `Field`의 속성과 이름이 같아 mypy가 막는다. 실행에는 문제가 없어 그 줄만 `# type: ignore[assignment]`로 두었다

운영에 띄우려고 바꾼 것 (2026.12.16):

- **compose의 프로필 `backend`를 뺐다.** 배포 스크립트의 마지막 `up -d --wait --remove-orphans`가 backend도 띄우고 건강해질 때까지 기다린다. 띄우는 줄을 따로 넣지 않았다 (프로필 없는 `up`의 시험 실행(`--dry-run`)에서 backend가 만들고 기다리는 대상에 들어가는 것을 봤다)
- **배포가 이미지를 받은 직후 backend의 설정을 읽혀 본다** (`run --rm -T --no-deps --entrypoint python backend manage.py check`. 이미지의 시작 명령이 gunicorn이라 `--entrypoint`가 필요하다). backend가 설정을 읽지 못하면 `up --wait`는 Airflow까지 새 이미지로 바꾼 뒤에야 `unhealthy`로 끝난다. 그 전에 멈추게 했다. 개발 PC의 compose로 돌려 봤다: 정상 값에서 종료 코드 0, `DJANGO_ALLOWED_HOSTS`를 JSON이 아닌 값으로 두면 0이 아닌 코드로 끝나고 값은 출력되지 않는다. 형식이 틀린 것만 잡는다. 주소가 틀린 것(`BACKEND_BIND`가 Tailscale 주소가 아님)은 잡지 못한다
- **`DJANGO_SECRET_KEY`는 여전히 필수(`${VAR:?}`)로 걸지 않는다.** 걸면 개발 PC가 `DJANGO_DEBUG=1`만으로 돌지 못한다. 운영은 배포 스크립트가 맨 앞에서 본다 (8.3)
- **개발 PC의 `make up`도 backend를 띄운다.** 먼저 이미지(`make build`)와 `.env`의 `DJANGO_DEBUG=1` 또는 비밀 키가 있어야 한다. 없으면 `make up`이 `unhealthy`로 끝난다. CI는 `make up SERVICES=postgres`만 써서 영향이 없다. `make backend-up`·`make backend-down`은 backend만 다시 띄우거나 내릴 때 쓴다
- **프로필이 있던 sha로 롤백하면 backend는 내려가지 않는다.** 옛 compose 파일에서는 backend가 프로필 아래에 있어 `up --remove-orphans`가 떠 있는 backend를 건드리지 않는다 (개발 PC에서 시험 실행으로 확인). 새 이미지인 채로 계속 돈다. 내리려면 노드에서 손으로 내린다

새 이미지의 컨테이너에서 본 것 (2026.12.16, 개발 PC, `curl`):

| 요청 | 응답 |
|---|---|
| `GET /healthz` | 200 |
| `GET /v1/stations/NOPE` (없는 충전소) | `404 station_not_found` |
| `GET /v1/stations/A%00B` (NUL) | `404 station_not_found` |
| `POST /v1/stations/NOPE` | `405 method_not_allowed` |
| `GET /v1/stations/NOPE/` (끝에 `/`) | Django의 디버그 HTML 404 |

- 마지막 줄은 개발 PC의 컨테이너가 `DJANGO_DEBUG=1`로 돌아서다. 디버그가 꺼진 테스트에서는 JSON `404 not_found`였다. 운영은 디버그를 켜지 않으므로 JSON일 것으로 봤고, 운영에서 JSON 404였다 (아래)
- 컨테이너 메모리는 111.5MiB였다 (`docker stats`. gunicorn 워커 2개, 요청 몇 번 뒤)
- **실제 충전소의 200 응답은 컨테이너에서 보지 못했다.** 그 PC의 마트와 `charger_state`가 0행이었다. 200은 테스트가 넣은 행으로만 확인했다. 응답 시간과 크기, 5초 제한이 맞는지는 운영에서 잰다 (아래)

운영 첫 기동 (2026.12.16, #53의 머지. eonje-a):

| 배포의 단계 | 시각 (KST) | 결과 |
|---|---|---|
| backend 설정 확인 | 21:27:52 | `System check identified no issues` |
| 마트 마이그레이션 | 21:28:04 | `Applying pipeline.0001_initial... OK` (상태만 적는다. 테이블은 바뀌지 않는다) |
| backend 컨테이너 시작 | 21:28:09 | |
| 헬스체크 통과 | 21:28:27 | 시작 18초 뒤 |
| 배포 끝 | 21:29:16 | 배포 작업 전체 2분 13초 |

- 배포 로그에서 읽었다. 전날 노드에 넣은 `BACKEND_BIND`와 `DJANGO_ALLOWED_HOSTS`로 설정 확인과 기동을 통과했다. 노드에서 손댄 것이 없다
- 띄운 뒤 노드에서 본 것 (21:31, 확인 스크립트): 컨테이너 `healthy`, 조회 프로세스의 `statement_timeout`은 `5s`, `search_path`는 `mart,public`. 호스트 포트는 Tailscale 주소에서 `/healthz`가 200이고 `127.0.0.1`에서는 연결이 거부된다
- 없는 충전소는 `404 station_not_found`, `POST`는 `405 method_not_allowed`, 끝에 `/`를 붙인 주소는 JSON 404였다

실제 충전소의 응답 (같은 때, 컨테이너 안에서 `127.0.0.1`로 다섯 번씩 두 벌. 잰 값):

| 충전소 | 충전기 | 응답 크기 | 시간 (연결을 다시 쓴 호출) | 첫 호출 |
|---|---|---|---|---|
| 충전기가 가장 많은 곳 | 100대 | 45,426바이트 | 15~16ms | 85ms |
| 아무 곳 | 4대 | 22,092바이트 | 10~11ms | 14ms |
| 집계가 없는 곳 | 0대 | 732바이트 | 7~9ms | 8ms |
| 없는 충전소 | | 69바이트 | 3~5ms | 9ms |

- **가장 큰 충전소도 16ms다.** 5초 제한의 300분의 1쯤이다. 예상(수십 ms 안쪽)과 맞았다. 첫 호출의 85ms는 DB 접속을 맺는 시간이다 (접속을 다시 쓴다. "조회 서버의 DB 접속")
- 응답 크기의 대부분은 168칸이다 (약 22KB). 충전기 한 대는 약 230바이트다 (계산: (45,426 − 22,092) ÷ 96)
- 칸은 168개였고 부족한 칸은 없었다. 기간은 2026.11.18~12.15, `computed_at`은 그날 새벽 자동 실행의 시각(`2026-12-15T19:01:29Z`)이다. 집계가 없는 충전소는 200에 `occupancy: null`, `output_kw`는 `{min: null, max: null}`이었다
- 충전기의 `observed_at`은 충전기마다 크게 달랐다. 큰 충전소의 첫 충전기는 그날 03:11(마스터 수집)이 마지막 보고여서 18시간 전이었고, 다른 충전소는 13:20이었다 (12장 "언제 기준")
- 컨테이너 메모리는 117MiB였다 (`docker stats`, 요청 수십 번 뒤. 개발 PC 111.5MiB)
- **보지 못한 것**: `occupancy.session_count`와 `occupancy.avg_session_seconds`의 운영 값 (확인 스크립트가 다른 이름으로 읽었다. 테스트는 본다). 동시 요청에서의 시간. 호스트 밖(Tailscale의 다른 기기)에서 부른 시간. 실행 계획

**충전소 목록의 규칙 (2026.12.16 결정).** `GET /v1/stations`. 찾기 화면의 목록이 쓴다 (FR-01, FR-03. [web-design.md](./web-design.md) 7장 "충전소 한 줄"). 만들었다 (2026.12.17, 아래 "목록 조회로 만든 것").

```json
{
  "count": 42, "page": 1, "page_size": 20,
  "now": {"dow": 3, "hour": 18},
  "period": {"start": "2026-11-18", "end": "2026-12-15", "weeks": 4, "min_observable_weeks": 2, "computed_at": "2026-12-15T19:01:29Z"},
  "results": [
    {
      "id": "ME000001", "name": "…", "address": "…",
      "lat": 37.5, "lng": 127.0, "sigungu_code": "41135",
      "facility": {"code": "H0", "label": "공동주택"},
      "charger_count": {"total": 6, "fast": 2, "slow": 4},
      "occupancy": {"today": [0.12, 0.08, null, 0.31]}
    }
  ]
}
```

(`today`는 24개다. 위에서는 줄였다.)

거르기:

| 파라미터 | 뜻 | 마트의 컬럼 |
|---|---|---|
| `sigungu_code` | 시군구 코드. 쉼표로 여러 개 | `station.zscode` |
| `facility` | 시설 코드(대분류). 쉼표로 여러 개 | `station.kind` |
| `speed` | `fast` 또는 `slow`. 그 종류의 충전기(삭제 표시 아님)가 하나라도 있는 충전소 | `charger.speed` |
| `restricted` | `false`면 이용 제한이 없는 충전소만, `true`면 제한이 있는 충전소만 (2026.12.20) | `station.limit_yn` |
| `q` | 검색어. 이름과 주소에서 찾는다 (2026.12.20, 아래 "찾기에 더한 것") | `station.stat_nm`, `station.addr` |

- FR-01의 필터 넷 중 셋이다. 출력(kW)은 넣지 않는다. 화면의 그림에도 없다
- 한 파라미터 안의 여러 값은 "또는"이고, 파라미터끼리는 "그리고"다
- 필터가 없으면 서빙하는 지역의 충전소 전부다. 필터를 강제하지 않는다
- **이름은 응답의 이름이다** (`sigungu_code`, `facility`). 컬럼 이름으로 옮기는 곳은 입력을 읽는 serializer 하나다. selector는 모델의 이름만 받는다
- 없는 시군구나 시설 코드는 오류가 아니다. `200`에 빈 목록이다 (거른 결과가 없는 것이다)
- 빈 값(`?facility=`)은 주지 않은 것으로 본다. 같은 이름을 되풀이하면 마지막 것만 본다. 여러 값은 쉼표로만 받는다
- 모르는 파라미터는 무시한다. 나중에 더할 이름(`bbox`, `q`, `sort`)을 미리 막지 않는다
- **지도 범위(`bbox`)는 넣지 않는다.** 지도는 페이지 없이 범위 안 전부를 가벼운 모양으로 받아야 해서 요구가 다르고 지도 키도 없다. 파라미터를 더하는 것이라 버전이 그대로다. 검색(`q`, FR-02)은 처음에 P2라 넣지 않았고 2026.12.20에 더한다 (아래 "찾기에 더한 것")

나누기와 순서:

- **`page`(1부터, 기본 1)와 `page_size`(1~100, 기본 20)다.** 응답에 `count`(거른 뒤의 전체 수), `page`, `page_size`를 함께 준다. 화면이 "충전소 42곳"을 적는다
- 다음 페이지의 링크는 주지 않는다 (위 규칙. HATEOAS를 쓰지 않는다). 부르는 쪽이 `count`와 `page_size`로 계산한다
- 커서 방식은 쓰지 않는다. 마트는 하루 한 번만 바뀌고 충전소는 1만 3천 곳이라 건너뛰기(offset)의 비용이 작다. 화면은 전체 수가 필요하다. 운영에서 재니 마지막 페이지가 1.8초였다. 건너뛰기가 아니라 정렬 규칙 탓이었고 규칙을 바꾸면 40ms대다 (아래 "목록 조회의 운영 측정"). 커서를 쓰지 않는다는 결정은 그대로다
- **끝을 넘은 페이지는 `404`가 아니라 `200`에 빈 `results`다.** 목록이라는 자원은 있다. DRF의 페이지 도구는 `404`를 주므로 쓰지 않고 selector에서 자른다
- **순서는 이름, 그다음 `id`로 고정한다.** 이름이 없는 충전소는 맨 뒤다. 페이지를 넘겨도 줄이 겹치거나 빠지지 않는다
- **이름은 한국어 정렬 규칙 `ko-x-icu`로 비교한다** (2026.12.17에 고쳤다. 처음에는 DB의 기본 규칙을 따랐다). 순서는 기호, 숫자, 한글(가나다), 영문(대소문자 함께)이다. 규칙은 목록 쿼리의 `ORDER BY`에만 건다. 컬럼과 DB의 기본값은 바꾸지 않는다: 마트 컬럼은 파이프라인과의 계약이고, 쿼리에 걸면 모델과 마이그레이션이 그대로다. 인덱스는 두지 않는다 (정렬이 40ms대다. 인덱스가 없으면 ICU의 버전이 바뀌어도 깨질 것이 없다. 버전이 바뀌면 경고는 나온다. 아래). 이유와 잰 값은 아래 "목록 조회의 운영 측정"에 있다
- "지금 한가한 순"과 거리순은 넣지 않는다. 앞의 것은 요구사항에 올릴지가 미결이고 ([web-design.md](./web-design.md) 9장) 뒤의 것은 사용자의 위치가 필요하다. 넣을 때는 `sort=`를 더한다

한 줄:

- 그림의 한 줄이 쓰는 것만 준다: 이름, 주소, 충전기 수, 하루 띠. 좌표는 지도와 길찾기에, 시설과 시군구는 고른 필터를 보여 주는 데 쓴다. 나머지(운영기관, 이용시간, 충전기 목록)는 상세에 있다
- 이름은 상세와 같다 (`id`, `name`, `address`, `lat`, `lng`, `sigungu_code`, `facility`, `charger_count`). 한 필드가 두 주소에서 다른 이름을 갖지 않는다. `facility`에는 `detail_code`를 넣지 않는다
- **`occupancy.today`는 오늘 요일(KST)의 0시~23시 점유율 24개다.** 하루 띠 한 줄이다. 값의 뜻과 계산은 상세의 `cells[].rate`와 같다 (소수 넷째 자리)
- **부족한 칸은 `null`이다** (FR-11. 판정은 상세와 같다). 상세의 `insufficient`를 따로 주지 않는다: 띠는 칸을 그리거나 빗금을 치는 것뿐이다
- **지금 칸의 값을 따로 주지 않는다.** `today[now.hour]`다. 같은 값을 두 자리에 두지 않는다
- **집계가 없는 충전소는 `occupancy`가 `null`이고 목록에서 빼지 않는다** (FR-03 "데이터 없음으로 구분 표시"). 삭제 표시가 아닌 충전기가 하나도 없는 충전소는 처음에 목록에 나왔고 (`charger_count.total`이 0) 2026.12.20부터 뺀다 (아래 "찾기에 더한 것")
- `occupancy`를 객체로 둔 것은 자리 때문이다. 단계("여유 있어요")는 정해졌고 (web-design.md 7장) 화면 전에 여기에 필드로 더한다
- `charger_count`는 상세와 같은 규칙으로 센다 (삭제 표시를 빼고, `speed`가 `null`이면 `total`에만)
- **`speed`로 걸러도 `charger_count`와 `occupancy`는 충전소 전체의 값이다.** 급속만 골라도 띠는 완속을 합친 패턴이다. 충전소의 집계가 아직 종류를 나누지 않는다. FR-13은 P1로 올렸고 (2026.12.20) 화면 전에 속도별 충전소 집계가 더해진다 (12장). **바뀌었다 (2026.12.22, 아래 "패턴에 더한 것")**: `speed`로 거르면 `occupancy`와 `summary`는 그 종류의 값이다. `charger_count`는 그대로 충전소 전체다
- 충전기의 현재 상태는 넣지 않는다. 이 서비스의 주 기능이 아니고 (FR-09) 넣으면 페이지마다 `charger_state`를 읽는다. 상세에 있다
- **단계와 문장("지금은 붐비는 시간이에요. 7시부터 한가해져요")은 넣지 않는다.** 상세와 같은 이유다. 기준값은 디자인 검토에서 정한다 (11장 7-2)

찾기에 더한 것 (2026.12.20 결정, 화면 전에 더하는 것의 첫 묶음. [web-design.md](./web-design.md) 4장 "화면 전에 API에 더할 것"):

- **검색 `q`는 이름과 주소의 부분 일치다.** 대소문자를 가리지 않는다. 띄어쓰기로 낱말을 나누고 **모든 낱말이 들어 있는 충전소만** 준다. 낱말마다 이름이나 주소 어느 쪽에 있어도 된다 ("강남 이마트"는 주소가 강남구이고 이름에 이마트가 있는 곳을 찾는다)
- **검색했을 때의 순서는 이름에 맞은 것이 먼저다.** 모든 낱말이 이름에 들어 있는 충전소가 앞이고, 그 안에서와 나머지에서는 이름순 그대로다 (`ko-x-icu`, 그다음 `id`). "강남"을 넣으면 주소가 강남구인 곳이 수천 곳이라 이름이 "강남…"인 곳이 묻힌다. `q`가 없으면 순서는 전과 같다
- 검색어는 앞뒤 공백을 뺀 1~50자다. 빈 값은 주지 않은 것으로 본다 (다른 파라미터와 같다). 50자를 넘으면 `400 invalid`다. `%`와 `_`는 글자 그대로 찾는다
- **검색용 인덱스는 두지 않는다.** 충전소가 1만 3천 곳이라 전체를 훑는다. 부분 일치의 인덱스(`pg_trgm`)는 DB 확장을 깔아야 한다. 운영에서 시간을 재고 정한다 (12장)
- **줄에 `restricted`를 준다** (상세와 같은 이름, 같은 규칙: `limit_yn`이 `Y`면 `true`, `N`이면 `false`, 그 밖은 `null`). 파라미터 `restricted=false`는 `limit_yn`이 `Y`가 아닌 충전소를 준다 (모르는 것은 제한이 없는 쪽에 둔다). `restricted=true`는 `Y`인 충전소다. 찾기의 "누구나 쓸 수 있는 곳만"이 `false`를 쓴다. 제한의 내용(`restriction_detail`)은 줄에 주지 않는다: 줄의 표시는 있다 없다뿐이다
- **삭제 표시가 아닌 충전기가 하나도 없는 충전소는 목록에서 뺀다.** 처음(2026.12.17)에는 빼지 않았다. 운영의 응답을 보니 열어도 보여 줄 것이 없는 줄이었다 (강남구 첫 100줄에 하나). `count`도 뺀 뒤의 수다. 상세(`/v1/stations/{id}`)는 그대로 열린다: 공유된 주소가 죽지 않는다. 필터가 없는 목록도 충전소마다 충전기가 있는지를 보게 되므로 수 세기의 시간을 운영에서 잰다 (12장)
- **필터의 선택지는 자원 둘이 준다: `GET /v1/districts`(시군구)와 `GET /v1/facilities`(시설 유형).** 응답은 둘 다 `{"results": [...]}`이고 항목은 `code`, `label`, `station_count`다 (`results`는 충전소 목록과 같은 이름이다). 파라미터와 페이지가 없다: 많아야 수십 줄이다. `code`는 충전소 목록의 `sigungu_code`와 `facility`에 그대로 넣는 값이다
  - **목록에 나오는 충전소(충전기가 있는 곳)에 실제로 있는 코드만** 준다. 고르면 0곳이 나오는 선택지를 화면에 두지 않는다
  - `station_count`는 다른 필터를 건 수가 아니라 전체에서 센 수다. 두 조건을 함께 건 수는 충전소 목록의 `count`가 답한다
  - 순서는 `label`의 가나다순이고 이름이 없는 코드는 맨 뒤다. 그 안에서는 `code`순이다. 줄은 DB가 아니라 파이썬에서 세운다: 이름이 DB에 없고 (코드표에서 붙인다), 코드표의 이름은 한글뿐이라 글자의 순서가 가나다순이다. 충전소 이름에 쓰는 `ko-x-icu`는 여기에 필요 없다 (2026.12.21에 고쳤다. 처음에는 `ko-x-icu`라고 적었다)
  - **코드가 없는 충전소(`zscode`나 `kind`가 NULL)는 어느 줄에도 세지 않는다.** 고를 값이 없어 선택지가 될 수 없다. 그래서 줄의 수를 다 더한 것이 충전소 목록의 전체 `count`보다 작을 수 있다 (운영에 그런 충전소가 있는지는 보지 않았다)
  - 읽는 곳은 `mart.station`과 `mart.charger`(충전기가 있는지)뿐이다. 집계 테이블을 읽지 않는다. 값은 `copy-dims`가 도는 하루 한 번만 바뀐다
- **처음(2026.12.20)에는 `GET /v1/station-filters` 하나로 정했다가 만들기 전에 바꿨다 (2026.12.21).** 응답이 `sigungu`와 `facility` 두 목록이었다. 바꾼 까닭: "필터"는 화면의 부품 이름이지 자원의 이름이 아니다 (`/v1/abnormal`과 `/v1/stats`를 물린 것과 같은 규칙이다. 위 "조회 API의 규칙"). 서로 다른 두 자원을 화면 하나의 필요로 묶은 것이었고, 나중의 "우리 동네"가 시군구 하나를 읽을 때 붙을 자리가 없었다 (`/v1/districts/{code}`가 그 자리다). 잃는 것은 찾기 화면이 한 번 대신 두 번 부르는 것이다. 둘 다 작고 하루에 한 번 바뀐다 (시간은 재지 않았다)
- **주소의 낱말은 영어다. 로마자로 적은 한국어를 주소에 쓰지 않는다** (`/v1/sigungu`가 아니라 `/v1/districts`). `regions`는 쓰지 않았다: 응답에 `sido_code`도 있어 시도인지 시군구인지 알 수 없다. 필드와 파라미터의 `sigungu_code`, `sido_code`는 그대로 둔다: 한국 행정 코드의 이름이고, `district_code`로 옮기면 어느 체계의 코드인지가 흐려진다. 그래서 `/v1/districts`의 `code`가 충전소의 `sigungu_code`다. district는 시군구다 (지금은 서울의 구, 지역을 넓히면 시와 군도 들어온다)
- **시군구의 이름은 backend의 코드표에 둔다** (`stations/codes.py`, 시설의 이름과 같은 방식). 서빙하는 지역인 서울의 25개 구다. 표에 없는 코드는 `label`이 `null`이고 오류가 아니다. 지역을 넓히면 표를 채운다 (12장의 "코드표가 두 곳에 생길 수 있다"와 같은 자리다)
- 이 묶음에 넣지 않은 것: `speed`로 걸렀을 때 그 속도의 하루 띠, 결론 문장과 빈 자리 문장, 고장 표시. 다음 PR이다

찾기에 더한 것으로 만든 것 (2026.12.21. 개발 PC에서 확인했다. 운영의 값은 아래 "찾기에 더한 것의 운영 측정"):

- 검색(`q`), `restricted`, 충전기가 없는 충전소 빼기는 2026.12.20에 만들었다 (`selectors.station_list`, 입력 serializer의 `SearchTermsField`와 `TrueFalseField`)
- **`GET /v1/districts`와 `GET /v1/facilities`를 만들었다.** 층은 다른 주소와 같다
  - 코드표: `stations/codes.py`의 `DISTRICT_LABELS`(서울 25개 구)와 `district_label`. 코드는 법정동 코드의 앞 다섯 자리다
  - 조회: `selectors.districts`와 `selectors.facilities`. 둘 다 묶어 세는 `_count_by`(쿼리 한 번)와 이름을 붙이고 줄을 세우는 `_code_counts`(DB를 읽지 않는다)를 쓴다. 다른 것은 컬럼과 코드표뿐이다
  - 응답: `CodeCountListSerializer` 하나를 두 주소가 쓴다. 뷰는 `DistrictListView`와 `FacilityListView`이고 입력 serializer가 없다 (파라미터가 없다. 주어도 읽지 않는다)
- **"목록에 나오는 충전소"의 조건을 한 곳에 뒀다** (`selectors._alive_chargers`: 삭제 표시가 아닌 충전기가 하나라도 있다). 충전소 목록과 두 선택지가 같은 함수를 쓴다. 조건이 두 곳에 있으면 선택지의 수와 눌렀을 때의 `count`가 어긋난다. 테스트가 이것을 고정한다: 줄의 `code`로 충전소 목록을 거른 `count`가 그 줄의 `station_count`와 같다
- 쿼리는 주소마다 한 번이다 (테스트가 고정한다). `EXISTS` 하위 쿼리로 충전기가 있는지를 보고 `GROUP BY`로 센다. 충전소마다 충전기를 한 번씩 찾는 것이라 충전소 목록의 수 세기와 같은 무게일 것으로 본다 (추정. 운영에서 잰다, 12장)
- 개발 PC에서 본 것 (임시 스키마, 충전소 셋): `{"results":[{"code":"11680","label":"강남구","station_count":1}, …, {"code":"99999","label":null,"station_count":1}]}`. 빈 DB는 `{"results":[]}`다. `POST`, `PUT`, `DELETE`, `OPTIONS`는 `405`이고 `Allow`가 `GET, HEAD`다. 끝에 `/`를 붙이거나 코드를 붙인 주소(`/v1/districts/11680`)는 `404 not_found`다
- **보지 못한 것**: 실제 데이터의 응답과 시간 (이 PC의 마트는 비어 있다). 코드표의 25개 가운데 일곱(종로, 중, 도봉, 서대문, 강서, 관악, 서초)만 `tests/fixtures`의 실제 응답에서 `zscode`와 주소를 짝지어 봤다. 나머지 열여덟은 행정 코드표를 옮긴 것이고 데이터와 대조하지 않았다 (12장)
- 테스트는 576개다. 선택지의 것은 `tests/test_station_codes.py`(코드표), `tests/test_station_selectors.py`(세기와 순서), `tests/test_station_filter_api.py`(HTTP)에 있다

찾기에 더한 것의 운영 측정 (2026.12.21, #62의 머지 뒤. eonje-a. backend 컨테이너 안에서 `127.0.0.1`로 세 번씩 불러 가장 빠른 값. 잰 값). 목록에 나오는 충전소는 13,060곳이다.

| 요청 | 거른 수 | 응답 크기 | 시간 |
|---|---|---|---|
| 필터 없음 | 13,060 | 9,215바이트 | 90.5ms |
| 마지막 페이지 (`page=650`) | 13,060 | 8,941바이트 | 121.7ms |
| `restricted=false` | 6,262 | 9,114바이트 | 79.6ms |
| `speed=fast` | 2,265 | 9,332바이트 | 57.8ms |
| `q=강남` | 1,113 | 9,203바이트 | 62.8ms |
| `q=이마트 강남` | 1 | 602바이트 | 45.9ms |
| `q=tower` | 8 | 3,612바이트 | 49.2ms |
| `q=zzzz` (맞는 것이 없다) | 0 | 197바이트 | 21.3ms |
| **`q=구` (모든 충전소가 맞는다)** | 13,060 | 9,004바이트 | **168.6ms** |
| `GET /v1/districts` | 25줄 | 1,445바이트 | 42.3ms |
| `GET /v1/facilities` | 11줄 | 591바이트 | 45.3ms |

- **검색 인덱스는 두지 않는다.** 가장 느린 것이 169ms로 제한(5초)의 30분의 1이다. 가장 느린 경우는 검색어가 모든 충전소에 맞을 때다: 1만 3천 곳 모두에 "이름에 맞았는가"를 계산해 정렬한다. 충전기가 있는지의 표시를 마트에 두는 것도 하지 않는다
- 2026.12.17의 측정(위 "목록 조회의 운영 측정")과는 재는 법이 달라(그때는 다섯 번의 범위, 이번은 세 번 중 가장 빠른 값) 나란히 견주지 않는다. 이 표가 다음에 목록에 쿼리를 더할 때의 기준이다
- **시군구 코드표가 운영의 데이터와 맞는다.** 25줄이고 `label`이 `null`인 줄이 없다. 구마다 그 코드로 거른 목록의 첫 충전소 주소가 표의 구 이름과 같았다 (25곳 모두). 줄마다 `station_count`가 그 코드로 거른 목록의 `count`와 같고, 더하면 13,060으로 목록 전체와 같다 (`zscode`가 없는 충전소가 없다)
- **시설 코드 `BO`가 있다** (영문 O. 11곳, `label`은 `null`). `B0`(주차)을 잘못 적은 것으로 보인다 (추정. 원본이 그렇게 온다). 코드는 받은 그대로 두고 고쳐 넣지 않는다. 표에 없는 코드라 맨 뒤에 나온다. 화면의 필터가 이름 없는 선택지를 어떻게 다룰지는 화면 PR에서 정한다 (12장)
- 시설별 수를 더하면 13,029다. 시설 코드가 없는 충전소가 31곳이고 (계산) 시설 필터로는 찾을 수 없다

패턴에 더한 것 (2026.12.21 결정, 화면 전에 더하는 것의 둘째 묶음. 브랜치 `feat/station-sentences`. 규칙은 [web-design.md](./web-design.md) 7장 "데이터 그림의 규칙"이고 여기서는 응답의 모양과 경계를 정한다. 만들었다 (2026.12.22, 아래 "패턴에 더한 것으로 만든 것")):

상세에 더하는 것 (있는 필드는 그대로다):

```json
{
  "abnormal_count": 1, "out_of_service": false,
  "conclusion": {
    "all": null,
    "weekday": {"kind": "busy", "text": "평일은 밤 10시부터 아침 8시까지 붐벼요", "highlight": "밤 10시부터 아침 8시까지"},
    "weekend": {"kind": "quiet", "text": "주말은 낮 11시부터 밤 9시까지 한가해요", "highlight": "낮 11시부터 밤 9시까지"}
  },
  "days": [{"dow": 1, "kind": "busy", "text": "밤 10시부터 아침 8시까지 붐벼요", "highlight": "밤 10시부터 아침 8시까지"}],
  "occupancy": {
    "cells": [{"dow": 1, "hour": 0, "rate": 0.4167, "level": 3, "free_text": "보통 9대 중 5대가 비어 있어요"}]
  },
  "by_speed": {
    "fast": {"charger_count": 2, "conclusion": {}, "days": [], "occupancy": {}},
    "slow": null
  }
}
```

목록의 줄에 더하는 것:

```json
{
  "abnormal_count": 0, "out_of_service": false,
  "summary": {"kind": "free", "text": "보통 9대 중 5대가 비어 있어요"},
  "occupancy": {"today": [0.12, 0.08, null, 0.31], "today_levels": [2, 1, null, 3]}
}
```

- **단계는 `level` 1~5다.** 기준은 10, 30, 60, 80%이고 부족한 칸은 `null`이다. 목록은 `today`와 나란한 `today_levels` 24개다. "여유 있어요, 보통이에요, 붐벼요"는 주지 않는다: 범례에만 쓰이는 화면의 글이다. 기준값은 API에만 둔다
- **문장은 `kind`, `text`, `highlight` 셋이다.** `text`는 화면에 그대로 쓰는 한국어 문장이다. `kind`는 화면이 갈라 쓰는 코드이고 한번 내보낸 값은 바꾸지 않는다 (오류의 `reason`과 같은 약속이다): `busy`, `quiet`, `mostly_free`, `mostly_full`, `all_day`, `no_data`, `out_of_service`, 그리고 빈 자리 문장의 `free`. `highlight`는 `text` 안에서 밑줄을 칠 부분(시간의 구간)이고 없으면 `null`이다. 화면이 문장을 쪼개 찾지 않는다
- **`conclusion`은 `all`, `weekday`, `weekend` 셋의 자리다.** 평일과 주말의 문장이 같으면 `all`만 있고 둘은 `null`이다. 다르면 `all`이 `null`이고 둘이 있다 ("평일은 …", "주말은 …"). **오늘 쪽을 고르는 것은 화면이다**: API가 고르면 금요일 밤에 캐시된 페이지가 토요일에 틀린다. 죽은 충전소와 집계가 없는 충전소는 `all`에 그 문장이 온다 (`occupancy`가 `null`이어도 `conclusion`은 있다. 그래서 `occupancy` 안이 아니라 밖에 둔다)
- **`days`는 요일마다의 한 문장 일곱이다** ("요일별로 글로 보기", FR-07). 요일 하나에 결론 문장의 규칙을 쓴다. 집계가 없으면 `null`이다
- **공휴일은 가리지 않는다.** 평일은 월~금, 주말은 토·일이다. 집계가 요일로만 나뉜다 (공휴일은 나중의 후보다, web-design.md 9장)
- **빈 자리 문장은 칸마다 `free_text`로 준다** (상세). 부족한 칸은 `null`이다. 목록의 줄은 지금 칸의 것을 `summary`로 준다. `summary`는 죽은 충전소와 집계가 없는 충전소, 지금 칸이 부족한 충전소에서도 있다 (`kind`가 `out_of_service`, `no_data`). 줄마다 한마디가 늘 있어야 화면이 빈 줄을 만들지 않는다
- **"8대 중 5대"의 8은 삭제 표시가 아닌 충전기 전부다** (`charger_count.total`). 지금 고장인 대수를 빼지 않는다: 비율이 그 대수로 계산된 값이다. 고장은 `abnormal_count`가 따로 말한다. 속도별은 그 종류의 대수다
- **`by_speed`는 `fast`와 `slow`의 자리다.** 값은 그 종류의 충전기만으로 만든 `charger_count`(정수), `conclusion`, `days`, `occupancy`이고 모양은 충전소 전체의 것과 같다. 그 종류의 집계가 없으면 `null`이다. 화면은 둘 다 있을 때만 전환을 보여 준다. 읽는 곳은 `agg_station_speed_hourly`다 (6장 "속도별 충전소 집계"). 출력을 모르는 충전기는 전체에만 들어 있다
- **목록을 `speed`로 거르면 `today`, `today_levels`, `summary`가 그 종류의 것이다.** `charger_count`는 그대로 충전소 전체다 (안에 `fast`와 `slow`가 있다). 위 "한 줄"의 "`speed`로 걸러도 충전소 전체의 값이다"가 이것으로 바뀐다
- **`abnormal_count`는 마지막 상태의 묶음이 `abnormal`인 충전기의 수다** (1·4·5·9, 13장). 상태를 한 번도 보지 못한 충전기는 세지 않는다. 삭제 표시인 충전기도 세지 않는다
- **`out_of_service`는 죽은 충전소다**: 충전기가 모두 `abnormal`이고 기간 안에 찬 시간이 0이다 (집계가 없는 곳도 든다). 충전소 전체에만 있고 속도별로는 두지 않는다. 모두 비정상이어도 기간 안에 쓰인 곳은 `false`이고 패턴을 그대로 준다 (web-design.md 7장)
- 쿼리: 상세는 한 번 는다 (속도별 집계). 목록은 그 페이지 충전소의 `charger_state`를 읽는 한 번이 늘고, 충전기가 모두 비정상인 충전소가 그 페이지에 있을 때만 찬 시간의 합을 읽는 한 번이 더 든다. 기준은 위 "찾기에 더한 것의 운영 측정"의 값이다
- **기준값은 규칙 모듈의 상수다.** 환경 변수로 두지 않는다: 설정이 아니라 설계이고 바꾸면 이 문서와 함께 바뀐다. 문장은 새 규칙 모듈 `stations/sentences.py`가 만든다 (DB를 읽지 않는다, "backend의 층"). 단계는 `stations/occupancy.py`에 둔다
- **"붐벼요"의 기준(붐비는 때의 평균 30%)은 만든 뒤에 센다.** 규칙의 코드가 생기면 운영의 backend 컨테이너에서 읽기만 하는 스크립트로 `kind`마다 충전소 수를 세고, 그 값을 보고 기준을 정한다 (web-design.md 9장). 셌고 정했다 (2026.12.22, 아래 "패턴에 더한 것의 운영 측정")
- 응답이 커진다. 칸마다 문장이 붙어 상세가 168개, 섞인 충전소는 504개다. 30~40KB가 늘 것으로 본다 (추정). 만든 뒤 잰다
- **교체에서 테이블을 잠그는 순서를 바꾼다** (6장 "속도별 충전소 집계"가 이 PR로 넘긴 것). 지금은 충전기, 충전소, 속도별 순서라 가장 많이 읽히는 `agg_station_hourly`를 잠근 채 속도별 테이블의 잠금을 기다린다. 먼저 잠근 테이블일수록 오래 잠겨 있으므로 덜 읽히는 것부터 잠근다: 충전기(API가 읽지 않는다), 속도별, 충전소. `load/occupancy.py`의 `TABLES` 순서다. 2026.12.22부터의 `mart replace:` 줄(가장 긴 잠금 대기)을 보고 한다
- 만드는 순서: ① 이 규칙 ② 단계 ③ 고장의 수와 죽은 충전소 ④ 속도별 패턴 (상세와 목록) ⑤ 빈 자리 문장 ⑥ 결론 문장과 요일별 글 ⑦ 잠그는 순서 ⑧ 운영에서 `kind`마다 세고 기준을 정한 뒤 문서. ④까지만으로도 머지할 수 있는 순서다. ⑦까지 만들었고 ⑧은 둘로 나눴다 (2026.12.22, 아래)

패턴에 더한 것으로 만든 것 (2026.12.22. 개발 PC에서 확인했다. 운영의 값은 아래 "패턴에 더한 것의 운영 측정"):

- **단계**: `occupancy.LEVEL_BOUNDS`(10, 30, 60, 80%)와 `level`, `levels`. 응답에 나가는 반올림한 점유율로 가른다: 받은 쪽이 `rate`로 다시 갈라도 같은 단계다. 기준값과 같은 점유율은 위 단계다
- **고장의 수와 죽은 충전소**: 세는 것은 `selectors._abnormal_count`, 판정은 `occupancy.is_out_of_service`다
  - 목록은 충전기를 DB에서 묶어 세던 쿼리를 키(`station_id`, `charger_id`, `speed`)를 읽는 쿼리로 바꿨다. `charger_state`에는 마트에 없는 충전기와 삭제 표시인 충전기도 있어서, 어느 상태가 목록의 충전기 것인지 파이썬에서 맞춘다
  - 문서에 없던 경우를 정했다: 충전기가 하나도 없는 충전소는 `out_of_service`가 `false`다. 죽은 것이 아니라 보여 줄 것이 없는 것이다 (목록에는 나오지 않고 상세에서만 생긴다)
- **속도별 패턴**: 상세는 `agg_station_speed_hourly`를 한 번 더 읽어 `by_speed`에 담는다 (`selectors.BySpeed`, `SpeedPattern`). 목록은 `speed`를 주면 충전소 전체의 집계 대신 그 종류의 집계를 읽는다. 읽는 테이블만 바뀌어 쿼리 수는 같다. 칸을 만드는 코드(`_occupancy`, `grid`, `day_strip`)는 그대로 쓴다: 두 집계의 값 정의가 같아 받는 타입만 넓혔다 (`occupancy.Measures`)
  - `speed`로 걸렀는데 그 종류의 오늘 요일 집계가 없으면 `occupancy`가 `null`이다. 충전소 전체의 집계가 있어도 그렇다
- **빈 자리 문장**: 새 규칙 모듈 `stations/sentences.py`의 `free_text`와 `summary`다. 점유율을 만분의 일 정수로 옮겨 계산한다: 0.25, 0.75 같은 경계가 소수 계산의 오차로 흔들리지 않는다
  - 칸에 문장을 붙이는 것은 selector다 (`selectors.PatternCell`: 칸과 그 문장). `occupancy.py`는 문장을 모른다: 결론 문장이 `occupancy.py`의 값을 받아야 해서, 반대 방향으로도 엮으면 두 규칙 모듈이 서로를 import한다
  - 문서에 없던 경우를 정했다: 충전기 수가 0인데 점유율이 있으면 (집계와 충전기 목록이 어긋난 날) 문장이 없다 (`free_text`는 `null`, `summary`는 `no_data`). 죽은 충전소를 `speed`로 거른 목록에서도 `summary`는 `out_of_service`다
  - **`kind`는 마트의 시설 코드 컬럼과 이름이 같다.** 그대로 두기로 했다 (2026.12.22): 컬럼을 내보낸 것이 아니라 이름이 우연히 같은 것이고, 시설 코드는 `facility.code`로 나간다. 응답의 키에 컬럼 이름이 없는지 보는 테스트의 금지 목록에서 `kind`를 뺐다. 시설 컬럼이 `kind`라는 키로 새는 것은 이제 키 집합을 고정한 테스트들이 잡는다
- **결론 문장과 요일별 글**: `occupancy.profile`이 요일 묶음의 시간별 점유율 24개를 만들고 (초의 합 ÷ 초의 합, 부족한 칸은 뺀다), `sentences.conclusion`과 `day_sentence`가 그 24개를 받아 문장으로 옮긴다. `sentences.py`는 숫자만 받고 집계 행을 모른다. 모양을 가르는 일(`_shape`)과 말로 옮기는 일(`_sentence`)을 나눴다: 평일과 주말이 같은지는 문장이 아니라 모양으로 견준다
  - 시안([web-design/data-rules.html](./web-design/data-rules.html))의 계산을 옮겼고 넷을 다르게 했다
    - 평일과 주말의 구간이 "2시간 안에서 맞는가"를 하루를 돌아서 잰다. 시안은 시각을 그냥 빼서 23시와 0시가 23시간 차이였다
    - 높은 값과 낮은 값의 차를 넷째 자리로 맞춘 뒤 15%p와 견준다. 0.45 − 0.30이 0.15000000000000002가 되어 경계가 흔들린다
    - 묶음의 시간별 값은 비율의 평균이 아니라 초의 합 ÷ 초의 합이다 (web-design.md 7장이 정한 것이다. 시안은 응답에 비율만 있어 평균했다)
    - 죽은 충전소는 `by_speed`의 결론도 죽은 충전소 문장이다. `out_of_service` 필드는 충전소 전체에만 두지만, 죽은 충전소는 어느 종류로 봐도 죽은 충전소다
  - `conclusion`과 `days`는 상세에서 `now` 다음, `by_speed` 안에서는 `charger_count` 다음에 있다
  - **죽은 충전소에서는 `conclusion`만 쓴다** (2026.12.22, 리뷰에서 지적). 죽은 충전소는 찬 시간이 0이라, 집계 행이 있으면 `days`가 일곱 줄 모두 "거의 늘 여유 있어요"이고 칸은 전부 1단계에 `free_text`가 "보통 N대가 모두 비어 있어요"다. 결론("지금은 충전기가 모두 고장 상태예요")과 반대로 읽힌다. API는 그 값을 바꾸지 않는다: 계산한 그대로이고, 바꾸려면 같은 문장을 일곱 줄과 칸마다 되풀이해야 한다. `out_of_service`가 `true`이면 화면이 `days`, `occupancy`, `by_speed`의 패턴을 그리지 않는다 (web-design.md 7장 "결론 문장"의 1). 목록의 `summary`는 API가 이미 죽은 충전소 문장으로 준다
- **잠그는 순서**: `eonje/load/occupancy.py`의 `TABLES`를 충전기, 속도별, 충전소 순서로 바꿨다. 순서를 고정하는 Spark 테스트 둘을 더했다 (전에는 테이블을 집합으로만 견줘서 순서를 지키는 테스트가 없었다)
- 쿼리 수 (테스트가 고정한다). 문장과 단계는 이미 읽은 행으로 계산해서 쿼리를 늘리지 않는다

| | 평소 | 집계 기간이 없을 때 | 그 밖 |
|---|---|---|---|
| 상세 | 6번 (전에는 5번. 종류별 집계가 늘었다) | 4번 | 없는 충전소는 1번 |
| 목록 | 6번 (전에는 5번. 충전기의 상태가 늘었다) | 5번 | 충전기가 모두 비정상인 충전소가 그 페이지에 있으면 한 번 더. 줄이 없는 페이지는 2번 |

- 개발 PC에서 본 것 (임시 스키마, 지어낸 값):
  - web-design.md 7장의 오피스텔 문장이 그대로 나온다: "평일은 밤 10시부터 아침 8시까지 붐벼요", "주말은 낮 11시부터 밤 9시까지 한가해요". `highlight`는 "밤 10시부터 아침 8시까지"다
  - 급속 1대와 완속 2대인 충전소의 같은 시간: 전체 0.5(3단계), `speed=fast` 1.0(5단계), `speed=slow` 0.1(2단계)
  - 9대인 충전소의 한마디는 "보통 9대 중 5대가 비어 있어요"이고, `speed=fast`이면 급속 2대로 "보통 2대 중 1대가 비거나 다 차 있어요"다
  - 상세의 응답은 칸이 336개(전체와 급속)일 때 65,138바이트였다 (잰 값, 압축 전). **위의 "30~40KB가 늘 것"과 견줄 수 없다**: 이 변경 전의 크기를 재지 않았다. 섞인 충전소(칸 504개)는 이보다 크다. 운영에서 앞뒤를 함께 쟀다 (아래 "패턴에 더한 것의 운영 측정")
- **⑧을 둘로 나눴다.** 위 "만드는 순서"는 운영에서 세고 기준을 정한 뒤 문서를 쓰는 한 커밋이었다. 세는 일은 이 코드가 운영 이미지에 있어야 쉽다 (backend 컨테이너에서 바로 센다). 그래서 문서를 먼저 쓰고 머지한 뒤, 운영에서 세고 기준값을 고치는 PR을 따로 낸다. 화면이 아직 없어 문장을 보는 사람이 없고, 기준값을 고쳐도 `kind`의 값은 그대로다
- 테스트는 776개다 (backend). 문장의 것은 새 파일 `tests/test_station_sentences.py`에 있고 DB를 쓰지 않는다

패턴에 더한 것의 운영 측정 (2026.12.22, #64의 머지 뒤. eonje-a. backend 컨테이너에서 읽기만 하는 스크립트로 마트의 집계 행 전부에 규칙 모듈을 돌려 셌다. 스크립트는 저장소에 넣지 않았다. 센 값. 집계 기간은 2026.11.24~12.21, 충전소 13,068곳, 충전기 76,357대).

결론 문장의 종류 (죽은 충전소 717곳을 뺀 뒤, 말한 문장의 수. 평일과 주말을 나눠 말하는 곳은 둘로 센다):

| 종류 | 충전소 전체 | 급속 | 완속 |
|---|---|---|---|
| `mostly_free` | 7,605 (43.2%) | 1,737 (66.3%) | 6,447 (40.5%) |
| `busy` | 5,562 (31.6%) | 703 (26.8%) | 5,110 (32.1%) |
| `quiet` | 3,843 (21.8%) | 105 (4.0%) | 3,794 (23.8%) |
| `all_day` | 490 (2.8%) | 62 (2.4%) | 448 (2.8%) |
| `mostly_full` | 97 (0.6%) | 11 (0.4%) | 96 (0.6%) |
| `no_data` | 26 (0.1%) | 2 (0.1%) | 24 (0.2%) |

- 한 종류에 몰리지 않았다. 규칙을 다시 보지 않는다. 한 문장으로 말하는 곳이 7,796곳(59.7%, 죽은 충전소를 넣은 수), 평일과 주말을 나눠 말하는 곳이 5,272곳(40.3%)이다. 급속과 완속이 함께 있는 충전소는 754곳이다
- 충전기 수: 한 대뿐인 곳 2,046, 두 대 3,011, 세 대 2,213, 네 대 이상 5,798곳
- **"붐벼요"의 기준 30%는 그대로 둔다. 붐비는 때의 평균이 60% 미만이면 "이용이 많아요"라고 한다** (까닭은 web-design.md 7장 "결론 문장"). `busy` 문장 5,562개에서 붐비는 때의 평균은 30~40%가 1,875개, 40~50%가 1,445개, 50~60%가 995개, 60~80%가 1,042개, 80% 이상이 205개다: 60% 미만이 4,315개(77.6%)이고 이 문장들이 "이용이 많아요"가 된다. `kind`는 `busy` 그대로다. 30%를 40%로 올렸다면 `busy`가 3,687개로, 50%면 2,242개로 줄었다 (계산)
- `mostly_free`의 96.7%(7,356개)는 높은 값이 30% 미만이어서이고, 3.3%(249개)는 붐비는 때가 있지만 그때의 평균이 30% 미만이어서다
- **값이 없는 시간이 구간을 끊은 문장은 없다 (0건).** 말한 문장 가운데 값이 없는 시간이 하나라도 있는 것이 없었다. 한두 시간의 빈 곳을 이어서 보는 규칙은 두지 않는다
- 요일별 글 (86,457줄): `mostly_free` 48.2%, `busy` 34.7%, `quiet` 15.4%, `all_day` 1.1%, `mostly_full` 0.3%, `no_data` 0.3%
- **빈 자리 문장**: 두 대인 곳의 칸 470,792개와 세 대인 곳의 칸 358,840개에서 각각 42%가 사이로 말한다 ("1~2대", "2~3대", "1대가 비거나 다 차 있어요"). 세 대이고 8.3~25%이면 "3대 중 2~3대"다. 규칙대로이고 틀린 문장이 없어 그대로 둔다
- **죽은 충전소는 717곳이다** (5.5%). 충전기가 모두 비정상이지만 기간 안에 쓰여 패턴을 보여 주는 곳이 538곳이다. 기간 안에 찬 적이 없지만 죽은 충전소는 아닌 곳이 498곳이다: 이런 곳은 통신이 잠깐 끊겨도 죽은 충전소로 나온다. **잠깐 끊긴 곳이 섞였는지는 마트로 알 수 없다**: `charger_state`의 시각은 717곳 모두 하루 안이라 (볼 때마다 새로 적힌다) 비정상이 얼마나 이어졌는지를 말해 주지 않는다. 문장이 "지금은 충전기가 모두 고장 상태예요"라 어느 쪽이어도 틀리지 않는다. 지속 일수는 FR-20(P2)의 일이다

응답의 크기와 시간 (같은 스크립트가 컨테이너 안에서 `127.0.0.1`로 세 번씩 불러 가장 빠른 값. "앞"은 응답에서 새 필드를 뺀 계산값이다. 압축은 스크립트가 gzip으로 눌러 본 크기다):

| 상세 | 충전기 | 시간 | 크기 | 압축 | 앞 (계산) | 앞의 압축 |
|---|---|---|---|---|---|---|
| 충전기가 가장 많은 곳 | 100대 | 23.5ms | 90,840 | 6,093 | 45,446 | 3,098 |
| 섞인 곳 가운데 가장 큰 곳 | 84대 | 28.8ms | 118,007 | 6,755 | 41,595 | 2,980 |
| 한 종류, 3대 | 3대 | 21.7ms | 65,312 | 2,448 | 21,699 | 1,768 |

| 목록 | 거른 수 | 크기 | 시간 | 2026.12.21 |
|---|---|---|---|---|
| 필터 없음 | 13,068 | 12,852 | 88.4ms | 90.5ms |
| `page_size=100` | 13,068 | 63,083 | 118.9ms | |
| 650쪽 (`page=650`. 마지막은 654쪽이다) | 13,068 | 12,680 | 122.0ms | 121.7ms |
| `speed=fast` | 2,265 | 12,388 | 60.7ms | 57.8ms |
| `speed=slow` | 11,552 | 12,849 | 80.1ms | |
| `q=구` (모든 충전소가 맞는다) | 13,068 | 12,747 | 179.3ms | 168.6ms |

- **상세는 44~76KB가 늘었다. "30~40KB가 늘 것"이라는 추정보다 크다.** 칸마다의 문장이 추정보다 길고, 섞인 곳은 칸이 504개다. 압축하면 0.7~3.8KB가 는다: 같은 문장이 되풀이된다. **칸의 문장을 빼고 화면이 고른 칸만 묻는 길은 가지 않는다.** 운영의 길(Cloudflare, Next 서버)에서 실제로 압축되는지는 보지 않았다 (12장)
- **목록의 시간은 늘지 않았다.** 목록에 더한 쿼리(충전기의 키와 상태)는 잴 수 있는 차이를 내지 않았고, 가장 느린 것이 179ms로 제한(5초)과 멀다. 앞선 표("찾기에 더한 것의 운영 측정")의 "마지막 페이지"도 650쪽이었다: 그때 13,060곳의 마지막은 653쪽이다
- **상세는 느려졌다.** 충전기 100대인 충전소가 2026.12.17에 14~20ms였는데 (위 "운영 측정") 이번에는 세 번 가운데 가장 빠른 값이 23.5ms다. 재는 법이 달라 차이를 그대로 읽을 수는 없지만, 이번의 가장 빠른 값이 그때의 가장 느린 값보다 느리다. 응답이 두 배가 됐고 종류별 집계를 읽는 쿼리가 하나 늘었다. 제한(5초)과는 멀다. 다음에 상세를 바꿀 때의 기준은 이 표다
- **목록의 응답도 커졌다.** 필터 없는 첫 페이지가 9,215바이트(2026.12.21)에서 12,852바이트가 됐다 (39%). 줄마다 `summary`, `today_levels`, 고장의 수가 붙었다. 압축하면 2,783바이트다
- **지난 시안은 고치지 않는다.** `web-design/`의 `data-rules.html`과 `mockup.html`은 붐비는 때의 평균과 상관없이 "붐벼요"를 그리고 "하루 종일 보통이에요"를 그린다. 그때 정한 것을 보여 주는 그림이고, 문장은 API가 준다. `design-system.html`은 다르다 (2026.12.27): 부품을 고치기 전에 먼저 고치는 문서가 됐으므로 (CLAUDE.md) 문장도 API를 따른다. "이용이 많아요"와 "여유 있는 편이에요", "절반쯤 사용 중이에요"를 그린다. 처음에는 이 파일도 고치지 않는 그림으로 적었다

`data`의 맨 위의 값 (응답은 `code`, `message`, `data`의 틀에 담긴다. "응답의 틀"):

- `now`는 상세와 같다 (서버가 계산한 KST의 요일과 시간). 요청 하나에서 한 번만 정하고, `today`의 요일이 이 값이다. 자정에 걸친 요청에서 두 값이 어긋나지 않는다
- `period`는 상세의 `occupancy.period`와 같은 모양이다. 줄마다 되풀이하지 않고 한 번만 준다. 집계를 한 번도 돌리지 않은 DB에서는 `null`이고 모든 줄의 `occupancy`가 `null`이다

입력 오류:

- **틀린 값은 `400`이고 `data.reason`이 `invalid`, `data.fields`에 파라미터의 이름으로 적는다** ("응답의 틀"의 모양). 입력을 받는 첫 주소다
- 틀린 값: `page`가 정수가 아니거나 1보다 작다. `page_size`가 정수가 아니거나 1~100 밖이다 (조용히 100으로 줄이지 않는다: 부르는 쪽이 받은 줄 수를 잘못 믿는다). `speed`가 `fast`, `slow`가 아니다. 한 파라미터의 값이 50개를 넘는다. 값에 NUL 문자가 있다 (그대로 보내면 Postgres가 받지 않아 `500`이다. 상세의 `stat_id`와 같다)

조회:

- **페이지 하나에 쿼리는 다섯 번이다**: 수 세기, 충전소 한 페이지, 그 충전소들의 충전기 수(충전소와 종류로 묶어 센다), 집계 기간, 그 충전소들의 오늘 요일 집계 행(최대 100곳 × 24행). 충전소마다 묻지 않는다. 집계 기간이 없으면 집계 행을 읽지 않아 네 번이다. 줄이 없는 페이지(끝을 넘었거나 거른 결과가 없다)는 수 세기와 집계 기간, 두 번이다: 수를 세고 나면 끝을 넘은 것을 알므로 충전소도 읽지 않는다 (2026.12.17에 고쳤다. 처음에는 충전기와 집계 행만 건너뛴다고 적었다. 아래 "목록 조회로 만든 것"). 틀린 입력은 0번이다. 테스트가 이 수를 고정한다
- 인덱스는 있는 것으로 된다 (모델을 바꾸지 않는다): `station`의 `zscode`와 `kind`, `charger`의 `(stat_id, charger_id)`, `agg_station_hourly`의 `(stat_id, dow, hour)`. `speed` 필터는 `charger`에 그런 행이 있는지를 묻는 하위 쿼리다. 실행 계획은 운영에서 봤다 (아래 "목록 조회의 운영 측정")
- 층은 상세와 같다 ("backend의 층"). 입력을 읽고 이름을 옮기는 serializer, 쿼리와 조립은 `selectors.station_list`, 하루 띠를 만드는 규칙은 `occupancy.py`, 응답의 이름은 serializer
- 상세와 같이 쿼리들이 한 시점을 보지 않는다 (12장). 04:00의 교체에 걸친 요청은 `count`와 줄, 기간과 집계 행이 서로 다른 날의 것일 수 있다. 다음 요청에서 바로잡힌다
- **쿼리 시간 제한 5초는 이 조회를 운영에서 잰 뒤 정한다** (12장). 잴 것: 필터 없는 첫 페이지, 충전소가 가장 많은 시군구, `speed`, 마지막 페이지, `page_size=100`. 쟀다 (2026.12.17, 아래). 정렬을 고친 뒤 다시 쟀고 5초 그대로 두기로 했다 ("목록 조회의 운영 측정"의 "고친 뒤")

목록 조회로 만든 것 (2026.12.17. 개발 PC에서 확인했다. 운영에서는 머지 뒤에 본다):

- **`GET /v1/stations`를 만들었다.** `occupancy.day_strip`(하루 띠), `selectors.station_list`(쿼리와 조립), `serializers.py`의 `StationListQuerySerializer`(입력)와 `StationListSerializer`(응답), `views.StationListView`, `urls.py`. 모델, 마이그레이션, Dockerfile, CI는 바뀌지 않았다. 테스트는 `tests/test_station_occupancy.py`와 `tests/test_station_selectors.py`에 더했고, `tests/test_station_list_query.py`(입력)와 `tests/test_station_list_api.py`(HTTP)를 새로 썼다. `make backend-check`는 테스트 431개로 통과한다
- **이름을 옮기는 자리는 입력 serializer의 `source` 하나다**: `sigungu_code` → `zscodes`, `facility` → `kinds`. 검사한 값을 뷰가 `selectors.station_list`에 그대로 넘긴다. 오류의 `fields`에는 파라미터의 이름이 나온다
- **쿼리 수는 정한 대로다** (테스트가 센다): 5번, 집계 기간이 없으면 4번, 줄이 없는 페이지는 2번, 틀린 입력은 0번
- **끝을 넘은 페이지는 충전소도 읽지 않는다.** 규칙에 없던 것을 만들면서 넣었다. `page`에 상한이 없어 `page=10^30` 같은 값이 그대로 오는데, 그 값으로 `OFFSET`을 만들면 DB의 정수 범위를 넘어 `500`이 된다. 수를 먼저 세고 끝을 넘었으면 읽지 않게 해서 규칙대로 `200`에 빈 목록이 된다. `page`에 상한을 두지 않아도 된다
- **`speed` 필터는 `EXISTS` 하위 쿼리다** (SQL을 찍어 봤다: `WHERE EXISTS(SELECT 1 FROM charger ... LIMIT 1)`). 조인이 아니라서 충전기가 여러 대인 충전소가 `count`와 줄에 한 번만 나온다
- **충전기 수는 DB에서 충전소와 종류로 묶어 센다.** 한 페이지의 충전기 행을 읽어 오지 않는다. `speed`가 `NULL`인 충전기는 `total`에만 들어간다
- **이름 없는 충전소를 맨 뒤에 두는 것은 `ORDER BY stat_nm ASC NULLS LAST, stat_id ASC`다.** 한글과 영문의 순서는 DB의 정렬 규칙이 정한다. 개발 PC의 DB에서는 영문 이름이 한글 뒤에 왔다. 운영 DB에서는 보지 않았다 (12장). 운영에서 보니 가나다순이 아니었고 느렸다. 정렬 규칙을 쿼리에 걸도록 고쳤다 (아래 "목록 조회의 운영 측정")
- **집계가 없는 충전소의 `occupancy`는 `{"today": null}`이 아니라 `null`이다.** selector의 결과에는 `today`만 있어서, 응답 serializer가 `today`가 없을 때 객체 전체를 `null`로 낸다 (`DayOccupancySerializer.get_attribute`)
- **`speed`의 오류 문장은 고정했다** (`Must be one of: fast, slow.`). DRF의 기본 문장은 받은 값을 응답에 그대로 되돌려 준다

입력에서 규칙에 없어 정한 것 (2026.12.17):

| 경우 | 동작 |
|---|---|
| 빈 값 (`?page=`, `?speed=`) | 주지 않은 것으로 본다. `facility`만이 아니라 모든 파라미터가 같다 |
| `sigungu_code= 11110 ,,41135,` | 앞뒤 공백과 빈 조각을 버린다. 두 값이다 |
| `sigungu_code=,` | 남는 값이 없어 거르지 않는다 |
| `page=1.0`, 앞뒤에 공백이 있는 숫자 | 1로 받는다. DRF 정수 필드의 동작이고 막지 않았다 |
| `page`의 숫자가 1,000자를 넘는다 | `400`이다. DRF 정수 필드의 한도다 |

새 이미지의 컨테이너에서 본 것 (2026.12.17, 개발 PC, `curl`. 그 PC의 마트는 0행이다):

| 요청 | 응답 |
|---|---|
| `GET /v1/stations` | 200. `count` 0, `period` `null`, 빈 `results` |
| `GET /v1/stations?page=abc&speed=zz` | `400 invalid`. `fields`의 키는 `page`, `speed` |
| `GET /v1/stations?sigungu_code=a%00b` (NUL) | `400 invalid` |
| `GET /v1/stations?page_size=100&speed=fast&sigungu_code=11110` | 200. 빈 `results` |
| `POST /v1/stations` | `405 method_not_allowed` |

- 줄이 있는 응답은 테스트의 임시 스키마에 넣은 충전소 3곳으로 봤다 (테스트 클라이언트): 키가 규칙과 같고, `today`가 24개이며 주가 모자란 시간만 `null`이다. 끝에 `/`를 붙인 `/v1/stations/`는 JSON `404 not_found`이고, `OPTIONS`는 405, `HEAD`는 200이다. 상세 주소는 그대로 동작한다
- 응답 크기: 충전소 3곳에서 934바이트였고 집계가 있는 한 줄이 약 370바이트다. `page_size=100`이면 40KB 안팎으로 본다 (계산값. 운영에서 잰다)
- 컨테이너 메모리는 111.2MiB였다 (`docker stats`. 상세만 있던 때 111.5MiB)
- **실제 충전소가 든 응답, 응답 시간, 실행 계획은 보지 못했다.** 운영에서 잰다 (12장)

목록 조회의 운영 측정 (2026.12.17, #56의 머지 뒤. eonje-a. 이미지 `77bff88`, 컨테이너 시작 12:51 KST, Postgres 16.16):

실제 충전소의 응답 (20시대, 컨테이너 안에서 `127.0.0.1`로 다섯 번씩. 잰 값). 충전소는 13,148곳이다.

| 요청 | 거른 수 | 줄 | 응답 크기 | 시간 |
|---|---|---|---|---|
| 필터 없음 | 13,148 | 20 | 7,800바이트 | 103~207ms |
| `page_size=100` | 13,148 | 100 | 39,618바이트 | 150~288ms |
| 충전소가 가장 많은 시군구 (`11680`) | 1,061 | 20 | 7,950바이트 | 25~43ms |
| 같은 시군구, `page_size=100` | 1,061 | 100 | 40,055바이트 | 72~179ms |
| `speed=fast`, `page_size=100` | 2,263 | 100 | 41,352바이트 | 127~217ms |
| `speed=slow`, `page_size=100` | 11,542 | 100 | 39,026바이트 | 196~242ms |
| 시군구, 시설(`H0`), `speed=fast` 함께 | 56 | 56 | 24,122바이트 | 55~86ms |
| **마지막 페이지 (`page=658`)** | 13,148 | 8 | 3,424바이트 | **1,757~1,873ms** |
| **마지막 페이지 (`page=132&page_size=100`)** | 13,148 | 48 | 19,821바이트 | **1,740~1,804ms** |
| 끝을 넘은 페이지 (`page=99999`) | 13,148 | 0 | 205바이트 | 5~6ms |
| 없는 시군구 | 0 | 0 | 197바이트 | 4~5ms |
| 틀린 입력 (`page=abc&speed=zz`) | | | 146바이트 | 2~5ms. `400 invalid`, `fields`는 `page`, `speed` |

- 100곳의 응답은 40KB 안팎이다. 계산값과 맞았다
- 줄의 값: 첫 100곳 중 집계가 없는 충전소(`occupancy: null`)는 1곳, 부족한 칸(`null`)은 4개였다. `speed=fast`의 첫 100곳에서는 부족한 칸이 24개였다
- 집계 기간은 2026.11.19~12.16, `computed_at`은 `2026-12-16T19:01:28Z`다. 그날 새벽의 두 번째 자동 실행이 만든 값이다
- 상세에서 전날 못 본 값도 봤다: 충전기가 가장 많은 충전소(100대)의 `occupancy.session_count`는 70, `avg_session_seconds`는 31,076이다. 응답은 45,393바이트, 14~20ms였다

쿼리별 시간 (`selectors.station_list`를 컨테이너 안에서 직접 불러 쿼리마다 쟀다. 두 번째 호출의 값, ms):

| 경우 | 수 세기 | 충전소 한 페이지 | 집계 기간 | 충전기 수 | 집계 행 |
|---|---|---|---|---|---|
| 필터 없음, 20곳 | 2.8 | 79.8 | 0.6 | 0.9 | 1.1 |
| 필터 없음, 100곳 | 1.4 | 113.6 | 0.6 | 2.7 | 4.7 |
| 시군구, 100곳 | 0.7 | 35.4 | 0.5 | 2.5 | 4.0 |
| `speed=fast`, 100곳 | 14.9 | 77.8 | 0.5 | 2.2 | 4.2 |
| `speed=slow`, 100곳 | 29.1 | 127.6 | 0.5 | 2.1 | 4.4 |
| 마지막 페이지, 100곳 | 1.5 | **1,699.1** | 0.5 | 1.7 | 2.3 |

- **시간은 거의 전부 충전소 한 페이지를 읽는 쿼리 하나다.** 나머지 넷은 합쳐서 10ms 안쪽이다
- 실행 계획 (`EXPLAIN (ANALYZE, BUFFERS)`, selector가 보낸 SQL 그대로):
  - 100곳의 `IN`은 둘 다 인덱스를 탄다: 충전기 수는 `charger_key_uniq`의 비트맵 스캔, 집계 행은 `agg_station_hourly_key_uniq`의 인덱스 스캔 (2,400행)
  - `speed`의 `EXISTS`는 인덱스를 타지 않는다. `charger` 전체(77,076행)를 훑어 충전소로 묶고 해시 조인한다. 15~29ms라 그대로 둔다
  - 충전소 한 페이지는 `station` 전체를 훑고 이름으로 정렬한다. 첫 페이지는 위 100개만 고르는 정렬(`top-N heapsort`)이고, 마지막 페이지는 13,148행 전체 정렬이다. 정렬에만 1,577ms가 들었고 메모리(`work_mem` 4MB)를 넘어 디스크를 썼다 (`external merge Disk: 3440kB`)

**예상이 둘 틀렸다.**

- **"건너뛰기의 비용이 작다"**: 마지막 페이지를 수십 ms로 봤는데 1.8초였다. 5초 제한의 3분의 1이고, 워커가 둘이라 이런 요청 둘이면 그동안 다른 요청이 기다린다
- **"한글은 가나다순으로 나온다"**: DB의 기본 정렬 규칙은 `en_US.utf8`이다 (공식 Postgres 이미지가 DB를 만들 때 넣는 값이고 고른 적이 없다). 이 규칙에서 첫 10곳은 `주택, 협인, 경찰청, 경찰청, 더에셋, 두타빌 …`이었다. 짧은 이름이 먼저 오고, 그 뒤는 이름 속의 숫자와 영문으로 정렬된다 (`…199`, `2001…`, `…201동`, `(22년)…`). 첫 글자의 종류(한글, 숫자, 영문, 기호)가 바뀌는 구간이 248개였다. 한글이 순서에 거의 반영되지 않는 것으로 보인다 (출력에서 읽은 추정). 사용자에게는 뜻 없는 순서다

원인을 가른 탐침 (같은 날. `station`의 마지막 48행을 읽는 같은 쿼리를 정렬 규칙, 정렬 메모리, 읽는 컬럼만 바꿔 세 번씩. 잰 값, ms):

| | 기본 (`en_US.utf8`) | `C` | `ko-x-icu` |
|---|---|---|---|
| 모든 컬럼, `work_mem` 4MB (디스크 정렬) | 1,693~1,710 | 18~20 | 40~65 |
| 모든 컬럼, 64MB (메모리 정렬) | 1,697~1,702 | 16~17 | 37~38 |
| `stat_id`만 | 1,692~1,694 | 7~8 | 28 |
| 첫 페이지, 모든 컬럼 | 110 | 10 | 11~12 |

- **원인은 정렬 규칙 하나다.** 메모리를 늘려 디스크를 쓰지 않게 해도, 컬럼을 하나로 줄여도 기본 규칙에서는 1.7초다. 규칙만 바꾸면 40~90분의 1이 된다. 첫 페이지도 110ms에서 10ms대가 된다
- 순서:

| 규칙 | 순서 | 종류가 바뀌는 구간 |
|---|---|---|
| 기본 | 글자 수, 그다음 이름 속 숫자와 영문 | 248 |
| `C` | 기호, 숫자, 영문 대문자, `_`, 영문 소문자, `㈜`, 한글(가나다) | 7 |
| `ko-x-icu` | 기호, 숫자, 한글(가나다), 영문(대소문자 함께) | 4 |

- **`ko-x-icu`를 골랐다.** 한글이 영문보다 앞이고 `dmc…`와 `DMC…`가 붙어 나온다. `C`는 20ms쯤 빠르지만 영문이 대소문자로 갈리고 `㈜`가 한글 바로 앞에 온다. Postgres에 함께 들어 있는 ICU의 규칙이라 설치할 것이 없다 (운영 DB의 `pg_collation`에 있는 것을 봤다)
- **규칙: 사용자에게 보이는 이름의 순서는 DB의 기본값에 맡기지 않는다.** 이름으로 정렬하는 쿼리가 규칙의 이름을 적는다. 기본값은 DB를 만들 때 정해지고 나중에 바꾸지 못한다. ID로 정렬하는 것(상세의 충전기 순서 `charger_id`)은 해당하지 않는다: 고정된 순서면 되고 사전 순서일 필요가 없다 (리뷰에서 지적. 처음에는 "글자"라고 넓게 적었다)
- 어느 규칙에서도 맨 앞은 기호로 시작하는 이름이다 (`_94빌딩`, `(22년) 은평공영차고지(버스전용)`. `ko-x-icu`에서 161곳). 원본의 이름이 그렇다. 정렬로는 고치지 못한다 (12장)
- 컨테이너 메모리는 측정 전 233.7MiB, 뒤 244.6MiB였다 (`docker stats`). 전날은 117MiB였다. 왜 늘었는지 모른다 (12장)
- **고쳤다 (2026.12.17, 브랜치 `fix/station-list-order`).** `selectors.station_list`의 정렬이 `Collate(F("stat_nm"), NAME_COLLATION)`이다 (`NAME_COLLATION = "ko-x-icu"`, 같은 파일의 상수). Django가 만드는 SQL은 `ORDER BY "station"."stat_nm" COLLATE "ko-x-icu" ASC NULLS LAST, "station"."stat_id" ASC`이고 탐침에서 잰 쿼리와 같다 (찍어서 확인). 모델, 마이그레이션, 쿼리 수는 그대로다. `tests/test_station_selectors.py`에 순서의 테스트 9개를 더했다 (한글의 가나다순, 한글이 영문 앞, 숫자와 기호가 한글 앞, 이름 속 숫자, 같은 이름, 이름 없는 충전소, 필터와 함께). `make backend-check`는 테스트 440개로 통과한다
- 개발 PC의 Postgres에도 `ko-x-icu`가 있다 (그 테스트들이 통과했다). CI도 같은 compose 파일의 `postgres:16`을 띄운다 (`make up SERVICES=postgres`)
- 테스트 하나(`test_names_starting_with_a_symbol_come_before_names_starting_with_a_digit`)는 `_`가 `(`보다 앞이라는 ICU의 세부 순서까지 고정한다. ICU의 버전이 바뀌어 이것이 실패하면 코드가 아니라 기대값을 본다. 대소문자 테스트(`dmc래미안`, `DMC타워`)는 세부에 기대지 않는다: 대소문자가 아니라 뒤의 한글(`래`, `타`)이 순서를 정한다 (리뷰에서 지적. 처음에는 둘 다 세부를 고정한다고 적었다)
- **`postgres:16`은 고정하지 않은 태그다.** 이미지를 다시 받는 때가 달라 개발 PC, CI, 운영의 ICU 버전이 서로 다를 수 있다. 위 테스트가 그 차이에 걸릴 수 있다. 데이터 볼륨은 그대로인데 ICU가 다른 이미지로 올라가면 Postgres가 이 규칙을 쓰는 접속마다 `WARNING: collation "ko-x-icu" has version mismatch`를 남긴다 (Postgres 문서에서 읽은 동작이고 본 적은 없다). 고장이 아니다. `ALTER COLLATION pg_catalog."ko-x-icu" REFRESH VERSION` 한 줄로 끝나고, 이 규칙을 쓰는 인덱스가 없어 다시 만들 것도 없다 (리뷰에서 지적)
- **보지 못한 것**: 동시 요청에서의 시간. 호스트 밖에서 부른 시간

고친 뒤 (2026.12.17, #57의 머지. 이미지 `ba0e19f`, 컨테이너 시작 20:50 KST. 같은 방법으로 다섯 번씩. 잰 값):

| 요청 | 고치기 전 | 고친 뒤 |
|---|---|---|
| 마지막 페이지 (`page=658`) | 1,757~1,873ms | 61~67ms |
| 마지막 페이지 (`page=132&page_size=100`) | 1,740~1,804ms | 66~105ms |
| 필터 없음 (20곳) | 103~207ms | 27~76ms |
| `page_size=100` | 150~288ms | 45~113ms |
| 시군구 `11680`, `page_size=100` | 72~179ms | 40~105ms |
| `speed=fast`, `page_size=100` | 127~217ms | 73~161ms |
| `speed=slow`, `page_size=100` | 196~242ms | 110~115ms |
| 가운데 페이지 (`page=65&page_size=100`) | 재지 않았다 | 89~142ms |

- **예상과 맞았다** (마지막 페이지 50~100ms대, 첫 페이지 30~60ms대로 봤다). 충전소 한 페이지를 읽는 쿼리는 마지막 페이지에서 1,699ms가 46ms, 첫 페이지에서 80ms가 11ms가 됐다. 나머지 네 쿼리는 그대로다
- 실행 계획의 정렬 키가 `stat_nm COLLATE "ko-x-icu", stat_id`다. 마지막 페이지는 여전히 13,148행 전체를 정렬하고 디스크를 쓴다 (`external merge Disk: 3856kB`). 그래도 46ms다. 느린 것은 규칙이었다
- 순서: 첫 페이지는 `_94빌딩, _가산모비우스 지식산업센터, _가톨릭평화방송 …`(20곳 전부 `_`로 시작한다), 가운데는 `서울서초 래미안신반포팰리스3, …4, …5`, 끝은 `… YTN 남산 N타워, YTN 상암`이다
- 응답이 조금 커졌다 (100곳 39,618 → 42,872바이트). 앞에 오는 충전소가 달라져 이름과 주소의 길이가 다른 것으로 본다 (추정)
- Postgres 로그에 `version mismatch` 경고는 없었다 (배포 뒤 30분의 로그에서 0건)
- 컨테이너 메모리는 다시 뜬 직후 111.1MiB, 요청 수십 번 뒤 123.8MiB였다. 오전의 233.7MiB는 뜬 지 8시간 된 컨테이너의 값이다 (12장)
- **쿼리 시간 제한은 5초로 정했다** ("조회 서버의 DB 접속"). 가장 느린 요청이 161ms, 가장 느린 쿼리가 46ms다
- **보지 못한 것**: 동시 요청에서의 시간. 호스트 밖에서 부른 시간. 04:00의 교체에 걸친 요청

**웹은 Next** (2026.12.08 확정). 초안은 정적 SPA(React + Vite)였다. 충전소 상세 페이지는 계정 없이 누구나 보고, 들어오는 길이 검색과 링크 공유다. 그래서 공개 페이지는 서버에서 그려 내보낸다: 충전소마다 고유한 주소, 페이지별 제목·설명, 사이트맵, 링크 미리보기. 로그인 뒤의 계정 페이지는 브라우저에서 그려도 된다. Node 서버가 하나 늘어난다.

**웹은 노드 A의 컨테이너로 돌린다** (2026.12.11 결정). 공개는 Cloudflare Tunnel이 `eonje-web`으로 보내고, 도메인은 하나다.
- 페이지를 그리는 서버가 API 옆에 있어야 한다. Next 서버는 페이지마다 API를 부르는데, 같은 compose 네트워크면 `http://backend:8000`으로 바로 붙는다. 외부 호스팅에 두면 그 호출이 인터넷과 터널을 거쳐 집 서버까지 왕복하고, 그 왕복 때문에 API를 밖에 열어야 한다
- 데이터가 전부 A에 있어 A가 내려가면 어느 쪽이든 서비스가 안 된다. 외부에 두어 얻는 가용성이 없다
- 배포 경로가 하나로 남는다 (sha 태그의 이미지, compose, 8.3). 서버에 Node와 코드를 두지 않는다
- 도메인이 하나라 2단계의 로그인(쿠키)에서 CORS와 쿠키 설정이 거의 필요 없다. API는 같은 도메인의 `/v1`이다. 1단계에서는 브라우저가 API를 직접 부르지 않고 Next 서버가 부르는 것을 기본으로 한다
- 약점과 대응: 집 회선으로 나가는 정적 파일(`/_next/static/`, 이름에 해시가 붙는다)은 Cloudflare가 캐시한다. HTML을 얼마 동안 캐시할지와 A의 메모리 여유는 미결이다 (12장)
- 페이지를 전부 미리 만들어 정적 파일로 올리는 방법은 쓰지 않는다. 상세 화면의 현재 상태(FR-09)가 10분마다 바뀌어 브라우저가 API를 직접 불러야 하고, 빌드가 API에 닿아야 해서 결국 A에서 빌드하게 된다
- 되돌리기 쉽다. Next의 `standalone` 이미지는 어디서나 돈다. 옮기게 되면 `web/`은 그대로 두고 API 공개와 배포 경로만 바뀐다

웹 골격 (2026.12.11 결정. 화면보다 먼저, API보다도 먼저 만든다. 11장):
- **`web/`은 따로 선 Node 프로젝트다** (`web/package.json`, `web/pnpm-lock.yaml`). 패키지 관리자는 pnpm이고 버전은 `package.json`의 `packageManager`에 고정한다. Node는 26이다 (`web/.nvmrc`, 이미지는 `node:26-slim`). Node 26에는 corepack이 없어서 개발 PC, CI, 이미지 모두 그 버전의 pnpm을 npm으로 설치한다 (`npm install -g pnpm@<버전>`). 이미지의 빌드 컨텍스트는 `web/`이라 `eonje/`와 `backend/`가 들어갈 수 없다
- **`web/`은 API로만 다른 덩어리와 만난다.** DB에 붙지 않고, `eonje`와 `backend`의 코드를 읽지 않는다. 계산(점유율, "부족" 판정)은 API가 하고 웹은 받은 값을 그린다
- App Router, TypeScript strict. 코드는 `web/src/` 아래에 둔다. 공개 페이지는 서버 컴포넌트로 그린다
- **환경 변수는 한 파일에서만 읽는다** (`web/src/env.ts`. `eonje/config.py`, `backend/config/settings.py`와 같은 규칙). 골격은 읽는 값이 없다. API 주소가 첫 값이 된다. 브라우저에 내보내는 값(`NEXT_PUBLIC_`)은 빌드할 때 이미지에 박히므로 비밀 값을 넣지 않는다
- **주소는 둘이다.** `/`(확인용 한 줄)와 `GET /healthz`(`{"status": "ok"}`, API를 부르지 않는다). compose 헬스체크와 CI의 이미지 확인이 쓴다
- **포트는 3000이다.** 호스트에는 `${WEB_BIND:-127.0.0.1}:3000`으로 연다 (backend의 `BACKEND_BIND`와 같은 방식)
- **운영에는 아직 띄우지 않는다.** compose 서비스를 프로필 `web` 아래에 두고, 이미지는 CI에서 빌드와 확인만 한다 (GHCR에 올리지 않는다). 띄우는 것은 화면 PR에서 한다 (2026.12.29에 띄운다: 아래 "웹을 운영에 띄우기")

웹을 운영에 띄우기 (2026.12.29 결정, 브랜치 `feat/web-deploy`. 화면이 아니라 배포의 PR이다):
- **웹은 스택과 함께 배포된다.** compose의 `web` 서비스에서 프로필을 뗀다. 배포 스크립트는 고치지 않는다: 이미지는 `pull`이 받고, 마지막 `up -d --wait`가 띄우고 헬스체크(`/healthz`)를 기다린다. 웹이 뜨지 않으면 배포는 실패로 끝난다
- **이미지는 main에서 올린다.** `web-image` 잡이 배포가 있는 main 실행에서도 돌고 (다른 이미지 잡과 같다), `publish`가 `eonje-web`을 올린다. `make web-check`(테스트와 빌드)는 PR에서만 돈다
- **웹만 바뀐 머지도 전체를 배포한다.** 이미지 태그가 커밋 sha라서 배포마다 Airflow, Spark, backend 컨테이너가 새로 만들어진다. 웹은 가장 자주 바뀔 부분이라 그 횟수가 는다. 스크립트가 수집 중인 태스크를 기다리므로 수집은 끊기지 않는다. 웹만 따로 배포하는 길은 스크립트를 둘로 나눠야 해서 이번에는 하지 않는다 (12장)
- **노드 밖에서 보려면 `WEB_BIND`를 준다.** 기본은 `127.0.0.1`이라 그대로면 노드 안에서만 열린다. 노드의 `.env`에 `WEB_BIND=<Tailscale 주소>`를 넣는다 (`BACKEND_BIND`와 같은 방식. 사람이 넣는다). 공개(8단계) 뒤에는 Tunnel이 compose 네트워크 안에서 `web:3000`으로 보내므로 이 포트는 확인용으로만 남는다
- **메모리 제한은 512MB다** (`mem_limit: 512m`). 제한이 없으면 웹이 잘못될 때 같은 노드의 Postgres를 밀어낸다. 개발 PC에서 쟀다 (2026.12.29, 측정. 이미지를 따로 빌드해 compose 네트워크에 붙이고, 상세 20곳을 2,000번과 목록 600번을 동시에 20개씩 불렀다. 모두 200이었다. 값은 `docker stats`를 4~5초마다 읽은 것이다):

  | 제한 | 막 떴을 때 | 부르는 동안 가장 큰 값 | 끝난 뒤 | 죽었나 |
  |---|---|---|---|---|
  | 없음 (PC의 15GB가 보인다) | 52MiB | 349MiB | 130MiB | 아니다 |
  | 512MB | 87MiB (첫 읽기) | 150MiB | 재지 않음 | 아니다 |
  | 256MB | 90MiB (첫 읽기) | 128MiB | 재지 않음 | 아니다 |

  제한이 없을 때 350MiB까지 가는 것은 필요해서가 아니다: Node는 보이는 메모리에 맞춰 힙을 잡고, 제한을 주면 줄여 쓴다 (256MB에서도 2,600번이 모두 200이었다). 512MB는 잰 가장 큰 값의 세 배쯤이다. **이 PC의 마트는 운영보다 작고, 부른 화면이 22가지뿐이며, 오래 켜 두고 재지 않았다**: 운영에서 며칠 뒤의 값을 본다 (12장)
- **개발 PC의 `make up`은 웹 컨테이너를 띄우지 않는다** (`--scale web=0`). 개발은 개발 서버(`make web-run`)로 하고 둘 다 3000번을 쓴다: 프로필을 떼기만 하면 `make up`과 `make web-run` 가운데 나중 것이 포트를 얻지 못한다 (backend에서 같은 일이 있었다: 8000번을 컨테이너가 쥐고 있어 개발 서버 대신 옛 코드가 답했다, 2026.12.28). 컨테이너로 보려면 `make web-up`이다. 떠 있는 웹 컨테이너는 다음 `make up`이 내린다 (따로 만든 compose 프로젝트에서 확인). 이미지가 없으면 0으로 줄여도 `up`이 받으려다 실패한다 (같은 확인): `make build`가 먼저다. 운영의 배포 스크립트는 `make`가 아니라 compose를 직접 부르므로 웹까지 띄운다
- **backend보다 먼저 떠도 된다.** `/healthz`는 API를 부르지 않고, 화면은 요청마다 API를 부른다. `depends_on`을 두지 않는다: backend가 잠깐 없으면 그동안의 화면이 오류 화면일 뿐이다
- **요청 ID는 넣지 않는다** (2026.12.29). 웹은 Tailscale 안에서만 열리고 쓰는 사람이 우리뿐이라 두 로그를 시각으로 맞춰 볼 수 있다. 공개 전에 다시 정한다 (12장)
- 이미지는 Next의 `standalone` 출력으로 만든다. root가 아닌 사용자로 돈다. 개발은 컨테이너 없이 PC에서 개발 서버를 띄운다 (`make web-run`). 컨테이너는 배포될 이미지를 확인할 때만 쓴다 (`make web-up`)
- **스타일 도구와 지도·차트 라이브러리는 골격에 넣지 않는다.** 화면을 만들 때 디자인과 함께 정한다 (12장)
- **Next의 사용 통계 전송을 끈다** (`NEXT_TELEMETRY_DISABLED=1`. make 타깃, 이미지, CI). 기본값은 Vercel로 보낸다
- 프로젝트는 `create-next-app`으로 만들지 않고 파일을 직접 쓴다. 생성기가 넣는 것(스타일 도구, 예제 페이지, 그림 파일)을 지우는 일이 더 많다
- 검사는 `make web-check` (ESLint, Prettier 확인, 타입 검사, Vitest, 빌드)이고 CI가 같은 것을 돈다 (`web-check`). CI의 `web-image`는 이미지를 빌드해 띄우고 `/healthz`와 `/`를 부르고 root가 아닌지 본다. 둘 다 PR에서만 돈다
- 테스트는 `web/tests/`에 소스 경로를 따라 둔다 (`web/tests/app/healthz.test.ts`). 코드는 `@/`로 가져온다. 이 별칭은 `tsconfig.json`의 `paths`와 `vitest.config.mts`의 `alias` 두 곳에 있고 같아야 한다
- 루트 `.gitignore`는 Python용이라 `lib/`, `build/`, `data/`, `downloads/` 같은 폴더를 무시한다. `web/src/data/` 같은 폴더가 조용히 커밋에서 빠지지 않게 `!web/**/` 한 줄로 `web/` 아래에서는 그 폴더 규칙을 끈다. `web/`에서 무엇을 무시할지는 `web/.gitignore`가 정한다. 처음에는 `web/src/` 아래의 `lib/`·`build/`·`dist/` 세 이름만 풀었는데 `web/src/data/`와 `web/tests/lib/`가 여전히 무시됐다 (`git check-ignore`로 확인, 리뷰에서 발견)
- **`web/`의 환경 파일은 커밋하지 않고 이미지에도 넣지 않는다.** 루트 `.gitignore`는 `.env`라는 이름만 막아서 Next가 읽는 `.env.local`, `.env.production`은 걸러지지 않는다. `web/.gitignore`와 `web/.dockerignore`에 `.env*`를 둔다. 빌드에 들어가면 `NEXT_PUBLIC_` 값이 이미지에 박힌다
- **`/healthz`는 요청마다 답한다** (`force-dynamic`). 미리 만든 응답은 `s-maxage=31536000`으로 나가서, 공개한 뒤 Cloudflare를 거쳐 보면 서버가 죽어도 캐시된 `ok`가 나올 수 있다

웹 골격을 만들며 확인한 것 (2026.12.11, 개발 PC(맥)와 `node:26-slim` 컨테이너에서 돌려서 확인):
- **고정한 버전**: Next 16.5.1, React 19.3.1, TypeScript 6.0.3, ESLint 9.39.5, Prettier 3.10.2, Vitest 5.1.2, pnpm 12.28.0, Node 26.15.0
- **TypeScript 7과 ESLint 10은 쓰지 못한다.** 최신으로 설치하면 Next의 린트 설정이 받지 않는다: `eslint-config-next`가 쓰는 플러그인이 ESLint 9 이하를, `typescript-eslint`가 TypeScript 6.1 미만을 요구한다. 한 메이저씩 낮추니 의존성 충돌이 없다 (`pnpm peers check`). TypeScript는 `~6.0.3`으로 적어 6.1이 들어오지 않게 한다. ESLint 9는 설치할 때 deprecated로 표시된다. `eslint-config-next`가 10을 받으면 둘을 함께 올린다
- **pnpm 12의 잠금 파일은 YAML 문서 둘이다** (앞은 pnpm 자신의 의존성, 뒤는 프로젝트의 의존성). 커밋 훅의 `check-yaml`은 문서 하나만 받아서 이 파일만 검사에서 뺐다 (`.pre-commit-config.yaml`). 저장소 전체에 다중 문서를 허용하지 않은 것은 compose나 워크플로에 잘못 들어간 `---`를 놓치지 않기 위해서다. pnpm 9는 이 파일을 읽지 못한다 (`ERR_PNPM_BROKEN_LOCKFILE`)
- **Next의 standalone 서버는 `HOSTNAME`의 주소에 붙는다.** Docker가 이 값을 컨테이너 ID로 넣어서, 그대로 두면 컨테이너 안의 `127.0.0.1`로 붙지 않고 헬스체크가 `ECONNREFUSED`로 실패한다. 이미지에 `HOSTNAME=0.0.0.0`을 둔다
- Vitest 설정 파일은 `.mts`다. `.ts`로 두면 Vite가 "ESM syntax in a file loaded as CommonJS" 경고를 낸다 (`package.json`에 `"type": "module"`이 없어서다)
- 이미지는 440MB다 (`docker images`). 그중 390MB가 기본 이미지 `node:26-slim`이고, `.next/standalone`은 37MB, `.next/static`은 584KB다 (`du`)
- 컨테이너의 메모리는 54MiB다 (`docker stats`, 요청이 거의 없는 상태의 골격. 화면이 생기면 다시 잰다)
- `/`와 `/_not-found`는 빌드 때 정적으로 만들어진다 (`/healthz`는 요청마다 답한다). `/`의 응답은 `Cache-Control: s-maxage=31536000`이다 (헤더에서 읽음). API를 부르는 화면이 생기면 캐시 시간을 정해야 한다 (12장)
- 의존성 설치는 잠금 파일 그대로 6초다 (맥, 캐시가 있는 상태). CI에는 의존성 캐시를 넣지 않았다
- GitHub Actions의 웹 잡은 #41에서 처음 돌아 둘 다 통과했다: `web-check` 28초, `web-image` 95초 (잡의 시작·종료 시각에서 계산. 이미지는 캐시가 없는 첫 빌드다). `setup-node`가 `web/.nvmrc`로 Node 26을 받고, npm으로 설치한 pnpm이 다음 단계에서 잡히는 것도 이때 확인했다
- **테스트가 통과해도 타입 검사에서 떨어질 수 있다.** Vitest는 타입을 보지 않고 실행만 한다. `test-author`가 쓴 테스트에 `noUncheckedIndexedAccess` 오류(`array[0]`이 undefined일 수 있다)가 있었는데 `make web-test`와 `make web-lint`는 통과했고, `make web-check`를 돌려서야 드러났다 (2026.12.11). 그래서 `test-author`는 웹 테스트를 쓴 뒤 `make web-typecheck`도 돌린다
- 빌드하면 `web/cache/`라는 빈 폴더가 생긴다. 무엇이 만드는지는 찾지 못했다. `web/.gitignore`와 `web/.dockerignore`에 넣었다

화면의 기초 (2026.12.26 결정. 화면 PR 셋 가운데 첫째, 브랜치 `feat/web-foundation`). 화면 PR(7-3)은 셋으로 나눈다: 기초, 찾기, 상세. 기초는 화면이 아니라 화면을 얹을 바닥이다. 모양의 규칙은 [web-design.md](./web-design.md) 5~7장에 있고 여기에는 코드의 규칙을 적는다.

정하기 전에 돌려 본 것 (2026.12.26, 개발 PC(윈도우). 버릴 폴더에서 돌렸고 저장소에는 넣지 않았다):
- `pnpm dlx openapi-typescript@7`(7.13.0)이 `backend/schema.yaml`(OpenAPI 3.1)에서 타입 파일을 만든다 (18KB, 46ms). `name: string | null`, `SentenceKind`와 `ErrorReason`은 값의 합(`"free" | "no_data" | ...`)으로 나온다. 9장 "API 스펙"에서 보지 못했던 것이다
- `dlx`는 도구를 웹 프로젝트 밖에서 돌린다: 도구가 요구하는 TypeScript 5가 웹의 6 고정과 부딪치지 않는다. 만든 파일이 TypeScript 6에서 컴파일되는지는 아직 보지 못했다 (타입의 커밋에서 `tsc`로 본다. 봤다: 컴파일된다)

규칙:
- **기초 PR에 넣는 것**: 스펙에서 만든 타입과 API를 부르는 자리, Tailwind와 토큰(색, 글자, 간격), 밝게·어둡게, 화면의 틀(PC의 헤더, 휴대폰의 아래 탭), 상태의 화면(불러오는 중, 오류, 없는 주소). **부품(단추, 필터, 히트맵 등)은 넣지 않는다**: 쓰는 화면과 함께 들어간다. 쓰는 코드가 없는 부품을 먼저 만들지 않는다
- **웹의 타입은 스펙에서 만든다: `make web-types`.** backend의 개발 서버가 내주는 `/schema`에서 읽는다 (9장 "API 스펙": 저장소를 나눈 뒤에도 같은 명령이다). 만든 파일(`web/src/api/schema.d.ts`)을 커밋한다. 웹의 CI는 backend에 닿지 못하므로 다시 만들어 견주지 않는다: API를 바꾼 사람이 다시 만든다. **손으로 고치지 않는다.** 응답의 타입을 웹에 손으로 다시 적지도 않는다
- **API는 한 곳에서 부른다** (`web/src/api/`). `openapi-fetch`를 쓴다: 주소, 파라미터, 응답이 스펙의 타입으로 묶인다. 그 위에 함수 하나가 틀(`code`, `message`, `data`)을 벗긴다: 성공이면 `data`를 돌려주고 오류면 `reason`을 가진 값으로 돌려준다. 화면의 코드는 `fetch`를 직접 부르지 않고 틀의 세 필드를 읽지 않는다
- **API는 Next 서버에서만 부른다.** backend는 공개되지 않으므로 브라우저는 닿지 못한다. backend의 주소는 서버만 읽는 환경 변수다 (`API_BASE_URL`. `NEXT_PUBLIC_`이 아니다: 빌드할 때 이미지에 박히지 않고 실행할 때 읽는다). `web/src/env.ts`에서만 읽는다. 브라우저에서 API를 불러야 하는 일(입력하는 동안 추천 등)이 생기면 Next의 라우트를 거친다: 그때 정한다
- **화면이 분기하는 값은 `reason`과 `kind`뿐이다.** `message`는 화면에 쓰지 않는다 (9장 "응답의 틀"). 문장(`text`, `free_text`)은 받은 그대로 보여 주고 웹에서 만들지 않는다
- **스타일은 Tailwind 4다.** 토큰은 CSS 변수로 한 파일에 두고 Tailwind의 테마가 읽는다. 세 층이다 (원시 값, 뜻, 부품. web-design.md 5장). **화면의 코드는 뜻과 부품의 이름만 쓴다**: 원시 값(`cobalt-600`)과 색 값(`#2440E0`)을 직접 쓰지 않는다. Tailwind가 기본으로 주는 색과 크기의 이름은 끈다: 정한 이름만 쓸 수 있게 한다 (기본 테마를 읽지 않는다. 아래 "화면의 기초로 만든 것")
- **글꼴(SUIT)은 파일을 저장소에 넣고 `next/font/local`로 싣는다.** CDN에서 받지 않는다: 집 서버에서 나가는 서비스가 남의 서버에 기대지 않고, 방문자의 주소가 남의 서버에 가지 않는다. 라이선스(OFL)의 글을 파일 옆에 둔다
- **밝게·어둡게는 `<html data-theme>`으로 건다.** 고른 값(기기 설정, 밝게, 어둡게)은 브라우저에 남긴다 (`localStorage`). 서버는 그 값을 모른다: 공개 화면은 누구에게나 같은 HTML이어야 페이지 캐시와 맞는다 (web-design.md 9장). 그리기 전에 도는 짧은 스크립트가 값을 읽어 `data-theme`을 붙인다 (깜빡임을 막는다). 고르지 않은 사람은 CSS가 기기 설정을 따르게 한다 (아래 "화면의 기초로 만든 것"). 고르는 자리(내 충전소의 "화면")는 그 화면이 생길 때 붙인다: 기초에서는 기기 설정을 따르는 것과 값을 읽는 자리까지 만든다
- **아이콘은 `lucide-react`다** (web-design.md 7장). 쓰는 아이콘만 이름으로 가져온다
- **부품과 화면의 테스트**는 Vitest에 Testing Library와 jsdom을 더해 쓴다. 테스트의 자리는 지금 그대로다 (`web/tests/`에 소스 경로를 따라)
- **v1의 메뉴는 둘이다** (찾기, 내 충전소. web-design.md 4장). 기초에서는 틀과 두 주소의 빈 자리까지 만든다
- **운영에는 아직 띄우지 않는다.** 기초에는 보여 줄 화면이 없다. 이미지를 GHCR에 올리고 compose의 프로필을 떼는 것은 찾기 PR에서 한다 (내 제안이다. 찾기 화면이 처음으로 쓸 수 있는 것이다). 바꿨다 (2026.12.26, 아래 "찾기 화면"): 상세 PR 뒤에 따로 한다
- 만드는 순서: ① 이 규칙 ② 타입과 API를 부르는 자리 ③ Tailwind, 토큰, 글꼴 ④ 밝게·어둡게 ⑤ 화면의 틀 ⑥ 상태의 화면 ⑦ 만든 것의 기록

화면의 기초로 만든 것 (2026.12.26, 브랜치 `feat/web-foundation`. 개발 PC(윈도우)에서 `make web-check`와 빌드 결과로 확인했다. **브라우저로 본 것은 여기에 없다**: 모양은 `make web-run`으로 사람이 본다):
- **고정한 버전**: Tailwind 4.3.5 (`tailwindcss`, `@tailwindcss/turbopack`), `openapi-fetch` 0.17.0, `lucide-react` 1.96.0, Testing Library(`react` 16.3.3, `dom` 10.4.2, `jest-dom` 8.0.0), jsdom 31.3.0. `openapi-typescript`는 의존성이 아니다 (`make web-types`가 `pnpm dlx`로 7.13.0을 돌린다). SUIT는 v2.0.5의 가변 글꼴 파일이다
- **타입**: `/schema` 주소에서 만든 파일이 `backend/schema.yaml`에서 만든 것과 바이트까지 같다 (18,455바이트). TypeScript 6에서 컴파일된다 (위에서 "아직 보지 못했다"고 적은 것). 만든 파일은 ESLint와 Prettier의 검사에서 뺐다
- **API를 부르는 자리** (`web/src/api/`): `client.ts`의 `api()`가 `openapi-fetch` 클라이언트를 처음 부를 때 만든다 (모듈을 읽을 때 만들면 `next build`가 backend의 주소를 요구한다). `envelope.ts`의 `unwrap`이 틀을 벗긴다: 성공이면 `{ok: true, data}`, 실패면 `{ok: false, status, reason}`이고 던지지 않는다. `message`는 넘기지 않는다. 이름을 backend의 `config/envelope.py`와 맞췄다 (처음 이름은 `result.ts`였다)
- **웹이 붙이는 실패의 까닭이 하나 있다: `unreachable`.** backend에 닿지 못했거나(`status`는 `null`) 답이 틀의 모양이 아닐 때다 (앞단의 프록시가 답한 502의 HTML 등). backend의 `reason` 여덟에는 없는 값이다. backend가 웹보다 새 버전이면 타입에 없는 `reason`이 올 수 있다: 화면은 모르는 값을 "그 밖의 오류"로 다룬다
- **`API_BASE_URL`**은 부를 때 읽는다 (`web/src/env.ts`의 `apiBaseUrl()`). 값이 없으면 개발에서는 `http://127.0.0.1:8000`이고 운영(`NODE_ENV=production`)에서는 던진다: 개발 주소로 조용히 넘어가면 모든 화면이 "닿지 못했다"가 된다. compose의 `web` 서비스는 `http://backend:8000`을 받는다 (backend의 `ALLOWED_HOSTS` 기본값에 `backend`가 있다)
- **Tailwind의 기본 이름은 기본 테마를 읽지 않아서 꺼진다.** `globals.css`가 `tailwindcss` 전체가 아니라 `preflight.css`와 `utilities.css`만 읽는다 (`theme.css`를 뺀다). `text-red-500`, `p-6`, `text-xl`, `font-bold`(기본값의), `rounded-lg`, `shadow-md`, `sm:`, `lg:`가 만들어지지 않는 것을 빌드된 CSS에서 봤다. 위에서 "끄는 방법은 문서로 확인한다"고 적었는데 문서가 아니라 빌드 결과로 확인했다
- **값은 `web/src/styles/tokens.css`에, 클래스로 내놓는 이름은 `globals.css`의 `@theme inline reference`에 있다.** `tokens.css`는 견본(`web-design/design-system.html`)의 변수를 이름 그대로 옮긴 것이다 (선언이 밝은 화면 99줄, 어두운 화면 24줄이다. `--size-logo`를 더하기 전에 스크립트로 견줬고 값이 다른 것은 `--font-main`뿐이었다). `@theme`에는 뜻과 부품의 층만 적는다: 원시 값(`text-cobalt-600`)은 클래스가 되지 않는다. `inline`은 클래스가 변수를 그대로 읽게 하고(어두운 화면에서 따라 바뀐다), `reference`는 변수를 다시 만들지 않게 한다 (없으면 `--color-main: var(--color-main)`처럼 자기를 가리키는 줄이 나온다. 빌드된 CSS에서 봤다)
- **클래스의 이름**: 글자색 `text-primary`, 바탕 `bg-base`, 선 `border`(기본 선 색)와 `border-strong`, 어디에나 쓰는 색 `text-main`·`bg-main`, 크기 `text-body`, 굵기 `font-regular`·`font-bold`·`font-heavy`, 높이 `h-header`·`min-h-touch`·`size-icon`, 폭 `md:`와 `max-w-content`. **간격의 숫자는 Tailwind의 기본과 다르다**: `p-1`~`p-7`이 4, 8, 12, 16, 24, 32, 48px이다 (`p-5`는 24px이고 `p-8`은 없다). `0`은 토큰이 아니지만 넣었다: 없으면 `bottom-0`, `inset-x-0`이 만들어지지 않아 아래 탭이 화면 아래에 붙지 않는다 (빌드된 CSS를 보다가 찾았다. 테스트로는 드러나지 않는다)
- **토큰을 하나 더했다: `--size-logo` 28px.** 견본은 로고의 크기를 숫자로 적어 두었다. 견본과 web-design.md 6장에도 넣었다
- **글꼴 파일은 610KB다** (624,536바이트. `web/src/fonts/SUIT-Variable.woff2`, 라이선스는 옆의 `OFL.txt`). 커밋 훅의 크기 한도(500KB)를 넘어 `web/src/fonts/`만 그 검사에서 뺐다. 자주 쓰는 한글 2,350자로 잘라도 512KB다 (`pyftsubset`로 쟀다): 원본에 든 한글이 2,668자뿐이다. 그 밖의 글자는 기기의 글꼴로 나온다. 페이지가 이 파일을 미리 받는다 (`preload`. 빌드된 HTML에서 봤다)
- **기기 설정을 따르는 일은 CSS가 한다** (`prefers-color-scheme`). 위의 규칙에는 스크립트가 값을 읽어 붙인다고만 적었다. 고르지 않은 사람에게는 스크립트가 아무것도 하지 않는다: 스크립트가 돌지 않아도, 화면을 연 채로 기기 설정을 바꿔도 따라간다. 스크립트(`web/src/theme/theme.ts`의 `THEME_SCRIPT`)는 저장된 값이 `light`나 `dark`일 때만 `data-theme`을 붙인다. 저장하는 자리의 이름은 `eonje-theme`이다. **치른 값**: 어두운 값 24줄을 `tokens.css`에 두 번 적는다 (`[data-theme="dark"]`와 미디어 조건 안의 `:not([data-theme])`). 두 묶음이 같은지는 테스트가 본다 (`tests/styles/tokens.test.ts`). `light-dark()`로 한 번만 적는 길은 쓰지 않았다: Safari 17.5부터라 iOS 16에서 색이 통째로 빠진다 (브라우저 지원은 기억에서 적은 것이다. 재지 않았다)
- **화면의 틀** (`web/src/components/shell/`): 넓은 화면은 헤더(로고, 이름, 글자 메뉴), 좁은 화면은 아래 탭(Lucide의 돋보기와 별, 글자)이다. 메뉴의 목록과 "지금 어느 메뉴인가"(`menuOf`)는 `menu.ts`에 있고 둘이 함께 쓴다. 브라우저에서 도는 부품은 링크 하나(`MenuLink`)다: 주소를 읽어 `aria-current="page"`를 붙이고, 고른 모양은 그 속성을 보고 CSS가 정한다. 충전소 상세(`/stations/...`)는 찾기에 속한다. `/compare`는 화면 지도에서 찾기의 아래지만 `menuOf`에 없다: 지금은 없는 주소이고, 없는 주소에서 메뉴가 고른 것으로 보이면 안 된다. 비교 화면을 만들 때 더한다
- **헤더의 검색창은 넣지 않았다.** 검색창은 찾기 화면의 부품이라 찾기 PR에서 헤더에도 함께 들어온다. 좁은 화면 위쪽의 얇은 한 줄(화면 이름, 뒤로)도 화면마다의 것이라 넣지 않았다
- **상태의 화면**: `not-found.tsx`("찾는 화면이 없어요"), `error.tsx`("불러오지 못했어요", "다시 불러오기"), `loading.tsx`(옅은 회색의 자리. 깜빡이지 않는다). 셋 다 틀 안에 그려진다. 말하는 모양은 한 부품(`StateMessage`)이다. 으뜸 단추의 모양(`components/ui/button.ts`의 `PRIMARY_BUTTON`)이 여기서 처음 들어왔다: `<button>`과 링크가 같은 모양이어야 해서 부품이 아니라 클래스의 묶음이다. **Next 16.3부터 다시 부르는 함수의 이름은 `retry`다** (`reset`이 아니다. 설치된 Next의 문서 `node_modules/next/dist/docs/`에서 확인했다). 이 모양은 2026.12.28에 바뀌었다 (아래 "막힌 화면으로 만든 것")
- **견본과 다른 값 둘**: 단추의 좌우 여백 24px (견본 22px), 아래 탭의 아이콘과 글자 사이 4px (견본 2px). 간격 토큰에 없는 값을 쓰지 않았다
- **테스트는 81개다** (파일 13개. `make web-check`). 화면을 그리는 테스트는 파일 맨 위에 `// @vitest-environment jsdom`을 적는다: 기본 환경은 `node` 그대로다. `tests/setup.ts`가 `jest-dom`의 검사를 더하고 테스트마다 그린 것을 치운다 (Vitest의 전역을 켜지 않아서 Testing Library가 스스로 치우지 않는다). `next/link`는 가짜 없이 그려지고 `usePathname`만 가짜로 바꾼다
- 빌드: `/`, `/my`, `/_not-found`가 정적으로 만들어진다. CSS는 15KB다 (15,268바이트, 압축 전). `.next/static`은 1.3MB이고 그 절반이 글꼴이다
- **리뷰에서 고친 것 둘** (2026.12.26):
  - `unwrap`이 200으로 온 답의 모양을 보지 않았다. 본문이 `{"status":"ok"}`, `"hello"`, `null`이면 `{ok: true, data: undefined}`를 돌려줬다 (버릴 테스트로 돌려 봤다). 타입은 스펙이 약속한 모양이라 컴파일러가 잡지 못한다. 성공 쪽도 "객체이고 `data`가 있는가"를 보고 아니면 `unreachable`로 보낸다. `data`의 안쪽은 보지 않는다. **실패 쪽만 모양을 확인하고 성공 쪽은 타입을 믿었던 것이다**: 밖에서 온 값은 두 쪽 다 확인한다
  - `client.ts`에 `import "server-only"`를 넣었다 (`server-only` 0.0.1). "Next 서버에서만 부른다"를 문서만 말하고 있었다. 브라우저에서 도는 부품이 `api()`를 가져오면 빌드가 멈춘다 (버릴 화면으로 돌려 봤다: "You're importing a module that depends on \"server-only\" into a React Client Component module"). 이 패키지는 서버가 아닌 곳에서 읽으면 던지므로 Vitest에서는 빈 파일로 바꿔 읽는다 (`vitest.config.mts`의 `alias`. 없으면 `tests/api/client.test.ts`가 실패한다)
- **Test 세션에는 동작 목록을 통째로 넘긴다.** "앞 답의 목록 그대로"라고만 적어 넘겼더니 목록이 전달되지 않아 한 가지(아래 탭의 아이콘을 읽어 주지 않는 것)가 빠졌다. 다른 세션은 이 대화를 보지 못한다
- **보지 못한 것**: 브라우저에서의 모양 (헤더의 높이, 고른 메뉴의 밑줄, 아래 탭의 자리, 어두운 화면의 로고), 오류 화면과 불러오는 자리가 실제로 뜨는 것 (던지거나 기다리게 하는 화면이 아직 없다), 진짜 backend를 부르는 것, 컨테이너에서 `API_BASE_URL`로 backend에 닿는 것, 이미지의 크기와 메모리 (골격 때 440MB, 54MiB였다)

찾기 화면 (2026.12.26 결정. 화면 PR 셋 가운데 둘째, 브랜치 `feat/web-find`). 무엇이 어디에 놓이고 무슨 말을 하는지는 [web-design.md](./web-design.md) 4장("흐름", "와이어프레임", "시안")과 7장에 있다. 여기에는 그 문서가 정하지 않은 것과 코드의 규칙을 적는다.

- **이 PR에 넣는 것**: `/`의 찾기 화면 (조건이 없을 때의 화면, 검색, 필터, 목록, 페이지), PC 헤더의 검색창, 그 화면이 쓰는 부품 (충전소 한 줄, 하루 띠, 이용 제한 표시, 검색창, 필터, 이전과 다음), API 호출의 시간 제한, 실패를 오류 화면으로 넘기는 자리
- **운영에는 이 PR에서도 띄우지 않는다.** 위 "화면의 기초"에는 찾기 PR에서 띄운다고 적었다 (내 제안이었다). 찾기만 띄우면 목록의 모든 줄이 없는 주소(`/stations/{id}`)로 간다: 눌러서 갈 곳이 없는 것을 내놓지 않는다 (11장 7-2 "v1 화면은 그것만으로 완성된 모양이어야 한다"). 상세 PR 뒤에 따로 PR을 낸다 (이미지를 GHCR에 올리기, compose의 프로필 떼기, 노드의 설정)
- **최근 본 충전소는 상세 PR에 넣는다.** 기록은 상세가 열릴 때 쌓인다 (web-design.md 4장 "흐름"). 지금 만들면 늘 비어 있다. 조건 없는 `/`의 "최근 본 충전소"와 `/my`의 내용을 그때 함께 만든다. 이 PR의 조건 없는 `/`는 한 문장, 검색창, "동네로 찾기"다
- **주소가 이 화면의 상태 전부다.** 화면은 주소의 쿼리를 읽어 API를 부르고 그린다. 브라우저에 따로 들고 있는 상태가 없다: 필터와 페이지는 다음 주소로 가는 링크이고 검색은 `GET` 폼이다. 주소를 읽어 API의 조건으로 바꾸는 것, 조건 하나를 바꾼 주소를 만드는 것은 화면 밖의 함수로 두고 화면 없이 테스트한다. 쿼리의 이름은 API의 것 그대로다 (web-design.md 4장 "주소"). `page_size`는 주소에 없고 화면이 20으로 정한다 (API의 기본값과 같다)
  - 조건을 바꾸면 `page`를 뺀다 (1로 돌아간다). PC 헤더에서 검색하면 걸려 있던 필터도 뺀다 (web-design.md 4장 "화면 사이의 이동")
  - 필터의 링크는 기록에 쌓지 않고, 검색과 페이지는 쌓는다 (같은 곳). 쌓지 않는 링크를 Next에서 어떻게 거는지는 그 커밋에서 설치된 문서로 확인한다
  - 조건이 하나도 없으면 목록 API(`/v1/stations`)를 부르지 않는다 (목록을 보여 주지 않는다). 지역의 선택지(`/v1/districts`)는 그때도 부르므로 조건 없는 `/`도 backend가 죽으면 오류 화면이다. 모르는 이름만 있는 주소(`/?utm_source=…`)도 조건이 없는 것이다
- **틀린 값은 한 번만 고친다.** API가 `400 invalid`를 주면 `fields`에 든 이름을 주소에서 빼고 그 주소로 다시 보낸다 (web-design.md 4장 "막힌 곳과 나가는 길"). 웹은 값을 검사하지 않는다. `fields`에 주소에 없는 이름만 있으면 (뺄 것이 없다) 고칠 수 없는 것이므로 오류 화면이다: 같은 주소로 끝없이 다시 보내지 않는다
- **지역과 시설은 펼치는 목록으로 고른다.** web-design.md는 "알약으로 늘어놓지 않는다"까지만 정했고 시안에서는 눌리지 않는다. 필터 줄의 "지역"을 누르면 그 자리에서 목록이 펼쳐지고, 줄마다 이름과 충전소 수(`/v1/districts`의 `label`, `station_count`)이며 누르면 그 지역의 주소로 간다. 조건 없는 `/`의 "동네로 찾기"가 같은 목록이다. 시설(`/v1/facilities`)도 같은 모양이다
  - **화면에서는 하나만 고른다.** 여러 값이 든 주소(`sigungu_code=11680,11650`)는 그대로 API에 넘긴다: 주소는 API의 것이고 손으로 적은 주소와 공유된 주소가 열려야 한다. 그때 필터에는 "지역 2곳"처럼 수만 적는다
  - **이름이 없는 선택지(`label`이 `null`)는 목록에 넣지 않는다** (12장의 시설 코드 `BO`, 11곳). 코드를 그대로 보이면 뜻을 알 수 없다. 그 충전소들은 검색과 다른 필터로는 나온다
  - 선택지는 조건 없는 `/`와 목록 둘 다에서 부른다. 목록과 함께 한 번에 부른다 (셋을 차례로 기다리지 않는다)
- **API가 실패하면 던진다.** `unwrap`의 `{ok: false}`를 화면이 받아 그리지 않고, 함수 하나가 던져서 `error.tsx`가 받는다 (위 "화면의 기초로 만든 것"에서 미뤄 둔 것). "다시 불러오기"가 이미 거기에 있고 화면마다 실패를 그리는 코드가 생기지 않는다. 화면이 스스로 다루는 `reason`은 둘뿐이다: 찾기의 `invalid`(주소를 고친다), 상세의 `station_not_found`(없는 충전소 화면. 상세 PR). 던지는 값에는 `status`와 `reason`만 싣는다: 서버의 로그에 남고 브라우저에는 가지 않는다
- **API 호출은 8초에서 끊는다** (`client.ts` 한 곳). backend는 쿼리 하나를 5초에서 끊고 `500 server_error`를 답한다 ("조회 서버의 DB 접속"). 웹이 5초에 맞추면 그 답이 오기 전에 먼저 끊는다. 목록은 쿼리 다섯을 잇따라 부르므로 가장 나쁜 때는 8초도 넘는다 (계산이다. 운영에서 잰 목록은 가장 느린 것이 105ms였다, "목록 조회의 운영 측정"). 끊긴 호출은 `unreachable`이다 (`status`는 `null`). 값은 `web/src/env.ts`에 두지 않고 `client.ts`의 상수다: 환경마다 달라질 값이 아니다
- **문장과 단계는 받은 그대로 그린다** (위 "화면의 기초"). 줄의 한마디는 `summary.text`, 하루 띠의 짙기는 `today_levels`(1~5, `null`은 빗금), 흐린 글자와 빗금은 `summary.kind`와 `occupancy`가 `null`인지로 정한다. 웹은 `today`(비율)를 읽지 않는다
- **이 PR에서 하지 않는 것**: 최근 본 충전소와 `/my`, 지도, 입력하는 동안 추천, 최근 검색어, 내 위치 근처, backend의 요청 ID (12장)
- 만드는 순서: ① 이 규칙 ② API 호출의 바닥 (시간 제한, 던지는 함수) ③ 주소와 조건의 함수 ④ 충전소 한 줄과 하루 띠 ⑤ 검색창과 필터 ⑥ 찾기 화면 ⑦ 만든 것의 기록

찾기 화면으로 만든 것 (2026.12.26, 브랜치 `feat/web-find`. 개발 PC(윈도우)에서 `make web-check`와, 개발 DB에 붙인 개발 서버를 화면 없는 Chrome으로 띄워 확인했다. 폭은 1280px과 390px, 밝게와 어둡게다. **운영 데이터와 실제 휴대폰으로 본 것은 여기에 없다**):
- **파일이 놓인 곳**: 주소와 조건의 함수는 `web/src/find/conditions.ts` (화면 없이 테스트한다), 화면은 `web/src/app/page.tsx`, 찾기의 부품은 `web/src/components/find/`, 충전소 한 줄과 하루 띠는 `components/station/`, 던지는 함수는 `web/src/api/failure.ts`(`dataOrThrow`, `ApiFailure`)다
- **주소를 읽는 규칙** (`readConditions`): 아는 이름 여섯(`q`, `sigungu_code`, `facility`, `speed`, `restricted`, `page`)만 읽는다. 같은 이름이 여러 번이면 마지막 것이다 (backend가 그렇게 읽는 것을 개발 서버에서 봤다: `speed=fast&speed=slow`의 답이 `speed=slow`의 답과 같았다). 앞뒤 공백을 떼고 빈 값은 없는 것이다. 값은 문자열 그대로 API에 넘긴다. `page`만 있는 주소는 조건이 없는 것이다
- **기록에 쌓는 것과 쌓지 않는 것**: 필터는 `<Link replace scroll={false}>`, 검색은 `next/form`의 `<Form action="/">`(GET, 쌓는다), 페이지는 보통의 링크(쌓는다, 맨 위로 간다)다. 설치된 Next 16.5.1의 문서(`api-reference/components/link.md`, `form.md`)에서 읽고 브라우저에서 `history.length`로 봤다: 지역을 고르면 1 늘고, 급속과 "누구나 쓸 수 있는 곳만"을 눌러도 그대로이고, 다음을 누르면 1 늘고, 뒤로 가면 앞의 목록이 그대로였다. "동네로 찾기"에서 고르는 것은 화면이 바뀌는 것이라 쌓는다 (`OptionList`의 `replace={false}`)
- **지역과 시설의 목록은 브라우저의 상태다** (`FilterBar`, `DistrictFinder`가 `"use client"`). 처음에는 `<details>`로 하려 했다. 링크로 주소만 바뀌면 `<details>`가 열린 채 남아서 버렸다. 주소 밖의 상태는 "어느 목록이 펼쳐져 있는가" 하나뿐이다
- **틀린 주소**: `/?q=강남&page=0&speed=x`가 `/?q=강남`으로 고쳐지고 1,105곳이 나왔다 (개발 DB). backend의 답은 `400`에 `fields: {speed, page}`였다. **첫 응답의 상태 코드는 307이 아니라 200이다**: 루트의 `loading.tsx`가 먼저 나가고 `redirect`는 그 뒤의 흐름에 실려 브라우저에서 주소가 바뀐다 (응답 본문에서 `NEXT_REDIRECT;replace;/?q=…;307`을 봤다). 12장의 "`loading.tsx`와 404"와 같은 까닭이다. 스크립트를 끈 브라우저에서 고쳐지는지는 보지 않았다
- **끝을 넘은 페이지와 찾은 것이 없을 때**: backend는 둘 다 `200`이다 (`page=9999`는 `count` 1105에 `results` 0개, 없는 검색어는 `count` 0). 화면이 둘을 갈라 그린다: "마지막 페이지를 지났어요"와 "첫 페이지로", `"강남"에 맞는 충전소가 없어요`와 "조건 지우기". 처음에는 `"강남"로 찾은 충전소가 없어요`였다. 받침이 있는 검색어에서 조사가 틀려서 (테스트를 쓰다 나왔다) 받침을 따지지 않는 말로 바꿨다. **문장에 검색어를 넣을 때는 조사가 붙지 않는 꼴로 쓴다**
- **화면을 보고 바꾼 것 넷** (2026.12.26. 사용자가 개발 서버에서 눌러 보고 "조악하다", "너무 파랗다"고 했다. 문서와 견본은 [web-design.md](./web-design.md)에서 함께 고쳤다):
  - **찾기 화면에서는 헤더의 검색창을 그리지 않는다** (`HeaderSearch`가 주소를 읽는다). 넓은 화면에서 검색창 둘이 위아래로 붙어 겹쳐 보였다. 다른 화면에서는 헤더에 있고, 입력창이 32px인 낮은 모양이다 (`SearchBox`의 `compact`): 60px 헤더에 44px짜리를 넣으면 위아래가 꽉 찼다 (헤더 61px에 검색창 42px로 쟀다. 고치기 전의 54px는 계산이다)
  - **검색창의 초점은 굵은 테두리(3px)가 아니라 알약의 가는 테두리다.** 글자를 넣는 칸은 브라우저가 마우스로 눌러도 초점 테두리를 그려서, 누를 때마다 검은 띠가 둘러졌다. 키보드로 옮겨 온 사람에게도 가는 선만 나온다: "초점 테두리를 없애지 않는다"의 예외다
  - **고른 필터의 바탕은 메인 색이 아니라 뒤집힌 색(밝은 화면에서 먹)이다.** 필터는 여럿을 고르는데 으뜸 단추와 같은 색이면 파란 덩어리가 넷까지 생긴다. 띠에 값이 칠해지면 파랑이 더 는다. 상세의 전체/급속/완속도 같은 색으로 만든다
  - **빗금의 줄은 붐비는 정도의 둘째 단계(파랑)가 아니라 선의 색(회색)이다.** 기록 없는 줄이 이어지면 목록 전체가 파랗게 보였다. **값이 없는 칸에는 "지금"의 테두리를 두르지 않는다**: 가리킬 값이 없고 줄마다 네모가 되풀이됐다
- **리뷰에서 고친 것** (2026.12.26): 집계가 통째로 없으면(`period`가 `null`) 줄에 띠를 그리지 않는다 (web-design.md 4장이 정한 것인데 빗금 띠를 그리고 있었다). 속도를 모르는 충전기가 섞인 곳은 "급속 2대, 그 밖 3대"로 적는다 (전에는 "급속 2대"만 나와 대수가 줄어 보였다). 여럿이 든 주소에서 고른 줄을 누르면 그것만 풀린다 (전에는 전부 풀렸다). CI가 띄운 이미지에서 확인하는 주소를 `/`에서 `/my`로 바꿨다: `/`는 backend가 없으면 실패하는데도 기다리는 자리가 먼저 나가 200이고 글자 확인도 통과했다 (리뷰가 띄워서 봤다)
- **PR의 CI에서 타입 검사가 실패했다** (2026.12.26): `page.tsx`가 Next가 만들어 주는 `PageProps<"/">`를 썼는데, 그 타입은 `next dev`나 `next build`가 돈 뒤에야 `.next/` 아래에 생긴다. CI는 빌드 전에 타입 검사를 돌려서 없었고, 개발 PC에는 `.next/`가 늘 있어서 `make web-check`가 통과했다. props의 타입을 손으로 적었다. **만들어지는 전역 타입은 쓰지 않는다.** 개발 PC의 통과가 깨끗한 체크아웃의 통과가 아니라는 것은 그대로 남는다: `.next/`를 뺀 설정으로 타입 검사를 돌려 봐서 확인했다
- **시안과 다르게 된 것** (API에 그 값이 없거나 토큰에 없는 값이다): 줄의 이용 제한 표시는 "이용 제한" 넉 자다 (목록의 답에는 제한의 내용이 없다. 상세에 있다. 2026.12.28에 자물쇠 아이콘으로 바꿨다: web-design.md 7장 "충전소 한 줄"). 이름이 `null`인 충전소는 "이름 없는 충전소"다. 줄의 한마디는 `summary.text` 그대로이고 "지금 시간에는"을 앞에 붙이지 않는다. 시안의 2px, 6px 여백은 토큰의 4px로 맞췄다
- **만들어지지 않는 클래스가 없는지**: 커밋마다 빌드한 CSS에서 새 클래스를 찾았다 (④ 26개, ⑤ 36개, ⑥과 고친 것들). 빠진 것은 없었다. 변형이 붙은 클래스(`focus-within:border-strong`)는 파일에서 `\:`로 적혀 있어 그렇게 찾아야 나온다
- **테스트**: 25개 파일 299개 (Vitest. 리뷰에서 고친 것의 15개를 더한 수다). 화면(`app/page.tsx`)은 `fetch`와 `redirect`를 가짜로 바꿔 부른 주소와 던진 값을 본다. 기록에 쌓이는지, 스크롤, 색은 jsdom에서 보이지 않아 위의 브라우저 확인으로 갈음했다
- **보지 못한 것과 만들지 않은 것**은 12장에 있다 ("찾기 화면에서 보지 못한 것")

상세 화면 (2026.12.27 결정. 화면 PR 넷 가운데 셋째, 브랜치 `feat/web-detail`). 무엇이 어디에 놓이는지는 [web-design.md](./web-design.md) 4장과 7장에 있다. 여기에는 코드를 짜기 전에 정한 것을 적는다.

- **화면을 감싸는 `loading.tsx`를 두지 않는다.** 없는 충전소는 `404`여야 하는데 (web-design.md 4장), 기다리는 자리가 먼저 나가면 응답의 상태 코드가 그때 `200`으로 정해진다. 쟀다 (2026.12.27, 웹을 임시 폴더에 복사해 `next build`와 `next start`로 띄우고 0.4초 뒤 `notFound()`를 부르는 임시 화면을 넣었다):

  | `loading.tsx`의 자리 | 있는 충전소 | 없는 충전소 | 틀린 쿼리 (`?page=abc`) |
  |---|---|---|---|
  | 루트 | 200 | 200 (화면은 404이고 `noindex`가 붙는다) | 200 (찾기 PR에서 본 값) |
  | 그 화면의 폴더 | 200 | 200 | 307 |
  | 감싸는 것이 없다 | 200 | 404 | 307 |

  12장에 적어 둔 "화면의 폴더로 내린다"는 답이 아니었다: 내려도 그 화면을 감싸는 것은 같다. 없는 주소(`/nothing/here`)는 어느 경우에나 `404`다. Googlebot의 이름으로 불러도 `200`이었다
- **그 대신 누른 것이 기다리는 중임을 알린다** (web-design.md 7장 "상태 넷"의 "바뀌는 중"). 링크 안에 둔 `PendingMark`가 Next의 `useLinkStatus`로 기다리는 중을 알고 `data-pending`을 단 빈 요소를 그린다. 흐려지는 쪽은 CSS의 `:has`로 그것을 본다 (`components/ui/pending.ts`): 브라우저의 상태를 부품 사이로 넘기지 않는다. 충전소 한 줄과 고를 것의 줄은 자신이 흐려지고, 필터와 페이지와 검색은 찾기 화면의 목록을 흐리게 한다. 답이 0.3초(`delay-pending`) 안에 오면 흐려지지 않는다. "찾기" 단추는 같은 시간이 지나면 "찾는 중"이 되고 다시 눌리지 않는다 (`useFormStatus`). 찾기 PR이 만들지 않고 남긴 것이다 (12장)
- **필터의 목록은 고른 자리에서 닫지 않는다.** 닫으면 누른 링크가 사라져 기다리는 중을 알릴 수 없다. 새 목록이 오면 닫힌다: `FilterBar`가 펼친 것을 그때의 주소와 함께 기억하고 주소가 달라지면 닫힌 것으로 본다. 처음에는 주소를 `key`로 주어 새로 그렸는데, 방금 누른 필터에서 키보드 초점이 사라졌다 (Test 세션이 테스트를 쓰다 찾았다)
- **히트맵은 라이브러리 없이 그린다.** API가 칸마다 단계와 문장을 주므로 계산할 것이 없고, 칸은 누르고 키보드로 옮겨 다니는 단추다. 하루 띠와 같은 칸, 같은 색 이름을 쓴다. 축과 눈금이 있는 그림(예보)이 생기면 그때 다시 본다
- **최근 본 충전소**는 web-design.md 4장대로다: 브라우저에 ID와 이름과 주소, 상세가 `200`일 때 적는다, `/`에 다섯 곳. `/my`에는 스무 곳까지 둔다
- **개발 서버를 운영의 backend에 붙여 본다**: `make web-run API=http://<노드의 Tailscale 주소>:8000`. 조회만 한다. 개발 DB의 집계는 11월 8일에서 끝나 띠가 전부 빗금이다 (12장)

바뀌는 중으로 만든 것 (2026.12.27. 개발 PC에서, 운영의 backend에 붙인 개발 서버를 화면 없는 Chrome으로 띄우고 응답을 1.5초 늦춰서 봤다):

- 루트의 `loading.tsx`와 그 테스트를 지웠다. `components/ui/pending.ts`(클래스의 묶음, 기다리는 시간), `ui/PendingMark.tsx`, `find/SubmitButton.tsx`를 더했다. 토큰 둘이 늘었다: `delay-pending` 300ms, `opacity-pending` 0.5
- **본 것**: 빠른 답(80ms 뒤)에는 목록이 그대로다. 늦은 답에는 0.15초 뒤 그대로이고 0.75초 뒤 흐리다(0.5), 답이 오면 돌아온다. 지역의 목록에서 고르면 누른 줄과 목록이 흐려지고 목록은 펼쳐진 채이다가 답이 오면 닫힌다. 검색은 0.15초 뒤 "찾기", 0.65초 뒤 "찾는 중"이고 목록이 흐리다. 충전소 한 줄은 누른 줄만 흐려진다 (옆의 줄과 목록은 그대로)
- 새 클래스는 개발 서버의 CSS에서 찾았다 (`group-has-…/pending:opacity-pending`, `has-[[data-pending]]:opacity-pending`, `delay-pending`). 운영 방식의 빌드(`next build`)의 CSS에서도 찾았다
- **테스트**: 27개 파일 341개 (Vitest). 펼친 목록을 주소와 함께 기억하게 한 첫 판은 닫힌 목록이 원래 주소로 돌아오면 저절로 다시 펼쳐졌다 (필터를 켰다 끄면). 주소가 달라지면 기억을 지우게 고쳤다. 흐려지는 것 자체(`:has`, 0.3초, 0.5)와 `next/form`이 `useFormStatus`를 켜는 것은 jsdom에서 보이지 않아 위의 브라우저 확인으로 갈음했다. `src/app` 아래에 `loading.tsx`가 다시 생기면 실패하는 테스트를 두었다. "조건 지우기"와 "첫 페이지로"에도 표시를 넣었다 (Test 세션의 지적)
- 운영 데이터의 띠에서 다섯 단계의 색이 칠해진 것을 이때 처음 봤다 (어두운 화면, 한 장). 12장의 "띠의 색"은 사용자가 화면으로 보고 닫는다

상세 화면으로 만든 것 (2026.12.27. 개발 PC에서, 운영의 backend에 붙인 개발 서버를 화면 없는 Chrome으로 봤다):

- **화면**: `/stations/{id}` (`app/stations/[id]/page.tsx`, `not-found.tsx`). 위에서부터 맨 윗줄(뒤로, 길찾기, 공유), 이름과 주소와 한 줄의 사실, 이용 제한, 전체/급속/완속, 결론, 고른 칸의 줄, 히트맵과 범례(끝에 ⓘ), 요일의 문장, 충전기, 기본 정보다. 그리지 않는 함수는 `src/station/`에 있고 (`pattern.ts`, `chargers.ts`, `facts.ts`, `links.ts`, `source.ts`, `useSelectedSlot.ts`) 부품은 `components/station/`에 있다 (칸의 색 클래스 `levels.ts`도 여기다)
- **종류(전체, 급속, 완속)는 주소에 있다** (`?speed=`). 기록에 쌓지 않고 스크롤을 옮기지 않는다 (`replace scroll={false}`). **고른 칸은 주소에 두지 않는다** (`useSelectedSlot`): 칸을 옮길 때마다 주소가 바뀌면 뒤로 가기가 칸을 하나씩 되짚는다
- **경로의 ID는 풀어서 API에 넘긴다.** Next가 주는 값은 인코딩된 채여서 그대로 넘기면 두 번 인코딩된다 (Test 세션이 찾았다). 종류를 고르는 줄은 죽은 충전소에는 없다
- **히트맵**: 7×24칸이 초점을 받는 한 덩어리다. 방향키로 옮기고 (Alt, Ctrl, Meta와 함께면 브라우저에 맡긴다), 누르면 가장 가까운 칸이 골라진다 (칸 사이의 틈을 눌러도). 칸과 요일·시의 글자는 읽어 주지 않고 고른 칸의 줄이 읽힌다 (`aria-live`). 초점은 3px 고리 대신 고른 칸의 굵은 테두리로 보인다: 검색창에 이은 둘째 예외다. "지금으로 돌아가기"는 늘 자리를 차지하고 누른 뒤 초점이 히트맵으로 간다
- **구역의 제목은 화면에 없다** (읽어 주는 프로그램에만 있다). 기본 정보의 줄은 이름 대신 아이콘이고 값만으로 읽히게 적는다 ("주차 무료"). 사용자가 화면을 보고 정했다: 구역마다 제목이 있으니 문서처럼 보였다
- **뒤로**는 앞의 기록이 이 사이트의 것이면 `router.back()`이고 아니면 `/`로 가는 링크다. 브라우저의 `navigation.currentEntry.index`로 안다 (없는 브라우저에서는 링크). 쟀다: 목록을 1026px 내린 뒤 상세에 갔다가 뒤로 가면 같은 자리로 돌아온다. 주소로 바로 들어온 상세에서는 `/`로 간다
- **길찾기**는 카카오맵의 주소다 (`https://map.kakao.com/link/to/이름,위도,경도`, 새 탭). 좌표가 없으면 단추가 없다. **공유**는 기기의 공유 창이고 없으면 주소를 복사하고 2초 동안 알린다. **ⓘ**는 범례의 끝에서 설명 상자를 연다: 출처가 여기에 있다
- **최근 본 충전소** (`src/recents/`): `localStorage`의 `eonje-recents`에 ID, 이름, 주소를 스무 곳까지 둔다. 상세가 `200`으로 그려질 때 적는다 (`RecordVisit`). 화면은 `useSyncExternalStore`로 읽고 서버에서는 "아직 모른다"(`null`)여서 아무것도 그리지 않는다: 기록이 있는 사람에게 빈 화면의 말이 잠깐 보이지 않는다. 저장소를 막은 브라우저에서는 기록이 없는 것처럼 돈다
- **없는 충전소의 화면은 `usePathname`을 쓰지 않는다.** 기록에서 그 충전소를 지우려면 ID가 필요한데 `not-found.tsx`는 받지 못한다. 처음에 `usePathname`으로 읽었더니 개발 서버에서 화면이 같은 주소를 끝없이 다시 불렀다 (쟀다: 3초에 22번, 화면의 글이 사라졌다). `location`을 한 번 읽게 바꾸니 멈췄다 (`ForgetStation`). 빌드한 서버에서도 그런지는 보지 않았다
- **내 충전소** (`/my`): 최근 본 충전소, "기록 지우기"(누른 뒤 초점이 "충전소 찾기"로 간다), 화면 이름 옆의 화면 바꾸기 아이콘. 설정 화면, 출처, 문의는 두지 않았다 (web-design.md 4장). 화면 바꾸기는 달과 해 둘이고 기기 설정으로 되돌리는 칸이 없다
- **첫 화면의 "동네로 찾기"**는 넓은 둥근 상자가 됐고 검색 단추는 돋보기 아이콘이 됐다. 검색창의 자리 글은 입력의 보기다 ("예) 강남구청 또는 테헤란로 152". 운영에서 둘 다 결과가 나오는 것을 봤다)
- **리뷰에서 고친 것** (2026.12.27): 출처를 상세의 맨 아래에 늘 한 줄로 적는다. ⓘ 안에만 있어서 히트맵이 없는 충전소(집계 없음, 모두 고장)의 상세에는 출처가 없었다 (NFR-30). 충전기 묶음이 세던 고장 수(`abnormal`)는 읽는 화면이 없어 지웠다: 고장 수는 API의 `abnormal_count`를 쓴다. 문서 다섯 곳이 코드와 달랐다
- **아이콘 파일** 셋을 `app/`에 두었다 (`icon.svg`, `favicon.ico`, `apple-icon.png`. web-design.md 2장). 빌드의 경로 목록에 나온다
- **토큰 셋이 늘었다**: `size-icon-sm` 16px, `size-popover` 320px, `radius-box` 16px
- **사용자가 화면을 보고 바꾼 것이 많다**: 구역 제목, 아이콘, 검색 단추, 길찾기의 크기와 자리, 화면 바꾸기의 모양, 동네로 찾기. 그래서 부품을 고칠 때는 web-design.md와 design-system.html을 먼저 고치고 코드를 고치기로 했다
- **테스트**: 57개 파일 842개 (Vitest. 리뷰에서 고친 것까지 더한 수다). `make web-check`가 빌드까지 통과한다 (2026.12.27)
- **보지 못한 것과 만들지 않은 것**은 12장에 있다 ("상세 화면에서 보지 못한 것")

UI 점검으로 고친 것 (2026.12.28, 브랜치 `fix/web-ui-walkthrough`. 운영의 backend에 붙인 개발 서버를 화면 없는 Chrome으로 PC 1280px과 휴대폰 390px, 밝게와 어둡게로 서른 장쯤 찍어 봤다. 실제 휴대폰은 아니다). 모양의 규칙은 web-design.md 7장에 있다.

- **기준을 정했다: 휴대폰에서 깨지거나 못 쓰는 것은 웹에서 고치고, 더 좋아지는 것은 앱으로 넘긴다.** 휴대폰 앱은 React Native로 따로 만든다 (사용자의 결정). 그래도 공유한 주소와 검색으로 오는 사람은 휴대폰의 브라우저로 연다. 그래서 가로로 넘치는 것, 눌리지 않는 것, 읽히지 않는 것만 웹의 일이다. 아래에서 올라오는 판, 움직임, 옆으로 미는 필터 줄은 앱의 일이다. web-design.md는 웹과 앱이 함께 쓰는 문서라 문구와 색과 정보의 순서는 앱으로 넘어가고, 버려지는 것은 좁은 화면에 맞춘 CSS뿐이다
- **개발 서버는 `127.0.0.1`로 열면 화면만 나오고 단추가 동작하지 않았다.** Next의 개발 서버는 시작한 이름(`localhost`)이 아닌 주소의 개발용 요청을 막는다. `make web-run`과 CLAUDE.md가 안내하는 주소가 `127.0.0.1:3000`이어서, 그대로 열면 "내 충전소"가 비어 보이고 필터가 열리지 않았다. `next.config.ts`에 `allowedDevOrigins: ["127.0.0.1"]`을 넣었다 (재 봤다: 넣기 전에는 `localhost`만 살아 있었고 넣은 뒤 둘 다 산다). 빌드한 서버와는 상관없다. 두 주소는 브라우저에게 다른 사이트라서 최근 본 충전소가 서로 보이지 않는다. 상세 PR에서는 이것을 보지 못했다: 그때 무엇으로 열었는지 적어 두지 않았다
- **목록의 이용 제한은 자물쇠 아이콘이다.** 테두리 글자 "이용 제한"은 17px 이름 옆에서 아래로 처져 보였고 (사용자가 봤다), "강남"을 찾으면 스무 줄 가운데 열 줄에 붙었다. 재 봤다: 아이콘 16px, 이름 글자의 가운데와 0.5px 차이, 이름과의 사이 3.9px. 이름과 아이콘 사이는 줄이 바뀌지 않는 빈칸이다: 빈칸이 없으면 읽어 주는 이름이 "주차장이용 제한"으로 붙는다 (테스트를 쓰다 나왔다). 빈칸만으로는 자물쇠가 혼자 다음 줄로 떨어졌다 (리뷰에서 나왔다. 아이콘 같은 상자의 앞에서는 줄이 바뀔 수 있다). 처음에 "폭 320px까지 열 곳 모두 같은 줄"이라고 적었는데 세 폭만 잰 것이었다: 280~430px을 1px씩 재니 한 곳이 280~292px에서 떨어졌다. 이름의 마지막 글자와 빈칸과 자물쇠를 줄이 바뀌지 않는 덩어리로 묶었다
- **상세의 이름은 넓은 화면에서 21px이다** (좁은 화면은 17px 그대로). 맨 윗줄과 12px 떨어진다
- **죽은 충전소는 결론이 살구 바탕의 경고 줄이다.** 처음에는 충전기 구역의 "모두 고장이에요"만 뺐다 (결론과 같은 말이 두 번이었다). 그러자 가지 말라는 말이 "아직 기록이 충분하지 않아요"와 같은 색 없는 작은 글자 하나로 남았다 (테스트를 쓰다 나왔다. 내가 놓쳤다). 지우지 않고 결론 쪽으로 옮겼다. 경고 줄의 모양은 부품 하나다 (`components/station/FaultLine.tsx`): 결론과 충전기 구역 두 곳에 따로 적었더니 한쪽에만 줄바꿈 규칙이 들어가 있었다
- **하지 않은 것**: 휴대폰에서 필터 다섯 개가 두 줄이 되는 것 (동작한다. 위 기준으로 앱의 일이다). 운영기관이 덧붙인 글(`note`)을 기본 정보의 줄로 옮기는 것은 만들었다가 되돌렸다: 충전소 240곳쯤을 열어 봤는데 그 글이 있는 곳이 없었다. 본 적 없는 것을 위해 고치지 않는다
- **테스트**: 57개 파일 865개 (Vitest. 리뷰에서 고친 것까지 더한 수다). `make web-check`(빌드까지)는 푸시 때 돌지 않는다: 푸시의 훅은 `make check`이고 그것은 Python 쪽 검사다. web의 검사는 PR의 CI에서 돈다. 처음에 "푸시 때 돈다"고 적었다 (리뷰에서 나왔다)

이용 제한의 문장으로 만든 것 (2026.12.28, 브랜치 `feat/restriction-sentence`). 묶음과 문장과 낱말의 규칙은 web-design.md 7장 "이용 제한의 문장"에 있다.

- **운영기관이 쓴 글을 화면에 보이지 않고, backend가 여섯 묶음 가운데 하나의 문장으로 바꿔 준다.** UI 점검에서 "시설 상황에 따라 이용이 제한될 수 있음"이 해요체와 섞여 보였다 (사용자가 봤다). 웹에서 바꾸지 않고 API에서 바꾼다: 앱(React Native)이 같은 문장을 받는다. 웹에 있던 "거주자 전용"의 판정(`restrictionTitle`)은 지웠다: 같은 판단이 두 곳에 있었다
- **응답**: 상세에 `restriction`이 생겼다 (`{kind, text}`, 제한이 아니면 `null`). `kind`는 `vehicles`, `residents`, `staff`, `outsiders`, `facility`, `other`이고 한번 내보냈으므로 바꾸지 않는다. `restriction_detail`(받은 글)은 남겼다: 내보낸 값을 지우지 않는다. 목록의 응답은 그대로다 (자물쇠만 있다). 스펙에서 enum의 이름을 `RestrictionKind`로 정했다 (`ENUM_NAME_OVERRIDES`): `kind`라는 필드가 둘이 되면 이름을 정해 주지 않은 쪽 때문에 생성이 경고로 끝난다
- **규칙은 `stations/restrictions.py`다** (DB를 읽지 않는다. 점유율을 말로 옮기는 `sentences.py`와 따로 뒀다). 빈칸을 지운 글에서 낱말을 찾고 위에서부터 먼저 맞는 묶음에 넣는다: 시간(그 밖), 방문객과 고객(그 밖), 지정 차량, 거주자, 시설 사정, 직원과 관계자, 외부인, 그 밖 (리뷰에서 시간의 낱말을 넓히고 시설 사정을 직원 앞으로 옮겼다: "야간 입주민 외 이용불가", "관공서 사정에 따라 이용 제한" 같은 글이 들어올 때를 본 것이고 지금의 221가지는 같은 묶음으로 간다). 제한된 곳인지는 selector가 정한다 (`limit_yn`이 `Y`일 때만 문장을 만든다)
- **확신이 없는 글은 그 밖으로 보낸다: 틀린 말보다 덜 알려 주는 말이 낫다.** 처음 규칙에서는 "18시 이후 및 주말, 공휴일에는 입주민 외 … 충전 불가"가 "거주자만 이용할 수 있어요"가, "직원 및 방문객 사용가능"이 "직원과 관계자만 이용할 수 있어요"가 됐다 (221가지를 모두 갈라 보고 찾았다). 그래서 시간과 방문객을 말하는 글은 다른 묶음을 보기 전에 멈춘다
- **센 것** (2026.12.28, 운영 DB의 `mart.station`에서 조회만 했다. 글 221가지를 모두 뽑아 이 PC에서 함수로 갈랐다: 묶음의 수는 계산한 값이다): 제한 6,847곳 가운데 거주자 3,104곳(45.3%), 시설 사정 1,643곳(24.0%), 외부인 1,404곳(20.5%), 직원과 관계자 285곳(4.2%), 그 밖 283곳(4.1%. 글이 없는 146곳을 더한 수다), 지정 차량 128곳(1.9%)
- **예상과 달랐던 것**: 처음에는 검색 여섯 가지로 훑은 960곳의 표본으로 묶음을 넷으로 잡았다. 표본에서 "외부인"은 1%쯤이었는데 전체에서는 20.5%로 세 번째로 큰 묶음이다. 규칙: 문구를 정하는 수는 표본이 아니라 전체에서 센다. 검색어로 고른 표본은 그 낱말 쪽으로 기운다. 묶음별 수도 처음에는 큰 글 60가지와 "그 밖" 80가지만 보고 어림했다 (153곳, 96가지가 빠져 있었다). 위의 틀린 두 글은 그 빠진 쪽에 있었다
- **화면**: 이용 제한 상자는 자물쇠와 문장 하나다 (굵은 한마디가 없다). 웹은 `kind`로 가르지 않고 `text`를 그대로 그린다. 이 값이 없는 backend(배포 전의 운영)를 보고 띄우면 상자를 그리지 않는다. 봤다 (화면 없는 Chrome, 로컬 backend): 거주자, 시설 사정, 글 없는 곳의 세 문장과 제한이 아닌 곳의 빈 자리. 어두운 화면은 보지 않았다 (모양과 색은 바꾸지 않았다)
- **테스트**: backend 1,178개 (그 가운데 `test_station_restrictions.py` 253개: 운영의 글과, 규칙의 순서를 가르려고 만든 글), web 57개 파일 865개
- **배포**: 머지하면 backend가 배포된다. 응답에 값이 하나 느는 변경이다. 웹은 아직 운영에 없다

막힌 화면으로 만든 것 (2026.12.28, 브랜치 `fix/web-state-screens`). 모양의 규칙은 web-design.md 7장 "막힌 화면"에 있다.

- **화면 전체가 말 하나가 되는 셋(오류, 없는 주소, 없는 충전소)을 가운데의 조용한 모양으로 바꿨다.** 전에는 결론 문장과 같은 가장 큰 글자의 제목이 왼쪽 위에 있고 메인 색 알약 "다시 불러오기"가 있었다. 사용자가 봤다: 단추가 이상하다, 보통의 오류 페이지처럼. 테두리만 있는 알약으로 바꾸는 안도 이상하다고 해서 글자로 정했다. 단추를 없애지는 않았다: 다시 부르면 풀리는 경우가 대부분이고, 홈 화면에 올려 쓰면 새로고침이 없다
- **부품이 둘로 갈렸다.** `BlockedScreen`(화면 전체, 가운데, 아이콘, `h1`)과 `StateMessage`(화면 안의 빈 구역, 왼쪽, `h2`). 전에는 `StateMessage` 하나가 `as`로 제목의 단계를 골랐다. 막힌 화면 셋이 옮겨 가자 `h1`을 쓰는 곳이 없어져서 `as`를 없애고 `h2`로 고정했다 (테스트를 쓰다 나왔다): 새로 쓰는 곳이 한 화면에 `h1`을 둘 만들 수 없다
- **나가는 길은 클래스의 묶음 둘이다** (`BLOCKED_ACTION`: 링크의 색, `BLOCKED_ACTION_QUIET`: 흐린 색). `<button>`("다시 불러오기")과 링크("충전소 찾기")가 함께 써야 해서 부품이 아니다. 오류에만 둘째 길("충전소 찾기")이 있다: 다시 불러도 안 될 때 나갈 곳이다
- **토큰 하나를 더했다**: `size-icon-lg` 40px (`tokens.css`, `globals.css`, web-design.md 6장, 견본)
- **재 봤다** (화면 없는 Chrome, 없는 주소와 없는 충전소, 1280px과 390px, 밝게와 어둡게): 제목 21px과 17px, 가운데 정렬, 아이콘 40px, 누르는 자리 44px, 가로로 넘치지 않는다. **오류 화면의 모양은 띄워 보지 못했다**: backend가 꺼져야 나오고 그 서버는 내가 띄운 것이 아니었다. 같은 부품이고 견본 페이지로 모양만 봤다 (동작은 아래 줄)
- **찾기의 오류에서는 찾기로 가는 링크가 화면을 바꾸지 못했다** (리뷰에서 나왔다). Next는 주소의 길(pathname)이 바뀔 때만 오류를 지운다. 찾기는 조건이 쿼리에 있어서 `/?q=강남`의 오류에서 `/`로 가면 길이 같다: 주소만 바뀌고 오류 화면이 남았다. 새로 넣은 "충전소 찾기"뿐 아니라 헤더의 로고와 "찾기"도 전부터 그랬다. `error.tsx`가 쿼리를 읽고 (`useSearchParams`) 처음과 달라지면 `reset`을 부른다 (`retry`는 다시 받고, `reset`은 오류만 지운다: 새 화면은 이미 받아 와 있다). 봤다: 목록 요청 하나만 500을 주는 대리 서버와 따로 띄운 개발 서버에서, `/?q=boom`의 오류 화면에서 "충전소 찾기"와 아래 탭의 "찾기"를 누르면 첫 화면이 나오고, 계속 실패하는 주소에서 "다시 불러오기"를 누르면 오류 화면이 남는다. 그 서버는 CSS가 만들어지지 않아 모양은 보지 못했다. 조건 없는 찾기(`/`)에서 난 오류는 길도 쿼리도 같아서 이 방법으로도 풀리지 않는다 (테스트를 쓰다 나왔다): 그 화면에서는 "충전소 찾기"를 그리지 않는다. 헤더의 로고와 "찾기"는 그 경우 눌러도 그대로다 ("다시 불러오기"는 된다)
- **나가는 길 둘 사이를 8px 띄웠다** (리뷰에서 나왔다. 붙어 있었다: 누르는 것끼리 8px 이상 떨어진다는 규칙을 어겼다)
- **하지 않은 것**: 화면 안의 빈 구역 셋(찾은 것이 없다, 끝을 넘은 페이지, 최근 본 충전소가 없다)에는 메인 색 알약이 그대로 있다 ("조건 지우기", "첫 페이지로", "충전소 찾기"). 12장에 있다
- **테스트**: 58개 파일 878개 (Vitest). 가운데 정렬, 간격, 색은 테스트가 보지 않는다: 모양을 보는 테스트가 없어서 고치기 전의 865개도 새 모양에서 모두 통과했다

**계정(2단계)은 소셜 로그인만 둔다.** 비밀번호를 저장하지 않는다 (FR-50). 첫 번째는 카카오다. 로그인은 Django가 맡고 Next에는 계정을 두지 않는다. 계정이 두 곳에 생기면 모바일 앱이 붙을 때 꼬인다. 각 서비스의 앱 등록에는 서비스 주소와 개인정보 처리방침이 필요하므로 1단계를 공개한 뒤에 한다.


웹을 운영에 띄운 것 (2026.12.29, #76. 위 "웹을 운영에 띄우기"의 결과):
- **첫 배포가 한 번에 끝났다** (2026.12.29 KST 21:00에 시작. 아래 값은 CI 실행의 잡 시각과 배포 로그에서 읽었다). `web-image`가 main에서 처음 돌았고 (74초, 스모크 포함), `publish`가 `eonje-web`을 처음 올렸다 (잡 전체 56초). 배포 워크플로의 이미지 확인은 `required images: eonje-collector eonje-airflow eonje-spark eonje-backend eonje-web`을 찍었다. 노드에서 웹 이미지를 받는 데 5.5초, 컨테이너는 만들어져 `Healthy`가 됐다. `deploy` 브랜치가 옮겨졌다
- **`eonje-web` 패키지는 public으로 생겼다**: 노드가 로그인 없이 받았다 (다른 이미지와 같다)
- **배포 시간은 거의 같았다**: 배포 잡 전체가 153초, 직전 배포(#74)는 149초였다 (잡의 시작·종료 시각에서 계산). 이미지와 컨테이너가 하나씩 늘어 더해진 몫은 몇 초다. backend를 더했을 때 본 것과 같다 (8.3)
- **노드 밖에서 열린다** (개발 PC에서 Tailscale 주소의 3000번으로 요청. 측정): `/healthz` 200, `/` 200 (0.09초), `/?q=강남` 200 (0.18초), `/my` 200, 상세 200 (이용 제한의 문장이 들어 있다), 없는 충전소 404, 없는 주소 404, CSS 파일 200. `WEB_BIND`는 배포 전에 노드의 env 파일에 사람이 넣었다. **응답 코드와 글자만 봤다**: 브라우저로 모양을 보지는 않았다
- **계획과 달라진 것 하나**: 개발 PC의 `make up`이 웹 컨테이너를 띄우지 않게 했다 (위). 프로필만 떼는 계획이었는데, 그러면 개발 서버와 3000번이 겹친다는 것을 compose를 고치다 알았다
- **기록을 이 PR(#76)에 넣지 않았다**: 결과는 머지 뒤 첫 배포에서만 나온다. 문서만 바꾸는 PR은 배포를 일으키지 않으므로 따로 올렸다
- **보지 않은 것**: 웹만 바뀐 머지가 배포를 일으키는지 (#76은 `infra/`도 바꿨다. 다음 화면 PR에서 본다), `web/tests/`만 바뀐 머지가 배포를 건너뛰는지, 되돌리기 (프로필이 있던 sha로 되돌리면 웹 컨테이너가 남는다는 것은 compose의 동작에서 읽은 것이다), 오래 켜 둔 뒤의 메모리 (12장)

찾기 목록의 머리로 만든 것 (2027.01.01, 브랜치 `fix/web-find-head`. [web-review.md](./web-review.md)의 묶음 A: 검토하면서 정한 둘을 고쳤다. 모양의 규칙은 web-design.md 7장 "하루 띠"와 "필터"에 있다):

- **디자인 시스템이 먼저였다.** 첫 커밋이 web-design.md(4장의 순서와 "조건 지우기", 6장의 토큰, 7장의 "필터"와 "하루 띠"와 히트맵의 범례), 견본(`design-system.html`), 토큰 하나(`size-control-sm` 36px)였고 부품은 그 뒤에 고쳤다. 고친 견본은 브라우저로 띄워 스크립트 오류가 없는 것과 높이를 봤다
- **범례**: 눈금("여유", 다섯 칸, "붐빔")이 부품 하나다 (`station/LevelScale`). 찾기의 범례 줄(`station/StripLegend`)과 상세의 범례(`HeatLegend`)가 함께 쓴다: 따로 적어서 두 화면의 낱말이 갈렸었다 (상세만 "한가함", "자료 부족"이었다). 찾기의 개수 줄은 개수만 말하고 그 아래가 범례 줄이다. 요일의 말("금요일은 보통 이래요")은 웹이 응답의 `now.dow`로 만든다: 시각의 말(`slotName`)이 쓰는 요일의 이름과 같다. 집계가 없으면 띠가 없으므로 범례 줄도 없다
- **필터 줄**: 알약의 클래스 묶음이 넷이 됐다 (`ui/button.ts`: 켜고 끄는 `PILL`, 목록을 펼치는 `PILL_PICKER`, 붙은 덩어리의 한 칸 `PILL_PAIR_ITEM`, 줄 끝의 글자 단추 `PILL_ROW_ACTION`). 필터를 지운 주소는 `find/conditions.ts`가 만든다 (`hasFilters`, `withoutFilters`: 검색어는 남기고 페이지는 뺀다)
- **보이는 높이는 36px이고 누르는 자리는 44px이다.** 알약의 `after`가 44px 높이의 보이지 않는 자리를 가운데에 놓는다 (`after:top-1/2 after:h-touch after:-translate-y-1/2`). 그래서 알약의 줄이 바뀌는 곳은 줄 사이가 16px이다 (누르는 자리끼리 8px). **처음에는 42px이었다** (리뷰가 쟀고 다시 재서 같았다): `after`를 위아래로 4px씩 뺐는데(inset) 그 기준이 테두리 안쪽(34px)이다. "칸마다 테두리를 두면 36px이라 44px이 된다"는 계산도 같은 까닭으로 틀렸다. 규칙: 누르는 자리는 계산하지 않고 브라우저에서 `::after`의 높이를 잰다. jsdom의 테스트는 크기를 재지 않는다
- **눌러서 사라지는 링크는 초점을 넘긴다.** "조건 지우기"와 "이용이 제한된 곳만"은 누르면 사라지는데 초점이 화면 맨 위로 떨어졌다. 만들면서 놓쳤고 테스트를 쓰다 나왔다 (CLAUDE.md에 이미 있던 규칙이다). 링크는 누른 자리에서 초점을 옮길 수 없다: 다음 화면이 온 뒤에야 사라진다. 그래서 누른 요소를 기억해 두고, 다시 그려져 그것이 문서에서 사라졌고 초점이 갈 곳을 잃었을 때만 바로 앞의 알약("누구나 쓸 수 있는 곳만")에 준다. 그 사이에 초점이 다른 곳으로 갔으면 빼앗지 않는다. 검색어가 없는 "조건 지우기"는 첫 화면으로 가서 필터 줄이 통째로 사라진다: 넘길 곳이 없어 그대로다. 같은 일이 남은 곳이 있다 (리뷰가 쟀다. 전부터 있던 것이다): 펼친 목록에서 지역이나 시설을 고르면 목록이 닫히며 초점이 화면 맨 위로 떨어진다. 묶음 F에 적었다
- **잰 값** (2027.01.01, 측정. 운영의 backend에 붙인 개발 서버, 화면 없는 Chrome):
  - 개수 줄 위 24px, 개수 줄과 범례 줄 사이 4px. 범례 줄은 1280, 390, 320px에서 모두 한 줄이다. 320px에서는 남는 자리가 없다 (내용 폭 288px에 요일의 말 100px, 사이 13px, 범례 175px): 글꼴이 조금만 넓게 그려져도 범례가 다음 줄로 넘어가고, 넘어간 줄은 왼쪽에서 시작한다
  - 알약과 급속·완속의 칸은 모두 36px이고 누르는 자리(`::after`의 높이)는 알약 다섯과 "조건 지우기" 모두 44px이다 (리뷰 뒤에 고치고 다시 쟀다). 좁은 화면의 필터는 두 줄에 88px이다 (전에는 96px. 그려 본 그림은 80px이었다: 줄 사이를 8px로 그렸다). 넓은 화면은 한 줄 36px이고 "조건 지우기"가 줄의 오른쪽 끝에 온다
  - 320px에서 "누구나 쓸 수 있는 곳만"이 켜지면 셋째 줄로 넘어간다 (덩어리 116px, 사이 8px, 체크가 붙은 알약 173px). 360px부터는 두 줄이다. 고치지 않았다
  - 손으로 적은 `restricted=true`에서 켜진 알약 "이용이 제한된 곳만"이 셋째 줄에 나온다
  - 키보드의 순서: 검색창, 찾기 단추, 지역, 시설, 급속, 완속, 누구나 쓸 수 있는 곳만, 조건 지우기, 목록
  - 기다리는 동안 (다음 화면의 요청을 2초 늦췄다): 누르고 120ms 뒤에 꺼진 알약의 테두리가 먹색이고 켜진 알약의 불투명도가 0.5다
  - 초점 (키보드로 눌렀다): 검색어가 남는 "조건 지우기"와 "이용이 제한된 곳만" 둘 다 누른 뒤 초점이 "누구나 쓸 수 있는 곳만"에 있다. 검색어가 없는 "조건 지우기"는 첫 화면의 `body`다
  - 가로로 넘치는 것이 없고 스크립트 오류가 없다 (밝게와 어둡게)
- **틀렸던 것 셋.** 첫째가 위의 누르는 자리 42px이다. 나머지 둘: ① "띠는 오늘 하루예요."가 코드에만 있다고 적었는데 견본에도 있었다 (견본을 고치다 찾았다). 화면의 글자를 찾을 때는 `web/`만이 아니라 `docs/web-design/`도 함께 찾는다 ② 범례의 "지금" 보기 칸이 띠의 지금 칸과 같은 테두리 클래스를 써서, 띠의 지금 칸을 클래스로 찾던 테스트가 함께 잡았다. 테스트를 띠의 칸(`i[data-hour]`)으로 좁혔다
- **리뷰에서 고친 것** (2027.01.01, Review 세션. 경고 넷과 제안 여섯): 누르는 자리 42px을 44px으로 (위). 급속에 초점이 가면 초점 테두리의 오른쪽 변이 완속의 바탕에 덮였다: 초점이 온 칸을 위로 올렸다 (`focus-visible:z-1`. 옆 칸이 켜져 있으면 그쪽 변은 같은 먹색이라 여전히 보이지 않는다). 켜진 알약이 누르자마자 흐려지는 것은 "300ms 전에는 흐려지지 않는다"와 어긋났다: 모양을 두고 규칙에 예외로 적었다 (사용자의 결정. CLAUDE.md, web-design.md 7장 "상태 넷", `ui/pending.ts`). 견본의 알약을 부품의 구조와 여백에 맞췄다 (감싼 쪽의 테두리를 칸으로, 10px·14px·2px을 간격 토큰으로). 찾기의 범례에서 눈금과 "지금"을 읽어 주는 프로그램에 감췄다 (가리키는 띠가 감춰져 있다). `FindResults`가 따로 계산하던 "필터가 걸렸는가"를 `hasFilters`로 바꿨다. "조건 지우기"는 누르면 글자가 바로 짙어진다
- **새 클래스는 빌드된 CSS에서 찾았다.** 스물다섯 개가 모두 있다 (`h-control-sm`, `order-1`, `basis-full`, `first:rounded-l-pill`, `after:h-touch`, `group-aria-expanded:rotate-180` 등. 리뷰 뒤에 바꾼 다섯은 다시 빌드해 찾았고, 쓰지 않게 된 `after:-inset-y-1`은 빌드된 CSS에 없다. `make web-build` 뒤 `.next/static`의 CSS에서). 개발 서버가 떠 있는 채로 빌드했다: Next 16의 개발 출력은 `.next/dev`라 겹치지 않는다 (설치된 문서 `cli/next.md`에서 읽었고, 빌드 뒤 개발 서버가 200으로 답하는 것을 봤다)
- **테스트**: 61개 파일 960개 (Vitest. 앞은 58개 파일 878개. 리뷰를 반영하기 전에는 949개였다). `LevelScale` 3개, `StripLegend` 13개, `FilterBar` 36개에서 68개, `conditions` 56개에서 68개, `FindResults` 34개에서 46개, `HeatLegend` 3개에서 5개, 알약의 클래스를 보는 지킴이 8개 (`tests/components/ui/button.test.ts`: 44px 높이의 자리가 있고 위아래로 빼는 방식이 없다, 붙은 덩어리의 칸이 초점일 때 위로 올라온다. 클래스의 이름만 본다: 실제 크기는 브라우저에서 잰다). 초점의 테스트 넷은 소스의 복사본을 세 가지로 망가뜨려 각각 해당하는 테스트만 실패하는 것을 봤다 (Test 세션이 확인)
- **보지 못한 것**: 실제 휴대폰에서 36px 알약을 누르는 것, 읽어 주는 프로그램이 "충전 속도" 묶음과 범례를 읽는 것, 집계가 없을 때 범례 줄이 빠진 모양 (운영에는 늘 집계가 있다. 테스트가 본다), 올려놓았을 때의 색
- **남긴 것** (web-review.md 4장 "고친 묶음"): 한마디가 지금 시간대의 말이라는 것을 줄에서 보이는 일 (묶음 C), 필터가 걸린 채 0곳일 때 "조건 지우기"가 둘인 것 (묶음 D), 펼친 목록의 "전체"와 모양 (묶음 E), Esc로 닫기 (묶음 F), 어두운 화면의 고른 알약 (묶음 G)
- **머지하면 배포된다.** `web/src/`만 바뀌는 첫 PR이다 (#76은 `infra/`도 바꿨다). 웹만 바뀐 머지가 스택 전체를 다시 띄우는 것을 이때 본다 (위 "웹을 운영에 띄운 것"의 "보지 않은 것")

## 10. 예측 (ML)

데이터가 쌓인 뒤(9단계) 시작한다. 1차는 같은 요일·시간대의 최근 N주 평균(베이스라인, FR-40)이고, 모델은 베이스라인보다 정확도가 나을 때만 교체한다(FR-41).

- 대상: 남은 충전 시간(최우선, `nowTsdt`로 진행 중 세션의 경과 시간을 안다), 도착 시점 빈자리 확률, 출발 시점 추천, 혼잡 예보 등 (요구사항 FR-40~49)
- 모델: 표 데이터 모델 — LightGBM, 생존분석(세션 종료 시점). 피처는 요일·시간대·충전기 타입·출력·시설 유형·최근 점유·진행 중 세션 경과 시간 등
- 학습: 주 1회. 피처는 Spark(SeaweedFS·Postgres)로 만들고, 학습은 `eonje-ml` 이미지로 B에서 (`docker_url`). 모델 파일은 SeaweedFS에 버전을 붙여 저장하고, 운영 버전은 Postgres에 기록
- 추론: 매시 배치 추론 → 예측 테이블. API는 테이블만 읽는다 (요청 시점 추론 없음)
- 정확도: 주 단위로 실측과 비교해 기록·공개
- 자연어 요약: 외부 LLM API로 문장만 생성해 저장. 자체 호스팅 안 함
- **시작할 때 다시 정할 것 (2026.12.20)**: "남은 충전 시간"(FR-42)은 `nowTsdt`로 경과 시간을 안다는 가정 위에 있다. 그 뒤 세션의 규칙을 정하면서 `last_ts`·`last_te`·`now_ts`는 운영기관마다 뜻이 달라 쓰지 않기로 했고, 재는 것도 충전이 아니라 자리를 차지한 시간이다 (7장 "세션"). 그래서 대상은 "이 자리가 언제 비는가"로 다시 정의될 가능성이 높다 (12장). 예측의 결과를 어떤 그림으로 보여 줄지의 후보는 web-design.md 4장 "그림의 형식"에 있다

## 11. 구현 순서 (우선순위)

| 단계 | 내용 | 엔진 | 노드 |
|---|---|---|---|
| 1 | 레포 골격 (패키지, cli, config, Makefile, pre-commit) → 이미지·CI (`docker/tasks/collector`, ci.yml, `.env.example`) | — | 개발 PC |
| 2 | 수집기 배포: API 클라이언트, 원본 저장(SeaweedFS), `api_call_log` + 첫 Alembic 마이그레이션 + 예산 관리자(첫 버전), `fetch_delta`, CD(GHCR, Tailscale 배포, GitDagBundle). **A에서 돌리기 시작** (수집은 멈추면 복구 불가라 가장 먼저) | Python | A |
| 3 | ~~첫 작업: 호환성 확인~~ **완료(2026.11.03, 11/11, 8.2)**. ~~Spark 도입(A에 master·worker, `storage/lake/spark.py`, `iceberg` 스키마, `spark-check`)~~ **완료(2026.11.05, 8.2)**. ~~`storage/lake/iceberg.py` + `ensure-iceberg-tables`(`core.dim_station`·`dim_charger`·`dim_date` 생성, 배포 단계)~~ **완료(2026.11.09)**. ~~`fetch-master` + `ev_master_daily`(수집), 수집 잡 직렬화(pool `evcharger_api`)~~ **완료(2026.11.09)**. ~~`load_dims`(`core.dim_station`·`dim_charger` SCD2, `transform_watermark`, `ev_master_daily`의 두 번째 태스크, pool `spark`)~~ **완료(2026.11.15)**. ~~`dim_date`(공휴일은 특일 정보 API, 잡 `load-dim-date`, `ev_master_daily`의 독립 태스크)~~ **완료(2026.11.15)** | fetch Python, load Spark | A |
| 4 | ~~관측 (`stg.obs_status`, 잡 `dedupe-load-obs`, DAG `ev_transform_10min`)~~ **완료(2026.11.23)**. ~~전이 (`core.evt_transition`, `charger_state`, 잡 `derive-transitions`, 같은 DAG의 두 번째 태스크)~~ **완료(2026.12.01)**. ~~세션 (`core.fact_session`, 잡 `upsert-sessions`, 같은 DAG의 세 번째 태스크)~~ **완료(2026.12.06)**. 이어서 `lake_maintenance_daily`, 품질 지표. 며칠치 데이터로 검증 (전이 누락률, 세션의 손실 크기) | Spark | A |
| 5 | 예산 관리자 고도화, 스냅샷 보정, 백필 | Spark | A → 신호가 보이면 B 추가 |
| 6 | 집계 + API (`eonje-backend`) | Spark / Django | A (+B worker) |
| 7 | 프론트 (`eonje-web`. 개발 PC와 Tailscale 안에서 API에 붙여 확인) | Next | A |
| 8 | 서비스 공개: FE 배포 방식 결정(12장), 도메인, Cloudflare Tunnel, 출처 표기, 운영자 알림 | — | A |
| 9 | 예측 (베이스라인 → 모델) | Spark 피처 + LightGBM | 피처 A+B, 학습 B |

**6~8단계의 PR 순서 (2026.12.08).** 위에서부터 하나씩 한다. 끝난 것은 줄을 긋는다.

1. ~~Django 골격: `backend/`에 프로젝트, 이미지, compose 서비스, CI 검사. 기능은 없다~~ **완료(2026.12.09, 9장)**
2. ~~마트 테이블: Django 모델과 마이그레이션. Postgres 스키마를 나눌지 여기서 정한다~~ **완료(2026.12.09, 6장 "마트 테이블의 모양", 9장)**
3. 집계 잡. 둘로 나눈다 (2026.12.09): 마트에 쓰는 경로와 "볼 수 있었던 시간"의 판정이 서로 다른 문제다
   1. ~~마트 쓰기 경로 + `copy-dims`: 충전소·충전기 정보를 마트로 복사한다 (6장 "마트에 쓰는 방법")~~ **완료(2026.12.10, #40)**
   2. `agg_occupancy`: 점유 패턴을 계산해 마트에 쓴다 (6장 "집계 규칙"). 둘로 나눈다 (2026.12.14)
      1. ~~계산: `agg_period` 모델, 설정, 본 구간 고르기, 계산 함수와 테스트. 데이터 없이 된다~~ **완료(2026.12.14, 6장 "집계 계산으로 만든 것")**
      2. ~~잡과 교체: 세션·차원 읽기, 흐름, 잡. 큰 테이블의 교체 방식을 여기서 정한다~~ **완료(2026.12.14, 6장 "큰 테이블의 교체", "집계 잡으로 만든 것"). 운영에서는 아직 돌리지 않았다**
4. ~~운영에 마트 마이그레이션 적용: `eonje-backend` 이미지를 GHCR에 올리고, 배포 스크립트에 `ensure_schema`·`migrate`를 넣는다. 머지 전에 운영 `.env`에 `DJANGO_SECRET_KEY`를 넣는다. 서비스는 아직 띄우지 않는다 (9장. 2026.12.09에 추가)~~ **완료(2026.12.14, #44)**. 설정 오류가 DB 주소 일부를 로그에 찍던 것도 여기서 고쳤다 (9장)
5. ~~집계 DAG: `ev_aggregate_daily`~~ **완료 (DAG는 2026.12.15에 만들고 같은 날 운영에서 켰다. 7장).** 켜기 전에 운영에서 `agg-occupancy`를 손으로 돌려 결과를 봤다 (6장). 태스크는 `agg_occupancy`와 `copy_dims` 둘이다. `agg_abnormal`과 `quality_metrics`는 잡이 없어 넣지 않았다. 첫 자동 실행(2026.12.16 04:00)은 둘 다 성공했다 (7장 "첫 자동 실행")
6. API. 둘로 나눈다 (2026.12.15): 로그와 오류 응답은 조회와 다른 문제이고 데이터 없이 만들 수 있다
   1. ~~기반: 로그 설정, DRF 설정, 오류 응답의 모양 (9장 "API의 기반")~~ **완료(2026.12.15, 9장 "API의 기반으로 만든 것")**
   2. 조회. 둘로 나눈다 (2026.12.15): 상세는 키 하나로 읽고, 목록은 필터와 페이지가 따로 큰 문제다 (9장 "조회 API의 규칙")
      1. ~~충전소 상세 (`GET /v1/stations/{stat_id}`). `eonje-backend`를 운영에 처음 띄운다~~ **완료(2026.12.16, #53. 9장 "상세 조회로 만든 것", "운영 첫 기동")**. 운영에서 실제 충전소의 응답과 시간을 봤다
         - 앞의 커밋 (2026.12.15): ① 규칙 문서 (9장 "조회 API의 규칙", "backend의 층") ② `pipeline` 앱과 `charger_state` 읽기 전용 모델 ③ `stations` 앱의 규칙 모듈 (`codes.py`, `occupancy.py`)과 테스트
         - 뒤의 커밋 (2026.12.16): ④ 조회와 응답 (`selectors.py`, `serializers.py`, `views.py`, `urls.py`, `config/urls.py`의 `/v1/`, `DATETIME_FORMAT`, `codes.connector_label`) ⑤ 운영에 띄우기 (compose의 프로필 `backend` 빼기, 배포의 설정 확인) ⑥ 문서
         - 운영 노드의 설정 파일에는 `BACKEND_BIND`와 `DJANGO_ALLOWED_HOSTS`를 이미 넣었다 (2026.12.15. `AIRFLOW_BIND`와 같은 Tailscale 주소). 머지할 때 노드에서 손댄 것이 없다. 값은 맞았다: 배포의 설정 확인을 통과했고 띄운 뒤 Tailscale 주소로 부른 요청이 200이었다
      2. ~~충전소 목록 (`GET /v1/stations`)~~ **완료(2026.12.17, #56과 #57. 9장 "목록 조회로 만든 것", "목록 조회의 운영 측정")**. 운영에서 재고 정렬을 고친 뒤 다시 쟀다. 6번(API)은 여기까지다. 다음은 7-2 디자인 검토다
         - ① 규칙 문서 (9장, 이 항목)
         - ② 규칙 모듈: `stations/occupancy.py`에 하루 띠(한 요일의 집계 행 → 24개의 값, 부족과 빠진 시간은 `null`). DB를 쓰지 않는다. 테스트는 `tests/test_station_occupancy.py`에 더한다
         - ③ 조회와 응답: 입력을 읽는 serializer(이름 옮기기, `400`), `selectors.station_list`(다섯 쿼리, 조립), 응답 serializer, `views.py`, `urls.py`. 커밋은 셋으로 나눴다 (selector, 입력 serializer, 응답과 주소). 테스트는 `tests/test_station_selectors.py`(DB: 거르기, 순서, 페이지, 쿼리 수), `tests/test_station_list_query.py`(입력: 기본값, 이름 옮기기, 틀린 값), `tests/test_station_list_api.py`(HTTP: 모양, 이름, `400`, `405`)
         - ④ 문서: 만든 것과 개발 PC에서 본 것, `CLAUDE.md`, `README.md`
         - 모델과 마이그레이션, Dockerfile, CI는 바뀌지 않는다 (새 앱과 새 인덱스가 없다). 머지하면 backend 이미지가 다시 배포된다
         - 머지 뒤 운영에서 조회 시간을 재고 (9장 "조회"의 마지막 줄) 5초 제한을 정한다. 그 다음이 디자인 검토다 (7-2)
         - **머지했고 (#56) 운영에서 쟀다 (2026.12.17, 9장 "목록 조회의 운영 측정").** 마지막 페이지가 1.8초였고 이름이 가나다순이 아니었다. 둘 다 DB의 기본 정렬 규칙 탓이다. 고치는 PR (브랜치 `fix/station-list-order`): ① 문서 (잰 값, 틀린 예상, 새 규칙) ② `selectors.station_list`의 정렬에 `ko-x-icu`를 걸고 `tests/test_station_selectors.py`에 섞인 이름의 순서를 더한다. 모델과 마이그레이션은 바뀌지 않는다. **코드는 끝났다 (2026.12.17)**
         - 그 PR(#57)의 머지 뒤 다시 쟀다: 마지막 페이지가 61~105ms다. 5초 제한은 그대로 두기로 했다 (2026.12.17, 9장)
7. 화면: Next. 둘로 나눈다 (2026.12.11)
   1. ~~웹 골격: `web/`에 프로젝트, 이미지, compose 서비스, CI 검사. 화면은 없다. API나 데이터에 기대지 않아 순서와 상관없이 먼저 한다 (9장 "웹 골격")~~ **완료(2026.12.11, #41)**. 화면의 구조와 모양도 정했다 ([web-design.md](./web-design.md), #42)
   2. 디자인 검토 (2026.12.16에 넣었다). 목록 API(6-2-2)가 끝난 뒤, 화면을 만들기 전에 한다. 지금의 그림([web-design.md](./web-design.md))은 지어낸 값으로 그렸고 실제 데이터를 넣어 본 적이 없다. 코드가 아니라 문서와 그림이 나온다
      - 재료: 운영의 상세·목록 API로 받은 실제 충전소 10곳쯤의 응답 (완속 위주, 급속 위주, 충전기가 많은 곳, 자료가 모자란 곳)
      - 흐름: 들어오는 길(검색, 공유 링크, 첫 화면)마다 어디로 가고 어디서 막히는지. 화면 사이의 이동, 뒤로 가기, 빈 화면과 오류에서 나가는 길
      - 와이어프레임: 1단계 화면 둘(찾기, 상세)을 PC와 휴대폰으로. 색과 글자 없이 무엇이 어디에 얼마나 크게 놓이는지를 먼저 정한다. 긴 이름, 충전기 100대, 좁은 화면을 넣어 본다
      - 단계의 기준값과 문장 규칙: 실제 히트맵과 하루 띠를 그려 보고 정한다 (12장, web-design.md 9장)
      - 디자인 시스템: 1단계 화면에 쓰이는 것만 정한다. 색과 명암 대비, 글자 단계, 간격 단위, 부품과 그 상태, 이름(토큰), 스타일 도구. 어두운 화면과 로그인·알림·비교·예보의 부품은 그 기능을 만들 때 더한다
      - 검토에서 API에 더할 값이 나오면(단계 등) 화면 전에 작은 PR로 넣는다. 필드를 더하는 것이라 버전은 그대로다 (9장)
      - **범위와 깊이를 다시 정했다 (2026.12.17).** 위 다섯 줄은 1단계 화면만 보고 적은 것이다. 아래 셋으로 고친다
        - **v1에는 데이터가 있는 기능만 넣는다.** 데이터나 집계가 없어 안 되는 기능(비정상 충전기 FR-20, 지도 범위 조회, 예측)은 나중에 더한다. 화면에 "준비 중"이나 죽은 단추를 두지 않는다. v1 화면은 그것만으로 완성된 모양이어야 한다
        - **기획은 나중 기능까지 전체를 한다. 깊이는 층마다 다르다.** 메뉴, 주소, 이름은 한번 나가면 바꾸기 어렵고 전체를 봐도 비용이 작다. 화면의 세부는 데이터가 없으면 틀린다 (지어낸 값으로 그린 그림에는 `_94빌딩` 같은 이름도, 충전기 100대인 충전소도 없었다)

          | 층 | 범위 | 깊이 |
          |---|---|---|
          | 기능 지도 | FR 전부 | 기능마다 어느 화면, v1·자리만·나중, 기대는 데이터와 API, 지금 있는가 |
          | 메뉴와 주소 | 전체 | 확정한다 |
          | 흐름 | 전체 | 화면 사이의 길까지. 화면 안의 세부는 v1만 |
          | 와이어프레임 | v1 화면과 그 화면에 들어올 나중 기능의 자리 | v1은 자세히. 나중 기능은 점선 상자와 한 줄 설명 |
          | 나중 화면 (둘러보기, 내 충전소, 알림, 예보) | 화면마다 한 장 | 무엇을 보여 주는지와 핵심 항목만. 배치는 정하지 않는다 |
          | 디자인 시스템 | 이름과 구조는 전체, 값과 부품은 v1 | 토큰의 이름은 나중 기능(확률, 신뢰도, 경고)을 보고 짓는다. 만드는 부품은 v1 화면의 것 |
          | 시안 (색을 입힌 그림) | v1 | 자세히 |

        - **표시는 셋이다.** v1(데이터가 있고 지금 그린다), 자리만(같은 화면 안에 들어올 것. 구역만 정하고 그리지 않는다), 나중(화면이 따로 생긴다). [web-design.md](./web-design.md) 4장의 "지금, 이어서, 나중"은 만들 수 있는 때로 나눈 것이라 이것과 다르다. 그 표에서 "지금"인 것 가운데 데이터가 없는 것이 있다 (지도로 보기, 상세의 고장 표시 FR-20, 급속/완속 전환 FR-13). 기능 지도에서 맞춘다
      - **순서**: 재료 → 요구사항 대조(기능 지도) → 메뉴와 주소 → 흐름 → 정보 구조 → 와이어프레임 → 데이터 그림의 규칙 → 디자인 시스템 → 시안. 와이어프레임이 디자인 시스템보다 먼저다 (필요한 부품은 화면을 그려 봐야 나온다). 색은 가장 늦다. 와이어프레임에서 다 놓이지 않으면 정보 구조로 돌아간다
      - **PR은 둘이다.** 문서와 그림만 나온다
        - A 기획 (브랜치 `docs/ui-planning`): ① 이 결정과 계획 ② 기능 지도: FR 전부를 한 표로. [requirements.md](./requirements.md)와 web-design.md 4장을 API가 지금 주는 것과 대조한다 ③ 메뉴와 주소: 화면 목록, 탭 셋이 맞는지, 주소 체계, 로그인 전후로 달라지는 것 ④ 흐름: 들어오는 길마다의 이동, 빈 화면과 오류에서 나가는 길 ⑤ 나중 화면: 화면마다 한 장. ②~⑤는 web-design.md를 고친다 (새로 쓰는 것이 아니다. 화면 지도와 상세의 순서는 이미 있다)
        - A ②를 했다 (2026.12.18, web-design.md 4장 "기능 지도"). FR-20은 둘로 나눴다: 지금 고장인 충전기의 표시는 v1(API가 이미 준다), 지속 일수와 시작 시각은 "자리만"이고 requirements.md에서 FR-22와 함께 P2로 내렸다. v1에 그리는데 API가 주지 않는 것이 셋 나왔다 (결론 문장과 단계, 필터의 선택지, 고장난 충전기의 수). A ③에서 검색이 더해져 넷이 됐다. 검색(FR-02)을 v1에 넣을지가 A ③에서 정할 것에 더해졌다
        - A ③을 했다 (2026.12.18, web-design.md 4장). 정한 것: 검색(FR-02)을 v1에 넣고 P1로 올린다. 찾기의 바탕은 목록이고 지도는 붙는 자리다. v1의 메뉴는 찾기와 내 충전소 둘이고 "둘러보기"는 화면이 생길 때 들어온다. 첫 주소 `/`는 늘 찾기다. 주소는 나중 화면까지 정했다. 필터의 선택지(시군구와 시설의 이름)는 API가 준다
        - **화면 PR(7-3) 전에 API PR이 생겼다**: 검색(`q`)과 필터의 선택지. B ③에서 정하는 결론 문장과 단계, 고장난 충전기의 수와 한 PR로 묶을지는 B가 끝날 때 정한다. 시군구의 이름을 어디서 가져올지는 그 PR에서 정한다 (저장소에 코드만 있다). 정했다: backend의 코드표이고, 주소는 `/v1/districts`와 `/v1/facilities` 둘이다 (2026.12.21, 9장 "찾기에 더한 것"). **첫 묶음의 코드는 끝났다 (2026.12.21, 브랜치 `feat/station-search`. 9장 "찾기에 더한 것으로 만든 것")**: 검색, `restricted`, 충전기가 없는 충전소 빼기, 선택지의 두 주소. 머지했고 (#62) 운영에서 시간과 코드표를 봤다 (2026.12.21, 9장 "찾기에 더한 것의 운영 측정"). 다음 묶음은 속도별 하루 띠, 결론 문장과 빈 자리 문장, 고장 표시다. **응답의 모양과 만드는 순서를 정했다 (2026.12.21, 브랜치 `feat/station-sentences`. 9장 "패턴에 더한 것")**. **둘째 묶음의 코드도 끝났다 (2026.12.22, 9장 "패턴에 더한 것으로 만든 것")**: 단계, 고장의 수와 죽은 충전소, 속도별 패턴, 빈 자리 문장, 결론 문장과 요일별 글, 잠그는 순서. 머지 뒤 운영에서 문장의 종류를 세고 기준값을 정하는 PR이 남았다 (12장). **셌고 정했다 (2026.12.22, 브랜치 `docs/station-sentences-measured`. 9장 "패턴에 더한 것의 운영 측정")**: 30%는 그대로 두고 붐비는 때의 평균이 60% 미만이면 "이용이 많아요"라고 한다. 화면 전에 backend PR 둘을 더 둔다 (2026.12.22): 응답의 틀(9장 "응답의 틀", 브랜치 `feat/api-envelope`)과 API 스펙(OpenAPI, 12장). 그 뒤가 화면이다 (7-3). **응답의 틀은 만들었다 (2026.12.23, 9장 "응답의 틀로 만든 것")**. 다음은 API 스펙이다 (규칙을 정했다: 9장 "API 스펙", 브랜치 `feat/api-schema`). **API 스펙도 만들었다 (2026.12.26, 9장 "API 스펙으로 만든 것")**: `/schema`, 스펙 파일과 어긋남 검사, 개발 PC의 Swagger 화면(`/docs`). 다음은 화면이다 (7-3). 첫 커밋이 스펙에서 웹의 타입을 만드는 것이다. **화면 PR을 셋으로 나눴고 첫째의 규칙을 정했다 (2026.12.26, 9장 "화면의 기초", 브랜치 `feat/web-foundation`)**: 기초(타입, Tailwind와 토큰, 밝게·어둡게, 화면의 틀), 찾기, 상세. **기초를 만들었다 (2026.12.26, 9장 "화면의 기초로 만든 것")**: 화면은 아직 없다 (`/`와 `/my`는 한 줄이다). 다음은 찾기 PR이다: 검색, 필터, 목록, 헤더의 검색창, 웹을 운영에 처음 띄우는 것
        - A ④를 했다 (2026.12.18, web-design.md 4장 "흐름"). 들어오는 길 넷, 화면 사이의 이동, 막힌 곳 아홉과 나가는 길. 틀린 쿼리 값은 오류 화면이 아니라 그 값을 뺀 목록이다 (API의 `fields`가 알려 준다). 와이어프레임(B ②)으로 넘긴 것이 둘이다: 조건 없는 `/`에 무엇을 보여 주는가, 상세에 "이 동네의 다른 충전소"를 둘 것인가
        - A ⑤를 했다 (2026.12.18, web-design.md 4장 "나중 화면"). 화면 아홉을 한 장씩 적었고 배치는 정하지 않았다. 거기서 v1의 설계(B)에 거는 조건 일곱이 나왔다 (충전소 한 줄과 하루 띠를 어느 화면에서나 쓰게 짓는다, 색의 이름은 뜻으로 짓는다 등). **A의 문서는 끝났다.** 다음은 B다
        - 리뷰에서 requirements.md의 우선순위가 v1의 범위와 어긋난다는 지적을 받아 맞췄다 (2026.12.18): FR-07(결론 문장)을 P1로 올렸고, FR-01의 출력 필터와 지도 범위를 P2로 내렸고, FR-08의 지속 일수는 FR-20을 따르게 했다. 이제 P1이 첫 공개에 그리는 것과 같다
        - B v1 설계 (A의 머지 뒤. 브랜치는 그때 만든다): ① 재료 (노드에서 읽기 전용 스크립트로 받는다. 저장소에 넣지 않는다) ② 와이어프레임: 찾기와 상세, PC와 휴대폰 ③ 데이터 그림의 규칙: 히트맵과 하루 띠의 단계, 기준값, 문장 ④ 디자인 시스템과 스타일 도구 ⑤ 시안
        - B ①을 했다 (2026.12.20, 브랜치 `docs/ui-v1-design`, web-design.md 4장 "실제 데이터에서 본 것"). 충전소 17곳의 상세와 목록 아홉 가지, 전체의 분포를 받았다. 그림의 가정 가운데 틀린 것이 셋 나왔다: 붐비는 때는 저녁이 아니라 밤이다 (밤의 한가한 칸을 회색으로 칠하는 규칙이 맞지 않는다), 충전소의 절반은 평균 점유율이 16% 아래라 고정된 기준값으로는 온종일 한 단계다, 충전기의 기준 시각은 "12분 전"이 아니라 대부분 전체를 받은 새벽 3시다. 점유율 0%인 충전소가 전부 고장인 곳일 수 있다는 것도 봤다. API에 더할 후보가 넷 늘었다 (목록의 `restricted`와 고장 여부, 마지막으로 확인한 시각, 커넥터의 이름)
        - B ②를 했다 (2026.12.20, [web-design/wireframes.html](./web-design/wireframes.html), web-design.md 4장 "와이어프레임"). 찾기와 상세를 PC와 휴대폰으로 그렸다. 요구사항과 데이터의 모양대로 그린 첫 그림을 사용자가 무엇을 묻는지로 다시 보고 고쳤다. 정한 것: 결론은 예외인 쪽을 말한다 (대체로 빈 곳은 붐비는 때를), 빈 자리로 말한다, 해명하는 문장을 두지 않는다, 충전기의 지금 상태를 보여 주지 않는다, 소개 화면(`/about`)과 푸터를 없앤다, 출처는 상세의 ⓘ와 내 충전소 맨 아래에만 둔다 (공공누리 제1유형), 급속/완속 전환(FR-13)을 v1로 올린다. requirements.md의 FR-08·09·10·13·14와 NFR-30을 그에 맞게 고쳤다. `ui-ux-pro-max`의 지침에 대조해 다섯 가지를 고쳤다. **API에 더할 것이 다섯 늘었다**: 목록의 `restricted`와 그 필터, 0대인 충전소 빼기, 속도별 패턴, 요일별 글, 전부 고장인 충전소의 표시. 9장의 상세 응답에서 충전기마다의 `status` 가운데 `code`, `label`, `observed_at`은 화면이 쓰지 않게 됐다 (`group`은 고장 표시에 쓴다. 지우지는 않는다: 필드를 지우는 것은 새 버전이다)
        - B ③을 했다 (2026.12.20, [web-design/data-rules.html](./web-design/data-rules.html), web-design.md 7장 "데이터 그림의 규칙"). 짙기는 다섯 단계이고 기준(10·30·60·80%)은 어느 충전소에서나 같다: 칸 수가 같아지게 가르는 기준은 그려 보니 100대 중 88대가 빈 시간을 짙게 칠했다. 결론 문장은 평일과 주말을 따로 보고, 가장 높은 두 시간과 낮은 두 시간을 버린 뒤, 붐비는 때나 한가한 때를 말한다. 가장 붐비는 때도 30% 미만이면 "거의 늘 여유 있어요"다. 두세 대인 곳과 한 대뿐인 곳은 빈 자리를 다르게 말한다. **열한 곳에서만 봤다**: 문장의 종류마다 충전소가 몇 곳인지는 API를 만들 때 센다. "한가한 칸은 연두"라는 처음 규칙은 쓸 수 없게 됐다 (칸의 74%가 한가하다). 연두의 쓰임은 B ④에서 다시 정한다
        - B ④를 했다 (2026.12.20, [web-design/design-system.html](./web-design/design-system.html), web-design.md 2장과 5~7장). 디자인 시스템을 보통의 구성으로 짰다: 기초(색, 글자, 간격, 둥글기, 선, 초점, 움직임, 화면 너비, 겹침 순서, 아이콘), 부품과 그 상태, 화면의 틀, 접근성. 이름은 세 층(원시 값, 뜻, 부품)이고 화면의 코드는 뜻과 부품의 이름만 쓴다. **연두의 뜻을 "가기 좋은 때"에서 "문장이 말한 때"로 바꿨다**: 결론 문장의 밑줄과 히트맵에서 그 시간의 테두리다 (히트맵의 테두리는 시안에서 뺐다: 무엇인지 알 수 없었고 범례가 늘었다. 히트맵은 회색 한 가지로만 그린다. 연두는 결론 문장의 밑줄과 으뜸 단추에만 남는다). 으뜸색은 먹이고 연두는 강조색이다. 명암을 쟀다: 흐린 글자가 3.2:1이라 짙게 했고, 회색 단계의 간격을 고르게 했다. 본문을 16px로 올렸다. **스타일 도구는 Tailwind로 정했다** (설치는 화면 PR). 도는 표시는 쓰지 않는다: 자리를 잡아 두고, 단추는 글자를 바꾼다. 어두운 화면은 v1에 두지 않았다. 색, 어두운 화면, 결론 문장의 수는 ⑤에서 바뀌었다 (아래)
        - B ⑤를 했다 (2026.12.20, [web-design/mockup.html](./web-design/mockup.html), web-design.md 4장 "시안"). 눌러 볼 수 있는 시안을 만들어 무엇을 누르면 무슨 일이 일어나는지를 정했다. 만들면서 바뀐 것이 많다. 메인 색이 연두에서 코발트로 (연두는 켜진 것과 누르는 것의 색이 될 수 없었고 시안이 밋밋했다), 히트맵이 회색에서 코발트 한 가지로 (빈 자리는 회색), 어두운 화면이 v1 안으로 (쓰는 사람이 기기 설정, 밝게, 어둡게 가운데 고른다), 결론이 네 줄에서 한 문장으로, "이 시간대" 상자와 고른 칸의 줄이 하나로. 아이콘은 Lucide, 로고는 자명종 안의 번개로 정했다. 시안에만 있던 부품 일곱을 디자인 시스템에 올렸다. 히트맵의 색은 검증기로 돌려 옅은 두 단계를 벌렸다. **확인한 방법과 한계**: 화면은 브라우저를 화면 없이 띄워 찍어서 봤고, 누르는 동작은 스크립트로 돌렸다. 실제 휴대폰과 사람 손으로는 보지 않았다. 급속과 완속의 그림은 전체와 같다 (속도별 집계가 없다). 화면 전에 API에 더할 것은 열이다 (web-design.md 4장). **리뷰에서 고친 것**: 한 대인 곳은 주 수가 아니라 비율의 말로 말한다, 패턴을 감추는 것은 모두 비정상이면서 기간 안에 찬 적이 없는 곳뿐이다, 속도별 집계는 API가 합치지 않고 파이프라인이 만든다, 칸마다의 빈 자리 문장을 API가 준다
      - **진행하면서 정할 것**: 넷 모두 정했다. 스타일 도구는 Tailwind다 (B ④). FR-20은 둘로 나눠 지속 일수를 P2로 내렸다 (A ②). 찾기의 바탕은 목록이고 지도는 붙는 자리다 (A ③). v1에서 "둘러보기" 탭은 보여 주지 않는다 (A ③)
      - **쓰는 스킬**: 단계의 색은 `dataviz`, 토큰의 구조는 `ui-ux-pro-max:design-system`, 후보를 넓게 뽑을 때 `ui-ux-pro-max:ui-ux-pro-max`, 방향은 `frontend-design`. `ui-ux-pro-max`는 외부 플러그인이다 (PC마다 `/plugin marketplace add nextlevelbuilder/ui-ux-pro-max-skill`, `/plugin install ui-ux-pro-max@ui-ux-pro-max-skill`). 그 추천이 web-design.md의 결정과 다르면 따르지 않고 차이를 보여 준 뒤 고른다. 그 플러그인의 스크립트 가운데 밖으로 나가는 것(로고와 아이콘 생성, 배경 이미지 받기, `npx shadcn`)은 말없이 돌리지 않는다. 그림은 아티팩트로 올려 브라우저에서 본다
   3. 화면: 충전소 목록과 상세. API(6번)와 디자인 검토 뒤에 한다. `eonje-web`을 운영에 처음 띄운다. 넷으로 나눈다 (2026.12.26. 처음에는 셋이었고 띄우는 것을 찾기에 넣었다)
      1. ~~기초: 타입과 API를 부르는 자리, 토큰, 밝게·어둡게, 화면의 틀, 상태의 화면~~ **완료(2026.12.26, #69. 9장 "화면의 기초로 만든 것")**
      2. 찾기 (`/`. 브랜치 `feat/web-find`, 9장 "찾기 화면"): ~~검색, 필터, 목록, PC 헤더의 검색창, API 호출의 시간 제한~~ **완료(2026.12.26, #70. 9장 "찾기 화면으로 만든 것")**
      3. 상세 (`/stations/{id}`): 결론, 히트맵, 충전기, 기본 정보. 최근 본 충전소와 `/my`도 여기다. 브랜치 `feat/web-detail`. 시작하기 전에 정할 것은 정했다 (2026.12.27, 9장 "상세 화면"): 감싸는 `loading.tsx`를 없애고 누른 것을 흐리게 한다, 히트맵은 직접 그린다. **만들었다 (2026.12.27, 9장 "상세 화면으로 만든 것")**. 띄우기 전에 UI 점검을 한다 (12장)
      4. ~~운영에 띄우기: 이미지를 GHCR에 올리고 compose의 프로필 `web`을 뗀다. 화면이 아니라 배포의 PR이다~~ **완료(2026.12.29, #76. 9장 "웹을 운영에 띄운 것")**. Tailscale 안에서만 열린다. 밖에 여는 것은 8번이다
   4. 공개 전 UI/UX 검토 (2027.01.01에 넣었다). 공개(8번)보다 먼저 한다. 디자인 검토(7-2)는 화면을 만들기 전에 그림을 본 것이고, 이것은 만든 화면을 본다. 운영에 띄우기 전의 UI 점검(2026.12.28, 9장 "UI 점검으로 고친 것")은 찍은 화면 서른 장쯤을 훑은 것이었고, 띄운 뒤에는 응답 코드와 글자만 봤다 (9장 "웹을 운영에 띄운 것"). "화면을 보고 정한다"로 미룬 것도 12장에 쌓여 있다
      - **이 순서는 한 번 잃었다.** 대화에서 정하고 문서에 적지 않았다. 다음 대화는 이 장과 README("다음은 공개다")만 보고 8번을 다음이라고 답했다. 규칙: 순서를 바꾸는 결정은 정한 자리에서 이 장에 적는다
      - **방향: 새로 디자인하지 않는다** (사용자의 결정, 2027.01.01). 지금 만든 화면 위에서 다듬고 키운다. 색, 글자, 토큰, 배치, 말투는 [web-design.md](./web-design.md)가 정한 그대로다
      - **도구는 `impeccable` 스킬이다** (외부 플러그인, 4.13.22. PC마다 `/plugin marketplace add pbakaus/impeccable`, `/plugin install impeccable@impeccable`). 보는 명령은 둘이다: `critique`(디자인 검토와 자동 검사를 서로 결과를 보지 않는 보조 에이전트 둘이 하고, 우선순위가 붙은 목록과 점수를 낸다)와 `audit`(접근성, 성능, 밝게·어둡게, 좁은 화면. 보고만 한다). 고칠 때는 지금의 모양을 두고 손보는 명령만 쓴다 (`clarify`, `onboard`, `harden`, `adapt`, `layout`, `typeset`, `polish`). 새 모양을 고르는 흐름(`shape`, 새 화면 만들기, 모양을 고르는 결정 페이지)은 시작하지 않는다. 모양을 크게 바꾸는 명령(`bolder`, `overdrive`, `colorize`)은 검토에서 그쪽 지적이 나오고 사용자가 고를 때만 쓴다
      - **쓰임새와 모양을 둘 다 본다** (사용자의 확인, 2027.01.01). 찾기의 첫 검토는 52건 가운데 모양을 다룬 것이 3분의 1쯤이었고 그것도 "안 보인다, 구분이 안 된다"는 쓰임새의 지적이었다. 간격, 글자의 위계, 구성, 마감을 다룬 것이 거의 없었다. 까닭은 둘이다: `critique`는 쓰임새를 보는 검토이고, 검토하는 에이전트에게 "지금의 모양은 그대로"를 강하게 일러 뒀다. 그래서 찾기에는 모양만 보는 검토를 하나 더 돌렸고, 상세부터는 디자인 검토가 스킬의 기준 글(`craft-floor.md`, `operate.md`, `layout.md`, `typeset.md`, `polish.md`)에 견줘 모양의 완성도도 함께 본다. 지키는 것은 그대로다: 메인 색 하나, 글꼴, 토큰, 배치의 뼈대, 말투. 고침은 있는 토큰이나 이름 붙인 작은 토큰 하나로 닿는 것이어야 한다
      - **그 스킬은 이 저장소의 문서를 모른다.** 처음 불러 보니 `PRODUCT.md`(제품 사실)가 없다고 했고, 화면의 기준 문서로는 `docs/design.md`(이 문서)를 잡았다: 스킬이 찍은 경로는 `docs\DESIGN.md`이고 그 폴더에 그 이름으로 읽히는 것은 이 문서뿐이다. 제 기준 문서의 이름이 `DESIGN.md`인데 윈도우가 대소문자를 가리지 않아서로 본다 (추정). 그래서 둘을 했다. ① 저장소 맨 위에 [PRODUCT.md](../PRODUCT.md)를 만들었다 (2027.01.01. requirements.md와 web-design.md에서 오래 바뀌지 않는 것만 옮겼고, 어긋나면 그 두 문서가 맞다). 화면의 기준이 web-design.md와 `tokens.css`라는 것도 거기에 적었다 ② 검토하는 에이전트에게 같은 것을 알려 주고 시작한다. `DESIGN.md`는 새로 만들지 않는다: 화면의 기준 문서가 둘이 된다. 스킬이 이 문서를 제 기준으로 잡는 것을 어떻게 풀지는 정하지 않았다 (12장)
      - **규칙 셋.** ① 스킬의 제안이 web-design.md의 결정과 다르면 바로 적용하지 않고 차이를 보여 준 뒤 고른다 (7-2의 `ui-ux-pro-max`와 같다) ② 스킬은 검토 끝에 바로 고칠지 묻는다. 여기서는 목록을 먼저 셋으로 나눈다: 웹에서 고칠 것, 앱으로 넘길 것, 하지 않을 것. 고치는 것은 커밋마다 web-design.md와 견본을 먼저 고친다 ③ "이 제품만의 화면인가" 같은 큰 판단은 목록에 따로 표시한다
      - **휴대폰 너비의 기준을 고쳤다** (2027.01.01). 2026.12.28에는 "휴대폰에서 깨지거나 못 쓰는 것은 웹에서 고치고, 더 좋아지는 것은 앱으로 넘긴다"였다 (9장 "UI 점검으로 고친 것"). 이제는 앱이 그대로 물려받는 것(문장, 정보의 순서, 빈 화면과 오류)은 좁은 화면에서도 다듬는다. 웹에서만 쓰이고 버려질 동작(아래에서 올라오는 판, 옆으로 미는 필터 줄, 움직임)은 그대로 앱의 일이다. 까닭: 앱이 나오기 전까지 공유한 주소와 검색으로 오는 사람은 휴대폰의 브라우저로 보고, 그때 고친 문장과 순서는 버려지지 않는다
      - **대상**: 운영의 backend에 붙인 개발 서버 (`make web-run API=...`. 조회만 한다). 찾기, 상세, 내 충전소, 막힌 화면을 PC와 휴대폰 너비, 밝게와 어둡게로
      - **검토하면서 정한 것** (정한 자리에서 여기에 적는다. 고치는 PR에서 web-design.md와 견본으로 옮기고 그다음에 부품을 고친다)
        - 찾기의 개수 줄과 범례 줄을 나눈다 (2027.01.01, 사용자의 결정). 그때는 `"강남" 1,128곳. 띠는 오늘 하루예요.` 한 줄이었다. 뒤 문장이 어색했다: "띠"는 우리끼리의 말이고, "오늘 하루"는 오늘의 실제 상황으로 읽히며 (실제로는 최근 4주의 그 요일이다), 짙은 칸과 테두리 칸이 무엇인지는 여전히 말하지 않는다. 이 문장은 web-design.md에는 없고 견본(`design-system.html`)과 코드(`FindResults.tsx`)에 있었다 (처음에는 "코드에만 있었다"고 적었다. 견본을 고치다 찾았다). 바꾼 모양: 개수 줄은 개수만 말하고, 그 아래 줄의 왼쪽에 요일의 말, 오른쪽에 범례(여유에서 붐빔까지의 다섯 칸, 테두리 칸 "지금")를 둔다. 요일의 말은 "금요일은 보통 이래요"로 그려 봤다 (요일은 응답의 `now`. 문장은 고칠 때 확정한다). 범례의 낱말은 상세의 범례와 함께 맞춘다 (상세는 그때 "한가함, 붐빔, 자료 부족"이었고 8장의 말은 "여유", "기록"이다)
        - 찾기의 필터는 알약으로 두고, 하는 일마다 모양을 가른다 (2027.01.01, 사용자의 결정). 그때는 하는 일이 셋인데 모양이 하나였다: "지역"과 "시설"은 목록을 펼치고, "급속"과 "완속"은 둘 중 하나만 고르고, "누구나 쓸 수 있는 곳만"은 켜고 끈다. 검토의 지적 다섯이 여기서 나왔다 (펼치는 것과 켜는 것이 같은 모양이다, 급속을 켠 채 완속을 누르면 말없이 꺼진다, 셋을 고르면 44px 먹색 덩어리 셋이 데이터보다 무겁다, 휴대폰에서 "시설"만 둘째 줄로 떨어진다, 결과가 있는 동안 조건을 한 번에 지울 길이 없다). 바꾼 모양: 펼치는 것에는 화살표가 붙고 고르면 값이 보인다 ("강남구 ⌄"). 급속과 완속은 붙은 한 덩어리다 (한 번 눌러 고르고, 고른 쪽을 다시 누르면 풀린다). 켜고 끄는 것은 켜지면 체크가 붙는다. 보이는 높이는 36px이고 누르는 자리는 44px이다. 휴대폰에서는 두 줄로 나눈다 (지역과 시설, 그 아래 급속·완속과 누구나). PC는 한 줄이다. 조건이 걸려 있을 때만 줄 끝에 글자 "조건 지우기"가 나온다. 다른 틀은 쓰지 않는다: "필터" 단추 하나에 판을 여는 방식은 조건과 선택지를 가리고 (필터가 넷뿐이다), 아래에서 올라오는 판은 앱의 일이다. **web-design.md의 결정 넷이 바뀐다**: 순서(4장 "와이어프레임"과 7장 "필터"의 "지역, 급속, 완속, 누구나 쓸 수 있는 곳만, 시설". PC 한 줄의 순서는 고칠 때 적는다), 급속과 완속이 따로 선 알약이라는 것(7장 "필터"), 알약의 높이 44px(견본), "조건 지우기"가 나오는 때(4장 "시안"의 표는 "맞는 곳이 없으면"이다. 이제는 조건이 걸려 있으면 늘 나온다). 그려 보지 않은 것: 펼친 목록의 모양, 어두운 화면, 누르는 동안의 반응. 그림은 git에 넣지 않는 `.impeccable/critique/notes/find-craft/filter-*.png`에 있다
      - **검토를 했다 (2027.01.01, [web-review.md](./web-review.md)).** 찾기 82건(쓰임새 52, 모양 30. 스킬의 점수로 40점 가운데 22점)과 상세 65건(28점)이다. 목록, 방법과 한계, 고칠 묶음 열하나(A~K)가 그 문서에 있다. 고치는 PR은 묶음을 하나씩 가져가고 그 문서의 "상태"를 고친다. 첫째는 묶음 A(찾기 목록의 머리: 위의 정한 것 둘)다. 내 충전소와 막힌 화면은 따로 검토하지 않았다: 그 부품을 고치는 묶음에서 함께 본다. **`audit`는 돌리지 않았다**: 접근성과 좁은 화면과 밝게·어둡게는 `critique`의 자동 검사 쪽이 브라우저에서 재서 봤고, 성능은 두 화면 모두 본 적이 없다. 묶음들을 고친 뒤, 공개 전에 한 번 돌린다 (사용자의 결정, 2027.01.01: 고치기 전보다 고친 뒤를 재는 편이 쓸모 있다). 검토에 든 것은 보조 에이전트 다섯의 토큰 약 208만이다 (읽은 값). 보조 에이전트가 근거로 든 코드 스물아홉 곳과 견본의 다섯 줄을 직접 열어 봤고 틀린 것이 하나였다 (그 문서 1장)
      - **묶음 A를 고쳤다 (2027.01.01, 브랜치 `fix/web-find-head`. 9장 "찾기 목록의 머리로 만든 것").** 위의 정한 것 둘이다: 찾기의 범례 줄과 필터 줄. 다음 묶음은 A를 머지한 뒤에 정한다
      - **PR은 나눈다.** 첫 PR(브랜치 `docs/ui-ux-review`)은 준비와 검토의 결과다: ① 이 결정과 `PRODUCT.md` ② 검토를 돌리고 목록을 나눈다 (커밋이 아니다) ③ 결과의 문서. 고치는 PR은 목록이 나온 뒤 묶음마다 정한다. 검토 PR을 머지한 뒤 main에서 묶음의 브랜치를 만든다 (사용자의 결정, 2027.01.01: 하던 브랜치를 먼저 끝낸다)
8. 공개: 도메인, Tunnel, 방문 측정. **README를 서비스를 쓰는 사람이 보는 소개로 바꾼다** (2026.12.20 결정): 맨 위에 배너(로고, 한 줄 소개, 휴대폰 틀 안의 화면 그림), 서비스 주소, 무엇을 하는지, 구조 그림, 문서 링크. 지금의 실행 방법은 `docs/development.md`로 옮긴다 (이것만은 별도 PR로 먼저 해도 된다). 그림은 HTML로 짜서 브라우저로 찍고 원본과 함께 저장소에 둔다 (상대 경로, 밝은 것과 어두운 것 두 벌). 화면 그림은 진짜 화면이어야 하므로 화면(7-3) 뒤에 한다. 공유 미리보기 그림도 여기서 만든다. 로고는 B ⑤에서 정하고 파일(SVG, 파비콘, 앱 아이콘)은 7-3에서 만든다

## 12. 미결

- `period=1`이 0건인 이유 (상류 반영 주기). 다른 시각에 재확인
- 저녁 피크의 `period=10` totalCount (3페이지 넘는지)
- 수집 잡 직렬화 방식: Airflow pool만으로 충분한지, advisory lock까지 둘지 (3단계 `fetch_master` 때, 5장)
- `getChargerStatus`의 `statId` 필터 동작 (알림용 집중 폴링 전제)
- 운영기관별 `statUpdDt` 의미 분류 — 데이터 쌓이면 기관별 갱신 간격 분포로 판별
- 운영계정 전환 시점과 요건 (서비스 URL 필요 여부)
- 공공누리 유형과 출처 표기 문구
- 도메인 (`eonje.kr` 등 확인)
- 웹: 배포 위치는 정했다 (A의 컨테이너, 같은 도메인의 `/v1`. 9장, 2026.12.11). 남은 것은 서버에서 그린 페이지를 얼마 동안 캐시할지(집계가 하루 한 번 바뀌고 현재 상태는 10분마다 바뀐다), Next 서버가 A에서 쓰는 메모리(골격은 개발 PC에서 54MiB였다. 화면이 생긴 뒤 A에서 잰다), 터널이 같은 도메인의 `/v1`을 backend로 나눠 보내는 방법(터널의 경로 규칙인지 Next가 넘겨주는지. 공개할 때 정한다)
- 웹의 스타일 도구와 지도·차트 라이브러리: 골격에 넣지 않았다. 화면의 구조, 색, 글자, 부품, 말투는 정했다 ([web-design.md](./web-design.md), 2026.12.11). 스타일 도구는 Tailwind로 정했다 (2026.12.20, web-design.md 6장). Tailwind 4와 아이콘(Lucide)은 넣었다 (2026.12.26, 9장 "화면의 기초로 만든 것"). 히트맵은 라이브러리 없이 그린다 (2026.12.27, 9장 "상세 화면"). 남은 것은 지도다. 지도(FR-01)는 카카오나 네이버의 SDK가 필요하고 서비스 주소를 등록한 키가 있어야 한다
- 웹 도구의 버전: TypeScript 6과 ESLint 9로 고정했다 (9장). `eslint-config-next`가 ESLint 10과 TypeScript 7을 받는 때에 올린다
- 웹 이미지의 크기: 440MB 중 390MB가 기본 이미지다. 더 작은 기본 이미지(alpine, distroless)로 바꿀지는 정하지 않았다. 배포 때 내려받는 시간이 문제가 되면 본다
- DAG에 이미지 태그를 전달하는 방식 (Airflow Variable vs DAG 내 상수) — 2단계 CD 설계 때
- 공식 Airflow 이미지에 git provider 포함 여부 (없으면 얇은 이미지)
- 오프사이트 백업 대상 (R2 vs B2)
- B 추가 후 A의 Spark worker 유지(2워커) 여부
- B의 Docker 데몬 접근 방식 (SSH vs TLS)
- 변환 태스크를 한 Spark 앱으로 묶을지 (전이·세션을 만든 뒤 소요 시간 측정, 7장)
- 전이 누락: 변경분이 놓치고 마스터가 잡아 준 변화는 하루 2.1~2.9%로 쟀다 (7장 "검증"). 마스터도 못 본 왕복은 셀 수 없다. 줄이려면 마스터를 하루 한 번보다 자주 받아야 하는데 호출 한도(하루 1,000회)에서 마스터 한 번이 약 53회다. 5단계 스냅샷 보정에서 정한다
- `now_ts`로 세션 나누고 잇기: 상태가 3인 채로 `now_ts`가 바뀌면 나누고(연달아 꽂은 세션, 필드 세션의 16~19%), 9를 거쳐 돌아왔는데 `now_ts`가 같으면 잇는다(세션의 1%). 두 문제의 답이 같다. 필드를 믿을 수 있는 기관부터 적용한다 (7장 "세션")
- 충전 시각 컬럼(`now_ts`·`last_te`에서 온 충전 시작·종료): 점유와 충전의 차이를 보려면 필요하다 (완충 후 방치, FR-47). `last_te`가 낡아 보였던 것은 끝난 충전이 필드에 늦게 나타나는 기관이 많아서다 (4장). 기관별로 필드의 뜻을 분류한 뒤에 한다
- 점유의 끝이 충전의 끝보다 한참 늦은 것(그 밖 기관 95% 값 735분)이 방치인지 보고 지연인지. 충전기 종류(완속·급속)별로 나눠 보면 가려진다 → 나눠 봤다 (2026.12.08, 7장 "검증"): 점유 시간 중간값이 완속 562분, 급속 35분이다. 긴 점유는 완속에서 나온다. 방치라는 해석과 맞지만 보고 지연을 배제한 것은 아니다
- 마스터에 한 번도 나오지 않는 충전기 1,935대가 무엇인지 (새로 생긴 것, 삭제된 것, 두 API 사이의 불일치). 집계에서는 빠진다 (6장 "마트 규칙"). 세션 테이블에는 닫히지 않는 세션으로 계속 쌓인다 (7장 "검증")
- "볼 수 있었던 시간": 판정은 정했다 (완료된 변경분 run이 있는 10분 구간, 6장 "집계 규칙"). 남은 것은 run이 빠진 뒤의 처리다. 빠진 동안 바뀐 충전기는 다음 변화나 다음 마스터까지 틀린 상태로 계산된다. 빠진 구간이 실제로 얼마나 되는지 집계 잡의 로그로 보고, 그 뒤 구간까지 "모름"으로 볼지 정한다. 운영의 첫 집계(2026.11.17~12.14)에서는 빠진 구간이 없었다 (6장). 빠진 구간이 생길 때까지 미룬다
- "부족" 기준(볼 수 있었던 주 2주 미만)과 집계 기간(4주)의 값: 실제 히트맵을 보고 고친다 (6장). 한 주를 본 것으로 치는 최소 시간(1,800초)도 같다. 셋 다 설정이다 (`EONJE_AGG_*`)
- backend의 `manage.py check --deploy` 경고 6건 (CSRF·clickjacking 미들웨어, HSTS, SSL 리다이렉트, 짧은 비밀 키, 빈 `ALLOWED_HOSTS`): 세션과 폼이 없는 골격이라 넣지 않았다. 관리 화면을 넣을 때와 공개할 때 정한다. HTTPS는 Cloudflare가 끝내므로 리다이렉트·HSTS를 어느 쪽에 둘지도 그때 (9장)
- backend 로그의 양: 허용하지 않는 Host로 온 요청마다 `ERROR`와 스택 전체가 찍힌다 (Django의 `django.security.DisallowedHost`. 9장에서 확인). 4xx도 요청마다 `WARNING` 한 줄이 gunicorn 접근 로그와 따로 찍힌다 (운영에서도 404와 405마다 찍히는 것을 봤다. 2026.12.16). 공개한 뒤 그런 요청이 많으면 그 로거의 레벨을 올리거나 스택을 빼는 것을 정한다. 공개 트래픽은 터널을 거쳐 정해진 Host로만 오므로 지금은 그대로 둔다 (추정)
- 조회 서버의 쿼리 시간 제한 5초: 운영에서 상세와 목록을 잰 뒤 5초로 정했다 (2026.12.17, 9장 "조회 서버의 DB 접속"). 가장 느린 쿼리가 46ms(목록의 마지막 페이지), 상세는 가장 큰 충전소가 16ms다 (패턴을 더한 뒤에는 약 24ms다. 2026.12.22, 9장 "패턴에 더한 것의 운영 측정"). 값은 헐겁다. 줄이지 않은 이유는 잠금을 기다리는 시간이 이 제한에 들어가는데 집계 교체 때의 대기를 운영에서 재지 못해서다 (아래 "이름을 바꿔 교체할 때" 항목). 그것을 잰 뒤 줄일지 다시 본다. 집계 잡의 `EONJE_MART_LOCK_TIMEOUT_SEC`(10초)보다 짧아야 한다는 조건은 두 설정이 서로 다른 쪽에 있어 코드로 지키지 못한다. 제한에 걸린 요청이 `500 server_error`로 나가는 것도 그대로 두었다: 웹이 "잠시 뒤 다시"와 고장을 구분해야 하면 코드를 따로 둔다
- 목록 입력의 오류 모양: 입력 오류의 `fields`는 `{필드: [문자열]}`이라고 보고 만들었다. 여러 항목을 한 번에 받는 입력(`many=True`)이 실패하면 DRF의 오류가 항목별 사전의 목록으로 오고, 지금 코드는 그것을 통째로 `non_field_errors` 아래에 넣는다. 그런 입력을 받는 주소가 아직 없다. 처음 생길 때 모양을 정하고 9장에 적는다 (리뷰에서 지적, 2026.12.15)
- 히트맵에서 한 시만 뚝 떨어지는 충전소: 버스 차고지 둘에서 봤다 (2026.12.20, 운영의 상세 응답). 점유율이 90%대인데 한 곳은 0시, 한 곳은 23시만 요일마다 13~50%다. 실제로 그 시각에 차를 빼는 것인지, 운영기관이 그 시각에 상태를 다시 보내 세션이 끊기는 것인지 모른다. 그런 충전소가 얼마나 되는지도 세지 않았다. 같은 곳들에서 주말 내내 같은 값이 이어지는 것도 봤다 (상태가 바뀌지 않아 보고가 없었던 것으로 본다. 추정). 충전기가 0대인 충전소(모두 지워진 곳)가 목록에 나오는 것도 같은 날 봤다: 목록에서 뺄지 정한다
- API 문서(OpenAPI)와 웹의 타입: 스펙은 만들었고 (2026.12.26, 9장 "API 스펙으로 만든 것") 웹의 타입도 만들었다 (2026.12.26, 9장 "화면의 기초로 만든 것": `make web-types`, `pnpm dlx`로 돌리고 3.1 스펙에서 만들어진다). 남은 것: 서비스를 공개할 때 `/schema`를 열어 둘지, API가 바뀌었는데 웹의 타입을 다시 만들지 않은 것을 잡는 수단이 없다는 것(웹의 CI는 backend에 닿지 못한다. 저장소 안의 `backend/schema.yaml`에서 만들어 견주는 길이 있다), 운영에서도 Swagger 화면을 열지(지금은 디버그일 때만이다. 열려면 `drf-spectacular-sidecar`와 정적 파일 설정이 든다), 머지 뒤 운영 노드에서 `/schema`를 불러 보는 것. 아래는 그 전에 적은 것이다. **규칙을 정했다 (2026.12.23, 9장 "API 스펙", 브랜치 `feat/api-schema`)**. **넣기로 했다 (2026.12.22)**: 응답의 틀(9장 "응답의 틀")을 만든 뒤, 화면 전의 PR이다. Swagger 화면은 개발 PC에서만 띄우는 쪽으로 본다. 아래는 2026.12.17에 적은 것이다. Django와 DRF에는 Swagger 화면이 들어 있지 않고 `drf-spectacular` 같은 패키지를 넣어야 한다. 뷰가 `APIView`에 serializer를 손으로 부르는 모양이라 뷰마다 입력과 응답의 serializer를 적어 줘야 하고, 오류 응답의 모양도 따로 정의해야 한다 (패키지의 세부는 넣을 때 문서로 확인한다). 사람이 읽는 문서보다 쓸모가 큰 것은 타입이다: OpenAPI 문서가 있으면 `web/`의 응답 타입을 자동으로 만들 수 있어 이름을 TypeScript에 손으로 다시 적지 않는다. 넣는다면 디자인 검토에서 API에 필드를 더한 뒤, 화면 PR(7-3) 전이다. 넣을지와 공개한 뒤에도 화면을 열어 둘지는 그때 정한다 (2026.12.17)
- 화면의 기초에서 보지 못한 것 (2026.12.26, 9장 "화면의 기초로 만든 것"): 브라우저에서의 모양(밝게와 어둡게, 넓은 화면과 좁은 화면), 오류 화면과 불러오는 자리가 실제로 뜨는 것, 컨테이너의 웹이 `API_BASE_URL`로 backend에 닿는 것. 찾기 PR에서 API를 부르는 첫 화면과 함께 본다 (컨테이너의 것은 운영에 띄우는 PR에서 본다, 11장 7-3). **모양은 찾기 PR에서 봤다** (2026.12.26, 화면 없는 Chrome으로 넓은 화면과 좁은 화면, 밝게와 어둡게. 9장 "찾기 화면으로 만든 것"). 불러오는 자리가 뜨는 것은 틀린 주소의 응답에서 봤고, 오류 화면은 아직 보지 못했다 (아래 "찾기 화면에서 보지 못한 것"). 실패를 오류 화면으로 넘기는 방법은 정했다 (2026.12.26, 9장 "찾기 화면": 던져서 `error.tsx`로 보낸다). 남은 것: 글꼴 610KB를 첫 방문에 미리 받게 둘지, 그리기 전의 스크립트가 인라인이라 CSP를 넣게 되면 nonce나 해시가 든다는 것. **리뷰에서 나온 둘** (2026.12.26): ① API 호출에 시간 제한이 없다. backend가 연결만 받고 답하지 않으면 `unwrap`이 `unreachable`을 돌려주지 못하고 화면이 계속 기다린다 (backend의 5초는 DB 쿼리에만 걸린다). 찾기 PR에서 `client.ts` 한 곳에 건다. 8초로 정했다 (2026.12.26, 9장 "찾기 화면") ② 루트의 `loading.tsx`는 아래의 모든 화면을 감싼다. 기다리는 자리가 먼저 나가면 상태 코드가 200으로 정해져서, 상세가 없는 충전소에 `notFound()`를 불러도 화면만 404이고 코드는 200일 수 있다 (설치된 Next의 문서 `file-conventions/loading.md`에서 읽은 것이다. 띄워 보지 않았다. web-design.md 4장은 없는 충전소를 `404`로 정했다). 상세 PR 전에 200을 받아들일지, `loading.tsx`를 화면의 폴더로 내릴지 정한다. **쟀고 정했다 (2026.12.27, 9장 "상세 화면")**: 문서대로 200이었고 폴더로 내려도 200이다. `loading.tsx`를 없앴다
- 찾기 화면에서 보지 못한 것 (2026.12.26, 9장 "찾기 화면으로 만든 것"):
  - **띠의 다섯 단계 색을 화면에서 보지 못했다.** 개발 DB의 집계 기간이 11월 8일에서 끝나서 오늘 요일의 단계가 있는 충전소가 없다 (공공 시설 600곳을 훑어 0곳). 본 띠는 전부 빗금이다. 빗금을 회색으로 바꾼 것과 값이 없는 칸의 "지금" 테두리를 뺀 것도 빗금만 있는 화면을 보고 정했다. 운영 데이터를 붙여 다시 본다: 고른 필터를 먹색으로 바꾼 뒤에도 파랑이 많은지, 값이 있는 띠에서 "지금" 테두리가 읽히는지. **봤다 (2027.01.01, web-review.md의 찾기 F48과 C17, 상세 F1)**: 짙은 칸 위에서는 읽히지 않는다. 테두리와 칸의 명암이 5단계에서 1.46:1(어두운 화면 1.14:1), 4단계에서 3.39:1(2.29:1)이다 (측정. 찾기의 5단계는 본 시각에 없어 모의로 봤고 상세에서는 실제 칸으로 쟀다). 견본에는 짙은 칸의 테두리를 바탕색으로 바꾸는 규칙이 있는데 구현에서 빠졌다. 그 규칙은 테두리가 칸 안쪽인 하루 띠의 것이다: 히트맵의 테두리는 칸 바깥이라 그대로 옮기지 못하고, 안으로 들이거나 두 겹으로 해야 한다 (리뷰에서 나왔다. 코드로 따진 것이고 그려 보지 않았다). 파랑이 많은지는 반대로 나왔다: 고른 필터(먹색 44px)가 데이터보다 무겁다 (찾기 C8. 필터의 모양을 다시 정했다, 11장 7-4)
  - **오류 화면과 8초 제한이 실제로 뜨는 것.** 던지는 것까지는 테스트가 보고, `error.tsx`가 받아 그리는 것은 보지 않았다 (개발 서버의 backend를 멈춰야 한다)
  - **바뀌는 동안의 모양을 만들지 않았다.** web-design.md 7장은 필터와 페이지를 바꿀 때 앞의 목록을 흐리게 두고, "찾기" 단추는 답이 0.3초 넘게 늦으면 "찾는 중"으로 바뀐다고 정했다. 지금은 새 목록이 올 때까지 앞의 목록이 그대로 보이고 (누르고 80ms 뒤에 봤다. 회색 자리로 바뀌지도 않는다) 단추도 그대로다. 브라우저 쪽 코드(`useLinkStatus`나 `useTransition`)가 든다. 개발 DB에서는 답이 빨라 눈에 띄지 않았다. 운영에 띄우기 전에 넣을지 정한다. **만들었다 (2026.12.27, 9장 "바뀌는 중으로 만든 것")**. 남은 것: 실제 휴대폰의 느린 망에서 0.3초와 0.5가 맞는 값인지, 헤더의 검색창으로 찾을 때는 목록이 흐려지지 않는다는 것 (헤더는 찾기 화면의 묶음 밖이다. 단추의 글자는 바뀐다)
  - **화면을 통째로 훑어보는 단계가 계획에 없다.** 이번에는 사용자가 눌러 보고서야 넷을 고쳤다 (9장). 상세 PR 뒤, 운영에 띄우기 전에 운영 데이터를 붙여 두 화면을 시안과 나란히 놓고 보는 것을 권했고 정하지는 않았다: 누른 뒤의 반응, 간격과 정렬, 실제 휴대폰에서의 크기
  - ~~틀린 주소를 고칠 때의 첫 응답이 200이다~~ `loading.tsx`를 없애 307이 됐다 (2026.12.27, 9장 "상세 화면". 임시 화면에서 쟀다)
  - **목록에 줄이 없는 값은 펼친 목록에서 풀 수 없다.** 이름 없는 시설(`facility=BO`)이나 목록에 없는 지역 코드가 주소에 있으면 알약은 "시설 1곳"으로 켜져 있는데 펼친 목록에 그 줄이 없다. 다른 줄을 골랐다가 풀어야 없어진다. 화면의 링크로는 생기지 않고 손으로 적거나 공유된 주소에서만 생긴다 (테스트를 쓰다 코드에서 읽은 것이다. 띄워 보지 않았다). 켜진 알약에 "지우기"를 둘지 정한다
  - ~~파비콘이 없어 콘솔에 `favicon.ico` 404가 남는다~~ 아이콘 파일 셋을 넣었다 (2026.12.27, web-design.md 2장)
  - 좁은 화면의 없는 주소 화면에는 검색창이 없다 (헤더가 넓은 화면에만 있다). "충전소 찾기" 단추는 있다. web-design.md 4장의 표를 맞췄다
- backend의 요청 ID: 넣지 않았다 (9장 "API의 기반"). 웹이 API를 부르기 시작하면 웹의 로그와 backend의 로그를 한 요청으로 잇는 수단이 없다. 화면 PR에서는 넣지 않는다 (2026.12.26): backend를 고쳐야 하는 일이라 화면과 따로 간다. 운영에 띄우는 PR에서도 넣지 않았다 (2026.12.29, 9장 "웹을 운영에 띄우기"). 공개(8단계) 전에 넣을지 정한다
- 웹 컨테이너의 메모리: 제한은 512MB이고 개발 PC에서 잠깐 잰 값으로 정했다 (9장 "웹을 운영에 띄우기"). 운영에서 며칠 켜 둔 뒤 `docker stats`로 다시 본다. A의 메모리 여유도 그때 함께 본다
- 웹만 바뀐 머지도 스택 전체를 다시 띄운다 (9장 "웹을 운영에 띄우기"). 화면을 자주 고치는 동안 Airflow와 Spark가 그만큼 자주 재시작된다. 불편해지면 웹만 배포하는 길을 만든다 (스크립트를 나누고, 웹의 이미지 태그를 따로 둔다)
- 상세 화면에서 보지 못한 것 (2026.12.27, 9장 "상세 화면으로 만든 것"):
  - **실제 기기에서 본 것이 없다.** 휴대폰에서 13px 칸을 누르는 것, 기기의 공유 창, 홈 화면의 아이콘, 알림이 아래 탭을 가리지 않는지. Safari와 Firefox의 뒤로 가기도 보지 않았다 (화면 없는 Chrome만 썼다)
  - ~~길찾기가 카카오맵에서 길찾기 화면으로 열리는지~~ 사용자가 눌러 봤다 (2026.12.27). 브라우저 탭의 아이콘과 상세 맨 아래의 출처 줄도 사용자가 봤다
  - 읽어 주는 프로그램이 고른 칸의 줄을 어떻게 읽는지 보지 않았다
  - 없는 충전소의 화면에서 `usePathname`이 일으킨 되풀이 요청이 빌드한 서버에서도 나는지 보지 않았다 (쓰지 않게 고쳤다)
  - 없는 화면에서 개발 서버의 콘솔에 "script tag" 경고가 한 번 남는다 (밝게·어둡게를 거는 `<head>`의 스크립트. 전부터 있었다). 화면에는 영향이 없다
  - 종류를 바꿀 때 흐려지는 것은 답이 0.3초보다 빨라 보지 못했다
  - ~~"하루 종일 보통이에요"가 어색하다~~ "하루 종일 여유 있는 편이에요"(평균 30~37.5%)와 "하루 종일 절반쯤 사용 중이에요"(37.5~60%)로 바꿨다 (2026.12.27, `all_day`, `stations/sentences.py`의 `_all_day_word`). `kind`는 그대로라 웹은 바뀌지 않았다. 다른 문장은 "차 있어요", "비어 있어요"로 말해 이 문장만 "사용 중"이다: 낱말을 하나로 맞출지는 UI 점검에서 문장 전체를 놓고 본다 (web-design.md 7장 "결론 문장"). 같은 종류의 어긋남이 위쪽에 하나 남았다 (전부터 있었다): 충전기가 한 대이고 평균이 60% 이상 62.5% 미만이면 결론은 "하루 종일 붐벼요"인데 고른 칸의 줄은 "절반쯤 비어 있어요"일 수 있다. 60%는 범례의 "붐벼요"와 맞춘 값이라 그대로 뒀고, 그 점검에서 함께 본다
  - ~~운영에 띄우기 전의 UI 점검~~ 했다 (2026.12.28, 9장 "UI 점검으로 고친 것"). 앱으로 넘긴 것: 휴대폰에서 "동네로 찾기"와 필터의 목록을 아래에서 올라오는 판으로 바꾸는 것, 움직임의 설계 (펼침, 화면 사이, 알림, 고른 칸), 필터를 한 줄에 두고 옆으로 미는 것. 남은 것: 처음 온 사람의 첫 화면이 비어 보인다 (내용이 늘 때 채운다. 후보: 동네 바로가기, 내 위치 근처, 지금 한가한 곳), 휴대폰에 헤더의 검색창이 생기면 그 단추의 크기, 문장의 낱말 (바로 위 줄). 첫 화면은 검토의 묶음 B가 됐다 (2027.01.01, web-review.md의 찾기 F24, C1, C2): 내용을 더하기 전에 간격과 밑줄로 "덜 채운 화면"을 "비운 화면"으로 바꾸는 안이 나왔다
  - **빈 구역의 알약이 남아 있다** (2026.12.28). 막힌 화면 셋에서 메인 색 알약을 글자로 바꿨는데 (9장 "막힌 화면으로 만든 것"), 찾기의 "조건 지우기"와 "첫 페이지로", 내 충전소의 "충전소 찾기"는 그대로다. 같은 까닭으로 어색할 수 있다. 사용자가 새 화면을 본 뒤에 정한다. 오류 화면을 실제로 띄워 보는 것, 없는 충전소 화면에서 개발 도구가 표시한 문제 하나(전부터 있던 것인지 모른다)도 남았다. 검토에서도 같은 지적이 나왔다 (2027.01.01, web-review.md의 찾기 F19, 묶음 D): 결과 없음이 찾기 화면에서 가장 큰 글자(38px)와 메인 색 알약이다. 없는 충전소의 화면에서는 다른 것이 나왔다 (상세 F58): 개발 서버에서 그 화면이 고른 밝기를 따르지 않는다. 서버가 보낸 HTML에 밝기를 거는 스크립트가 없다. 운영 빌드에서는 재지 않았다
  - ~~이용 제한의 설명이 운영기관의 말투 그대로다~~ 고쳤다 (2026.12.28, 9장 "이용 제한의 문장으로 만든 것"). 남은 것: 새 글이 들어오면 뜻이 반대로 나갈 수 있다 ("외부인 사용가능"이 "외부인은 이용할 수 없어요"가 된다. 지금의 221가지에는 없다). 글의 가짓수를 지켜보는 것이 없다: 품질 지표를 만들 때 "그 밖"의 몫과 새 글의 수를 넣는다. 시설을 찾은 사람만 쓰는 곳("방문객 외 출입제한" 등 쉰 곳쯤)과 영업시간을 말하는 글은 "이용이 제한된 곳이에요"로만 나간다: 묶음을 더할지는 정하지 않았다. 제한이 아닌데 글이 있는 1,825곳의 글은 보이지 않는다 (전에도 그랬다)
  - ~~이름이 밑줄로 시작하는 충전소가 있다~~ 마트로 복사할 때 이름을 다듬기로 했다 (2027.01.01, 6장 "충전소 이름의 정리")
  - 만들지 않은 것: 틀린 정보 알리기와 문의 (받을 수단을 정하지 않았다), 설치하는 앱의 파일(`manifest`), 공유 미리보기의 그림, 최근 본 충전소의 한마디와 하루 띠 (여러 충전소를 ID로 한 번에 받는 API가 없다)
- `impeccable` 스킬과 이 저장소의 문서 (2027.01.01, 11장 7-4): 스킬이 `docs/design.md`를 제 화면 기준 문서(`DESIGN.md`)로 잡는다. 지금은 `PRODUCT.md`에 진짜 기준(web-design.md)을 적고 검토하는 에이전트에게 알려 주는 것으로 넘긴다. 스킬의 점검 명령(`doctor`)은 돌리지 않았고, 기준 문서의 경로를 바꾸는 설정이 있는지도 확인하지 않았다. 스킬의 다른 명령(`polish` 등)이 이 문서를 기준으로 읽어 엉뚱한 지적을 내면 그때 푼다. 검토의 결과는 `.impeccable/` 아래에 저장된다: 그 가운데 무엇을 커밋할지는 첫 검토 뒤에 생긴 파일을 보고 정한다 (스킬의 안내는 폴더를 통째로 무시하지 말라는 것이다: 돌 때만 쓰는 폴더는 스스로 무시된다고 한다). **봤다 (2027.01.01)**: 검토의 기록이 쌓이는 `.impeccable/critique/`는 제 `.gitignore`(`*`)로 스스로 빠진다. 지금 커밋할 파일은 없다. 저장소에 남기는 것은 [web-review.md](./web-review.md)다. 스킬의 설정 파일(`.impeccable/config.json` 등)은 아직 생기지 않았다: 생기면 그때 정한다
- 옛 sha로의 롤백을 해 보지 않았다. `eonje-backend`가 없던 sha는 이미지 확인에서 빠진다는 것까지만 봤다 (8.3). 롤백이 처음 필요해질 때가 첫 확인이 된다. 하나는 미리 안다: backend의 프로필을 빼기 전 sha(상세 조회 PR의 머지 이전)로 롤백하면 backend는 내려가지 않고 새 이미지로 계속 돈다 (9장 "운영에 띄우려고 바꾼 것"). 내려야 하면 노드에서 손으로 내린다
- 큰 마트 테이블의 구조를 바꾸는 마이그레이션에는 시간 제한이 없다 (배포 스크립트의 `backend-migrate`에 `timeout`을 붙이지 않았다). 집계 테이블이 커진 뒤 그런 변경이 생기면 잠금 시간과 함께 정한다 (9장)
- 배포 워크플로와 스크립트를 정적으로 검사하는 도구(`actionlint`, `shellcheck`)가 CI에도 개발 PC에도 없다. 이 둘은 머지한 뒤에야 처음 돈다
- backend만 바뀐 PR에서도 루트 `check` 잡이 돈다 (`python` 필터가 `**/*.py`). 필터에서 `backend/`를 빼지 않기로 했다 (2026.12.11). 아끼는 것은 그 잡 한 번(#41에서 55초)인데, 빼려면 경로 필터 전체의 동작 방식을 바꾸거나 `.py`가 있는 폴더를 하나씩 나열해야 한다. 나열하면 새 폴더를 목록에 넣지 않았을 때 검사가 조용히 빠진다. 필터 도구(`dorny/paths-filter`)가 제외 패턴을 어떻게 다루는지는 문서로 확인하지 않았다. 잡이 몇 분으로 길어지면 그때 확인하고 다시 본다 (8.3)
- 파이프라인 테이블을 `ops` 스키마로 옮길지: 마트만 `mart`로 나눴고 파이프라인 테이블은 `public`에 남겼다 (6장, 2026.12.09). 옮기려면 모델에 스키마 이름, 운영 테이블 이동, DB 테스트 하네스 수정이 함께 든다. 옮길 이유가 생기기 전에는 하지 않는다
- Django의 `auth`·`admin` 테이블을 어느 스키마에 둘지: 지금 접속(`search_path=mart,public`)이면 `mart`에 생긴다. 관리 화면이나 계정을 넣을 때 접속을 하나 더 둘지 정한다 (9장)
- 집계가 세션을 읽는 비용: 기간에 걸친 세션을 모두 읽기로 했다 (거슬러 읽을 날수를 두지 않는다. 6장 "집계 잡의 규칙"). 기간 전에 시작한 세션은 파티션으로 고르지 못해 파일에 적힌 `ended_at`의 범위와 NULL 개수로 걸러야 하는데, 실제로 걸러지는지는 보지 못했다. 운영 첫 실행에서도 Spark가 읽은 파일 수를 보지 않았다 (계산과 스테이징 쓰기가 합쳐서 234초였다는 것만 안다). 세션 테이블이 커져 집계 시간이 늘면 그때 본다
- 집계의 준비 단계가 왜 탐침의 두 배인지: 탐침으로는 55초쯤을 봤는데 개발 PC에서 104~116초, 운영에서 119초였다 (6장). 원인은 확인하지 않았다. 조회를 막지 않는 단계라 급하지 않다. 첫 자동 실행에서는 105.5초였다 (7장). 집계 전체(운영 444초, 422초)를 줄여야 할 때 본다. 그때는 manifest 읽기(약 80초)도 함께 본다
- 이름을 바꿔 교체할 때 조회가 기다리는 시간: 개발 PC에서 0초와 1.01초였다 (6장 "큰 테이블의 교체"). 1.01초의 원인(자동 `VACUUM`과 겹친 것으로 추정)은 확인하지 않았다. 오래 걸리는 조회가 있을 때와 운영에서의 값도 보지 못했다. 잡 로그의 교체 트랜잭션 시간은 운영에서 5.5초였는데 (개발 PC 2.0~3.1초) 행 수를 세는 시간이 들어 있어 조회가 기다린 시간은 아니고, 그때 마트를 읽는 서비스도 없었다. 조회 서버가 운영에 뜬 뒤(6-2)에 잰다. 조회 서버는 떴다 (2026.12.16). 04:00의 교체 동안 목록과 상세를 되풀이해 부르는 측정은 아직 하지 않았다. 조회의 5초 제한을 줄일 수 있는지가 이 값에 달려 있다 (위 항목) **교체가 11.9초로 늘었다** (2026.12.21, 속도별 집계를 넣은 뒤의 첫 실행. 7장). 세기, 잠금 대기, 잠근 채 한 일, 커밋 가운데 어디가 늘었는지 모른다. 구간을 나눠 로그에 남기게 했으므로 (6장) 그 뒤 실행의 `mart replace:` 줄에서 본다. 볼 것: 전체에서 세는 시간을 뺀 값이 5초를 넘는가 (넘으면 그때의 조회가 `500`이다), 가장 긴 잠금 대기(`longest`)가 10초에 가까운가. 넘으면 고를 것은 셋이다: 세는 것을 그대로 두고 잠근 뒤의 일을 줄인다 (옛 테이블을 커밋 뒤에 따로 지운다), 테이블마다 따로 바꾼다 (조회가 섞인 값을 보는 순간이 길어진다), 조회의 제한을 올린다. **다음 실행은 1.7초였다** (2026.12.22, 7장): 세기 1.0초, 잠금 대기 0.1초, 잠근 채 한 일 0.4초, 커밋 0.2초. 조회가 영향을 받은 시간은 0.7초이고 셋 가운데 고를 것이 없다. 11.9초의 원인은 모르는 채로 둔다 (한 번뿐이다). **잠그는 순서를 바꾼 뒤의 실행을 봤다** (2026.12.26, 7장): 교체 6.7초 가운데 세기가 5.8초이고 잠금 대기 0.1초, 잠근 채 한 일 0.5초다. 조회가 영향을 받은 시간은 0.9초로 전과 같은 수준이다. 흔들리는 구간은 세기이고 (1.0초와 5.8초) 조회를 막지 않는다. 12.21의 11.9초도 세기였을 수 있다 (추정). 남은 것: 04:00의 교체 동안 조회를 되풀이해 부르는 측정 (순서를 바꾼 효과는 막는 조회가 있을 때만 보인다), 세기가 흔들리는 까닭 (급하지 않다: 조회를 막지 않는다. 세기가 길어지면 준비한 테이블의 행 수를 다른 방법으로 얻을 수 있는지 본다)
- `ev_aggregate_daily`를 켠 뒤 볼 것: 2026.12.15에 켰고 첫 자동 실행(12.16 04:00 KST)은 둘 다 성공했다 (집계 약 422초, 복사 22초. 7장 "첫 자동 실행"). 건너뛰지 않았고 04:09 전에 끝났다. 하루의 값이다. 며칠의 실행에서 건너뛴 날이 있는지, 집계가 04:30의 유지보수를 기다리게 하는지 계속 본다. 드라이버의 메모리는 자동 실행에서 재지 않았다 (상한 2g에서 실패하지 않았다는 것만 안다). 04:00대의 변환이 집계 뒤로 얼마나 밀리는지도 보지 않았다. 시간 초과도 재시도 대상이라, 집계가 30분을 넘기는 날에는 pool을 30분씩 두 번 잡는다 (사이의 대기 5분에는 비어 있다). 그동안 변환과 유지보수가 기다린다. 실제 시간이 7분대이므로 제한 시간을 줄일 수 있다. 며칠의 값을 본 뒤 정한다 (리뷰에서 지적, 2026.12.15). 건너뛴 날을 알리는 수단도 없다 (운영자 알림은 8단계). 속도별 집계를 넣은 뒤의 첫 실행(2026.12.21)도 성공했고 04:08에 끝났다 (7장)
- 집계 잡의 준비 단계와 마이그레이션이 겹칠 때: 준비 트랜잭션은 끝날 때까지(개발 PC에서 104~110초) 대상에 읽기 잠금을 쥔다 (`CREATE TABLE ... LIKE`가 건다. 조회로 확인). 그동안 들어온 `ALTER TABLE`은 기다리고, 기다리는 `ALTER TABLE` 뒤로 새 조회가 줄을 선다. 배포 스크립트가 돌고 있는 태스크를 최대 5분 기다린 뒤에 마이그레이션을 돌리므로 겹칠 일은 드물다고 본다 (추정). 겹치는 일이 생기면 준비를 테이블마다 따로 커밋하거나 마이그레이션에 `lock_timeout`을 둔다
- 운영 `.env`가 `.env.example`을 따라가지 못한다: `EONJE_SERVE_ZCODES`가 운영에 없었던 것을 `copy-dims`를 손으로 돌리다 알았다 (2026.12.14, 6장). 기본값이 없거나 비어 있으면 실패하는 설정은 배포가 미리 확인하게 할지(`DJANGO_SECRET_KEY`는 배포 스크립트가 본다), 새 설정을 넣는 PR이 운영에 넣을 값을 적게 할지 정한다. 집계 DAG의 두 잡에 필요한 설정은 켜기 전에 손으로 확인했다 (2026.12.15). 규칙은 아직 없다
- postgres의 `/dev/shm`을 병렬 쿼리가 얼마나 쓰는가: `shm_size`는 256MB로 올렸다 (8.1, 2026.12.14). 병렬 `VACUUM`은 65MB를 쓰는 것을 쟀지만 병렬 해시 조인은 재지 않았다. 조회 API가 큰 집계 테이블을 조인하기 시작하면 동시 요청에서 본다 (FR-13은 조인 대신 파이프라인의 속도별 집계를 읽기로 했다, 2026.12.20)
- 상세 조회의 쿼리들이 한 시점을 보지 않는다: 쿼리마다 따로 커밋되므로(9장 "조회 서버의 DB 접속"), 매일 04:00의 교체가 커밋되는 순간에 걸친 요청은 옛 `agg_period`(기간, 최소 주 수)와 새 집계 행을 섞어 "부족"을 판정할 수 있다. 하루 한 번의 짧은 순간이고 다음 요청에서 바로잡힌다. 한 트랜잭션으로 묶으면 읽기 잠금이 트랜잭션 끝까지 남아 교체를 기다리게 하므로(같은 절의 규칙) 묶지 않았다. 고치려면 기간과 집계 행을 한 쿼리로 읽는 쪽이다. 화면에서 실제로 문제가 되면 한다 (리뷰에서 지적, 2026.12.16)
- 상세 조회가 `charger_state`를 읽는 방법: `stat_id`로 한 충전소의 행을 읽는다. 인덱스를 타는지 실행 계획을 보지 않았다. 운영에서 충전기 100대인 충전소의 상세 전체가 16ms였으므로 (9장 "운영 첫 기동") 통째로 훑지는 않는다고 본다 (추정). 응답이 느려지면 계획을 본다
- `OPTIONS`를 닫았다 (405. 9장): 브라우저가 API를 직접 부르면 CORS 사전 요청이 `OPTIONS`로 온다. 1단계는 Next 서버가 부르므로 필요 없다. CORS를 정할 때(화면 또는 공개) 다시 연다
- 충전기 상태가 "언제 기준"인가: API는 충전기가 마지막으로 보고된 시각(`charger_state.observed_at`)을 준다 (9장). 조용한 충전기는 이 시각이 몇 시간 전이지만 실제로는 변환이 따라온 시각까지 확인된 상태다. 운영에서 본 예: 21:31에 부른 응답에서 한 충전기의 `observed_at`이 그날 03:11(마스터 수집)이었다. 18시간 동안 상태가 바뀌지 않은 것이다 (9장 "운영 첫 기동"). **풀렸다 (2026.12.20)**: 화면은 충전기의 지금 상태와 기준 시각을 보여 주지 않는다 (FR-09). 변환 워터마크도 응답에 더하지 않는다. 고장 표시(`status.group`)만 쓴다
- 이름 없는 필터 선택지: 시설 코드 `BO`가 운영에 11곳 있다 (2026.12.21, 9장 "찾기에 더한 것의 운영 측정"). API는 `label: null`로 맨 뒤에 준다. 화면은 그 줄을 목록에 넣지 않는다 (2026.12.26, 9장 "찾기 화면"). 시설 코드가 없는 31곳은 시설 필터로 찾을 수 없다. 원본의 오타를 파이프라인에서 바로잡는 것은 하지 않는다 (코드는 받은 그대로 저장한다)
- FR-42(남은 충전 시간)의 정의: 요구사항과 10장은 `nowTsdt`로 진행 중인 세션의 경과 시간을 안다고 적었다. 세션은 그 필드를 쓰지 않고 상태 3이 이어진 구간으로 만들며, 충전이 아니라 점유를 잰다 (7장). 운영에서 평균 15시간씩 서 있는 곳이 나왔다 (web-design.md 4장). 예측(9단계)을 시작할 때 "남은 충전 시간"을 "이 자리가 언제 비는가"로 바꿀지, requirements.md의 FR-42와 FR-47을 어떻게 고칠지 정한다
- 코드표가 두 곳에 생길 수 있다: 조회 API가 상태와 시설의 뜻을 `backend/` 안의 표로 붙인다 (9장). `eonje/codes/`가 채워지면 같은 표가 둘이 된다. 그때 마트의 참조 테이블 하나로 모을지 정한다. 커넥터(`chger_type`)의 뜻은 아직 어디에도 없다
- backend의 읽기 전용 모델이 실제 테이블과 맞는지 확인하는 수단이 없다: `pipeline.ChargerState`와 `eonje/storage/postgres/models.py`의 `charger_state`는 서로 import하지 않아 한 테스트에서 비교하지 못한다. 어긋나면 운영의 조회가 실패해서 드러난다 (9장). 읽는 파이프라인 테이블이 둘 이상이 되면 CI에서 두 쪽의 마이그레이션을 한 DB에 적용하고 읽어 보는 검사를 둔다
- 조회 API를 동시에 부를 때와 호스트 밖에서 부를 때의 시간: 재지 않았다. 지금까지의 값은 모두 컨테이너 안에서 한 번에 하나씩 부른 것이다 (9장). gunicorn 워커가 둘이라 동시에 처리하는 요청도 둘이다. 웹이 붙은 뒤(7-3) 또는 공개 전에 잰다
- 기호로 시작하는 충전소 이름: 이름순 목록의 맨 앞이 `_94빌딩`, `(22년) 은평공영차고지(버스전용)`, `(출입제한)…` 같은 이름이다 (운영에서 161곳, 2026.12.17). 원본의 이름이 그렇다. 정렬할 때 앞의 기호를 떼고 볼지, 화면에 보이는 이름을 다듬을지는 디자인 검토에서 실제 목록을 보고 정한다 (11장 7-2). 같은 이름의 충전소가 여러 곳인 것도 함께 본다 (`경찰청`이 둘이었다). **정했다 (2027.01.01, 6장 "충전소 이름의 정리")**: 마트로 복사할 때 정한 모양(앞의 밑줄, 연도, `(출입제한)`)을 떼고 가운데 밑줄을 공백으로 바꾼다. 법인 표시(`(주)`, `㈜` 등 28곳)와 `(임시중단 …)`(한 곳)은 두므로 이름순의 맨 앞에는 그 이름들이 남는다. 같은 이름은 고치지 않는다 (정리 전 513가지 이름에 1,109곳, 정리 뒤 520가지에 1,124곳. 계산). 남은 것: 새 모양의 표시가 들어오는지 지켜보는 수단이 없다 (품질 지표를 만들 때 기호로 시작하는 이름의 수를 넣는다). `(출입제한)`을 단 충전소가 이용 제한 표시 없이 새로 들어오면 그 정보가 이름에서 사라진다 (지금의 9곳은 모두 표시가 있다. 같은 지표에 넣는다). 이름 뒤에 붙은 표시 네 곳은 그대로다. **운영에서 다시 셌다 (2027.01.01, 6장 "충전소 이름의 정리를 운영에서 본 것")**: 예상과 같다. 새로 남은 것: 기호로 시작하는 29곳(괄호 22곳, `㈜` 7곳)이 이름순과 검색의 맨 앞에 온다 ("강남"의 첫 줄이 `(임시중단 8/9까지) 강남차병원`이다). 정렬할 때만 앞의 표시를 건너뛸지는 (괄호만 건너뛰면 `㈜`의 7곳이 남는다) 화면을 보고 정한다 (정렬은 `stations/selectors.py`의 한 곳이다. 정렬에 쓸 값을 마트의 컬럼으로 둘지 쿼리에서 만들지도 그때 정한다). 검토는 검색어로 시작하는 이름을 앞세우자고 했다 (2027.01.01, web-review.md의 찾기 F11, 묶음 H. "이마트"의 첫 줄이 "롯데하이마트"다): 같은 자리의 일이라 함께 정한다
- backend 컨테이너의 메모리가 떠 있는 동안 는다: 2026.12.16에 117MiB(뜬 지 몇 분), 12.17 오후에 233.7~244.6MiB(뜬 지 8시간), 그날 저녁 다시 뜬 직후 111.1MiB, 요청 수십 번 뒤 123.8MiB (`docker stats`). 다시 뜨면 돌아오므로 이미지 탓이 아니라 떠 있는 시간이나 요청 수를 따라 느는 것으로 보인다 (추정). 8시간 동안 온 요청은 헬스체크와 측정 스크립트뿐이다. 워커가 실제로 커진 것인지, 재는 값에 파일 캐시가 들어간 것인지 가리지 않았다. 며칠 두고 값이 계속 느는지 본다. 늘면 gunicorn 워커를 요청 수마다 다시 띄우는 설정(`--max-requests`)을 본다
- 목록의 `page=1.0`을 받는다: DRF 정수 필드가 `1.0`과 앞뒤 공백을 정수로 읽는다 (9장). 부르는 쪽이 이 서비스의 웹뿐이라 그대로 두었다. 엄격하게 막을 이유가 생기면 고친다
- 목록 API에 넣지 않은 것 (9장 "충전소 목록의 규칙"): 지도 범위(`bbox`), 검색(`q`, FR-02), 출력 필터, 정렬(`sort`). 같은 주소에 파라미터로 더한다. 지도는 응답의 모양(페이지 없음, 가벼운 줄, 개수의 상한)도 따로 정해야 한다
- 목록에서 `speed`로 걸러도 하루 띠는 충전소 전체의 패턴이다: 충전소의 집계가 급속과 완속을 나누지 않는다. 급속을 고른 사람에게 완속이 섞인 띠를 보여 주는 것이 문제인지는 실제 데이터로 본다 (완속은 밤에, 급속은 낮에 찬다. 6장). 고치려면 FR-13의 종류별 집계가 필요하다. **그 집계는 파이프라인이 만든다 (2026.12.20 결정)**: 충전소와 속도마다의 시간별 집계(차 있던 초, 볼 수 있었던 초, 본 주 수, 세션)를 `agg_station_hourly`와 같은 정의로. API가 충전기별 집계를 합치지 않는다 (집계는 파이프라인의 일이고, 묶음의 `observable_weeks`를 API가 따로 정의하게 된다). 테이블은 `agg_station_speed_hourly`다 (6장 "속도별 충전소 집계"). 개발 PC에서는 2,303,280행이 들어갔다 (6장). 운영의 첫 실행을 봤다 (2026.12.21, 7장): 2,319,744행, 집계 419초, 섞인 충전소는 적어도 748곳. 목록과 상세가 이 테이블을 읽는다 (2026.12.22, 9장 "패턴에 더한 것으로 만든 것"): 첫 문장은 이제 사실이 아니다. 남은 것: 테이블의 크기와 드라이버의 메모리 (보지 않았다. 상한 2g에서 실패하지 않았다)
- 조회 API의 단계와 문장: "여유 있어요, 보통이에요, 붐벼요"의 기준값, 결론 문장, 대수로 옮긴 값은 상세 API에 넣지 않았다 (9장). 규칙은 정했다 (2026.12.20, web-design.md 7장). 남은 것: API에 넣기, 그리고 전체 충전소에서 문장의 종류를 세어 "붐벼요"의 기준을 다시 보기. 응답의 모양을 정했다 (2026.12.21, 9장 "패턴에 더한 것"). **API에 넣었다 (2026.12.22, 9장 "패턴에 더한 것으로 만든 것")**. **운영에서 셌고 기준을 정했다 (2026.12.22, 9장 "패턴에 더한 것의 운영 측정")**: 닫는다. 남은 것은 바로 아래에 있다
- 패턴에 더한 것을 운영에서 봤다 (2026.12.22, 9장 "패턴에 더한 것의 운영 측정"). 문장의 종류, 끊긴 구간, 빈 자리 문장, 죽은 충전소의 수, 응답의 크기, 목록과 상세의 시간이다. 남은 것:
  - 죽은 충전소에 잠깐 끊긴 곳이 섞였는가. 마트로는 알 수 없다 (상태의 시각이 볼 때마다 새로 적힌다). 비정상이 이어진 기간은 DW의 전이에서 나온다 (FR-20, P2)
  - 상세의 응답(65~118KB)이 운영의 길에서 압축되는가. 화면 PR에서 Next 서버가 받는 크기와 브라우저가 받는 크기를 본다
  - "이용이 많아요"가 화면에서 "붐벼요", "한가해요"와 나란히 자연스러운가. 화면 PR에서 실제 충전소로 본다
  - 이상한 문장이 나오는 곳을 골라 읽는 것. 종류마다 수는 셌지만 문장을 하나씩 읽지는 않았다 (web-design.md 9장). 화면 PR에서 실제 충전소를 열어 보며 한다
- 유지보수로 줄어든 디스크: 세션의 옛 버전과 합치기 전 파일은 3일이 지나야 지워진다. 2026.12.10 이후 실행 뒤에 디스크와 SeaweedFS 용량을 재서 "3일을 남기면 옛 버전이 약 7.5GB"라는 계산값을 실제 값으로 바꾼다. 실패한 쓰기가 남긴 데이터 파일을 고아로 찾아 지우는 것도 아직 못 봤다 (`data=`가 0이 아닌 실행). 7장 `lake_maintenance_daily`
- 셔플 조각 수(`spark.sql.shuffle.partitions`, 기본 200): 전이 계산의 평소 회차와 Spark 테스트에서 작은 데이터를 200조각으로 나눠 돈다. 줄였을 때 평소 회차와 하루치 묶음(약 250만 행)이 각각 어떻게 되는지 재고 정한다 (7장 "전이 계산")
- Spark 앱별 자원(`spark.executor.memory`, `spark.cores.max`): 지금은 지정하지 않아 기본값으로 돈다(executor 1g, worker의 코어 전부). 차원 적재(52만 행)는 이대로 충분했다. 관측 적재도 하루치 묶음(원본 203만 행)까지 힙 1g로 돌았다 (로컬 측정, 7장). 8.2의 3g 요청은 전이·세션 변환에서 측정하고 정한다
- 대화형 SQL 조회 엔진(Trino·ClickHouse)을 B에 붙일지

## 13. 코드표 (설계에 쓰는 것만)

상태 `stat`: 0 알수없음 / 1 통신이상 / 2 충전대기(사용가능) / 3 충전중 / 4 운영중지 / 5 점검중 / 6 예약중 / 9 상태미확인. 점유 = 3(+6). 비정상 = 1, 4, 5, 9.
시도 `zcode`: 11 서울 / 12 전남광주통합특별시 / 26 부산 / 27 대구 / 28 인천 / 30 대전 / 31 울산 / 36 세종 / 41 경기 / 43 충북 / 44 충남 / 47 경북 / 48 경남 / 50 제주 / 51 강원 / 52 전북.
시설 `kind`: A0 공공 / B0 주차 / C0 휴게 / D0 관광 / E0 상업 / F0 차량정비 / G0 기타 / H0 공동주택 / I0 근린생활 / J0 교육문화.
전체 코드표는 활용가이드 v1.25 3장. `ref_code_*`로 적재.
