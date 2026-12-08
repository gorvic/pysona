# Verification and known limitations

Automated regression tests use HTTP mocks and consume no credits. CI targets Python 3.12 and 3.13 on Windows, Linux and macOS. Hosted CI and comprehensive live API verification are not assumed.

## Known limitations

When concurrent capacity discovery is required, concurrency remains conservative: external activity is a snapshot capped at 100 jobs, not an atomic slot reservation. Server 429 remains authoritative. Local cancellation cannot guarantee remote cancellation. Atomic publication is per file, not across audio and subtitles. Retry timeout controls retry admission/backoff rather than an absolute total HTTP wall-clock deadline; HTTP, polling and download timeouts remain separate. No media decoding or full semantic verification of downloaded content; nonempty payload and applicable length checks only. API reference uses inconsistent PAYG cap naming in different sections; no change to existing max_microusd field without confirmation from SONA. These are documented limitations, not verified live behavior.


## 1.0.2 packaging verification

The runtime implementation is unchanged apart from `__version__` (verified by AST comparison against 1.0.1). All 119 offline tests pass from source and from the installed wheel outside the checkout on Python 3.13.5/Linux. Both wheel and sdist contain `pysona/py.typed`. CI now includes an installed-wheel consumer check using mypy in strict mode, with `assert_type` checks for both public clients. Local Ruff, mypy and twine could not be run in the packaging environment; these checks remain required before publishing. No live API calls were made.
