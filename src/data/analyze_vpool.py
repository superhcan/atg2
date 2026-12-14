"""Kör det förhandsregistrerade testet (docs/vpool_forhandsregistrering.md) på vpool-data.

Läser andelar och odds som sparats av vpool_monitor.py (bronze/vpool) och facit från
bronze/games (spel med status "results"). Reglerna B och C och beslutsreglerna är låsta
i dokumentet och ska inte ändras här.

Användning:
    python3 src/data/analyze_vpool.py                     # standard: offset 1, bootstrap 5000
    python3 src/data/analyze_vpool.py --offset 5          # annan mätpunkt
    python3 src/data/analyze_vpool.py --since 2026-12-15  # bara spel från ett datum
"""
import argparse
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

PRICE = {"V3": 10, "V4": 2, "V5": 1, "V64": 1, "V65": 1, "GS75": 1, "V75": 0.6, "V85": 0.5, "V86": 0.25}
PRIMARY = ("V3", "V4", "V5")
RULES = {
    "B (rk<=3 & ratio>=1.0)": lambda d: (d.rk <= 3) & (d.ratio >= 1.0),
    "C (rk<=4 & ratio>=1.0)": lambda d: (d.rk <= 4) & (d.ratio >= 1.0),
}
MIN_GAMES = 300          # per V3 och V4, enligt dokumentet
CONFIRM_LOWER = 1.10     # nedre KI-gräns för "bekräftad"
REFUTE_UPPER = 1.05      # övre KI-gräns för "förkastad"
CONTROL_MAX = 0.8        # H2: hästar med ratio < 0.8 ska ge V under detta


def num(v):
    if isinstance(v, dict):
        v = v.get("amount")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ---------------------------------------------------------------- inläsning
def load_vpool(root, offset, fallback, since):
    rows = []
    for f in sorted(glob.glob(os.path.join(root, "vpool", "*", "*.jsonl"))):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                rows.append(r)
    best = {}
    for r in sorted(rows, key=lambda r: r.get("fetched_at", "")):  # första raden per (spel, offset)
        best.setdefault((r["game_id"], r["offset"]), r)
    chosen = {}
    for gid in {g for g, _ in best}:
        r = best.get((gid, offset)) or best.get((gid, fallback))
        if r:
            chosen[gid] = r
    out = {g: r for g, r in chosen.items() if not since or g.split("_")[1] >= since}
    return out, len(rows)


def load_result(root, game_id):
    """Facit: {leg: vinnande startnummer} och utbetalningar {rätt: kr per rad}, eller None."""
    date = game_id.split("_")[1]
    files = sorted(glob.glob(os.path.join(root, "games", date, f"{game_id}_*.json")))
    for f in reversed(files):
        try:
            with open(f, encoding="utf-8") as fh:
                g = json.load(fh)
        except ValueError:
            continue
        if g.get("status") != "results":
            continue
        winners = {}
        for i, race in enumerate(g.get("races", []), start=1):
            for s in race.get("starts", []):
                if (s.get("result") or {}).get("place") == 1:
                    winners[i] = s.get("number")
        pool = (g.get("pools") or {}).get(g.get("type") or game_id.split("_")[0]) or {}
        pay = {}
        for c, v in (((pool.get("result") or {}).get("payouts")) or {}).items():
            p = num(v.get("payout")) if isinstance(v, dict) else None
            if p is not None:
                pay[int(c)] = p / 100
        return winners, pay
    return None


def build(vpool, root):
    legs, pays, skipped = [], {}, {"inget_facit": 0, "ofullständig": 0}
    for gid, r in vpool.items():
        res = load_result(root, gid)
        if res is None:
            skipped["inget_facit"] += 1
            continue
        winners, pay = res
        if len(winners) != len(r["legs"]):
            skipped["ofullständig"] += 1
            continue
        pays[gid] = pay
        for leg in r["legs"]:
            for n, bd, odds, _pm, scr in leg["starts"]:
                if scr or not bd or bd <= 0 or not odds or odds <= 0 or odds >= 9999:
                    continue
                legs.append((gid, r["type"], leg["leg"], n, bd, odds / 100, winners.get(leg["leg"]) == n))
    d = pd.DataFrame(legs, columns=["game_id", "type", "leg", "n", "bd", "odds", "win"])
    if d.empty:
        return d, pays, skipped
    key = ["game_id", "leg"]
    d["pub"] = d.bd / d.groupby(key).bd.transform("sum")
    imp = 1 / d.odds
    d["mkt"] = imp / imp.groupby([d.game_id, d.leg]).transform("sum")
    d["ratio"] = d.mkt / d.pub
    d["rk"] = d.groupby(key).mkt.rank(ascending=False, method="first")
    # spel där någon avdelning saknar vinnare bland oss (t.ex. vinnaren struken) räknas bort
    ok = d.groupby(key).win.sum().groupby("game_id").apply(lambda s: bool((s == 1).all()))
    d = d[d.game_id.isin(ok[ok].index)]
    return d, pays, skipped


# ---------------------------------------------------------------- mått
def leg_value(d, mask, boot, rng):
    """V = summa(win)/summa(pub) över valda starter, bootstrap över spel."""
    s = d[mask]
    a = s.groupby("game_id").agg(w=("win", "sum"), p=("pub", "sum"))
    if len(a) == 0 or a.p.sum() == 0:
        return None
    w, p = a.w.values, a.p.values
    idx = rng.integers(0, len(a), (boot, len(a)))
    bs = w[idx].sum(1) / p[idx].sum(1)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return w.sum() / p.sum(), lo, hi, len(a), len(s)


def pick(d, rule):
    m = rule(d)
    none = ~m.groupby([d.game_id, d.leg]).transform("any")   # ingen vald i avdelningen -> favoriten
    return m | (none & (d.rk == 1))


def roi_table(d, pays, mask):
    out = []
    for gid, g in d.assign(sel=mask).groupby("game_id"):
        poly, rows, typ = np.array([1.0]), 1, g.type.iloc[0]
        for _, e in g.groupby("leg"):
            n = int(e.sel.sum())
            hit = bool((e.sel & e.win).any())
            poly = np.convolve(poly, [n - 1 if hit else n, 1 if hit else 0])
            rows *= n
        ret = sum(poly[c] * pays[gid].get(c, 0) for c in range(1, len(poly)) if poly[c] > 0)
        out.append((gid, typ, rows * PRICE.get(typ, 1), ret))
    return pd.DataFrame(out, columns=["game_id", "type", "cost", "ret"])


def fmt(v):
    return "  –  " if v is None else f"{v[0]:.2f} [{v[1]:.2f}; {v[2]:.2f}]  (spel {v[3]}, starter {v[4]})"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="data/warehouse/bronze")
    ap.add_argument("--offset", type=int, default=1)
    ap.add_argument("--fallback", type=int, default=5)
    ap.add_argument("--since", default=None)
    ap.add_argument("--boot", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    rng = np.random.default_rng(a.seed)

    vpool, nrows = load_vpool(a.root, a.offset, a.fallback, a.since)
    d, pays, skipped = build(vpool, a.root)
    print(f"vpool-rader: {nrows}  | spel vid offset {a.offset} (reserv {a.fallback}): {len(vpool)}  | "
          f"utan facit: {skipped['inget_facit']}, ofullständiga: {skipped['ofullständig']}")
    if d.empty:
        print("Inga avgjorda spel med vpool-data ännu.")
        return 0
    counts = d.groupby("type").game_id.nunique()
    print("Avgjorda spel per typ:", {k: int(v) for k, v in counts.items()})

    prim = d[d.type.isin(PRIMARY)]
    print("\n=== Avdelningsvärde V = summa(vinst)/summa(publik andel) (1,0 = ingen kant) ===")
    verdict = {}
    for name, rule in RULES.items():
        m = pick(d, rule)
        print(f"\n{name}")
        tot = leg_value(prim, m[prim.index], a.boot, rng)
        print(f"  V3+V4+V5 poolat : {fmt(tot)}")
        for t in PRIMARY + ("V64", "V65", "V85", "V75"):
            s = d[d.type == t]
            if len(s):
                print(f"  {t:15s} : {fmt(leg_value(s, m[s.index], a.boot, rng))}")
        verdict[name] = tot
    ctl = leg_value(prim, prim.ratio < 0.8, a.boot, rng)
    print(f"\nNegativ kontroll (ratio < 0.8), V3+V4+V5: {fmt(ctl)}")

    print("\n=== Simulerad ROI (sekundär; verkliga utbetalningar, nominella radpriser) ===")
    for name, rule in RULES.items():
        r = roi_table(d, pays, pick(d, rule))
        for t in PRIMARY:
            x = r[r.type == t]
            if len(x) and x.cost.sum() > 0:
                print(f"  {name[:1]} {t:3s}: spel {len(x):4d}  insats {x.cost.sum():8.0f} kr  ROI {(x.ret.sum() / x.cost.sum() - 1) * 100:7.1f} %")

    print("\n=== Beslut enligt förhandsregistreringen ===")
    need = {t: int(counts.get(t, 0)) for t in ("V3", "V4")}
    if any(n < MIN_GAMES for n in need.values()):
        print(f"Obeslutad: för få spel ännu (krav {MIN_GAMES} av V3 och V4; har {need}). Ingen slutsats.")
        return 0
    ctl_ok = ctl is not None and ctl[0] < CONTROL_MAX
    best = [(n, v) for n, v in verdict.items() if v]
    if any(v[1] > CONFIRM_LOWER for _, v in best) and ctl_ok:
        print("BEKRÄFTAD: nedre KI-gräns över", CONFIRM_LOWER, "och negativ kontroll håller.")
    elif all(v[2] < REFUTE_UPPER or v[0] < 1 for _, v in best):
        print("FÖRKASTAD: övre KI-gräns under", REFUTE_UPPER, "eller V under 1.")
    else:
        print("Obeslutad: samla mer data, ändra inga regler.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
