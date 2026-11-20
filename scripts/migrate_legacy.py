from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.migration import apply_migration, preview


def main() -> None:
    parser = argparse.ArgumentParser(description="Preview or idempotently migrate the legacy tenant.")
    parser.add_argument("--apply", action="store_true", help="write tenant_001 data")
    parser.add_argument("--preview", action="store_true", help="show source counts without writing")
    args = parser.parse_args()
    base_dir = Path(__file__).resolve().parent.parent
    result = apply_migration(base_dir) if args.apply else preview(base_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
