#!/usr/bin/env bash
# Shared by the public smoke job and protected rendering jobs. No keys here.
set -euo pipefail
if [[ -n "${ADMIN_LAW_PREMIUM_SOURCE_KEY_B64-}" || -n "${ADMIN_LAW_PREMIUM_MEDIA_KEY_B64-}" ]]; then
  echo 'BORA_SETUP_FAILED: key-bearing dependency installation refused' >&2
  exit 1
fi
test -r /etc/apt/sources.list.d/ubuntu.sources
APT_TRIAL_DIR="$(mktemp -d)"
chmod 755 "$APT_TRIAL_DIR"
trap 'rm -f "$APT_TRIAL_DIR/ubuntu.sources"; rmdir "$APT_TRIAL_DIR"' EXIT
sed -E 's|https?://azure\.archive\.ubuntu\.com/ubuntu/?|https://archive.ubuntu.com/ubuntu/|g' /etc/apt/sources.list.d/ubuntu.sources > "$APT_TRIAL_DIR/ubuntu.sources"
chmod 644 "$APT_TRIAL_DIR/ubuntu.sources"
grep -Eq '^URIs: https://archive\.ubuntu\.com/ubuntu/?$' "$APT_TRIAL_DIR/ubuntu.sources"
grep -q '^Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg' "$APT_TRIAL_DIR/ubuntu.sources"
if grep -Eiq '^Trusted:|^Check-Valid-Until:[[:space:]]*no|^Allow-(Insecure|Weak|Downgrade-To-Insecure):' "$APT_TRIAL_DIR/ubuntu.sources"; then
  echo 'PARK_APT_TRIAL unsafe sources metadata, refused' >&2
  exit 1
fi
python - "$APT_TRIAL_DIR/ubuntu.sources" <<'CHECK_NOBLE'
from pathlib import Path
import sys
p=Path(sys.argv[1])
clean='\n'.join(line for line in p.read_text().splitlines() if not line.lstrip().startswith('#'))
groups=[g for g in clean.split('\n\n') if g.strip()]
assert groups
for g in groups:
    f=dict(line.split(': ',1) for line in g.splitlines() if ': ' in line and not line.lstrip().startswith('#'))
    assert f.get('Signed-By')=='/usr/share/keyrings/ubuntu-archive-keyring.gpg'
    assert set(f['URIs'].split()) <= {'https://archive.ubuntu.com/ubuntu/','http://security.ubuntu.com/ubuntu/','https://security.ubuntu.com/ubuntu/','http://security.ubuntu.com/ubuntu','https://security.ubuntu.com/ubuntu','https://archive.ubuntu.com/ubuntu'}
    assert set(f['Suites'].split()) <= {'noble','noble-updates','noble-backports','noble-security'}
CHECK_NOBLE
opts=(-o "Dir::Etc::sourcelist=$APT_TRIAL_DIR/ubuntu.sources" -o 'Dir::Etc::sourceparts=-' -o 'APT::Update::Error-Mode=any' -o 'Acquire::Retries=2')
printf 'PARK_APT_TRIAL begin\n'
sudo apt-get "${opts[@]}" update -qq
sudo apt-get "${opts[@]}" install --yes --no-install-recommends --download-only ffmpeg sox libsndfile1
sudo apt-get "${opts[@]}" install --yes --no-install-recommends --no-download ffmpeg sox libsndfile1
printf 'PARK_APT_TRIAL packages_installed\n'
python -m pip install --disable-pip-version-check torch==2.8.0+cpu torchaudio==2.8.0+cpu --index-url https://download.pytorch.org/whl/cpu
python -m pip install --disable-pip-version-check qwen-tts==0.1.1 transformers==4.57.3 faster-whisper==1.2.1 soundfile==0.14.0 cryptography==50.0.0 numpy==2.5.4 scipy==1.18.1 onnxruntime==1.31.1
python -m pip check
command -v ffmpeg
ffmpeg -version
command -v sox
sox --version

