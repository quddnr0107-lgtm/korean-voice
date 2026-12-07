#!/usr/bin/env bash
set -euo pipefail
root="$1"
base=frozen/bora-production/setup_runtime.sh
pattern='sudo apt-get install --yes --no-install-recommends ffmpeg sox libsndfile1'
if ! grep -Fxq "$pattern" "$base" || ! grep -Fxq 'sudo apt-get update -qq' "$base"; then
  echo 'APT_CANARY unknown pinned baseline; using standard install.'
  exec bash "$base"
fi
for v in GH_TOKEN GITHUB_TOKEN ADMIN_LAW_PREMIUM_SOURCE_KEY_B64 ADMIN_LAW_PREMIUM_MEDIA_KEY_B64; do
  test -z "${!v-}"
done
source /etc/os-release
if [ "${VERSION_CODENAME-}" != noble ]; then exec bash "$base"; fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
begin=$(date +%s)
if timeout 80 bash -ec '
  work="$1"
  root="$2"
  sudo apt-get -o APT::Update::Error-Mode=any update -qq
  apt-get -o Acquire::ForceHash=SHA256 --print-uris --yes --no-install-recommends install ffmpeg sox libsndfile1 > "$work/uris"
  python "$root/apt_prefetch_canary.py" "$work/uris" "$work/packages" 4
  chmod 0755 "$work" "$work/packages"
  mkdir -p "$work/packages/partial"
  sudo apt-get -o "Dir::Cache::archives=$work/packages" --yes --no-install-recommends install ffmpeg sox libsndfile1
' bash "$work" "$root"; then
  echo "APT_CANARY verified parallel packages installed in $(($(date +%s)-begin))s."
  grep -Fxv -e 'sudo apt-get update -qq' -e "$pattern" "$base" > "$work/pinned-pip-and-checks.sh"
  bash -n "$work/pinned-pip-and-checks.sh"
  bash "$work/pinned-pip-and-checks.sh"
else
  echo "APT_CANARY fallback after $(($(date +%s)-begin))s; signed standard install retained."
  bash "$base"
fi
