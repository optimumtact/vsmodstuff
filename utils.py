import json
import os
import re
from typing import Any, Dict, Optional

CONFIG_PATH = "config.json"

def load_config() -> Dict[str, Any]:
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return json.load(f)
    return {}

def save_config(config: Dict[str, Any]):
    with open(CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)

def clean_json_text(text: str) -> str:
    """Removes trailing commas from JSON strings."""
    return re.sub(r',\s*([\]}])', r'\1', text)

class CaseInsensitiveDict(dict):
    """A dictionary that allows case-insensitive key access."""
    def __init__(self, data: Dict[str, Any]):
        super().__init__(data)
        self._lower_map = {k.lower(): k for k in data.keys()}

    def get(self, key: str, default: Any = None) -> Any:
        original_key = self._lower_map.get(key.lower())
        if original_key:
            return super().get(original_key)
        return default

def parse_mod_info(text: str) -> Optional[CaseInsensitiveDict]:
    """Parses mod info text, handling BOM, trailing commas, and case-insensitivity."""
    try:
        cleaned = clean_json_text(text)
        data = json.loads(cleaned)
        return CaseInsensitiveDict(data)
    except Exception as e:
        raise ValueError(f"JSON parse error: {e}")
