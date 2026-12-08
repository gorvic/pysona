# PySona

[Українська](README.md) | **English**

An unofficial Python SDK for the SONA text-to-speech API. Version 1.0.0 is the initial public release.

PySona supports single and concurrent synthesis, MP3 and subtitle downloads, account information and recovery by job ID. All production code lives in `pysona.py`. It requires Python 3.12+ and has just one external dependency, `httpx`.

## Installation

From the root of the extracted repository:

```sh
python -m pip install .
```

Alternatively, copy `pysona.py` into your project and install the dependency from `requirements.txt`:

```sh
python -m pip install -r requirements.txt
```

## Quick start

Set the `SONA_API_KEY` environment variable to your API key and `SONA_VOICE_ID` to an available voice ID. Never commit your key. The destination directory must exist.

```python
import os
from pathlib import Path

from pysona import Sona

output = Path("audio")
output.mkdir(exist_ok=True)

with Sona.connect(
    api_key=os.environ["SONA_API_KEY"],
    voice=os.environ["SONA_VOICE_ID"],
    save_path=output,
    subtitles_format="srt",
) as sona:
    result = sona.synthesize("Hello, world!", "hello.mp3", language="en")
    print(result)
```

`synthesize()` waits for synthesis and file saving to complete. Requests to the live API may consume credits.

## Synthesis from files

Inside an open client context, use `file` instead of `text`. If `path` is omitted, the source basename with an `.mp3` extension is saved under `save_path` (or the current directory).

```python
sona.synthesize(file="./scripts/story.txt")
sona.enqueue(file="./scripts/next.txt", path="next.mp3", encoding="utf-8")
sona.wait()
```

See [example.py](example.py) for a runnable example. Set the environment variables above and run `python example.py`; this uses the live API and may consume credits.

## Concurrent synthesis

```python
with Sona.connect(api_key=key, voice=voice_id, subtitles_format="srt") as sona:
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
python -m mypy pysona.py
```

Tests use HTTP mocks and consume no credits. See [CONTRIBUTING.md](CONTRIBUTING.md), [DESIGN.md](DESIGN.md), [AUDIT.md](AUDIT.md) and [CHANGELOG.md](CHANGELOG.md).

## Status

This is an independent SDK, not an official SONA library. Automated tests use HTTP mocks; not all features have been verified against the live API.

PySona forwards synthesis parameters unchanged and leaves their validation to SONA. Existing outputs are retained by default (`overwrite=False`). Operational errors are returned through results and events; the library never prints them.
