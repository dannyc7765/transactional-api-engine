import os
import httpx
import pytest

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")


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
