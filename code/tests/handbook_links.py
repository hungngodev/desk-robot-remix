"""Local handbook paths and Markdown fragments shared by the guide tests."""

import re


def _markdown_anchors(text):
    """GitHub-style ATX headings and explicit anchors used by the handbook."""
    text = re.sub(r"^ {0,3}(```|~~~).*?^ {0,3}\1[ \t]*$", "", text, flags=re.M | re.S)
    anchors = set()
    for heading in re.findall(r"^ {0,3}#{1,6}[ \t]+(.+)$", text, re.M):
        heading = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", heading)
        heading = re.sub(r"(?<!\w)_+(.+?)_+(?!\w)", r"\1", heading)
        base = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
        slug = base
        suffix = 0
        while slug in anchors:
            suffix += 1
            slug = f"{base}-{suffix}"
        anchors.add(slug)
    anchors.update(re.findall(r"""<a\s+(?:id|name)=["']([^"']+)["']""", text, re.I))
    return anchors


def _assert_local_link(source, link):
    path, marker, fragment = link.partition("#")
    target = (source.parent / path).resolve() if path else source
    assert target.exists(), f"Broken link in {source}: {link}"
    if marker and target.suffix == ".md":
        body = target.read_text(encoding="utf-8")
        if re.fullmatch(r"L[1-9]\d*", fragment):
            assert int(fragment[1:]) <= len(body.splitlines()), link
        else:
            assert fragment in _markdown_anchors(body), f"Broken anchor in {source}: {link}"
