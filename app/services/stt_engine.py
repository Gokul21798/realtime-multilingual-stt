import json
from app.core.config import get_settings
import time
import base64
import urllib.parse
import urllib.request
from typing import Dict, Any

LANG_NAME_TO_CODE = {
    "english": "en",
    "tamil": "ta",
    "hindi": "hi",
    "telugu": "te",
}

def _quota_cooldown_seconds() -> int:
    return get_settings().GEMINI_QUOTA_COOLDOWN_SECONDS
_quota_blocked_until = 0.0


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg


def _mark_quota_exhausted() -> None:
    global _quota_blocked_until
    _quota_blocked_until = time.time() + _quota_cooldown_seconds()


def gemini_quota_status() -> Dict[str, Any]:
    rem = max(0, int(_quota_blocked_until - time.time()))
    return {
        "gemini_quota_exhausted": rem > 0,
        "gemini_retry_after_s": rem,
    }


def _parse_gemini_json(text: str, fallback_original: str, target_language: str) -> Dict[str, str]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        data = json.loads(cleaned)
        return {
            "original_text": str(data.get("original_text", fallback_original)).strip(),
            "translated_text": str(data.get("translated_text", fallback_original)).strip(),
            "detected_language": str(data.get("detected_language", "AUTO")).upper()[:16],
        }
    except Exception:
        return {
            "original_text": fallback_original,
            "translated_text": cleaned or fallback_original,
            "detected_language": "AUTO",
        }


def _free_translate_fallback(text: str, target_language: str) -> Dict[str, str]:
    """
    Zero-key translation fallback using public Google Translate endpoint via urllib
    so Tamil/Hindi/Telugu -> Target Language works even if GEMINI_API_KEY is unset.
    """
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


def process_audio_chunk(audio_b64: str, mime_type: str, input_language: str, target_language: str) -> Dict[str, Any]:
    """
    Server-side Gemini Multimodal Audio STT + Target-Language Translation.
    Listens to real microphone audio in ANY language (Tamil, Hindi, Telugu, English, or code-mixed)
    and outputs BOTH the original transcript and the translation in target_language.
    """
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
        from google import genai
        from google.genai import types

        audio_bytes = base64.b64decode(audio_b64)
        if len(audio_bytes) < 500:
            return {"original_text": "", "translated_text": "", "detected_language": "SILENCE", "latency_ms": 0, "engine": "Gemini Audio"}

        client = genai.Client(api_key=api_key)
        instruction = (
            f"Listen to this audio clip (spoken language hint: {input_language}). "
            f"1) Transcribe the exact spoken words in original_text (if silence/noise, return empty string). "
            f"2) Detect the primary spoken language code (e.g. EN, TA, HI, TE, MIXED) in detected_language. "
            f"3) Translate/output the meaning accurately into {target_language} in translated_text "
            f"(if target_language is 'Keep Original', copy original_text). "
            f"Return ONLY valid JSON: {{\"original_text\": \"...\", \"translated_text\": \"...\", \"detected_language\": \"...\"}}."
        )
        models_to_try = [
            get_settings().GEMINI_MODEL.strip(),
            "gemini-3.8-flash",
        ]
        seen = []
        resp = None
        last_exc = None
        for m in models_to_try:
            if m and m not in seen:
                seen.append(m)
                try:
                    resp = client.models.generate_content(
                        model=m,
                        contents=[
                            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
                            instruction,
                        ],
                    )
                    break
                except Exception as me:
                    last_exc = me
        if resp is None:
            raise last_exc
        parsed = _parse_gemini_json(resp.text or "", "", target_language)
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


def translate_and_refine_text(raw_text: str, input_language: str, target_language: str) -> Dict[str, Any]:
    """
    Translates & cleans text chunks (used when browser WebSpeech captures Tamil/Hindi/Telugu/English text
    and translates it into the user's selected Target Output Language).
    """
    t0 = time.perf_counter()
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return {"original_text": "", "translated_text": "", "detected_language": "EMPTY", "latency_ms": 0, "engine": "none"}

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
        from google import genai
        client = genai.Client(api_key=api_key)
        prompt = (
            f"You are a precise multilingual translator. The user spoke: \"{raw_text}\" (input hint: {input_language}). "
            f"1) Detect the spoken language code (EN, TA, HI, TE, MIXED). "
            f"2) Translate accurately into {target_language} while preserving names and technical terms. "
            f"Return ONLY valid JSON: {{\"original_text\": \"{raw_text}\", \"translated_text\": \"...\", \"detected_language\": \"...\"}}."
        )
        models_to_try = [
            get_settings().GEMINI_MODEL.strip(),
            "gemini-3.8-flash",
        ]
        seen = []
        resp = None
        last_exc = None
        for m in models_to_try:
            if m and m not in seen:
                seen.append(m)
                try:
                    resp = client.models.generate_content(model=m, contents=prompt)
                    break
                except Exception as me:
                    last_exc = me
        if resp is None:
            raise last_exc
        parsed = _parse_gemini_json(resp.text or "", raw_text, target_language)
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
