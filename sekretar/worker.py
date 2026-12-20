"""Работник: изпълнява задачите от опашката една по една.

``python -m sekretar.worker`` — върти се, докато не бъде спрян (Ctrl+C);
``--once`` изпълнява чакащите задачи и излиза.
"""

from __future__ import annotations

import argparse
import sys
import time

from sekretar import db, jobs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sekretar.worker", description=__doc__.split("\n")[0])
    parser.add_argument("--once", action="store_true", help="изпълни чакащите задачи и излез")
    parser.add_argument("--poll", type=float, default=5.0, help="секунди между проверките на опашката")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    factory = db.make_session_factory(db.make_engine())
    with factory() as session:
        if (n := jobs.recover(session)):
            print(f"{n} прекъснати задачи са отбелязани с грешка.")
    print("Работникът чака задачи.")
    try:
        while True:
            if jobs.run_once(factory, jobs.HANDLERS):
                continue
            if args.once:
                return 0
            time.sleep(args.poll)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
