import logging, os, random, threading, time
from dataclasses import dataclass, field
from .db import db, now


def tick() -> None:
    saved: list[int] = []
    with db() as c:
        t = now()
        for _ in range(3):
            s = c.execute(
                "SELECT * FROM servers WHERE state='running' AND next_bump<=? ORDER BY next_bump,id LIMIT 1",
                (t,),
            ).fetchone()
            if not s:
                break
            options = c.execute(
                "SELECT * FROM simulation_options WHERE server_id=?", (s["id"],)
            ).fetchone()
            profiles = c.execute(
                "SELECT id FROM accounts WHERE user_id=? AND enabled=1 ORDER BY id",
                (s["user_id"],),
            ).fetchall()
            if not profiles:
                c.execute(
                    "UPDATE servers SET next_bump=?,last_result='no account available' WHERE id=?",
                    (t + 120, s["id"]),
                )
                continue
            # Simulated labels only. Advance the display position with the event.
            cycling = options and options["cycle"]
            a = profiles[options["position"] % len(profiles) if cycling else 0]
            c.execute(
                "UPDATE simulation_options SET queued=0, position=position+cycle WHERE server_id=?",
                (s["id"],),
            )
            delay = int(os.getenv("COOLDOWN_SECONDS", "7200")) + random.randint(
                0, int(os.getenv("JITTER_SECONDS", "90"))
            )
            detail = "Dry run · " + (
                "manual"
                if s["last_result"] == "manual"
                else "queued"
                if options and options["queued"]
                else "scheduled"
            )
            c.execute(
                "INSERT INTO bumps(server_id,account_id,ts,ok,detail) VALUES(?,?,?,1,?)",
                (s["id"], a[0], t, detail),
            )
            c.execute(
                "UPDATE servers SET last_bump=?,next_bump=?,last_result=? WHERE id=?",
                (t, t + delay, detail, s["id"]),
            )
            if s["group_name"]:
                c.execute(
                    "UPDATE servers SET next_bump=max(next_bump,?) WHERE user_id=? AND id!=? AND group_name=? AND state='running'",
                    (
                        t + int(os.getenv("SPACING_SECONDS", "40")),
                        s["user_id"],
                        s["id"],
                        s["group_name"],
                    ),
                )
            saved.append(s["id"])
    for server_id in saved:
        logging.info("[%s] dry run saved", server_id)


@dataclass
class Heartbeat:
    last_success: float = field(default_factory=time.monotonic)

    def healthy(self) -> bool:
        return time.monotonic() - self.last_success < 15


def run(stop: threading.Event, heartbeat: Heartbeat) -> None:
    while not stop.wait(1):
        try:
            tick()
            heartbeat.last_success = time.monotonic()
        except Exception:
            logging.exception("[engine] tick failed")
