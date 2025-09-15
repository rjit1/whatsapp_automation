import base64
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests


@dataclass
class LLMConfig:
    api_key: str
    model: str = "gemini-2.5-flash"
    endpoint: str = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMClient:
    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg

    def decide_next_action(
        self,
        ui_note: str,
        screenshot_path: Optional[Path] = None,
    ) -> str:
        """
        Ask the model for a next action suggestion based on the current UI note and optional screenshot.
        Returns one of: keep_waiting | click_tools | click_catalog | click_add_item | retry_save | abort
        """
        parts = [
            {
                "text": (
                    "You are helping a Playwright bot upload products to WhatsApp Business Catalog. "
                    "Decide a single next action from this set: keep_waiting | click_tools | click_catalog | click_add_item | retry_save | abort.\n"
                    f"UI note: {ui_note}\n"
                    "Respond with only the action keyword."
                )
            }
        ]
        if screenshot_path and Path(screenshot_path).exists():
            b = Path(screenshot_path).read_bytes()
            b64 = base64.b64encode(b).decode("utf-8")
            parts.append({
                "inline_data": {
                    "mime_type": "image/png",
                    "data": b64,
                }
            })

        url = self.cfg.endpoint.format(model=self.cfg.model)
        params = {"key": self.cfg.api_key}
        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 8},
        }
        r = requests.post(url, params=params, json=payload, timeout=20)
        r.raise_for_status()
        data = r.json()
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip().lower()
        except Exception:
            text = "keep_waiting"
        # Normalize to allowed set
        allowed = {"keep_waiting", "click_tools", "click_catalog", "click_add_item", "retry_save", "abort"}
        return text if text in allowed else "keep_waiting"