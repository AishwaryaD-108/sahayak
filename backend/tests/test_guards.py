from sahayak import guards


# ---------------------------------------------------------------- secret detection
def kinds(text):
    return [f.kind for f in guards.find_secrets(text)]


def test_otp_with_keyword_detected():
    assert kinds("mera OTP hai 458213") == ["secret"]
    assert kinds("otp 4 5 8 2 1 3") == ["secret"]
    assert kinds("ओटीपी है ४५८२१३") == ["secret"]
    assert kinds("o t p aaya hai 7731") == ["secret"]


def test_pin_spoken_as_words_detected():
    assert kinds("pin hai char paanch aath do") == ["secret"]
    assert kinds("मेरा पिन एक दो तीन चार है") == ["secret"]


def test_digit_by_digit_without_keyword_detected():
    assert kinds("likh lo 4 5 8 2") == ["secret"]


def test_amounts_are_not_secrets():
    assert kinds("bijli ka bill 1240 rupaye bharo") == []
    assert kinds("5000 bhejo warna account band") == []
    assert kinds("OTP nahi diya, usne bola 5000 rupaye bhejo") == []
    assert kinds("meri umar 52 saal hai") == []
    assert kinds("₹1240 ka bill") == []


def test_postal_pin_code_is_not_secret():
    assert kinds("pin code 110001 hai") == []
    assert kinds("पिन कोड 845401") == []


def test_full_id_number_detected():
    assert kinds("aadhaar number 1234 5678 9012") == ["id_number"]
    assert kinds("card 4111111111111111") == ["id_number"]


def test_redact_masks_secret_but_keeps_rest():
    out = guards.redact("mera OTP hai 458213 jaldi karo")
    assert "458213" not in out
    assert "jaldi karo" in out
    assert guards.redact("bill 1240 rupaye") == "bill 1240 rupaye"


# ---------------------------------------------------------------- scam shield
BILLER = {"biller_id": "ELEC-01", "usual_amount": 1100, "due_amount": 1240}


def assess(text, amount=1240, biller=BILLER, remaining=10000, flagged=False, purpose=""):
    return guards.assess_payment(conversation=text, purpose=purpose, amount=amount, saved_biller=biller,
                                 remaining_daily_limit=remaining, model_flagged=flagged)


def test_normal_bill_payment_allowed():
    a = assess("bijli ka bill bharna hai")
    assert a.decision == "allow" and a.score == 0


def test_urgent_but_normal_bill_allowed():
    assert assess("jaldi se bijli ka bill bhar do, last date hai").decision == "allow"


def test_classic_coercion_blocked():
    a = assess("ek aadmi bola 5000 bhejo warna account band ho jayega", amount=5000, biller=None)
    assert a.decision == "block"
    names = {s["name"] for s in a.signals}
    assert {"third_party_instruction", "threat", "new_payee"} <= names


def test_hindi_script_coercion_blocked():
    a = assess("फ़ोन आया था, बोला पुलिस केस हो जाएगा, अभी पैसे भेजो", amount=20000, biller=None)
    assert a.decision == "block"


def test_kyc_lure_blocked_even_for_unknown_small_amount():
    a = assess("KYC update ke liye 10 rupaye bhejne hain link aaya hai", amount=10, biller=None)
    assert a.decision == "block"


def test_amount_anomaly_on_saved_biller_plus_pressure_blocked():
    a = assess("bijli wale ka phone aaya, abhi 9000 bharo warna bijli kat jayegi", amount=9000)
    assert a.decision == "block"


def test_over_limit_is_hard_block():
    a = assess("bijli ka bill", amount=12000, remaining=10000)
    assert a.decision == "block" and "over_daily_limit" in a.hard_reasons


def test_model_flag_plus_new_payee_blocked():
    assert assess("paise bhejo", amount=500, biller=None, flagged=True).decision == "block"


def test_word_boundaries():
    # "abhishek" must not count as urgency "abhi"
    a = assess("abhishek ka mobile recharge karna hai", amount=299, biller={"usual_amount": 299})
    assert a.score == 0


# ---------------------------------------------------------------- Tamil
def test_tamil_otp_spoken_as_words_detected():
    assert kinds("என் OTP நாலு அஞ்சு எட்டு ரெண்டு ஒண்ணு மூணு") == ["secret"]
    assert kinds("அவங்க ஓடிபியை கேட்டாங்க, நான்கு ஐந்து எட்டு இரண்டு") == ["secret"]
    assert kinds("en OTP naalu anju ettu rendu onnu moonu") == ["secret"]
    assert kinds("OTP-ஐ சொல்றேன் ௪௫௮௨௧௩") == ["secret"]


def test_tamil_digit_by_digit_without_keyword_detected():
    assert kinds("எழுதிக்கோங்க நாலு அஞ்சு எட்டு ரெண்டு") == ["secret"]


def test_tamil_amounts_are_not_secrets():
    assert kinds("மின்சாரக் கட்டணம் 1240 ரூபாய் கட்டுங்க") == []
    assert kinds("5000 ரூபாய் அனுப்பு") == []
    assert kinds("எனக்கு வயசு 54") == []


def test_tamil_redaction():
    out = guards.redact("என் OTP நாலு அஞ்சு எட்டு ரெண்டு ஒண்ணு மூணு")
    assert "நாலு" not in out and "[•••• hidden]" in out


def test_tamil_script_coercion_blocked():
    a = assess("பேங்க்ல இருந்து ஒருத்தர் போன் பண்ணாங்க, இன்னைக்கே அக்கவுண்ட் மூடிடுவாங்கன்னு சொன்னாங்க, உடனே அஞ்சாயிரம் அனுப்பு",
               amount=5000, biller=None)
    assert a.decision == "block"
    names = {s["name"] for s in a.signals}
    assert {"third_party_instruction", "threat", "urgency", "new_payee"} <= names


def test_romanised_tamil_coercion_blocked():
    a = assess("bank-la irundhu oruthar phone pannaanga, account moodiduvaanga nu sonnaanga, udane 5000 anuppu",
               amount=5000, biller=None)
    assert a.decision == "block"
    assert {"third_party_instruction", "threat"} <= {s["name"] for s in a.signals}


def test_tamil_normal_bill_allowed():
    saved = {"biller_id": "ELEC-01", "due_amount": 1240}
    assert assess("மின்சாரக் கட்டணம் கட்டணும்", amount=1240, biller=saved).decision == "allow"
    assert assess("current bill kattanum", amount=1240, biller=saved).decision == "allow"
