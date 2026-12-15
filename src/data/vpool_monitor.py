"""
V-pool-monitor
==============

Sparar V-spelens publikandelar (betDistribution) och odds i fasta tidpunkter före första
avdelningens start (standard: 30, 15, 5 och 1 minut). Syftet är att kunna testa
strategier som bygger på fördelningen *före* stängning, vilket inte går att hämta i efterhand.

Utdata: en JSON-rad per spel och tidpunkt i
    data/warehouse/bronze/vpool/{datum}/{run-id}.jsonl
Varje körning skriver sin egen fil (inga merge-konflikter när flera pass överlappar).
Dubbletter (samma spel och tidpunkt från två pass) tas bort vid analys: behåll första.

Kolumnordning för starterna står i fältet "cols" i varje rad:
    n = startnummer, bd = betDistribution (andel x 10 000), win_odds = vinnarodds x 100,
    place_min = lägsta platsodds x 100, scr = 1 om struken.

Körning lokalt:
    python src/data/vpool_monitor.py --dry-run          # visa dagens V-spel och planerade tider
    python src/data/vpool_monitor.py --hours 6          # kör som i GitHub
"""
import argparse
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

OLD_BASE = "https://www.atg.se/services/racinginfo/v1/api"
NEW_BASE = "https://horse-betting-info.prod.c1.atg.cloud/api-public/v1"
NEW_HEADERS = {"accept": "application/json", "x-brand": "ATG", "x-license": "SE", "x-requested-by": "ATG"}
USER_AGENT = "atg2-vpool-monitor/1.0 (personligt analysprojekt)"

V_TYPE_RE = re.compile(r"^(V\d{1,2}|GS75)$")
DEFAULT_OFFSETS = (30, 15, 5, 1)
COLS = ["n", "bd", "win_odds", "place_min", "scr"]
SKIP_STATUS = {"results", "cancelled"}

log = logging.getLogger("vpool")


# --------------------------------------------------------------------------- #
# Hjälpfunktioner (utan nätverk, enkla att testa)
# --------------------------------------------------------------------------- #
def num(v):
    """Tal ur ett fält som ibland är tal och ibland {"amount": ...}."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, dict):
        for k in ("amount", "value", "total", "count"):
            x = v.get(k)
            if isinstance(x, (int, float)) and not isinstance(x, bool):
                return x
    return None


def parse_dt(s):
    """ISO-sträng från ATG (svensk lokal tid) -> naiv datetime."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", ""))
    except ValueError:
        return None


def window_low(offset, tol=2.5):
    """Nedre gräns (minuter kvar) för att en tidpunkt fortfarande ska tas."""
    return max(offset - tol, -0.5)


def due_offset(diff_min, offsets, done):
    """Vilken tidpunkt (om någon) ska tas nu? Fönstren är disjunkta, så högst en."""
    for off in sorted(offsets, reverse=True):
        if off in done:
            continue
        if window_low(off) < diff_min <= off:
            return off
    return None


def still_pending(diff_min, offsets, done):
    """Finns det tidpunkter kvar att ta för detta spel (fönstret har inte passerat)?"""
    return any(off not in done and diff_min > window_low(off) for off in offsets)


def v_games_from_calendar(calendar):
    """[{'id', 'type', 'start'}] för kommande V-spel i en kalender."""
    out = []
    for typ, games in (calendar.get("games") or {}).items():
        if not V_TYPE_RE.match(typ):
            continue
        for g in games or []:
            if g.get("status") in SKIP_STATUS:
                continue
            start = parse_dt(g.get("startTime")) or parse_dt(g.get("scheduledStartTime"))
            if g.get("id") and start:
                out.append({"id": g["id"], "type": typ, "start": start})
    return sorted(out, key=lambda x: x["start"])


def compact(game, typ, offset, diff_min, fetched_at):
    """Plockar ut det som behövs ur ett V-spels JSON."""
    pool = (game.get("pools") or {}).get(typ) or {}
    legs = []
    for i, race in enumerate(game.get("races") or [], 1):
        starts = []
        for s in race.get("starts") or []:
            sp = s.get("pools") or {}
            starts.append([
                s.get("number"),
                num((sp.get(typ) or {}).get("betDistribution")),
                num((sp.get("vinnare") or {}).get("odds")),
                num((sp.get("plats") or {}).get("minOdds")),
                1 if s.get("scratched") else 0,
            ])
        legs.append({
            "leg": i,
            "race_id": race.get("id"),
            "start": race.get("startTime"),
            "status": race.get("status"),
            "track": (race.get("track") or {}).get("name"),
            "starts": starts,
        })
    return {
        "game_id": game.get("id"),
        "type": typ,
        "offset": offset,
        "minutes_to_start": round(diff_min, 2),
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "pool_ts": pool.get("timestamp"),
        "status": game.get("status"),
        "turnover": num(pool.get("turnover")),
        "systems": num(pool.get("systemCount")),
        "jackpot": num(pool.get("jackpotAmount")),
        "cols": COLS,
        "legs": legs,
    }


# --------------------------------------------------------------------------- #
# Klient: gamla basen först, den nya (med headers) som reserv
# --------------------------------------------------------------------------- #
class Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT})
        self.bases = [(OLD_BASE, {}), (NEW_BASE, NEW_HEADERS)]

    def _get(self, path):
        last = None
        for i, (base, hdr) in enumerate(self.bases):
            try:
                r = self.s.get(f"{base}/{path}", headers=hdr, timeout=15)
            except requests.RequestException as e:
                last = str(e)
                continue
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError:
                    last = "ogiltig JSON"
                    continue
                if i:  # reservbasen fungerade: prova den först nästa gång
                    self.bases.insert(0, self.bases.pop(i))
                return data
            last = f"http {r.status_code}"
        log.warning("Kunde inte hämta %s (%s)", path, last)
        return None

    def get_calendar(self, date_str):
        return self._get(f"calendar/day/{date_str}")

    def get_game(self, game_id):
        return self._get(f"games/{game_id}")


# --------------------------------------------------------------------------- #
class VPoolMonitor:
    def __init__(self, client, out_dir="data/warehouse/bronze/vpool", offsets=DEFAULT_OFFSETS,
                 now_fn=None, sleep_fn=time.sleep, run_id=None, poll_sec=15):
        self.client = client
        self.out_dir = Path(out_dir)
        self.offsets = tuple(sorted(offsets, reverse=True))
        self.tz = ZoneInfo("Europe/Stockholm")
        self.now = now_fn or (lambda: datetime.now(self.tz).replace(tzinfo=None))
        self.sleep = sleep_fn
        self.run_id = run_id or os.getenv("GITHUB_RUN_ID") or "local"
        self.poll = poll_sec
        self.done = set()          # (game_id, offset)
        self.games = []
        self.cal_date = None
        self.cal_at = None
        self.saved = 0

    # -- kalender ------------------------------------------------------------
    def refresh_calendar(self, force=False):
        now = self.now()
        date_str = now.strftime("%Y-%m-%d")
        if not force and self.cal_at and self.cal_date == date_str and (now - self.cal_at).total_seconds() < 600:
            return
        cal = self.client.get_calendar(date_str)
        self.cal_at, self.cal_date = now, date_str
        if cal:
            self.games = v_games_from_calendar(cal)
            log.info("Kalender %s: %d V-spel", date_str, len(self.games))

    def load_existing(self):
        """Hoppa över tidpunkter som tidigare pass redan sparat idag."""
        d = self.out_dir / self.now().strftime("%Y-%m-%d")
        if not d.is_dir():
            return
        for f in d.glob("*.jsonl"):
            for line in f.read_text().splitlines():
                try:
                    r = json.loads(line)
                    self.done.add((r["game_id"], r["offset"]))
                except (ValueError, KeyError):
                    continue
        if self.done:
            log.info("%d tidpunkter fanns redan sparade idag", len(self.done))

    # -- spara -------------------------------------------------------------------
    def save(self, record):
        d = self.out_dir / self.now().strftime("%Y-%m-%d")
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{self.run_id}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    # -- huvudloop -----------------------------------------------------------------
    def step(self):
        """Ett varv. Returnerar True om något fortfarande återstår för dagen."""
        self.refresh_calendar()
        now = self.now()
        pending = False
        for g in self.games:
            diff = (g["start"] - now).total_seconds() / 60
            done_for_game = {o for (gid, o) in self.done if gid == g["id"]}
            off = due_offset(diff, self.offsets, done_for_game)
            if off is not None:
                data = self.client.get_game(g["id"])
                if data:
                    rec = compact(data, g["type"], off, diff, now)
                    self.save(rec)
                    self.done.add((g["id"], off))
                    self.saved += 1
                    log.info("Sparade %s t-%d (%.1f min kvar, omsättning %s)", g["id"], off, diff, rec["turnover"])
            if still_pending(diff, self.offsets, {o for (gid, o) in self.done if gid == g["id"]}):
                pending = True
        return pending

    def run(self, max_hours=5.5, keep_alive=False):
        """keep_alive=True: avsluta inte när dagens spel är klara, vänta på nästa dags (för körning i kedja)."""
        start = self.now()
        log.info("Startar V-pool-monitor, max %.1f h, tidpunkter %s", max_hours, list(self.offsets))
        self.load_existing()
        empty_rounds = 0
        while True:
            if (self.now() - start).total_seconds() / 3600 > max_hours:
                log.info("Tidsgräns nådd.")
                break
            try:
                pending = self.step()
            except Exception as e:  # noqa: BLE001  (ett fel får inte stoppa bevakningen)
                log.error("Fel i loopen: %s", e)
                self.sleep(60)
                continue
            if keep_alive:
                self.sleep(self.poll if pending else 60)
                continue
            if not self.games:
                empty_rounds += 1
                if empty_rounds >= 20:
                    log.info("Inga V-spel idag. Avslutar.")
                    break
            if not pending and self.games:
                log.info("Alla tidpunkter för dagens V-spel är klara eller passerade. Avslutar.")
                break
            self.sleep(self.poll)
        log.info("KLAR. Sparade %d snapshots.", self.saved)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=float(os.getenv("VPOOL_DURATION_HOURS", "5.5")))
    ap.add_argument("--offsets", default=os.getenv("VPOOL_OFFSETS", ",".join(map(str, DEFAULT_OFFSETS))))
    ap.add_argument("--out", default="data/warehouse/bronze/vpool")
    ap.add_argument("--dry-run", action="store_true", help="visa dagens V-spel och tider, spara inget")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    offsets = tuple(int(x) for x in args.offsets.split(",") if x.strip())
    mon = VPoolMonitor(Client(), out_dir=args.out, offsets=offsets,
                       poll_sec=int(os.getenv("VPOOL_POLL_SEC", "15")))
    if args.dry_run:
        mon.refresh_calendar(force=True)
        now = mon.now()
        for g in mon.games:
            print(f"{g['id']:28s} första start {g['start']:%H:%M}  (om {(g['start'] - now).total_seconds() / 60:6.0f} min)  tidpunkter: "
                  + ", ".join(f"{(g['start'] - timedelta(minutes=o)):%H:%M}" for o in sorted(offsets, reverse=True)))
        return
    mon.run(max_hours=args.hours, keep_alive=os.getenv("VPOOL_KEEP_ALIVE", "0") == "1")


if __name__ == "__main__":
    main()
