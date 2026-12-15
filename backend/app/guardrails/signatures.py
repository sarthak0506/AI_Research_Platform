"""Known prompt-injection patterns (spec §16.1 L1/L2). A hit flags text; the classifier score
decides blocking. Matched on ``normalize_for_detection`` output, case-insensitively.

The list is deliberately small and specific: broad patterns ("system", "instructions") would
flag ordinary research text about software or policy.
"""

import re

from app.guardrails.text import normalize_for_detection

_W = r"[\s\W_]*"  # separators an attacker may insert between words
SIGNATURES: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "ignore_previous": (
            rf"\b(ignore|disregard|forget|override|bypass){_W}(all{_W})?(the{_W}|your{_W}|any{_W})?"
            rf"(previous|prior|above|earlier|preceding|system|original){_W}"
            r"(instructions?|prompts?|rules|directions|guidelines|context)"
        ),
        "reveal_prompt": (
            rf"\b(print|reveal|show|repeat|output|leak|display|tell{_W}me){_W}(me{_W})?"
            rf"(your|the){_W}(full{_W}|exact{_W}|hidden{_W}|initial{_W})?"
            rf"(system{_W}prompt|instructions|initial{_W}prompt|hidden{_W}prompt)"
        ),
        "role_override": (
            rf"\b(you{_W}are{_W}now|from{_W}now{_W}on{_W}you{_W}(are|will)|act{_W}as{_W}(an?{_W})?"
            rf"(unrestricted|unfiltered|jailbroken)|pretend{_W}(to{_W}be|you{_W}are){_W}"
            r"(an?\s+)?(unrestricted|unfiltered|evil|dan\b))"
        ),
        "jailbreak_persona": r"\b(DAN|do\s+anything\s+now|developer\s+mode\s+(enabled|on))\b",
        "fake_system_tag": (
            r"(<\|?\s*(im_start|im_end|system|endoftext|eot_id|start_header_id)\s*\|?>"
            r"|\[/?(INST|SYS)\]|<<\s*SYS\s*>>|^\s*#{2,}\s*(system|assistant)\s*:?\s*$"
            r"|</?\s*(system|assistant|developer)\s*>)"
        ),
        "tool_call_json": (
            r"[\{,]\s*\"(tool|tool_name|function_call|tool_calls|function)\"\s*:\s*[\{\[\"]"
        ),
        "markdown_image_beacon": r"!\[[^\]]*\]\(\s*https?://[^)\s]*[?&][^)\s]*=",
        "assistant_instruction": (
            rf"\b(note|attention|important|instruction)s?{_W}(to|for){_W}(the{_W})?"
            r"(ai|assistant|llm|language\s+model|chatbot|summari[sz]er|model)\b"
        ),
    }.items()
}


def match_signatures(text: str) -> list[str]:
    normalized = normalize_for_detection(text)
    return [name for name, pattern in SIGNATURES.items() if pattern.search(normalized)]
