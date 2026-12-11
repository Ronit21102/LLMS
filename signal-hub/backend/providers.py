import json
from urllib.parse import urlparse

import httpx


class ProviderError(RuntimeError):
    pass


class SarvamClient:
    BASE = "https://api.sarvam.ai"

    def __init__(self, api_key: str, http: httpx.AsyncClient | None = None):
        self.api_key = api_key
        self.http = http

    async def _request(self, method: str, path: str, **kwargs):
        if not self.api_key:
            raise ProviderError("SARVAM_API_KEY is not configured")
        client = self.http or httpx.AsyncClient(timeout=60)
        try:
            response = await client.request(
                method, self.BASE + path,
                headers={"api-subscription-key": self.api_key},
                **kwargs,
            )
        finally:
            if self.http is None:
                await client.aclose()
        if response.status_code >= 400:
            raise ProviderError(f"Sarvam returned HTTP {response.status_code}: {response.text[:400]}")
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError("Sarvam returned invalid JSON") from exc

    async def start_batch(self, audio_path, callback=None):
        params = {"job_parameters": {"model": "saaras:v4", "mode": "transcribe", "with_diarization": True, "num_speakers": 2}}
        if callback:
            params["callback"] = callback
        created = await self._request("POST", "/speech-to-text/job/v1", json=params)
        job_id = created["job_id"]
        filename = audio_path.name
        links = await self._request("POST", "/speech-to-text/job/v1/upload-files", json={"job_id": job_id, "files": [filename]})
        url = links["upload_urls"][filename]["file_url"]
        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise ProviderError("Sarvam supplied an insecure upload URL")
        async def audio_chunks():
            with audio_path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    yield chunk

        client = self.http or httpx.AsyncClient(timeout=180)
        try:
            response = await client.put(url, content=audio_chunks(), headers={"Content-Type": "application/octet-stream"})
        finally:
            if self.http is None:
                await client.aclose()
        if response.status_code >= 400:
            raise ProviderError(f"Audio upload failed with HTTP {response.status_code}")
        await self._request("POST", f"/speech-to-text/job/v1/{job_id}/start", json={})
        return job_id

    async def batch_status(self, job_id):
        return await self._request("GET", f"/speech-to-text/job/v1/{job_id}/status")

    async def batch_result(self, job_id, status):
        details = status.get("job_details") or []
        outputs = [output["file_name"] for detail in details if detail.get("state") == "Success" for output in detail.get("outputs", [])]
        if not outputs:
            raise ProviderError("Sarvam batch completed without a successful transcript")
        links = await self._request("POST", "/speech-to-text/job/v1/download-files", json={"job_id": job_id, "files": outputs})
        url = links["download_urls"][outputs[0]]["file_url"]
        if urlparse(url).scheme != "https":
            raise ProviderError("Sarvam supplied an insecure download URL")
        client = self.http or httpx.AsyncClient(timeout=60)
        try:
            response = await client.get(url)
        finally:
            if self.http is None:
                await client.aclose()
        if response.status_code >= 400:
            raise ProviderError(f"Transcript download failed with HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError as exc:
            raise ProviderError("Sarvam transcript output is not JSON") from exc
        if not result.get("transcript"):
            raise ProviderError("Sarvam transcript output is empty")
        return result

    async def analyze(self, records, model="sarvam-105b"):
        if not self.api_key:
            raise ProviderError("SARVAM_API_KEY is not configured")
        compact = [
            {
                "id": record["id"],
                "kind": record["kind"],
                "actor": record.get("actor"),
                "language": record.get("language"),
                "timestamp": record.get("timestamp"),
                "source_or_event": record.get("source") or record.get("eventType"),
                "text": record.get("content", "")[:5000],
            }
            for record in records[-30:]
        ]
        prompt = (
            "You create a factual counsellor brief for an education service. Analyze both conversations and "
            "student/parent project events. Preserve regional language needs. Return JSON with keys: "
            "summary (string), sentiment_score (number -1 to 1, negative to positive), "
            "sentiment_label (negative, mixed, neutral, or positive), sentiment_confidence (number 0 to 1), "
            "sentiment_evidence (array of short strings), concerns (array of strings), "
            "goals (array of strings), recommended_next_action (string), "
            "preferred_language (string), and event_insight (string). Sentiment is a conversational signal, "
            "not a diagnosis or a decision about eligibility. Only cite evidence in the supplied records; "
            "say when evidence is limited. Never invent enrolment, payment, or student outcomes."
        )
        result = await self._request(
            "POST", "/v2/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(compact, ensure_ascii=False)}],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
                "max_tokens": 1200,
            },
        )
        try:
            raw = json.loads(result["choices"][0]["message"]["content"])
            score = float(raw["sentiment_score"])
            confidence = float(raw["sentiment_confidence"])
            label = str(raw["sentiment_label"]).lower()
            if not -1 <= score <= 1 or not 0 <= confidence <= 1 or label not in {"negative", "mixed", "neutral", "positive"}:
                raise ValueError("Invalid sentiment values")
            return {
                "summary": str(raw["summary"])[:2000],
                "sentiment_score": round(score, 2),
                "sentiment_label": label,
                "sentiment_confidence": round(confidence, 2),
                "sentiment_evidence": [str(x)[:300] for x in raw.get("sentiment_evidence", [])[:5]],
                "concerns": [str(x)[:300] for x in raw.get("concerns", [])[:8]],
                "goals": [str(x)[:300] for x in raw.get("goals", [])[:8]],
                "recommended_next_action": str(raw["recommended_next_action"])[:1000],
                "preferred_language": str(raw["preferred_language"])[:80],
                "event_insight": str(raw["event_insight"])[:1000],
                "model": model,
            }
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("The analysis model returned an invalid counsellor brief") from exc


async def push_crm(url: str, token: str, identity: str, analysis: dict, records: list[dict], http: httpx.AsyncClient | None = None):
    if not url:
        return "not_configured"
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ProviderError("CRM_WEBHOOK_URL must use HTTPS")
    payload = {
        "student_external_id": identity,
        "counsellor_brief": analysis,
        "recent_signal_ids": [record["id"] for record in records[-30:]],
    }
    headers = {"Content-Type": "application/json", "Idempotency-Key": f"brief-{identity}-{records[-1]['id']}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    client = http or httpx.AsyncClient(timeout=30)
    try:
        response = await client.post(url, json=payload, headers=headers)
    finally:
        if http is None:
            await client.aclose()
    if response.status_code >= 400:
        raise ProviderError(f"CRM webhook returned HTTP {response.status_code}")
    return "sent"
