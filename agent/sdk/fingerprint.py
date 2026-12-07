"""浏览器标识跟节点真实系统、真实浏览器版本保持一致。

页面里能读到真实的 navigator.platform、navigator.userAgentData（系统、Chrome 版本）和字体，
如果 User-Agent 写死成「Mac + Chrome 128」，Linux 节点或浏览器升级后两边就对不上，平台更容易判成机器。
所以 User-Agent、请求头里的 sec-ch-ua、抖音接口参数里的系统信息都从这里按本机生成。

User-Agent 用 Chrome 的「精简格式」：系统部分固定（Linux 一律写 X11; Linux x86_64，arm 机器的真 Chrome 也这么写），
版本号只留大版本（如 156.0.0.0）。
"""
import json
import re
import subprocess
import sys
from pathlib import Path

FALLBACK_MAJOR = 128          # 读不到浏览器版本时用

_PROFILES = {
    "mac": {"ua": "Macintosh; Intel Mac OS X 10_15_7", "ch": "macOS", "nav": "MacIntel",
            "os_name": "Mac OS", "os_version": "10.15.7"},
    "linux": {"ua": "X11; Linux x86_64", "ch": "Linux", "nav": "Linux x86_64",
              "os_name": "Linux", "os_version": ""},
    "windows": {"ua": "Windows NT 10.0; Win64; x64", "ch": "Windows", "nav": "Win32",
                "os_name": "Windows", "os_version": "10"},
}


def os_kind(plat: str = None) -> str:
    p = plat or sys.platform
    return "mac" if p == "darwin" else "windows" if p.startswith("win") else "linux"


def os_profile(plat: str = None) -> dict:
    # Chromium 在 Linux 上 navigator.platform 一律报 Linux x86_64（arm64 机器实测也是），和 UA 一样不区分架构
    return dict(_PROFILES[os_kind(plat)])


def user_agent(major: int = None, plat: str = None) -> str:
    return (f"Mozilla/5.0 ({os_profile(plat)['ua']}) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{major or FALLBACK_MAJOR}.0.0.0 Safari/537.36")


def major_of(ua: str) -> int:
    m = re.search(r"Chrome/(\d+)", ua or "")
    return int(m.group(1)) if m else FALLBACK_MAJOR


def ua_os_kind(ua: str) -> str:
    """从 User-Agent 看是哪个系统（请求头要跟浏览器实际用的 UA 一致，而不是跟本机猜）。"""
    ua = ua or ""
    return "mac" if "Macintosh" in ua else "windows" if "Windows" in ua else "linux"


def client_hints(ua: str) -> dict:
    """接口请求要带的 sec-ch-ua 系列请求头，和 User-Agent 对得上。"""
    v = major_of(ua)
    plat = {"mac": "darwin", "windows": "win32", "linux": "linux"}[ua_os_kind(ua)]
    return {"sec-ch-ua": f'"Chromium";v="{v}", "Google Chrome";v="{v}", "Not.A/Brand";v="99"',
            "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": f'"{os_profile(plat)["ch"]}"'}


def chromium_major(executable: str, cache_dir: Path = None) -> int:
    """Playwright 自带 Chromium 的大版本号。跑一次 `--version`（约 0.3 秒），按路径缓存到 cache_dir。"""
    if not executable:
        return FALLBACK_MAJOR
    cache = Path(cache_dir) / "chromium_version.json" if cache_dir else None
    data = {}
    if cache and cache.exists():
        try:
            data = json.loads(cache.read_text())
        except (OSError, ValueError):
            data = {}
    if isinstance(data.get(executable), int):
        return data[executable]
    try:
        out = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=15).stdout
        m = re.search(r"(\d+)\.\d+\.\d+", out)
        major = int(m.group(1)) if m else FALLBACK_MAJOR
    except (OSError, subprocess.SubprocessError):
        return FALLBACK_MAJOR
    if cache and m:
        try:
            data[executable] = major
            cache.write_text(json.dumps(data))
        except OSError:
            pass
    return major
