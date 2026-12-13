# Private Anonymiser

Self-hosted PDF/image review and permanent redaction. FastAPI, React, local PDF.js preview, PyMuPDF, Tesseract, optional Presidio/spaCy and PaddleOCR. No cloud calls, telemetry, CDN assets or document database.

## Run locally

Python 3.11–3.12 and Node 22 are the supported runtimes. Production target: Debian 13 with a separate Python 3.11 environment for the optional OCR stack (see deployment guide). Install Tesseract 5 separately before uploading scans or making searchable exports.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-core.lock
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m anonymiser.auth
```

Put the generated hash in a local `.env` (never commit passwords):

```sh
export ANON_PASSWORD_HASH='pbkdf2_sha256$YOUR_GENERATED_HASH'
export ANON_SECURE_COOKIE=false
export ANON_NLP=false
export ANON_OCR=tesseract
.venv/bin/uvicorn anonymiser.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173 and sign in as `admin` with the password you chose. These environment settings are for local development. Production uses HTTPS, secure cookies and NLP. The backend intentionally refuses to start without a password hash. Use one server worker: jobs are private, in-memory and session-bound.

## Workflow

1. Upload one or several files (PDF, PNG, JPEG, multi-frame TIFF or WebP). Supply a PDF password or custom detection words in upload options.
2. Use **Current jobs** to see queued, processing, ready and failed uploads. Reloading the page restores jobs already accepted by the server in the same signed-in browser session. Open a ready document to continue reviewing.
3. Review every page and finding. The right-hand Findings panel keeps **Select all** and **Deselect all** visible while scrolling. Draw rectangles for missed details, faces, signatures or QR codes. Use undo, zoom and page navigation.
4. Choose a document default, apply a category mode, or override an individual region. Modes: solid black/white, stable labels, obvious synthetic samples, trailing-character masks, blank removal and custom text. Every mode removes selected source pixels/content before adding its replacement. A finding split across words shares a label; boxes can be reviewed individually.
5. Build the output preview, inspect it, acknowledge review and download the exact previewed bytes. Delete the document when done.

Uploads are accepted into a bounded server queue and processed sequentially, with up to four total queued, processing, ready or failed jobs. Files beyond that limit are not uploaded; delete a completed/failed job and choose the remaining files. Only accepted uploads survive a page reload; files still transferring or waiting in the browser must be chosen again. Cancel queued uploads from Current jobs.

Each ready document has its own settings/review and is exported separately. Selection changes, manual regions and export settings are saved in session-bound server memory; wait for “Saving review changes…” to clear before reloading. Originals, display filenames and review choices are never stored in browser local storage or a document database. Completed and failed jobs expire 30 minutes after processing finishes, even while open. Reloading does not extend retention. Deletion, logout, session expiry and server restart discard job data; this is recovery within a live session, not permanent history. A deleted/logged-out active operation may finish its working copy but cannot recreate a deleted job. Use full logout and close browser tabs to clear browser-visible originals.

## Output and privacy

**Secure PDF is the default.** Pages are rendered at up to 144 DPI / 20 megapixels, selected pixels are overwritten, then a fresh PDF is built. Original metadata, text layers, attachments, links, annotations and source PDF objects are not copied. Searchable output OCRs only the already-redacted pages. Image output is re-encoded without EXIF/GPS. Multipage output requires PDF or TIFF.

**Native preserve-quality mode is advanced.** PyMuPDF physically redacts text, intersecting graphics and image pixels. A new document imports cleaned page content without document attachments, annotations, forms, links or metadata. Unselected source content, hidden text and layer resources can survive; secure mode is the appropriate choice for untrusted documents. Do not assume native output has the same sanitization guarantees as raster output.

Detection suggestions cover common international data and Australian/Indian patterns: email, phone, addresses, DOB, bank accounts/BSB, Luhn-validated cards, checksum-validated TFN/ABN/ACN/Medicare, contextual Aadhaar, PAN, IFSC, passport, licence, vehicle, IP/MAC/URL, credentials, salary and references. Some are context-based heuristics; Aadhaar suggestions are format-based, not identity verification. Presidio adds PERSON/LOCATION/ORGANIZATION. Name detection is unavailable with `ANON_NLP=false` and the UI warns about this. Face, QR and signature regions are manual in this release. Synthetic financial/identity replacements are clearly marked samples to avoid generating plausible real identifiers.

Paddle inference is capped at a 1600-pixel longest edge to bound neural memory usage; its boxes are mapped back to the original page. Very small text can be harder for the fallback engine at this size. Tesseract and exported page resolution are unchanged.

Hybrid OCR always runs local Tesseract on raster/mixed pages and adds PaddleOCR line boxes for low-confidence pages. A Paddle-detected sensitive span removes its entire line, which is conservative. Local model paths are required; the application never auto-downloads models. Provisioning downloads dependencies/models before the service network restrictions apply. Native text with no raster objects uses its text coordinates. Automated detection can miss content or overselect: review is required.

Production multipart spooling and OCR temp files live in systemd RAM-backed `/tmp`; direct local development uses the OS temp directory. Uploads are limited to 50 MB, 100 pages, 20 MP image frames, and one processing task at a time. Do not enable swap or backups of runtime temporary data if disk persistence is unacceptable. See [deployment guide](deploy/README.md) for limits and verification of network isolation in LXC.

## Verify

```sh
.venv/bin/python -m pytest
cd frontend
npm run build
```

Tests exercise content removal for all modes, solid image pixels, metadata/attachments, rotation, encrypted PDFs, multipage images, identifier validators, auth/session isolation, reload recovery, saved review choices, bounded sequential jobs, cancellation, logout during processing, expiry, invalid input and deletion. OCR/model accuracy, actual device behavior and resource isolation must also be checked on the target server before real documents are used.

See [deployment guide](deploy/README.md) and [implementation status](IMPLEMENTATION.md).
