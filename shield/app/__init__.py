"""VFE Shield 1.0 product layer (local preview).

The engine (`shield.core`, `shield.trace`, `shield.adaptive`) is not modified here. This package adds what a product
needs around it: workspaces and accounts, a document library with versions, Trace identities, releases, a job
runner that executes every engine call in a watched child process, sandbox entitlements, an HTTP API and the UI.

Layout:
    config.py    paths, limits, feature switches
    ids.py       Trace Identity: Document ID, Version ID, Copy ID, Job ID (OS randomness, never a clock)
    db.py        product database (SQLite, WAL): schema, migrations, small helpers
    plans.py     capability mapping Free / Pro / Max / pay-as-you-use, sandbox billing, quotas
    formats.py   upload validation and structure audit (TXT, PDF, DOCX, PPTX); runs inside the worker
    worker.py    child-process entry point: every engine call (intake, protect, gate, register, issue, verify)
    jobs.py      job queue, concurrency limits, watchdog (wall clock + memory cap), progress
    service.py   business logic used by the HTTP layer and the API
    server.py    loopback HTTP server: UI, session auth, CSRF, /api/v1 with API keys
    static/      the UI (uses the Studio design tokens /theme.css and /style.css)
"""
VERSION = '1.0.0-preview'
