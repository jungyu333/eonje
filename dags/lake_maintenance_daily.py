from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from airflow.sdk import DAG
from eonje_airflow.operators import SPARK_POOL, EonjeTask

IMAGE_REPO = os.environ.get("EONJE_IMAGE_REPO", "eonje")
SPARK_IMAGE = f"{IMAGE_REPO}-spark:{os.environ.get('EONJE_IMAGE_TAG', 'dev')}"
NETWORK = os.environ.get("EONJE_TASK_NETWORK", "eonje_default")

# 평소에는 하루치만 다룬다. 처음 켤 때는 그동안 쌓인 파일 전부가 대상이라 여유를 둔다.
# 태스크마다 따로 적용된다
TIMEOUT_MIN = 30


def maintenance_task(task_id: str, job: str, *, trigger_rule: str = "all_success") -> EonjeTask:
    """Spark 드라이버 컨테이너로 유지보수 잡 하나를 돌리는 태스크. 설정이 모두 같다."""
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
        execution_timeout=timedelta(minutes=TIMEOUT_MIN),
        # 다시 돌려도 결과가 같다. 일시적인 실패만 한 번 더 해 본다. 그래도 실패하면 내일 다시 돈다
        retries=1,
        retry_delay=timedelta(minutes=5),
        do_xcom_push=False,
        # 변환 태스크와 같은 pool(1칸)이라 겹치지 않는다. 변환은 기다렸다가 워터마크부터 이어서 한다
        pool=SPARK_POOL,
        # 드라이버 컨테이너의 상한. JVM 힙(기본 1g) + 파이썬 프로세스
        mem_limit="2g",
        trigger_rule=trigger_rule,
    )


with DAG(
    dag_id="lake_maintenance_daily",
    # KST 04:30 = UTC 19:30. 마스터 수집과 차원 적재(KST 03:11~)가 끝난 뒤이고
    # 배포를 막는 시간(KST 03:05~03:35)도 지났다
    schedule="30 19 * * *",
    start_date=datetime(2026, 12, 1, tzinfo=UTC),
    catchup=False,  # 지금 상태를 정리하는 일이다. 지난 회차를 따로 돌릴 필요가 없다
    max_active_runs=1,
    tags=["maintenance"],
) as dag:
    # 관측·전이의 지난 날짜 파일을 합친다. 합치기 전 파일은 이전 스냅샷이 잡고 있어 아직 남는다
    compact = maintenance_task("compact", "lake-compact")
    # 보존 기간이 지난 스냅샷을 지운다. 그 스냅샷만 잡고 있던 파일이 여기서 지워진다.
    # 합치기가 실패해도 돈다: 세션 테이블의 옛 버전을 지우는 일은 합치기와 무관하다
    expire = maintenance_task("expire", "lake-expire", trigger_rule="all_done")
    # 어느 스냅샷에도 없는 3일 넘은 파일을 지운다 (실패한 쓰기가 남긴 것)
    remove_orphans = maintenance_task("remove_orphans", "lake-remove-orphans")

    compact >> expire >> remove_orphans
