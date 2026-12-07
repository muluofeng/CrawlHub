"""Agent 配置：从环境变量 / agent/.env 读取。"""
import socket
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

AGENT_DIR = Path(__file__).resolve().parent


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=AGENT_DIR / ".env", env_prefix="CRAWLHUB_AGENT_", extra="ignore")

    server: str = "http://127.0.0.1:9300"   # 控制中心地址
    token: str = ""                          # 在控制中心「节点」页生成的令牌
    slots_browser: int = 2                   # 浏览器并发
    slots_desktop: int = 1                   # 桌面操作并发（同一登录会话只能 1）
    heartbeat_interval: int = 10
    claim_interval: int = 3
    data_dir: Path = AGENT_DIR / "data"      # 浏览器登录目录、临时文件
    headless: bool = True                    # 浏览器是否无头（扫码二维码会上传到控制中心）
    hostname: str = socket.gethostname()
    # 是否接受控制中心远程下发插件：off（默认）/ update（只更新已有插件）/ all（也可安装新插件）
    remote_plugins: str = "off"


settings = AgentSettings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
