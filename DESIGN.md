# PySona 1.0.0 — design

## Scope
Independent Python 3.12+ TTS SDK, httpx only, typed public API, asyncio core and synchronous facade. No server, Docker, persistent cache, database, FFmpeg or application-specific dependencies. Support single and concurrent synthesis, account information, recovery, audio and optional subtitles (SRT, VTT, ASS, JSON, ZIP). Exclude catalog browsing, dialogue, dubbing, cloning, pronunciation management, image/video generation for this release. Activity is internal. No automatic text splitting or audio concatenation.

## Public API
```python
from pysona import Sona

with Sona.connect(api_key=key, voice=voice_id, language="en", save_path="D:/audio") as sona:
    result = sona.synthesize("Hello", "speech.mp3", subtitles="speech.srt")
    sona.enqueue("Another text", "next.mp3", speed=0.95)
    for event in sona.events():
        print(event.status, event.path)
```
No public job builder, SpeechRequest, VoiceParameters, synthesize_many or method chains. `synthesize` runs one job to completion and returns SonaResult; it leaves pending work untouched. `enqueue` returns the client request ID and performs no HTTP requests. `wait` or consuming `events` runs the queued batch. Both job methods have identical input parameters. Connection defaults are overridden by explicit job options; explicit None removes an optional default. Voice is required after merging. Local output paths are based on save_path (current directory when omitted or empty); absolute paths override it. Destination directories must already exist. A subtitle path or effective subtitle format implies subtitles=true in the REST request. A format alone derives the subtitle path from the actual audio path via with_suffix. Connection format is inherited when neither an explicit path nor an explicit format is supplied; explicit None disables automatic subtitles. Explicit subtitle paths infer the format from their suffix (SRT without a suffix) unless a format is explicitly specified. Conflicting recognized subtitle extensions and explicit formats are rejected. Custom extensions with an explicit valid format remain supported. Resume shares these rules but never creates new subtitles. Local paths are never sent to SONA. Single job operational failures return SonaResult.error; events report failures without a duplicate exception. Wait returns SonaBatchResult. Account returns Account or SonaError. Context exit discards unsubmitted work. Early iterator close stops local work, not server jobs. AsyncSona uses async context management, awaited synthesize/resume/wait/account and async iteration; enqueue remains synchronous. Sync facade uses one asyncio.Runner per context. Resume returns SonaResult with unknown request_id represented by None; no new paid submission.

## Protocol
- Base https://api.sonapro.ai; X-API-Key header, no credential logs. HTTPS required for production. Cross-origin download redirects strip credentials; reject insecure downgrade and cross-origin body replay.
- POST /v1/tts; GET /v1/tts/{job_id}; GET /v1/tts/{job_id}/audio; GET /v1/tts/{job_id}/subtitles?format=...; GET /v1/me; GET /v1/activity?kind=voice&status=queued,processing&limit=100.
- Language, voice, model, emotion and normalization are open strings. Preserve text exactly. Omit unset options so server and template defaults apply. SONA validates synthesis values; do not infer, correct or normalize language, voice or other synthesis parameters.
- Optional client_request_id, generated once per logical submission if absent. Same ID and identical serialized body on retries; no retry beyond documented 72-hour retention. Caller may retain ID for recovery; SDK has no persistence. Expose ID and job ID (if known) in errors. 409 is terminal; no automatic re-creation after terminal job failure. Credits default; PAYG only explicit. No automatic wallet fallback.
- Poll every 1–2 seconds by default. Recognize queued/processing/done/error/canceled, with legacy failed/cancelled compatibility if needed. No documented cancel endpoint: local interruption stops waiting, not necessarily server work. Known job IDs can be resumed with the public resume method. Downloads only after done. Retry interrupted download from scratch into fresh temporary file, verify length when meaningful; no second paid submission.
- Bound HTTP, polling and admission retry windows separately. Honor Retry-After seconds or HTTP-date. Shared submission cooldown for 429; do not block polling/downloads. 402/401/403/409/422 terminal; 429 and transient transport/5xx bounded retries using same ID. Server is authoritative for quota decisions.

## Concurrency
Account jobs_limit for credits, documented 10 slots for PAYG. Mixed batch conservative minimum; activity does not document billing source, so observed external active jobs are a conservative estimate only. Refresh while waiting, reconcile known own jobs with activity, avoid double counting. No client can atomically reserve slots across processes; handle 429. The keyword-only max_concurrent_jobs defaults to one; invalid values normalize to one without an exception. Only batches with at least two remaining synthesis items after output preflight and a local limit above one discover capacity. Single synthesis and sequential batches submit directly without account or activity requests. Limit concurrent operations per instance; separate instances independent. Continue after independent job failures; stop admission on global authentication or exhausted transport failures and stop the affected billing source on HTTP 402. Drain active workers and report unsubmitted items as failed. A worker holds its local slot through download, so concurrency is conservative. Activity refresh failures stop new submissions. On interruption stop local work and expose recovery information where possible. No heartbeats or server cancellation.

## Package layout
pysona/__init__.py (all production code; internal dataclasses and explicit JSON validation); pysona/py.typed (PEP 561 marker, distributed in wheel and sdist); tests; examples; pyproject.toml; README.md; CHANGELOG.md; .gitignore; GitHub CI. Unofficial SDK until SONA developers approve any official designation. Never include real key, customer files or private application configuration in public repository.

## Documentation and distribution

README.md and MANUAL.md are Ukrainian; README.en.md and MANUAL.en.md are equivalent English versions. Technical documentation is English. PyPI metadata uses README.en.md. Both requirements files are retained; packaging tools are development-only. CI runs offline checks and builds distributions without publishing.

## Local text sources

Both job methods accept keyword-only `file` and `encoding`; text and file are mutually exclusive. File contents are read locally before submission or queue registration, preserving line endings. An omitted output path uses the source basename with an MP3 suffix under save_path. Local source settings never enter the REST payload. Self-overwriting outputs are rejected.

## Transparent SDK policy

Do not duplicate SONA synthesis validation or infer, normalize or correct parameters. Preserve server error detail and response text except credential redaction. No console output. Default overwrite=False retains complete output sets without HTTP; partial sets fail. Explicit overwrite=True permits atomic per-file replacement. No content-based caching or automatic billing fallback.
