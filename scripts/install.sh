#!/usr/bin/env bash
# Koven 一键安装（Linux / macOS / WSL）：uv 自带 Python 3.12 → uv tool 装 CLI → koven setup。
#
# 与 scripts/install.ps1 同一套语义：不让用户先装系统 Python，也不用 pipx。
# 机器上只有 Python 3.14 也能装，因为解释器由 uv 自己下载、自己保管。
#
# 步骤（任何一步失败都打印可复制命令并以 1 退出）：
#   1) 就绪 uv：只认 <home>/runtime/uv/uv；不存在就下载官方独立版 tar.gz
#      （uv-<arch>-unknown-linux-gnu / apple-darwin）解到该目录。**不跑 astral
#      安装脚本、不写 ~/.local/bin**（那算借用用户环境）。
#   2) 拿托管解释器：uv python install --no-bin 3.12（uv 下载 CPython，落在
#      <home>/runtime/python），再在该目录里扫描真实解释器路径（不用 uv python
#      find：它会搜到用户级旧解释器）。
#   3) 装 CLI：uv tool install --python <解释器> --from <wheel 或 git 地址> koven-agent
#      所有 uv 命令都带 uv 全套变量：UV_PYTHON_INSTALL_DIR / UV_TOOL_DIR /
#      UV_TOOL_BIN_DIR / UV_CACHE_DIR 全部指向 <home>（koven 落到 <home>/bin）。
#      优先 GitHub Release 的 koven_agent-*.whl（本机 gh → GITHUB_TOKEN → 匿名），
#      拿不到时（或 --source git）退回 git+ssh 子目录源码。
#   4) 初始化：koven setup（--home / --no-desktop 透传）。
#   5) 验收：koven --version。
#
# 退出码：0 = 成功（或 --dry-run 规划完成）；1 = 某一步失败；2 = 参数/用法错误。

set -euo pipefail

REPO_SLUG="zhic49280-oss/koven"
GIT_SOURCE="git+ssh://git@github.com/zhic49280-oss/koven.git@main#subdirectory=backend"
DIST_NAME="koven-agent"
WHEEL_PATTERN="koven_agent-*.whl"
RELEASE_DOWNLOAD_BASE="https://github.com/${REPO_SLUG}/releases/download"

HOME_DIR=""
VERSION=""
WHEEL_PATH=""
SOURCE="auto"
PYTHON_SPEC="3.12"
SKIP_SETUP=0
NO_DESKTOP=0
FORCE=0
VERBOSE=0
DRY_RUN=0

STEP_TOTAL=5

format_elapsed() {
  local start_ts="$1"
  local now_ts elapsed
  now_ts=$(date +%s)
  elapsed=$((now_ts - start_ts))
  printf '%ss' "$elapsed"
}

log() { printf '%s\n' "$*"; }
step() {
  local label="$1"
  local detail="${2:-}"
  if [[ -n "$detail" ]]; then
    printf '%-22s %s\n' "$label" "$detail" >&2
  else
    printf '%s\n' "$label" >&2
  fi
}
step_done() {
  local label="$1"
  local summary="$2"
  local start_ts="$3"
  printf '%-22s %-36s done (%s)\n' "$label" "$summary" "$(format_elapsed "$start_ts")" >&2
}
ok() { printf '  ✓ %s\n' "$*" >&2; }
warn() { printf '  ! %s\n' "$*" >&2; }
err() { printf '  ✗ %s\n' "$*" >&2; }
plan() { printf '  [dry-run] %s\n' "$*" >&2; }
show_cmd() { printf '    $ %s\n' "$*" >&2; }

run_step_cmd() {
    if [ "$VERBOSE" -eq 1 ]; then
        show_cmd "$*"
        "$@"
        return $?
    fi
    local tmp_log rc=0
    tmp_log="$(mktemp "${TMPDIR:-/tmp}/koven-step.XXXXXX")"
    "$@" >"$tmp_log" 2>&1 || rc=$?
    if [ "$rc" -eq 0 ]; then
        rm -f "$tmp_log"
        return 0
    fi
    if [ -s "$tmp_log" ]; then
        tail -n 30 "$tmp_log" >&2 || true
    fi
    rm -f "$tmp_log"
    return "$rc"
}

usage() {
    cat >&2 <<'EOF'
Usage: scripts/install.sh [options]

  --home <dir>        Data root, forwarded to koven setup --home
  --version <tag>     GitHub Release version (e.g. 0.2.4 or v0.2.4; default: latest)
  --wheel <file>      Local wheel path (offline/air-gapped/prerelease install)
  --source <source>   auto (default) | release | git
  --python <ver>      uv-managed Python version (default: 3.12) or full python path
  --no-desktop        Skip desktop shell during koven setup
  --skip-setup        Install CLI only; skip koven setup
  --force             Reinstall even if the same version is already installed
  --verbose           Print toolchain paths (uv / Python / tool venv / koven bin) and command output
  --dry-run           Inspect environment and print plan without modifying files
  -h, --help          Show this help message

Examples:
  scripts/install.sh --home ~/.koven --no-desktop
  scripts/install.sh --wheel ./koven_agent-0.2.4-py3-none-any.whl
  scripts/install.sh --dry-run
EOF
}

#: Print actionable failure diagnostics and exit 1.
fail_step() {
    local step_name="$1"
    local reason="$2"
    shift 2
    err "${step_name} failed: ${reason}"
    if [ "$#" -gt 0 ]; then
        log '  Run manually to retry:' >&2
        local line
        for line in "$@"; do
            printf '    %s\n' "$line" >&2
        done
    fi
    log '  Fix the error above and re-run the installer (completed steps will be skipped).' >&2
    exit 1
}

#: Invalid argument handling -> exit 2.
arg_error() {
    err "$*"
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --home) [ "$#" -ge 2 ] || arg_error '--home requires a directory argument'; HOME_DIR="$2"; shift 2 ;;
        --home=*) HOME_DIR="${1#*=}"; shift ;;
        --version) [ "$#" -ge 2 ] || arg_error '--version requires a version argument'; VERSION="$2"; shift 2 ;;
        --version=*) VERSION="${1#*=}"; shift ;;
        --wheel) [ "$#" -ge 2 ] || arg_error '--wheel requires a file path'; WHEEL_PATH="$2"; shift 2 ;;
        --wheel=*) WHEEL_PATH="${1#*=}"; shift ;;
        --source) [ "$#" -ge 2 ] || arg_error '--source requires a value'; SOURCE="$2"; shift 2 ;;
        --source=*) SOURCE="${1#*=}"; shift ;;
        --python) [ "$#" -ge 2 ] || arg_error '--python requires a value'; PYTHON_SPEC="$2"; shift 2 ;;
        --python=*) PYTHON_SPEC="${1#*=}"; shift ;;
        --no-desktop) NO_DESKTOP=1; shift ;;
        --skip-setup) SKIP_SETUP=1; shift ;;
        --force) FORCE=1; shift ;;
        --verbose) VERBOSE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) arg_error "unknown option: $1 (--help for usage)" ;;
    esac
done

case "$SOURCE" in
    auto|release|git) ;;
    *) arg_error "--source must be auto / release / git, got: ${SOURCE}" ;;
esac

# All managed toolchain artifacts stay under RUNTIME_ROOT (self-contained).
RUNTIME_ROOT="${HOME_DIR:-${KOVEN_HOME:-$HOME/.koven}}"
UV_DIR="$RUNTIME_ROOT/runtime/uv"
UV_EXE_PATH="$UV_DIR/uv"
PYTHON_DIR="$RUNTIME_ROOT/runtime/python"
TOOL_DIR="$RUNTIME_ROOT/runtime/uv-tools"
BIN_DIR="$RUNTIME_ROOT/bin"
UV_CACHE_DIR_PATH="$RUNTIME_ROOT/cache/uv"
#: Export all uv environment variables on every invocation so uv never writes outside RUNTIME_ROOT.
export UV_PYTHON_INSTALL_DIR="$PYTHON_DIR"
export UV_TOOL_DIR="$TOOL_DIR"
export UV_TOOL_BIN_DIR="$BIN_DIR"
export UV_CACHE_DIR="$UV_CACHE_DIR_PATH"

WHEEL_FULL=""
TARGET_VERSION=""
if [ -n "$WHEEL_PATH" ]; then
    if [ ! -f "$WHEEL_PATH" ]; then
        arg_error "--wheel not found: ${WHEEL_PATH}"
    fi
    case "$WHEEL_PATH" in
        *.whl|*.WHL) ;;
        *) arg_error "--wheel must be .whl: ${WHEEL_PATH}" ;;
    esac
    WHEEL_FULL="$(cd "$(dirname "$WHEEL_PATH")" && pwd)/$(basename "$WHEEL_PATH")"
    TARGET_VERSION="$(basename "$WHEEL_FULL" | sed -n 's/^koven_agent-\([0-9][^-]*\)-.*\.whl$/\1/p')"
fi

#: python_supported 3.12 -> true; accepts 3.11–3.13 (matches requires-python).
python_supported() {
    local major minor
    major="$(printf '%s' "$1" | cut -d. -f1)"
    minor="$(printf '%s' "$1" | cut -d. -f2)"
    [ "$major" = "3" ] && [ "$minor" -ge 11 ] && [ "$minor" -le 13 ]
}

PYTHON_EXE=""
if [ -n "$PYTHON_SPEC" ]; then
    case "$PYTHON_SPEC" in
        */*|*.exe)
            if [ ! -f "$PYTHON_SPEC" ]; then
                arg_error "--python path not found: ${PYTHON_SPEC}"
            fi
            PYTHON_EXE="$PYTHON_SPEC"
            ;;
        *)
            if ! printf '%s' "$PYTHON_SPEC" | grep -Eq '^[0-9]+\.[0-9]+(\.[0-9]+)?$'; then
                arg_error "--python accepts a version (e.g. 3.12) or full interpreter path, got: ${PYTHON_SPEC}"
            fi
            if ! python_supported "$PYTHON_SPEC"; then
                arg_error "--python ${PYTHON_SPEC} is outside 3.11–3.13 (backend/pyproject.toml requires-python = '>=3.11,<3.14')"
            fi
            ;;
    esac
fi

log 'koven-agent installer (self-managed uv + Python 3.12 + koven setup)'
log "  home: ${RUNTIME_ROOT}"
if [ "$DRY_RUN" -eq 1 ]; then log '  dry-run: inspection & plan only (no files modified)'; fi
if [ -n "$VERSION" ]; then
    case "$VERSION" in
        v*) log "  target: ${VERSION}" ;;
        *) log "  target: v${VERSION}" ;;
    esac
fi

#: 自管 uv：只看 <home>/runtime/uv，不读 PATH / ~/.local/bin。
find_uv() {
    if [ -x "$UV_EXE_PATH" ]; then
        printf '%s\n' "$UV_EXE_PATH"
        return 0
    fi
    return 1
}

#: uv 能不能跑（只看退出码）。
uv_usable() {
    [ -n "$1" ] && "$1" --version >/dev/null 2>&1
}

#: 当前平台的 uv 官方独立包地址（Linux / macOS 都是 tar.gz）。
uv_standalone_url() {
    local os arch
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"
    arch="$(uname -m | tr '[:upper:]' '[:lower:]')"
    case "$arch" in
        arm64|aarch64) arch='aarch64' ;;
        *) arch='x86_64' ;;
    esac
    case "$os" in
        darwin*) printf 'https://github.com/astral-sh/uv/releases/latest/download/uv-%s-apple-darwin.tar.gz' "$arch" ;;
        *) printf 'https://github.com/astral-sh/uv/releases/latest/download/uv-%s-unknown-linux-gnu.tar.gz' "$arch" ;;
    esac
}

#: 把 uv 官方独立版下载并解到 <home>/runtime/uv；不跑 astral 安装脚本。
install_uv() {
    if ! command -v curl >/dev/null 2>&1; then
        warn 'curl not found; download uv manually into '"$UV_DIR"
        return 1
    fi
    local url cache archive staging binary
    url="$(uv_standalone_url)"
    cache="$RUNTIME_ROOT/cache"
    archive="$cache/$(basename "$url")"
    staging="$cache/.uv-staging-$$"
    mkdir -p "$UV_DIR" "$cache" "$staging" || return 1
    if [ "$VERBOSE" -eq 1 ]; then show_cmd "curl -fsSL -o $archive $url"; fi
    if ! curl -fsSL -o "$archive" "$url"; then
        warn "failed to download uv: $url"
        rm -rf "$staging"
        return 1
    fi
    if ! tar -xzf "$archive" -C "$staging"; then
        warn "failed to extract uv archive: $archive"
        rm -f "$archive"
        rm -rf "$staging"
        return 1
    fi
    binary="$(find "$staging" -type f -name uv -perm -u+x | head -n 1 || true)"
    if [ -z "$binary" ]; then
        warn "uv binary not found after extracting archive ($staging)"
        rm -f "$archive"
        rm -rf "$staging"
        return 1
    fi
    cp "$binary" "$UV_EXE_PATH" && chmod 0755 "$UV_EXE_PATH"
    rm -f "$archive"
    rm -rf "$staging"
    uv_usable "$UV_EXE_PATH"
}

#: 在 <home>/runtime/python 里找 uv 托管的解释器。
#: **不用 `uv python find`**：它会搜到用户级 ~/.local/share/uv/python 里的旧解释器，
#: 结果就是「以为装在家目录、实际仍在用用户环境」。
resolve_managed_python() {
    local cand
    [ -d "$PYTHON_DIR" ] || return 1
    cand="$(find "$PYTHON_DIR" -maxdepth 4 -type f -name 'python3*' -path '*/bin/*' 2>/dev/null | sort | head -n 1)"
    if [ -z "$cand" ]; then
        cand="$(find "$PYTHON_DIR" -maxdepth 3 -type f -name 'python.exe' 2>/dev/null | sort | head -n 1)"
    fi
    [ -n "$cand" ] || return 1
    printf '%s\n' "$cand"
}

#: uv tool list 里的已装版本（首行形如 `koven-agent v0.2.4`）。
installed_tool_version() {
    local uv_exe="$1"
    "$uv_exe" tool list 2>/dev/null | awk -v name="$DIST_NAME" '
        $1 == name {
            v = $2
            sub(/^v/, "", v)
            print v
            exit
        }' || true
}

#: Release tag 归一化。
release_tag() {
    if [ -z "$VERSION" ]; then
        printf '%s' ''
        return 0
    fi
    case "$VERSION" in
        v*) printf '%s' "$VERSION" ;;
        [0-9]*) printf 'v%s' "$VERSION" ;;
        *) printf '%s' "$VERSION" ;;
    esac
}

#: 从 GitHub Release 取 wheel：gh → GITHUB_TOKEN → 匿名。成功时输出 wheel 路径。
download_release_wheel() {
    local dest_dir="$1"
    local tag api token asset_url name
    tag="$(release_tag)"

    # 1) 本机 gh（私有仓库只要 gh auth login 过就能下）
    if command -v gh >/dev/null 2>&1; then
        if [ -n "$tag" ]; then
            gh release download "$tag" --repo "$REPO_SLUG" --pattern "$WHEEL_PATTERN" --dir "$dest_dir" --clobber >/dev/null 2>&1 || true
        else
            gh release download --repo "$REPO_SLUG" --pattern "$WHEEL_PATTERN" --dir "$dest_dir" --clobber >/dev/null 2>&1 || true
        fi
        name="$(ls -1 "$dest_dir"/$WHEEL_PATTERN 2>/dev/null | sort | tail -n 1 || true)"
        if [ -n "$name" ] && [ -s "$name" ]; then
            printf '%s\n' "$name"
            return 0
        fi
    fi

    # 2) GITHUB_TOKEN / 3) 匿名：都从 GitHub API 里挑 wheel 资产
    api="https://api.github.com/repos/${REPO_SLUG}/releases/latest"
    if [ -n "$tag" ]; then
        api="https://api.github.com/repos/${REPO_SLUG}/releases/tags/${tag}"
    fi
    token="${GITHUB_TOKEN:-}"
    if [ -n "$token" ]; then
        asset_url="$(curl -fsSL -H "Authorization: Bearer ${token}" -H 'Accept: application/vnd.github+json' \
            -H 'User-Agent: koven-install-sh' "$api" \
            | tr ',' '\n' | grep 'browser_download_url' | grep 'koven_agent-' | head -n 1 \
            | sed -n 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' || true)"
    else
        asset_url="$(curl -fsSL -H 'User-Agent: koven-install-sh' "$api" \
            | tr ',' '\n' | grep 'browser_download_url' | grep 'koven_agent-' | head -n 1 \
            | sed -n 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' || true)"
    fi
    if [ -z "$asset_url" ]; then
        return 1
    fi
    name="${dest_dir}/$(basename "$asset_url")"
    if [ -n "$token" ]; then
        curl -fsSL -H "Authorization: Bearer ${token}" -o "$name" "$asset_url" || return 1
    else
        curl -fsSL -o "$name" "$asset_url" || return 1
    fi
    if [ -s "$name" ]; then
        printf '%s\n' "$name"
        return 0
    fi
    return 1
}


# === 1. uv ===
STEP_TS=$(date +%s)
step '[1/5] runtime/uv' 'checking managed uv'
UV_EXE="$(find_uv || true)"
UV_USABLE=0
if uv_usable "$UV_EXE"; then
    UV_USABLE=1
    step_done '[1/5] runtime/uv' "$("$UV_EXE" --version) (cached)" "$STEP_TS"
else
    if [ -n "$UV_EXE" ]; then
        warn "${UV_EXE} failed to run; reinstalling standalone uv"
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        log '==> uv not installed: would download standalone archive' >&2
        plan "download $(uv_standalone_url)"
        plan "extract uv -> ${UV_DIR}/uv"
        UV_EXE="$UV_EXE_PATH"
    else
        if ! install_uv; then
            fail_step '[1/5] runtime/uv' "failed to download standalone uv ($(uv_standalone_url))" \
                "curl -fsSL -o uv.tar.gz \"$(uv_standalone_url)\"" \
                "mkdir -p \"$UV_DIR\" && tar -xzf uv.tar.gz -C \"$UV_DIR\" --strip-components=1" \
                "# Re-run this installer after placing uv at ${UV_EXE_PATH}"
        fi
        UV_EXE="$UV_EXE_PATH"
        if ! uv_usable "$UV_EXE"; then
            fail_step '[1/5] runtime/uv' "${UV_EXE} failed self-check after install" \
                "\"$UV_EXE\" --version"
        fi
        UV_USABLE=1
        step_done '[1/5] runtime/uv' "installed -> ${UV_EXE}" "$STEP_TS"
    fi
fi
#: Prepend BIN_DIR to PATH for this session so bare `koven` resolves to the managed binary.
export PATH="$BIN_DIR:$PATH"


# === 2. uv managed Python ===
STEP_TS=$(date +%s)
step '[2/5] runtime/python' "checking Python ${PYTHON_SPEC}"
if [ -n "$PYTHON_EXE" ]; then
    if ! "$PYTHON_EXE" -c 'import sys' >/dev/null 2>&1; then
        fail_step '[2/5] runtime/python' "--python interpreter failed to run: ${PYTHON_EXE}" \
            "${PYTHON_EXE} --version" \
            'uv python install 3.12'
    fi
    PY_VERSION="$("$PYTHON_EXE" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if ! python_supported "$PY_VERSION"; then
        fail_step '[2/5] runtime/python' "--python is ${PY_VERSION}, requires 3.11–3.13" 'uv python install 3.12'
    fi
    step_done '[2/5] runtime/python' "Python ${PY_VERSION} (explicit)" "$STEP_TS"
else
    MANAGED=""
    if [ "$UV_USABLE" -eq 1 ] || [ "$DRY_RUN" -eq 0 ]; then
        MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
    fi
    if [ -z "$MANAGED" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log "==> dry-run: Python ${PYTHON_SPEC} missing, would install via uv" >&2
            plan "$UV_EXE python install --no-bin $PYTHON_SPEC"
            MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
        else
            PY_INSTALL_CODE=0
            run_step_cmd "$UV_EXE" python install --no-bin "$PYTHON_SPEC" || PY_INSTALL_CODE=$?
            if [ "$PY_INSTALL_CODE" -ne 0 ]; then
                fail_step '[2/5] runtime/python' "uv python install exited ${PY_INSTALL_CODE}" \
                    "$UV_EXE python install --no-bin $PYTHON_SPEC" \
                    "find \"$PYTHON_DIR\" -name 'python3*' -type f" \
                    '# If behind a proxy/mirror, check HTTPS_PROXY'
            fi
            MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
        fi
        if [ -z "$MANAGED" ]; then
            if [ "$DRY_RUN" -eq 1 ]; then
                MANAGED="<uv-managed Python ${PYTHON_SPEC}>"
            else
                fail_step '[2/5] runtime/python' "python interpreter missing under ${PYTHON_DIR} after install" \
                    "$UV_EXE python install --no-bin $PYTHON_SPEC" \
                    "find \"$PYTHON_DIR\" -name 'python3*' -type f"
            fi
        elif [ "$DRY_RUN" -eq 0 ]; then
            step_done '[2/5] runtime/python' "installed Python ${PYTHON_SPEC}" "$STEP_TS"
        fi
    else
        step_done '[2/5] runtime/python' "Python ${PYTHON_SPEC} (cached)" "$STEP_TS"
    fi
    PYTHON_EXE="$MANAGED"
fi

# === 3. koven-agent CLI ===
STEP_TS=$(date +%s)
step '[3/5] koven-agent' 'resolving package source'
WHEEL_SOURCE=""
SOURCE_PENDING=0
RELEASE_TMP=""
if [ -n "$WHEEL_FULL" ]; then
    WHEEL_SOURCE="$WHEEL_FULL"
    if [ -n "$TARGET_VERSION" ]; then
        ok "source: local wheel ${WHEEL_FULL} (version ${TARGET_VERSION})"
    else
        ok "source: local wheel ${WHEEL_FULL} (version unknown)"
    fi
elif [ "$SOURCE" = "git" ]; then
    WHEEL_SOURCE="$GIT_SOURCE"
    ok "source: git ${GIT_SOURCE}"
else
    if [ "$DRY_RUN" -eq 1 ]; then
        log '==> plan: fetch release wheel from GitHub Releases (not downloaded in dry-run)' >&2
        plan "1) gh release download --repo ${REPO_SLUG} --pattern \"${WHEEL_PATTERN}\" -D <temp-dir>"
        plan "   asset URL: ${RELEASE_DOWNLOAD_BASE}/<tag>/koven_agent-<version>-py3-none-any.whl"
        plan '2) GITHUB_TOKEN + GitHub API release asset lookup'
        plan '3) unauthenticated GitHub API (public repository)'
        if [ "$SOURCE" = "auto" ]; then
            plan "fallback -> git source: ${GIT_SOURCE}"
        else
            plan 'if unavailable -> fail (--source release disables git fallback)'
        fi
        SOURCE_PENDING=1
    else
        RELEASE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/koven-install-wheel.XXXXXX")"
        trap 'rm -rf "${RELEASE_TMP:-}"' EXIT
        WHEEL_SOURCE="$(download_release_wheel "$RELEASE_TMP" || true)"
        if [ -n "$WHEEL_SOURCE" ] && [ -f "$WHEEL_SOURCE" ]; then
            TARGET_VERSION="$(basename "$WHEEL_SOURCE" | sed -n 's/^koven_agent-\([0-9][^-]*\)-.*\.whl$/\1/p')"
            if [ -n "$TARGET_VERSION" ]; then
                ok "source: GitHub Release wheel ${WHEEL_SOURCE} (version ${TARGET_VERSION})"
            else
                ok "source: GitHub Release wheel ${WHEEL_SOURCE} (version unknown)"
            fi
        else
            WHEEL_SOURCE=""
            if [ "$SOURCE" = "release" ]; then
                fail_step '[3/5] koven-agent' '--source release requires a GitHub Release wheel' \
                    "gh release download --repo ${REPO_SLUG} --pattern \"${WHEEL_PATTERN}\" -D ." \
                    "uv tool install --python \"${PYTHON_EXE}\" --from ./koven_agent-<version>-py3-none-any.whl ${DIST_NAME}" \
                    "uv tool install --python \"${PYTHON_EXE}\" --from \"${GIT_SOURCE}\" ${DIST_NAME}"
            fi
            WHEEL_SOURCE="$GIT_SOURCE"
            ok "fallback source: git ${GIT_SOURCE}"
        fi
    fi
fi

INSTALLED_VERSION=""
if [ "$DRY_RUN" -eq 0 ] && [ "$UV_USABLE" -eq 1 ]; then
    INSTALLED_VERSION="$(installed_tool_version "$UV_EXE")"
fi
if [ -n "$INSTALLED_VERSION" ]; then
    ok "installed: ${DIST_NAME} ${INSTALLED_VERSION}"
fi

INSTALL_ACTION='install'
if [ -n "$INSTALLED_VERSION" ]; then
    if [ "$FORCE" -eq 1 ]; then
        INSTALL_ACTION='reinstall'
    elif [ -n "$TARGET_VERSION" ] && [ "$INSTALLED_VERSION" = "$TARGET_VERSION" ]; then
        INSTALL_ACTION='skip'
    else
        INSTALL_ACTION='upgrade'
    fi
fi

if [ "$SOURCE_PENDING" -eq 1 ]; then
    FORCE_ARG=""
    if [ "$INSTALL_ACTION" != "install" ]; then FORCE_ARG=" --force"; fi
    plan "on release wheel: ${UV_EXE} tool install --python \"${PYTHON_EXE}\"${FORCE_ARG} --from <downloaded koven_agent-*.whl> ${DIST_NAME}"
    if [ "$SOURCE" = "auto" ]; then
        plan "on git fallback:   ${UV_EXE} tool install --python \"${PYTHON_EXE}\"${FORCE_ARG} --from ${GIT_SOURCE} ${DIST_NAME}"
    fi
elif [ -n "$WHEEL_SOURCE" ]; then
    INSTALL_ARGV=("$UV_EXE" tool install --python "$PYTHON_EXE")
    if [ "$INSTALL_ACTION" != "install" ]; then INSTALL_ARGV+=(--force); fi
    INSTALL_ARGV+=(--from "$WHEEL_SOURCE" "$DIST_NAME")

    if [ "$INSTALL_ACTION" = "skip" ]; then
        step_done '[3/5] koven-agent' "${INSTALLED_VERSION} already installed, skipped (--force to reinstall)" "$STEP_TS"
    elif [ "$DRY_RUN" -eq 1 ]; then
        plan "will run: $(printf '%q ' "${INSTALL_ARGV[@]}")"
    else
        if ! run_step_cmd "${INSTALL_ARGV[@]}"; then
            fail_step '[3/5] koven-agent' 'uv tool install returned non-zero exit' \
                "$(printf '%q ' "${INSTALL_ARGV[@]}")" \
                "uv python install --no-bin ${PYTHON_SPEC}" \
                "uv tool install --python \"${PYTHON_EXE}\" --from \"${GIT_SOURCE}\" ${DIST_NAME}" \
                'uv tool dir --bin' \
                '# Check uv output above (network / PyPI / repository access)'
        fi
        step_done '[3/5] koven-agent' "installed ${TARGET_VERSION:-$DIST_NAME}" "$STEP_TS"
    fi
else
    plan 'no package source selected (pass --wheel or --source)'
fi

# === 4. koven setup ===
STEP_TS=$(date +%s)
step '[4/5] setup' 'initializing home & runtimes'
KOVEN_EXE=""
if [ -x "$BIN_DIR/koven" ]; then
    KOVEN_EXE="$BIN_DIR/koven"
fi
if [ -z "$KOVEN_EXE" ] && { [ "$UV_USABLE" -eq 1 ] || [ "$DRY_RUN" -eq 0 ]; }; then
    KOVEN_EXE="$(command -v koven || true)"
fi
if [ -z "$KOVEN_EXE" ] && [ "$UV_USABLE" -eq 1 ]; then
    UV_BIN_DIR="$("$UV_EXE" tool dir --bin 2>/dev/null || true)"
    if [ -n "$UV_BIN_DIR" ] && [ -x "${UV_BIN_DIR}/koven" ]; then
        KOVEN_EXE="${UV_BIN_DIR}/koven"
    fi
fi
if [ -z "$KOVEN_EXE" ]; then
    if [ "$DRY_RUN" -eq 1 ]; then
        KOVEN_EXE='koven'
    else
        UV_BIN_HINT="$("$UV_EXE" tool dir --bin 2>/dev/null || printf '%s' "$BIN_DIR")"
        fail_step '[4/5] setup' "uv tool install finished but koven binary was not found in ${BIN_DIR}" \
            'uv tool dir --bin' \
            "uv tool install --python \"<uv-managed Python ${PYTHON_SPEC}>\" --from \"${GIT_SOURCE}\" ${DIST_NAME}" \
            'koven --version' \
            "# Add ${UV_BIN_HINT} to PATH (~/.bashrc or ~/.zshrc) and open a new terminal"
    fi
fi

if [ "$SKIP_SETUP" -eq 1 ]; then
    step_done '[4/5] setup' 'skipped (--skip-setup)' "$STEP_TS"
else
    SETUP_ARGV=("$KOVEN_EXE" setup)
    if [ -n "$HOME_DIR" ]; then SETUP_ARGV+=(--home "$HOME_DIR"); fi
    if [ "$NO_DESKTOP" -eq 1 ]; then SETUP_ARGV+=(--no-desktop); fi
    if [ "$DRY_RUN" -eq 1 ]; then
        plan "will run: $(printf '%q ' "${SETUP_ARGV[@]}")"
    else
        if ! run_step_cmd "${SETUP_ARGV[@]}"; then
            fail_step '[4/5] setup' 'koven setup exited non-zero' \
                "$(printf '%q ' "${SETUP_ARGV[@]}")" \
                "$(printf '%q ' "$KOVEN_EXE" setup-browser)" \
                "$(printf '%q ' "$KOVEN_EXE" doctor)"
        fi
        step_done '[4/5] setup' 'home / secrets / runtimes' "$STEP_TS"
    fi
fi

# === 5. verify ===
STEP_TS=$(date +%s)
step '[5/5] verify' 'checking koven CLI'
if [ "$DRY_RUN" -eq 1 ]; then
    plan 'will run: koven --version'
    log ''
    log 'Dry-run complete: no files were modified. Re-run without --dry-run to apply.'
    exit 0
fi

if ! VERSION_TEXT="$("$KOVEN_EXE" --version 2>&1)"; then
    fail_step '[5/5] verify' 'koven --version returned non-zero exit' \
        "$(printf '%q ' "$KOVEN_EXE" --version)" \
        '# Add uv bin directory to PATH and open a new terminal'
fi
step_done '[5/5] verify' "koven --version: ${VERSION_TEXT}" "$STEP_TS"

log ''
NEW_VERSION="${VERSION_TEXT#koven }"
if [ -n "$INSTALLED_VERSION" ] && [ "$INSTALLED_VERSION" != "$NEW_VERSION" ]; then
    log "✓ Koven ready (${INSTALLED_VERSION} -> ${NEW_VERSION})"
else
    log "✓ Koven ${NEW_VERSION} ready"
fi
log '  koven doctor   # diagnostics'
log '  koven serve    # start server + Web UI'
if [ "$VERBOSE" -eq 1 ]; then
    log ''
    log "Toolchain (${RUNTIME_ROOT}):"
    log "  uv:         $UV_EXE_PATH"
    log "  Python:     $PYTHON_DIR"
    log "  tool venv:  $TOOL_DIR"
    log "  koven bin:  $BIN_DIR"
fi
log ''
log '  koven update   # upgrade CLI'
if ! command -v koven >/dev/null 2>&1; then
    log "Note: koven is not on PATH yet; open a new terminal or add ${BIN_DIR} to PATH."
fi
exit 0
