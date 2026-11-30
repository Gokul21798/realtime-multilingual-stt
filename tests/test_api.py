import uuid
from sqlalchemy import func, select
from app.core.config import get_settings
from app.db.models import TranscriptSegment
from app.db.repository import insert_segment_idempotent, get_session_with_segments
from app.db.session import SessionLocal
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


def test_cascade_delete_removes_segments(client):
    sid = f"casc-{uuid.uuid4().hex[:6]}"
    insert_segment_idempotent(sid, 1, f"{sid}:1", "Vanakkam", "Hello", "TA", 100)
    insert_segment_idempotent(sid, 2, f"{sid}:2", "Nandri", "Thank you", "TA", 110)

    del_res = client.delete(f"/api/sessions/{sid}")
    assert del_res.status_code == 200
    assert client.get(f"/api/sessions/{sid}").status_code == 404

    with SessionLocal() as db:
        remaining = db.scalar(
            select(func.count()).select_from(TranscriptSegment).where(TranscriptSegment.session_id == sid)
        )
        assert remaining == 0


def test_pagination_and_search(client):
    tag = uuid.uuid4().hex[:6]
    s1 = f"pg1-{tag}"
    s2 = f"pg2-{tag}"
    s3 = f"pg3-{tag}"
    insert_segment_idempotent(s1, 1, f"{s1}:1", "Alpha", f"First-{tag}", "EN", 50, title=f"Alpha-{tag}")
    insert_segment_idempotent(s2, 1, f"{s2}:1", "Beta", f"Second-{tag}", "EN", 60, title=f"Beta-{tag}")
    insert_segment_idempotent(s3, 1, f"{s3}:1", "Gamma", f"NeedleWord-{tag}", "EN", 70, title=f"Gamma-{tag}")

    # Pagination: limit=2, offset=0 vs offset=2
    page1 = client.get(f"/api/sessions?q={tag}&limit=2&offset=0")
    assert page1.status_code == 200
    assert len(page1.json()) == 2

    page2 = client.get(f"/api/sessions?q={tag}&limit=2&offset=2")
    assert page2.status_code == 200
    assert len(page2.json()) == 1

    # Search by segment text in SQL
    search_res = client.get(f"/api/sessions?q=NeedleWord-{tag}")
    assert search_res.status_code == 200
    items = search_res.json()
    assert len(items) == 1
    assert items[0]["id"] == s3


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
    get_settings.cache_clear()
    stt_engine._mark_quota_exhausted(get_settings().GEMINI_MODEL)
    try:
        res = stt_engine.process_audio_chunk("AAAA", "audio/webm", "auto", "English")
        assert res["detected_language"] == "QUOTA"  # Gemini not called during cooldown
        m = client.get("/api/metrics").json()
        assert m["gemini_quota_exhausted"] is True
        assert m["gemini_retry_after_s"] > 0
    finally:
        stt_engine._quota_blocked_until.clear()
        get_settings.cache_clear()


def test_gemini_mock_success_path(client, monkeypatch):
    import base64
    import json
    import sys
    import types

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()
    stt_engine._quota_blocked_until.clear()

    fake_audio = base64.b64encode(b"x" * 600).decode("ascii")

    class _FakeResp:
        def __init__(self, payload):
            self.text = json.dumps(payload)

    class _FakeModels:
        def generate_content(self, model, contents, config=None):
            if isinstance(contents[1], str) and contents[1].startswith("Vanakkam"):
                return _FakeResp({
                    "original_text": "Vanakkam",
                    "translated_text": "Hello",
                    "detected_language": "TA",
                })
            return _FakeResp({
                "original_text": "Inaikku demo super",
                "translated_text": "Today's demo is super",
                "detected_language": "TA",
            })

    class _FakeClient:
        def __init__(self, api_key):
            self.models = _FakeModels()

    fake_types = types.SimpleNamespace(
        GenerateContentConfig=lambda **kw: kw,
        Part=types.SimpleNamespace(from_bytes=lambda data, mime_type: {"data": data, "mime_type": mime_type}),
    )
    fake_genai = types.SimpleNamespace(Client=_FakeClient, types=fake_types)
    fake_google = types.ModuleType("google")
    fake_google.genai = fake_genai
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)

    res_audio = stt_engine.process_audio_chunk(fake_audio, "audio/webm", "auto", "English")
    assert res_audio["original_text"] == "Inaikku demo super"
    assert res_audio["translated_text"] == "Today's demo is super"
    assert res_audio["detected_language"] == "TA"

    res_text = stt_engine.translate_and_refine_text("Vanakkam", "ta-IN", "English")
    assert res_text["translated_text"] == "Hello"
    assert res_text["detected_language"] == "TA"


def test_gemini_mock_429_sets_cooldown(client, monkeypatch):
    import base64
    import sys
    import types

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()
    stt_engine._quota_blocked_until.clear()
    fake_audio = base64.b64encode(b"x" * 600).decode("ascii")

    class _FakeModels:
        def generate_content(self, model, contents, config=None):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    class _FakeClient:
        def __init__(self, api_key):
            self.models = _FakeModels()

    fake_types = types.SimpleNamespace(
        GenerateContentConfig=lambda **kw: kw,
        Part=types.SimpleNamespace(from_bytes=lambda data, mime_type: {"data": data, "mime_type": mime_type}),
    )
    fake_genai = types.SimpleNamespace(Client=_FakeClient, types=fake_types)
    fake_google = types.ModuleType("google")
    fake_google.genai = fake_genai
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)

    try:
        res = stt_engine.process_audio_chunk(fake_audio, "audio/webm", "auto", "English")
        assert res["detected_language"] == "QUOTA"
        assert stt_engine.gemini_quota_status()["gemini_quota_exhausted"] is True
        m = client.get("/api/metrics").json()
        assert m["gemini_quota_exhausted"] is True
    finally:
        stt_engine._quota_blocked_until.clear()
        get_settings.cache_clear()


def test_fallback_used_when_no_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(
        stt_engine,
        "_free_translate_fallback",
        lambda text, target: {"translated_text": f"fallback:{text}", "detected_language": "TA"},
    )
    res = stt_engine.translate_and_refine_text("Vanakkam", "ta-IN", "English")
    assert res["translated_text"] == "fallback:Vanakkam"
    assert res["detected_language"] == "TA"
    assert "Fallback" in res["engine"]


def test_audio_429_does_not_block_text_translation(client, monkeypatch):
    import json
    import sys
    import types

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    get_settings.cache_clear()
    stt_engine._quota_blocked_until.clear()

    audio_model = get_settings().GEMINI_MODEL
    text_model = get_settings().GEMINI_TEXT_MODEL
    stt_engine._mark_quota_exhausted(audio_model)

    called_models = []

    class _FakeResp:
        def __init__(self, payload):
            self.text = json.dumps(payload)

    class _FakeModels:
        def generate_content(self, model, contents, config=None):
            called_models.append(model)
            return _FakeResp({
                "original_text": "Vanakkam",
                "translated_text": "Hello",
                "detected_language": "TA",
            })

    class _FakeClient:
        def __init__(self, api_key):
            self.models = _FakeModels()

    fake_types = types.SimpleNamespace(
        GenerateContentConfig=lambda **kw: kw,
        Part=types.SimpleNamespace(from_bytes=lambda data, mime_type: {"data": data, "mime_type": mime_type}),
    )
    fake_genai = types.SimpleNamespace(Client=_FakeClient, types=fake_types)
    fake_google = types.ModuleType("google")
    fake_google.genai = fake_genai
    monkeypatch.setitem(sys.modules, "google", fake_google)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai)

    try:
        audio_res = stt_engine.process_audio_chunk("AAAA", "audio/webm", "auto", "English")
        assert audio_res["detected_language"] == "QUOTA"

        status = stt_engine.gemini_quota_status()
        assert status["gemini_quota_exhausted"] is True
        assert status["gemini_text_quota_exhausted"] is False

        text_res = stt_engine.translate_and_refine_text("Vanakkam", "ta-IN", "English")
        assert text_res["translated_text"] == "Hello"
        assert text_res["translation_failed"] is False
        assert called_models == [text_model]
    finally:
        stt_engine._quota_blocked_until.clear()
        get_settings.cache_clear()


def test_fallback_failure_sets_translation_failed_and_hint_lang(monkeypatch):
    import urllib.request

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    get_settings.cache_clear()

    def _boom(*args, **kwargs):
        raise OSError("network unreachable")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)

    try:
        res = stt_engine.translate_and_refine_text("Vanakkam nanba", "ta-IN", "English")
        assert res["translation_failed"] is True
        assert res["translated_text"] == "Vanakkam nanba"
        assert res["detected_language"] == "TA"
    finally:
        get_settings.cache_clear()
