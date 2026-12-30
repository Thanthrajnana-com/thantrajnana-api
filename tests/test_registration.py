import os
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./thantrajnana_test.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-characters"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.phone import normalise_mobile  # noqa: E402
from app.db.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402

TEST_DB = Path("thantrajnana_test.db")
API = "/api/v1"
_counter = iter(range(1, 10_000))


@pytest.fixture(scope="module")
def client():
    engine.dispose()
    Base.metadata.drop_all(engine)
    engine.dispose()
    TEST_DB.unlink(missing_ok=True)
    with TestClient(app) as test_client:
        yield test_client
    engine.dispose()
    TEST_DB.unlink(missing_ok=True)


def register(client, **changes):
    body = {"first_name": "New", "last_name": "Pupil", "email": f"new.pupil{next(_counter)}@example.com", "password": "a-long-password"}
    return client.post(f"{API}/auth/register", json=body | changes)


def saved_phone(email):
    with SessionLocal() as db:
        return db.scalar(select(User.phone).where(User.email == email))


@pytest.mark.parametrize("typed", ["9876543210", "98765 43210", "98765-43210", "09876543210", "919876543210", "+91 98765 43210", "+91 (98765) 43210"])
def test_an_indian_number_is_saved_the_same_way_however_it_is_typed(typed):
    assert normalise_mobile(typed) == "+919876543210"


def test_a_ten_digit_number_that_starts_with_91_is_not_cut_short():
    assert normalise_mobile("9198765432") == "+919198765432"


def test_a_number_from_another_country_needs_its_country_code():
    assert normalise_mobile("+971 50 123 4567") == "+971501234567"
    with pytest.raises(ValueError):
        normalise_mobile("501234567")


@pytest.mark.parametrize("typed", ["", "   ", "12345", "987654321", "98765432101", "5876543210", "+91 12345 67890", "98765abcde", "+", "९८७६५४३२१०"])
def test_anything_else_is_refused(typed):
    with pytest.raises(ValueError):
        normalise_mobile(typed)


def test_registering_needs_a_mobile_number(client):
    for changes in ({}, {"phone": None}, {"phone": ""}, {"phone": "12345"}):
        response = register(client, **changes)
        assert response.status_code == 422, response.text
        assert [error["field"] for error in response.json()["errors"]] == ["body.phone"]


def test_registering_with_a_mobile_number_saves_it(client):
    response = register(client, email="with.phone@example.com", phone="98765 43210")
    assert response.status_code == 201, response.text
    assert saved_phone("with.phone@example.com") == "+919876543210"


def test_the_same_number_typed_differently_is_already_registered(client):
    assert register(client, phone="9812345678").status_code == 201
    response = register(client, phone="+91 98123 45678")
    assert response.status_code == 400
    assert response.json()["detail"] == "Mobile number is already registered"


def test_a_number_saved_before_this_rule_still_counts_as_registered(client):
    assert register(client, email="older@example.com", phone="9822222222").status_code == 201
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == "older@example.com")).phone = "9822222222"
        db.commit()
    assert register(client, phone="+919822222222").status_code == 400


def test_an_account_without_a_number_can_still_log_in(client):
    assert saved_phone("student@thantrajnana.com") is None
    response = client.post(f"{API}/auth/login", json={"email": "student@thantrajnana.com", "password": "Student@123"})
    assert response.status_code == 200, response.text
