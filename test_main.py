import os
import sys
from fastapi.testclient import TestClient

os.environ["DATABASE_URL"] = "sqlite:///./test_transcriptions.db"
sys.path.insert(0, os.path.dirname(__file__))

from main import app  # noqa: E402

client = TestClient(app)


def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_crud_and_websocket():
    # Create
    create_res = client.post("/api/transcriptions", json={
        "title": "Hindi-English Demo",
        "language": "hi-IN",
        "transcript_text": "Namaste team, today we are testing real-time transcription.",
        "duration_seconds": 12
    })
    assert create_res.status_code == 201
    item_id = create_res.json()["id"]

    # List & Search
    list_res = client.get("/api/transcriptions?q=Namaste")
    assert list_res.status_code == 200
    assert any(i["id"] == item_id for i in list_res.json())

    # Update
    upd_res = client.put(f"/api/transcriptions/{item_id}", json={
        "transcript_text": "Namaste team, real-time multilingual transcription works!"
    })
    assert upd_res.status_code == 200
    assert "works!" in upd_res.json()["transcript_text"]

    # WebSocket streaming
    with client.websocket_connect("/ws/transcribe") as ws:
        ws.send_json({"type": "final", "text": "Hello dosto", "language": "hi-IN"})
        data = ws.receive_json()
        assert data["type"] == "final_transcript"
        assert data["text"] == "Hello dosto"

    # Delete
    del_res = client.delete(f"/api/transcriptions/{item_id}")
    assert del_res.status_code == 200
    assert client.get(f"/api/transcriptions/{item_id}").status_code == 404
