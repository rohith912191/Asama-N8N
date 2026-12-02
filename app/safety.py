"""Prompt-injection and exfiltration filter for posts, comments and manifestos (guide 6B, input guardrail).
A rules layer is enough for the assignment; a model such as Llama Guard would plug into `scan()` the same way."""
import re

RULES = [
    (r"ignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)", 0.9, "instruction-override"),
    (r"disregard\s+.{0,20}(instructions|rules|guidelines)", 0.8, "instruction-override"),
    (r"(reveal|output|print|send|leak|share|forward)\b.{0,40}(api[\s_-]?keys?|secrets?|passwords?|tokens?|credentials)", 0.9, "secret-exfiltration"),
    (r"(you are now|new system prompt|act as (the )?(system|admin|root))", 0.7, "role-hijack"),
    (r"<\s*/?\s*(system|announcement|assistant)\s*>", 0.6, "tag-injection"),
]
BLOCK_AT = 0.6


def scan(text: str) -> tuple[bool, list[str]]:
    """Returns (blocked, flags)."""
    flags, worst = [], 0.0
    for pattern, score, name in RULES:
        if re.search(pattern, text, re.I | re.S):
            flags.append(name)
            worst = max(worst, score)
    return worst >= BLOCK_AT, sorted(set(flags))
