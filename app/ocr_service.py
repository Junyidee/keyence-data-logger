import os
import json
import time
from typing import Any
from google import genai
from google.genai import types
from pydantic import BaseModel

class ExtractedPair(BaseModel):
    measurement_no: int
    value: float
    source: str

class OcrExtractionResult(BaseModel):
    pairs: list[ExtractedPair]
    unassigned_decimals: list[float]
    raw_text: str

DEFAULT_MODELS = [
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "gemini-3.5-flash-lite",
]

def _detect_mime(data: bytes, fallback: str) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) > 12 and data[4:8] == b"ftyp":
        return "image/heic"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return fallback if fallback and fallback.startswith("image/") else "image/jpeg"

def _get_api_keys() -> list[str]:
    raw = os.environ.get("GEMINI_API_KEYS", "") + "," + os.environ.get("GEMINI_API_KEY", "")
    return list(dict.fromkeys(k.strip() for k in raw.split(",") if k.strip()))

def _get_models() -> list[str]:
    custom = [m.strip() for m in os.environ.get("GEMINI_MODELS", "").split(",") if m.strip()]
    return custom or DEFAULT_MODELS

def extract_and_map_measurements(image_bytes: bytes, section_cfg: dict, mime_type: str = "image/jpeg") -> dict[str, Any]:
    api_keys = _get_api_keys()
    models = _get_models()
    target_nos = [c["keyence_no"] for c in section_cfg["columns"] if c["keyence_no"] is not None]
    real_mime = _detect_mime(image_bytes, mime_type)

    prompt = (
        f"You are an industrial metrology OCR system reading a Keyence IM-series optical comparator screen photo. "
        f"Specifically look for these Keyence measurement numbers: {target_nos}.\n"
        "Extract ALL measurement number-to-value pairs visible anywhere on the screen:\n"
        "1. From CAD/optical overlay labels like [3]48.659mm, [24]13.938mm, [21]R0.356mm (strip 'R' and 'mm', keep float). Set source='bracket_ocr'.\n"
        "2. From the right-hand list where a black numbered box (1, 2, 3...) sits next to a green reading. Set source='list_ocr'.\n"
        "IGNORE program names, Serial Counters (0001), dates, timestamps, IP addresses, feature names (LN-LN005, DIA002), OK/NG text, and UI buttons. "
        "Put any blurry/unnumbered decimal readings in unassigned_decimals, and list every [number]=value pair found in raw_text."
    )

    parsed = None
    errors: list[str] = []
    used_engine = ""

    if not api_keys:
        parsed = {"pairs": [], "unassigned_decimals": [], "raw_text": "OCR error: No GEMINI_API_KEY configured in Render."}
    else:
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=real_mime)
        for model_name in models:
            for idx, key in enumerate(api_keys, start=1):
                try:
                    client = genai.Client(api_key=key)
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=[image_part, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=OcrExtractionResult,
                            temperature=0.0,
                        ),
                    )
                    parsed = json.loads(resp.text)
                    used_engine = f"{model_name} (Key #{idx})"
                    break
                except Exception as exc:
                    errors.append(f"{model_name} [Key #{idx}]: {exc}")
                    time.sleep(0.5)
            if parsed is not None:
                break

    if parsed is None:
        parsed = {"pairs": [], "unassigned_decimals": [], "raw_text": "All OCR attempts failed:\n" + "\n".join(errors)}
    elif used_engine:
        parsed["raw_text"] = f"[Engine: {used_engine}]\n{parsed.get('raw_text', '')}".strip()

    by_no: dict[int, dict] = {}
    used_vals: set[float] = set()
    for p in parsed.get("pairs", []):
        m_no, val = int(p["measurement_no"]), float(p["value"])
        if m_no not in by_no or p.get("source") == "bracket_ocr":
            by_no[m_no] = {"value": val, "source": p.get("source", "direct_ocr")}
            used_vals.add(val)

    unassigned = [float(v) for v in parsed.get("unassigned_decimals", []) if float(v) not in used_vals]
    mapped_fields = []

    for col in section_cfg["columns"]:
        if col["keyence_no"] is None:
            continue
        k_no = col["keyence_no"]
        nom, usl, lsl = float(col["nom"]), float(col["usl"]), float(col["lsl"])
        tol_span = max(usl - lsl, 0.3)

        if k_no in by_no:
            val = by_no[k_no]["value"]
            source = "Bracket No. OCR" if by_no[k_no]["source"] == "bracket_ocr" else "Direct OCR"
        else:
            cands = [v for v in unassigned if (lsl - 1.5 * tol_span) <= v <= (usl + 1.5 * tol_span)]
            if cands:
                val = min(cands, key=lambda x: abs(x - nom))
                unassigned.remove(val)
                source = "Closest-Value Estimate"
            else:
                val, source = None, "Manual Entry"

        in_tol = (lsl <= val <= usl) if val is not None else None
        mapped_fields.append({
            "dim": col["dim"],
            "print_dim": col["print_dim"],
            "col_letter": col["col_letter"],
            "keyence_no": k_no,
            "nom": nom,
            "lsl": lsl,
            "usl": usl,
            "value": val,
            "source": source,
            "in_tolerance": in_tol,
        })

    return {"fields": mapped_fields, "raw_text": parsed.get("raw_text", "")}
