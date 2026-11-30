import uuid
from app.db.database import insert_segment_idempotent, get_session_with_segments
from app.services import stt_engine


def test_health_and_metrics(client):
    res_root = client.get("/health")
    assert res_root.status_code == 200
    assert res_root.json()["status"] == "ok"

    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    m = client.get("/api/metrics")
    assert m.status_code == 200
    mj = m.json()
    assert "queue_depth" in mj
    assert "gemini_quota_exhausted" in mj
    assert "gemini_retry_after_s" in mj


def test_idempotency_prevents_duplicates(client):
    sid = f"sess-{uuid.uuid4().hex[:6]}"
    key = f"{sid}:1:fixed"
    r1 = insert_segment_idempotent(sid, 1, key, "Vanakkam", "Hello", "TA", 120)
    r2 = insert_segment_idempotent(sid, 1, key, "Vanakkam", "Hello", "TA", 120)
    assert r1 is not None
    assert r2 is None  # duplicate idempotency_key safely ignored
    sess = get_session_with_segments(sid)
    assert len(sess["segments"]) == 1


def test_websocket_resume_and_crud(client):
    sid = f"ws-{uuid.uuid4().hex[:6]}"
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

    sess_res = client.get(f"/api/sessions/{sid}")
    assert sess_res.status_code == 200
    assert len(sess_res.json()["segments"]) == 2

    upd_res = client.put(f"/api/sessions/{sid}", json={"title": "Updated Bilingual Meeting"})
    assert upd_res.status_code == 200
    assert upd_res.json()["title"] == "Updated Bilingual Meeting"

    del_res = client.delete(f"/api/sessions/{sid}")
    assert del_res.status_code == 200
    assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_quota_cooldown_skips_gemini(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    stt_engine._mark_quota_exhausted()
    try:
        res = stt_engine.process_audio_chunk("AAAA", "audio/webm", "auto", "English")
        assert res["detected_language"] == "QUOTA"  # Gemini not called during cooldown
        m = client.get("/api/metrics").json()
        assert m["gemini_quota_exhausted"] is True
        assert m["gemini_retry_after_s"] > 0
    finally:
        stt_engine._quota_blocked_until = 0.0
