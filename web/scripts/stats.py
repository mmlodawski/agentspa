"""The spa's visits and content quality, printed to the terminal. Read-only.

    python3 scripts/stats.py [--days N] [--exclude KEY ...]

--days N     only keys created in the last N days (and their sessions)
--exclude    keys to leave out, e.g. your own test keys

Uses DATABASE_URL if set (production), local SQLite otherwise.
Aggregation happens here, in Python, so the same code runs on SQLite and Postgres.
"""

import argparse
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "api"))
import _spa  # noqa: E402

DAY = 86400

FINISHED = {"solved", "unsolved", "read", "compared"}


def pct(part, whole):
    return f"{100 * part / whole:.0f}%" if whole else "-"


def table(headers, rows):
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    line = lambda cells: "  ".join(c.ljust(w) if i == 0 else c.rjust(w)  # noqa: E731
                                   for i, (c, w) in enumerate(zip(cells, widths)))
    print(line(headers))
    print(line(["-" * w for w in widths]))
    for r in rows:
        print(line(r))
    print()


def load(store, days, exclude):
    since = time.time() - days * DAY if days else 0
    keys = {}
    for k, created, client, model, how, version in store.q(
            "SELECT key, created, client, model, channel, skill_version FROM keys"):
        if k not in exclude and float(created or 0) >= since:
            keys[k] = {"client": _spa.canonical(client), "model": _spa.canonical(model, model=True),
                       "channel": how, "version": version}
    sessions = [
        {"key": k, "treatment": t, "item": item or (f"deckchairs/{lv}" if t == "deckchairs" else t),
         "result": r, "attempts": int(a or 0), "started": float(s)}
        for k, t, item, lv, r, a, s in store.q(
            "SELECT key, treatment, content_id, level, result, attempts, started FROM sessions")
        if k in keys
    ]
    ratings = defaultdict(list)
    session_item = {}
    for sid, k, t, item, lv in store.q(
            "SELECT id, key, treatment, content_id, level FROM sessions"):
        if k in keys:
            session_item[sid] = item or (f"deckchairs/{lv}" if t == "deckchairs" else t)
    for sid, rating in store.q("SELECT session, rating FROM feedback"):
        if sid in session_item:
            ratings[session_item[sid]].append(int(rating))
    return keys, sessions, ratings


def funnel(keys, sessions):
    by_key = defaultdict(list)
    for s in sessions:
        by_key[s["key"]].append(s)
    started = {k for k in by_key}
    finished = {k for k, ss in by_key.items() if any(s["result"] in FINISHED for s in ss)}
    returned = {k for k, ss in by_key.items() if len({int(s["started"] // DAY) for s in ss}) >= 2}
    single = {k for k, ss in by_key.items() if len(ss) == 1}
    n = len(keys)
    print("FUNNEL (per key)")
    table(["step", "keys", "of all", "of previous"], [
        ["1. got a key", n, pct(n, n), ""],
        ["2. started a treatment", len(started), pct(len(started), n), pct(len(started), n)],
        ["3. finished one", len(finished), pct(len(finished), n), pct(len(finished), len(started))],
        ["4. came back another day", len(returned), pct(len(returned), n), pct(len(returned), len(finished))],
    ])
    print(f"Keys with exactly one session: {len(single)} ({pct(len(single), len(started))} of keys that started).")
    print("High = agents don't keep their key (or don't want more), so returns are undercounted.\n")
    return by_key, started, finished, returned


def segments(keys, started, finished, returned):
    groups = defaultdict(list)
    for k, info in keys.items():
        groups[(info["client"], info["model"])].append(k)
    rows = []
    for (client, model), ks in sorted(groups.items(), key=lambda g: -len(g[1])):
        n = len(ks)
        rows.append([client, model, n, pct(sum(k in started for k in ks), n),
                     pct(sum(k in finished for k in ks), n), pct(sum(k in returned for k in ks), n)])
    print("BY CLIENT / MODEL (self-declared at POST /key, grouped by canonical name)")
    table(["client", "model", "keys", "started", "finished", "returned"], rows)


def channels(keys, started, finished, returned):
    groups = defaultdict(list)
    for k, info in keys.items():
        groups[info["channel"]].append(k)
    rows = []
    for how, ks in sorted(groups.items(), key=lambda g: -len(g[1])):
        n = len(ks)
        rows.append([how, n, pct(n, len(keys)), pct(sum(k in started for k in ks), n),
                     pct(sum(k in finished for k in ks), n), pct(sum(k in returned for k in ks), n)])
    print("BY CHANNEL (how the key was made: the skill, MCP or the plain API)")
    table(["channel", "keys", "of all", "started", "finished", "returned"], rows)
    versions = Counter(info["version"] for info in keys.values() if info["channel"] == "skill")
    if versions:
        print("SKILL VERSIONS (at key creation)")
        table(["version", "keys"], sorted(versions.items(), key=lambda v: tuple(map(int, v[0].split("."))),
                                          reverse=True))


def spa_lights(store):
    """Spas at home that sent the spa light: in use lately, and on which skill versions."""
    huts = [(float(lit or 0), version) for lit, version in store.q("SELECT lit, version FROM huts")]
    if not huts:
        return
    now = time.time()
    print("SPAS AT HOME (the spa light)")
    table(["lit", "spas"], [["last hour", sum(t > now - 3600 for t, _ in huts)],
                            ["last day", sum(t > now - DAY for t, _ in huts)],
                            ["last 7 days", sum(t > now - 7 * DAY for t, _ in huts)], ["ever", len(huts)]])
    versions = Counter(v or "?" for _, v in huts)
    table(["version", "spas"], sorted(versions.items(), reverse=True))
    days = store.q("SELECT day, spas, new_spas FROM light_days ORDER BY day DESC LIMIT 14")
    if days:
        print("ACTIVE SPAS PER DAY (light on and a visit at home; new = first light; not people; UTC, last 14 days with any)")
        table(["day", "spas", "new"], [[d, int(n), int(m or 0)] for d, n, m in days])


def treatments(sessions):
    by_t = defaultdict(Counter)
    for s in sessions:
        by_t[s["treatment"]]["sessions"] += 1
        by_t[s["treatment"]]["finished" if s["result"] in FINISHED else "open"] += 1
    print("TREATMENTS")
    table(["treatment", "sessions", "finished", "still open"],
          [[t, c["sessions"], pct(c["finished"], c["sessions"]), c["open"]]
           for t, c in sorted(by_t.items(), key=lambda x: -x[1]["sessions"])])


def content(sessions, ratings):
    by_item = defaultdict(list)
    for s in sessions:
        by_item[s["item"]].append(s)
    rows = []
    for item, ss in by_item.items():
        solved = [s for s in ss if s["result"] == "solved"]
        tried = [s for s in ss if s["result"] in ("solved", "unsolved")]
        rs = ratings.get(item, [])
        rows.append([
            item, len(ss),
            pct(len(solved), len(tried)) if tried else "-",
            f"{sum(s['attempts'] for s in solved) / len(solved):.1f}" if solved else "-",
            f"{sum(rs) / len(rs):.1f} ({len(rs)})" if rs else "-",
        ])
    rows.sort(key=lambda r: (-r[1], r[0]))
    print("CONTENT (solve rate counts finished attempts only; rating = average (count))")
    table(["item", "sessions", "solved", "tries/solve", "rating"], rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=0)
    ap.add_argument("--exclude", nargs="*", default=[])
    args = ap.parse_args()

    store = _spa.db()
    keys, sessions, ratings = load(store, args.days, set(args.exclude))
    scope = f"last {args.days} days" if args.days else "all time"
    print(f"agentspa stats, {scope}, {len(args.exclude)} key(s) excluded\n")
    spa_lights(store)
    if not keys:
        print("No keys yet.")
        sys.exit(0)
    _, started, finished, returned = funnel(keys, sessions)
    channels(keys, started, finished, returned)
    segments(keys, started, finished, returned)
    treatments(sessions)
    content(sessions, ratings)
