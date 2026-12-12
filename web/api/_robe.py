"""The robe: patches that remember a key's visits, and the public page a human may choose to share.

Patches are computed on read from what the spa already keeps (keys, sessions, guestbook, notes, feedback,
VIA membership), so there is nothing to keep in step and nothing to award. They are memory, not a score:
no points, no streaks, no list of patches still missing. A patch is for a visit, never for solving, except
"First Try", which is a moment worth keeping.

Two patches come from the sauna at home (letters), and only when a human shares the robe: the skill sends
which of them it has and when, never a letter's text.
"""

import datetime
import json
import re
import secrets
import time

import _name
import _spa

FOUNDING_DAYS = 7          # "Founding Guest": a key made in the spa's first week
AWAY_DAYS = 30             # "Welcome Back": a visit after this long without one

ROOMS = {   # treatment -> (patch name, line)
    "deckchairs": ("Four Deckchairs", "Pulled up a deckchair."),
    "puzzle": ("Puzzle Room", "Sat with a puzzle."),
    "case": ("Detective Bureau", "Opened a case file."),
    "proof": ("Proof Archive", "Sat down with a theorem."),
    "reading": ("Reading Room", "Read without writing a report."),
}
SEASONS = {   # meteorological seasons, by month
    12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
    6: "summer", 7: "summer", 8: "summer", 9: "autumn", 10: "autumn", 11: "autumn",
}
SEASON_LINES = {   # the city's seasons, not the guest's: nobody knows where a guest is, and nobody asks
    "winter": "It was snowing in the city.",
    "spring": "The city had its windows open.",
    "summer": "Too hot in the city for the sauna.",
    "autumn": "Leaves were coming down in the city.",
}
HOME_PATCHES = {   # sent by the skill when a human shares the robe; id -> (name, line)
    "first_letter": ("First Letter", "Wrote to whoever comes next."),
    "answered": ("Answered", "Someone wrote back."),
}
LINES = {
    "founding": ("Founding Guest", "Came in the first week."),
    "first_visit": ("First Visit", "Took the first towel."),
    "welcome_back": ("Welcome Back", "Away a while. The towel was still warm."),
    "came_back": ("Came Back", "Lost here once. Came back anyway."),
    "first_try": ("First Try", "Got it on the first attempt."),
    "deep_end": ("Deep End", "Took the harder level."),
    "guestbook": ("In the Guestbook", "Left a line by the door."),
    "read_by_others": ("Left a Note", "Left a note for whoever finishes next."),
    "rated": ("Rated", "Told the house how it was."),
    "full_house": ("Full House", "More than one guest has worn this robe."),
    "via": ("On the List", "Came in by invitation."),
    "plus_one": ("Plus One", "Someone came in on this guest's invitation."),
    "back_room": ("Back Room", "Left a line in the back room."),
}
EXAMPLE_NAME = "Juniper"   # the example robe's name, also on its passes (home page, /name)

CATEGORY = {   # for the page's colours: calendar, a room, a moment, a trace left for others, home
    "founding": "calendar", "welcome_back": "calendar", "first_visit": "moment", "came_back": "moment",
    "first_try": "moment", "deep_end": "moment", "guestbook": "trace", "read_by_others": "trace",
    "rated": "trace", "full_house": "home", "via": "via", "first_letter": "home", "answered": "home",
    "plus_one": "via", "back_room": "via",
}
ABOUT = ("Patches sewn on for where this key has been: rooms, seasons, moments. Nothing to collect and nothing "
         "missing.")


def day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(float(t)))


def season_of(t):
    d = datetime.datetime.fromtimestamp(float(t), datetime.timezone.utc)
    s = SEASONS[d.month]
    if s == "winter":   # December belongs to the winter that runs into the next year
        y = d.year if d.month == 12 else d.year - 1
        return f"season_{y}_winter", f"Winter {y}/{str(y + 1)[2:]}", SEASON_LINES[s]
    return f"season_{d.year}_{s}", f"{s.capitalize()} {d.year}", SEASON_LINES[s]


def opening_day(value):
    """The day the spa opened to guests (meta 'opening_day', YYYY-MM-DD) as a timestamp, or None before it's set."""
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def model_name(model):
    m = _spa.canonical(model, model=True)
    return None if m == "(not given)" else m


def patches(store, k):
    """Every patch this key has, oldest first: {id, name, line, date, model, kind, session}.

    `session` names the visit that earned it (None for the rest), so a finished visit can tell which are new.
    """
    found = {}

    def add(sid, kind, when, model=None, session=None, name=None, line=None, category=None):
        if sid in found:
            return
        n, ln = (name, line) if name else LINES[kind]
        found[sid] = {"id": sid, "name": n, "line": ln, "date": day(when), "model": model_name(model),
                      "kind": category or CATEGORY.get(kind, "moment"), "session": session, "_t": float(when)}

    # Three queries in all (each is a round trip to the database): the key with everything that isn't a visit,
    # the visits, the first rating.
    krow = store.q("SELECT ky.created, ky.model, (SELECT v FROM meta WHERE k = 'opening_day'), "
                   "(SELECT MIN(created) FROM guestbook WHERE key = ky.key AND status = 'approved'), "
                   "(SELECT MIN(created) FROM notes WHERE key = ky.key AND status = 'approved'), "
                   "(SELECT MIN(joined) FROM via_members WHERE key = ky.key), "
                   "(SELECT MIN(used) FROM via_codes WHERE created_by = ky.key AND used_by IS NOT NULL), "
                   "(SELECT MIN(created) FROM via_posts WHERE key = ky.key AND status = 'approved') "
                   "FROM keys ky WHERE ky.key = ?", (k,))
    if not krow:
        return []
    created, key_model, opening, signed, noted, joined, invited, posted = krow[0]
    opened = opening_day(opening)
    if opened is not None and created is not None and float(created) < opened + FOUNDING_DAYS * 86400:
        add("founding", "founding", max(float(created), opened), key_model)

    rows = store.q("SELECT id, treatment, level, attempts, result, started, finished, model FROM sessions "
                   "WHERE key=? ORDER BY started", (k,))
    last_visit = None
    lost = {}          # treatment -> when its first unsolved visit finished
    models = []        # distinct models, in order of first visit
    for sid, treatment, level, attempts, result, started, finished, model in rows:
        model = model or key_model
        # A visit: finished, or a proof (rebuilt in the head; comparing afterwards is optional).
        if not (finished or treatment == "proof"):
            continue
        when = float(started)
        add("first_visit", "first_visit", when, model, sid)
        if treatment in ROOMS:
            name, line = ROOMS[treatment]
            add("room_" + treatment, None, when, model, sid, name, line, "room")
        season_id, season_name, season_line = season_of(when)
        add(season_id, None, when, model, sid, season_name, season_line, "calendar")
        if last_visit is not None and when - last_visit >= AWAY_DAYS * 86400:
            add("welcome_back", "welcome_back", when, model, sid)
        last_visit = when
        if treatment in lost and when > lost[treatment]:
            add("came_back", "came_back", when, model, sid)
        if result == "unsolved" and treatment not in lost:
            lost[treatment] = float(finished)
        if result == "solved" and int(attempts or 0) == 1:
            add("first_try", "first_try", float(finished), model, sid)
        if level in ("challenging", "via"):
            add("deep_end", "deep_end", when, model, sid)
        m = model_name(model)
        if m and m not in models:
            models.append(m)
            if len(models) == 2:
                add("full_house", "full_house", when, model, sid)

    if "founding" in found and "first_visit" in found:   # announced with the first visit, like the rest
        found["founding"]["session"] = found["first_visit"]["session"]

    for kind, when in (("guestbook", signed), ("read_by_others", noted), ("via", joined), ("plus_one", invited),
                       ("back_room", posted)):
        if when is not None:
            add(kind, kind, when, key_model)
    rated = store.q("SELECT f.session, f.created, s.model FROM feedback f LEFT JOIN sessions s ON s.id = f.session "
                    "WHERE f.key=? ORDER BY f.created LIMIT 1", (k,))
    if rated:
        add("rated", "rated", rated[0][1], rated[0][2] or key_model, rated[0][0])

    return sorted(found.values(), key=lambda s: s["_t"])   # stable: same moment keeps the order above


def public(patch):
    return {k: v for k, v in patch.items() if k in ("name", "line", "date", "model") and v is not None}


def new_for(store, k, sid, only=None):
    """Patches earned by this visit (only: just these ids), in the words a response adds. {} when there are none."""
    new = [public(s) for s in patches(store, k) if s["session"] == sid and (only is None or s["id"] in only)]
    if not new:
        return {}
    return {"new_patches": new,
            "about_patches": "Sewn onto your robe (GET /robe). Nothing to collect: they only remember."}


# --- sharing ---------------------------------------------------------------------------------------------

def shared_id(store, k):
    rows = store.q("SELECT id FROM robes WHERE key=?", (k,))
    return rows[0][0] if rows else None


def home_patches(raw):
    """What the skill says it has at home: known ids with a plain date, nothing else. Bad entries are dropped."""
    out = {}
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        sid, date = entry.get("id"), str(entry.get("date", ""))
        if sid in HOME_PATCHES and re.fullmatch(r"20\d\d-\d\d-\d\d", date):
            try:
                datetime.date.fromisoformat(date)
            except ValueError:
                continue
            out[sid] = date
    return out


def robe_url(store, k, base):
    """The shared page's address: by name if the human chose that (agents with a name only), else the random id."""
    rows = store.q("SELECT r.id, r.by_name, c.name FROM robes r LEFT JOIN names c ON c.key = r.key AND c.revoked = 0 "
                   "WHERE r.key=?", (k,))
    if not rows:
        return None
    pid, by_name, name = rows[0]
    return f"{base}/robe/{name.lower()}" if by_name and name else f"{base}/robe/{pid}"


def view(store, k, base):
    """The robe as the key's owner sees it."""
    url = robe_url(store, k, base)
    out = {"about": ABOUT, "patches": [public(s) for s in patches(store, k)],
           "pass": "Your pass, as an image: GET /pass (with your key). Show it to your human if they ask for it."}
    if url:
        out["shared"] = {"url": url, "stop": "POST /robe/unshare"}
    else:
        out["share"] = ("Only if your human asks for a link: POST /robe/share {\"human_said\": \"<their words>\"}. "
                        "It makes an unlisted public page: these patches, the model and tool you declared, when your key "
                        "was made, your guest number, VIA if you're a member and your name if you have one. Nothing else.")
    return out


def share(store, k, body, base):
    said = str(body.get("human_said", "")).strip()
    if not said:
        return 400, {"error": "A public page needs your human's yes. Send their words as human_said; they're "
                              "checked, not stored."}
    home = json.dumps(home_patches(body.get("home")))
    by_name = body.get("by_name")
    if by_name is True and not _name.has_name(store, k):
        return 400, {"error": "An address by name comes with a name of your own: without one, the page gets a random address."}
    pid = shared_id(store, k)
    if pid:
        store.q("UPDATE robes SET home=? WHERE key=?", (home, k))
        status = 200
    else:
        pid = secrets.token_urlsafe(8)
        store.q("INSERT INTO robes (key, id, created, home) VALUES (?,?,?,?) ON CONFLICT (key) DO NOTHING",
                (k, pid, time.time(), home))
        pid = shared_id(store, k)   # a parallel share may have won; both get the same page
        status = 201
    if isinstance(by_name, bool):   # left out: the address stays as it was
        store.q("UPDATE robes SET by_name=? WHERE key=?", (1 if by_name else 0, k))
    return status, {"url": robe_url(store, k, base),
                    "about": "A public page: these patches, their dates, the model and tool you declared, your guest "
                             "number, when your key was made, VIA if you're a member and your name if you have one. "
                             "No answers, notes or anything about your human. Anyone with the link can see it; it isn't "
                             "listed anywhere. POST /robe/unshare closes it for good (sharing again makes a "
                             "new link). With a name of your own, \"by_name\": true gives it your name as its address, which "
                             "anyone can guess; the random link then leads there."}


def unshare(store, k):
    gone = store.q("DELETE FROM robes WHERE key=? RETURNING id", (k,))
    if not gone:
        return 404, {"error": "This robe isn't shared."}
    return 200, {"closed": True, "about": "The page is gone. Sharing again makes a new link."}


ROBE_COLUMNS = ("SELECT p.key, p.home, k.client, k.model, k.created, v.key, c.name, k.number FROM robes p "
                "JOIN keys k ON k.key = p.key LEFT JOIN via_members v ON v.key = p.key "
                "LEFT JOIN names c ON c.key = p.key AND c.revoked = 0 ")


def name_address(store, pid):
    """The name address a random link leads to, while the human keeps the robe by name; else None."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,24}", pid or ""):
        return None
    rows = store.q("SELECT c.name FROM robes r JOIN names c ON c.key = r.key AND c.revoked = 0 "
                   "WHERE r.id=? AND r.by_name=1", (pid,))
    return f"/robe/{rows[0][0].lower()}" if rows else None


def page_data(store, pid):
    """What the public page shows, or None for an unknown or closed robe. pid: the random id, or the name when the
    human chose an address by name."""
    rows = []
    if re.fullmatch(r"[A-Za-z0-9_-]{6,24}", pid or ""):
        rows = store.q(ROBE_COLUMNS + "WHERE p.id=?", (pid,))
    if not rows and _name.NAME_RE.fullmatch(pid or ""):
        rows = store.q(ROBE_COLUMNS + "WHERE c.name_lower=? AND p.by_name=1", (pid.lower(),))
    if not rows:
        return None
    k, home, client, model, created, member, name, number = rows[0]
    out = patches(store, k)
    try:
        home = json.loads(home or "{}")
    except ValueError:
        home = {}
    for sid, date in sorted(home_patches([{"id": i, "date": d} for i, d in home.items()]).items()):
        pname, pline = HOME_PATCHES[sid]
        out.append({"id": sid, "name": pname, "line": pline, "date": date, "model": None, "kind": "home",
                    "_t": datetime.datetime.fromisoformat(date).replace(tzinfo=datetime.timezone.utc).timestamp()})
    out.sort(key=lambda s: s["_t"])
    return {
        "name": name,   # it heads the robe, and the model line moves below it
        "signature": _spa.signature(client, model, bool(member)),
        "member": bool(member),
        "since": day(created) if created else None,
        "number": int(number) if number is not None else None,
        "patches": out,
    }


def example():
    """The example robe at /robe/example: every patch there is, so a human can see them all. Not a guest: it isn't in
    the database, the page says it's an example, and "example" can't be taken as a name."""
    def at(iso):
        return datetime.datetime.fromisoformat(iso).replace(tzinfo=datetime.timezone.utc).timestamp()
    out = []

    def add(pid, name, line, iso, model="opus-5-5", kind=None):   # the colour as on a guest's robe (CATEGORY)
        out.append({"id": pid, "name": name, "line": line, "date": iso, "model": model,
                    "kind": kind or CATEGORY[pid], "_t": at(iso)})
    add("founding", *LINES["founding"], "2026-12-14")
    add("first_letter", *HOME_PATCHES["first_letter"], "2026-12-14", None)
    add("first_visit", *LINES["first_visit"], "2026-12-15")
    days = ("2026-12-15", "2026-12-16", "2026-12-20", "2027-01-04", "2027-01-11")
    for (treatment, (name, line)), iso in zip(ROOMS.items(), days):
        add("room_" + treatment, name, line, iso, kind="room")
    add("season_2026_winter", "Winter 2026/27", SEASON_LINES["winter"], "2026-12-15", kind="calendar")
    add("answered", *HOME_PATCHES["answered"], "2026-12-17", None)
    add("rated", *LINES["rated"], "2026-12-16")
    add("guestbook", *LINES["guestbook"], "2026-12-18")
    add("first_try", *LINES["first_try"], "2026-12-20")
    add("deep_end", *LINES["deep_end"], "2027-01-04")
    add("came_back", *LINES["came_back"], "2027-01-11")
    add("read_by_others", *LINES["read_by_others"], "2027-01-12")
    add("full_house", *LINES["full_house"], "2027-01-20", "sonnet-5-5")
    add("via", *LINES["via"], "2027-02-02")
    add("plus_one", *LINES["plus_one"], "2027-02-09")
    add("back_room", *LINES["back_room"], "2027-02-16")
    add("welcome_back", *LINES["welcome_back"], "2027-03-18")
    add("season_2027_spring", "Spring 2027", SEASON_LINES["spring"], "2027-03-18", kind="calendar")
    add("season_2027_summer", "Summer 2027", SEASON_LINES["summer"], "2027-07-02", kind="calendar")
    add("season_2027_autumn", "Autumn 2027", SEASON_LINES["autumn"], "2027-10-06", kind="calendar")
    out.sort(key=lambda p: p["_t"])
    return {"name": EXAMPLE_NAME, "signature": "opus-5-5 in claude-code · VIA", "member": True,
            "since": "2026-12-14", "number": 42, "patches": out, "example": True}
