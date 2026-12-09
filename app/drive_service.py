import os, io, json
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaIoBaseDownload

PARENT_FOLDER_ID = os.environ.get("DRIVE_PARENT_FOLDER_ID", "1Dwk0iZK0ZwlSQWxCS5jtyChrICeERhaq").strip()
SCOPES = ["https://www.googleapis.com/auth/drive"]

def get_drive():
    raw_sa = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw_sa:
        raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON is not set in Render Environment Variables.")
    sa_info = json.loads(raw_sa)
    if "private_key" in sa_info:
        sa_info["private_key"] = sa_info["private_key"].replace("\\n", "\n")
    creds = service_account.Credentials.from_service_account_info(sa_info, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)

def _find_child(service, parent_id: str, name: str, mime_type: str | None = None):
    safe_name = name.replace("'", "\\'")
    q = f"'{parent_id}' in parents and name = '{safe_name}' and trashed = false"
    if mime_type:
        q += f" and mimeType = '{mime_type}'"
    files = service.files().list(q=q, fields="files(id, name, modifiedTime)").execute().get("files", [])
    return files[0] if files else None

def _ensure_folder(service, parent_id: str, name: str) -> str:
    existing = _find_child(service, parent_id, name, "application/vnd.google-apps.folder")
    if existing:
        return existing["id"]
    folder = service.files().create(
        body={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]},
        fields="id",
    ).execute()
    return folder["id"]

def upsert_file(service, parent_id: str, filename: str, data: bytes, mime_type: str) -> str:
    existing = _find_child(service, parent_id, filename)
    media = MediaIoBaseUpload(io.BytesIO(data), mimetype=mime_type, resumable=False)
    if existing:
        return service.files().update(fileId=existing["id"], media_body=media, fields="id").execute()["id"]
    return service.files().create(
        body={"name": filename, "parents": [parent_id]}, media_body=media, fields="id"
    ).execute()["id"]

def download_bytes(service, file_id: str) -> bytes:
    req = service.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue()

def list_works() -> list[dict]:
    service = get_drive()
    q = f"'{PARENT_FOLDER_ID}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    folders = service.files().list(q=q, orderBy="modifiedTime desc", fields="files(id, name)").execute().get("files", [])
    works = []
    for f in folders:
        meta_file = _find_child(service, f["id"], "meta.json")
        if meta_file:
            meta = json.loads(download_bytes(service, meta_file["id"]).decode("utf-8"))
            meta["folder_id"] = f["id"]
            works.append(meta)
    return works

def get_work_meta(work_name: str) -> tuple[str, dict]:
    service = get_drive()
    folder_id = _ensure_folder(service, PARENT_FOLDER_ID, work_name)
    meta_file = _find_child(service, folder_id, "meta.json")
    if not meta_file:
        raise FileNotFoundError(f"Work '{work_name}' not found")
    return folder_id, json.loads(download_bytes(service, meta_file["id"]).decode("utf-8"))

def save_work_state(work_name: str, meta: dict, excel_bytes: bytes, photo_tuple: tuple[str, bytes] | None = None):
    service = get_drive()
    work_folder_id = _ensure_folder(service, PARENT_FOLDER_ID, work_name)
    photos_folder_id = _ensure_folder(service, work_folder_id, "photos")
    if photo_tuple:
        photo_filename, photo_bytes = photo_tuple
        meta["photo_file_ids"][photo_filename] = upsert_file(service, photos_folder_id, photo_filename, photo_bytes, "image/jpeg")
    meta["excel_file_id"] = upsert_file(
        service, work_folder_id, f"{work_name}.xlsx", excel_bytes,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    upsert_file(service, work_folder_id, "meta.json", json.dumps(meta, indent=2).encode("utf-8"), "application/json")
    return meta

def delete_work_folder(work_name: str):
    service = get_drive()
    folder = _find_child(service, PARENT_FOLDER_ID, work_name, "application/vnd.google-apps.folder")
    if folder:
        service.files().update(fileId=folder["id"], body={"trashed": True}).execute()
