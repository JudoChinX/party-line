"""Tests that keep the documents true: their examples, lists, names and links are the package's own."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_FENCED = re.compile(r'```.*?```', re.DOTALL)
_HEADING = re.compile(r'^#{1,6} (.+)$', re.MULTILINE)
_LINK = re.compile(r'\]\(([^)\s]+)\)')
_PYTEST_LINE = re.compile(r'^\.venv\d*/bin/pytest\b.*\btests/\S+')


def documents() -> list[Path]:
    """Every Markdown document in the tree."""
    return sorted([*ROOT.glob('*.md'), *(ROOT / 'docs').glob('*.md')])


def slug(title: str) -> str:
    """The anchor GitHub gives a heading."""
    return ''.join(char for char in title.lower() if char.isalnum() or char in ' -_').replace(' ', '-')


def broken_links(path: Path) -> list[str]:
    """What is wrong with the relative links of one document: a file that is not there, or a heading that is not."""
    text = _FENCED.sub('', path.read_text(encoding='utf-8'))
    problems = []
    for target in _LINK.findall(text):
        name, _, anchor = target.partition('#')
        where = (path.parent / name).resolve() if name else path
        if re.match(r'[a-z]+:', target):
            continue
        if not where.exists():
            problems.append(f'{path.name}: {target} is not there')
        elif anchor and where.suffix == '.md':
            titles = {slug(title) for title in _HEADING.findall(_FENCED.sub('', where.read_text(encoding='utf-8')))}
            if anchor not in titles:
                problems.append(f'{path.name}: {target} has no such heading')
    return problems


def coverage_gated(text: str) -> list[str]:
    """The command lines in code blocks that run pytest on named test files and do not turn the coverage gate off."""
    lines = [line for block in _FENCED.findall(text) for line in block.splitlines()]
    return [line for line in lines if _PYTEST_LINE.match(line) and '--no-cov' not in line]


_link_cases = {
    'a_file_and_a_heading': ({'a.md': '[x](b.md#the-b)', 'b.md': '## The b\n'}, 0),
    'a_heading_in_the_same_file': ({'a.md': '[x](#top)\n# Top\n'}, 0),
    'a_file_that_is_not_there': ({'a.md': '[x](nope.md)'}, 1),
    'a_heading_that_is_not_there': ({'a.md': '[x](b.md#other)', 'b.md': '## The b\n'}, 1),
    'a_web_address_is_not_followed': ({'a.md': '[x](https://example.com/y)'}, 0),
    'a_link_in_a_code_block_is_not_read': ({'a.md': '```\n[x](nope.md)\n```\n'}, 0),
    'a_heading_in_a_code_block_is_not_one': ({'a.md': '[x](#c)\n```\n# c\n```\n'}, 1),
}


@pytest.mark.parametrize('case', _link_cases.values(), ids=list(_link_cases))
def test_the_link_check_finds_a_link_that_does_not_resolve(tmp_path: Path, case: tuple[dict[str, str], int]) -> None:
    """The check below is only worth running if it fails on a missing file or heading and passes the rest."""
    files, problems = case
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding='utf-8')
    assert len(broken_links(tmp_path / 'a.md')) == problems


def test_every_relative_link_resolves() -> None:
    """Every relative link in every document goes to a file, and a heading, that is there."""
    assert documents()
    assert [problem for path in documents() for problem in broken_links(path)] == []
