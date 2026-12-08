# PySona user manual

[Українська](MANUAL.md) | **English**

## 1. Setup and scope

Python 3.12+, `httpx>=0.28,<1`. Install locally using `python -m pip install .`, or copy `pysona.py` and install `requirements.txt`. Obtain your API key and voice ID from SONA. The default API endpoint is `https://api.sonapro.ai`. Keep credentials outside source code. Examples below assume `key` and `voice_id` are already defined and output directories exist. Live synthesis may incur charges.

The SDK handles MP3 speech, subtitles, account information and recovery. It does not provide voice catalogues, cloning, dubbing, video, persistent queues, caching, text splitting or audio concatenation.

## 2. Client and methods

```python
from pysona import Sona

with Sona.connect(key, voice=voice_id) as sona:
    result = sona.synthesize("Hello", "hello.mp3")
    print(result.job_id, result.path)
```

Use a fresh context for each client lifecycle. Do not share one synchronous client between concurrent caller threads or use it inside a running asyncio event loop. Use `AsyncSona` instead. One active operation per client; a local queue may remain pending while a single synthesis or recovery runs.

| Member | Return value | Meaning |
|---|---|---|
| `connect(api_key, **options)` | Client | Constructs a context-managed client |
| `synthesize(text=None, path=None, *, file=None, encoding="utf-8", **options)` | `SonaResult` | Runs one job, leaving queued work untouched |
| `enqueue(text=None, path=None, *, file=None, encoding="utf-8", **options)` | `str` | Registers local work; returns request ID; no HTTP |
| `events()` | Iterator | Runs the current batch and emits events |
| `wait()` | `SonaBatchResult` | Runs the current batch without exposing events |
| `account()` | `Account \| SonaError` | Retrieves account information |
| `resume(job_id, path, **options)` | `SonaResult` | Retrieves an existing job; no new submission |
| `finished` | `bool` | No pending or active local work; not a success indicator |

## 3. Connection settings

All time values are seconds. Defaults below are SDK defaults, not service guarantees.

| Option | Default | Purpose |
|---|---|---|
| `api_key` | Required | API authentication |
| `base_url` | `https://api.sonapro.ai` | API endpoint |
| `save_path` | Current directory at construction | Base for relative outputs |
| `timeout` | 120 | HTTP timeout |
| `retry_timeout` | 600 | Retry admission/backoff window (0–3600) |
| `poll_interval` | 2 | Job polling interval |
| `poll_timeout` | 14400 | Polling deadline |
| `download_timeout` | 600 | Download deadline |
| `max_concurrent_jobs` | 10 | Local concurrency ceiling |
| `refresh_interval` | 2 | Capacity refresh interval |
| `admission_timeout` | 600 | Slot admission deadline |
| `overwrite` | `False` | Replace existing output files |
| `transport` | `None` | Optional httpx async transport, useful for mocks |
| `subtitles_format` | `None` | Default subtitle format |

## 4. Synthesis settings

These options are accepted by `connect()`, `synthesize()` and `enqueue()`. Job options override connection defaults. Explicit `None` clears an inherited optional setting. Unset values are omitted from the REST payload, leaving service defaults intact. Voice must be provided at one level.

| Option | Type |
|---|---|
| `voice` | String, required after merging |
| `language`, `model`, `normalization`, `emotion` | Strings |
| `bitrate` | Integer (bit/s) |
| `sample_rate` | Integer (Hz) |
| `speed` | Number |
| `volume` | Number |
| `auto_stress` | Boolean |
| `billing_source` | `credits` or `payg` |
| `max_credits`, `max_microusd` | Integers |
| `subtitles_format` | `srt`, `vtt`, `ass`, `json`, `zip` or `None` |

Job-only parameters: `text` (string, preserved verbatim), `path` (string or Path), `subtitles` (optional string or Path), `name` (string), `client_request_id` (string; generated when omitted or None). Audio output is MP3. SONA validates synthesis values, including ranges and supported languages; PySona does not duplicate these checks. PAYG requires explicit selection; no automatic wallet fallback. The supplied API reference uses inconsistent names for the PAYG price cap; `max_microusd` is implemented but not live-verified.

### Text file input

Both job methods accept `file` (str or Path) as a local text source instead of `text`. Exactly one source must be supplied. `encoding` defaults to UTF-8 and applies only to file input. The source is resolved relative to the working directory, never `save_path`. When `path` is omitted, the source basename with an `.mp3` suffix is resolved under `save_path`. Explicit output paths and subtitle settings follow the ordinary rules. Text input still requires `path`.

The file is read locally, preserving line endings and whitespace; only the text is transmitted. `enqueue()` reads immediately and captures a snapshot, so subsequent edits do not change the queued request. File input performs synchronous local I/O in both clients. Missing files and decoding failures raise the standard Python exceptions before HTTP; conflicting sources, missing output paths for direct text, duplicate destinations and an output resolving to its own source raise `ValueError`. Files are not split automatically. Destination parents must exist.

```python
sona.synthesize(file="./scripts/story.txt")
sona.enqueue(file="./scripts/next.txt", path="next.mp3", encoding="utf-8")
sona.wait()
```

## 5. Output paths and subtitles

Relative paths use `save_path`; absolute paths override it. Parent directories must exist. Existing destination files are retained by default and may be replaced on successful download with `overwrite=True`. Duplicate or reserved paths are rejected before submission. Atomic publication applies to each file separately, not the audio/subtitle pair.

```python
with Sona.connect(key, voice=voice_id, subtitles_format="srt") as sona:
    sona.synthesize("One", "one.mp3")
    sona.synthesize("Two", "two.mp3", subtitles_format="vtt")
    sona.synthesize("Three", "three.mp3", subtitles_format=None)
    sona.synthesize("Four", "four.mp3", subtitles="custom.ass")
```

Outputs: `one.mp3` + `one.srt`; `two.mp3` + `two.vtt`; `three.mp3` only; `four.mp3` + `custom.ass`.

An explicit subtitle path bypasses the inherited format. Its suffix determines the format (SRT if no suffix) unless a format is explicitly supplied. An explicit None with a path still enables subtitles. A recognized suffix conflicting with the explicit format raises `ValueError`; a custom suffix is allowed with an explicit valid format. Format-only outputs are next to the actual audio file, even outside `save_path`. Explicit relative subtitle paths use `save_path`. ZIP is saved as returned, not unpacked. `resume()` follows the same rules but cannot generate new subtitles.

## 6. Queue and events

```python
with Sona.connect(key, voice=voice_id, max_concurrent_jobs=3) as sona:
    request_id = sona.enqueue("First", "first.mp3")
    sona.enqueue("Second", "second.mp3")
    for event in sona.events():
        print(event.status, event.request_id, event.job_id, event.error)
```

Events report actual execution order. Immutable `SonaEvent` contains `status`, `path`, `request_id`, optional `job_id` and `error`. `sent` means accepted, `done` means saved, `skipped` means existing outputs retained, `failed` means operational failure. Independent failures do not stop the queue. Authentication or exhausted transport failures stop new submissions; HTTP 402 stops submissions for the affected billing source. Running workers drain. Slot discovery failure stops admission. Every unsubmitted item receives a failed event. `events()` does not raise a duplicate batch exception. `wait()` returns `SonaBatchResult` with terminal `events` and `errors`; it is truthy if no errors occurred.

Concurrency respects local limits and estimated server capacity. Account and activity snapshots are not atomic reservations; activity is capped at 100 items. Server rate limits remain authoritative. Local slots remain occupied through downloads. Exiting with unexecuted work discards it. Closing the event iterator early stops local processing, not necessarily accepted remote work. Keep event iteration within the client context; close abandoned iterators explicitly.

## 7. Results, errors and recovery

`SonaResult` is immutable: `job_id: str | None`, `path: Path`, `request_id: str | None`, `subtitles_path: Path | None`. Recovery returns `request_id=None`. `error: SonaError | None` and `skipped: bool` describe the outcome; `bool(result)` is false only on error. A skipped synthesis has no server job ID.

| Exception | Meaning |
|---|---|
| `SonaError` | Base SDK error; optional `request_id` and `job_id` |
| `SonaApiError` | HTTP error; `status_code`, `detail`, `response_body` (credentials redacted) |
| `SonaRateLimitError` | HTTP 429; `retry_after` (optional seconds) |
| `SonaConnectionError` | Transport or download failure |
| `SonaResponseError` | Invalid or unsafe response |
| `SonaJobError` | Failed job, deadline or local output failure |
| `SonaBatchError` | Legacy type; no longer raised by batch execution |

Invalid input may raise `ValueError` or `TypeError`; invalid client lifecycle may raise `RuntimeError`. Successful audio remains if subtitle download fails. Inspect IDs before retrying. A network error can occur after the server accepts the submission; never blindly submit again with a fresh request ID. Internal retries reuse the same ID and payload. Keep your own request IDs for recovery; the SDK has no persistent state.

```python
with Sona.connect(key, voice=voice_id) as sona:
    result = sona.synthesize("Hello", "hello.mp3", subtitles_format="vtt")
    if not result:
        print(result.error)
    else:
        print(result)
```

```python
with Sona.connect(key) as sona:
    result = sona.resume(known_job_id, "hello.mp3", subtitles_format="vtt", overwrite=True)
```

`resume()` polls and downloads an existing job, replacing files on success; it cannot repair a failed remote synthesis or create subtitles that were not requested. If you only need audio, set `subtitles_format=None`. There is no remote cancellation method. The reference documents a 72-hour idempotency retention window; do not assume indefinite protection.

## 8. Account information

```python
with Sona.connect(key) as sona:
    account = sona.account()
    print(account)
```

`account()` returns `Account` or `SonaError`; use `isinstance` for programmatic handling. `Account` fields: `jobs_limit`, `credits_remaining`, optional `credits_total`, `credits_used`, `credits_expiring`, `credits_expires_at`, `tariff`, `tariff_expires_at`, and `unlimited` (boolean). No voice ID is needed for account queries or recovery.

## 9. Async applications

```python
import asyncio

from pysona import AsyncSona


async def main() -> None:
    async with AsyncSona.connect(key, voice=voice_id) as sona:
        result = await sona.synthesize("Hello", "hello.mp3")
        print(result.path)
        sona.enqueue("Next", "next.mp3")
        async for event in sona.events():
            print(event)


asyncio.run(main())
```

`enqueue()` and `finished` are synchronous. Await `synthesize()`, `resume()`, `account()` and `wait()`; use `async for` for `events()`. In an existing event loop, await your coroutine instead of calling `asyncio.run()`.

## 10. Reliability and limitations

Downloads use temporary files and per-file atomic replacement. Nonempty content and applicable length checks are not full media validation. Retry windows are distinct from HTTP, polling and download deadlines. Not all features have been verified against the live API; see [AUDIT.md](AUDIT.md).

## Existing files and transparent validation

`overwrite=False` is the default for `connect()`, `synthesize()`, `enqueue()` and `resume()`. A job override takes precedence. Complete existing output sets are skipped without HTTP. Partial sets fail without HTTP; use `overwrite=True` or resume a known job with `overwrite=True`. Existing files are replaced only after each individual download succeeds; the audio/subtitle pair is not transactional. Synthesis parameters are sent unchanged; SONA validates their allowed values. PySona validates its own local contracts. Operational server errors are returned, not printed or raised again; programming errors and local input errors may raise. No guessing, correction, automatic billing fallback or content-based caching.
