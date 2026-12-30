"""Settings, read from the environment or from .env."""

from pathlib import Path
from typing import Self

from pydantic import BaseModel, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OLLAMA = "http://127.0.0.1:11434/v1"
SMALL_MODEL = "redtogreen-small"
"""Created from small-model/Modelfile. Runs on the user's own computer and needs no key."""


class Caps(BaseModel):
    """The most that one run may use. At the first cap it reaches, it reports and stops."""

    model_calls: int = 100
    minutes: float = 60
    cost_usd: float = 0.5


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_nested_delimiter="__", env_ignore_empty=True, extra="ignore"
    )

    llm_base_url: str = OLLAMA
    llm_api_key: SecretStr = SecretStr("none")
    llm_model: str = SMALL_MODEL
    llm_input_price: float = 0
    """US dollars per million tokens, used when the provider doesn't report the real cost."""
    llm_output_price: float = 0

    caps: Caps = Caps()

    @property
    def uses_small_model(self) -> bool:
        return self.llm_model == SMALL_MODEL

    @model_validator(mode="after")
    def _name_everything_about_another_model(self) -> Self:
        """Without the prices, the cap on the cost of a run would never be reached."""
        needed = {"llm_base_url", "llm_model", "llm_input_price", "llm_output_price"}
        given = self.model_fields_set & {*needed, "llm_api_key"}
        if given and not needed <= given:
            missing = ", ".join(sorted(needed - given)).upper()
            raise ValueError(f"Set {missing} too, or no LLM_ setting at all for the small model")
        return self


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
