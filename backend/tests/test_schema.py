import importlib.util
import json
import sys
from collections.abc import Callable
from typing import Any

import pytest
import yaml
from django.test import Client
from drf_spectacular import plumbing
from drf_spectacular.drainage import GENERATOR_STATS
from pytest_django import Settings

from config.schema import REASONS
from stations.codes import StatusGroup
from stations.sentences import Kind

# No DB: the schema is built from the views and serializers, never from rows.

STATIONS = "/v1/stations"
PATHS = [STATIONS, "/v1/stations/{stat_id}", "/v1/districts", "/v1/facilities"]


@pytest.fixture
def spec(client: Client) -> dict[str, Any]:
    """The document as a tool reads it: over HTTP, as JSON."""
    response = client.get("/schema", headers={"accept": "application/json"})
    assert response.status_code == 200
    document: dict[str, Any] = json.loads(response.content)
    return document


@pytest.fixture
def serve_urls(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Callable[[bool], None]:
    """Serve the addresses config/urls.py registers with debug on or off.

    The file reads DEBUG once, when it is imported. Another test module imports it during
    collection, where DEBUG is still the one in the developer's env file. So it is run again under
    its own name, and the module the other tests use stays as it is.
    """

    def serve(debug: bool) -> None:
        settings.DEBUG = debug
        found = importlib.util.find_spec("config.urls")
        assert found is not None and found.origin is not None
        name = f"urls_with_debug_{'on' if debug else 'off'}"
        spec = importlib.util.spec_from_file_location(name, found.origin)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setitem(sys.modules, name, module)
        # Changing this setting also clears Django's cached URL resolver, here and on restore
        settings.ROOT_URLCONF = name

    return serve


def _body_schema(spec: dict[str, Any], path: str, status: str) -> dict[str, Any]:
    """The schema of the only body GET on this path declares for the status."""
    content = spec["paths"][path]["get"]["responses"][status]["content"]
    assert set(content) == {"application/json"}
    schema: dict[str, Any] = content["application/json"]["schema"]
    return schema


def _enum(spec: dict[str, Any], component: str) -> list[str]:
    values: list[str] = spec["components"]["schemas"][component]["enum"]
    return sorted(values)


def _list_parameters(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    parameters: list[dict[str, Any]] = spec["paths"][STATIONS]["get"]["parameters"]
    return {parameter["name"]: parameter for parameter in parameters}


# --- GET /schema ---


def test_schema_is_a_bare_openapi_document_in_yaml_by_default(client: Client) -> None:
    # GIVEN a request that names no format
    # WHEN the schema is requested
    response = client.get("/schema")

    # THEN it answers 200 with a YAML document that is not put in the code/message/data envelope
    assert response.status_code == 200
    assert response["Content-Type"].split(";")[0] == "application/vnd.oai.openapi"
    with pytest.raises(json.JSONDecodeError):
        json.loads(response.content)
    document = yaml.safe_load(response.content)
    assert {"openapi", "paths"} <= set(document)
    assert not {"code", "message", "data"} & set(document)


def test_schema_is_a_bare_openapi_document_in_json_when_json_is_accepted(client: Client) -> None:
    # GIVEN a request that accepts application/json
    # WHEN the schema is requested
    response = client.get("/schema", headers={"accept": "application/json"})

    # THEN it answers 200 with a JSON document that is not put in the envelope either
    assert response.status_code == 200
    assert response["Content-Type"].split(";")[0] == "application/json"
    document = json.loads(response.content)
    assert {"openapi", "paths"} <= set(document)
    assert not {"code", "message", "data"} & set(document)


@pytest.mark.parametrize("method", ["POST", "OPTIONS"])
def test_schema_answers_405_to_other_methods(client: Client, method: str) -> None:
    # GIVEN the schema endpoint, which is read-only
    # WHEN it is requested with a method other than GET and HEAD
    response = client.generic(method, "/schema")

    # THEN the method is not allowed
    assert response.status_code == 405


def test_schema_is_generated_without_warnings_or_errors(
    client: Client, capsys: pytest.CaptureFixture[str]
) -> None:
    # GIVEN no cached enum names: the package checks ENUM_NAME_OVERRIDES once per process, so an
    # earlier test would have used up its warning
    plumbing._load_enum_name_overrides.cache_clear()

    # WHEN the schema is generated
    response = client.get("/schema")

    # THEN the generator printed nothing and counted nothing (the count also covers silenced ones)
    assert response.status_code == 200
    assert capsys.readouterr().err == ""
    assert not GENERATOR_STATS


def test_schema_answers_200_when_the_version_parameter_holds_a_line_break(client: Client) -> None:
    # GIVEN a version value that may not stand in a response header
    # WHEN the schema is requested with it
    response = client.get("/schema?version=%0a")

    # THEN it answers as usual: the value never reaches a header
    assert response.status_code == 200


def test_schema_file_name_does_not_take_the_version_parameter(client: Client) -> None:
    # GIVEN the file name the schema has without a version
    plain = client.get("/schema")["Content-Disposition"]
    assert "filename=" in plain

    # WHEN the schema is requested with a version
    response = client.get("/schema?version=2")

    # THEN the file name is the same
    assert response["Content-Disposition"] == plain


@pytest.mark.parametrize("query", ["version=2", "lang=ko"])
def test_schema_body_is_the_same_with_a_parameter_the_package_reads(
    client: Client, query: str
) -> None:
    # GIVEN the document without parameters
    plain = client.get("/schema")
    assert plain.status_code == 200

    # WHEN the schema is requested with a parameter the package's own view would read
    response = client.get(f"/schema?{query}")

    # THEN the document is the same, byte for byte
    assert response.status_code == 200
    assert response.content == plain.content


# --- GET /docs ---


def test_docs_is_an_html_page_when_debug_is_on(
    client: Client, serve_urls: Callable[[bool], None]
) -> None:
    # GIVEN the addresses registered with debug on
    serve_urls(True)

    # WHEN the Swagger page is requested
    response = client.get("/docs")

    # THEN it answers 200 with HTML
    assert response.status_code == 200
    assert response["Content-Type"].split(";")[0] == "text/html"


def test_docs_reads_our_schema_with_a_pinned_swagger_version(
    client: Client, serve_urls: Callable[[bool], None]
) -> None:
    # GIVEN the addresses registered with debug on
    serve_urls(True)

    # WHEN the Swagger page is requested
    body = client.get("/docs").content.decode()

    # THEN it reads /schema, and its scripts are version 5, not whatever is the latest that day
    assert '"/schema"' in body
    assert "swagger-ui-dist@5" in body
    assert "@latest" not in body


def test_docs_answers_404_not_found_when_debug_is_off(
    client: Client, serve_urls: Callable[[bool], None]
) -> None:
    # GIVEN the addresses registered with debug off, as in production
    serve_urls(False)

    # WHEN the Swagger page is requested
    response = client.get("/docs")

    # THEN the address is unknown: the same enveloped not_found as any other unknown address
    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "Not found.",
        "data": {"reason": "not_found"},
    }


def test_docs_is_not_a_path_of_the_schema(
    client: Client, serve_urls: Callable[[bool], None]
) -> None:
    # GIVEN the addresses registered with debug on, the only case where /docs exists
    serve_urls(True)
    assert client.get("/docs").status_code == 200

    # WHEN the schema is generated
    response = client.get("/schema", headers={"accept": "application/json"})

    # THEN its paths are still the four /v1 paths
    assert set(json.loads(response.content)["paths"]) == set(PATHS)


# --- Paths and responses ---


def test_schema_lists_only_the_four_v1_paths(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN its paths are read
    paths = set(spec["paths"])

    # THEN they are the four /v1 paths: neither /schema itself nor /healthz is there
    assert paths == set(PATHS)


@pytest.mark.parametrize("path", PATHS)
def test_success_response_requires_code_message_and_data(spec: dict[str, Any], path: str) -> None:
    # GIVEN the generated document
    # WHEN the 200 response of a path is read
    schema = _body_schema(spec, path, "200")

    # THEN it is an object of exactly the three envelope fields, all required, and code is only 200
    assert schema["type"] == "object"
    assert set(schema["properties"]) == {"code", "message", "data"}
    assert sorted(schema["required"]) == ["code", "data", "message"]
    assert schema["properties"]["code"]["enum"] == [200]


@pytest.mark.parametrize("status", ["4XX", "5XX"])
@pytest.mark.parametrize("path", PATHS)
def test_error_responses_point_to_the_error_schema(
    spec: dict[str, Any], path: str, status: str
) -> None:
    # GIVEN the generated document
    # WHEN an error response of a path is read
    schema = _body_schema(spec, path, status)

    # THEN it points to Error, and Error is defined
    assert schema == {"$ref": "#/components/schemas/Error"}
    assert "Error" in spec["components"]["schemas"]


# --- Fixed values ---


def test_error_reason_lists_every_reason(spec: dict[str, Any]) -> None:
    # GIVEN the reasons the API may answer with
    # WHEN the ErrorReason schema is read
    # THEN it lists exactly those
    assert _enum(spec, "ErrorReason") == sorted(REASONS)


def test_sentence_kind_lists_every_kind(spec: dict[str, Any]) -> None:
    # GIVEN the kinds a sentence can have
    # WHEN the SentenceKind schema is read
    # THEN it lists exactly those
    assert _enum(spec, "SentenceKind") == sorted(kind.value for kind in Kind)


def test_restriction_kind_lists_the_six_kinds(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the RestrictionKind schema is read
    # THEN it lists the six kinds the web app branches on, and no null: that is on the field
    assert _enum(spec, "RestrictionKind") == [
        "facility",
        "other",
        "outsiders",
        "residents",
        "staff",
        "vehicles",
    ]


def test_status_group_lists_every_group(spec: dict[str, Any]) -> None:
    # GIVEN the groups a status code can belong to
    # WHEN the StatusGroup schema is read
    # THEN it lists exactly those
    assert _enum(spec, "StatusGroup") == sorted(group.value for group in StatusGroup)


def test_charger_speed_is_fast_or_slow(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the ChargerSpeed schema is read
    # THEN it lists fast and slow, and no null: an unknown speed is declared on the field
    assert _enum(spec, "ChargerSpeed") == ["fast", "slow"]


# --- The restriction of the station detail ---


def test_restriction_of_the_detail_is_always_there_and_can_be_null(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the restriction field of the station detail is read
    detail = spec["components"]["schemas"]["StationDetail"]

    # THEN the key is required, and its value is a Restriction or null
    assert "restriction" in detail["required"]
    assert detail["properties"]["restriction"] == {
        "oneOf": [{"$ref": "#/components/schemas/Restriction"}, {"type": "null"}]
    }


def test_restriction_requires_its_kind_and_text(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the Restriction schema is read
    restriction = spec["components"]["schemas"]["Restriction"]

    # THEN it has the two fields, both required and neither of them null
    assert restriction["properties"] == {
        "kind": {"$ref": "#/components/schemas/RestrictionKind"},
        "text": {"type": "string"},
    }
    assert sorted(restriction["required"]) == ["kind", "text"]


# --- Query parameters of the station list ---


def test_station_list_has_seven_query_parameters(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the parameters of the station list are read
    parameters = _list_parameters(spec)

    # THEN they are the seven the list reads, all in the query
    assert set(parameters) == {
        "sigungu_code",
        "facility",
        "speed",
        "restricted",
        "q",
        "page",
        "page_size",
    }
    assert {parameter["in"] for parameter in parameters.values()} == {"query"}


def test_restricted_parameter_is_a_boolean(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the restricted parameter of the station list is read
    parameter = _list_parameters(spec)["restricted"]

    # THEN it is a boolean, not the string the package falls back to for a field it does not know
    assert parameter["schema"]["type"] == "boolean"


def test_speed_parameter_is_fast_or_slow(spec: dict[str, Any]) -> None:
    # GIVEN the generated document
    # WHEN the speed parameter of the station list is read
    parameter = _list_parameters(spec)["speed"]

    # THEN it takes fast and slow only
    assert sorted(parameter["schema"]["enum"]) == ["fast", "slow"]
