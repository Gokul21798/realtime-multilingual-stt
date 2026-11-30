import base64
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List

from pydantic import BaseModel

from app.core.config import get_settings

logger = logging.getLogger(__name__)

LANG_NAME_TO_CODE: Dict[str, str] = {
    "english": "en",
    "tamil": "ta",
    "hindi": "hi",
    "telugu": "te",
}

_quota_blocked_until: Dict[str, float] = {}


class _SttStructuredOutput(BaseModel):
    original_text: str
    translated_text: str
    detected_language: str


def _quota_cooldown_seconds() -> int:
    return get_settings().GEMINI_QUOTA_COOLDOWN_SECONDS


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg


def _mark_quota_exhausted(model: str) -> None:
    _quota_blocked_until[model] = time.time() + _quota_cooldown_seconds()


def _model_retry_after(model: str) -> int:
    return max(0, int(_quota_blocked_until.get(model, 0.0) - time.time()))


def gemini_quota_status() -> Dict[str, Any]:
    """Return quota cooldown status for the audio model (plus text model flag)."""
    settings = get_settings()
    audio_rem = _model_retry_after(settings.GEMINI_MODEL.strip())
    text_rem = _model_retry_after(settings.GEMINI_TEXT_MODEL.strip())
    return {
        "gemini_quota_exhausted": audio_rem > 0,
        "gemini_retry_after_s": audio_rem,
        "gemini_text_quota_exhausted": text_rem > 0,
    }


def _hint_to_lang_code(input_language: str) -> str:
    if input_language and input_language.lower() != "auto":
        return input_language.split("-")[0].upper()[:16]
    return "AUTO"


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


def _generate(contents: List[Any], model: str) -> Any:
    """Invoke Gemini with structured JSON schema output for the specified model."""
    from google import genai
    from google.genai import types

    settings = get_settings()
    client = genai.Client(api_key=settings.GEMINI_API_KEY.strip())
    return client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_SttStructuredOutput,
        ),
    )


def _free_translate_fallback(
    text: str,
    target_language: str,
    input_language: str = "auto",
) -> Dict[str, Any]:
    """Zero-key translation fallback using Google Translate public endpoint with 6s timeout and 1 retry."""
    tl = LANG_NAME_TO_CODE.get(target_language.lower(), "en")
    url = (
        "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto"
        f"&tl={tl}&dt=t&q={urllib.parse.quote(text)}"
    )
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            translated = "".join(part[0] for part in payload[0] if part and part[0])
            detected = str(payload[2]).upper() if len(payload) > 2 and payload[2] else _hint_to_lang_code(input_language)
            return {
                "translated_text": translated.strip() or text,
                "detected_language": detected,
                "translation_failed": False,
            }
        except urllib.error.HTTPError as exc:
            logger.warning("Free translate fallback failed (attempt %d, HTTP %s): %s", attempt + 1, exc.code, exc)
        except Exception as exc:
            logger.warning("Free translate fallback failed (attempt %d): %s", attempt + 1, exc)

    return {
        "translated_text": text,
        "detected_language": _hint_to_lang_code(input_language),
        "translation_failed": True,
    }


def process_audio_chunk(
    audio_b64: str,
    mime_type: str,
    input_language: str,
    target_language: str,
) -> Dict[str, Any]:
    """Transcribe and translate a base64 audio clip using the configured Gemini audio model."""
    t0 = time.perf_counter()
    settings = get_settings()
    api_key = settings.GEMINI_API_KEY.strip()
    audio_model = settings.GEMINI_MODEL.strip()

    if not api_key:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "NO_API_KEY",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Browser WebSpeech Fallback (Set GEMINI_API_KEY for Server Audio STT)",
        }

    if _model_retry_after(audio_model) > 0:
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
        resp = _generate(
            [types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"), instruction],
            model=audio_model,
        )
        parsed = _parse_structured_response(resp.text or "", "")
        return {
            **parsed,
            "translation_failed": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini Audio + Translation",
        }
    except Exception as exc:
        is_quota = _is_quota_error(exc)
        if is_quota:
            _mark_quota_exhausted(audio_model)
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
    """Translate finalized text into target_language via GEMINI_TEXT_MODEL or free fallback."""
    t0 = time.perf_counter()
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "EMPTY",
            "translation_failed": False,
            "latency_ms": 0,
            "engine": "none",
        }

    if target_language.lower() == "keep original":
        return {
            "original_text": raw_text,
            "translated_text": raw_text,
            "detected_language": _hint_to_lang_code(input_language),
            "translation_failed": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Keep Original",
        }

    settings = get_settings()
    api_key = settings.GEMINI_API_KEY.strip()
    text_model = settings.GEMINI_TEXT_MODEL.strip()

    if not api_key or _model_retry_after(text_model) > 0:
        res = _free_translate_fallback(raw_text, target_language, input_language=input_language)
        return {
            "original_text": raw_text,
            "translated_text": res["translated_text"],
            "detected_language": res["detected_language"],
            "translation_failed": bool(res.get("translation_failed", False)),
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
        resp = _generate([instruction, raw_text], model=text_model)
        parsed = _parse_structured_response(resp.text or "", raw_text)
        return {
            **parsed,
            "translation_failed": False,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini Multilingual Translator",
        }
    except Exception as exc:
        if _is_quota_error(exc):
            _mark_quota_exhausted(text_model)
        res = _free_translate_fallback(raw_text, target_language, input_language=input_language)
        return {
            "original_text": raw_text,
            "translated_text": res["translated_text"],
            "detected_language": res["detected_language"],
            "translation_failed": bool(res.get("translation_failed", False)),
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Auto-Translate Fallback",
        }
