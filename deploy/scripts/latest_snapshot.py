"""Pick the newest snapshot of `restic snapshots --json` (read from stdin).

Prints `<short id> <time>`, or exits 1 with a message on stderr, also when the newest one is
older than the optional argument (an ISO 8601 time). `--latest 1` does not mean
"the newest one": restic applies it per host and set of paths, and `backup.sh` adds optional
paths as they appear, so the list can hold one snapshot per set, the oldest set first.
"""

import json
import re
import sys
from datetime import UTC, datetime


def instant(time: str) -> datetime:
    # restic writes nanoseconds; Python reads up to microseconds.
    parsed = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", time))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def newest(text: str) -> tuple[str, str] | None:
    try:
        snapshots = [(item["short_id"], item["time"]) for item in json.loads(text)]
        return max(snapshots, key=lambda item: instant(item[1]), default=None)
    except (ValueError, TypeError, KeyError):
        return None


def main() -> int:
    found = newest(sys.stdin.read())
    if found is None:
        print("Could not find the newest snapshot in restic's answer", file=sys.stderr)
        return 1
    if len(sys.argv) > 1 and instant(found[1]) < instant(sys.argv[1]):
        print(
            f"The newest snapshot ({found[0]}, {found[1]}) is older than {sys.argv[1]}",
            file=sys.stderr,
        )
        return 1
    print(*found)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
