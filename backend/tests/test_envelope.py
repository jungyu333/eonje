from typing import Any

import pytest
from django.test import Client
from django.urls import URLPattern, path
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from config.envelope import envelope

# The renderer is exercised through DRF views under the project's REST_FRAMEWORK settings. That an
# error is not put in the envelope a second time is covered by the exact bodies in test_errors.py,
# and that /healthz stays outside it by test_health.py.


class CreatedView(APIView):
    def post(self, request: Request) -> Response:
        return Response({"id": 1}, status=201)


class ListView(APIView):
    def get(self, request: Request) -> Response:
        return Response([{"id": 1}, {"id": 2}])


class EmptyDictView(APIView):
    def get(self, request: Request) -> Response:
        return Response({})


class EmptyListView(APIView):
    def get(self, request: Request) -> Response:
        return Response([])


class SameKeysView(APIView):
    def get(self, request: Request) -> Response:
        return Response({"code": "H0", "message": "text", "data": [1]})


class NoneView(APIView):
    def get(self, request: Request) -> Response:
        return Response(None)


class NoContentView(APIView):
    def delete(self, request: Request) -> Response:
        return Response(status=204)


# This module is the URLconf for every test here.
urlpatterns: list[URLPattern] = [
    path("created", CreatedView.as_view()),
    path("list", ListView.as_view()),
    path("empty-dict", EmptyDictView.as_view()),
    path("empty-list", EmptyListView.as_view()),
    path("same-keys", SameKeysView.as_view()),
    path("none", NoneView.as_view()),
    path("no-content", NoContentView.as_view()),
]

pytestmark = pytest.mark.urls(__name__)


def test_envelope_holds_only_code_message_and_data() -> None:
    # GIVEN a status, a message and data
    # WHEN the envelope is built
    body = envelope(200, "OK", {"id": "ME000001"})

    # THEN it has the three fields and nothing else
    assert body == {"code": 200, "message": "OK", "data": {"id": "ME000001"}}


def test_success_code_is_the_status_the_view_chose(client: Client) -> None:
    # GIVEN a view that answers 201
    # WHEN it is requested
    response = client.post("/created")

    # THEN code is 201, not a fixed 200
    assert response.status_code == 201
    assert response.json() == {"code": 201, "message": "OK", "data": {"id": 1}}


def test_list_data_goes_into_data_as_a_list(client: Client) -> None:
    # GIVEN a view that answers with a list
    # WHEN it is requested
    response = client.get("/list")

    # THEN the list is data, unchanged
    assert response.json() == {"code": 200, "message": "OK", "data": [{"id": 1}, {"id": 2}]}


@pytest.mark.parametrize(("url", "data"), [("/empty-dict", {}), ("/empty-list", [])])
def test_empty_data_is_still_put_in_the_envelope(client: Client, url: str, data: Any) -> None:
    # GIVEN a view that answers with an empty dict or list, which is data and not a missing body
    # WHEN it is requested
    response = client.get(url)

    # THEN the envelope holds it
    assert response.json() == {"code": 200, "message": "OK", "data": data}


def test_data_with_the_envelope_field_names_is_not_taken_for_an_envelope(client: Client) -> None:
    # GIVEN a view whose own data has the keys code, message and data
    # WHEN it is requested
    response = client.get("/same-keys")

    # THEN that data is put in the envelope like any other
    assert response.json() == {
        "code": 200,
        "message": "OK",
        "data": {"code": "H0", "message": "text", "data": [1]},
    }


def test_none_with_status_200_is_put_in_the_envelope_as_null(client: Client) -> None:
    # GIVEN a view that answers 200 with None
    # WHEN it is requested
    response = client.get("/none")

    # THEN the body is an envelope around null, not an empty body
    assert response.status_code == 200
    assert response.content != b""
    assert response.json() == {"code": 200, "message": "OK", "data": None}


def test_none_with_status_200_is_served_as_json(client: Client) -> None:
    # GIVEN a view that answers 200 with None
    # WHEN it is requested
    response = client.get("/none")

    # THEN the content type is JSON; DRF drops the header when the rendered body is empty
    assert response.headers.get("Content-Type") == "application/json"


def test_response_without_a_body_stays_empty(client: Client) -> None:
    # GIVEN a view that answers 204
    # WHEN it is requested
    response = client.delete("/no-content")

    # THEN there is no body, not an envelope around null
    assert response.status_code == 204
    assert response.content == b""
