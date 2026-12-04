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

log() { printf '%s\n' "$*"; }
step() { printf '\n=== %s ===\n' "$*" >&2; }
ok() { printf '[OK] %s\n' "$*" >&2; }
warn() { printf '[警告] %s\n' "$*" >&2; }
err() { printf '[失败] %s\n' "$*" >&2; }
plan() { printf '  [DryRun] %s\n' "$*" >&2; }
show_cmd() { printf '    $ %s\n' "$*" >&2; }

usage() {
    cat >&2 <<'EOF'
用法：scripts/install.sh [选项]

  --home <目录>       数据根，透传给 koven setup --home
  --version <标签>    指定 Release 版本（如 0.2.4 或 v0.2.4，默认最新）
  --wheel <文件>      本地 wheel 全路径（离线/内网/内测）
  --source <来源>     auto（默认）| release | git
  --python <版本>     uv 托管的解释器版本（默认 3.12；或 python 可执行文件全路径）
  --no-desktop        koven setup 跳过桌面壳
  --skip-setup        只装 CLI，不跑 koven setup
  --force             已装同版本也重装
  --verbose           额外打印工具链落点（uv / Python / tool venv / koven 路径）
  --dry-run           只探测并打印计划，不动系统
  -h, --help          显示本帮助

示例：
  scripts/install.sh --home ~/.koven --no-desktop
  scripts/install.sh --wheel ./koven_agent-0.2.4-py3-none-any.whl
  scripts/install.sh --dry-run
EOF
}

#: 某一步失败：打印原因 + 可复制命令，统一 exit 1。
fail_step() {
    local step_name="$1"
    local reason="$2"
    shift 2
    err "${step_name}失败：${reason}"
    if [ "$#" -gt 0 ]; then
        log '  可以手动执行（复制即用）：' >&2
        local line
        for line in "$@"; do
            printf '    %s\n' "$line" >&2
        done
    fi
    log '  修好后重跑同一条安装命令即可（已完成的步骤会跳过）。' >&2
    exit 1
}

#: 参数错误统一 exit 2。
arg_error() {
    err "$*"
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --home) [ "$#" -ge 2 ] || arg_error '--home 需要一个目录参数'; HOME_DIR="$2"; shift 2 ;;
        --home=*) HOME_DIR="${1#*=}"; shift ;;
        --version) [ "$#" -ge 2 ] || arg_error '--version 需要一个版本参数'; VERSION="$2"; shift 2 ;;
        --version=*) VERSION="${1#*=}"; shift ;;
        --wheel) [ "$#" -ge 2 ] || arg_error '--wheel 需要一个文件参数'; WHEEL_PATH="$2"; shift 2 ;;
        --wheel=*) WHEEL_PATH="${1#*=}"; shift ;;
        --source) [ "$#" -ge 2 ] || arg_error '--source 需要一个值'; SOURCE="$2"; shift 2 ;;
        --source=*) SOURCE="${1#*=}"; shift ;;
        --python) [ "$#" -ge 2 ] || arg_error '--python 需要一个值'; PYTHON_SPEC="$2"; shift 2 ;;
        --python=*) PYTHON_SPEC="${1#*=}"; shift ;;
        --no-desktop) NO_DESKTOP=1; shift ;;
        --skip-setup) SKIP_SETUP=1; shift ;;
        --force) FORCE=1; shift ;;
        --verbose) VERBOSE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) arg_error "未知参数：$1（--help 看用法）" ;;
    esac
done

case "$SOURCE" in
    auto|release|git) ;;
    *) arg_error "--source 只接受 auto / release / git，收到：${SOURCE}" ;;
esac

# 工具链全部收进数据根（与 Node/浏览器同一套语义）：uv 本体、托管解释器、
# uv tool venv、koven 命令目录、缓存，一个都不借用户环境（~/.local/bin、
# ~/.local/share/uv）。必须放在参数解析之后：--home 会改变落点。
RUNTIME_ROOT="${HOME_DIR:-${DEV_SWARM_HOME:-$HOME/.koven}}"
UV_DIR="$RUNTIME_ROOT/runtime/uv"
UV_EXE_PATH="$UV_DIR/uv"
PYTHON_DIR="$RUNTIME_ROOT/runtime/python"
TOOL_DIR="$RUNTIME_ROOT/runtime/uv-tools"
BIN_DIR="$RUNTIME_ROOT/bin"
UV_CACHE_DIR_PATH="$RUNTIME_ROOT/cache/uv"
#: 每条 uv 命令都必须带着这一套；少一个就会写回用户级目录。
export UV_PYTHON_INSTALL_DIR="$PYTHON_DIR"
export UV_TOOL_DIR="$TOOL_DIR"
export UV_TOOL_BIN_DIR="$BIN_DIR"
export UV_CACHE_DIR="$UV_CACHE_DIR_PATH"

WHEEL_FULL=""
TARGET_VERSION=""
if [ -n "$WHEEL_PATH" ]; then
    if [ ! -f "$WHEEL_PATH" ]; then
        arg_error "--wheel 不存在：${WHEEL_PATH}"
    fi
    case "$WHEEL_PATH" in
        *.whl|*.WHL) ;;
        *) arg_error "--wheel 不是 .whl：${WHEEL_PATH}" ;;
    esac
    WHEEL_FULL="$(cd "$(dirname "$WHEEL_PATH")" && pwd)/$(basename "$WHEEL_PATH")"
    TARGET_VERSION="$(basename "$WHEEL_FULL" | sed -n 's/^koven_agent-\([0-9][^-]*\)-.*\.whl$/\1/p')"
fi

#: python_supported 3.12 → true；只认 3.11–3.13（与 requires-python 一致）。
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
                arg_error "--python 路径不存在：${PYTHON_SPEC}"
            fi
            PYTHON_EXE="$PYTHON_SPEC"
            ;;
        *)
            if ! printf '%s' "$PYTHON_SPEC" | grep -Eq '^[0-9]+\.[0-9]+(\.[0-9]+)?$'; then
                arg_error "--python 只接受版本号（如 3.12）或解释器全路径，收到：${PYTHON_SPEC}"
            fi
            if ! python_supported "$PYTHON_SPEC"; then
                arg_error "--python ${PYTHON_SPEC} 不在 3.11–3.13 内（backend/pyproject.toml 的 requires-python = '>=3.11,<3.14'）"
            fi
            ;;
    esac
fi

log 'Koven 一键安装（uv 自带 Python 3.12 + uv tool install + koven setup）'
if [ "$DRY_RUN" -eq 1 ]; then log '模式：DryRun（只探测与打印计划，不修改系统）'; fi
if [ -n "$VERSION" ]; then
    case "$VERSION" in
        v*) log "目标版本：${VERSION}" ;;
        *) log "目标版本：v${VERSION}" ;;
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
        warn '没有 curl：请自行下载 uv 后放到 '"$UV_DIR"
        return 1
    fi
    local url cache archive staging binary
    url="$(uv_standalone_url)"
    cache="$RUNTIME_ROOT/cache"
    archive="$cache/$(basename "$url")"
    staging="$cache/.uv-staging-$$"
    mkdir -p "$UV_DIR" "$cache" "$staging" || return 1
    log "==> $url" >&2
    if ! curl -fsSL -o "$archive" "$url"; then
        warn "下载 uv 失败：$url"
        rm -rf "$staging"
        return 1
    fi
    if ! tar -xzf "$archive" -C "$staging"; then
        warn "解压 uv 失败：$archive"
        rm -f "$archive"
        rm -rf "$staging"
        return 1
    fi
    binary="$(find "$staging" -type f -name uv -perm -u+x | head -n 1 || true)"
    if [ -z "$binary" ]; then
        warn "解压后找不到 uv 可执行文件（$staging）"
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
            | sed 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"//; s/"$//' || true)"
    else
        asset_url="$(curl -fsSL -H 'User-Agent: koven-install-sh' "$api" \
            | tr ',' '\n' | grep 'browser_download_url' | grep 'koven_agent-' | head -n 1 \
            | sed 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"//; s/"$//' || true)"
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
step '1. 就绪 uv（下载到 <home>/runtime/uv；不调用全局安装器）'
UV_EXE="$(find_uv || true)"
UV_USABLE=0
if uv_usable "$UV_EXE"; then
    UV_USABLE=1
    ok "uv：$("$UV_EXE" --version)（${UV_EXE}）"
else
    if [ -n "$UV_EXE" ]; then
        warn "${UV_EXE} 跑不起来；按未安装处理，重新下载"
    fi
    if [ "$DRY_RUN" -eq 1 ]; then
        log '==> uv 未安装：实跑时下载官方独立版' >&2
        plan "下载 $(uv_standalone_url)"
        plan "解压 uv 到 ${UV_DIR}/uv"
        UV_EXE="$UV_EXE_PATH"
    else
        log '==> uv 未安装，下载到 <home>' >&2
        if ! install_uv; then
            fail_step 'uv 安装' "下载 uv 官方独立包失败（$(uv_standalone_url)）" \
                "curl -fsSL -o uv.tar.gz \"$(uv_standalone_url)\"" \
                "mkdir -p \"$UV_DIR\" && tar -xzf uv.tar.gz -C \"$UV_DIR\" --strip-components=1" \
                "# 解压出的 uv 放到 ${UV_EXE_PATH} 后重跑本脚本"
        fi
        UV_EXE="$UV_EXE_PATH"
        if ! uv_usable "$UV_EXE"; then
            fail_step 'uv 安装' "装完 ${UV_EXE} 仍然跑不起来" \
                "\"$UV_EXE\" --version"
        fi
        UV_USABLE=1
        ok "uv 已就绪：${UV_EXE}"
    fi
fi
#: koven 命令目录排在 PATH 最前：本次安装里裸 `koven` 命中我们装的那份。
export PATH="$BIN_DIR:$PATH"


# === 2. uv 托管的 Python ===
step '2. 拿 uv 托管的 Python（不依赖系统 Python）'
if [ -n "$PYTHON_EXE" ]; then
    if ! "$PYTHON_EXE" -c 'import sys' >/dev/null 2>&1; then
        fail_step 'Python 检查' "--python 指定的解释器跑不起来：${PYTHON_EXE}" \
            "${PYTHON_EXE} --version" \
            'uv python install 3.12'
    fi
    PY_VERSION="$("$PYTHON_EXE" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    if ! python_supported "$PY_VERSION"; then
        fail_step 'Python 检查' "--python 是 ${PY_VERSION}，需要 3.11–3.13" 'uv python install 3.12'
    fi
    ok "Python：${PY_VERSION}（${PYTHON_EXE}，显式指定）"
else
    MANAGED=""
    if [ "$UV_USABLE" -eq 1 ] || [ "$DRY_RUN" -eq 0 ]; then
        MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
    fi
    if [ -z "$MANAGED" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
            log "==> DryRun：未安装 Python ${PYTHON_SPEC}，实跑时由 uv 下载" >&2
            plan "$UV_EXE python install --no-bin $PYTHON_SPEC"
            MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
        else
            log "==> uv python install --no-bin ${PYTHON_SPEC}（uv 自己下载 CPython，不碰系统 Python）" >&2
            PY_INSTALL_CODE=0
            "$UV_EXE" python install --no-bin "$PYTHON_SPEC" || PY_INSTALL_CODE=$?
            if [ "$PY_INSTALL_CODE" -ne 0 ]; then
                fail_step 'Python 安装' "uv python install 退出码 ${PY_INSTALL_CODE}" \
                    "$UV_EXE python install --no-bin $PYTHON_SPEC" \
                    "find \"$PYTHON_DIR\" -name 'python3*' -type f" \
                    '# 网络受限时检查代理（HTTPS_PROXY）'
            fi
            MANAGED="$(resolve_managed_python "$UV_EXE" "$PYTHON_SPEC" || true)"
        fi
        if [ -z "$MANAGED" ]; then
            if [ "$DRY_RUN" -eq 1 ]; then
                MANAGED="<uv 托管的 ${PYTHON_SPEC} 解释器>"
            else
                fail_step 'Python 安装' "装完 ${PYTHON_DIR} 里仍没有解释器" \
                    "$UV_EXE python install --no-bin $PYTHON_SPEC" \
                    "find \"$PYTHON_DIR\" -name 'python3*' -type f"
            fi
        elif [ "$DRY_RUN" -eq 0 ]; then
            ok "Python：uv 托管 ${PYTHON_SPEC}（${MANAGED}）"
        fi
    else
        ok "Python：uv 托管 ${PYTHON_SPEC}（${MANAGED}）"
    fi
    PYTHON_EXE="$MANAGED"
fi

# === 3. 安装 CLI ===
step '3. 安装 CLI（uv tool install：koven-agent → koven）'
WHEEL_SOURCE=""
SOURCE_PENDING=0
RELEASE_TMP=""
if [ -n "$WHEEL_FULL" ]; then
    WHEEL_SOURCE="$WHEEL_FULL"
    if [ -n "$TARGET_VERSION" ]; then
        ok "来源：本地 wheel ${WHEEL_FULL}（版本 ${TARGET_VERSION}）"
    else
        ok "来源：本地 wheel ${WHEEL_FULL}（版本 未知）"
    fi
elif [ "$SOURCE" = "git" ]; then
    WHEEL_SOURCE="$GIT_SOURCE"
    ok "来源：git 源码 ${GIT_SOURCE}"
else
    if [ "$DRY_RUN" -eq 1 ]; then
        log '==> 计划：从 GitHub Release 取 wheel（DryRun 未下载）' >&2
        plan "1) gh release download --repo ${REPO_SLUG} --pattern \"${WHEEL_PATTERN}\" -D <临时目录>"
        plan "   下载地址就是 Release 资产 URL：${RELEASE_DOWNLOAD_BASE}/<tag>/koven_agent-<版本>-py3-none-any.whl"
        plan '   （私有仓库需要 GITHUB_TOKEN；有本机 gh 登录时走上面第 1 条）'
        plan '2) GITHUB_TOKEN + GitHub API 选资产'
        plan '3) 匿名 GitHub API（仓库公开后）'
        if [ "$SOURCE" = "auto" ]; then
            plan "以上都拿不到 → 回退 git 源码：${GIT_SOURCE}"
        else
            plan '以上都拿不到 → 直接失败（--source release 不回退 git）'
        fi
        SOURCE_PENDING=1
    else
        RELEASE_TMP="$(mktemp -d "${TMPDIR:-/tmp}/koven-install-wheel.XXXXXX")"
        trap 'rm -rf "${RELEASE_TMP:-}"' EXIT
        log '==> 尝试从 GitHub Release 取 wheel' >&2
        WHEEL_SOURCE="$(download_release_wheel "$RELEASE_TMP" || true)"
        if [ -n "$WHEEL_SOURCE" ] && [ -f "$WHEEL_SOURCE" ]; then
            TARGET_VERSION="$(basename "$WHEEL_SOURCE" | sed -n 's/^koven_agent-\([0-9][^-]*\)-.*\.whl$/\1/p')"
            if [ -n "$TARGET_VERSION" ]; then
                ok "来源：GitHub Release wheel ${WHEEL_SOURCE}（版本 ${TARGET_VERSION}）"
            else
                ok "来源：GitHub Release wheel ${WHEEL_SOURCE}（版本 未知）"
            fi
        else
            WHEEL_SOURCE=""
            if [ "$SOURCE" = "release" ]; then
                fail_step 'CLI 安装' '按 --source release 只允许 Release wheel，但没拿到' \
                    "gh release download --repo ${REPO_SLUG} --pattern \"${WHEEL_PATTERN}\" -D ." \
                    "uv tool install --python \"${PYTHON_EXE}\" --from ./koven_agent-<版本>-py3-none-any.whl ${DIST_NAME}" \
                    "uv tool install --python \"${PYTHON_EXE}\" --from \"${GIT_SOURCE}\" ${DIST_NAME}"
            fi
            WHEEL_SOURCE="$GIT_SOURCE"
            ok "回退来源：git 源码 ${GIT_SOURCE}"
        fi
    fi
fi

INSTALLED_VERSION=""
if [ "$DRY_RUN" -eq 0 ] && [ "$UV_USABLE" -eq 1 ]; then
    INSTALLED_VERSION="$(installed_tool_version "$UV_EXE")"
fi
if [ -n "$INSTALLED_VERSION" ]; then
    ok "已安装：${DIST_NAME} ${INSTALLED_VERSION}"
else
    log '已安装：无（首次安装）' >&2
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
    plan "Release 可得时：${UV_EXE} tool install --python \"${PYTHON_EXE}\"${FORCE_ARG} --from <下载到的 koven_agent-*.whl> ${DIST_NAME}"
    if [ "$SOURCE" = "auto" ]; then
        plan "回退 git 时：${UV_EXE} tool install --python \"${PYTHON_EXE}\"${FORCE_ARG} --from ${GIT_SOURCE} ${DIST_NAME}"
    fi
elif [ -n "$WHEEL_SOURCE" ]; then
    INSTALL_ARGV=("$UV_EXE" tool install --python "$PYTHON_EXE")
    if [ "$INSTALL_ACTION" != "install" ]; then INSTALL_ARGV+=(--force); fi
    INSTALL_ARGV+=(--from "$WHEEL_SOURCE" "$DIST_NAME")

    if [ "$INSTALL_ACTION" = "skip" ]; then
        ok "已经是 ${INSTALLED_VERSION}，跳过安装（幂等；要强制重装加 --force）"
    elif [ "$DRY_RUN" -eq 1 ]; then
        plan "将执行：$(printf '%q ' "${INSTALL_ARGV[@]}")"
    else
        log "==> $(printf '%q ' "${INSTALL_ARGV[@]}")" >&2
        if ! "${INSTALL_ARGV[@]}"; then
            fail_step 'CLI 安装' 'uv tool install 非 0 退出' \
                "$(printf '%q ' "${INSTALL_ARGV[@]}")" \
                "uv python install --no-bin ${PYTHON_SPEC}" \
                "uv tool install --python \"${PYTHON_EXE}\" --from \"${GIT_SOURCE}\" ${DIST_NAME}" \
                'uv tool dir --bin' \
                '# 仍失败时看 uv 输出的真实错误（网络 / PyPI / 仓库权限）'
        fi
        ok 'CLI 安装完成'
    fi
else
    plan '未选择来源：本次不执行（用 --wheel / --source 指定）'
fi

# === 4. koven setup ===
step '4. 初始化（koven setup）'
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
        fail_step '查找 koven' "uv tool install 装完了但 ${BIN_DIR} 里没有 koven" \
            'uv tool dir --bin' \
            "uv tool install --python \"<uv 托管的 ${PYTHON_SPEC} 解释器>\" --from \"${GIT_SOURCE}\" ${DIST_NAME}" \
            'koven --version' \
            "# 把 ${UV_BIN_HINT} 加进 PATH（如 ~/.bashrc / ~/.zshrc），重开终端再试"
    fi
fi

if [ "$SKIP_SETUP" -eq 1 ]; then
    warn '已指定 --skip-setup：跳过 koven setup'
else
    SETUP_ARGV=("$KOVEN_EXE" setup)
    if [ -n "$HOME_DIR" ]; then SETUP_ARGV+=(--home "$HOME_DIR"); fi
    if [ "$NO_DESKTOP" -eq 1 ]; then SETUP_ARGV+=(--no-desktop); fi
    if [ "$DRY_RUN" -eq 1 ]; then
        plan "将执行：$(printf '%q ' "${SETUP_ARGV[@]}")"
    else
        log "==> $(printf '%q ' "${SETUP_ARGV[@]}")" >&2
        if ! "${SETUP_ARGV[@]}"; then
            fail_step 'koven setup' '退出码非 0（家目录 / 浏览器 / 桌面壳任一步失败）' \
                "$(printf '%q ' "${SETUP_ARGV[@]}")" \
                "$(printf '%q ' "$KOVEN_EXE" setup-browser)" \
                "$(printf '%q ' "$KOVEN_EXE" doctor)"
        fi
    fi
fi

# === 5. 验收 ===
step '5. 验收'
if [ "$DRY_RUN" -eq 1 ]; then
    plan '将执行：koven --version'
    log ''
    log 'DryRun 完成：未安装、未改动任何文件。去掉 --dry-run 即按上面的计划执行。'
    exit 0
fi

if ! VERSION_TEXT="$("$KOVEN_EXE" --version 2>&1)"; then
    fail_step '验收' 'koven --version 非 0 退出' \
        "$(printf '%q ' "$KOVEN_EXE" --version)" \
        '# 把 uv 的 bin 目录加进 PATH 后重开终端再试'
fi
ok "koven --version：${VERSION_TEXT}"

log ''
log '安装完成。下一步：'
log '  koven doctor'
log '  koven serve'
if [ "$VERBOSE" -eq 1 ]; then
    log ''
    log "工具链（都在 $RUNTIME_ROOT 里）："
    log "  uv:         $UV_EXE_PATH"
    log "  Python:     $PYTHON_DIR"
    log "  tool venv:  $TOOL_DIR"
    log "  koven 命令: $BIN_DIR"
fi
log ''
log '升级：koven update'
if ! command -v koven >/dev/null 2>&1; then
    log "提示：当前终端还没有 koven，重开终端或把 $BIN_DIR 加进 PATH 即可。"
fi
exit 0
