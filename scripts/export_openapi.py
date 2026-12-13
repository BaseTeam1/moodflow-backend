"""Write the API schema to docs/openapi.json, or check that the file is up to date.

    python scripts/export_openapi.py          # write
    python scripts/export_openapi.py --check  # exit 1 if docs/openapi.json differs from the code

Importing the app needs the usual settings (DATABASE_URL, JWT_SECRET_KEY, ENCRYPTION_KEY); no database
connection is made.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import app

OUTPUT = Path(__file__).resolve().parent.parent / "docs" / "openapi.json"


def render() -> str:
    return json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    schema = render()
    if "--check" in sys.argv[1:]:
        current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
        if current != schema:
            print(f"{OUTPUT.name} is out of date: run python scripts/export_openapi.py", file=sys.stderr)
            return 1
        print(f"{OUTPUT.name} is up to date")
        return 0
    OUTPUT.write_text(schema, encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
