import json
import base64
from datetime import datetime, timezone
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import Response
from pydantic import BaseModel
from app.ocr_service import extract_and_map_measurements
from app.excel_service import build_data_excel
from app.drive_service import (
    get_drive,
    list_works,
    get_work_meta,
    save_work_state,
    delete_work_folder,
    download_bytes,
)

with open("config/mappings.json", "r", encoding="utf-8") as f:
    MAPPINGS = json.load(f)

app = FastAPI(title="Keyence Data Logger")


class CreateWorkReq(BaseModel):
    work_name: str
    section: str


class SaveSampleReq(BaseModel):
    date: str
    readings: dict[str, float | None]
    sources: dict[str, str]
    raw_ocr_text: str = ""
    temp_photo_b64: str | None = None


@app.get("/api/health")
def api_health():
    return {"status": "ok"}


@app.get("/api/mappings")
def api_mappings():
    return MAPPINGS


@app.get("/api/works")
def api_list_works():
    try:
        return list_works()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/works")
def api_create_work(req: CreateWorkReq):
    if req.section not in MAPPINGS:
        raise HTTPException(status_code=400, detail="Invalid section")
    now = datetime.now(timezone.utc).isoformat()
    meta = {
        "work_name": req.work_name.strip(),
        "section": req.section,
        "created_at": now,
        "updated_at": now,
        "next_sample_no": 1,
        "samples": [],
        "photo_file_ids": {},
        "sync_status": "Synced to Drive",
    }
    try:
        xlsx_bytes = build_data_excel(MAPPINGS[req.section], [])
        return save_work_state(meta["work_name"], meta, xlsx_bytes)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/works/{work_name}")
def api_get_work(work_name: str):
    try:
        _, meta = get_work_meta(work_name)
        return meta
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/ocr")
async def api_ocr(section: str = Form(...), photo: UploadFile = File(...)):
    if section not in MAPPINGS:
        raise HTTPException(status_code=400, detail="Invalid section")
    img_bytes = await photo.read()
    mime_type = photo.content_type or "image/jpeg"
    result = extract_and_map_measurements(img_bytes, MAPPINGS[section], mime_type)
    result["photo_b64"] = base64.b64encode(img_bytes).decode("ascii")
    return result


@app.post("/api/works/{work_name}/samples")
def api_save_sample(work_name: str, req: SaveSampleReq):
    try:
        _, meta = get_work_meta(work_name)
        sample_no = meta["next_sample_no"]
        photo_filename = f"{sample_no}.jpg"
        meta["samples"].append(
            {
                "sample_no": sample_no,
                "date": req.date,
                "photo": f"photos/{photo_filename}",
                "readings": req.readings,
                "sources": req.sources,
                "raw_ocr_text": req.raw_ocr_text,
            }
        )
        meta["next_sample_no"] = sample_no + 1
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()
        photo_tuple = (
            (photo_filename, base64.b64decode(req.temp_photo_b64))
            if req.temp_photo_b64
            else None
        )
        xlsx_bytes = build_data_excel(MAPPINGS[meta["section"]], meta["samples"])
        return save_work_state(work_name, meta, xlsx_bytes, photo_tuple)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.delete("/api/works/{work_name}/samples/{sample_no}")
def api_delete_sample(work_name: str, sample_no: int):
    try:
        _, meta = get_work_meta(work_name)
        old_samples = meta.get("samples", [])
        remaining = [s for s in old_samples if int(s.get("sample_no", 0)) != sample_no]
        if len(remaining) == len(old_samples):
            raise HTTPException(status_code=404, detail=f"Sample #{sample_no} not found")

        old_photo_ids = meta.get("photo_file_ids") or {}
        new_photo_ids: dict[str, str] = {}
        new_samples = []

        for idx, sample in enumerate(remaining, start=1):
            old_no = int(sample.get("sample_no", idx))
            old_fname = f"{old_no}.jpg"
            new_fname = f"{idx}.jpg"

            updated_sample = dict(sample)
            updated_sample["sample_no"] = idx
            if old_fname in old_photo_ids:
                new_photo_ids[new_fname] = old_photo_ids[old_fname]
                updated_sample["photo"] = f"photos/{new_fname}"
            else:
                updated_sample["photo"] = None

            new_samples.append(updated_sample)

        meta["samples"] = new_samples
        meta["photo_file_ids"] = new_photo_ids
        meta["next_sample_no"] = len(new_samples) + 1
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()

        xlsx_bytes = build_data_excel(MAPPINGS[meta["section"]], new_samples)
        return save_work_state(work_name, meta, xlsx_bytes)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/works/{work_name}/export")
def api_export_excel(work_name: str):
    _, meta = get_work_meta(work_name)
    xlsx_bytes = build_data_excel(MAPPINGS[meta["section"]], meta["samples"])
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{work_name}.xlsx"'},
    )


@app.get("/api/photo/{file_id}")
def api_get_photo(file_id: str):
    return Response(content=download_bytes(get_drive(), file_id), media_type="image/jpeg")


@app.delete("/api/works/{work_name}")
def api_delete_work(work_name: str):
    delete_work_folder(work_name)
    return {"deleted": work_name}


app.mount("/", StaticFiles(directory="static", html=True), name="static")
