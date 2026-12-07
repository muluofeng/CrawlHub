"""控制中心配置：从环境变量 / .env 读取。"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", env_prefix="CRAWLHUB_", extra="ignore")

    # 数据库连接串，例如 mysql+pymysql://root:pwd@127.0.0.1:3306/crawlhub?charset=utf8mb4
    # 默认使用 SQLite，方便本地快速体验；正式使用请配置 MySQL 8（需要 SKIP LOCKED）
    database_url: str = f"sqlite:///{BASE_DIR / 'data' / 'crawlhub.db'}"
    # 管理员密码（Web 登录 & 管理接口 X-Admin-Token）
    admin_password: str = "admin"
    # Session 签名密钥
    secret_key: str = "change-me"
    # 附件（二维码、截图、控件树）存储目录
    data_dir: Path = BASE_DIR / "data"

    lease_seconds: int = 90          # 执行尝试租约时长
    offline_seconds: int = 30        # 超过多久没心跳视为离线
    max_retries: int = 2             # 临时故障最多自动重试次数
    reaper_interval: int = 15        # 回收器执行间隔（秒）
    log_retention_days: int = 30     # 日志、附件保留天数
    timezone: str = "Asia/Shanghai"  # Cron 时区


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
(settings.data_dir / "artifacts").mkdir(parents=True, exist_ok=True)
