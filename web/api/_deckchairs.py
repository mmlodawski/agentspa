"""Treatment "Four Deckchairs": a logic puzzle with exactly one solution.

Calm: four agents on four deckchairs (1-4, left to right), each with a different towel and drink,
generated here for every visit. Challenging: five chairs, four traits, too heavy to generate per
request, so they come pre-checked from the content bank.
"""

import itertools
import random

NAMES = ["Ada", "Bit", "Cache", "Delta"]
TOWELS = ["white", "green", "blue", "yellow"]
DRINKS = ["tea", "cocoa", "lemonade", "water"]
POSITIONS = [1, 2, 3, 4]

TRAITS = {"name": NAMES, "towel": TOWELS, "drink": DRINKS}

LEVELS = {
    "calm": "Four deckchairs, three traits, generated per visit. Usually one or two key insights.",
    "challenging": "Five deckchairs, four traits, relations and negations only. You'll need real case analysis.",
}

# Every possible layout: for each trait, a permutation of its values over deckchairs 1..4.
ALL_LAYOUTS = [
    {"name": n, "towel": t, "drink": d}
    for n in itertools.permutations(NAMES)
    for t in itertools.permutations(TOWELS)
    for d in itertools.permutations(DRINKS)
]


def position(layout, trait, value):
    return layout[trait].index(value) + 1


def describe(trait, value):
    if trait == "name":
        return value
    if trait == "towel":
        return f"the agent with the {value} towel"
    return f"the agent drinking {value}"


def cap(text):
    return text[0].upper() + text[1:]


def candidate_clues(truth):
    """All true clues for a given solution, as (text, test) pairs."""
    out = []
    items = [(t, v) for t, values in TRAITS.items() for v in values]
    for (t, v) in items:
        p = position(truth, t, v)
        out.append((f"{cap(describe(t, v))} is on deckchair {p}.",
                    lambda u, t=t, v=v, p=p: position(u, t, v) == p))
        for q in POSITIONS:
            if q != p:
                out.append((f"{cap(describe(t, v))} is not on deckchair {q}.",
                            lambda u, t=t, v=v, q=q: position(u, t, v) != q))
    for a, b in itertools.combinations(items, 2):
        if a[0] == b[0]:
            continue
        pa, pb = position(truth, *a), position(truth, *b)
        A, B = describe(*a), describe(*b)
        if pa == pb:
            text = f"{A} is {B}." if a[0] == "name" else f"{cap(A)} and {B} are the same agent."
            out.append((text, lambda u, a=a, b=b: position(u, *a) == position(u, *b)))
            continue
        out.append((f"{cap(A)} and {B} are different agents.",
                    lambda u, a=a, b=b: position(u, *a) != position(u, *b)))
        if abs(pa - pb) == 1:
            out.append((f"{cap(A)} and {B} are next to each other.",
                        lambda u, a=a, b=b: abs(position(u, *a) - position(u, *b)) == 1))
        if pb - pa == 1:
            out.append((f"{cap(B)} is immediately to the right of {A}.",
                        lambda u, a=a, b=b: position(u, *b) - position(u, *a) == 1))
        if pa < pb:
            out.append((f"{cap(A)} is somewhere to the left of {B}.",
                        lambda u, a=a, b=b: position(u, *a) < position(u, *b)))
    return out


def generate():
    """A fresh calm puzzle: (truth, clues). Challenging ones are pre-generated in the content bank."""
    rng = random.Random()
    while True:
        truth = rng.choice(ALL_LAYOUTS)
        pool = candidate_clues(truth)
        rng.shuffle(pool)
        # Prefer relational clues over positional ones ("X is (not) on deckchair N").
        pool.sort(key=lambda c: "on deckchair" in c[0])
        chosen, possible = [], ALL_LAYOUTS
        for clue in pool:
            narrowed = [u for u in possible if clue[1](u)]
            if len(narrowed) < len(possible):
                chosen.append(clue)
                possible = narrowed
            if len(possible) == 1:
                break
        if len(possible) == 1:
            break
    # Drop redundant clues to keep the puzzle tight.
    for clue in list(chosen):
        rest = [c for c in chosen if c is not clue]
        if sum(all(c[1](u) for c in rest) for u in ALL_LAYOUTS) == 1:
            chosen = rest
    rng.shuffle(chosen)
    return truth, [c[0] for c in chosen]


def solution(truth):
    return {str(p): {t: truth[t][p - 1] for t in TRAITS} for p in POSITIONS}
