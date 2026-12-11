# Infinity Learn Signal Hub

Two input channels are joined by student ID or phone:

1. Conversations: calls, WhatsApp, SMS, and chat messages.
2. Project events: lessons, tests, enrolment, payment, support, and other actions.

The backend stores source text in its original language, transcribes call audio with Sarvam Saaras v4, asks a separate Sarvam chat model for a structured counsellor brief, and can send that brief to a CRM webhook. Sentiment is a value from -1 to +1 with a label, confidence, and supporting phrases. It is a signal for a human counsellor, not an automated student outcome.

## Run locally

Use Python 3.11 or newer:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Add SARVAM_API_KEY to .env, then start the service.
.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/>. The interface detects the backend and uses server records. With no Sarvam key, text and event intake still works, while analysis is clearly marked unconfigured. Audio upload requires the key.

The previous [private Site](https://infinity-learn-signal-hub-20261211.test5106.chatgpt.site/) is still a static demo. This backend must be hosted with persistent storage and secrets before the published dashboard can run the pipeline.

## Render hosting plan

The repository root contains `render.yaml` for a single Python web service with a 1 GB persistent disk mounted at `/var/data`. Render uses `signal-hub/` as the root directory. Set `INGEST_API_KEY` and `SARVAM_API_KEY` as private environment values when creating the service. The service is intentionally configured on a paid compute plan because Render does not attach persistent disks to free services. Do not put real student data into a service without access controls, backups, and a retention policy.

The Vercel frontend currently falls back to browser-local demo mode because it does not have a safe authenticated route to the hosted API. The hosted API is suitable for server-to-server ingestion once `INGEST_API_KEY` is set; browser integration needs a user login or authenticated proxy.

## Ingestion API

External callers send `X-Ingest-Key: <INGEST_API_KEY>`. Localhost requests are allowed without it only when `APP_ENV=local`; production defaults to fail closed. Set `INGEST_API_KEY` before exposing the service.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST | `/api/conversations` | JSON message or existing transcript |
| POST | `/api/events` | JSON student or parent event |
| POST | `/api/calls/recording` | Multipart audio, metadata; returns job ID |
| GET | `/api/jobs/{id}` | Poll transcription and analysis |
| GET | `/api/records` | Records and latest counsellor briefs |
| POST | `/api/students/{identity}/analyze` | Rebuild a brief |
| WS | `/api/calls/live` | 8 or 16 kHz mono linear16 PCM chunks |

Example event:

```json
{
  "name": "Aarav Mehta",
  "identity": "IL-1024",
  "actor": "Student",
  "language": "Hindi",
  "eventType": "Test attempted",
  "timestamp": "2026-12-11T18:20:00+05:30",
  "content": "Mathematics diagnostic: 62%",
  "external_id": "test-attempt-123"
}
```

`external_id` makes repeated events or messages idempotent within each channel. A calling platform can POST a recording after the call; the backend submits it to Sarvam's batch API, polls for completion, downloads the transcript, and analyzes the updated student history. The original uploaded recording is deleted after successful processing. A failed job retains it for investigation or retry.

For live calls, a telephony media-stream connector opens `/api/calls/live?sample_rate=8000` (or 16000), first sends a JSON frame such as `{"name":"Aarav Mehta","identity":"IL-1024","actor":"Parent"}`, then sends raw PCM bytes. Keep each chunk to 500 ms or less. The bridge forwards Sarvam partial and final transcripts, then saves and analyzes final text when it receives the text frame `end`. A specific call platform adapter still needs its webhook, audio codec, and authentication mapped.

## CRM output

Set `CRM_WEBHOOK_URL` to an HTTPS endpoint and optionally `CRM_WEBHOOK_TOKEN`. After analysis, the backend POSTs:

```json
{
  "student_external_id": "IL-1024",
  "counsellor_brief": {
    "summary": "...",
    "sentiment_score": -0.25,
    "sentiment_label": "mixed",
    "sentiment_confidence": 0.73,
    "sentiment_evidence": ["..."],
    "recommended_next_action": "...",
    "preferred_language": "Hindi",
    "event_insight": "..."
  },
  "recent_signal_ids": ["..."]
}
```

Without a CRM URL, the brief is stored and shown in the dashboard with `crm_status: not_configured`. The destination CRM's actual contact, activity, and custom-field mapping remains to be implemented once the platform is chosen.

## Data and verification

SQLite records and temporary call audio live under `DATA_DIR` (default `./data`). Back this directory up and restrict access when hosting. Do not commit `.env`, the database, or call recordings. Run tests with:

```sh
.venv/bin/pip install pytest pytest-asyncio
.venv/bin/python -m pytest -q
```

Tests mock Sarvam and verify the recording → transcript → analysis → linked student record flow. Real Sarvam calls require a valid key and credits. The realtime bridge and CRM webhook need end-to-end testing with the selected providers.

Sarvam references: [REST speech to text](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/rest-api), [batch transcription](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/batch-api), [realtime streaming](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming), [chat completions](https://docs.sarvam.ai/api-reference/chat/chat-completions-v2).
