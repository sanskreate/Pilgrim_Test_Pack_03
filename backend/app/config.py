from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = f"sqlite:///{(ROOT / 'backend/local.db').as_posix()}"
    session_secret: str  # signs login cookies
    audit_secret: str  # keys the history hash chain; keep it out of the database
    demo_password: str = ""  # when set, creates one user per role on first start
    seed_samples: bool = False  # load the 12 sample artworks on first start
    cookie_secure: bool = True

    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-latest"
    notify_webhook_url: str = ""  # Slack or Discord incoming webhook
    app_url: str = "http://localhost:8000"

    max_upload_mb: int = 10
    data_dir: Path = ROOT / "data"


settings = Settings()
