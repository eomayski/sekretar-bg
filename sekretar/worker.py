"""Работник: изпълнява задачите от опашката една по една.

``python -m sekretar.worker`` — върти се, докато не бъде спрян (Ctrl+C);
``--once`` изпълнява чакащите задачи и излиза.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import IO

from sekretar import db, jobs


def single_instance(path: Path) -> IO[str] | None:
    """Заключва файл, докато процесът работи; None, ако друг работник го държи.

    Вторият работник би отбелязал задачата на първия като прекъсната (``recover``)
    и би натоварил същата видеокарта.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+")
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sekretar.worker", description=__doc__.split("\n")[0])
    parser.add_argument("--once", action="store_true", help="изпълни чакащите задачи и излез")
    parser.add_argument("--poll", type=float, default=5.0, help="секунди между проверките на опашката")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    lock = single_instance(Path(os.environ.get("SEKRETAR_WORKER_LOCK", "data/worker.lock")))
    if lock is None:
        print("Друг работник вече върви — на тази машина трябва да има само един.", file=sys.stderr)
        return 1
    from sekretar import recovery  # recovery → backup → този модул

    if (problem := recovery.diagnose()) is not None:
        print(f"{problem.text} Работникът ще тръгне, когато базата се оправи.", file=sys.stderr)
        return 1
    factory = db.make_session_factory(db.make_engine())
    with factory() as session:
        if (n := jobs.recover(session)):
            print(f"{n} прекъснати задачи са отбелязани с грешка.", flush=True)
    print("Работникът чака задачи.", flush=True)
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
