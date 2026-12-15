from datetime import datetime, timedelta

from src.data.vpool_monitor import (
    DEFAULT_OFFSETS,
    VPoolMonitor,
    compact,
    due_offset,
    num,
    still_pending,
    v_games_from_calendar,
)


def test_num_handles_plain_and_amount_dict():
    assert num(5) == 5
    assert num({"amount": 123, "currency": "SEK"}) == 123
    assert num(None) is None
    assert num(True) is None
    assert num("x") is None


def test_due_offset_windows():
    done = set()
    assert due_offset(40, DEFAULT_OFFSETS, done) is None
    assert due_offset(29.9, DEFAULT_OFFSETS, done) == 30
    assert due_offset(14.0, DEFAULT_OFFSETS, done) == 15
    assert due_offset(4.5, DEFAULT_OFFSETS, done) == 5
    assert due_offset(0.5, DEFAULT_OFFSETS, done) == 1
    assert due_offset(20, DEFAULT_OFFSETS, done) is None   # mellan två fönster
    assert due_offset(29.9, DEFAULT_OFFSETS, {30}) is None
    assert due_offset(-1.0, DEFAULT_OFFSETS, done) is None  # loppet har startat


def test_still_pending():
    assert still_pending(60, DEFAULT_OFFSETS, set())
    assert still_pending(2, DEFAULT_OFFSETS, {30, 15, 5})        # 1-minuten återstår
    assert not still_pending(-1, DEFAULT_OFFSETS, set())
    assert not still_pending(2, DEFAULT_OFFSETS, {30, 15, 5, 1})


def test_v_games_from_calendar_filters_types_and_status():
    cal = {"games": {
        "V75": [{"id": "V75_2026-12-05_6_5", "status": "bettable", "startTime": "2026-12-05T15:00:52"}],
        "V4": [{"id": "V4_x", "status": "results", "startTime": "2026-12-05T12:00:00"}],
        "vinnare": [{"id": "vinnare_x", "status": "bettable", "startTime": "2026-12-05T12:00:00"}],
        "GS75": [{"id": "GS75_y", "status": "upcoming", "scheduledStartTime": "2026-12-06T13:00:00"}],
    }}
    got = v_games_from_calendar(cal)
    assert [g["id"] for g in got] == ["V75_2026-12-05_6_5", "GS75_y"]
    assert got[0]["start"] == datetime.fromisoformat("2026-12-05T15:00:52")


def test_compact_extracts_distribution_and_scratches():
    game = {"id": "V4_a", "status": "bettable",
            "pools": {"V4": {"timestamp": "2026-12-05 12:00:00", "turnover": {"amount": 1000}, "systemCount": 5, "jackpotAmount": 7}},
            "races": [{"id": "r1", "startTime": "2026-12-05T13:00:00", "status": "upcoming", "track": {"name": "Åby"},
                       "starts": [
                           {"number": 1, "pools": {"V4": {"betDistribution": 349}, "vinnare": {"odds": 250}, "plats": {"minOdds": 130}}},
                           {"number": 2, "scratched": True, "pools": {"V4": {"betDistribution": 0}}}]}]}
    rec = compact(game, "V4", 15, 14.2, datetime.fromisoformat("2026-12-05T12:45:50"))
    assert rec["turnover"] == 1000 and rec["systems"] == 5 and rec["jackpot"] == 7
    assert rec["legs"][0]["starts"] == [[1, 349, 250, 130, 0], [2, 0, None, None, 1]]
    assert rec["cols"] == ["n", "bd", "win_odds", "place_min", "scr"]


class _FakeClient:
    def get_calendar(self, day):
        return {"games": {}}

    def get_game(self, gid):
        raise AssertionError("inga spel att hämta")


def _run_fake(tmp_path, keep_alive, hours):
    t = {"now": datetime.fromisoformat("2026-12-15T22:00:00"), "sleeps": 0}

    def sleep(sec):
        t["now"] += timedelta(seconds=sec)
        t["sleeps"] += 1

    mon = VPoolMonitor(_FakeClient(), out_dir=str(tmp_path), now_fn=lambda: t["now"], sleep_fn=sleep)
    mon.run(max_hours=hours, keep_alive=keep_alive)
    return t


def test_run_exits_early_when_no_games_without_keep_alive(tmp_path):
    t = _run_fake(tmp_path, keep_alive=False, hours=5)
    assert (t["now"] - datetime.fromisoformat("2026-12-15T22:00:00")) < timedelta(hours=1)


def test_run_keep_alive_waits_until_time_limit(tmp_path):
    t = _run_fake(tmp_path, keep_alive=True, hours=2)
    waited = t["now"] - datetime.fromisoformat("2026-12-15T22:00:00")
    assert timedelta(hours=2) < waited < timedelta(hours=2, minutes=5)
