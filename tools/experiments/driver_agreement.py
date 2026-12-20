"""Recalculate raw inter-author agreement from the reported inventory counts."""

import json
from pathlib import Path


def main():
    source = Path(__file__).resolve().parents[2] / "experiments" / "driver_validation.json"
    counts = json.loads(source.read_text(encoding="utf-8"))
    total = counts["configurations"]
    agree = counts["initial_agreements"]
    disagree = counts["initial_disagreements"]
    if any(type(n) is not int or n < 0 for n in (total, agree, disagree)):
        raise ValueError("Counts must be nonnegative integers")
    if total == 0 or agree + disagree != total:
        raise ValueError("The initial judgments must cover the entire nonempty inventory")
    for label, count in (("Agreement", agree), ("Disagreement", disagree)):
        print(f"{label}: {count / total:.2%} ({count}/{total})")


if __name__ == "__main__":
    main()
