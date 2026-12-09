"""mart 스키마를 만든다. migrate보다 먼저 돌린다."""

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection


class Command(BaseCommand):
    help = "Create the mart schema if it does not exist. Run before migrate."

    def handle(self, *args: Any, **options: Any) -> None:
        schema = connection.ops.quote_name(settings.MART_SCHEMA)
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        self.stdout.write(f"schema ready: {settings.MART_SCHEMA}")
