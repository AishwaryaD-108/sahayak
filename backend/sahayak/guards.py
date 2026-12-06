"""Deterministic safety guards. These run on the server, outside the model.

1. Secret detector: finds PINs/OTPs/full ID or card numbers in transcripts so we can
   interrupt the user, warn them, and redact before anything is stored.
2. Scam Shield (layer 2): scores a payment request from the conversation, the payee,
   the amount and the user's limits. A payment at or above the threshold is blocked
   and escalated, whatever the model decided.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

# --------------------------------------------------------------------------------------
# Normalisation helpers
# --------------------------------------------------------------------------------------

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Spoken single digits (Hinglish, Hindi in Devanagari, English).
_DIGIT_WORDS = {
    "zero": "0", "shunya": "0", "sunya": "0", "शून्य": "0", "जीरो": "0", "ज़ीरो": "0",
    "one": "1", "ek": "1", "एक": "1",
    "two": "2", "do": "2", "दो": "2",
    "three": "3", "teen": "3", "tin": "3", "तीन": "3",
    "four": "4", "char": "4", "chaar": "4", "चार": "4",
    "five": "5", "paanch": "5", "panch": "5", "pach": "5", "पांच": "5", "पाँच": "5",
    "six": "6", "chhe": "6", "chhah": "6", "che": "6", "cheh": "6", "छह": "6", "छः": "6", "छे": "6",
    "seven": "7", "saat": "7", "sat": "7", "सात": "7",
    "eight": "8", "aath": "8", "aanth": "8", "आठ": "8",
    "nine": "9", "nau": "9", "नौ": "9",
    # Tamil, in Tamil script and as Gemini often romanises it
    "பூஜ்யம்": "0", "பூஜ்ஜியம்": "0", "சைபர்": "0", "ஜீரோ": "0", "poojyam": "0", "pujyam": "0", "saibar": "0",
    "ஒன்று": "1", "ஒண்ணு": "1", "ஒன்னு": "1", "ondru": "1", "onnu": "1", "onru": "1",
    "இரண்டு": "2", "ரெண்டு": "2", "irandu": "2", "rendu": "2", "randu": "2",
    "மூன்று": "3", "மூணு": "3", "moondru": "3", "moonru": "3", "moonu": "3", "munu": "3",
    "நான்கு": "4", "நாலு": "4", "naangu": "4", "nangu": "4", "naalu": "4", "nalu": "4",
    "ஐந்து": "5", "அஞ்சு": "5", "ainthu": "5", "aindhu": "5", "anju": "5", "anji": "5",
    "ஆறு": "6", "aaru": "6",
    "ஏழு": "7", "ezhu": "7", "yezhu": "7",
    "எட்டு": "8", "ettu": "8", "yettu": "8",
    "ஒன்பது": "9", "onbathu": "9", "onpathu": "9", "ombathu": "9", "ombodhu": "9",
}
# Tamil numerals ௦-௯
_TAMIL_DIGITS = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")

_TOKEN_RE = re.compile(r"\S+")
_STRIP = "।,.!?;:'\"()[]{}-–—…"

# Words that make a following number a secret.
_SECRET_KEYWORDS = {
    "otp", "pin", "mpin", "upi-pin", "cvv", "password", "passcode", "code", "passwd",
    "ओटीपी", "पिन", "पासवर्ड", "सीवीवी", "कोड", "ओ.टी.पी",
    "ஓடிபி", "ஓ.டி.பி", "பின்", "பின்நம்பர்", "பாஸ்வேர்ட்", "கடவுச்சொல்", "சிவிவி", "ரகசிய",
}
# Tamil adds case endings to words ("ஓடிபியை", "OTP-ஐ"), so these also match as prefixes.
_SECRET_PREFIXES = ("otp", "ஓடிபி", "பாஸ்வேர்ட", "கடவுச்சொல", "mpin")
# "pin code"/"pincode" is a postal code, not a secret.
_POSTAL_RE = re.compile(r"(pin\s*code|pincode|पिन\s*कोड|पिनकोड)", re.I)
_SPACED_OTP_RE = re.compile(r"\bo\s*\.?\s*t\s*\.?\s*p\b", re.I)

# Words right after a number that make it an amount, not a secret.
_AMOUNT_WORDS = {
    "rupaye", "rupay", "rupees", "rupee", "rs", "rs.", "₹", "hazaar", "hazar", "sau", "lakh",
    "रुपये", "रुपए", "रुपया", "हज़ार", "हजार", "सौ", "लाख", "inr",
    "ரூபாய்", "ரூபா", "ரூ", "roobai", "rubai", "rupai", "roopai", "aayiram", "ayiram", "nooru", "latcham", "laksham",
}
_AMOUNT_PREFIXES = ("ரூபா", "ரூபாய", "ஆயிர", "நூறு", "நூற்", "லட்ச", "roobai", "rupai", "aayira")


def _clean(tok: str) -> str:
    return tok.strip(_STRIP).lower().translate(_DEVANAGARI_DIGITS).translate(_TAMIL_DIGITS)


def _is_secret_kw(t: str) -> bool:
    return t in _SECRET_KEYWORDS or t.startswith(_SECRET_PREFIXES)


def _is_amount_word(t: str) -> bool:
    return t in _AMOUNT_WORDS or t.startswith(_AMOUNT_PREFIXES)


def _digit_value(tok: str) -> Optional[str]:
    """Return the digit string a token represents, or None."""
    t = _clean(tok)
    if not t:
        return None
    if t.startswith("₹") or t.startswith("rs"):
        return None
    if t.isdigit():
        return t
    return _DIGIT_WORDS.get(t)


@dataclass
class SecretFinding:
    kind: str  # "secret" (PIN/OTP/CVV) or "id_number" (full Aadhaar/card/account number)
    start: int
    end: int
    digits: int


def find_secrets(text: str) -> list[SecretFinding]:
    """Find spoken secrets in a (possibly partial) transcript."""
    if not text:
        return []
    tokens = [(m.group(0), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]
    postal_spans = [m.span() for m in _POSTAL_RE.finditer(text)]

    # Positions (token index) of secret keywords, excluding "pin code".
    kw_idx: list[int] = []
    for i, (tok, s, _e) in enumerate(tokens):
        if _is_secret_kw(_clean(tok)) and not any(ps <= s < pe for ps, pe in postal_spans):
            kw_idx.append(i)
    for m in _SPACED_OTP_RE.finditer(text):
        for i, (_tok, s, e) in enumerate(tokens):
            if s <= m.start() < e or m.start() <= s < m.end():
                kw_idx.append(i)
                break

    findings: list[SecretFinding] = []
    i = 0
    while i < len(tokens):
        if _digit_value(tokens[i][0]) is None:
            i += 1
            continue
        j = i
        digits = ""
        single_digit_tokens = 0
        while j < len(tokens):
            d = _digit_value(tokens[j][0])
            if d is None:
                break
            digits += d
            if len(d) == 1:
                single_digit_tokens += 1
            j += 1
        # tokens[i:j] is a run of numbers
        next_tok = _clean(tokens[j][0]) if j < len(tokens) else ""
        prev_tok = tokens[i - 1][0] if i > 0 else ""
        is_amount = _is_amount_word(next_tok) or prev_tok.strip().startswith("₹") or _clean(prev_tok) in {"rs", "rs.", "₹"}
        near_kw = any(i - 6 <= k < i or j <= k < j + 2 for k in kw_idx)
        start, end = tokens[i][1], tokens[j - 1][2]

        if near_kw and len(digits) >= 3 and not is_amount:
            findings.append(SecretFinding("secret", start, end, len(digits)))
        elif single_digit_tokens >= 4 and not is_amount:
            # Someone reading a code out digit by digit: "4 5 8 2" / "char paanch aath do".
            findings.append(SecretFinding("secret", start, end, len(digits)))
        elif len(digits) >= 12 and not is_amount:
            findings.append(SecretFinding("id_number", start, end, len(digits)))
        i = j
    return findings


def redact(text: str) -> str:
    """Mask every finding. Always call this before storing or logging a transcript."""
    findings = find_secrets(text)
    if not findings:
        return text
    out, last = [], 0
    for f in sorted(findings, key=lambda f: f.start):
        out.append(text[last:f.start])
        out.append("[•••• hidden]")
        last = f.end
    out.append(text[last:])
    return "".join(out)


# --------------------------------------------------------------------------------------
# Scam Shield, layer 2
# --------------------------------------------------------------------------------------

BLOCK_THRESHOLD = 50


@dataclass(frozen=True)
class _Signal:
    name: str
    weight: int
    latin: tuple[str, ...]  # regexes matched with word boundaries, case-insensitive (Hinglish, English, romanised Tamil)
    devanagari: tuple[str, ...] = ()  # substrings in native script (Hindi and Tamil)


SIGNALS: tuple[_Signal, ...] = (
    _Signal(
        "third_party_instruction", 30,
        (r"caller", r"call (aaya|aya|aayi|kiya|karke)", r"phone (aaya|aya|kiya|karke|par bola|pe bola)",
         r"ek (aadmi|admi|aurat|ladka|banda|officer|sahab)", r"(usne|unhone|unhon ne|wo|woh|voh) (bola|kaha|bol raha|keh raha|kehta)",
         r"bola (ki|hai)", r"keh (raha|rahi|rahe) (tha|thi|the|hai)", r"bank (wale|waale|se|ka) (ne|aadmi|officer|phone|call)",
         r"customer care", r"(someone|somebody|a man|a person|he|they) (called|said|told|asked)",
         r"message (aaya|aya)", r"whatsapp (pe|par|message)", r"sms (aaya|aya)", r"link (bheja|aaya|par click|pe click)",
         r"kisi ne (bola|kaha)", r"officer ne",
         r"(call|phone) (vandhuchu|vanthuchu|vandhadhu|panni|pannaanga|pannanga|pannaan|pannaru)",
         r"sonn?aa?(nga|n|r|ru)\b", r"oru (aal|aalu|aambala|officer|payyan)", r"oruthar",
         r"bank ?-?(la|le|il)? (irundhu|irunthu)", r"message vandhuchu", r"link (anupp|vandhuchu)"),
        ("फ़ोन आया", "फोन आया", "कॉल आया", "किसी ने", "उसने बोला", "उसने कहा", "उन्होंने", "बैंक वाले", "एक आदमी",
         "बोल रहा था", "कह रहा था", "मैसेज आया", "लिंक",
         "போன் வந்த", "போன் பண்ண", "கால் வந்த", "கால் பண்ண", "அழைப்பு வந்த", "சொன்னாங்க", "சொன்னார்", "சொன்னான்",
         "ஒரு ஆள்", "ஒருத்தர்", "பேங்க்ல இருந்து", "பேங்கிலிருந்து", "வங்கியிலிருந்து", "மெசேஜ் வந்த", "லிங்க்"),
    ),
    _Signal(
        "threat", 30,
        (r"band ho", r"band kar", r"block", r"freeze", r"police", r"arrest", r"giraftar|giraftaar", r"jail",
         r"(police|court|cyber) case", r"case (darj|file|ho jayega)", r"\bfir\b", r"\bcbi\b", r"customs", r"parcel",
         r"digital arrest", r"suspend", r"legal action", r"warrant", r"penalty|jurmana|jurmaana", r"bijli kat",
         r"connection kat", r"sim band",
         r"(account|kanakku|kanakk) ?-?(a|ai)? ?(moodi|mudak|close|cancel)", r"mood?iduv", r"mudakkiduv", r"kaidhu|kaithu"),
        ("बंद हो", "बंद कर", "ब्लॉक", "पुलिस", "गिरफ़्तार", "गिरफ्तार", "जेल", "केस", "वारंट", "जुर्माना", "बिजली कट", "सिम बंद",
         "மூடப்படும்", "மூடிடுவ", "மூடிவிடுவ", "முடக்க", "பிளாக்", "ப்ளாக்", "போலீஸ்", "காவல்துறை", "கைது", "ஜெயில்", "சிறை",
         "கேஸ்", "அபராதம்", "க்ளோஸ்", "நிறுத்தப்படும்"),
    ),
    _Signal(
        "urgency", 10,
        (r"abhi\b", r"turant", r"jaldi\b", r"foran|fauran", r"urgent", r"immediately", r"right now", r"\d+ minute",
         r"aaj hi", r"der (mat|na)", r"udan(e|ae|ey)", r"ippo(v|ve)?e\b|ippave", r"seek?k?iram|sikkiram",
         r"innaikk?e|indraikk?e"),
        ("अभी", "तुरंत", "जल्दी", "फ़ौरन", "फौरन", "आज ही",
         "உடனே", "உடனடியாக", "இப்பவே", "இப்போதே", "சீக்கிரம்", "இன்னைக்கே", "இன்றைக்கே", "அவசரம்"),
    ),
    _Signal(
        "lure", 25,
        (r"\bkyc\b", r"refund", r"lottery", r"inaam|inam", r"prize", r"cashback", r"reward", r"jeet(a|e|i)?",
         r"double\b", r"investment", r"return(s)? (milega|denge)", r"processing fee", r"registration fee",
         r"loan (approve|pass|sanction)", r"\bkbc\b", r"task\b", r"part.?time job", r"guaranteed", r"crypto",
         r"bonus\b", r"gift\b", r"parisu", r"lucky draw"),
        ("केवाईसी", "रिफंड", "लॉटरी", "इनाम", "कैशबैक", "जीत", "डबल", "इन्वेस्ट", "प्रोसेसिंग फीस", "लोन",
         "கேஒய்சி", "ரீஃபண்ட்", "ரீபண்ட்", "லாட்டரி", "பரிசு", "கேஷ்பேக்", "டபுள்", "முதலீடு", "லோன்"),
    ),
    _Signal(
        "remote_access", 35,
        (r"anydesk", r"teamviewer", r"screen ?share", r"app (download|install|daal)", r"\bapk\b", r"qr (code )?scan",
         r"(paise|paisa|money) (paane|lene|receive) (ke liye|karne)", r"receive karne ke liye",
         r"app (download|install) (pannu|panna|pannunga)"),
        ("एनीडेस्क", "स्क्रीन शेयर", "ऐप डाउनलोड", "क्यूआर", "पैसे पाने के लिए",
         "எனிடெஸ்க்", "ஸ்கிரீன் ஷேர்", "ஆப் டவுன்லோட்", "க்யூஆர்"),
    ),
    _Signal(
        # "Pay first to receive / unlock / verify": the core of advance-fee and buyer scams.
        "advance_fee", 25,
        (r"pehle .{0,25}(bhejo|bhejna|bhejni|bhejne|jama|daalo|dena)", r"verify (karne )?ke liye",
         r"agreement ke liye", r"unlock",
         r"(first|before) (send|pay)", r"to verify", r"(modhal|mudhal)la .{0,20}(anupp|kattu)"),
        ("पहले भेज", "पहले पैसे", "पहले जमा", "वेरीफाई", "वेरिफाई",
         "முதல்ல அனுப்ப", "முதலில் பணம்", "முதல்ல பணம்", "வெரிஃபை", "வெரிபை"),
    ),
    _Signal(
        # Relative or friend "from a new number": impersonation.
        "new_number", 25,
        (r"nay(a|e) number", r"new number", r"phone kho gaya", r"number (badal|change)", r"(pudhu|puthu) number"),
        ("नया नंबर", "नए नंबर", "फ़ोन खो", "फोन खो", "புது நம்பர்", "புதிய நம்பர்", "போன் தொலைந்", "போன் காணாம"),
    ),
    _Signal(
        "secrecy", 25,
        (r"kisi ko (mat|na|nahi) (batana|bolna)", r"don'?t tell", r"secret", r"chupa", r"ghar (wal|waal)(on|o) ko mat",
         r"yaar(ki|kitta|idam)(yum|um)? solla?(adha|atha|aadhe|vendaam)"),
        ("किसी को मत", "किसी को न", "छुपा", "गुप्त", "யாரிடமும் சொல்ல", "யார்கிட்டயும் சொல்லாத", "ரகசியம்"),
    ),
)

_COMPILED = [
    (s, [re.compile(rf"\b(?:{p})", re.I) for p in s.latin], s.devanagari) for s in SIGNALS
]


@dataclass
class ScamAssessment:
    score: int
    decision: str  # "allow" | "block"
    signals: list[dict] = field(default_factory=list)
    hard_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "decision": self.decision,
            "signals": self.signals,
            "hard_reasons": self.hard_reasons,
        }


def text_signals(text: str) -> list[dict]:
    """Coercion signals found in free text (user turns + the model's stated purpose)."""
    found = []
    for sig, latin, deva in _COMPILED:
        evidence = None
        for rx in latin:
            m = rx.search(text)
            if m:
                evidence = m.group(0)
                break
        if evidence is None:
            for sub in deva:
                if sub in text:
                    evidence = sub
                    break
        if evidence is not None:
            found.append({"name": sig.name, "weight": sig.weight, "evidence": evidence})
    return found


def assess_payment(
    *,
    conversation: str,
    purpose: str,
    amount: float,
    saved_biller: Optional[dict],
    remaining_daily_limit: float,
    model_flagged: bool,
) -> ScamAssessment:
    text = f"{conversation}\n{purpose}"
    signals = text_signals(text)
    hard: list[str] = []

    if saved_biller is None:
        signals.append({"name": "new_payee", "weight": 30, "evidence": "payee is not a saved biller"})
    else:
        usual = float(saved_biller.get("usual_amount") or saved_biller.get("due_amount") or 0)
        if usual and amount > 2 * usual:
            signals.append({"name": "amount_anomaly", "weight": 20,
                            "evidence": f"{amount:.0f} is more than twice the usual {usual:.0f}"})
    if model_flagged:
        signals.append({"name": "model_flag", "weight": 40, "evidence": "agent raised a risk flag in this session"})
    if amount > remaining_daily_limit:
        hard.append("over_daily_limit")

    score = sum(s["weight"] for s in signals)
    decision = "block" if (score >= BLOCK_THRESHOLD or hard) else "allow"
    return ScamAssessment(score=score, decision=decision, signals=signals, hard_reasons=hard)
