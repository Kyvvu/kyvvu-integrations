"""In-page links in published docs point at headings that exist.

The docs site refuses an integration page whose fragment links are broken, so
the page silently disappears from docs.kyvvu.com; this catches it here first.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGES = sorted(
    path
    for pattern in ('frameworks/*/docs/*.md', 'agents/*/docs/*.md', 'frameworks/*/skill/**/*.md', 'agents/*/skill/**/*.md')
    for path in ROOT.glob(pattern)
)
FENCE = re.compile(r'^(```|~~~).*?^\1', re.M | re.S)


def anchors(text: str) -> set[str]:
    text = FENCE.sub('', text)
    ids = set(re.findall(r'\{#([\w-]+)\}', text)) | set(re.findall(r'<a (?:id|name)="([^"]+)"', text))
    for heading in re.findall(r'^#{1,6}\s+(.+?)\s*$', text, re.M):
        heading = re.sub(r'\{#[\w-]+\}', '', heading)
        heading = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', heading).replace('`', '')
        slug = re.sub(r'[^\w\- ]', '', heading.lower()).strip()
        ids.add(re.sub(r'[\s]+', '-', slug))
    return ids


def test_pages_found():
    assert len(PAGES) > 10


@pytest.mark.parametrize('page', PAGES, ids=lambda p: str(p.relative_to(ROOT)))
def test_in_page_fragments_exist(page):
    text = page.read_text()
    known = anchors(text)
    links = re.findall(r'\]\(#([^)\s]+)\)', FENCE.sub('', text))
    assert [link for link in links if link not in known] == []


def test_a_renamed_heading_is_caught():
    assert 'decisions-and-fallback-behavior' not in anchors('### Decisions and fallback behaviour\n')
