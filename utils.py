import json
import os
import re
from dataclasses import dataclass
from functools import total_ordering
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


@total_ordering
@dataclass(frozen=True)
class SemVer:
    """Minimal SemVer representation with prerelease precedence support."""

    major: int
    minor: int
    patch: int
    prerelease: tuple[Any, ...] = ()
    raw: str = ""

    _RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")

    @classmethod
    def parse(cls, value: str) -> Optional["SemVer"]:
        text = value.strip()
        if not text:
            return None

        match = cls._RE.match(text)
        if not match:
            return None

        major = int(match.group(1))
        minor = int(match.group(2))
        patch = int(match.group(3))

        pre = match.group(4)
        prerelease: tuple[Any, ...] = ()
        if pre:
            parts = []
            for token in pre.split("."):
                if token.isdigit():
                    parts.append(int(token))
                else:
                    parts.append(token.lower())
            prerelease = tuple(parts)

        return cls(major=major, minor=minor, patch=patch, prerelease=prerelease, raw=text)

    @property
    def is_stable(self) -> bool:
        return len(self.prerelease) == 0

    @property
    def prerelease_channel(self) -> Optional[str]:
        if not self.prerelease:
            return None
        first = self.prerelease[0]
        return first if isinstance(first, str) else None

    @property
    def is_rc_or_pre(self) -> bool:
        return self.prerelease_channel in {"rc", "pre"}

    def same_numeric(self, other: "SemVer") -> bool:
        return (self.major, self.minor, self.patch) == (other.major, other.minor, other.patch)

    def same_major_minor(self, major: int, minor: int) -> bool:
        return self.major == major and self.minor == minor

    def _cmp_key(self):
        return (self.major, self.minor, self.patch)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SemVer):
            return False
        return self._cmp_key() == other._cmp_key() and self.prerelease == other.prerelease

    def __lt__(self, other: "SemVer") -> bool:
        if not isinstance(other, SemVer):
            return NotImplemented

        if self._cmp_key() != other._cmp_key():
            return self._cmp_key() < other._cmp_key()

        # Stable versions have higher precedence than prereleases.
        if self.is_stable and other.is_stable:
            return False
        if self.is_stable:
            return False
        if other.is_stable:
            return True

        # Compare prerelease identifiers one by one.
        for left, right in zip(self.prerelease, other.prerelease):
            if left == right:
                continue

            left_is_num = isinstance(left, int)
            right_is_num = isinstance(right, int)

            if left_is_num and right_is_num:
                return left < right

            # Numeric identifiers always have lower precedence than non-numeric.
            if left_is_num and not right_is_num:
                return True
            if not left_is_num and right_is_num:
                return False

            return str(left) < str(right)

        # When all compared identifiers are equal, shorter prerelease has lower precedence.
        return len(self.prerelease) < len(other.prerelease)


@dataclass(frozen=True)
class VersionTarget:
    """Target matcher for exact patch versions or major.minor series checks."""

    major: int
    minor: int
    patch: Optional[int] = None

    @classmethod
    def parse(cls, value: str) -> Optional["VersionTarget"]:
        text = value.strip()
        if not text:
            return None

        parts = text.split(".")
        if len(parts) not in (2, 3):
            return None
        if not all(part.isdigit() for part in parts):
            return None

        major = int(parts[0])
        minor = int(parts[1])
        patch = int(parts[2]) if len(parts) == 3 else None
        return cls(major=major, minor=minor, patch=patch)

    @property
    def is_series(self) -> bool:
        return self.patch is None

    def matches_stable(self, version: SemVer) -> bool:
        if not version.is_stable:
            return False

        if self.is_series:
            return version.same_major_minor(self.major, self.minor)

        return (version.major, version.minor, version.patch) == (self.major, self.minor, self.patch)

    def matches_unstable(self, version: SemVer) -> bool:
        if not version.is_rc_or_pre:
            return False

        if self.is_series:
            return version.same_major_minor(self.major, self.minor)

        return (version.major, version.minor, version.patch) == (self.major, self.minor, self.patch)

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
