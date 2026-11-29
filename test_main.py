import os
import sys
import uuid
from fastapi.testclient import TestClient

os.environ["SQLITE_PATH"] = "/tmp/test_procucev_v2.db"
if os.path.exists("/tmp/test_procucev_v2.db"):
    os.remove("/tmp/test_procucev_v2.db")

sys.path.insert(0, os.path.dirname(__file__))

from main import app  # noqa: E402
from database import insert_segment_idempotent, get_session_with_segments  # noqa: E402

client = TestClient(app)


def test_health_and_metrics():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    m = client.get("/api/metrics")
    assert m.status_code == 200
    assert "queue_depth" in m.json()


def test_idempotency_prevents_duplicates():
    sid = f"sess-{uuid.uuid4().hex[:6]}"
    key = f"{sid}:1:fixed"
    r1 = insert_segment_idempotent(sid, 1, key, "Vanakkam", "Hello", "TA", 120)
    r2 = insert_segment_idempotent(sid, 1, key, "Vanakkam", "Hello", "TA", 120)
    assert r1 is not None
    assert r2 is None  # duplicate idempotency_key safely ignored
    sess = get_session_with_segments(sid)
    assert len(sess["segments"]) == 1


def test_websocket_resume_and_crud():
    sid = f"ws-{uuid.uuid4().hex[:6]}"
    # Connect 1: send 1 segment
    with client.websocket_connect(f"/ws/transcribe/{sid}") as ws:
        init_msg = ws.receive_json()
        assert init_msg["type"] == "session_hydrated"
        assert init_msg["last_sequence"] == 0

        ws.send_json({
            "type": "final_text",
            "title": "Tamil-English Meeting",
            "input_language": "ta-IN",
            "target_language": "English",
            "text": "Inaikku sprint review irukku",
            "idempotency_key": f"{sid}:seq1",
        })
        ack = ws.receive_json()
        assert ack["type"] == "segment_committed"
        assert ack["sequence_num"] == 1

    # Simulate disconnect & reconnect to the SAME session_id -> should hydrate seq 1 & continue at seq 2!
    with client.websocket_connect(f"/ws/transcribe/{sid}") as ws2:
        rehydrated = ws2.receive_json()
        assert rehydrated["type"] == "session_hydrated"
        assert rehydrated["last_sequence"] == 1
        assert len(rehydrated["segments"]) == 1

        ws2.send_json({
            "type": "final_text",
            "title": "Tamil-English Meeting",
            "input_language": "hi-IN",
            "target_language": "English",
            "text": "Kal deployment karenge",
            "idempotency_key": f"{sid}:seq2",
        })
        ack2 = ws2.receive_json()
        assert ack2["sequence_num"] == 2

    # Verify Session List, Search, Update & Delete CRUD
    sess_res = client.get(f"/api/sessions/{sid}")
    assert sess_res.status_code == 200
    assert len(sess_res.json()["segments"]) == 2

    upd_res = client.put(f"/api/sessions/{sid}", json={"title": "Updated Bilingual Meeting"})
    assert upd_res.status_code == 200
    assert upd_res.json()["title"] == "Updated Bilingual Meeting"

    del_res = client.delete(f"/api/sessions/{sid}")
    assert del_res.status_code == 200
    assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_quota_cooldown_skips_gemini(monkeypatch=None):
    import stt_engine
    prev_key = os.environ.get("GEMINI_API_KEY")
    if monkeypatch is not None:
        monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    else:
        os.environ["GEMINI_API_KEY"] = "test-key"
    stt_engine._mark_quota_exhausted()
    try:
        res = stt_engine.process_audio_chunk("AAAA", "audio/webm", "auto", "English")
        assert res["detected_language"] == "QUOTA"  # Gemini not called during cooldown
        m = client.get("/api/metrics").json()
        assert m["gemini_quota_exhausted"] is True
        assert m["gemini_retry_after_s"] > 0
    finally:
        stt_engine._quota_blocked_until = 0.0
        if monkeypatch is None:
            if prev_key is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = prev_key
