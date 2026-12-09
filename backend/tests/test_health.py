from django.test import Client


def test_get_healthz_returns_200_with_status_ok(client: Client) -> None:
    # GIVEN the health endpoint
    # WHEN it is requested with GET
    response = client.get("/healthz")

    # THEN it answers 200 with {"status": "ok"}
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_post_healthz_returns_405(client: Client) -> None:
    # GIVEN the health endpoint, which accepts GET only
    # WHEN it is requested with POST
    response = client.post("/healthz")

    # THEN the method is not allowed
    assert response.status_code == 405


def test_healthz_with_trailing_slash_returns_404(client: Client) -> None:
    # GIVEN the health route is defined without a trailing slash
    # WHEN the path with a trailing slash is requested
    response = client.get("/healthz/")

    # THEN no route matches
    assert response.status_code == 404


def test_get_healthz_with_host_127_0_0_1_returns_200(client: Client) -> None:
    # GIVEN the real settings, which always allow 127.0.0.1
    # WHEN the health endpoint is requested with Host 127.0.0.1
    response = client.get("/healthz", HTTP_HOST="127.0.0.1")

    # THEN the host is accepted
    assert response.status_code == 200


def test_get_healthz_with_host_127_0_0_1_and_port_returns_200(client: Client) -> None:
    # GIVEN the real settings, which always allow 127.0.0.1
    # WHEN the health endpoint is requested with the Host the compose health check sends
    response = client.get("/healthz", HTTP_HOST="127.0.0.1:8000")

    # THEN the port is ignored and the host is accepted
    assert response.status_code == 200


def test_get_healthz_with_disallowed_host_returns_400(client: Client) -> None:
    # GIVEN a host that is not in ALLOWED_HOSTS
    # WHEN the health endpoint is requested with that Host
    response = client.get("/healthz", HTTP_HOST="evil.example")

    # THEN the request is rejected as a bad request
    assert response.status_code == 400
