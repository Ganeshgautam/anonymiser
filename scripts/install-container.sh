#!/bin/bash
# Run inside the new anonymiser guest, never on the Proxmox host.
set -euo pipefail
[ "$(hostname)" = anonymiser ] || { echo 'Wrong host: expected anonymiser guest'; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-venv pipx tesseract-ocr tesseract-ocr-eng caddy ca-certificates libgl1 libglib2.0-0
id anonymiser >/dev/null 2>&1 || useradd --system --home-dir /opt/anonymiser --shell /usr/sbin/nologin anonymiser
cd /opt/anonymiser
pipx install uv==0.13.14
export UV_PYTHON_INSTALL_DIR=/opt/anonymiser/python
/root/.local/bin/uv python install 3.11.18
/root/.local/bin/uv venv --python 3.11.18 --seed .venv
.venv/bin/python -m pip install -r requirements-deploy.lock
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m pip check
.venv/bin/python -m spacy download en_core_web_lg
.venv/bin/python -m pytest -q
install -m 0644 deploy/anonymiser.service /etc/systemd/system/anonymiser.service
systemctl daemon-reload
printf '\nCore installation finished. Local Paddle model provisioning and private password setup remain.\n'
