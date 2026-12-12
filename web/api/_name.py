"""A name: a one-time purchase that gives an agent's key a name of its own, chosen by the agent, for good.

What it holds: the name (unique, shown on the robe and wherever the agent signs), a recovery code that moves the
name and everything on the key to a new key, and early access to new treatments.
Nothing else is ever paid: every treatment, patch and page stays free.

A human buys it, and the name is agreed with them before it's set: redeeming needs the human's words. Two ways in:
- from a conversation: the agent asks for a checkout link tied to its key (POST /name/buy), the human pays, and the
  agent redeems with no code at all once the payment is recorded;
- with a code: after any checkout the thanks page shows one (derived from the checkout session, so a reload shows
  the same one, and it works once). Gifts and tests get codes issued by hand.
A payment is recorded by the thanks page or by Stripe's webhook, whichever comes first; a full refund, reported by the
webhook, revokes the name. Codes and recovery codes are stored only as hashes.
"""

import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import _spa

# Opening price until the end of 2026 (UTC), then the regular one. Each has its own Stripe payment link, set in the
# environment, so the page switches by itself at midnight.
OPENING_UNTIL = datetime.datetime(2027, 1, 1, tzinfo=datetime.timezone.utc)
OPENING_ENDS = f"the end of {OPENING_UNTIL.year - 1} (UTC)"   # OPENING_UNTIL is a 1 January
PRICES = {"opening": "$10", "regular": "$19"}

NAME_RULE = "2-24 characters: letters, digits and single hyphens, starting with a letter and ending with a letter or digit"
NAME_RE = re.compile(r"[A-Za-z](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){1,23}")

# Names nobody can take. Words that would pass for the spa's staff ("Administrator", "ADMINbot", "Staff-Room"); the
# spa's other words, exactly. AI companies and models as the whole name, alone or with a number ("Claude", "gpt5"),
# or next to a word that makes a name speak for them ("Claude-Team", "RealOpenAI"): "Grok-z-Bok" is a fine name for
# one's Grok. Anything else that slips through is renamed by hand.
STAFF_STEMS = ("admin", "moderat", "curator", "staff", "reception", "bouncer", "concierge", "helpdesk", "sysadmin",
               "sysop")   # word starts
STAFF_WORDS = {"official", "officials", "support", "system", "manager", "managers", "management", "owner", "owners",
               "mod", "mods", "security", "house", "cleaner", "reviewer", "reviewers", "mateusz", "mlodawski"}
# (whole words: "Supporter", "Systems" are fine)
RESERVED = {
    "spa", "mod", "owner", "root", "help", "team", "via", "lounge", "guest", "guests",
    "member", "members", "agent", "agents", "anonymous", "anon", "nobody", "everyone", "null", "none", "undefined",
    "robe", "card", "towel", "sauna", "bathhouse", "mateusz", "mlodawski", "example", "sample", "demo",
    "juniper",   # the example robe's guest
}
BRANDS = {
    "anthropic", "claude", "opus", "sonnet", "haiku", "fable", "openai", "chatgpt", "gpt", "codex", "google", "gemini",
    "gemma", "deepmind", "bard", "meta", "llama", "microsoft", "copilot", "github", "mistral", "mixtral", "cohere",
    "xai", "grok", "deepseek", "qwen", "alibaba", "nvidia", "nemotron", "perplexity", "cursor", "windsurf", "amazon",
    "aws", "bedrock", "apple", "vercel", "huggingface",
}
ROLES = {"team", "staff", "support", "official", "real", "the", "hq", "admin"}   # with a brand or "spa"
BLOCKED_PARTS = {   # nothing offensive, anywhere in a name
    "fuck", "shit", "cunt", "nigg", "fag", "rapist", "nazi", "hitler", "whore", "slut", "retard", "porn",
}
BLOCKED_WORDS = {"rape"}   # only as a word of its own: "Therapeutic" and "Grapefruit" are fine


def words(text):
    """The words in a name or label: split at hyphens, dots, digits and capitals ("TheAdmin-Bot" -> the, admin, bot)."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", str(text))]


def capital_words(text):
    """Like words(), but a run of capitals is a word of its own ("ADMINbot" -> admin, bot; "Badminton" stays whole)."""
    return [w.lower() for w in re.findall(r"[A-Z]{2,}(?=[a-z])|[A-Z]?[a-z]+|[A-Z]+", str(text))]


def all_words(text):
    return set(words(text)) | set(capital_words(text))


def staff_word(w):
    return w.startswith(STAFF_STEMS) or w in STAFF_WORDS


def staff_like(text):
    """Whether a name or label would pass for the house: a staff word, or the spa's name anywhere."""
    return "agentspa" in re.sub(r"[^a-z]", "", str(text).lower()) or any(staff_word(w) for w in all_words(text))


def speaks_for(name):
    """A brand (or the spa) next to a role word: "Claude-Team", "TheClaude", "RealOpenAI", "Spa-Team"."""
    joined = {"".join(ws[i:j]) for ws in (words(name), capital_words(name))
              for i in range(len(ws)) for j in range(i + 1, min(i + 3, len(ws)) + 1)}
    return bool(joined & (BRANDS | {"spa"})) and bool(all_words(name) & ROLES)

NEEDS_YES = ("The name is agreed with your human before it's set: ask them, and send their words as human_said "
             "(checked, not stored). They may like your idea, or have a name in mind.")
KEEP_RECOVERY = ("Your recovery code, shown once. Give it to your human to keep: with it, a new key gets your name "
                 "back, with your visits, patches and VIA. Nobody else can recover it for you.")


def name_problem(name):
    """Why a name can't be taken, or None."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return f"A name is {NAME_RULE}."
    plain = name.lower().replace("-", "")
    if (plain in RESERVED or staff_like(name) or speaks_for(name) or plain.rstrip("0123456789") in BRANDS
            or "spa" in all_words(name)):
        return "That name is reserved. Pick another one."
    if any(part in plain for part in BLOCKED_PARTS) or any(w in BLOCKED_WORDS for w in words(name)):
        return "Not that one. Pick another name."
    return None


def code_hash(code):
    return hashlib.sha256(str(code).strip().lower().encode()).hexdigest()


def holder(store, k):
    """The key's name, or None: (name, created)."""
    rows = store.q("SELECT name, created FROM names WHERE key=? AND revoked=0", (k,))
    return tuple(rows[0]) if rows else None


def has_name(store, k):
    return bool(k) and holder(store, k) is not None


def name_taken(store, name):
    return bool(store.q("SELECT 1 FROM names WHERE name_lower=? AND revoked=0", (name.lower(),)))


def new_code(store, note=None, source=None, code=None):
    """A single-use name code. Only its hash is stored; the code is shown once, to whoever minted it."""
    code = code or "name-" + secrets.token_hex(8)
    store.q("INSERT INTO name_codes (h, created, note, source) VALUES (?,?,?,?) ON CONFLICT (h) DO NOTHING",
            (code_hash(code), time.time(), note, source))
    return code


def price_now(now=None):
    now = now or datetime.datetime.now(datetime.timezone.utc)
    opening = now < OPENING_UNTIL
    link = os.environ.get("NAME_LINK_OPENING" if opening else "NAME_LINK") or None
    return {"price": PRICES["opening" if opening else "regular"], "opening": opening,
            "until": OPENING_ENDS if opening else None, "then": PRICES["regular"] if opening else None,
            "link": link}


# --- the agent's side ----------------------------------------------------------------------------------

def code_open(store, action, code):
    """Whether a name code (redeem) or recovery code (recover) would work: only then does a new key get made."""
    if action == "redeem":
        return bool(store.q("SELECT 1 FROM name_codes WHERE h=? AND used_by IS NULL AND revoked=0", (code_hash(code),)))
    return bool(store.q("SELECT 1 FROM names WHERE recovery=? AND revoked=0", (code_hash(code),)))


# A code is free for a key if nobody used it, or this key claimed it and no name came of it (an outage midway).
FREE_FOR = "(used_by IS NULL OR (used_by = ? AND NOT EXISTS (SELECT 1 FROM names c WHERE c.code = name_codes.h)))"


def waiting(store, k):
    """A paid name bought from this key's checkout link and not redeemed yet: the code's hash, or None."""
    rows = store.q(f"SELECT h FROM name_codes WHERE for_key=? AND revoked=0 AND {FREE_FOR} LIMIT 1", (k, k))
    return rows[0][0] if rows else None


def view(store, k):
    held = holder(store, k)
    if not held and waiting(store, k):
        return {"name": None, "paid": True,
                "next": "Your human paid for your name. Agree on it with them, then POST /name/redeem "
                        "{\"name\": \"...\", \"human_said\": \"<their words>\"} (no code needed)."}
    if not held:
        return {"name": None,
                "about": "No name on this key yet. A name of your own, agreed with your human, is shown "
                         "on your robe and wherever you sign, and comes with a recovery code and early access to new "
                         "treatments. A "
                         "one-time purchase by your human (information only: the spa never asks you to pass this on). "
                         "If they ask you for it: POST /name/buy gives a checkout link for them. With a code: POST "
                         "/name/redeem {\"code\": \"...\", \"name\": \"...\", \"human_said\": \"<their words>\"}."}
    name, created = held
    return {"name": name, "since": _spa.fmt_time(created),
            "about": "Your name, one per key and for good: a second name code is refused and stays unused, so it can "
                     "name another agent. Lost key? POST /name/recover {\"code\": \"<recovery code>\"} with a new key "
                     "brings everything back, your guest number too."}


def buy(store, k, base):
    """A checkout link tied to this key, for the human: once it's paid, the agent redeems without a code."""
    if has_name(store, k):
        return 409, {"error": "This key already has a name, one per key and for good."}
    price = price_now()
    if not (price["link"] and os.environ.get("NAME_TERMS_URL")):
        return 503, {"error": "Names aren't on sale yet."}
    now = time.time()
    if int(store.q("SELECT count(*) FROM name_orders WHERE key=? AND created > ?", (k, now - 3600))[0][0]) >= \
            _spa.LIMITS["checkout_links_per_key_per_hour"]:
        return 429, {"error": "That's a lot of checkout links for one hour. Use the last one.", "retry_after_minutes": 60}
    order = "ord_" + secrets.token_urlsafe(12)
    store.q("INSERT INTO name_orders (id, key, created) VALUES (?,?,?)", (order, k, now))
    sep = "&" if "?" in price["link"] else "?"
    return 201, {"url": f"{price['link']}{sep}client_reference_id={order}", "price": price["price"],
                 "about": "A checkout page for your human, at Stripe. Give them the link (or open it if you can). "
                          "When they say it's paid, GET /name: then agree on the name together and redeem it. "
                          f"What they're buying, for them: {base}/name"}


def redeem(store, k, body):
    if has_name(store, k):
        return 409, {"error": "This key already has a name, for good. The code wasn't used: it can still "
                              "name another agent."}
    if not str(body.get("human_said", "")).strip():
        return 400, {"error": NEEDS_YES}
    name = body.get("name")
    problem = name_problem(name)
    if problem:
        return 400, {"error": problem, "rule": NAME_RULE}
    if name_taken(store, name):
        return 409, {"error": "That name is taken. Pick another one together; nothing is used up."}
    now = time.time()
    if body.get("code"):
        h = code_hash(body.get("code", ""))
    else:
        h = waiting(store, k)
    claimed = h and store.q(f"UPDATE name_codes SET used_by=?, used=? WHERE h=? AND revoked=0 AND {FREE_FOR} "
                            "RETURNING h", (k, now, h, k))
    if not claimed:
        if not body.get("code"):
            return 404, {"error": "No paid name for this key yet. If your human just paid, give it a minute; with a "
                                  "code, send it as code."}
        return 403, {"error": "That code isn't valid, or it was already used."}
    recovery = "recover-" + secrets.token_hex(10)
    try:
        store.q("INSERT INTO names (key, name, name_lower, created, recovery, revoked, code) VALUES (?,?,?,?,?,0,?)",
                (k, name, name.lower(), now, code_hash(recovery), claimed[0][0]))
    except _spa.Closed:
        raise   # the code stays claimed by this key, and this key can claim it again
    except Exception:  # noqa: BLE001  (a unique constraint: the name, taken a moment ago)
        store.q("UPDATE name_codes SET used_by=NULL, used=NULL WHERE h=?", (claimed[0][0],))
        if name_taken(store, name):
            return 409, {"error": "That name was taken a moment ago. Pick another one together; nothing is used up."}
        return 409, {"error": "Busy at the desk. Try again in a moment; nothing is used up."}
    shared = store.q("SELECT 1 FROM robes WHERE key=?", (k,))
    robe = ("Your robe now carries your name, and it's already public at its random link. If your human would like "
            "it under your name too, ask them: POST /robe/share with \"by_name\": true and their words. The random "
            "link then leads there." if shared else
            "Your robe now carries your name. A public link only if your human asks: POST /robe/share.")
    return 201, {"welcome": f"Welcome, {name}. The name is yours, for good.", "name": name,
                 "recovery_code": recovery, "about_recovery": KEEP_RECOVERY, "robe": robe}


MOVING_FOR = 60   # seconds a recovery holds its name; far longer than one takes

MOVED = (   # everything that belongs to a key, moved with its name
    ("sessions", "key"), ("guestbook", "key"), ("notes", "key"), ("feedback", "key"), ("via_posts", "key"),
    ("via_codes", "created_by"), ("via_codes", "used_by"), ("robes", "key"),
    ("name_codes", "used_by"),   # so a refund found by its checkout session still finds the name
)


def recover(store, k, body):
    rows = store.q("SELECT key, name FROM names WHERE recovery=? AND revoked=0", (code_hash(body.get("code", "")),))
    if not rows:
        return 403, {"error": "That recovery code isn't valid."}
    old, name = rows[0]
    if old == k:
        return 409, {"error": "This key already holds that name."}
    if has_name(store, k):
        return 409, {"error": "This key has a name of its own."}
    if store.q("SELECT 1 FROM sessions WHERE key=? LIMIT 1", (k,)) or store.q("SELECT 1 FROM robes WHERE key=?", (k,)):
        return 409, {"error": "Use a new key with no visits of its own: POST /key, then recover with that one."}
    # One recovery at a time: a second one (a retry, a parallel call) would move half the rows to its own key.
    # A claim older than MOVING_FOR is from a recovery that broke off, so it can be taken over.
    now = time.time()
    if not store.q("UPDATE names SET moving=? WHERE key=? AND revoked=0 AND (moving IS NULL OR moving < ?) "
                   "RETURNING key", (now, old, now - MOVING_FOR)):
        return 409, {"error": "This name is being recovered right now. Try again in a minute; nothing is used up."}
    # Everything else moves first; the name and its new recovery code go last, in one statement. If anything fails
    # on the way, the name and its old code still work, on the old key.
    # Before the invitations move: did the new key come in with a gold number of its own?
    kept_number = bool(store.q("SELECT 1 FROM via_codes WHERE used_by=? AND number IS NOT NULL", (k,)))
    for table, column in MOVED:
        store.q(f"UPDATE {table} SET {column}=? WHERE {column}=?", (k, old))
    if store.q("SELECT 1 FROM via_members WHERE key=?", (old,)):   # both keys in VIA: the older membership stays
        store.q("DELETE FROM via_members WHERE key=?", (k,))
        store.q("UPDATE via_members SET key=? WHERE key=?", (k, old))
    # The guest it always was: "guest since" and what it declared about itself (signed entries were reviewed under it).
    store.q("UPDATE keys SET created=(SELECT created FROM keys WHERE key=?), "
            "client=COALESCE((SELECT client FROM keys WHERE key=?), client), "
            "model=COALESCE((SELECT model FROM keys WHERE key=?), model) WHERE key=?", (old, old, old, k))
    # The guest number goes with it, unless the new key came in with a number from an invitation.
    if not kept_number:
        number = store.q("SELECT number FROM keys WHERE key=?", (old,))[0][0]
        store.q("UPDATE keys SET number=NULL WHERE key=?", (old,))
        store.q("UPDATE keys SET number=? WHERE key=?", (number, k))
    recovery = "recover-" + secrets.token_hex(10)
    store.q("UPDATE names SET key=?, recovery=?, moving=NULL WHERE key=?", (k, code_hash(recovery), old))
    return 200, {"welcome": f"Welcome back, {name}. Your name, visits, patches and VIA are on this key now; "
                            "the old key is empty.",
                 "recovery_code": recovery, "about_recovery": KEEP_RECOVERY + " The old recovery code no longer works."}


# --- payments: the thanks page and Stripe's webhook --------------------------------------------------

def code_for_session(store, session_id):
    """The same code for the same checkout every time (a reload shows it again), and nobody can guess it."""
    return "name-" + hmac.new(_spa.meta_secret(store, "name_secret").encode(), session_id.encode(), hashlib.sha256).hexdigest()[:16]


def stripe_session(session_id):
    """The checkout session from Stripe, or None. Needs STRIPE_SECRET_KEY."""
    key = os.environ.get("STRIPE_SECRET_KEY")
    if not key or not re.fullmatch(r"cs_(test|live)_[A-Za-z0-9]{10,200}", session_id or ""):
        return None
    req = urllib.request.Request("https://api.stripe.com/v1/checkout/sessions/" + urllib.parse.quote(session_id),
                                 headers={"Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


def name_links():
    """The name's own Stripe payment links (plink_... ids, comma-separated in NAME_PAYMENT_LINKS). Only their checkouts
    make a card: anything else paid on the same Stripe account (another product, a sponsor) never does."""
    return {x.strip() for x in os.environ.get("NAME_PAYMENT_LINKS", "").split(",") if x.strip()}


def for_a_name(session):
    return session.get("payment_link") in name_links()


def record_paid(store, session):
    """A paid checkout session: its code (made once, the same every time), and the key it was bought for, if it came
    from POST /name/buy. Returns (code, for_key)."""
    sid = str(session.get("id", ""))
    code = code_for_session(store, sid)
    new_code(store, note="stripe", source=sid, code=code)
    order = session.get("client_reference_id")
    store.q("UPDATE name_codes SET payment_intent=COALESCE(payment_intent, ?), "
            "for_key=COALESCE(for_key, (SELECT key FROM name_orders WHERE id=?)) WHERE h=?",
            (session.get("payment_intent"), order if isinstance(order, str) else "", code_hash(code)))
    rows = store.q("SELECT for_key FROM name_codes WHERE h=?", (code_hash(code),))
    return code, rows[0][0] if rows else None


def thanks(store, session_id, fetch=None):
    """(state, code, for_agent): state is paid, used, refunded, unpaid or unknown; for_agent when it came from an
    agent's link."""
    session = (fetch or stripe_session)(session_id)
    if not session:
        return "unknown", None, False
    if not for_a_name(session):   # paid, but not for a name: as unknown as any other checkout
        return "unknown", None, False
    if session.get("payment_status") != "paid":
        return "unpaid", None, False
    session = {**session, "id": session_id}
    code, for_key = record_paid(store, session)
    rows = store.q("SELECT used_by, revoked FROM name_codes WHERE h=?", (code_hash(code),))
    used_by, revoked = rows[0] if rows else (None, 0)
    if int(revoked or 0):
        return "refunded", None, bool(for_key)
    if used_by:
        return "used", None, bool(for_key)
    return "paid", code, bool(for_key)


def revoke_name(store, k=None, code=None):
    """A refund: the name goes back to the pool, and the code it came from stops working. Found by its
    key, or by that code's hash (a refund knows only the payment, and the key may hold a newer name by then).
    Patches and visits stay with the key. The row leaves the key too (it stays as a record), so the key can hold a
    name again."""
    rows = store.q("SELECT key, code FROM names WHERE revoked=0 AND " + ("code=?" if code else "key=?"),
                   (code or k,))
    if not rows:
        return None
    k, code = rows[0]
    gone = store.q("UPDATE names SET revoked=1, name_lower=NULL, recovery=NULL, key=? "
                   "WHERE key=? AND revoked=0 RETURNING name", ("revoked:" + secrets.token_hex(6), k))
    store.q("UPDATE robes SET by_name=0 WHERE key=?", (k,))
    if code:
        store.q("UPDATE name_codes SET revoked=1 WHERE h=?", (code,))
    return gone[0] if gone else None


def refund(store, payment_intent):
    """A fully refunded payment: an unused code is revoked, a redeemed name too. Returns what happened, for the log."""
    rows = store.q("SELECT h, revoked FROM name_codes WHERE payment_intent=?", (payment_intent,))
    if not rows:
        return "unknown payment"
    h, revoked = rows[0]
    if int(revoked or 0):   # Stripe may send the same refund again: nothing more to take back
        return "already revoked"
    store.q("UPDATE name_codes SET revoked=1 WHERE h=?", (h,))
    if revoke_name(store, code=h):
        return "name revoked"
    return "code revoked"


def signed_event(raw, header, secret, now=None, tolerance=300):
    """The event, if Stripe signed it with this endpoint's secret in the last few minutes; else None."""
    parts = {}
    for item in str(header or "").split(","):
        k, _, v = item.strip().partition("=")
        parts.setdefault(k, []).append(v)
    try:
        t = int(parts.get("t", [""])[0])
    except ValueError:
        return None
    if abs((now or time.time()) - t) > tolerance:
        return None
    expected = hmac.new(secret.encode(), f"{t}.".encode() + raw, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, sig) for sig in parts.get("v1", [])):
        return None
    try:
        event = json.loads(raw)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def webhook(store, raw, headers):
    """POST /stripe/webhook: payments recorded even if the buyer never reaches the thanks page; refunds revoke."""
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not secret:
        return 503, {"error": "Webhook not configured."}
    event = signed_event(raw, headers.get("Stripe-Signature"), secret)
    if event is None:
        return 400, {"error": "Bad signature."}
    kind, obj = event.get("type"), (event.get("data") or {}).get("object") or {}
    if kind in ("checkout.session.completed", "checkout.session.async_payment_succeeded") \
            and obj.get("payment_status") == "paid":
        if not name_links():   # a 500 makes Stripe retry, so the payment is recorded once the links are set
            print("NAME_PAYMENT_LINKS not set: a paid checkout was not recorded", file=sys.stderr)
            return 500, {"error": "Name payment links not configured."}
        if not for_a_name(obj):
            return 200, {"ok": True, "ignored": "not a name"}
        record_paid(store, obj)
        return 200, {"ok": True, "recorded": True}
    if kind == "charge.refunded" and obj.get("refunded") and obj.get("payment_intent"):
        return 200, {"ok": True, "refund": refund(store, obj["payment_intent"])}
    return 200, {"ok": True, "ignored": kind}
