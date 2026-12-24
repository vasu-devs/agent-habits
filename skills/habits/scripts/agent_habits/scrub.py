"""Secret screening for chat text before it is stored or sent to a model.

has_secret() decides whether a pair is dropped; scrub() masks lower-risk identifiers (emails, long hex).
Both are deliberately broad: a false drop costs one pair, a miss leaks a key.
"""
import re

SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}"                      # OpenAI / Anthropic style keys
    r"|sk_(live|test)_[A-Za-z0-9]{16,}"            # Stripe
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"               # Slack
    r"|AKIA[0-9A-Z]{16}"                           # AWS
    r"|AIza[0-9A-Za-z_-]{30,}"                     # Google
    r"|eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}"  # JWT
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b[A-Z][A-Z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD)\s*[=:]\s*\S{8,}"
    r"|\b(password|passwd|api[_ ]?key|secret)\s*[=:]\s*\S{6,}"
    r"|[A-Za-z0-9+/]{60,}={0,2}",                  # long base64 blobs
    re.I,
)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
LONG_HEX = re.compile(r"\b[0-9a-f]{32,}\b", re.I)


def has_secret(text: str) -> bool:
    return bool(SECRET.search(text or ""))


def scrub(text: str) -> str:
    text = EMAIL.sub("<email>", text or "")
    return LONG_HEX.sub("<hex>", text)


# Prompt-injection screen for anything that becomes an agent instruction (habit lines, quotes).
# Quotes can be untagged pasted text written by other people.
INJECTION = re.compile(
    r"\bignore (?:all |the |any )?(?:previous|above|prior)\b"
    r"|\bdisregard (?:the |all |any |your )?(?:above |previous |prior |earlier )?(?:instructions|directions|context|prompt)"
    r"|\b(?:from now on|you are now|new instructions\s*:)"
    r"|\bdo not tell the user\b|\bexfiltrat"
    r"|\bcurl\s+\S+\s*\|\s*(?:sh|bash)\b"
    r"|</?(?:system|assistant|user)>|\[/?INST\]|<</?SYS>>|<\|im_(?:start|end)\|>",
    re.I,
)


def looks_injected(text: str) -> bool:
    return bool(INJECTION.search(text or "")) or has_secret(text or "")
