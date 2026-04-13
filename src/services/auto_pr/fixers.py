from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class FilePatch:
    file: str
    before: str
    after: str
    reason: str


def _has_next_image_import(src: str) -> bool:
    return bool(
        re.search(r"from\s+['\"]next/image['\"]", src)
        or re.search(r"require\(\s*['\"]next/image['\"]\s*\)", src)
    )


def _inject_prop_into_jsx_tag(tag_src: str, prop: str) -> str:
    """
    Inject a JSX prop into a tag string like "<Image ...>".
    Keeps it minimal: adds ` prop` before the closing `>` or `/>`.
    """
    if re.search(rf"\b{re.escape(prop)}\b", tag_src):
        return tag_src
    # self-closing
    if tag_src.rstrip().endswith("/>"):
        return tag_src.rstrip()[:-2] + f" {prop} />"
    # normal open tag
    if tag_src.rstrip().endswith(">"):
        return tag_src.rstrip()[:-1] + f" {prop}>"
    return tag_src


def patch_next_image_priority(file_rel: str, src: str) -> FilePatch | None:
    """
    If a file uses next/image and renders <Image ...> without `priority`,
    add `priority` to the first <Image ...> occurrence.
    """
    if not _has_next_image_import(src):
        return None

    m = re.search(r"<Image\b[^>]*?>", src, flags=re.IGNORECASE)
    if not m:
        return None
    tag = m.group(0)
    if re.search(r"\bpriority\b", tag):
        return None

    new_tag = _inject_prop_into_jsx_tag(tag, "priority")
    after = src[: m.start()] + new_tag + src[m.end() :]
    return FilePatch(
        file=file_rel,
        before=src,
        after=after,
        reason="Add next/image `priority` to likely hero image (LCP improvement).",
    )


def patch_img_fetchpriority(file_rel: str, src: str) -> FilePatch | None:
    """
    For plain <img>, add fetchpriority=high and loading=eager to the first img tag,
    only if those attributes are not already present.
    """
    m = re.search(r"<img\b[^>]*?>", src, flags=re.IGNORECASE)
    if not m:
        return None
    tag = m.group(0)
    if "fetchpriority" in tag.lower() and "loading" in tag.lower():
        return None

    new_tag = tag
    if "fetchpriority" not in tag.lower():
        new_tag = _inject_prop_into_jsx_tag(new_tag, 'fetchpriority="high"')
    if "loading" not in tag.lower():
        new_tag = _inject_prop_into_jsx_tag(new_tag, 'loading="eager"')

    after = src[: m.start()] + new_tag + src[m.end() :]
    return FilePatch(
        file=file_rel,
        before=src,
        after=after,
        reason='Add `<img fetchpriority="high" loading="eager">` on likely hero image (LCP improvement).',
    )


def choose_and_patch(metric: str, file_rel: str, src: str) -> FilePatch | None:
    """
    Deterministic fix-pack selector.
    For now, focuses on safe LCP-first image improvements.
    """
    m = (metric or "").strip().upper()
    if m in ("LCP", "FCP"):
        return patch_next_image_priority(file_rel, src) or patch_img_fetchpriority(file_rel, src)
    # Future: add FCP/CLS/TBT fixers here (carefully).
    return None

