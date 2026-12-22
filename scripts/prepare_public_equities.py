"""Project the pinned, separately licensed market catalog without network access."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

DIGEST = "9b18a208255f2f566073fdf8ac9be52e87ada1520d180fb648799db873858a38"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.source.read_bytes()).hexdigest() != DIGEST:
        parser.error("Catalog does not match the reviewed source snapshot")
    with args.source.open(encoding="utf-8", newline="") as source:
        rows = [
            [
                row["Symbol"],
                row["Security"],
                row["Exchange"].upper(),
                row["GICS Sector"],
                row["GICS Sub-Industry"],
                int(row["CIK"]),
            ]
            for row in csv.DictReader(source)
        ]
    args.output.write_text(
        "[\n" + ",\n".join(json.dumps(row, ensure_ascii=False) for row in sorted(rows)) + "\n]\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
