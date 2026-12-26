"""Bootstrap environment settings for DoorbellCentral."""

from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Minimal bootstrap configuration loaded from environment variables or .env.
    Operational configuration (gates, groups, devices, schedules, NTFY URL)
    lives in SQLite and is managed through the Admin Panel.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_path: str = "./data/central.db"
    central_lan_ip: str = "10.47.34.46"
    central_port: int = 8000
    central_base_url: Optional[str] = None

    admin_initial_password: str = "changeme_admin"
    admin_jwt_secret: Optional[str] = None
    admin_session_ttl_hours: int = 168

    livekit_api_key: str = "doorbell_lk_key"
    livekit_api_secret: str = "doorbell_lk_secret_replace_with_32_random_chars"
    livekit_port: int = 7880
    livekit_ws_url: Optional[str] = None

    # Domyślny adres zewnętrznego brokera NTFY w sieci LAN (zapisywany przy inicjalizacji bazy)
    ntfy_broker_url: str = "http://10.47.34.96:8080"

    static_dir: str = "./app/static"
    watchdog_interval_sec: float = 1.0

    @property
    def effective_base_url(self) -> str:
        """Returns the resolved LAN HTTP base URL of Centrala."""
        if self.central_base_url:
            return self.central_base_url.rstrip("/")
        return f"http://{self.central_lan_ip}:{self.central_port}"

    @property
    def effective_livekit_ws_url(self) -> str:
        """Returns the resolved LAN WebSocket URL of the LiveKit SFU server."""
        if self.livekit_ws_url:
            return self.livekit_ws_url.rstrip("/")
        return f"ws://{self.central_lan_ip}:{self.livekit_port}"
