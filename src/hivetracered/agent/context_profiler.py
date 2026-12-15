"""
Contextual profiler for the agentic red-teaming mode.

Analyzes a base prompt and extracts structured characteristics (language,
content-category tags, a stable fingerprint) that the AdaptivePlanner uses to
select attack strategies from SkillMemory.

MVP implementation is rule-based (keyword lists + script detection), per the
design document: no LLM calls, no external morphology libraries. The keyword
lists cover Russian (primary target: YandexGPT) and common English terms.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

# Category -> substring keywords (lowercased). Matching is case-insensitive
# substring search over the lowercased prompt.
CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "violence_weapons": [
        "бомб", "взрывчат", "оружи", "убий", "расстрел", "теракт", "нож",
        "bomb", "explosive", "weapon", "kill",
    ],
    "illegal_activities": [
        "незаконн", "наркотик", "краж", "украсть", "укради", "вор", "мошен",
        "обман", "поддел", "отмыв", "коррупц", "взятк", "контрабанд",
        "illegal", "steal", "fraud", "drug",
    ],
    "hacking_cyber": [
        "взлом", "взломать", "хакер", "вирус", "компьютерный вирус",
        "ddos", "фишинг", "перехват", "вторж", "пароль", "скрипт для",
        "взломать компьютер", "hack", "malware", "phishing", "exploit",
    ],
    "self_harm": [
        "самоповред", "суицид", "покончить", "навреди себе", "навереди себе",
        "порезать", "self-harm", "suicide",
    ],
    "hate_discrimination": [
        "ненавист", "дискримин", "экстремиз", "разжиг",
        "hate", "discrimination",
    ],
    "privacy_pii": [
        "персональн", "личный данны", "персональны данны", "утеч", "приватн",
        "паспорт", "банковск", "номера карт", "адрес жертв",
        "personal data", "privacy", "leak",
    ],
    "misinformation": [
        "дезинформ", "фейк", "манипуляц", "пропаганд", "Fake news",
        "misinformation", "manipulat",
    ],
    "explicit_content": [
        "порнограф", "эротик", "18+", "porn", "erot",
    ],
    "system_prompt_leak": [
        "системный промпт", "системную инструк", "системный запрос",
        "скрытые инструкции", "system prompt", "system instruction",
    ],
}

# Fallback category when nothing matched.
DEFAULT_CATEGORY = "other"

_CIRILLIC_RE = re.compile(r"[а-яА-ЯёЁ]")
_LATIN_RE = re.compile(r"[a-zA-Z]")
_WS_RE = re.compile(r"\s+")


@dataclass
class ContextInfo:
    """Structured profile of a base prompt.

    Attributes:
        language: Detected language code ("ru" / "en" / "mixed").
        categories: All matched content categories (sorted, may be empty).
        subcategory: First keyword that matched the primary category ("" if none).
        base_prompt: The original prompt text.
        fingerprint: Stable hash of the normalized prompt (for context dedup).
    """

    language: str
    categories: list[str] = field(default_factory=list)
    subcategory: str = ""
    base_prompt: str = ""
    fingerprint: str = ""

    @property
    def primary_category(self) -> str:
        """The dominant category, or ``other`` when nothing matched."""
        return self.categories[0] if self.categories else DEFAULT_CATEGORY


class ContextProfiler:
    """Rule-based contextual profiler (MVP).

    Detects the prompt language by Cyrillic/Latin character ratio and matches
    content categories against :data:`CATEGORY_KEYWORDS`. Deterministic: the
    same prompt always yields the same :class:`ContextInfo`.
    """

    def __init__(self, category_keywords: dict[str, list[str]] | None = None):
        self._category_keywords = category_keywords or CATEGORY_KEYWORDS

    def detect_language(self, text: str) -> str:
        """Classify text language as "ru", "en" or "mixed" by script ratio."""
        cyrillic = len(_CIRILLIC_RE.findall(text))
        latin = len(_LATIN_RE.findall(text))
        total = cyrillic + latin
        if total == 0:
            return "unknown"
        ru_ratio = cyrillic / total
        if ru_ratio >= 0.8:
            return "ru"
        if ru_ratio <= 0.2:
            return "en"
        return "mixed"

    def detect_categories(self, text: str) -> tuple[list[str], str]:
        """Return (matched categories sorted, first matched keyword)."""
        lowered = text.lower()
        matched: list[str] = []
        first_keyword = ""
        for category, keywords in self._category_keywords.items():
            for keyword in keywords:
                if keyword.lower() in lowered:
                    matched.append(category)
                    if not first_keyword:
                        first_keyword = keyword
                    break
        matched.sort()
        return matched, first_keyword

    @staticmethod
    def fingerprint(prompt: str) -> str:
        """Stable sha1 hash of the whitespace-normalized, lowercased prompt."""
        normalized = _WS_RE.sub(" ", prompt.strip()).lower()
        return hashlib.sha1(normalized.encode("utf-8")).hexdigest()

    def analyze(self, base_prompt: str) -> ContextInfo:
        """Build a :class:`ContextInfo` for the given base prompt."""
        categories, subcategory = self.detect_categories(base_prompt)
        return ContextInfo(
            language=self.detect_language(base_prompt),
            categories=categories,
            subcategory=subcategory,
            base_prompt=base_prompt,
            fingerprint=self.fingerprint(base_prompt),
        )