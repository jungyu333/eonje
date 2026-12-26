from pathlib import Path

from django.core.management import call_command

# No DB: the schema is built from the views and serializers, never from rows.

SCHEMA_FILE = Path(__file__).resolve().parents[1] / "schema.yaml"


def test_committed_schema_file_is_what_the_code_generates_now(tmp_path: Path) -> None:
    # GIVEN the schema file in the repository
    committed = SCHEMA_FILE.read_text(encoding="utf-8")

    # WHEN the schema is generated again with the options of `make backend-schema`
    generated = tmp_path / "schema.yaml"
    call_command("spectacular", validate=True, fail_on_warn=True, file=str(generated))

    # THEN it is the same text: an API change comes with its schema file
    assert generated.read_text(encoding="utf-8") == committed, (
        "backend/schema.yaml is out of date: run `make backend-schema` and commit the file"
    )
