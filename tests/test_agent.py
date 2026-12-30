"""Device Agent plane: pairing, WebSocket channel, device sync, job routing."""

import os
import uuid
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./thantrajnana_agent_test.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-characters"

from fastapi.testclient import TestClient  # noqa: E402

from app.agent import protocol  # noqa: E402
from app.main import app  # noqa: E402


TEST_DB = Path("thantrajnana_agent_test.db")
P = "/api/v1"


def register(client: TestClient) -> dict[str, str]:
    email = f"agent-{uuid.uuid4().hex[:10]}@example.com"
    response = client.post(
        f"{P}/auth/register",
        json={
            "first_name": "Agent",
            "last_name": "Tester",
            "email": email,
            "phone": f"9{uuid.uuid4().int % 10**9:09d}",
            "password": "TestPassw0rd!",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def pair_agent(client: TestClient, headers: dict[str, str]) -> tuple[str, str]:
    """Run the full pairing handshake and return (agent_id, agent_token)."""
    response = client.post(
        f"{P}/agent/pairing/request",
        json={"name": "Test Agent", "platform": "darwin", "arch": "arm64", "agent_version": "1.0.0"},
    )
    assert response.status_code == 201, response.text
    pairing = response.json()

    claim = client.post(
        f"{P}/agent/pairing/claim", json={"code": pairing["pairing_code"]}, headers=headers
    )
    assert claim.status_code == 200, claim.text

    poll = client.post(
        f"{P}/agent/pairing/poll",
        json={"agent_id": pairing["agent_id"], "poll_secret": pairing["poll_secret"]},
    )
    assert poll.status_code == 200, poll.text
    body = poll.json()
    assert body["status"] == "PAIRED"
    return pairing["agent_id"], body["agent_token"]


def test_pairing_requires_auth_and_is_single_use():
    if TEST_DB.exists():
        TEST_DB.unlink()

    with TestClient(app) as client:
        headers = register(client)
        response = client.post(
            f"{P}/agent/pairing/request",
            json={"name": "Test Agent", "platform": "darwin", "arch": "arm64"},
        )
        pairing = response.json()
        code = pairing["pairing_code"]

        # An unclaimed code yields no credentials.
        poll = client.post(
            f"{P}/agent/pairing/poll",
            json={"agent_id": pairing["agent_id"], "poll_secret": pairing["poll_secret"]},
        )
        assert poll.json()["status"] == "PENDING"
        assert poll.json()["agent_token"] is None

        # Knowing the code is not enough; the poll secret is what authorises.
        bad = client.post(
            f"{P}/agent/pairing/poll",
            json={"agent_id": pairing["agent_id"], "poll_secret": "not-the-secret"},
        )
        assert bad.status_code == 403

        assert client.post(f"{P}/agent/pairing/claim", json={"code": code}).status_code == 401

        # Users type codes without the dash and in lower case.
        typed = code.replace("-", "").lower()
        assert client.post(f"{P}/agent/pairing/claim", json={"code": typed}, headers=headers).status_code == 200
        assert client.post(f"{P}/agent/pairing/claim", json={"code": code}, headers=headers).status_code == 409


def test_agent_channel_syncs_devices_and_runs_jobs():
    with TestClient(app) as client:
        headers = register(client)
        agent_id, agent_token = pair_agent(client, headers)

        with client.websocket_connect(f"{P}/agent/ws?token={agent_token}") as ws:
            ack = ws.receive_json()
            assert ack["message_type"] == protocol.CONNECT_ACK
            assert ack["protocol_version"] == protocol.PROTOCOL_VERSION

            ws.send_json(protocol.envelope(protocol.HEARTBEAT, request_id="hb-1"))
            assert ws.receive_json()["message_type"] == protocol.HEARTBEAT_ACK

            ws.send_json(
                protocol.envelope(
                    protocol.DEVICE_LIST,
                    {
                        "devices": [
                            {
                                "port": "/dev/cu.usbmodem1101",
                                "description": "Arduino Uno",
                                "hwid": "USB VID:PID=2341:0043",
                                "board_id": "arduino-uno",
                                "fqbn": "arduino:avr:uno",
                            }
                        ]
                    },
                )
            )

            devices = client.get(f"{P}/devices", headers=headers).json()
            assert len(devices) == 1
            assert devices[0]["port"] == "/dev/cu.usbmodem1101"
            assert client.get(f"{P}/agents", headers=headers).json()[0]["is_online"] is True

            job = client.post(
                f"{P}/jobs",
                json={
                    "agent_id": agent_id,
                    "operation": "UPLOAD",
                    "board_id": "arduino-uno",
                    "port": "/dev/cu.usbmodem1101",
                    "device_id": devices[0]["id"],
                    "code": "void setup(){} void loop(){}",
                },
                headers=headers,
            ).json()
            assert job["status"] == protocol.JOB_DISPATCHED

            frame = ws.receive_json()
            assert frame["message_type"] == protocol.UPLOAD
            # The agent is never told a command, only a board identity it can map.
            assert frame["payload"]["fqbn"] == "arduino:avr:uno"
            assert "command" not in frame["payload"]

            ws.send_json(
                protocol.envelope(
                    protocol.JOB_PROGRESS,
                    {"job_id": job["id"], "progress": 40, "stdout": "Compiling...\n"},
                )
            )
            ws.send_json(
                protocol.envelope(
                    protocol.JOB_SUCCESS,
                    {"job_id": job["id"], "stdout": "Upload complete\n", "duration_ms": 4210},
                )
            )

            final = None
            for _ in range(50):
                final = client.get(f"{P}/jobs/{job['id']}", headers=headers).json()
                if final["status"] in protocol.TERMINAL_JOB_STATUSES:
                    break
            assert final["status"] == protocol.JOB_SUCCEEDED
            assert "Compiling" in final["stdout"] and "complete" in final["stdout"]
            assert final["duration_ms"] == 4210

        assert client.get(f"{P}/agents", headers=headers).json()[0]["is_online"] is False


def test_agent_channel_rejects_untrusted_input():
    with TestClient(app) as client:
        headers = register(client)
        agent_id, agent_token = pair_agent(client, headers)

        try:
            with client.websocket_connect(f"{P}/agent/ws?token=garbage"):
                raise AssertionError("A forged agent token must not open the channel")
        except AssertionError:
            raise
        except Exception:
            pass

        with client.websocket_connect(f"{P}/agent/ws?token={agent_token}") as ws:
            ws.receive_json()  # CONNECT_ACK

            # There is no escape hatch for arbitrary commands in the vocabulary.
            ws.send_json(
                {
                    "protocol_version": protocol.PROTOCOL_VERSION,
                    "message_type": "RUN_SHELL",
                    "request_id": "x",
                    "payload": {"cmd": "rm -rf /"},
                }
            )
            assert ws.receive_json()["message_type"] == protocol.ERROR

            ws.send_json({"protocol_version": "9.9", "message_type": protocol.HEARTBEAT, "payload": {}})
            assert ws.receive_json()["message_type"] == protocol.ERROR

        # Board and operation names are validated before anything is dispatched.
        for payload, expected in (
            ({"agent_id": agent_id, "operation": "UPLOAD", "board_id": "evil-board", "port": "/dev/x", "code": "x"}, 422),
            ({"agent_id": agent_id, "operation": "RUN_SHELL", "code": "x"}, 422),
            ({"agent_id": agent_id, "operation": "UPLOAD", "board_id": "arduino-uno", "code": "x"}, 422),
        ):
            assert client.post(f"{P}/jobs", json=payload, headers=headers).status_code == expected


def test_agents_are_scoped_to_their_owner():
    with TestClient(app) as client:
        owner_headers = register(client)
        agent_id, agent_token = pair_agent(client, owner_headers)
        other_headers = register(client)

        with client.websocket_connect(f"{P}/agent/ws?token={agent_token}") as ws:
            ws.receive_json()
            ws.send_json(
                protocol.envelope(
                    protocol.DEVICE_LIST,
                    {"devices": [{"port": "/dev/cu.owner", "hwid": "OWNER-HWID"}]},
                )
            )

            assert client.get(f"{P}/devices", headers=other_headers).json() == []
            assert client.get(f"{P}/agents", headers=other_headers).json() == []

            forged = client.post(
                f"{P}/jobs",
                json={"agent_id": agent_id, "operation": "COMPILE", "board_id": "arduino-uno", "code": "x"},
                headers=other_headers,
            )
            assert forged.status_code == 404
