"""Write the API's OpenAPI schema to frontend/openapi.json (plan T8.2).

The frontend's TypeScript types are generated from this file (`npm run gen:types`), so a change to
an API model shows up as a type error in the UI. CI regenerates both and fails on a difference.
No server, database or real secret is needed: the app is built only to read its schema.
"""

import json
import sys
from pathlib import Path

from app.core.settings import Settings
from app.main import create_app
from pydantic import SecretStr

PLACEHOLDER = SecretStr("schema-export-only")  # never used to sign or connect


def main(out: Path) -> None:
    settings = Settings(
        JWT_SECRET=PLACEHOLDER,
        POSTGRES_APP_PASSWORD=PLACEHOLDER,
        VALKEY_PASSWORD=PLACEHOLDER,
        API_DOCS_ENABLED=True,
    )
    schema = create_app(settings).openapi()
    out.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out} ({len(schema['paths'])} paths)")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else root / "frontend" / "openapi.json")
