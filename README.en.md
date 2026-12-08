# PySona

[Українська](README.md) | **English**

An unofficial Python SDK for the SONA text-to-speech API. Current version: 1.0.2.

PySona supports single and concurrent synthesis, MP3 and subtitle downloads, account information and recovery by job ID. All production code lives in `pysona/__init__.py`. It requires Python 3.12+ and has just one external dependency, `httpx`.

## Installation

From the root of the extracted repository:

```sh
python -m pip install .
```

If you prefer not to install PySona as a package, simply save the [`pysona/__init__.py`](pysona/__init__.py) file from the GitHub repository as `pysona.py` and add it to your project. Install its only external dependency if it is not already installed:

```sh
python -m pip install "httpx>=0.28,<1"
```

PySona includes inline type annotations and the PEP 561 `py.typed` marker. The installed SDK exposes its types to mypy without additional stubs or import overrides. Public imports (`from pysona import Sona, AsyncSona`) are unchanged.

## Quick start

The example uses placeholders for the API key and voice ID. Real credentials must not be committed to version control. The destination directory must exist.

```python
from pathlib import Path

from pysona import Sona

output = Path("audio")
output.mkdir(exist_ok=True)

with Sona.connect(
    api_key="your-api-key",
    voice="your-voice-id",
    save_path=output,
    subtitles_format="srt",
) as sona:
    result = sona.synthesize("Hello, world!", "hello.mp3", language="en")
    print(result)
```

`synthesize()` waits for synthesis and file saving to complete. Requests to the live API may consume credits.

## Synthesis from files

Within an open client context, `file` specifies a local input file instead of `text`. If `path` is omitted, the source basename with an `.mp3` extension is saved under `save_path` (or the current directory).

```python
sona.synthesize(file="./scripts/story.txt")
sona.enqueue(file="./scripts/next.txt", path="next.mp3", encoding="utf-8")
sona.wait()
```

The standalone [example.py](example.py) exposes `API_KEY`, `VOICE_ID`, `CONNECTIONS_LIMIT`, `TEXT` and `FILE` at the top of the file. `CONNECTIONS_LIMIT = 1` demonstrates single synthesis; a larger positive integer demonstrates queued synthesis. File synthesis is demonstrated only when the input file exists. `python example.py` uses the live API and may consume credits.

## Concurrent synthesis

`max_concurrent_jobs: int = 1` is an optional keyword-only connection parameter for both clients. Omission or an invalid value (including `None`, booleans, strings, non-integers and integers below one) selects sequential execution without an exception. A positive integer above one caps concurrent jobs per client. Server capacity is queried only for a batch with at least two jobs requiring synthesis and a local limit above one. Single synthesis and sequential batches do not query account or activity information; server rate limits still apply.

```python
with Sona.connect(
    api_key=key,
    voice=voice_id,
    subtitles_format="srt",
    max_concurrent_jobs=2,
) as sona:
    sona.enqueue("First", "001.mp3")
    sona.enqueue("Second", "002.mp3", subtitles_format="vtt")
    sona.enqueue("Third", "003.mp3", subtitles_format=None)

    for event in sona.events():
        print(event)
```

`enqueue()` only adds work to the local queue. Execution begins when iterating over `events()` or calling `wait()`. The `sent`, `done`, `failed` and `skipped` events reflect actual progress.

For asynchronous applications, `AsyncSona` offers the same operations. For detailed examples, parameters, exceptions and limitations, see the [manual](MANUAL.en.md).

## Development

```sh
python -m pip install -r requirements.dev.txt
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Tests use HTTP mocks and consume no credits. See [CONTRIBUTING.md](CONTRIBUTING.md), [DESIGN.md](DESIGN.md), [AUDIT.md](AUDIT.md) and [CHANGELOG.md](CHANGELOG.md).

## Status

This is an independent SDK, not an official SONA library. Automated tests use HTTP mocks; not all features have been verified against the live API.

PySona forwards synthesis parameters unchanged and leaves their validation to SONA. Existing outputs are retained by default (`overwrite=False`). Operational errors are returned through results and events; the library never prints them.
