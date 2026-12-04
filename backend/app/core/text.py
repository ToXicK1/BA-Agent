import re
import unicodedata

_WORD = re.compile(r"[^\W_]+(?:['’-][^\W_]+)*", re.UNICODE)
_STOP = set(
    "a an the and or of to in on for with by is are be as at from that this it its will shall must should can "
    "may which when if then than into their they he she we you user system able so i want have has not no".split()
)


def normalise(text: str) -> str:
    """Case, whitespace and typographic-quote insensitive form, used to verify quotes."""
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"}))
    return re.sub(r"\s+", " ", text).strip()


def stem(word: str) -> str:
    for suffix in ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ied", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(normalise(text)) if w not in _STOP and len(w) > 1]


def similarity(a: str, b: str) -> float:
    """Dice coefficient over stemmed content words."""
    sa, sb = set(tokens(a)), set(tokens(b))
    if not sa or not sb:
        return 0.0
    return 2 * len(sa & sb) / (len(sa) + len(sb))


def clip(text: str, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
