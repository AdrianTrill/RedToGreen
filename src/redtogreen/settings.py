"""Settings, read from the environment or from .env."""

from pathlib import Path

from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Caps(BaseModel):
    """The most that one run may use. At the first cap it reaches, it reports and stops."""

    model_calls: int = 100
    minutes: float = 60
    cost_usd: float = 0.5


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_nested_delimiter="__", extra="ignore")

    llm_base_url: str
    llm_api_key: SecretStr
    llm_model: str
    llm_input_price: float
    """US dollars per million tokens, used when the provider doesn't report the real cost."""
    llm_output_price: float

    caps: Caps = Caps()


class ServerSettings(Settings):
    """What the GitHub App needs on top."""

    github_app_id: int
    github_private_key: Path
    """The .pem file that GitHub created for the App."""
    github_webhook_secret: SecretStr
    database_url: SecretStr
    catch_up_seconds: float = 300
    """How often to look for webhooks that didn't arrive."""
    work_folder: Path = Path("/tmp/redtogreen")
