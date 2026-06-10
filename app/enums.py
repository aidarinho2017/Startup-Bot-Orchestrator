"""Core enumerations shared across the app.

Language is the single source of truth for "which bot a user belongs to" and is
used everywhere: DB columns, webhook paths, broadcast audiences, content rows.
RU is a first-class value even though the RU bot is not run yet.
"""

from enum import Enum


class Language(str, Enum):
    RU = "RU"
    KZ = "KZ"
    EN = "EN"

    @property
    def human(self) -> str:
        """Human-readable name used inside default GPT prompts / admin labels."""
        return {"RU": "русском", "KZ": "казахском", "EN": "английском"}[self.value]


class UserStatus(str, Enum):
    ACTIVE = "active"
    BLOCKED = "blocked"


class Audience(str, Enum):
    """Broadcast target. ALL fans out to every active language."""

    ALL = "ALL"
    RU = "RU"
    KZ = "KZ"
    EN = "EN"

    def languages(self) -> list[Language]:
        if self is Audience.ALL:
            return [Language.RU, Language.KZ, Language.EN]
        return [Language(self.value)]
