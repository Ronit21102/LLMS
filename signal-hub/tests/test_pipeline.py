import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.main import create_app
from backend.providers import SarvamClient, push_crm


class FakeSarvam:
    api_key = "test-only"

    async def analyze(self, records, model):
        return {
            "summary": "Parent asked for help with mathematics; the student completed a practice lesson.",
            "sentiment_score": -0.25,
            "sentiment_label": "mixed",
            "sentiment_confidence": 0.73,
            "sentiment_evidence": ["Asked for help with mathematics"],
            "concerns": ["Mathematics"],
            "goals": ["Complete practice"],
            "recommended_next_action": "Offer a Hindi speaking counsellor and review the lesson result.",
            "preferred_language": "Hindi",
            "event_insight": "Practice lesson completed",
            "model": model,
        }

    async def start_batch(self, audio_path: Path):
        assert audio_path.read_bytes() == b"fake-audio"
        return "sarvam-job-1"

    async def batch_status(self, job_id):
        return {"job_state": "Completed", "job_details": [{"state": "Success", "outputs": [{"file_name": "0.json"}]}]}

    async def batch_result(self, job_id, status):
        return {"transcript": "मुझे गणित में मदद चाहिए।", "language_code": "hi-IN", "diarized_transcript": {"entries": []}}


@pytest.mark.asyncio
async def test_channels_and_recording_link_into_counsellor_brief(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    app = create_app(str(tmp_path), FakeSarvam())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        conversation = {
            "name": "Aarav Mehta", "identity": "IL-1024", "actor": "Parent", "language": "Hindi",
            "source": "WhatsApp", "timestamp": "2026-12-11T10:00:00+05:30",
            "content": "गणित में मदद चाहिए", "external_id": "wa-1",
        }
        first = await client.post("/api/conversations", json=conversation)
        assert first.status_code == 200
        assert first.json()["analysis"]["brief"]["sentiment_score"] == -0.25
        repeated = await client.post("/api/conversations", json=conversation)
        assert repeated.json()["record"]["id"] == first.json()["record"]["id"]

        event = {
            "name": "Aarav Mehta", "identity": "IL-1024", "actor": "Student", "language": "Hindi",
            "eventType": "Lesson completed", "timestamp": "2026-12-11T11:00:00+05:30",
            "content": "Completed algebra lesson", "external_id": "lesson-1",
        }
        assert (await client.post("/api/events", json=event)).status_code == 200
        response = await client.post(
            "/api/calls/recording",
            data={"name": "Aarav Mehta", "identity": "IL-1024", "actor": "Parent", "language": "Hindi", "timestamp": "2026-12-11T12:00:00+05:30"},
            files={"file": ("call.wav", b"fake-audio", "audio/wav")},
        )
        assert response.status_code == 200
        job_id = response.json()["job_id"]
        await asyncio.gather(*list(app.state.pipeline.tasks))
        job = (await client.get(f"/api/jobs/{job_id}")).json()
        assert job["status"] == "complete"
        body = (await client.get("/api/records")).json()
        assert len(body["records"]) == 3
        assert body["analyses"]["il1024"]["preferred_language"] == "Hindi"
        assert body["analyses"]["il1024"]["crm_status"] == "not_configured"
        assert any(record["content"] == "मुझे गणित में मदद चाहिए।" for record in body["records"])


@pytest.mark.asyncio
async def test_sarvam_batch_protocol_and_llm_validation(tmp_path):
    requests = []

    def handler(request: httpx.Request):
        requests.append((request.method, str(request.url)))
        path = request.url.path
        if path == "/speech-to-text/job/v1":
            return httpx.Response(202, json={"job_id": "job-1"})
        if path.endswith("/upload-files"):
            return httpx.Response(200, json={"upload_urls": {"call.wav": {"file_url": "https://storage.example/call.wav"}}})
        if str(request.url) == "https://storage.example/call.wav":
            return httpx.Response(200)
        if path.endswith("/start"):
            return httpx.Response(200, json={"job_state": "Running"})
        if path.endswith("/download-files"):
            return httpx.Response(200, json={"download_urls": {"0.json": {"file_url": "https://storage.example/0.json"}}})
        if str(request.url) == "https://storage.example/0.json":
            return httpx.Response(200, json={"transcript": "नमस्ते", "language_code": "hi-IN"})
        if path.endswith("/chat/completions"):
            brief = {
                "summary": "Parent asked a question.", "sentiment_score": 0.2, "sentiment_label": "neutral",
                "sentiment_confidence": 0.7, "sentiment_evidence": ["Asked a question"],
                "concerns": [], "goals": [], "recommended_next_action": "Follow up in Hindi",
                "preferred_language": "Hindi", "event_insight": "No event yet",
            }
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(brief)}}]})
        raise AssertionError(path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = SarvamClient("test-key", http)
        audio = tmp_path / "call.wav"
        audio.write_bytes(b"audio")
        assert await client.start_batch(audio) == "job-1"
        result = await client.batch_result("job-1", {"job_details": [{"state": "Success", "outputs": [{"file_name": "0.json"}]}]})
        assert result["transcript"] == "नमस्ते"
        brief = await client.analyze([{"id": "1", "kind": "conversation", "content": "नमस्ते"}])
        assert brief["sentiment_score"] == 0.2
    assert any(method == "PUT" and "storage.example" in url for method, url in requests)


@pytest.mark.asyncio
async def test_crm_webhook_contains_reviewable_sentiment_and_language():
    sent = []

    def handler(request: httpx.Request):
        sent.append((request.headers, json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    brief = {
        "summary": "Parent wants evening mathematics help",
        "sentiment_score": -0.25,
        "sentiment_label": "mixed",
        "sentiment_confidence": 0.73,
        "sentiment_evidence": ["Asked for help"],
        "recommended_next_action": "Offer Hindi counselling",
        "preferred_language": "Hindi",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        status = await push_crm(
            "https://crm.example/ingest", "test-token", "IL-1024", brief,
            [{"id": "record-1"}], client,
        )
    assert status == "sent"
    headers, payload = sent[0]
    assert headers["authorization"] == "Bearer test-token"
    assert payload["student_external_id"] == "IL-1024"
    assert payload["counsellor_brief"]["sentiment_score"] == -0.25
    assert payload["counsellor_brief"]["preferred_language"] == "Hindi"


@pytest.mark.asyncio
async def test_production_ingestion_fails_closed_without_key(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("INGEST_API_KEY", raising=False)
    app = create_app(str(tmp_path), FakeSarvam())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.get("/api/health")).status_code == 200
        assert (await client.get("/api/records")).status_code == 401
        monkeypatch.setenv("INGEST_API_KEY", "private-test-key")
        assert (await client.get("/api/records", headers={"X-Ingest-Key": "private-test-key"})).status_code == 200
