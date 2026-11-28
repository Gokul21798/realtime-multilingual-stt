import os
import json
import time
import base64
from typing import Dict, Any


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


def process_audio_chunk(audio_b64: str, mime_type: str, input_language: str, target_language: str) -> Dict[str, Any]:
    """
    Server-side Gemini Multimodal Audio STT + Target-Language Translation.
    Listens to real microphone audio in ANY language (Tamil, Hindi, Telugu, English, or code-mixed)
    and outputs BOTH the original transcript and the translation in target_language.
    """
    t0 = time.perf_counter()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "NO_API_KEY",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Browser WebSpeech Fallback (Set GEMINI_API_KEY for Server Audio STT)",
        }

    try:
        from google import genai
        from google.genai import types

        audio_bytes = base64.b64decode(audio_b64)
        if len(audio_bytes) < 500:
            return {"original_text": "", "translated_text": "", "detected_language": "SILENCE", "latency_ms": 0, "engine": "gemini-2.5-flash"}

        client = genai.Client(api_key=api_key)
        instruction = (
            f"Listen to this audio clip (spoken language hint: {input_language}). "
            f"1) Transcribe the exact spoken words in original_text (if silence/noise, return empty string). "
            f"2) Detect the primary spoken language code (e.g. EN, TA, HI, TE, MIXED) in detected_language. "
            f"3) Translate/output the meaning accurately into {target_language} in translated_text "
            f"(if target_language is 'Keep Original', copy original_text). "
            f"Return ONLY valid JSON: {{\"original_text\": \"...\", \"translated_text\": \"...\", \"detected_language\": \"...\"}}."
        )
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[
                types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/webm"),
                instruction,
            ],
        )
        parsed = _parse_gemini_json(resp.text or "", "", target_language)
        return {
            **parsed,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini 2.5 Audio + Translation",
        }
    except Exception as exc:
        return {
            "original_text": "",
            "translated_text": "",
            "detected_language": "ERR",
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

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or target_language.lower() == "keep original":
        lang_tag = input_language.split("-")[0].upper() if input_language and input_language != "auto" else "AUTO"
        return {
            "original_text": raw_text,
            "translated_text": raw_text,
            "detected_language": lang_tag,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "WebSpeech Direct" if not api_key else "Keep Original",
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
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        parsed = _parse_gemini_json(resp.text or "", raw_text, target_language)
        return {
            **parsed,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Gemini 2.5 Multilingual Translator",
        }
    except Exception:
        return {
            "original_text": raw_text,
            "translated_text": raw_text,
            "detected_language": "AUTO",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "engine": "Fallback Direct",
        }
