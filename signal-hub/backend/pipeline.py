import asyncio
from pathlib import Path

from .providers import ProviderError, SarvamClient, push_crm
from .store import Store


LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "te": "Telugu", "ta": "Tamil", "kn": "Kannada",
    "ml": "Malayalam", "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati",
    "pa": "Punjabi", "or": "Odia", "ur": "Urdu",
}


class Pipeline:
    def __init__(self, store: Store, sarvam: SarvamClient, model: str, crm_url: str = "", crm_token: str = ""):
        self.store, self.sarvam, self.model = store, sarvam, model
        self.crm_url, self.crm_token = crm_url, crm_token
        self.tasks = set()

    def launch(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def analyze(self, identity: str):
        records = self.store.records(identity)
        if not records:
            return None
        records.sort(key=lambda x: x.get("timestamp", ""))
        if not self.sarvam.api_key:
            return {"status": "unconfigured", "reason": "SARVAM_API_KEY is required"}
        try:
            brief = await self.sarvam.analyze(records, self.model)
            brief["signal_count"] = len(records)
            brief["crm_status"] = "not_configured"
            self.store.save_analysis(identity, brief)
            try:
                brief["crm_status"] = await push_crm(self.crm_url, self.crm_token, identity, brief, records)
            except ProviderError as exc:
                brief["crm_status"] = "failed"
                brief["crm_error"] = str(exc)
            self.store.save_analysis(identity, brief)
            return {"status": "complete", "brief": brief}
        except ProviderError as exc:
            return {"status": "failed", "reason": str(exc)}

    async def process_recording(self, job_id: str):
        job = self.store.job(job_id)
        if not job or job["status"] in {"complete", "failed"}:
            return
        try:
            if not self.sarvam.api_key:
                raise ProviderError("SARVAM_API_KEY is required to transcribe recordings")
            if not job.get("sarvam_job_id"):
                job["status"] = "transcribing"
                self.store.save_job(job)
                job["sarvam_job_id"] = await self.sarvam.start_batch(Path(job["audio_path"]))
                self.store.save_job(job)
            for _ in range(360):
                status = await self.sarvam.batch_status(job["sarvam_job_id"])
                state = status.get("job_state")
                if state in {"Completed", "PartiallyCompleted"}:
                    output = await self.sarvam.batch_result(job["sarvam_job_id"], status)
                    language_code = output.get("language_code") or ""
                    record = {
                        "id": job["id"],
                        "kind": "conversation",
                        "external_id": job.get("external_id"),
                        "name": job["name"],
                        "identity": job["identity"],
                        "actor": job["actor"],
                        "language": LANGUAGE_NAMES.get(language_code.split("-")[0], job.get("language") or "Unknown"),
                        "source": job.get("source") or "Voice call",
                        "timestamp": job["timestamp"],
                        "content": output["transcript"],
                        "sarvam_job_id": job["sarvam_job_id"],
                        "language_code": language_code,
                        "diarized_transcript": output.get("diarized_transcript"),
                    }
                    self.store.add_record(record)
                    job["status"] = "analyzing"
                    self.store.save_job(job)
                    job["analysis"] = await self.analyze(job["identity"])
                    job["status"] = "complete"
                    self.store.save_job(job)
                    Path(job["audio_path"]).unlink(missing_ok=True)
                    return
                if state == "Failed":
                    raise ProviderError(status.get("error_message") or "Sarvam batch job failed")
                await asyncio.sleep(5)
            raise ProviderError("Sarvam batch job timed out; retry the job")
        except Exception as exc:
            job["status"] = "failed"
            job["error"] = str(exc)[:500]
            self.store.save_job(job)
