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
