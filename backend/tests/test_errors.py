import logging
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.test import Client
from django.urls import URLPattern, path
from rest_framework import exceptions, serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

import config.urls
from config.errors import error_body

# Text that only appears inside the exceptions raised below. It must never reach a response.
SECRET = "secret-detail-7f3a"


class Boom(Exception):
    pass


class _ItemSerializer(serializers.Serializer[Any]):
    name = serializers.CharField()
    count = serializers.IntegerField()


class _CrossFieldSerializer(serializers.Serializer[Any]):
    start = serializers.IntegerField()
    end = serializers.IntegerField()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["start"] > attrs["end"]:
            raise serializers.ValidationError("start must not be after end")
        return attrs


class OkView(APIView):
    def get(self, request: Request) -> Response:
        return Response({"ok": True})


class NotFoundView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.NotFound()


class CustomNotFoundView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.NotFound("Station not found.", code="station_not_found")


class DjangoHttp404View(APIView):
    def get(self, request: Request) -> Response:
        raise Http404(f"No Station matches the given query. {SECRET}")


class DjangoPermissionDeniedView(APIView):
    def get(self, request: Request) -> Response:
        raise PermissionDenied(SECRET)


class DictPermissionDeniedView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.PermissionDenied({"reason": SECRET})


class ListNotFoundView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.NotFound([SECRET, "second"])


class StringPermissionDeniedView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.PermissionDenied("Only operators may see this station.")


class ThrottledView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.Throttled(wait=30)


class FieldValidationView(APIView):
    def get(self, request: Request) -> Response:
        serializer = _ItemSerializer(data={"count": "not-a-number"})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class RaisedNonFieldValidationView(APIView):
    def get(self, request: Request) -> Response:
        raise exceptions.ValidationError("start must not be after end")


class SerializerNonFieldValidationView(APIView):
    def get(self, request: Request) -> Response:
        serializer = _CrossFieldSerializer(data={"start": 5, "end": 1})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class UnhandledView(APIView):
    def get(self, request: Request) -> Response:
        raise Boom(SECRET)


def plain_unhandled(request: HttpRequest) -> HttpResponse:
    raise Boom(SECRET)


def plain_permission_denied(request: HttpRequest) -> HttpResponse:
    raise PermissionDenied(SECRET)


# This module is the URLconf for every test here. The error handlers are the ones config.urls wires.
urlpatterns: list[URLPattern] = [
    path("drf/ok", OkView.as_view()),
    path("drf/not-found", NotFoundView.as_view()),
    path("drf/custom-not-found", CustomNotFoundView.as_view()),
    path("drf/http404", DjangoHttp404View.as_view()),
    path("drf/permission-denied", DjangoPermissionDeniedView.as_view()),
    path("drf/dict-permission-denied", DictPermissionDeniedView.as_view()),
    path("drf/list-not-found", ListNotFoundView.as_view()),
    path("drf/string-permission-denied", StringPermissionDeniedView.as_view()),
    path("drf/throttled", ThrottledView.as_view()),
    path("drf/field-invalid", FieldValidationView.as_view()),
    path("drf/non-field-invalid", RaisedNonFieldValidationView.as_view()),
    path("drf/serializer-non-field-invalid", SerializerNonFieldValidationView.as_view()),
    path("drf/unhandled", UnhandledView.as_view()),
    path("plain/unhandled", plain_unhandled),
    path("plain/permission-denied", plain_permission_denied),
]
handler400 = config.urls.handler400
handler403 = config.urls.handler403
handler404 = config.urls.handler404
handler500 = config.urls.handler500

pytestmark = pytest.mark.urls(__name__)

# (method, path, extra request kwargs) for every error response, validation errors included
VALIDATION_ERRORS: list[tuple[str, str, dict[str, str]]] = [
    ("get", "/drf/field-invalid", {}),
    ("get", "/drf/non-field-invalid", {}),
    ("get", "/drf/serializer-non-field-invalid", {}),
]
OTHER_ERRORS: list[tuple[str, str, dict[str, str]]] = [
    ("get", "/drf/not-found", {}),
    ("get", "/drf/custom-not-found", {}),
    ("get", "/drf/http404", {}),
    ("get", "/drf/permission-denied", {}),
    ("get", "/drf/dict-permission-denied", {}),
    ("get", "/drf/list-not-found", {}),
    ("get", "/drf/string-permission-denied", {}),
    ("post", "/drf/ok", {}),
    ("get", "/drf/throttled", {}),
    ("get", "/drf/unhandled", {}),
    ("get", "/no-such-path", {}),
    ("get", "/plain/unhandled", {}),
    ("get", "/plain/permission-denied", {}),
    ("get", "/drf/ok", {"HTTP_HOST": "evil.example"}),
]


@pytest.fixture
def api() -> Client:
    """A client that returns the 500 response instead of re-raising the view's exception."""
    return Client(raise_request_exception=False)


# --- DRF views ---


def test_drf_view_returns_200_json_under_current_settings(api: Client) -> None:
    # GIVEN a DRF view that returns data, under the project's REST_FRAMEWORK settings
    # WHEN it is requested
    response = api.get("/drf/ok")

    # THEN it answers 200 with JSON, the view's data inside the envelope
    assert response.status_code == 200
    assert response["Content-Type"] == "application/json"
    assert response.json() == {"code": 200, "message": "OK", "data": {"ok": True}}


def test_drf_not_found_returns_404_with_reason_not_found(api: Client) -> None:
    # GIVEN a DRF view that raises NotFound
    # WHEN it is requested
    response = api.get("/drf/not-found")

    # THEN it answers 404 with reason not_found
    assert response.status_code == 404
    assert response.json()["data"]["reason"] == "not_found"


def test_drf_not_found_with_explicit_code_returns_it_as_reason_with_the_message(
    api: Client,
) -> None:
    # GIVEN a DRF view that raises NotFound with its own message and code
    # WHEN it is requested
    response = api.get("/drf/custom-not-found")

    # THEN that code is the reason, that message is the message, and code is the status
    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "Station not found.",
        "data": {"reason": "station_not_found"},
    }


def test_drf_django_http404_returns_fixed_not_found_message(api: Client) -> None:
    # GIVEN a DRF view that raises Django's Http404 with a message naming a model
    # WHEN it is requested
    response = api.get("/drf/http404")

    # THEN it answers 404 with reason not_found and the fixed message, not the exception's
    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "Not found.",
        "data": {"reason": "not_found"},
    }
    assert SECRET not in response.content.decode()


def test_drf_django_permission_denied_returns_403_with_fixed_message(api: Client) -> None:
    # GIVEN a DRF view that raises Django's PermissionDenied with a message
    # WHEN it is requested
    response = api.get("/drf/permission-denied")

    # THEN it answers 403 with reason permission_denied and the fixed message
    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "Permission denied.",
        "data": {"reason": "permission_denied"},
    }
    assert SECRET not in response.content.decode()


def test_drf_permission_denied_with_dict_detail_returns_its_default_message(api: Client) -> None:
    # GIVEN a DRF view that raises PermissionDenied with a dict as its detail
    # WHEN it is requested
    response = api.get("/drf/dict-permission-denied")

    # THEN the message is PermissionDenied's default sentence, not the dict's representation
    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": str(exceptions.PermissionDenied.default_detail),
        "data": {"reason": "permission_denied"},
    }
    body = response.content.decode()
    assert SECRET not in body
    assert "ErrorDetail" not in body
    assert "{" not in response.json()["message"]


def test_drf_exception_with_list_detail_returns_its_default_message(api: Client) -> None:
    # GIVEN a DRF view that raises NotFound with a list as its detail
    # WHEN it is requested
    response = api.get("/drf/list-not-found")

    # THEN the message is NotFound's default sentence, not the list's representation
    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": str(exceptions.NotFound.default_detail),
        "data": {"reason": "not_found"},
    }
    body = response.content.decode()
    assert SECRET not in body
    assert "ErrorDetail" not in body
    assert "[" not in response.json()["message"]


def test_drf_exception_with_string_detail_returns_that_string_as_message(api: Client) -> None:
    # GIVEN a DRF view that raises PermissionDenied with a string as its detail
    # WHEN it is requested
    response = api.get("/drf/string-permission-denied")

    # THEN that string is the message as given
    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "Only operators may see this station.",
        "data": {"reason": "permission_denied"},
    }


def test_drf_disallowed_method_returns_405_with_reason_method_not_allowed(api: Client) -> None:
    # GIVEN a DRF view that only defines GET
    # WHEN it is requested with POST
    response = api.post("/drf/ok")

    # THEN it answers 405 with reason method_not_allowed
    assert response.status_code == 405
    assert response.json()["data"]["reason"] == "method_not_allowed"


def test_drf_throttled_returns_429_with_reason_throttled_and_retry_after(api: Client) -> None:
    # GIVEN a DRF view that raises Throttled(wait=30)
    # WHEN it is requested
    response = api.get("/drf/throttled")

    # THEN it answers 429 with reason throttled and keeps the Retry-After header
    assert response.status_code == 429
    assert response.json()["data"]["reason"] == "throttled"
    assert response["Retry-After"] == "30"


def test_drf_field_validation_error_returns_400_with_errors_per_field(api: Client) -> None:
    # GIVEN a DRF view whose serializer gets a missing name and a non-integer count
    # WHEN it is requested
    response = api.get("/drf/field-invalid")

    # THEN it answers 400 with reason invalid and a list of messages per field name
    assert response.status_code == 400
    data = response.json()["data"]
    assert data["reason"] == "invalid"
    assert set(data["fields"]) == {"name", "count"}
    for messages in data["fields"].values():
        assert isinstance(messages, list)
        assert messages
        assert all(isinstance(message, str) for message in messages)


@pytest.mark.parametrize("url", ["/drf/non-field-invalid", "/drf/serializer-non-field-invalid"])
def test_drf_non_field_validation_error_is_under_non_field_errors(api: Client, url: str) -> None:
    # GIVEN a DRF view that fails validation not tied to any field
    # WHEN it is requested
    response = api.get(url)

    # THEN the message sits under data.fields.non_field_errors
    assert response.status_code == 400
    data = response.json()["data"]
    assert data["reason"] == "invalid"
    assert data["fields"] == {"non_field_errors": ["start must not be after end"]}


def test_drf_unhandled_exception_returns_500_without_exception_message(api: Client) -> None:
    # GIVEN a DRF view that raises an exception DRF does not know
    # WHEN it is requested
    response = api.get("/drf/unhandled")

    # THEN it answers 500 with reason server_error and the message appears nowhere in the response
    assert response.status_code == 500
    assert response.json()["data"]["reason"] == "server_error"
    assert SECRET not in response.content.decode()
    assert all(SECRET not in value for value in response.headers.values())


def test_drf_unhandled_exception_is_logged_to_django_request_with_exc_info(
    api: Client, caplog: pytest.LogCaptureFixture
) -> None:
    # GIVEN a DRF view that raises an exception DRF does not know
    caplog.set_level(logging.ERROR, logger="django.request")

    # WHEN it is requested
    api.get("/drf/unhandled")

    # THEN django.request logs it at ERROR with the exception attached
    records = [
        r for r in caplog.records if r.name == "django.request" and r.levelno == logging.ERROR
    ]
    assert len(records) == 1
    exc_info = records[0].exc_info
    assert exc_info is not None
    assert isinstance(exc_info[1], Boom)


# --- Outside DRF ---


def test_unknown_path_returns_404_json_with_reason_not_found(api: Client) -> None:
    # GIVEN a path no route matches
    # WHEN it is requested
    response = api.get("/no-such-path")

    # THEN it answers 404 JSON with reason not_found
    assert response.status_code == 404
    assert response["Content-Type"] == "application/json"
    assert response.json()["data"]["reason"] == "not_found"


def test_plain_view_unhandled_exception_returns_500_json_without_message(api: Client) -> None:
    # GIVEN a plain Django view that raises
    # WHEN it is requested
    response = api.get("/plain/unhandled")

    # THEN it answers 500 JSON with reason server_error and without the exception's message
    assert response.status_code == 500
    assert response["Content-Type"] == "application/json"
    assert response.json()["data"]["reason"] == "server_error"
    assert SECRET not in response.content.decode()


def test_plain_view_permission_denied_returns_403_json(api: Client) -> None:
    # GIVEN a plain Django view that raises PermissionDenied
    # WHEN it is requested
    response = api.get("/plain/permission-denied")

    # THEN it answers 403 JSON with reason permission_denied
    assert response.status_code == 403
    assert response["Content-Type"] == "application/json"
    assert response.json()["data"]["reason"] == "permission_denied"


def test_disallowed_host_returns_400_json_with_reason_bad_request(api: Client) -> None:
    # GIVEN a Host that is not in ALLOWED_HOSTS
    # WHEN a route is requested with that Host
    response = api.get("/drf/ok", HTTP_HOST="evil.example")

    # THEN it answers 400 JSON with reason bad_request
    assert response.status_code == 400
    assert response["Content-Type"] == "application/json"
    assert response.json()["data"]["reason"] == "bad_request"


# --- Shape ---


@pytest.mark.parametrize(("method", "url", "extra"), VALIDATION_ERRORS + OTHER_ERRORS)
def test_every_error_response_has_only_code_message_and_data_with_a_string_reason(
    api: Client, method: str, url: str, extra: dict[str, str]
) -> None:
    # GIVEN a request that ends in an error
    # WHEN it is sent
    response = getattr(api, method)(url, **extra)

    # THEN the top-level keys are code, message and data, and data holds a reason
    assert response.status_code >= 400
    body = response.json()
    assert set(body) == {"code", "message", "data"}
    assert isinstance(body["message"], str)
    assert body["message"]
    assert isinstance(body["data"]["reason"], str)
    assert body["data"]["reason"]


@pytest.mark.parametrize(("method", "url", "extra"), VALIDATION_ERRORS + OTHER_ERRORS)
def test_every_error_response_code_is_its_http_status_as_a_number(
    api: Client, method: str, url: str, extra: dict[str, str]
) -> None:
    # GIVEN a request that ends in an error
    # WHEN it is sent
    response = getattr(api, method)(url, **extra)

    # THEN code is the number the response has as its status
    assert response.status_code >= 400
    code = response.json()["code"]
    assert isinstance(code, int)
    assert code == response.status_code


@pytest.mark.parametrize(("method", "url", "extra"), OTHER_ERRORS)
def test_non_validation_error_data_holds_only_reason(
    api: Client, method: str, url: str, extra: dict[str, str]
) -> None:
    # GIVEN a request that ends in an error other than a validation failure
    # WHEN it is sent
    response = getattr(api, method)(url, **extra)

    # THEN data has no key but reason
    assert response.status_code >= 400
    assert set(response.json()["data"]) == {"reason"}


@pytest.mark.parametrize(("method", "url", "extra"), VALIDATION_ERRORS)
def test_validation_error_data_holds_reason_and_fields(
    api: Client, method: str, url: str, extra: dict[str, str]
) -> None:
    # GIVEN a request that fails validation
    # WHEN it is sent
    response = getattr(api, method)(url, **extra)

    # THEN data holds fields beside reason
    assert response.status_code == 400
    assert set(response.json()["data"]) == {"reason", "fields"}


def test_error_body_without_fields_has_no_fields_key() -> None:
    # GIVEN a status, a reason and a message only
    # WHEN the body is built
    body = error_body(404, "not_found", "Not found.")

    # THEN data holds the reason and no fields key
    assert body == {"code": 404, "message": "Not found.", "data": {"reason": "not_found"}}


def test_error_body_with_fields_puts_them_in_data() -> None:
    # GIVEN the errors of one field
    fields = {"page": ["A valid integer is required."]}

    # WHEN the body is built with them
    body = error_body(400, "invalid", "Invalid input.", fields=fields)

    # THEN they sit in data beside the reason, not at the top level
    assert body == {
        "code": 400,
        "message": "Invalid input.",
        "data": {"reason": "invalid", "fields": {"page": ["A valid integer is required."]}},
    }
