import base64
import json
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List

from pydantic import BaseModel

from app.core.config import get_settings

LANG_NAME_TO_CODE: Dict[str, str] = {
    "english": "en",
    "tamil": "ta",
    "hindi": "hi",
    "telugu": "te",
}

_quota_blocked_until: float = 0.0


class _SttStructuredOutput(BaseModel):
    original_text: str
    translated_text: str
    detected_language: str


def _quota_cooldown_seconds() -> int:
    return get_settings().GEMINI_QUOTA_COOLDOWN_SECONDS


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg


def _mark_quota_exhausted() -> None:
    global _quota_blocked_until
    _quota_blocked_until = time.time() + _quota_cooldown_seconds()


def gemini_quota_status() -> Dict[str, Any]:
    """Return whether Gemini audio/text calls are currently in quota cooldown."""
    rem = max(0, int(_quota_blocked_until - time.time()))
    return {
        "gemini_quota_exhausted": rem > 0,
        "gemini_retry_after_s": rem,
    }


def _parse_structured_response(text: str, fallback_original: str) -> Dict[str, str]:
    try:
        data = json.loads(text.strip())
        return {
            "original_text": str(data.get("original_text", fallback_original)).strip(),
            "translated_text": str(data.get("translated_text", fallback_original)).strip(),
            "detected_language": str(data.get("detected_language", "AUTO")).upper()[:16],
        }
    except Exception:
        return {
            "original_text": fallback_original,
            "translated_text": text.strip() or fallback_original,
            "detected_language": "AUTO",
        }


def _generate(contents: List[Any]) -> Any:
    """Invoke Gemini with structured JSON schema output using the configured model."""
    from google import genai
    from google.genai import types

    settings = get_settings()
    client = genai.Client(api_key=settings.GEMINI_API_KEY.strip())
    models_to_try = [settings.GEMINI_MODEL.strip(), "gemini-3.8-flash"]
    seen: List[str] = []
    last_exc: Exception = RuntimeError("No Gemini model configured")

    for model_name in models_to_try:
        if model_name and model_name not in seen:
            seen.append(model_name)
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=_SttStructuredOutput,
                    ),
                )
            except Exception as exc:
                last_exc = exc
    raise last_exc


def _free_translate_fallback(text: str, target_language: str) -> Dict[str, str]:
    """Zero-key translation fallback using Google Translate public web endpoint."""
    tl = LANG_NAME_TO_CODE.get(target_language.lower(), "en")
    try:
        url = (
            "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto"
            f"&tl={tl}&dt=t&q={urllib.parse.quote(text)}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        translated = "".join(part[0] for part in payload[0] if part and part[0])
        detected = str(payload[2]).upper() if len(payload) > 2 and payload[2] else "AUTO"
        return {"translated_text": translated.strip() or text, "detected_language": detected}
    except Exception:
        return {"translated_text": text, "detected_language": "AUTO"}


def process_audio_chunk(
    audio_b64: str,
    mime_type: str,
    input_language: str,
    target_language: str,
) -> Dict[str, Any]:
    """Transcribe and translate a base64 audio clip using Gemini multimodal STT."""
    t0 = time.perf_counter()
    api_key = get_settings().GEMINI_API_KEY.strip()
    if not api_key:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "NO_API_KEY",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Browser WebSpeech Fallback (Set GEMINI_API_KEY for Server Audio STT)",
        }

    if gemini_quota_status()["gemini_quota_exhausted"]:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "QUOTA",
            "error": "429 RESOURCE_EXHAUSTED (Gemini free quota reached, cooling down)",
            "latency_ms": 0,
            "engine": "Gemini Audio Quota Cooldown",
        }

    try:
        from google.genai import types

        audio_bytes = base64.b64decode(audio_b64)
        if len(audio_bytes) < 500:
            return {
                "original_text": "",
                "translated_text": "",
                "detected_language": "SILENCE",
                "latency_ms": 0,
                "engine": "Gemini Audio",
            }

        instruction = (
            f"Listen to the attached audio clip (spoken language hint: {input_language}). "
            f"Transcribe the exact spoken words into original_text (empty string if silence/noise), "
            f"detect the primary spoken language code (EN, TA, HI, TE, or MIXED) in detected_language, "
            f"and translate the meaning into {target_language} in translated_text "
            f"(if target_language is 'Keep Original', copy original_text)."
        )
        resp = _generate([
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
            instruction,
        ])
        parsed = _parse_structured_response(resp.text or "", "")
        return {
            **parsed,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini Audio + Translation",
        }
    except Exception as exc:
        is_quota = _is_quota_error(exc)
        if is_quota:
            _mark_quota_exhausted()
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "QUOTA" if is_quota else "ERR",
            "error": str(exc),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini Audio Error",
        }


def translate_and_refine_text(
    raw_text: str,
    input_language: str,
    target_language: str,
) -> Dict[str, Any]:
    """Translate finalized text into target_language via Gemini or free fallback."""
    t0 = time.perf_counter()
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "EMPTY",
            "latency_ms": 0,
            "engine": "none",
        }

    if target_language.lower() == "keep original":
        lang_tag = input_language.split("-")[0].upper() if input_language and input_language != "auto" else "AUTO"
        return {
            "original_text": raw_text,
            "translated_text": raw_text,
            "detected_language": lang_tag,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Keep Original",
        }

    api_key = get_settings().GEMINI_API_KEY.strip()
    if not api_key or gemini_quota_status()["gemini_quota_exhausted"]:
        res = _free_translate_fallback(raw_text, target_language)
        return {
            "original_text": raw_text,
            "translated_text": res["translated_text"],
            "detected_language": res["detected_language"],
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "WebSpeech + Auto-Translate Fallback",
        }

    try:
        instruction = (
            f"You are a precise multilingual translator (spoken language hint: {input_language}). "
            f"Read the user text in the next part, copy it verbatim into original_text, "
            f"detect the spoken language code (EN, TA, HI, TE, or MIXED) in detected_language, "
            f"and translate it accurately into {target_language} in translated_text while preserving names and technical terms."
        )
        # Pass raw user text as a separate content part to avoid prompt injection
        resp = _generate([instruction, raw_text])
        parsed = _parse_structured_response(resp.text or "", raw_text)
        return {
            **parsed,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini Multilingual Translator",
        }
    except Exception as exc:
        if _is_quota_error(exc):
            _mark_quota_exhausted()
        res = _free_translate_fallback(raw_text, target_language)
        return {
            "original_text": raw_text,
            "translated_text": res["translated_text"],
            "detected_language": res["detected_language"],
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Auto-Translate Fallback",
        }
