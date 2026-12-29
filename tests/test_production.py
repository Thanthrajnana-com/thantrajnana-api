import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.main import app
from fastapi.testclient import TestClient

GOOD = {
    "environment": "production",
    "secret_key": "k" * 64,
    "database_url": "postgresql+psycopg://user:password@db/app",
}


def test_production_never_seeds_demo_data():
    assert not Settings(**GOOD, seed_demo_data=True).demo_data_enabled


@pytest.mark.parametrize(
    "bad",
    [
        {"secret_key": "change-this-secret-before-production"},
        {"secret_key": "replace-with-a-long-random-secret-in-production"},
        {"secret_key": "short"},
        {"database_url": "sqlite:///./thantrajnana.db"},
    ],
)
def test_production_refuses_unsafe_settings(bad):
    with pytest.raises(ValidationError):
        Settings(**{**GOOD, **bad})


def test_compiling_needs_a_login():
    response = TestClient(app).post(
        "/api/v1/studio/toolchain/compile", json={"board_id": "arduino-uno", "code": "void setup(){} void loop(){}"}
    )
    assert response.status_code in (401, 403)
