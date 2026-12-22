"""Add new concerts to assets/catalogue-seed.json (run weekly by .github/workflows/catalogue.yml)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from tdc.catalogue import update_seed  # noqa: E402

if __name__ == "__main__":
    new, total, note = update_seed()
    for i in new:
        print(f"new: {i['date']}  {i['artist']}")
    print(f"{len(new)} new, {total} concerts in total")
    if note:
        print(f"::warning::{note}")
