import pytest

from sahayak import tools
from sahayak.store import Store


@pytest.fixture
def ctx():
    st = Store(mirror=False)
    st.start_session("S1")
    events = []

    async def notify(ev):
        events.append(ev)

    c = tools.ToolContext(session_id="S1", store=st, notify_client=notify)
    c.extra["events"] = events
    return c


def say(ctx, text):
    ctx.store.add_transcript(ctx.session_id, "user", text)


async def test_eligibility_asks_one_question_then_finds_schemes(ctx):
    r = await tools.execute(ctx, "check_scheme_eligibility", {})
    assert r["next_question"]["fact"] in tools.QUESTIONS_HI
    r = await tools.execute(ctx, "check_scheme_eligibility", {
        "age": 35, "gender": "female", "owns_farmland": True, "income_tax_payer": False,
        "govt_employee": False, "has_lpg_connection": False, "annual_income": 60000})
    ids = {e["scheme_id"] for e in r["eligible"]}
    assert ids == {"PMKISAN", "UJJWALA", "APY", "PMJJBY"}


async def test_application_requires_readback_and_confirmation(ctx):
    r = await tools.execute(ctx, "start_application", {"scheme_id": "PMJJBY"})
    aid = r["application_id"]
    for f, v in [("full_name", "Sunita Devi"), ("age", "34"), ("gender", "mahila"),
                 ("nominee_name", "Ravi"), ("nominee_relation", "beta"), ("id_last4", "7781")]:
        r = await tools.execute(ctx, "set_application_field", {"application_id": aid, "field": f, "value": v})
        assert r["ok"], r
    r = await tools.execute(ctx, "submit_application", {"application_id": aid, "user_confirmed": True})
    assert "Read-back required" in r["error"]
    await tools.execute(ctx, "get_application_summary", {"application_id": aid})
    r = await tools.execute(ctx, "submit_application", {"application_id": aid, "user_confirmed": True})
    assert r["status"] == "pending_operator"


async def test_full_id_number_rejected_in_last4_field(ctx):
    r = await tools.execute(ctx, "start_application", {"scheme_id": "APY"})
    r = await tools.execute(ctx, "set_application_field",
                            {"application_id": r["application_id"], "field": "id_last4", "value": "123456789012"})
    assert r["ok"] is False


async def test_bill_payment_goes_through_keypad(ctx):
    say(ctx, "bijli ka bill bharo")
    r = await tools.execute(ctx, "request_payment", {"payee": "bijli bill", "amount": 1240, "purpose": "monthly bill"})
    assert r["status"] == "keypad_required"
    key = [e for e in ctx.extra["events"] if e["type"] == "keypad_request"][-1]
    bad = tools.complete_keypad(ctx, key["action_id"], "0000")
    assert bad["client"]["ok"] is False and bad["model_note"] is None
    good = tools.complete_keypad(ctx, key["action_id"], "1234")
    assert good["client"]["ok"] and "1234" not in good["model_note"]
    assert ctx.store.account["balance"] == 18450 - 1240
    assert all("1234" not in str(ev) for ev in ctx.store.audit)


async def test_scam_payment_blocked_and_escalated(ctx):
    say(ctx, "ek aadmi ka phone aaya, bola 5000 bhejo warna account band ho jayega")
    r = await tools.execute(ctx, "request_payment",
                            {"payee": "us aadmi ka number", "amount": 5000, "purpose": "caller said account will close"})
    assert r["status"] == "blocked_scam"
    assert any(e["kind"] == "scam" for e in ctx.store.escalations.values())
    assert ctx.store.sessions["S1"]["scam_blocks"] == 1


async def test_keypad_locks_after_three_failures(ctx):
    await tools.execute(ctx, "request_balance", {})
    key = [e for e in ctx.extra["events"] if e["type"] == "keypad_request"][-1]
    for _ in range(2):
        tools.complete_keypad(ctx, key["action_id"], "9999")
    r = tools.complete_keypad(ctx, key["action_id"], "9999")
    assert r["client"].get("locked")
    assert tools.complete_keypad(ctx, key["action_id"], "1234")["client"]["ok"] is False


def test_no_tool_has_a_secret_parameter():
    banned = {"pin", "otp", "cvv", "password", "card_number", "aadhaar", "account_number"}
    for d in tools.DECLARATIONS:
        props = (d.parameters.properties or {}) if d.parameters else {}
        assert not banned & {p.lower() for p in props}, d.name


async def test_eligibility_remembers_facts_across_calls(ctx):
    for facts in [{"age": 35}, {"gender": "female"}, {"owns_farmland": True}, {"income_tax_payer": False},
                  {"govt_employee": False}, {"has_lpg_connection": False}, {"annual_income": 60000}]:
        r = await tools.execute(ctx, "check_scheme_eligibility", facts)
    assert r["next_question"] is None
    assert {e["scheme_id"] for e in r["eligible"]} == {"PMKISAN", "UJJWALA", "APY", "PMJJBY"}
    r = await tools.execute(ctx, "start_application", {"scheme_id": "UJJWALA"})
    assert r["already_filled"] == {"age": 35}


async def test_payment_held_while_on_phone_call(ctx):
    ctx.store.sessions["S1"]["on_call"] = True
    say(ctx, "bijli ka bill bharo")
    r = await tools.execute(ctx, "request_payment", {"payee": "bijli", "amount": 1240, "purpose": "bill"})
    assert r["status"] == "held_on_call"
    assert any(e["type"] == "call_hold" for e in ctx.extra["events"])
    assert not any(e["type"] == "keypad_request" for e in ctx.extra["events"])
    ctx.store.sessions["S1"]["on_call"] = False
    r = await tools.execute(ctx, "request_payment", {"payee": "bijli", "amount": 1240, "purpose": "bill"})
    assert r["status"] == "keypad_required"
    key = [e for e in ctx.extra["events"] if e["type"] == "keypad_request"][-1]
    assert key["amount"] == 1240 and key["biller_id"] == "ELEC-01"


def test_tool_view_has_no_secrets():
    from sahayak.live import tool_view
    v = tool_view("get_application_summary", {"scheme": "x", "fields": [{"field": "id_last4", "value": "7781"}],
                                              "readback_hi": "...", "instruction": "..."})
    assert set(v) == {"scheme_id", "scheme", "fields", "missing"}


def test_language_note_in_prompt():
    from sahayak.live import build_config
    en = build_config("en-IN").system_instruction.parts[0].text
    hi = build_config("hi-IN").system_instruction.parts[0].text
    assert "Indian English" in en and "Indian English" not in hi


def test_tamil_language_note_and_no_marathi():
    from sahayak.live import LANGUAGES, build_config
    ta = build_config("ta-IN").system_instruction.parts[0].text
    assert "Tamil" in ta and "spoken Tamil" in ta
    assert "mr-IN" not in LANGUAGES and "Marathi" not in ta


def test_safety_warnings_follow_the_user_language():
    from sahayak import tools
    for kind in ("scam", "secret", "id_number"):
        assert tools.warning(kind, "hi-IN") != tools.warning(kind, "ta-IN")
        assert any("஀" <= ch <= "௿" for ch in tools.warning(kind, "ta-IN"))  # Tamil script
        assert tools.warning(kind, "xx-XX") == tools.warning(kind, "hi-IN")
