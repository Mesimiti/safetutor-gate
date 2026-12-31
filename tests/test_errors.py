from fastapi.testclient import TestClient

from safetutor_gate.main import create_app


def test_extra_field_name_canary_not_in_422_body() -> None:
    client = TestClient(create_app())
    canary = "CANARY_EXTRA_KEY_847291"
    payload = {
        "request_id": "req-1",
        "attempt_id": "att-1",
        "learner_id": "learner-1",
        "skill_id": "skill-1",
        "graph_version": "v1",
        "prompt": "Factor x^2 - 9",
        canary: "ignored-value",
    }

    response = client.post("/tutor-step", json=payload)

    assert response.status_code == 422
    assert canary not in response.text
