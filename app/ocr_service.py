import os, json, io
from typing import Any
from google import genai
from google.genai import types
from PIL import Image

OCR_PROMPT = """
You are an industrial metrology OCR system reading a Keyence IM-series optical comparator screen photo.
Extract ALL measurement number-to-value pairs visible on the screen:
1. From the CAD/optical overlay labels formatted like `[3]48.659mm`, `[24]13.938mm`, `[20]33.485mm`, `[1]0.015mm` (strip any 'R' prefix before the number, keep numeric float).
2. From the right-hand measurement list where a black box shows the measurement number (1, 2, 3...) next to a green reading (0.015 mm, 3.129 mm).

STRICTLY IGNORE program names, Serial Counters, dates, timestamps, IP addresses, feature names (LN-LN005, PT-PT003, PARALLELISM003, STRAIGHT001, DIA002), OK/NG text, and UI buttons.

Return JSON with:
- `pairs`: list of objects `{"measurement_no": int, "value": float, "source": "bracket_ocr" | "list_ocr"}`
- `unassigned_decimals`: list of plausible decimal measurement floats where the bracket number was unreadable/cut off
- `raw_text`: concise raw OCR summary for debugging.
"""

def extract_and_map_measurements(image_bytes: bytes, section_cfg: dict) -> dict[str, Any]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    img = Image.open(io.BytesIO(image_bytes))
    try:
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured yet.")
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[img, OCR_PROMPT],
            config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0),
        )
        parsed = json.loads(response.text)
    except Exception as exc:
        parsed = {"pairs": [], "unassigned_decimals": [], "raw_text": f"OCR notice: {exc}"}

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
