import asyncio
import base64
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from websockets.asyncio.client import connect
from dotenv import load_dotenv

from .pipeline import Pipeline
from .providers import ProviderError, SarvamClient
from .store import Store


ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
MAX_AUDIO_BYTES = 150 * 1024 * 1024
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".mp4", ".aac", ".flac", ".ogg", ".webm", ".amr", ".wma", ".aiff"}


class ConversationInput(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    identity: str = Field(min_length=1, max_length=100)
    actor: str = Field(pattern="^(Student|Parent)$")
    language: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=80)
    timestamp: str
    content: str = Field(min_length=1, max_length=30000)
    translation: str = Field(default="", max_length=30000)
    external_id: str | None = Field(default=None, max_length=150)


class EventInput(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    identity: str = Field(min_length=1, max_length=100)
    actor: str = Field(pattern="^(Student|Parent)$")
    language: str = Field(min_length=1, max_length=80)
    eventType: str = Field(min_length=1, max_length=100)
    timestamp: str
    content: str = Field(min_length=1, max_length=30000)
    external_id: str | None = Field(default=None, max_length=150)


def require_ingest(request: Request, x_ingest_key: str | None = Header(default=None)):
    configured = os.getenv("INGEST_API_KEY", "")
    if configured and x_ingest_key == configured:
        return
    if os.getenv("APP_ENV") == "local" and request.client and request.client.host in {"127.0.0.1", "::1", "testclient"}:
        return
    raise HTTPException(401, "X-Ingest-Key is required")


def valid_timestamp(value: str) -> str:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value
    except ValueError as exc:
        raise HTTPException(422, "timestamp must be ISO 8601") from exc


def create_app(data_dir: str | None = None, sarvam: SarvamClient | None = None):
    store = Store(data_dir or os.getenv("DATA_DIR", str(ROOT / "data")))
    provider = sarvam or SarvamClient(os.getenv("SARVAM_API_KEY", ""))
    pipeline = Pipeline(store, provider, os.getenv("ANALYSIS_MODEL", "sarvam-105b"), os.getenv("CRM_WEBHOOK_URL", ""), os.getenv("CRM_WEBHOOK_TOKEN", ""))

    @asynccontextmanager
    async def lifespan(_app):
        for job in store.pending_jobs():
            pipeline.launch(pipeline.process_recording(job["id"]))
        yield

    app = FastAPI(title="Infinity Learn Signal Hub API", version="0.2.0", lifespan=lifespan)
    app.state.store = store
    app.state.pipeline = pipeline

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "mode": "connected",
            "transcription_configured": bool(provider.api_key),
            "analysis_configured": bool(provider.api_key),
            "crm_configured": bool(pipeline.crm_url),
        }

    @app.get("/api/records", dependencies=[Depends(require_ingest)])
    def records():
        return {"records": store.records(), "analyses": store.analyses()}

    @app.get("/api/jobs/{job_id}", dependencies=[Depends(require_ingest)])
    def job(job_id: str):
        result = store.job(job_id)
        if not result:
            raise HTTPException(404, "Job not found")
        return {key: value for key, value in result.items() if key != "audio_path"}

    @app.post("/api/conversations", dependencies=[Depends(require_ingest)])
    async def conversation(body: ConversationInput):
        record = {"id": str(uuid.uuid4()), "kind": "conversation", **body.model_dump(), "timestamp": valid_timestamp(body.timestamp)}
        saved = store.add_record(record)
        return {"record": saved, "analysis": await pipeline.analyze(saved["identity"])}

    @app.post("/api/events", dependencies=[Depends(require_ingest)])
    async def event(body: EventInput):
        record = {"id": str(uuid.uuid4()), "kind": "event", **body.model_dump(), "timestamp": valid_timestamp(body.timestamp)}
        saved = store.add_record(record)
        return {"record": saved, "analysis": await pipeline.analyze(saved["identity"])}

    @app.post("/api/students/{identity}/analyze", dependencies=[Depends(require_ingest)])
    async def reanalyze(identity: str):
        if not store.records(identity):
            raise HTTPException(404, "Student not found")
        return await pipeline.analyze(identity)

    @app.post("/api/calls/recording", dependencies=[Depends(require_ingest)])
    async def recording(
        file: UploadFile = File(...),
        name: str = Form(...), identity: str = Form(...),
        actor: str = Form("Parent"), language: str = Form("Unknown"),
        timestamp: str = Form(...), external_id: str | None = Form(None),
        source: str = Form("Voice call"),
    ):
        if not provider.api_key:
            raise HTTPException(503, "SARVAM_API_KEY is required before uploading call audio")
        if actor not in {"Student", "Parent"} or not name.strip() or not identity.strip():
            raise HTTPException(422, "Valid name, identity, and actor are required")
        valid_timestamp(timestamp)
        extension = Path(file.filename or "").suffix.lower()
        if extension not in AUDIO_EXTENSIONS:
            raise HTTPException(415, "Unsupported audio format")
        job_id = str(uuid.uuid4())
        path = store.root / "audio" / f"{job_id}{extension}"
        size = 0
        try:
            with path.open("wb") as target:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_AUDIO_BYTES:
                        raise HTTPException(413, "Audio file exceeds 150 MB")
                    target.write(chunk)
            if size == 0:
                raise HTTPException(422, "Audio file is empty")
        except Exception:
            path.unlink(missing_ok=True)
            raise
        job = {
            "id": job_id, "status": "queued", "name": name.strip(), "identity": identity.strip(),
            "actor": actor, "language": language, "timestamp": timestamp, "external_id": external_id,
            "source": source, "audio_path": str(path), "size_bytes": size,
        }
        store.save_job(job)
        pipeline.launch(pipeline.process_recording(job_id))
        return {"job_id": job_id, "status": "queued"}

    @app.websocket("/api/calls/live")
    async def live(websocket: WebSocket):
        configured = os.getenv("INGEST_API_KEY", "")
        local = os.getenv("APP_ENV") == "local" and websocket.client and websocket.client.host in {"127.0.0.1", "::1", "testclient"}
        if not local and (not configured or websocket.headers.get("x-ingest-key") != configured):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        if not provider.api_key:
            await websocket.send_json({"event": "error", "message": "SARVAM_API_KEY is required"})
            await websocket.close(code=1011)
            return
        try:
            start = await websocket.receive_json()
        except Exception:
            await websocket.close(code=1008)
            return
        name = str(start.get("name", "")).strip()
        identity = str(start.get("identity", "")).strip()
        actor = str(start.get("actor", "Parent"))
        if not name or not identity:
            await websocket.send_json({"event": "error", "message": "name and identity are required"})
            await websocket.close(code=1008)
            return
        if actor not in {"Student", "Parent"}:
            await websocket.close(code=1008)
            return
        sample_rate = websocket.query_params.get("sample_rate", "16000")
        if sample_rate not in {"8000", "16000"}:
            await websocket.close(code=1008)
            return
        url = (
            "wss://api.sarvam.ai/speech-to-text-realtime/ws?"
            f"language_code=auto&model=saaras%3Av4&stream_type=balanced&mode=transcribe"
            f"&encoding=linear16&sample_rate={sample_rate}"
        )
        final_segments = []
        detected_language = "Unknown"
        try:
            async with connect(url, additional_headers={"api-subscription-key": provider.api_key}, max_size=2**20) as sarvam_ws:
                async def send_audio():
                    while True:
                        message = await websocket.receive()
                        if message["type"] == "websocket.disconnect":
                            break
                        if message.get("bytes"):
                            audio = message["bytes"]
                            if len(audio) > (16000 if sample_rate == "16000" else 8000):
                                await websocket.send_json({"event": "error", "message": "Send PCM chunks of 500 ms or less"})
                                continue
                            await sarvam_ws.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(audio).decode("ascii")}))
                        elif message.get("text") == "end":
                            break
                    await sarvam_ws.send(json.dumps({"event": "end"}))

                async def receive_transcript():
                    nonlocal detected_language
                    async for raw in sarvam_ws:
                        event = json.loads(raw)
                        if event.get("event") in {"transcript.partial", "transcript.final", "error"}:
                            await websocket.send_json(event)
                        if event.get("event") == "transcript.final":
                            final_segments.append(event.get("text", ""))
                            detected_language = event.get("language") or detected_language
                        if event.get("event") == "session.end":
                            break

                await asyncio.gather(send_audio(), receive_transcript())
            transcript = " ".join(segment for segment in final_segments if segment).strip()
            if transcript:
                record = store.add_record({
                    "id": str(uuid.uuid4()), "kind": "conversation", "name": name, "identity": identity,
                    "actor": actor,
                    "language": detected_language, "source": "Live call",
                    "timestamp": datetime.now(timezone.utc).isoformat(), "content": transcript,
                })
                result = await pipeline.analyze(identity)
                await websocket.send_json({"event": "saved", "record_id": record["id"], "analysis": result})
            await websocket.close()
        except (WebSocketDisconnect, Exception) as exc:
            try:
                await websocket.send_json({"event": "error", "message": str(exc)[:300]})
                await websocket.close(code=1011)
            except Exception:
                pass

    @app.get("/")
    def home():
        return FileResponse(ROOT / "dist" / "index.html")

    @app.get("/{asset:path}")
    def asset(asset: str):
        if asset not in {"app.js", "styles.css", "connected.css"}:
            raise HTTPException(404)
        return FileResponse(ROOT / "dist" / asset)

    return app


app = create_app()
