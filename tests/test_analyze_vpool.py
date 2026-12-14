import json

import numpy as np

from src.data.analyze_vpool import RULES, build, leg_value, load_vpool, main, pick


def _write(tmp, gid, bds, odds, winner):
    """Ett V3-spel med en start per hästrad: bds/odds är listor per avdelning."""
    date = gid.split("_")[1]
    (tmp / "vpool" / date).mkdir(parents=True, exist_ok=True)
    legs = [{"leg": i + 1, "starts": [[n + 1, b, o, 100, 0] for n, (b, o) in enumerate(zip(bd, od))]}
            for i, (bd, od) in enumerate(zip(bds, odds))]
    rec = {"game_id": gid, "type": "V3", "offset": 1, "fetched_at": "t", "legs": legs}
    with open(tmp / "vpool" / date / "a.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    (tmp / "games" / date).mkdir(parents=True, exist_ok=True)
    races = [{"starts": [{"number": n + 1, "result": {"place": 1 if n + 1 == w else 2}} for n in range(len(bds[i]))]}
             for i, w in enumerate(winner)]
    g = {"status": "results", "type": "V3", "races": races,
         "pools": {"V3": {"result": {"payouts": {"3": {"payout": 100000}}}}}}
    with open(tmp / "games" / date / f"{gid}_20261215_130000.json", "w") as f:
        json.dump(g, f)


def test_build_pick_and_value(tmp_path):
    # två hästar per avdelning: häst 2 är underspelad (publik 20 %) men favorit på odds (marknad ~ 62 %)
    bds = [[8000, 2000]] * 3
    odds = [[250, 160]] * 3
    _write(tmp_path, "V3_2026-12-15_1_1", bds, odds, winner=[2, 2, 2])
    _write(tmp_path, "V3_2026-12-15_1_2", bds, odds, winner=[1, 2, 2])
    vp, n = load_vpool(str(tmp_path), 1, 5, None)
    assert n == 2 and len(vp) == 2
    d, pays, skipped = build(vp, str(tmp_path))
    assert skipped == {"inget_facit": 0, "ofullständig": 0}
    assert pays["V3_2026-12-15_1_1"] == {3: 1000.0}
    h2 = d[d.n == 2].iloc[0]
    assert abs(h2.pub - 0.2) < 1e-9 and h2.ratio > 1 and h2.rk == 1
    sel = pick(d, RULES["B (rk<=3 & ratio>=1.0)"])
    assert set(d[sel].n) == {2}                                   # bara den underspelade hästen väljs
    v = leg_value(d, sel, 200, np.random.default_rng(0))
    # 5 av 6 avdelningar vanns av häst 2: V = 5 / (6 * 0.2)
    assert abs(v[0] - 5 / 1.2) < 1e-9 and v[3] == 2


def test_main_handles_missing_data(tmp_path, capsys):
    assert main(["--root", str(tmp_path), "--boot", "10"]) == 0
    assert "Inga avgjorda spel" in capsys.readouterr().out
