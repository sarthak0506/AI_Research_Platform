"""Search and fetch over a few local fixture pages (end-to-end tests only).

``FixtureSearch`` returns hits on the reserved ``.example`` top-level domain (one site per page,
as on the real web) and ``FixtureFetcher`` serves those URLs from files: nothing goes to the
network, and the production fetcher (which refuses private addresses) is not loosened to reach a
test server.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from app.tools.fetch import FetchResult
from app.tools.search.base import SearchHit

PAGES = Path(__file__).parent / "pages"
TLD = ".example"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


@dataclass
class FixtureSearch:
    name: str = "fixture"

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        wanted = _words(query)
        ranked = sorted(
            PAGES.glob("*.html"),
            key=lambda p: (-len(wanted & _words(p.read_text())), p.name),
        )
        hits = []
        for page in ranked[:limit]:
            title = re.search(r"<title>(.*?)</title>", page.read_text())
            hits.append(
                SearchHit(
                    url=f"https://{page.stem}{TLD}/{page.stem}",
                    title=title.group(1) if title else page.stem,
                    snippet="",
                    source_type="web",
                    provider=self.name,
                    published_at="2024-11-01",
                )
            )
        return hits


class FixtureFetcher:
    async def fetch(self, url: str) -> FetchResult:
        parts = urlsplit(url)
        page = PAGES / f"{parts.path.strip('/')}.html"
        found = parts.hostname == f"{page.stem}{TLD}" and page.parent == PAGES and page.is_file()
        return FetchResult(
            url=url,
            final_url=url,
            status=200 if found else 404,
            content_type="text/html; charset=utf-8",
            body=page.read_bytes() if found else b"",
            truncated=False,
        )
