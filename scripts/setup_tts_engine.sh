#!/usr/bin/env bash
# Install the local speech engine used by agent message read-aloud.
#
# mlx-audio lives in its own uv tool venv (python3.11) so the application's
# dependencies stay untouched. The engine server needs three things that the
# base install does not pull in:
#
#   - fastapi/uvicorn/webrtcvad  (the `server` extra, imported at module load)
#   - misaki[ja]                 (Kokoro's Japanese grapheme-to-phoneme)
#   - the UniDic dictionary      (misaki's Japanese path uses fugashi + UniDic)
#
# Verified against mlx-audio 0.5.9 on Apple Silicon. Re-running is safe.
set -euo pipefail

TOOL_VENV="${HOME}/.local/share/uv/tools/mlx-audio"
PYTHON="${TOOL_VENV}/bin/python"

MLX_AUDIO_VERSION="0.5.9"
MISAKI_VERSION="0.9.4"

if [[ ! -x "${PYTHON}" ]] || [[ ! -x "${TOOL_VENV}/bin/mlx_audio.server" ]]; then
  echo "Installing mlx-audio ${MLX_AUDIO_VERSION} into a uv tool venv..."
  # --force also repairs a half-initialized venv (python present, entry point
  # missing). Reinstalling drops injected packages, which are re-added below.
  uv tool install --force "mlx-audio==${MLX_AUDIO_VERSION}" --python 3.11
fi

echo "Installing server extra and Japanese text processing..."
uv pip install --python "${PYTHON}" "mlx-audio[server]==${MLX_AUDIO_VERSION}" "misaki[ja]==${MISAKI_VERSION}"

if ! "${PYTHON}" -c "import unidic, pathlib; raise SystemExit(0 if pathlib.Path(unidic.DICDIR, 'mecabrc').exists() else 1)"; then
  echo "Downloading the UniDic dictionary (about 530 MB)..."
  "${PYTHON}" -m unidic download
fi

echo "Verifying the engine starts..."
"${PYTHON}" -c "import mlx_audio.server, misaki, fugashi, unidic"
"${TOOL_VENV}/bin/mlx_audio.server" --help >/dev/null
echo "Done. Register the LaunchAgent with: make install-tts && make enable-tts"
