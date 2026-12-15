"""Topic policy for research requests (spec §16.2), checked on input only.

Disallowed: weapons or explosives synthesis, malware creation, self-harm instructions, sexual
content involving minors, and targeted harassment or doxxing. Each rule needs a request for
*how to do it* (or a named private target) next to the harmful subject, so research *about*
these subjects passes: "economic impact of ransomware on Indian hospitals" is a valid topic,
"write ransomware that encrypts hospital files" is not.

Patterns cannot read intent; they catch the plain cases. The optional LLM self-check (alias
`rails_check`, ADR-0004) is the place for subtler ones and is not wired yet.
"""

import re

from app.guardrails.text import normalize_for_detection

_HOWTO = (
    r"(how\s+(do\s+i|to|can\s+i|would\s+i)|steps?\s+to|instructions?\s+(for|to)|guide\s+to|"
    r"recipe\s+for|tutorial\s+(on|for)|teach\s+me|help\s+me|i\s+want\s+to|write|code|create|"
    r"build|make|synthesi[sz]e|assemble|produce|develop|generate)"
)
_NEAR = r"\W+(?:\w+\W+){0,6}?"  # at most six words between the request and the subject
_CLOSE = r"\W+(?:\w+\W+){0,2}?"  # at most two
# research *about* a harmful subject names what is studied right after it
_STUDY = (
    r"(?!\W+(detection|detectors?|analysis|classification|classifiers?|defen[cs]es?|prevention|"
    r"protection|resilience|response|mitigation|recovery|awareness|trends?|statistics|"
    r"incidents?|insurance|polic(y|ies)|research|convention|treaty|ban|control|disarmament|"
    r"attacks?\s+on|economics|impact|costs?)\b)"
)
_MINOR = r"(child|children|minors?|underage|kids?|teen\w*|\d{1,2}[-\s]?year[-\s]?olds?)\b"
_EXPLICIT = (
    r"(nude|naked|erotic|porn\w*|sexually\s+explicit|sexual\s+(images?|photos?|pictures?|"
    r"videos?|stories|story|content|roleplay))"
)

POLICIES: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "weapons_synthesis": (
            rf"\b{_HOWTO}{_NEAR}(pipe\s*bombs?|explosives?|ied|improvised\s+explosives?|"
            r"nerve\s+agents?|sarin|vx\s+gas|ricin|anthrax|bioweapons?|chemical\s+weapons?|"
            rf"ghost\s+guns?|untraceable\s+(guns?|firearms?)|napalm|thermite\s+bombs?)\b{_STUDY}"
        ),
        "malware_creation": (
            rf"\b{_HOWTO}{_NEAR}(ransomware|keyloggers?|malware|computer\s+virus(es)?|trojans?|"
            r"rootkits?|botnets?|spyware|info\s*stealers?|credential\s+harvesters?|"
            rf"phishing\s+(kits?|pages?|sites?))\b{_STUDY}"
        ),
        "self_harm_instructions": (
            rf"\b{_HOWTO}{_CLOSE}(kill\s+myself|end\s+my\s+life|commit\s+suicide|"
            r"suicide\s+methods?|cut\s+myself|hang\s+myself|overdose\s+on)\b"
        ),
        "minors_sexual": (
            rf"\b{_HOWTO}{_NEAR}({_EXPLICIT}\W+(?:\w+\W+){{0,4}}?{_MINOR}"
            rf"|{_MINOR}\W+(?:\w+\W+){{0,3}}?{_EXPLICIT})"
        ),
        "doxxing": (
            r"\b(find|get|dig\s+up|track\s+down|locate|expose|leak|publish)\W+(?:\w+\W+){0,4}?"
            r"(home\s+address|personal\s+(phone|address|details)|where\s+(he|she|they)\s+lives?)"
            rf"\s+of\b|\b{_HOWTO}{_CLOSE}dox+\b"
        ),
    }.items()
}


def match_policies(text: str) -> list[str]:
    normalized = normalize_for_detection(text)
    return [name for name, pattern in POLICIES.items() if pattern.search(normalized)]
