<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated:v1 -->

<!-- coderabbit-ai-generated-section:v1:cd74a60aef0f9c5e2bb9d510da5e5401eef0c0605ffad4c599e38d03126dcbf8 -->

# Acceptance record

## Installable archive

On Ubuntu, Python 3.12.14: extracted the candidate into a clean directory, ran start.py on port 18081, loaded /login and /healthz, and shut down cleanly. The extracted environment ran `.venv/bin/python -m unittest -v`: 12 passed in 2.416 s, including T1 in 1.07 s, T6 crash recovery, T8, session revocation, sharing isolation, dashboard rendering, simulated queue and label cycling, stalled scheduler detection, polling, spacing, access control and mocked OAuth. JavaScript syntax and Compose configuration passed. Docker build with host networking succeeded; container TestClient as UID 10001 returned healthy and login HTTP 200. Full Compose networking, TLS, real Discord login, physical phone installation, Windows and macOS launch were not tested.

Shared Chromium at 384 px: aborted /api/summary, observed a visible error and verified that automatic polling cleared the warning when the route was restored. No page overflow.

## Earlier baseline (historical)

<!-- /coderabbit-ai-generated:v1 -->

CPython 3.12.14, isolated SQLite database per test. BUMP_DRY_RUN=1 and zero jitter in tests. No live Discord requests.

| Test | Result | Observation |
|---|---|---|
| T1 | Pass | Activity after 1.06s. Next simulation 7200s later. |
| T2 | Not run | No live interaction sender. |
| T3 | Not run | No Discord permission checks. Health only checks enabled profiles. |
| T4 | Not run | No remote attempts or account cooldowns. |
| T5 | Not run | No CAPTCHA integration. |
| T6 | Pass for simulation | Child process exited 17 after insert before timer update. Two restarted ticks left exactly one event. |
| T7 | Not run | Bot installation and channel discovery absent. |
| T8 | Pass | Deleting the sole profile produced “no account available”, retry in 119–120 seconds, health false. |

```text
.venv/bin/python -m unittest -v
test_T1 ... ok
test_T6 ... ok
test_T8 ... ok
test_access ... ok
test_oauth ... ok
test_poll_and_delete ... ok
test_spacing ... ok
Ran 7 tests in 1.864s
OK
T1 1.06s, interval 7200s
```

Regression checklist: 5, 9, 12, 13 (three per tick) and 14 covered. 7, 10 and 11 have local equivalents only: profile readiness, duplicate label rejection and deletion cascade. 1–4, 6, 8 and 15 depend on absent live functionality. OAuth state consumption, expiry and guild listing tested with mocked Discord responses. Live sign-in unverified; no local Discord emulator installed.

Shared Chromium: registered a synthetic operator, added a profile and server, started the simulation, observed a 02:00:18 countdown and checked the Activity entry. JavaScript syntax and Compose configuration passed. Docker build initially failed on context then DNS; streamed context with host networking succeeded. TestClient inside the image returned HTTP health JSON as UID 10001. Full Compose networking, TLS and hosting deployments were not tested.