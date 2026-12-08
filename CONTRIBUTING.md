# Contributing to PySona

PySona is an independent, unofficial SDK. Do not represent it as an official SONA library.

## Development setup

Use Python 3.12 or 3.13 in a virtual environment:

```sh
python -m venv .venv
```

Activate it with `.venv\Scripts\activate` in Windows CMD, `.venv\Scripts\Activate.ps1` in PowerShell, or `source .venv/bin/activate` on macOS/Linux. Then run:

```sh
python -m pip install -r requirements.dev.txt
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m build
python -m twine check dist/*
```

Use Ruff for formatting and import ordering (120 columns). Keep all production code in `pysona/__init__.py`, with full type annotations, English comments and docstrings, and minimal dependencies. Prefer small, explicit changes. Do not bypass type errors with blanket ignores. Preserve the synchronous/asynchronous API contract unless a change is explicitly approved.

Add offline regression tests using `httpx.MockTransport`. No API keys or real paid requests in CI. Redact credentials, request contents and private paths in bug reports. Treat ambiguous submissions carefully: retry with the same idempotency key and payload, never automatically create another paid job.

Update both language versions of user documentation together, using neutral professional technical prose and documenting all public parameters. Technical documentation and changelog remain English. Keep requirements files and project metadata consistent. Keep the `pysona/py.typed` marker in both distribution formats. CI type-checks a consumer outside the checkout against the installed wheel. CI checks Python 3.12 and 3.13 across Windows, Linux and macOS, and builds distributions separately. It does not publish packages.

Releases require maintainer approval. See DESIGN.md and AUDIT.md for scope and known limits.
