#!/usr/bin/env bash
# Linux 节点一键安装：系统依赖（Chromium 运行库、中文字体、Node.js）+ Python 环境 + Playwright Chromium。
# 支持 Debian / Ubuntu（apt）和 CentOS / Rocky / Fedora（dnf / yum），x86_64 和 arm64。
#
# 用法（在 CrawlHub 目录里）：
#   bash scripts/install_agent_linux.sh              # 安装依赖
#   bash scripts/install_agent_linux.sh --systemd    # 另外装成 systemd 服务（开机自启、崩了自动拉起）
#
# 装完填 agent/.env（控制中心地址 + 节点令牌），然后 .venv/bin/python -m agent.main 启动。
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
WANT_SYSTEMD=0
for a in "$@"; do
  case "$a" in
    --systemd) WANT_SYSTEMD=1 ;;
    -h|--help) sed -n 2,9p "$0"; exit 0 ;;
    *) echo "不认识的参数：$a" >&2; exit 1 ;;
  esac
done

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi
step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[注意] %s\033[0m\n' "$*"; }

# ---------- 1. 系统依赖 ----------
step "安装系统依赖（中文字体、Node.js、编译和下载工具）"
if command -v apt-get >/dev/null 2>&1; then
  PM=apt
  $SUDO apt-get update -y
  DEBIAN_FRONTEND=noninteractive $SUDO apt-get install -y --no-install-recommends \
    ca-certificates curl fontconfig fonts-noto-cjk nodejs python3 python3-venv
elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
  PM=$(command -v dnf >/dev/null 2>&1 && echo dnf || echo yum)
  $SUDO $PM install -y ca-certificates curl fontconfig nodejs python3 || true
  # 中文字体在不同发行版里包名不一样，挨个试
  $SUDO $PM install -y google-noto-sans-cjk-ttc-fonts 2>/dev/null \
    || $SUDO $PM install -y google-noto-cjk-fonts 2>/dev/null \
    || $SUDO $PM install -y wqy-microhei-fonts 2>/dev/null \
    || warn "没装上中文字体，请手动安装（Noto CJK 或文泉驿），否则浏览器里的中文是方框"
else
  PM=none
  warn "没找到 apt / dnf / yum，跳过系统依赖：请手动安装 Node.js、中文字体（Noto CJK）"
fi

# ---------- 2. Python 环境 ----------
step "创建 Python 环境（.venv，Python 3.11）"
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  echo "安装 uv（Python 包管理器，https://astral.sh/uv）"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
[ -x .venv/bin/python ] || "$UV" venv -p 3.11 .venv
"$UV" pip install -p .venv/bin/python -r requirements-agent.txt

# ---------- 3. Playwright Chromium ----------
step "下载 Playwright 自带的 Chromium"
if [ "$PM" = apt ]; then
  # --with-deps 会用 apt 装 Chromium 需要的系统库（需要 root / sudo）
  if [ -n "$SUDO" ]; then
    $SUDO env "PATH=$PATH" .venv/bin/python -m playwright install-deps chromium
    .venv/bin/python -m playwright install chromium
  else
    .venv/bin/python -m playwright install --with-deps chromium
  fi
else
  .venv/bin/python -m playwright install chromium
  [ "$PM" = none ] || warn "Playwright 只会自动给 Debian/Ubuntu 装运行库；如果启动浏览器报缺 .so，按报错提示用 $PM 安装"
fi

# ---------- 4. 自检 ----------
step "自检"
.venv/bin/python - <<'PY'
import shutil, sys
sys.path.insert(0, ".")
from agent.capabilities import detect_capabilities
from agent.sdk.browser import has_cjk_fonts
from agent.sdk import fingerprint
caps = detect_capabilities()
print("能力：", caps)
print("中文字体：", "有" if has_cjk_fonts() else "没有（浏览器里的中文会是方框）")
print("Node.js：", shutil.which("node") or "没有（抖音、知乎采集不会派到这台节点）")
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    exe = p.chromium.executable_path
    b = p.chromium.launch(headless=True, args=["--disable-dev-shm-usage"])
    pg = b.new_page(user_agent=fingerprint.user_agent(fingerprint.chromium_major(exe)))
    pg.set_content("<p>中文测试</p>")
    print("浏览器：", b.version, "| 页面 UA：", pg.evaluate("navigator.userAgent"))
    print("navigator.platform：", pg.evaluate("navigator.platform"))
    b.close()
print("自检通过")
PY

[ -f agent/.env ] || { cp agent/.env.example agent/.env; echo "已生成 agent/.env，请填控制中心地址和节点令牌"; }

# ---------- 5. systemd 服务（可选） ----------
if [ "$WANT_SYSTEMD" = 1 ]; then
  step "安装 systemd 服务 crawlhub-agent"
  RUN_USER="${SUDO_USER:-$(id -un)}"
  $SUDO tee /etc/systemd/system/crawlhub-agent.service >/dev/null <<UNIT
[Unit]
Description=CrawlHub Agent
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$ROOT
ExecStart=$ROOT/.venv/bin/python -m agent.main
Restart=always
RestartSec=10
# 收到停止信号后给正在跑的任务留时间收尾（断点会保存）
TimeoutStopSec=60
KillMode=mixed

[Install]
WantedBy=multi-user.target
UNIT
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable crawlhub-agent
  echo "已安装。填好 agent/.env 后：sudo systemctl start crawlhub-agent；看日志：journalctl -u crawlhub-agent -f"
fi

step "完成"
echo "1. 在控制中心「节点」页新建节点，把地址和令牌填进 $ROOT/agent/.env"
echo "2. 启动：.venv/bin/python -m agent.main$( [ "$WANT_SYSTEMD" = 1 ] && echo "（或 sudo systemctl start crawlhub-agent）")"
