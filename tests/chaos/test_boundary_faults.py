import os
import time
import httpx
import pytest

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


def test_rate_limiting_enforcement():
    with httpx.Client(base_url=BASE_URL, timeout=5.0) as client:
        status_codes = [client.get("/api/v1/limited/resource").status_code for _ in range(60)]

    assert 429 in status_codes, "Rate limiter failed to trigger 429 Too Many Requests"
    assert 200 in status_codes, "Initial requests in window should succeed with 200 OK"
    # 30 allowed per 2.0s window -> exactly 30 allowed, remaining 30 rejected
    assert status_codes.count(429) >= 25, f"Expected at least 25 rate-limited responses, got: {status_codes.count(429)}"


def test_malformed_json_payload_rejection(auth_headers, make_db_user):
    with httpx.Client(base_url=BASE_URL, timeout=5.0) as client:
        response = client.post(
            "/api/v1/orders/purchase",
            content=b'{"product_id": ',
            headers={"Content-Type": "application/json", **auth_headers(make_db_user())},
        )
        assert response.status_code == 422
        assert response.json()["detail"][0]["type"] == "json_invalid"


def test_missing_required_payload_fields(auth_headers, make_db_user):
    with httpx.Client(base_url=BASE_URL, timeout=5.0) as client:
        response = client.post("/api/v1/orders/purchase", json={"quantity": 1}, headers=auth_headers(make_db_user()))
        assert response.status_code == 422
        assert [err["loc"] for err in response.json()["detail"]] == [["body", "product_id"]]


def test_client_timeout_handling():
    with httpx.Client(base_url=BASE_URL, timeout=0.5) as client:
        with pytest.raises(httpx.TimeoutException):
            client.get("/api/v1/chaos/delay")
