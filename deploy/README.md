# Proxmox deployment and handover

The revised approved target is an **unprivileged Debian 13 LXC**, 4 vCPU, 3 GB RAM, 1 GB swap, 12–16 GB disk, startup enabled. Hybrid OCR, authentication and local processing are required. Tailscale/Matter is deferred. No Proxmox resources have been inspected or changed by this repository.

## 1. Inspect before provisioning

Log in directly at **https://192.168.4.113:8006** using your existing credentials. Select the host → Shell. Run the commands in [`scripts/proxmox-inspect.sh`](../scripts/proxmox-inspect.sh) on the host, not a guest. Confirm available physical RAM, actual thin-pool free capacity, bridge, Debian template and unused container ID. Do not reuse a guessed container ID or storage name.

Choose the Debian 13 standard template through Proxmox's template browser. Create an unprivileged LXC with the approved resource limits, a reserved LAN IP, the confirmed LAN bridge and no nesting/Docker requirement. Keep HA and Scrypted allocations unchanged. Do not expose ports on your router. If RAM or storage is insufficient, stop before provisioning and revise allocation.

## 2. Install in the new container

Copy this repository to `/opt/anonymiser` in the container. Install packages from Debian's configured official repositories:

```sh
apt update
apt install python3-venv python3-pip pipx tesseract-ocr tesseract-ocr-eng caddy nodejs npm ca-certificates
useradd --system --home-dir /opt/anonymiser --shell /usr/sbin/nologin anonymiser
```

The pinned OCR stack requires **Python 3.11**, rather than Debian 13's default Python. Install a Python 3.11 environment with a reviewed, pinned Python manager such as `uv` from PyPI. This does not replace system Python:

```sh
pipx install uv==0.13.14
UV_PYTHON_INSTALL_DIR=/opt/anonymiser/python /root/.local/bin/uv python install 3.11.18
cd /opt/anonymiser
UV_PYTHON_INSTALL_DIR=/opt/anonymiser/python /root/.local/bin/uv venv --python 3.11.18 --seed .venv
.venv/bin/python -m pip install -r requirements-deploy.lock
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m spacy download en_core_web_lg
```

Install model artifacts while network access is permitted, then record their versions and SHA-256 checksums in your deployment inventory. spaCy model downloads are provisioning-time only. PaddleOCR 3.6.0's PP-OCRv5 mobile detection and recognition inference models must be preinstalled in `/opt/anonymiser/models/paddle/det` and `/opt/anonymiser/models/paddle/rec`, including their model configuration and parameter files. Obtain the exact matching artifacts from the [official PaddleOCR documentation](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html). Document orientation, unwarping and line-orientation submodels are disabled to avoid loading extra models or downloading them at runtime. Verify model initialization before blocking network access:

```sh
ANON_PADDLE_MODELS=/opt/anonymiser/models/paddle .venv/bin/python -c 'from anonymiser.engine import paddle_engine; paddle_engine()'
.venv/bin/python -c 'from anonymiser.detection import analyzer; analyzer()'
cd frontend
npm ci
npm run build
cd ..
.venv/bin/python -m pytest
.venv/bin/python -m anonymiser.auth
```

Save the generated password hash in `/etc/anonymiser.env` using [`anonymiser.env.example`](anonymiser.env.example). Set ownership `root:root` and permissions `0600`. Model files and app source should be root-owned and readable by the service; no write access to source or models is necessary. Never copy real documents into the repository or a backup.

The service runs one worker; do not increase workers without redesigning shared storage/coordination. Keep the optional models to one copy in memory.

## 3. HTTPS and service isolation

Copy `anonymiser.service` to `/etc/systemd/system/`. Copy/adapt `Caddyfile` to `/etc/caddy/Caddyfile`. Reserve `anonymiser.home.arpa` in local DNS, pointing to the container. Caddy's internal CA certificate must be installed and explicitly trusted on the Mac/iPhone; do not bypass certificate warnings. The CA certificate is at Caddy's data directory under `pki/authorities/local/root.crt`; only distribute this public certificate, never the private key.

```sh
systemctl daemon-reload
systemctl enable --now anonymiser
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy
systemctl enable caddy
```

The app binds only to loopback. Caddy supplies LAN HTTPS. The app service blocks non-loopback egress, prohibits writes to application files, caps memory/CPU, disables core dumps and uses RAM-backed temporary storage. **Verify these restrictions actually work inside the unprivileged LXC**: some LXC kernels do not permit systemd's IP-address BPF filters or mount isolation. Treat unsupported controls as a failed deployment check, not a warning to ignore. Use Proxmox guest firewall rules to deny guest outbound internet and other LAN destinations while allowing established connections, DNS only if needed, and LAN clients to HTTPS. Preserve loopback/reply traffic. Apply rules only to the new container after confirming its identity and testing recovery access.

If zero SSD persistence is required, disable guest swap and account for host swap/hibernation; the plan's 1 GB swap allowance does not provide that guarantee. RAM-backed files alone do not prevent memory pages being swapped. Exclude runtime memory/temp files from backups. Standard guest disk backups may contain the application, configuration and model files, but must not contain documents. Snapshot-with-RAM and host memory capture can contain sensitive data.

## 4. Acceptance on the target

Use synthetic documents first. Verify:

- native, scanned, mixed-image and rotated PDFs, encrypted PDFs, multi-frame TIFF, JPEG EXIF/GPS removal;
- all six modes and document/category/item overrides, repeated-name labels, retained digits, custom words and manual face/signature/QR regions;
- PDF text extraction, source image extraction, metadata, annotations and attachments after export; rerun OCR against redacted regions;
- no outbound traffic during OCR/NLP/export, even on first processing after a cold restart;
- low-confidence hybrid OCR actually invokes the installed Paddle model;
- only one processing job runs, memory stays within 4 GB guest budget, and HA/Scrypted remain responsive;
- login throttling, HTTPS trust on Mac/iPhone, restart recovery, logout, deletion and 30-minute expiry;
- cleanup after malformed files, OCR timeouts, service crashes and reboots.

The automated suite checks the core and API; the live target/model/device checks above remain required. UI browser preview is not a proof that every identifier was detected. Native mode intentionally preserves unselected PDF content; use secure mode for stronger sanitization.

## Back up and upgrade

Back up repository/source, package lock, `/etc/anonymiser.env` (encrypted), Caddy configuration/CA as appropriate and model checksums/artifacts. Never back up runtime memory or temporary documents. Stop the anonymiser before upgrades to clear live jobs, take an application-only backup, install reviewed pinned dependencies, rebuild frontend, run tests and synthetic acceptance, then restart. Roll back source, dependencies and model versions together. Restart logs are useful; document names, content and request bodies must never be logged.

## Deferred remote gateway

No Tailscale or Matter controls are installed. A later gateway must allow only anonymiser and Home Assistant, deny Proxmox/SSH/Scrypted/other LAN destinations, start disabled after reboot, and expire activation after two hours. Confirm the actual Matter/Home Assistant control mechanism before implementing it.

## Current installed guest

CT 101 uses 3 GiB RAM, 4 cores, 1 GiB swap and 16 GiB disk, with DHCP address **192.168.4.138** at deployment. Home Assistant VM 100 was gracefully restarted with 7 GiB; its web service returned HTTP 200 on port 80. Scrypted remains running.

Caddy is configured for `https://192.168.4.138`. Reserve the guest's DHCP address before relying on this URL long term. Guest nftables allows LAN HTTPS, loopback, established replies and DHCP; other new outbound connections are denied. Use the Proxmox console for administration. The application uses temporary cache directories and disables runtime model discovery/telemetry. MKL-DNN is disabled because actual Paddle inference failed with that optimization on this server; inference passed after disabling it.

The core/API suite (25 tests), actual offline OCR/redaction smoke test, local model initialization under the service user, and service private RAM temporary filesystem checks passed. Initial guest `tmp.mount`, `run-lock.mount` and `dev-mqueue.mount` units reported mount failures; application-specific private mounts passed. Do not treat those guest boot warnings as resolved.

The application is deployed and password-protected. For a fresh installation, run `/opt/anonymiser/.venv/bin/python /opt/anonymiser/scripts/setup-auth.py` interactively as root inside CT 101, then enable the anonymiser service. The user verified a document successfully; the later large-scan OCR memory fix is deployed and passed synthetic regression testing. Never put the plaintext password into chat or a shell command.
