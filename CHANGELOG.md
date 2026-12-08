# Changelog

## 1.0.1 — 2026-12-08

- Expose `max_concurrent_jobs` explicitly in both client factories.
- Default to sequential synthesis; invalid concurrency limits fall back to one job.
- Discover server capacity only when concurrent synthesis is requested and needed.
- Expand the bilingual API reference and simplify the standalone synthesis example.
- Add offline regression tests for concurrency limits.

## 1.0.0 — 2026-12-08

Initial public release.

- Typed synchronous and asynchronous clients for the SONA text-to-speech API.
- Single and concurrent synthesis from strings or local text files, with progress events and batch results.
- MP3 and optional subtitle downloads, account information and recovery by server job ID.
- Capacity-aware scheduling, bounded retries and idempotent submissions.
- Explicit overwrite policy; existing complete outputs are retained by default without HTTP requests.
- Structured operational errors and transparent forwarding of synthesis parameters.
- Ukrainian and English documentation, offline regression tests and cross-platform CI.
