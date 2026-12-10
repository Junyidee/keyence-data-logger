import os, json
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

def extract_and_map_measurements(image_bytes: bytes, section_cfg: dict, mime_type: str = "image/jpeg") -> dict[str, Any]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    target_nos = [c["keyence_no"] for c in section_cfg["columns"] if c["keyence_no"] is not None]
    real_mime = _detect_mime(image_bytes, mime_type)

    prompt = f"""
You are an industrial metrology OCR system reading a Keyence IM-series optical comparator screen photo.
Specifically look for these Keyence measurement numbers: {target_nos}.

Extract ALL measurement number-to-value pairs visible anywhere on the screen:
1. From CAD/optical overlay labels formatted like `[3]48.659mm`, `[24]13.938mm`, `[20]33.485mm`, `[21]R0.356mm`, `[1]0.015mm` (strip any 'R' prefix and 'mm' unit, keep numeric float). Set source to "bracket_ocr".
2. From the right-hand measurement list where a black numbered box (1, 2, 3...) sits next to a green reading (e.g. 0.015 mm, 3.129 mm). Set source to "list_ocr".

STRICTLY IGNORE program names, Serial Counters (0001), dates, timestamps, IP addresses, feature names (LN-LN005, PT-PT003, PARALLELISM003, STRAIGHT001, DIA002), OK/NG text, and UI buttons.
If a decimal measurement is clearly visible on the drawing but its `[number]` bracket is cut off or blurry, add that float to `unassigned_decimals`.
In `raw_text`, list every `[number]=value` pair found.
"""

    try:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing in Render Environment Variables.")
        client = genai.Client(api_key=api_key)
        image_part = types.Part.from_bytes(data=image_bytes, mime_type=real_mime)
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=[image_part, prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=OcrExtractionResult,
                temperature=0.0,
            ),
        )
        parsed = json.loads(response.text)
    except Exception as exc:
        parsed = {"pairs": [], "unassigned_decimals": [], "raw_text": f"OCR error: {exc}"}

    by_no: dict[int, dict] = {}
    used_values: set[float] = set()
    for p in parsed.get("pairs", []):
        m_no = int(p["measurement_no"])
        val = float(p["value"])
        if m_no not in by_no or p.get("source") == "bracket_ocr":
            by_no[m_no] = {"value": val, "source": p.get("source", "direct_ocr")}
            used_values.add(val)

    unassigned = [float(v) for v in parsed.get("unassigned_decimals", []) if float(v) not in used_values]

    mapped_fields = []
    for col_def in section_cfg["columns"]:
        if col_def["keyence_no"] is None:
            continue
        k_no = col_def["keyence_no"]
        nom, usl, lsl = float(col_def["nom"]), float(col_def["usl"]), float(col_def["lsl"])
        tol_span = max(usl - lsl, 0.3)

        if k_no in by_no:
            val = by_no[k_no]["value"]
            source = "Bracket No. OCR" if by_no[k_no]["source"] == "bracket_ocr" else "Direct OCR"
        else:
            candidates = [v for v in unassigned if (lsl - 1.5 * tol_span) <= v <= (usl + 1.5 * tol_span)]
            if candidates:
                val = min(candidates, key=lambda x: abs(x - nom))
                unassigned.remove(val)
                source = "Closest-Value Estimate"
            else:
                val, source = None, "Manual Entry"

        in_tol = (lsl <= val <= usl) if val is not None else None
        mapped_fields.append({
            "dim": col_def["dim"], "print_dim": col_def["print_dim"], "col_letter": col_def["col_letter"],
            "keyence_no": k_no, "nom": nom, "lsl": lsl, "usl": usl,
            "value": val, "source": source, "in_tolerance": in_tol,
        })

    return {"fields": mapped_fields, "raw_text": parsed.get("raw_text", "")}
