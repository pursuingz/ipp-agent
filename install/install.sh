#!/usr/bin/env bash

set -euo pipefail

# This script lives in <repo>/install/ ; the project root is its parent.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
PROJECT_DIR="$(dirname -- "$SCRIPT_DIR")"
PYTHON_CMD="python3"
INSTALL_PLAYWRIGHT=1
RUN_SETUP=1
FORCE_RECREATE_VENV=0

print_help() {
  cat <<'EOF'
Telecom Agent installer

Usage:
  ./install.sh [options]

Options:
  --python <cmd>          Python executable to use (default: python3)
  --skip-playwright       Skip Playwright Chromium installation
  --no-setup              Do not run telecom-agent setup after installation
  --force-recreate-venv   Force recreate the .venv virtual environment
  -h, --help              Show this help message
EOF
}

log() {
  printf '\n[%s] %s\n' "telecom-agent-install" "$*"
}

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --python)
      [[ $# -ge 2 ]] || fail "--python requires an argument"
      PYTHON_CMD="$2"
      shift 2
      ;;
    --skip-playwright)
      INSTALL_PLAYWRIGHT=0
      shift
      ;;
    --no-setup)
      RUN_SETUP=0
      shift
      ;;
    --force-recreate-venv)
      FORCE_RECREATE_VENV=1
      shift
      ;;
    -h|--help)
      print_help
      exit 0
      ;;
    *)
      fail "Unknown argument: $1"
      ;;
  esac
done

[[ -f "$PROJECT_DIR/pyproject.toml" ]] || fail "pyproject.toml not found in $PROJECT_DIR (expected the repository root). Re-clone the repo and run install/install.sh."
command -v "$PYTHON_CMD" >/dev/null 2>&1 || fail "Python not found: $PYTHON_CMD"

"$PYTHON_CMD" - <<'PY'
import sys

if sys.version_info < (3, 10):
    raise SystemExit("Python 3.10 or higher is required.")
PY

VENV_DIR="$PROJECT_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"

if [[ $RUN_SETUP -eq 1 ]]; then
  PREFLIGHT_EXIT=0
  "$PYTHON_CMD" -c "import sys; sys.path.insert(0, sys.argv[1]); from telecom_agent.bootstrap import main; raise SystemExit(main(['--prepare-install']))" "$PROJECT_DIR" || PREFLIGHT_EXIT=$?
  [[ $PREFLIGHT_EXIT -eq 20 ]] && exit 0
  [[ $PREFLIGHT_EXIT -eq 0 ]] || fail "Installation preflight stopped. Existing installations were not replaced."
fi

if [[ $FORCE_RECREATE_VENV -eq 1 && -d "$VENV_DIR" ]]; then
  log "Recreating virtual environment as requested: $VENV_DIR"
  rm -rf "$VENV_DIR"
fi

if [[ -d "$VENV_DIR" && ! -x "$VENV_PY" ]]; then
  log "Detected broken virtual environment, recreating: $VENV_DIR"
  rm -rf "$VENV_DIR"
fi

if [[ ! -d "$VENV_DIR" ]]; then
  log "Creating virtual environment: $VENV_DIR"
  "$PYTHON_CMD" -m venv "$VENV_DIR"
fi

log "Upgrading pip"
"$VENV_PY" -m pip install --upgrade pip

log "Installing Telecom Agent"
"$VENV_PY" -m pip install -e "$PROJECT_DIR"

if [[ $INSTALL_PLAYWRIGHT -eq 1 ]]; then
  log "Installing Playwright Chromium"
  "$VENV_PY" -m playwright install chromium
fi

# ── Add .venv/bin to PATH (written into the shell rc file) ───────────────────
VENV_BIN="$VENV_DIR/bin"
printf -v EXPORT_LINE 'export PATH=%q:$PATH  # telecom-agent' "$VENV_BIN"

add_to_shell_rc() {
  local rc="$1"
  if [[ -f "$rc" ]] && grep -qF "$EXPORT_LINE" "$rc" 2>/dev/null; then
    log "PATH entry already present in $rc, skipping"
    return
  fi
  printf '\n# Added by telecom-agent install.sh\n%s\n' "$EXPORT_LINE" >> "$rc"
  log "Added .venv/bin to PATH -> $rc"
}

if [[ $RUN_SETUP -eq 1 ]]; then
  log "Launching telecom-agent setup"
  SETUP_EXIT=0
  PATH_ARGS=()
  TELECOM_AGENT_SETUP_SESSION="$("$VENV_PY" -c 'import uuid; print(uuid.uuid4().hex)')"
  export TELECOM_AGENT_SETUP_SESSION
  "$VENV_BIN/telecom-agent" setup || SETUP_EXIT=$?
  if [[ $SETUP_EXIT -eq 0 ]] && "$VENV_PY" -c "from telecom_agent.bootstrap import confirm_default_launch; raise SystemExit(0 if confirm_default_launch() else 20)"; then
    if [[ -f "$HOME/.zshrc" ]]; then
      add_to_shell_rc "$HOME/.zshrc"
      PATH_ARGS=(--path-configured)
    elif [[ -f "$HOME/.bash_profile" ]]; then
      add_to_shell_rc "$HOME/.bash_profile"
      PATH_ARGS=(--path-configured)
    elif [[ -f "$HOME/.bashrc" ]]; then
      add_to_shell_rc "$HOME/.bashrc"
      PATH_ARGS=(--path-configured)
    else
      log "No shell rc file found. Launch with $VENV_BIN/telecom-agent."
    fi
  fi
  "$VENV_PY" -m telecom_agent.install_messages --platform unix --python "$VENV_PY" --setup-exit "$SETUP_EXIT" "${PATH_ARGS[@]}"
  exit "$SETUP_EXIT"
fi

"$VENV_PY" -m telecom_agent.install_messages --platform unix --python "$VENV_PY"
