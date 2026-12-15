"""Parse only ranked AIHOT event records, never the surrounding agent instructions."""

import re
from typing import Any

from app.core.seed import AIHOT_HOT_URL
from app.modules.sources.web_extractor import _safe_http_get

_ENTRY = re.compile(
    r"^第\s*(\d{1,2})\s*名[：:]\s*\[(.+)\]\((https://aihot\.news/items/[\w-]+)\)[ \t]*\n"
    r"[ \t]*信源[：:](.+?)[（(](\d+)\s*个[）)]\s*·\s*最新进展\s*(\d\d-\d\d \d\d:\d\d)",
    re.MULTILINE,
)


def parse_hot(body: str) -> list[dict[str, Any]]:
    body = body.replace("\r\n", "\n").split("［AIHOT 不可信外部资料结束］")[0]
    matches = list(_ENTRY.finditer(body))
    expected = re.search(r"热点\s*Top\s*(\d+)", body, re.IGNORECASE)
    count = int(expected[1]) if expected else 10
    if not 1 <= count <= 10 or len(matches) != count:
        raise ValueError("AIHOT 热点榜内容不完整，已保留上次成功同步的排名。")
    items = []
    seen = set()
    for index, match in enumerate(matches, 1):
        rank, title, url, names, sources, latest = match.groups()
        if int(rank) != index or url in seen or not title.strip() or int(sources) < 1:
            raise ValueError("AIHOT 热点榜名次、链接或信源异常，未更新榜单。")
        seen.add(url)
        end = matches[index].start() if index < len(matches) else len(body)
        story = re.search(
            r"来龙去脉[：:]\s*https://aihot\.news/api/v1/agent/stories/([a-f0-9-]{36})",
            body[match.end():end],
        )
        summary = f"{title.strip()}。报道信源包括{names.strip()}。最新进展时间为北京时间 {latest}。"
        items.append(
            {
                "title": title.strip()[:500],
                "url": url,
                "summary": summary,
                "content": summary,
                "rank": index,
                "story_id": story[1] if story else None,
                "source_count": int(sources),
                "latest": latest,
            }
        )
    return items


async def fetch_hot() -> list[dict[str, Any]]:
    _, _, body, _ = await _safe_http_get(
        AIHOT_HOT_URL,
        accept="text/markdown, text/plain, */*",
        user_agent="aihot-skill/2.0.0 (+https://aihot.news/aihot-skill/)",
    )
    return parse_hot(body)
