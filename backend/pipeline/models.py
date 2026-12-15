"""파이프라인 테이블. eonje(SQLAlchemy·Alembic)가 만들고 쓰며, backend는 읽기만 한다.

테이블의 정의는 eonje/storage/postgres/models.py에 있다. 여기에는 조회 API가 읽는 컬럼만 적는다.
그쪽에서 컬럼 이름이나 타입이 바뀌면 이 파일을 손으로 맞춘다 (서로 import하지 않는다).
managed = False라 Django는 이 테이블을 만들지도 고치지도 않는다. 스키마는 public이고,
접속의 search_path(mart, public)로 찾는다 (design.md 9장).
"""

from django.db import models


class ChargerState(models.Model):
    """충전기별로 마지막에 보고된 상태. 변환(derive_transitions)이 10분마다 갱신한다.

    observed_at은 그 충전기가 마지막으로 보고된 시각이다. 같은 상태가 다시 보고돼도 갱신된다.
    전국의 충전기가 들어 있다: 서빙하는 충전기는 mart.charger에서 고르고 여기서는 키로 읽는다.
    """

    pk = models.CompositePrimaryKey("stat_id", "charger_id")
    stat_id = models.TextField(db_collation="C")
    charger_id = models.TextField(db_collation="C")
    status_code = models.TextField(null=True)
    observed_at = models.DateTimeField()

    class Meta:
        managed = False
        db_table = "charger_state"

    def __str__(self) -> str:
        return f"{self.stat_id}/{self.charger_id}"
