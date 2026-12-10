import os, json, base64, urllib.request

APPS_SCRIPT_URL = os.environ.get("APPS_SCRIPT_URL", "").strip()

def _call_bridge(payload: dict) -> dict:
    if not APPS_SCRIPT_URL:
        raise RuntimeError("APPS_SCRIPT_URL is not set in Render Environment Variables.")
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        APPS_SCRIPT_URL,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("error", "Google Apps Script error"))
    return result

def get_drive():
    return None

def list_works() -> list[dict]:
    return _call_bridge({"action": "list_works"}).get("works", [])

def get_work_meta(work_name: str) -> tuple[str, dict]:
    res = _call_bridge({"action": "get_work", "work_name": work_name})
    return res["folder_id"], res["meta"]

def save_work_state(work_name: str, meta: dict, excel_bytes: bytes, photo_tuple: tuple[str, bytes] | None = None):
    payload = {
        "action": "save_work",
        "work_name": work_name,
        "meta": meta,
        "excel_b64": base64.b64encode(excel_bytes).decode("ascii"),
    }
    if photo_tuple:
        payload["photo_filename"] = photo_tuple[0]
        payload["photo_b64"] = base64.b64encode(photo_tuple[1]).decode("ascii")
    return _call_bridge(payload)["meta"]

def download_bytes(service, file_id: str) -> bytes:
    res = _call_bridge({"action": "download_file", "file_id": file_id})
    return base64.b64decode(res["data_b64"])

def delete_work_folder(work_name: str):
    _call_bridge({"action": "delete_work", "work_name": work_name})
