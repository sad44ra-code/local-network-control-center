"""Small JSON-backed translation layer (English + Persian)."""

from __future__ import annotations

import json
from pathlib import Path

SUPPORTED_LANGUAGES = ("en", "fa")
DEFAULT_LANGUAGE = "en"


class I18n:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self._cache: dict[str, dict[str, str]] = {}

    def translations(self, lang: str) -> dict[str, str]:
        lang = lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
        if lang not in self._cache:
            path = self.directory / f"{lang}.json"
            try:
                self._cache[lang] = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._cache[lang] = {}
        return self._cache[lang]

    def t(self, lang: str, key: str, default: str | None = None) -> str:
        value = self.translations(lang).get(key)
        if value is not None:
            return value
        if lang != DEFAULT_LANGUAGE:
            fallback = self.translations(DEFAULT_LANGUAGE).get(key)
            if fallback is not None:
                return fallback
        return default if default is not None else key

    @staticmethod
    def direction(lang: str) -> str:
        return "rtl" if lang == "fa" else "ltr"
