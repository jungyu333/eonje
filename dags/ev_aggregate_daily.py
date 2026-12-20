from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG
from eonje_airflow.operators import SKIPPED, SPARK_POOL, EonjeTask

IMAGE_REPO = os.environ.get("EONJE_IMAGE_REPO", "eonje")
SPARK_IMAGE = f"{IMAGE_REPO}-spark:{os.environ.get('EONJE_IMAGE_TAG', 'dev')}"
NETWORK = os.environ.get("EONJE_TASK_NETWORK", "eonje_default")

# 운영에서 손으로 돌린 집계는 444초였다 (2026.12.15, design.md 6장).
# 자동 실행을 며칠 본 뒤 줄일지 정한다
AGG_TIMEOUT_MIN = 30
# 충전소·충전기 복사는 운영에서 18초였다 (design.md 6장)
DIMS_TIMEOUT_MIN = 10


def mart_task(task_id: str, job: str, *, timeout_min: int) -> EonjeTask:
    """Spark 드라이버 컨테이너로 마트 잡 하나를 돌리는 태스크. 제한 시간만 다르다."""
    return EonjeTask(
        task_id=task_id,
        image=SPARK_IMAGE,
        command=[
            job,
            "--run-id",
            "{{ run_id }}",
            "--run-after",
            "{{ dag_run.run_after.isoformat() }}",
        ],
        network_mode=NETWORK,
        mount_tmp_dir=False,
        auto_remove="success",
        # 잡이 99로 끝나는 경우: agg-occupancy는 변환이 어제 끝까지 오지 않았을 때,
        # 두 잡 모두 같은 잡이 이미 돌고 있을 때. 마트는 전날 내용으로 남고,
        # 그날은 다시 시도하지 않는다 (건너뜀은 재시도하지 않는다)
        skip_on_exit_code=SKIPPED,
        execution_timeout=timedelta(minutes=timeout_min),
        # 테이블을 통째로 바꾸므로 다시 돌려도 결과가 같다. 일시적인 실패만 한 번 더 해 본다.
        # 그래도 실패하면 내일 다시 돈다
        retries=1,
        retry_delay=timedelta(minutes=5),
        do_xcom_push=False,
        # 변환·유지보수와 같은 pool(1칸)이라 겹치지 않는다. 아래 두 태스크도 하나씩 돈다
        pool=SPARK_POOL,
        # 드라이버 컨테이너의 상한. JVM 힙(기본 1g) + 파이썬 프로세스
        mem_limit="2g",
    )


with DAG(
    dag_id="ev_aggregate_daily",
    # KST 04:00 = UTC 19:00. 마스터 수집과 차원 적재(KST 03:11~)가 끝난 뒤라 그날의 차원을 쓰고,
    # 배포를 막는 시간(KST 03:05~03:35)도 지났다. 집계의 기간은 어제(KST)로 끝나는데,
    # 변환이 자정을 지난 뒤로 4시간의 여유가 있다
    schedule="0 19 * * *",
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    # 언제나 '어제까지의 최근 N주'를 다시 계산한다. 지난 회차를 따로 돌릴 필요가 없다
    catchup=False,
    max_active_runs=1,
    tags=["aggregate", "mart"],
) as dag:
    # 둘 사이에 의존을 두지 않는다. 서로의 결과를 읽지 않고 둘 다 차원을 직접 읽는다.
    # 한쪽이 실패하거나 건너뛰어도 다른 쪽은 돈다 (design.md 7장)

    # 세션과 본 시간 → mart.agg_occupancy_hourly, agg_station_hourly, agg_station_speed_hourly,
    # agg_period
    mart_task("agg_occupancy", "agg-occupancy", timeout_min=AGG_TIMEOUT_MIN)
    # 차원의 현재 버전 → mart.station, mart.charger
    mart_task("copy_dims", "copy-dims", timeout_min=DIMS_TIMEOUT_MIN)
