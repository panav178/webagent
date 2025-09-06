import asyncio
import argparse
import hashlib
import json
import os
import re
import sys
import time
from typing import Set, List, Dict
from urllib.parse import urljoin, urlparse

from playwright.async_api import async_playwright


BASE = "https://www.littlecoveespresso.com"
ALLOWED_HOSTS = {"www.littlecoveespresso.com", "littlecoveespresso.com"}
START_PATHS = ["/", "/about", "/partner-with-us", "/locations", "/gallery", "/contact"]
EXCLUDE_PREFIXES = ["/admin/"]
DEFAULT_MAX_PAGES = 100


def canonicalize(url: str) -> str:
    return url.split("#")[0].rstrip("/")


def is_allowed(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme not in ("http", "https"):
        return False
    if p.netloc not in ALLOWED_HOSTS:
        return False
    for pref in EXCLUDE_PREFIXES:
        if p.path.startswith(pref):
            return False
    return True


def discover_links(html: str, base_url: str) -> Set[str]:
    hrefs = set(re.findall(r'href=["\'](.*?)["\']', html, flags=re.I))
    found: Set[str] = set()
    for h in hrefs:
        if not h or h.startswith(("mailto:", "tel:", "javascript:", "data:")):
            continue
        u = urljoin(base_url, h)
        if is_allowed(u):
            found.add(canonicalize(u))
    return found


def extract_main_text(html: str) -> str:
    # Strip scripts/styles
    cleaned = re.sub(r"(?is)<script.*?>.*?</script>", "", html)
    cleaned = re.sub(r"(?is)<style.*?>.*?</style>", "", cleaned)
    # Focus on CRA root if present
    m = re.search(r'(?is)<div[^>]+id=["\']root["\'][^>]*>(.*?)</div>\s*</body>', cleaned)
    chunk = m.group(1) if m else cleaned
    text = re.sub(r"<[^>]+>", " ", chunk)
    text = re.sub(r"\s+", " ", text).strip()
    return text


async def fetch_content(page, url: str) -> str:
    await page.goto(url, wait_until="networkidle", timeout=45000)
    return await page.content()


async def crawl(output_path: str, max_pages: int = DEFAULT_MAX_PAGES, connect_url: str = "http://localhost:9222") -> int:
    # Connect to an already running Chrome via CDP (launched separately with --remote-debugging-port)
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(connect_url)
        contexts = browser.contexts
        context = contexts[0] if contexts else await browser.new_context()
        page = await context.new_page()

        # Seed queue
        queue: List[str] = [urljoin(BASE, pth) for pth in START_PATHS]
        seen: Set[str] = set()
        num_written = 0

        # Open output stream (JSON Lines)
        with open(output_path, "w", encoding="utf-8") as f:
            while queue and num_written < max_pages:
                url = queue.pop(0)
                if not is_allowed(url):
                    continue
                if url in seen:
                    continue
                seen.add(url)
                try:
                    html = await fetch_content(page, url)
                    # Discover next links
                    for nxt in discover_links(html, url):
                        if nxt not in seen and is_allowed(nxt):
                            queue.append(nxt)

                    text = extract_main_text(html)
                    if text:
                        record: Dict[str, str] = {
                            "url": url,
                            "title": await page.title(),
                            "content": text[:20000],
                            "retrieved_at": int(time.time()),
                        }
                        f.write(json.dumps(record, ensure_ascii=False) + "\n")
                        num_written += 1
                    await asyncio.sleep(0.8)
                except Exception:
                    # Skip failures, continue crawl
                    continue

        await context.close()
        await browser.close()
        return num_written


def main():
    parser = argparse.ArgumentParser(description="Crawl Little Cove Espresso public SPA content")
    parser.add_argument("--output", default="crawl_results.jsonl", help="Output JSONL path")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES, help="Maximum pages to crawl")
    parser.add_argument("--cdp", default="http://localhost:9222", help="CDP URL to connect to Chrome")
    args = parser.parse_args()

    # Ensure we don't overwrite existing large files unexpectedly
    try:
        written = asyncio.run(crawl(args.output, args.max_pages, args.cdp))
        print(json.dumps({"written": written, "output": args.output}))
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()




