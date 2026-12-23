"""Settings come from the environment only. No key is ever written to a file in this project."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None
    openai_model: str
    openai_reasoning: str | None = None     # none, minimal, low, medium or high; None leaves the model's own default

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
            openai_model=os.environ.get("FUND_NAV_OPENAI_MODEL", "gpt-6.2-sol"),
            openai_reasoning=os.environ.get("FUND_NAV_OPENAI_REASONING") or None,
        )
