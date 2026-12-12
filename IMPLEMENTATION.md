# Implementation status against the shared plan

Implemented in source:

- FastAPI API and React browser UI, local PDF.js output preview; authentication required.
- PDF/image/encrypted PDF input, multipage TIFF and sequential batch upload.
- Native text coordinates, Tesseract OCR, PaddleOCR fallback adapter and Presidio/spaCy adapter, custom words and admin patterns.
- Australian/Indian/common recognizers; confidence suggestions and manual regions.
- Document/category/item mode selection, custom replacements, consistent labels, partial masks, black/white redaction and undo.
- Secure raster PDF, optional OCR of clean pages, native quality PDF, fresh image output without original metadata.
- In-memory session-owned storage, 30-minute expiry, deletion/logout cleanup, one processing task, upload/page/pixel limits.
- Deployment/service/Caddy configuration and read-only Proxmox inspection script.

Requires target setup and acceptance:

- Proxmox inspection and provisioning; no server configuration has been changed.
- Tesseract binary, spaCy large model and Paddle model installation/benchmarking.
- Guest firewall, HTTPS trust, systemd isolation checks, restart/load testing alongside HA/Scrypted.
- Physical Mac/iPhone acceptance and synthetic scans with actual OCR models.

Scope details:

- Faces, QR codes and signatures are manually selected; no automatic visual detector is claimed.
- Synthetic values are obvious samples. No valid financial/identity numbers are fabricated.
- A wrapped finding can have multiple independently editable word regions; a shared label is placed once per finding in secure output.
- Multi-file uploads are sequential; review and export are per document. Multi-document ZIP export is not included.
- Preserve-quality mode removes selected PDF content, but retains unselected source content and cannot promise full hidden-content sanitization.
- HEIC, Office documents and plain text remain later phases.
- Tailscale/Matter integration is deferred as approved.

Verification performed locally:

- 25 core/API tests passed, production TypeScript/Vite build passed.
- npm audit, core Python audit and full Linux OCR/NLP lock audit report no known vulnerabilities.
- Browser sign-in and workspace layout verified; automated file chooser did not complete, so full browser upload/export acceptance remains outstanding.
- OCR coordinate/fallback behavior is tested using synthetic adapter results. Actual Tesseract/Paddle and spaCy model inference is pending target installation.

Read-only Proxmox inspection (12 December 2026):

- Live host address: 192.168.4.113:8006 (the earlier 192.168.1.113 address was stale).
- Proxmox 9.2.10; existing Home Assistant VM 100, Scrypted CT 10443.
- Home Assistant: 8192 MB, 2 cores; Scrypted cap: 16384 MB, 8192 MB swap.
- Host: about 15 GiB RAM, 2.9 GiB available, 8 GiB unused swap at inspection.
- local storage: roughly 58 GiB available; local-lvm: roughly 107 GiB available.
- Bridge vmbr0; host subnet 192.168.4.113/22, default gateway 192.168.4.1.
- Next free guest ID 101. No local container templates listed.
- No existing guest settings, services or host configuration changed.
- Deployment needs a memory-allocation decision before starting a 4 GB guest.

User revised allocation: Home Assistant VM 100 reduced to 7168 MiB, gracefully stopped and started; Proxmox shows running with 7.00 GiB. Anonymiser CT 101 created unprivileged with 3072 MiB RAM, 4 cores, 1 GiB swap, 16 GiB disk on local-lvm, DHCP on vmbr0. Scrypted remains running.

Deployment checkpoint:

- CT 101 is running at DHCP address 192.168.4.138; app installed at /opt/anonymiser.
- All 25 tests passed on Debian/Python 3.11.18; spaCy large and Paddle mobile models downloaded locally.
- Model initialization passed as the service user with a 2400 MiB cap (about 1.2 GiB observed peak).
- Private temporary RAM filesystem and service mount restrictions tested successfully.
- Guest nftables restricts ingress to LAN HTTPS and blocks new outbound connections except DHCP.
- Caddy configured for https://192.168.4.138, certificate validated using its public CA; currently returns 502 because application authentication setup/start is pending.
- Home Assistant HTTP GET on its configured port 80 returned 200 after its restart.
- Paddle inference found an MKL-DNN runtime incompatibility; disabled MKL-DNN; real Tesseract, local NLP, Paddle inference and OCR of the redacted image all passed with outbound access blocked. Observed combined peak about 1.3 GiB.
- Password setup must be completed privately by the user; no production password has been created or requested in chat.

Password configured privately by user. Anonymiser service enabled and running on loopback port 8000; HTTPS at 192.168.4.138 returns 200 for the login page and 401 for the unauthenticated API, using Caddy's verified local CA. Browser certificate approval, user sign-in and final browser upload/export acceptance remain pending.

OCR memory fix deployed to CT 101:

- Paddle input capped at 1600 pixels on the longest edge, with detector resizing explicitly limited to max-side mode. Tesseract and output rendering resolution remain unchanged.
- Coordinates normalized against the actual resized inference image; original page coordinates remain correct.
- 28 local core/API tests passed, including failing-size and extreme-aspect coordinate regressions.
- Deployment SHA-256 verified against workspace source: 621c2ae6be60204774cc4f3886dcbf90f24f8709eb4e7029904a032752c8a17b. Previous engine retained on guest as engine.py.before-ocr-limit.
- On Proxmox, three consecutive 2946x4866 synthetic scans passed actual Tesseract plus forced Paddle fallback with local NLP loaded. Peak memory about 1.8 GiB under the unchanged 2400 MiB service limit; no OOM.
- Service restarted; HTTPS login page returns 200. User's exact failed document has not been replayed; user should sign in again and retry it.
- Uploads are sequential, but four-document retention cap remains; no 30-file queue was added.
