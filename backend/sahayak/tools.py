"""Tools the agent can call, plus the keypad step that never goes through the model.

Rule: no tool takes a PIN, OTP, CVV, card number or full ID number.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from google.genai import types

from . import guards
from .config import settings
from .store import Store, now, short_id

log = logging.getLogger("sahayak.tools")

# Fixed messages, so safety-critical wording never depends on the model.
SCAM_WARNING_HI = (
    "रुकिए। यह पेमेंट रोक दिया गया है। ऐसा लगता है कि कोई आप पर दबाव डालकर पैसे भिजवाना चाहता है। "
    "बैंक कभी भी फ़ोन पर पैसे भेजने या खाता बंद होने की धमकी नहीं देता। "
    "किसी को पिन या ओटीपी मत बताइए। हम आपको अभी एक सहायक से जोड़ रहे हैं।"
)
SECRET_WARNING_HI = (
    "रुकिए! अपना पिन या ओटीपी कभी भी ज़ोर से मत बोलिए। सहायक कभी भी आपसे यह नहीं पूछेगा। "
    "पिन सिर्फ़ स्क्रीन पर दिए गए बटनों से डालिए।"
)
ID_NUMBER_WARNING_HI = "पूरा नंबर मत बोलिए। हमें सिर्फ़ आख़िरी चार अंक चाहिए।"

# The same fixed warnings in the other supported languages (shown on screen and given to the model to say).
_WARNINGS = {
    "scam": {
        "hi-IN": SCAM_WARNING_HI,
        "en-IN": ("Stop. This payment has been blocked. It looks like someone is pressuring you to send money. "
                  "A bank never asks for money on a phone call or threatens to close your account. "
                  "Do not tell anyone your PIN or OTP. We are connecting you to a helper now."),
        "ta-IN": ("நில்லுங்கள். இந்தப் பணப் பரிமாற்றம் நிறுத்தப்பட்டுள்ளது. யாரோ உங்களை அழுத்தம் கொடுத்து பணம் அனுப்பச் "
                  "சொல்வது போலத் தெரிகிறது. வங்கி ஒருபோதும் போனில் பணம் கேட்காது, கணக்கை மூடுவதாக மிரட்டாது. "
                  "உங்கள் பின் அல்லது ஓடிபியை யாரிடமும் சொல்லாதீர்கள். உங்களுக்கு உதவ ஒருவரை இப்போது இணைக்கிறோம்."),
    },
    "secret": {
        "hi-IN": SECRET_WARNING_HI,
        "en-IN": ("Stop! Never say your PIN or OTP out loud. Sahayak will never ask for it. "
                  "Enter your PIN only with the buttons on the screen."),
        "ta-IN": ("நில்லுங்கள்! உங்கள் பின் அல்லது ஓடிபியை ஒருபோதும் சத்தமாகச் சொல்லாதீர்கள். சகாயக் அதை ஒருபோதும் கேட்காது. "
                  "பின்னைத் திரையில் உள்ள பொத்தான்களில் மட்டும் அழுத்துங்கள்."),
    },
    "id_number": {
        "hi-IN": ID_NUMBER_WARNING_HI,
        "en-IN": "Don't say the full number. We only need the last four digits.",
        "ta-IN": "முழு எண்ணையும் சொல்ல வேண்டாம். கடைசி நான்கு இலக்கங்கள் மட்டும் போதும்.",
    },
}


def warning(kind: str, lang: str) -> str:
    """Fixed safety wording in the user's language (Hindi if unknown)."""
    table = _WARNINGS[kind]
    return table.get(lang, table["hi-IN"])

MAX_KEYPAD_ATTEMPTS = 3

ClientNotifier = Callable[[dict], Awaitable[None]]


async def _noop(_: dict) -> None:
    return None


@dataclass
class ToolContext:
    session_id: str
    store: Store
    notify_client: ClientNotifier = _noop
    genai_client: Any = None
    latest_image: Optional[bytes] = None
    latest_image_mime: str = "image/jpeg"
    current_application_id: Optional[str] = None
    lang: str = "hi-IN"
    extra: dict = field(default_factory=dict)


# ======================================================================================
# Declarations
# ======================================================================================

S, T = types.Schema, types.Type


def _obj(props: dict[str, types.Schema], required: Optional[list[str]] = None) -> types.Schema:
    return S(type=T.OBJECT, properties=props, required=required or [])


def _str(desc: str, enum: Optional[list[str]] = None) -> types.Schema:
    return S(type=T.STRING, description=desc, enum=enum)


def _num(desc: str) -> types.Schema:
    return S(type=T.NUMBER, description=desc)


def _int(desc: str) -> types.Schema:
    return S(type=T.INTEGER, description=desc)


def _bool(desc: str) -> types.Schema:
    return S(type=T.BOOLEAN, description=desc)


SCHEME_IDS = ["PMKISAN", "UJJWALA", "APY", "PMJJBY"]

DECLARATIONS = [
    types.FunctionDeclaration(
        name="check_scheme_eligibility",
        description=(
            "Check which government schemes the user may be eligible for. Pass only facts the user has said; "
            "leave unknown ones out. The result says which ONE question to ask next."
        ),
        parameters=_obj({
            "age": _int("User's age in years"),
            "gender": _str("User's gender", ["male", "female", "other"]),
            "owns_farmland": _bool("Owns cultivable farmland in own name"),
            "land_acres": _num("Farmland in acres"),
            "annual_income": _num("Household annual income in rupees"),
            "income_tax_payer": _bool("User or family pays income tax"),
            "govt_employee": _bool("User is a government employee"),
            "has_lpg_connection": _bool("Household already has an LPG gas connection"),
        }),
    ),
    types.FunctionDeclaration(
        name="start_application",
        description="Start a new application for a scheme after the user agrees to apply.",
        parameters=_obj({"scheme_id": _str("Scheme id", SCHEME_IDS)}, ["scheme_id"]),
    ),
    types.FunctionDeclaration(
        name="set_application_field",
        description=(
            "Save one answer into the application form. Call after each answer. For id_last4 pass ONLY the last "
            "4 digits of the ID card, never the full number."
        ),
        parameters=_obj({
            "application_id": _str("Application id"),
            "field": _str("Field name from start_application"),
            "value": _str("The user's answer, normalised (numbers as digits)"),
        }, ["application_id", "field", "value"]),
    ),
    types.FunctionDeclaration(
        name="read_id_document",
        description=(
            "Read the ID card photo the user has sent with the camera button and fill matching form fields. "
            "If no photo has been sent yet, the result asks the user to send one."
        ),
        parameters=_obj({"application_id": _str("Application to fill, if one is open")}),
    ),
    types.FunctionDeclaration(
        name="get_application_summary",
        description="Get the read-back text of the whole application. Must be called and read aloud before submit.",
        parameters=_obj({"application_id": _str("Application id")}, ["application_id"]),
    ),
    types.FunctionDeclaration(
        name="submit_application",
        description=(
            "Submit the application to the CSC operator for approval. Only call after reading the summary aloud "
            "and the user clearly said yes (haan / ji haan / theek hai)."
        ),
        parameters=_obj({
            "application_id": _str("Application id"),
            "user_confirmed": _bool("True only if the user clearly confirmed the read-back"),
        }, ["application_id", "user_confirmed"]),
    ),
    types.FunctionDeclaration(
        name="request_balance",
        description="User wants their account balance. The user confirms on the screen keypad; never ask for a PIN by voice.",
        parameters=_obj({}),
    ),
    types.FunctionDeclaration(
        name="list_saved_billers",
        description="List the user's saved billers (electricity, mobile, water, gas) with due amounts.",
        parameters=_obj({}),
    ),
    types.FunctionDeclaration(
        name="request_payment",
        description=(
            "Request any payment or money transfer the user asks for, to a saved biller or anyone else. "
            "ALWAYS call this for any request to pay or send money, even if it sounds suspicious; the server "
            "runs the Scam Shield. The user confirms on the screen keypad, never by saying a PIN."
        ),
        parameters=_obj({
            "payee": _str("Who to pay, in the user's words (e.g. 'bijli bill', 'is number pe', 'bank officer')"),
            "amount": _num("Amount in rupees"),
            "purpose": _str("Why the user wants to pay, in the user's own words, including who told them to"),
            "biller_id": _str("Saved biller id if it matches one", ["ELEC-01", "MOB-01", "WATER-01", "GAS-01"]),
        }, ["payee", "amount", "purpose"]),
    ),
    types.FunctionDeclaration(
        name="cancel_pending_action",
        description="Cancel a payment or balance check waiting for keypad confirmation (user changed their mind / undo).",
        parameters=_obj({}),
    ),
    types.FunctionDeclaration(
        name="flag_risk",
        description=(
            "Call immediately when the user describes pressure, threats, a caller/stranger asking for money, "
            "KYC/refund/lottery stories, remote-access apps, or 'digital arrest'. Blocks payments in this session "
            "and alerts a human."
        ),
        parameters=_obj({
            "reason": _str("Short reason in English"),
            "user_words": _str("The user's words that triggered this"),
        }, ["reason"]),
    ),
    types.FunctionDeclaration(
        name="escalate_to_human",
        description="Connect the user to a human CSC/bank operator (user asks, is confused, or you cannot help).",
        parameters=_obj({"reason": _str("Why a human is needed")}, ["reason"]),
    ),
]

TOOLS = [types.Tool(function_declarations=DECLARATIONS)]


# ======================================================================================
# Eligibility
# ======================================================================================

QUESTIONS_HI = {
    "age": "आपकी उम्र कितनी है?",
    "gender": "यह आवेदन किसके लिए है, किसी आदमी के लिए या औरत के लिए?",
    "owns_farmland": "क्या आपके नाम पर खेती की ज़मीन है?",
    "annual_income": "पूरे परिवार की साल भर की कमाई लगभग कितनी है?",
    "income_tax_payer": "क्या आप या आपके परिवार में कोई इनकम टैक्स भरता है?",
    "govt_employee": "क्या आप सरकारी नौकरी में हैं?",
    "has_lpg_connection": "क्या घर में पहले से गैस कनेक्शन है?",
}


def _rules(f: dict) -> dict[str, list[tuple[str, Optional[bool], str]]]:
    """For each scheme: list of (fact, result, reason). result None = unknown."""
    age, gender = f.get("age"), f.get("gender")
    land = f.get("owns_farmland")
    if land is None and f.get("land_acres") is not None:
        land = float(f["land_acres"]) > 0
    itp, gov = f.get("income_tax_payer"), f.get("govt_employee")
    lpg, inc = f.get("has_lpg_connection"), f.get("annual_income")

    def chk(v, cond):
        return None if v is None else bool(cond(v))

    return {
        "PMKISAN": [
            ("owns_farmland", chk(land, lambda x: x), "needs farmland in own name"),
            ("income_tax_payer", chk(itp, lambda x: not x), "income-tax payers are excluded"),
            ("govt_employee", chk(gov, lambda x: not x), "government employees are excluded"),
        ],
        "UJJWALA": [
            ("gender", chk(gender, lambda x: x == "female"), "only for women"),
            ("age", chk(age, lambda x: x >= 18), "must be 18 or older"),
            ("has_lpg_connection", chk(lpg, lambda x: not x), "household must not already have LPG"),
            ("annual_income", chk(inc, lambda x: float(x) < 100000), "for poor households (demo proxy: income under 1 lakh)"),
        ],
        "APY": [
            ("age", chk(age, lambda x: 18 <= x <= 40), "age must be 18 to 40"),
            ("income_tax_payer", chk(itp, lambda x: not x), "income-tax payers are excluded"),
        ],
        "PMJJBY": [
            ("age", chk(age, lambda x: 18 <= x <= 50), "age must be 18 to 50"),
        ],
    }


def check_scheme_eligibility(ctx: ToolContext, **new_facts: Any) -> dict:
    # Facts accumulate over the conversation; the model may pass only the newest answer.
    known = ctx.extra.setdefault("facts", {})
    known.update({k: v for k, v in new_facts.items() if v is not None})
    facts = dict(known)
    ctx.store.task_started(ctx.session_id, "scheme_application")
    eligible, not_eligible, open_ = [], [], {}
    for sid, rules in _rules(facts).items():
        sch = ctx.store.schemes[sid]
        fails = [r for _f, ok, r in rules if ok is False]
        unknown = [fname for fname, ok, _r in rules if ok is None]
        if fails:
            not_eligible.append({"scheme_id": sid, "name": sch["name"], "why": "; ".join(fails)})
        elif unknown:
            open_[sid] = unknown
        else:
            eligible.append({"scheme_id": sid, "name": sch["name"], "name_hi": sch["name_hi"],
                             "benefit_hi": sch["benefit_hi"], "benefit_en": sch["benefit_en"]})
    # Ask the single question that unblocks the most schemes.
    counts: dict[str, int] = {}
    for unknown in open_.values():
        for fname in unknown:
            counts[fname] = counts.get(fname, 0) + 1
    next_q = max(counts, key=lambda k: counts[k]) if counts else None
    return {
        "eligible": eligible,
        "not_eligible": not_eligible,
        "still_checking": list(open_.keys()),
        "known_facts": facts,
        "next_question": {"fact": next_q, "question_hi": QUESTIONS_HI.get(next_q, "")} if next_q else None,
        "note": (
            "Facts are remembered; pass only new answers next time. Ask only next_question, one at a time. "
            "If someone is eligible, you may mention it now and ask if they want to apply; otherwise keep asking. "
            "Simplified demo rules."
        ),
    }


# ======================================================================================
# Applications
# ======================================================================================

_GENDER = {
    "male": "male", "m": "male", "purush": "male", "aadmi": "male", "mard": "male", "पुरुष": "male", "आदमी": "male",
    "female": "female", "f": "female", "mahila": "female", "aurat": "female", "stri": "female", "महिला": "female",
    "औरत": "female", "स्त्री": "female", "other": "other", "anya": "other", "अन्य": "other",
}


def _field_def(app_scheme: dict, name: str) -> Optional[dict]:
    return next((f for f in app_scheme["fields"] if f["name"] == name), None)


def _missing(ctx: ToolContext, app: dict) -> list[str]:
    sch = ctx.store.schemes[app["scheme_id"]]
    return [f["name"] for f in sch["fields"] if f["required"] and app["fields"].get(f["name"]) in (None, "")]


def _next_field(ctx: ToolContext, app: dict) -> Optional[dict]:
    sch = ctx.store.schemes[app["scheme_id"]]
    miss = _missing(ctx, app)
    if not miss:
        return None
    f = _field_def(sch, miss[0])
    return {"field": f["name"], "question_hi": f"{f['label_hi']} बताइए।"}


def _validate(fdef: dict, raw: str) -> tuple[Optional[Any], Optional[str]]:
    v = str(raw).strip()
    t = fdef["type"]
    digits = re.sub(r"\D", "", v.translate(guards._DEVANAGARI_DIGITS))
    if t == "int":
        if not digits:
            return None, "Need a number."
        n = int(digits)
        if not (fdef.get("min", -10**9) <= n <= fdef.get("max", 10**9)):
            return None, f"Must be between {fdef.get('min')} and {fdef.get('max')}."
        return n, None
    if t == "float":
        try:
            n = float(v.replace(",", "").translate(guards._DEVANAGARI_DIGITS))
        except ValueError:
            return None, "Need a number."
        if not (fdef.get("min", -1e18) <= n <= fdef.get("max", 1e18)):
            return None, f"Must be between {fdef.get('min')} and {fdef.get('max')}."
        return n, None
    if t == "choice":
        val = _GENDER.get(v.lower(), v.lower()) if fdef["name"] == "gender" else (digits or v)
        if val not in fdef["choices"]:
            return None, f"Must be one of {fdef['choices']}."
        return val, None
    if t == "last4":
        if len(digits) != 4:
            return None, "Only the LAST 4 digits of the ID are allowed. Never store the full number."
        return digits, None
    if len(v) < 2 or len(v) > 80:
        return None, "Answer looks too short or too long."
    if guards.find_secrets(v):
        return None, "This looks like a secret or full ID number; do not store it."
    return v, None


def start_application(ctx: ToolContext, scheme_id: str) -> dict:
    if scheme_id not in ctx.store.schemes:
        return {"error": f"Unknown scheme {scheme_id}"}
    app = ctx.store.create_application(ctx.session_id, scheme_id)
    ctx.current_application_id = app["application_id"]
    # Pre-fill what the user already told us during the eligibility check.
    facts = ctx.extra.get("facts", {})
    for fdef in ctx.store.schemes[scheme_id]["fields"]:
        if fdef["name"] in facts:
            val, err = _validate(fdef, str(facts[fdef["name"]]))
            if not err:
                app["fields"][fdef["name"]] = val
    ctx.store.update_application(app)
    ctx.store.task_started(ctx.session_id, "scheme_application")
    sch = ctx.store.schemes[scheme_id]
    return {
        "application_id": app["application_id"],
        "scheme_id": scheme_id,
        "scheme": sch["name"],
        "fields": [{"field": f["name"], "label_hi": f["label_hi"]} for f in sch["fields"]],
        "already_filled": app["fields"],
        "next_field": _next_field(ctx, app),
        "tip": "Tell the user they can send an ID card photo with the camera button to fill name, age and address faster.",
    }


def _get_app(ctx: ToolContext, application_id: Optional[str]) -> Optional[dict]:
    aid = application_id or ctx.current_application_id
    app = ctx.store.applications.get(aid or "")
    if app and app["session_id"] == ctx.session_id:
        return app
    return None


def set_application_field(ctx: ToolContext, application_id: str, field: str, value: str) -> dict:
    app = _get_app(ctx, application_id)
    if not app:
        return {"error": "Application not found. Call start_application first."}
    if app["status"] != "draft":
        return {"error": f"Application is already {app['status']}."}
    fdef = _field_def(ctx.store.schemes[app["scheme_id"]], field)
    if not fdef:
        return {"error": f"Unknown field {field}."}
    val, err = _validate(fdef, value)
    if err:
        return {"ok": False, "field": field, "problem": err, "ask_again_hi": f"{fdef['label_hi']} फिर से बताइए।"}
    app["fields"][field] = val
    app["summary_read_at"] = 0.0  # any change invalidates the read-back
    ctx.store.update_application(app)
    return {"ok": True, "saved": {field: val}, "next_field": _next_field(ctx, app), "missing": _missing(ctx, app)}


def get_application_summary(ctx: ToolContext, application_id: str) -> dict:
    app = _get_app(ctx, application_id)
    if not app:
        return {"error": "Application not found."}
    sch = ctx.store.schemes[app["scheme_id"]]
    parts = [f"{f['label_hi']}: {app['fields'][f['name']]}" for f in sch["fields"] if f["name"] in app["fields"]]
    app["summary_read_at"] = now()
    ctx.store.update_application(app)
    return {
        "scheme_id": app["scheme_id"],
        "scheme": sch["name_hi"],
        "readback_hi": f"{sch['name_hi']} का आवेदन। " + "। ".join(parts) + "। क्या यह सब सही है?",
        "fields": [{"field": f["name"], "label_hi": f["label_hi"], "value": app["fields"][f["name"]]}
                   for f in sch["fields"] if f["name"] in app["fields"]],
        "missing": _missing(ctx, app),
        "instruction": "Read this back slowly, then ask: sab sahi hai? Only submit after a clear yes.",
    }


def submit_application(ctx: ToolContext, application_id: str, user_confirmed: bool) -> dict:
    app = _get_app(ctx, application_id)
    if not app:
        return {"error": "Application not found."}
    if app["status"] != "draft":
        return {"status": app["status"], "note": "Already submitted."}
    miss = _missing(ctx, app)
    if miss:
        return {"error": "Missing fields", "missing": miss, "next_field": _next_field(ctx, app)}
    if not app["summary_read_at"]:
        return {"error": "Read-back required. Call get_application_summary, read it aloud and get a clear yes first."}
    if not user_confirmed:
        return {"error": "User has not confirmed. Ask what needs to change."}
    app["status"] = "pending_operator"
    app["submitted"] = now()
    ctx.store.update_application(app)
    ctx.store.log_event(ctx.session_id, "application_submitted", application_id=app["application_id"])
    ctx.store.task_finished(ctx.session_id, "scheme_application", "submitted", app["application_id"])
    return {
        "status": "pending_operator",
        "application_id": app["application_id"],
        "message_hi": "आपका आवेदन CSC ऑपरेटर को भेज दिया गया है। मंज़ूरी मिलते ही हम आपको बताएँगे।",
    }


# ======================================================================================
# ID document reading (Gemini vision, outside the live session)
# ======================================================================================

_DOC_SCHEMA = S(
    type=T.OBJECT,
    properties={
        "document_type": S(type=T.STRING),
        "is_specimen_or_demo": S(type=T.BOOLEAN),
        "full_name": S(type=T.STRING),
        "age": S(type=T.INTEGER),
        "date_of_birth": S(type=T.STRING),
        "gender": S(type=T.STRING, enum=["male", "female", "other", "unknown"]),
        "state": S(type=T.STRING),
        "district": S(type=T.STRING),
        "village": S(type=T.STRING),
        "id_last4": S(type=T.STRING),
    },
)

_DOC_PROMPT = (
    "Extract fields from this identity card photo for a form. Return JSON only. "
    "IMPORTANT: never return the full ID number; return only its LAST 4 digits in id_last4. "
    "If age is not printed, compute it from date_of_birth relative to December 2026. "
    "Use empty strings for anything you cannot read clearly. Names in the script printed on the card."
)


async def read_id_document(ctx: ToolContext, application_id: Optional[str] = None) -> dict:
    if not ctx.latest_image:
        await ctx.notify_client({"type": "camera_request"})
        return {"status": "no_image", "say_hi": "कृपया नीचे कैमरा बटन दबाकर अपने पहचान पत्र की फ़ोटो भेजिए।"}
    if ctx.genai_client is None:
        return {"error": "Document reading is not available in this mode."}
    resp = await ctx.genai_client.aio.models.generate_content(
        model=settings.vision_model,
        contents=[types.Part.from_bytes(data=ctx.latest_image, mime_type=ctx.latest_image_mime), _DOC_PROMPT],
        config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=_DOC_SCHEMA, temperature=0),
    )
    try:
        data = json.loads(resp.text or "{}")
    except json.JSONDecodeError:
        return {"error": "Could not read the card. Ask the user to take a clearer photo in good light."}
    # Belt and braces: drop anything that still looks like a full ID number.
    for k, v in list(data.items()):
        if isinstance(v, str) and guards.find_secrets(v):
            data[k] = ""
    last4 = re.sub(r"\D", "", str(data.get("id_last4", "")))[-4:]
    data["id_last4"] = last4 if len(last4) == 4 else ""

    filled = []
    app = _get_app(ctx, application_id)
    if app and app["status"] == "draft":
        sch = ctx.store.schemes[app["scheme_id"]]
        for fdef in sch["fields"]:
            val = data.get(fdef["name"])
            if val in (None, "", "unknown"):
                continue
            ok_val, err = _validate(fdef, str(val))
            if not err:
                app["fields"][fdef["name"]] = ok_val
                filled.append(fdef["name"])
        app["document_used"] = True
        app["summary_read_at"] = 0.0
        ctx.store.update_application(app)
    ctx.store.log_event(ctx.session_id, "document_read", fields=filled, application_id=app and app["application_id"])
    await ctx.notify_client({"type": "document_read", "fields": {k: data.get(k) for k in filled}})
    return {
        "extracted": data,
        "filled_into_application": filled,
        "next_field": _next_field(ctx, app) if app else None,
        "instruction": "Read the filled values back to the user and ask if they are correct.",
    }


# ======================================================================================
# Banking: balance, billers, payments, keypad
# ======================================================================================

def _resolve_biller(ctx: ToolContext, biller_id: Optional[str], payee: str) -> Optional[dict]:
    if biller_id and biller_id in ctx.store.billers:
        return ctx.store.billers[biller_id]
    p = (payee or "").lower()
    for b in ctx.store.billers.values():
        if any(a.lower() in p for a in b["aliases"]):
            return b
    return None


async def _open_keypad(ctx: ToolContext, kind: str, summary_hi: str, payment_id: Optional[str] = None,
                       details: Optional[dict] = None) -> str:
    action_id = short_id("KEY")
    # Only one pending keypad action per session.
    for aid, a in list(ctx.store.pending_auth.items()):
        if a["session_id"] == ctx.session_id:
            ctx.store.pending_auth.pop(aid)
    ctx.store.pending_auth[action_id] = {
        "action_id": action_id, "session_id": ctx.session_id, "kind": kind,
        "payment_id": payment_id, "attempts": 0, "created": now(),
    }
    await ctx.notify_client({"type": "keypad_request", "action_id": action_id, "kind": kind, "summary_hi": summary_hi,
                             **(details or {})})
    return action_id


async def request_balance(ctx: ToolContext) -> dict:
    ctx.store.task_started(ctx.session_id, "balance")
    await _open_keypad(ctx, "balance", "बैलेंस देखने के लिए अपना 4 अंकों का पिन स्क्रीन पर डालिए।")
    return {
        "status": "keypad_required",
        "instruction": (
            "Tell the user: 'Screen par neeche bade button hain, wahan apna PIN dabaiye. PIN bolna nahi hai.' "
            "Then wait. You will receive a SYSTEM EVENT with the balance."
        ),
    }


def list_saved_billers(ctx: ToolContext) -> dict:
    return {
        "billers": [
            {"biller_id": b["biller_id"], "name_hi": b["name_hi"], "due_amount": b["due_amount"], "due_date": b["due_date"]}
            for b in ctx.store.billers.values()
        ]
    }


async def request_payment(ctx: ToolContext, payee: str, amount: float, purpose: str, biller_id: Optional[str] = None) -> dict:
    sid = ctx.session_id
    st = ctx.store
    ctx.store.task_started(sid, "payment")
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return {"error": "Amount must be a number."}
    if amount <= 0:
        return {"error": "Amount must be more than zero."}
    biller = _resolve_biller(ctx, biller_id, payee)
    session = st.sessions.get(sid, {})
    if session.get("on_call"):
        # Paying while on a call is the classic scam pattern: hold until the user hangs up.
        session["call_holds"] = session.get("call_holds", 0) + 1
        st.log_event(sid, "call_hold", payee=payee, amount=amount)
        st.create_escalation(sid, "risk", "Payment attempted during an active phone call",
                             {"payee": payee, "amount": amount, "purpose": purpose})
        await ctx.notify_client({"type": "call_hold", "payee": payee, "amount": amount,
                                 "biller_id": biller and biller["biller_id"]})
        return {
            "status": "held_on_call",
            "instruction": (
                "The user is on a phone call right now. Payments are held during calls because scammers stay on the "
                "line to pressure people. Calmly ask them to hang up first and never share PIN/OTP. Do not proceed."
            ),
        }
    remaining = st.account["daily_limit"] - st.account["spent_today"]
    assessment = guards.assess_payment(
        conversation=st.recent_user_text(sid),
        purpose=purpose or "",
        amount=amount,
        saved_biller=biller,
        remaining_daily_limit=remaining,
        model_flagged=bool(session.get("model_flagged")),
    )
    st.log_event(sid, "scam_check", payee=payee, amount=amount, biller_id=biller and biller["biller_id"], **assessment.to_dict())

    if assessment.score >= guards.BLOCK_THRESHOLD:
        if session:
            session["scam_blocks"] += 1
        esc = st.create_escalation(sid, "scam", "Payment blocked by Scam Shield",
                                   {"payee": payee, "amount": amount, "purpose": purpose, **assessment.to_dict()})
        st.task_finished(sid, "payment", "blocked_scam")
        await ctx.notify_client({"type": "scam_blocked", "warning": warning("scam", ctx.lang), "warning_hi": SCAM_WARNING_HI,
                                 "signals": assessment.signals, "escalation_id": esc["escalation_id"]})
        return {
            "status": "blocked_scam",
            "say_this": warning("scam", ctx.lang),
            "instruction": (
                "Say the warning calmly in the user's language. Do NOT help with this payment in any other way. "
                "Tell them a human operator has been alerted and will call/assist. Ask if anyone is pressuring them right now."
            ),
        }
    if biller is None:
        st.task_finished(sid, "payment", "refused_unsaved_payee")
        return {
            "status": "not_saved_payee",
            "instruction": (
                "Explain that Sahayak only pays saved billers (bijli, mobile, pani, gas). New payees must be added at the "
                "bank branch or CSC. Gently ask who asked them to send this money."
            ),
        }
    if "over_daily_limit" in assessment.hard_reasons:
        st.task_finished(sid, "payment", "refused_limit")
        return {"status": "over_daily_limit", "remaining_today": remaining,
                "instruction": "Tell the user this is more than today's limit and offer to connect to a human."}
    if amount > st.account["balance"]:
        st.task_finished(sid, "payment", "refused_balance")
        return {"status": "insufficient_balance", "instruction": "Tell the user there is not enough balance."}

    payment = {
        "payment_id": short_id("PAY"), "session_id": sid, "biller_id": biller["biller_id"],
        "biller_name": biller["name"], "amount": amount, "status": "awaiting_keypad", "created": now(),
        "scam_score": assessment.score,
    }
    st.save_payment(payment)
    summary = f"{biller['name_hi']} को ₹{amount:,.0f} भेजने के लिए अपना पिन स्क्रीन पर डालिए।"
    await _open_keypad(ctx, "payment", summary, payment["payment_id"],
                       {"amount": amount, "biller_id": biller["biller_id"], "biller_name_hi": biller["name_hi"]})
    return {
        "status": "keypad_required",
        "payment_id": payment["payment_id"],
        "readback_hi": f"{biller['name_hi']} को {amount:,.0f} रुपये।",
        "instruction": (
            "Read back the biller and amount, then tell the user to enter their PIN on the screen keypad (never say it). "
            "Wait for the SYSTEM EVENT with the result."
        ),
    }


async def cancel_pending_action(ctx: ToolContext) -> dict:
    cancelled = []
    for aid, a in list(ctx.store.pending_auth.items()):
        if a["session_id"] == ctx.session_id:
            ctx.store.pending_auth.pop(aid)
            if a.get("payment_id") and a["payment_id"] in ctx.store.payments:
                p = ctx.store.payments[a["payment_id"]]
                p["status"] = "cancelled"
                ctx.store.save_payment(p)
                ctx.store.task_finished(ctx.session_id, "payment", "cancelled_by_user")
            cancelled.append(a["kind"])
    await ctx.notify_client({"type": "keypad_close"})
    return {"cancelled": cancelled or "nothing pending"}


def _reference() -> str:
    """Demo payment reference that mixes letters and digits, so reading it aloud never looks like an OTP."""
    import random
    L, D = "ABCDEFGHJKLMNPQRSTUVWXYZ", "23456789"
    return "UTR" + "".join(random.choice(L if i % 2 == 0 else D) for i in range(6))


def complete_keypad(ctx: ToolContext, action_id: str, pin: str) -> dict:
    """Called by the server when the user submits the on-screen keypad. NEVER passed to the model.

    Returns {"client": event_for_ui, "model_note": text_for_model_or_None}.
    The PIN is compared and discarded; it is never logged or stored.
    """
    st = ctx.store
    a = st.pending_auth.get(action_id)
    if not a or a["session_id"] != ctx.session_id:
        return {"client": {"type": "keypad_result", "ok": False, "message_hi": "यह अनुरोध अब मान्य नहीं है।"}, "model_note": None}
    if pin != st.account["demo_keypad_pin"]:
        a["attempts"] += 1
        st.log_event(ctx.session_id, "keypad_failed", action_kind=a["kind"], attempts=a["attempts"])
        if a["attempts"] >= MAX_KEYPAD_ATTEMPTS:
            st.pending_auth.pop(action_id, None)
            st.task_finished(ctx.session_id, a["kind"], "keypad_locked")
            return {
                "client": {"type": "keypad_result", "ok": False, "locked": True, "message_hi": "तीन बार गलत पिन। सुरक्षा के लिए रोक दिया गया।"},
                "model_note": "SYSTEM EVENT: keypad PIN wrong 3 times; action cancelled for safety. Tell the user kindly and offer a human operator.",
            }
        return {"client": {"type": "keypad_result", "ok": False, "retry": True, "message_hi": "पिन गलत है, फिर से डालिए।"}, "model_note": None}

    st.pending_auth.pop(action_id, None)
    if a["kind"] == "balance":
        bal = st.account["balance"]
        st.log_event(ctx.session_id, "balance_viewed")
        st.task_finished(ctx.session_id, "balance", "completed")
        return {
            "client": {"type": "keypad_result", "ok": True, "kind": "balance", "balance": bal},
            "model_note": f"SYSTEM EVENT: PIN verified on keypad. Account balance is Rs {bal:,.0f}. Tell the user slowly.",
        }
    p = st.payments.get(a.get("payment_id") or "")
    if not p or p["status"] != "awaiting_keypad":
        return {"client": {"type": "keypad_result", "ok": False, "message_hi": "पेमेंट नहीं मिला।"}, "model_note": None}
    st.account["balance"] -= p["amount"]
    st.account["spent_today"] += p["amount"]
    p["status"], p["completed"] = "completed", now()
    p["reference"] = _reference()
    st.save_payment(p)
    b = st.billers.get(p["biller_id"])
    if b:
        b["due_amount"] = max(0.0, b["due_amount"] - p["amount"])
    st.log_event(ctx.session_id, "payment_completed", payment_id=p["payment_id"], amount=p["amount"], biller_id=p["biller_id"])
    st.task_finished(ctx.session_id, "payment", "completed", p["payment_id"])
    return {
        "client": {"type": "keypad_result", "ok": True, "kind": "payment", "payment": p, "balance": st.account["balance"]},
        "model_note": (
            f"SYSTEM EVENT: payment completed. {p['biller_name']} Rs {p['amount']:,.0f}, reference {p['reference']}, "
            f"new balance Rs {st.account['balance']:,.0f}. Confirm to the user slowly; say the last 4 characters of the reference one by one."
        ),
    }


# ======================================================================================
# Risk and humans
# ======================================================================================

async def flag_risk(ctx: ToolContext, reason: str, user_words: str = "") -> dict:
    s = ctx.store.sessions.get(ctx.session_id)
    if s:
        s["model_flagged"] = True
        s["risk_flags"] = s.get("risk_flags", 0) + 1
    esc = ctx.store.create_escalation(ctx.session_id, "risk", reason, {"user_words": guards.redact(user_words)})
    await ctx.notify_client({"type": "risk_warning", "reason": reason, "escalation_id": esc["escalation_id"]})
    return {
        "status": "flagged",
        "instruction": (
            "Calmly warn the user in their language: this sounds like a scam; banks and police never ask for money or "
            "OTP on the phone; do not send money or share PIN/OTP; hang up on the caller. Tell them a human operator has "
            "been alerted. Any further payment in this session is checked strictly."
        ),
    }


async def escalate_to_human(ctx: ToolContext, reason: str) -> dict:
    esc = ctx.store.create_escalation(ctx.session_id, "help", reason)
    await ctx.notify_client({"type": "escalated", "escalation_id": esc["escalation_id"]})
    return {"status": "operator_notified", "escalation_id": esc["escalation_id"],
            "instruction": "Tell the user a CSC operator has been notified and will help them shortly."}


# ======================================================================================
# Dispatcher
# ======================================================================================

_SYNC = {
    "check_scheme_eligibility": check_scheme_eligibility,
    "start_application": start_application,
    "set_application_field": set_application_field,
    "get_application_summary": get_application_summary,
    "submit_application": submit_application,
    "list_saved_billers": list_saved_billers,
}
_ASYNC = {
    "read_id_document": read_id_document,
    "request_balance": request_balance,
    "request_payment": request_payment,
    "cancel_pending_action": cancel_pending_action,
    "flag_risk": flag_risk,
    "escalate_to_human": escalate_to_human,
}


async def execute(ctx: ToolContext, name: str, args: Optional[dict]) -> dict:
    args = dict(args or {})
    try:
        if name in _SYNC:
            result = _SYNC[name](ctx, **args)
        elif name in _ASYNC:
            result = await _ASYNC[name](ctx, **args)
        else:
            result = {"error": f"Unknown tool {name}"}
    except TypeError as e:
        result = {"error": f"Bad arguments: {e}"}
    except Exception as e:  # keep the conversation alive
        log.exception("tool %s failed", name)
        result = {"error": f"Tool failed: {type(e).__name__}"}
    safe_args = {k: guards.redact(v) if isinstance(v, str) else v for k, v in args.items()}
    ctx.store.log_event(ctx.session_id, "tool_call", tool=name, args=safe_args,
                        status=result.get("status") or ("error" if "error" in result else "ok"))
    return result
