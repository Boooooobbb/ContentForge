"""Place selected AIHOT images after generation, without sending URLs to the model."""

import re
from collections import defaultdict
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import Material, ReportImages


def selected_images(
    db: Session, materials: list[Material], image_ids: list[str]
) -> list[tuple[Material, str]]:
    if not image_ids:
        return []
    reports = {m.id: m for m in materials if "AIHOT 报道" in (m.tags or [])}
    available = {
        key: (reports[row.material_id], url)
        for row in db.scalars(select(ReportImages).where(ReportImages.material_id.in_(list(reports))))
        if row.report_url == reports[row.material_id].url
        for key, url in row.images.items()
    }
    result = []
    seen = set()
    for key in image_ids:
        if key not in available:
            raise HTTPException(409, "所选图片已变化，请在参考素材中重新选图。")
        material, url = available[key]
        if url not in seen:
            seen.add(url)
            result.append((material, url))
    return result


def insert_images(
    markdown: str, citations: list[dict[str, Any]], images: list[tuple[Material, str]]
) -> str:
    if not images:
        return markdown
    refs = {c["material_id"]: c["ref_index"] for c in citations}
    blocks = re.split(r"\n[ \t]*\n+", markdown)
    end = next(
        (i for i, block in enumerate(blocks)
         if re.match(r"^(?:#{1,6}\s*)?(?:参考素材|参考来源|参考资料|引用来源)", block.strip())),
        len(blocks),
    )
    paragraphs = [
        i for i in range(end) if blocks[i].strip()
        and not blocks[i].lstrip().startswith(("#", "![", "---", "~~~", "```"))
    ]
    placements: dict[int, list[str]] = defaultdict(list)
    for material, url in images:
        ref = refs.get(material.id)
        matches = [i for i in paragraphs if ref and f"[{ref}]" in blocks[i]]
        # When a report has no inline citation, keep its images together before the references.
        target = min(matches, key=lambda i: len(placements[i])) if matches else end - 1
        source = re.sub(r"[\[\]\r\n\\]", "", material.source_name).strip() or "AIHOT"
        credit = f"图源：{source}" + (f"（来源 {ref}）" if ref else "")
        placements[target].append(f"![{credit}]({url})")
    output = list(placements[-1])
    for i, block in enumerate(blocks):
        output.append(block)
        output.extend(placements[i])
    return "\n\n".join(output)
