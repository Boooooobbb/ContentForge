"""Learn a bounded vocabulary of style changes from confirmed publications."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import Article, DraftSnapshot, FinalSnapshot, RuntimeKV, Template
from app.core.responses import ArticleStatus
from app.modules.articles.schemas import ArticlePublishRequest

THRESHOLD = 3
RULES = {
    "question_title": "标题用具体问题点出读者的困惑",
    "plain_title": "标题直接陈述要点，少用反问",
    "question": "开篇先抛出一个具体问题",
    "direct": "开篇直接陈述事实，避免设问",
    "reader": "开头用第二人称和读者对话",
    "first_person": "表达判断时用第一人称，不虚构个人经历",
    "paragraphs": "长段拆短，每段只讲一件事",
    "sentences": "拆开长句，减少连续的从句",
    "caveat": "给出判断时说明适用条件和边界",
    "action": "结尾给读者一个能立即尝试的具体动作",
    "plain": "去掉空泛的开场和总结套话，直接说重点",
}
OPPOSITES = {"question_title": "plain_title", "question": "direct"}
FILLERS = (
    "在当今",
    "在这个时代",
    "随着人工智能",
    "值得注意的是",
    "综上所述",
    "总而言之",
    "展望未来",
    "毋庸置疑",
    "前所未有",
    "众所周知",
    "赋能",
)


def scope(template: Template) -> str:
    return f"{template.category}:{(template.target_ip or '').strip()}"


def _original(variant: dict) -> dict:
    return {k: variant[k] for k in ("title", "content_markdown", "outline", "label")}


def remember_draft(db: Session, article: Article, template: Template, variants: list[dict]) -> None:
    db.add(
        DraftSnapshot(
            article_id=article.id, generation=article.generation_count, scope=scope(template),
            originals={v["id"]: _original(v) for v in variants},
        )
    )


def remember_variant(db: Session, article: Article, variant: dict) -> None:
    # Preserve earlier originals and any AI edits made while other variants were pending.
    draft = db.get(DraftSnapshot, (article.id, article.generation_count), populate_existing=True)
    if draft and variant["id"] not in draft.originals:
        draft.originals = {**draft.originals, variant["id"]: _original(variant)}


def record_ai_edits(
    db: Session, article: Article, variant: str | None, before: list[dict], after: list[dict]
) -> None:
    draft = db.get(DraftSnapshot, (article.id, article.generation_count))
    if not draft:
        return
    pending = {a["id"] for a in before if a["status"] == "open"}
    edits = [a for a in after if a["id"] in pending and a["status"] == "applied"]
    draft.ai_edits = [
        *draft.ai_edits,
        *(
            {"variant": variant or "", "before": a["selected_text"], "after": a["revised_text"]}
            for a in sorted(edits, key=lambda a: a["start_offset"])
        ),
    ]


def paragraphs(text: str) -> list[str]:
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "![", "---", "|")):
            continue
        line = re.sub(r"\[\d+\]|[*_]|https?://\S+|\d+(?:[.,]\d+)*%?", "", line).strip()
        if line and not re.search(r"扫码|关注公众号|活动通知|限时优惠|广告合作", line):
            result.append(line)
    return result


def traits(title: str, lines: list[str]) -> set[str]:
    features = {"question_title" if re.search("[？?]", title) else "plain_title"}
    start = re.sub(r"「[^」]*」|《[^》]*》", "", lines[0])[:100]
    end = lines[-1]
    text = "".join(lines)
    features.add("question" if re.search("[？?]", start) else "direct")
    if re.search("你|您", start):
        features.add("reader")
    if re.search("我认为|我觉得|我的判断|我更倾向|在我看来", text):
        features.add("first_person")
    if re.search("如果|前提是|仅适用|只有在|取决于", text):
        features.add("caveat")
    if re.search("不妨|试试|试着|下次|今天就|明天|现在就|先从|第一步", end):
        features.add("action")
    if not any(word in text for word in FILLERS):
        features.add("plain")
    return features


def analyze(original: dict, title: str, body: str, edits: list[dict]) -> tuple[list[str], dict]:
    initial = original["content_markdown"]
    # Compare paragraph multisets in linear time, including pasted long posts.
    old_lines, new_lines = (
        Counter(line.strip() for line in copy.splitlines() if line.strip())
        for copy in (initial, body)
    )
    changes = {
        "removed_lines": sum((old_lines - new_lines).values()),
        "added_lines": sum((new_lines - old_lines).values()),
        "title_changed": original["title"] != title,
        "before_length": len(initial),
        "after_length": len(body),
        "body_changed": initial.strip() != body.strip(),
    }
    # Undo intact AI replacements for inference only, including deleted annotations.
    for edit in reversed(edits):
        if edit["after"] and body.count(edit["after"]) == 1:
            body = body.replace(edit["after"], edit["before"], 1)
    before, after = paragraphs(initial), paragraphs(body)
    if not before or not after:
        return [], changes
    added = traits(title, after) - traits(original["title"], before)
    old, new = "".join(before), "".join(after)
    if len(new) >= 0.65 * len(old):
        if len(after) > len(before) and len(new) / len(after) < 0.75 * len(old) / len(before):
            added.add("paragraphs")
        n_old, n_new = (max(1, len(re.findall("[。？！!?]", t))) for t in (old, new))
        if n_new > n_old and len(new) / n_new < 0.75 * len(old) / n_old:
            added.add("sentences")
    return sorted(added), changes


def summary(db: Session, profile: str | None, template: Template) -> dict[str, Any]:
    rows = []
    if profile:
        rows = db.scalars(
            select(FinalSnapshot.signals)
            .join(Article)
            .where(
                FinalSnapshot.profile == profile,
                FinalSnapshot.scope == scope(template),
                Article.status == ArticleStatus.PUBLISHED.value,
            )
            .order_by(FinalSnapshot.updated_at.desc(), FinalSnapshot.article_id.desc())
            .limit(30)
        ).all()
    votes = Counter(key for row in rows for key in row if key in RULES)
    weights = votes.copy()
    for left, right in OPPOSITES.items():
        weights[left] -= votes[right]
        weights[right] -= votes[left]
    active = [key for key, n in weights.most_common() if n >= THRESHOLD][:6]
    return {
        "samples": len(rows),
        "threshold": THRESHOLD,
        "rules": [
            {"id": key, "text": RULES[key], "count": count, "active": key in active}
            for key, count in votes.most_common()
        ],
    }


def writing_template(db: Session, profile: str | None, template: Template, data: dict) -> dict:
    rules = summary(db, profile, template)["rules"]
    active = {r["id"]: r["text"] for r in rules if r["active"]}
    return {**data, "writing_memory": active} if active else data


def publication(db: Session, article: Article, payload: ArticlePublishRequest) -> dict:
    current = db.get(FinalSnapshot, article.id)
    # A rating or note alone must never overwrite the confirmed copy.
    if current and not (payload.use_workspace or payload.final_body is not None):
        if payload.learn_style is not None and payload.memory_id:
            current.profile = payload.memory_id if payload.learn_style and current.changes else None
        return report(current)
    if payload.final_body == "" or payload.final_title == "":
        raise HTTPException(422, "请填写完整的终稿内容")
    state = db.get(RuntimeKV, f"studio_variants:{article.id}")
    variant = (state.value.get("selected_variant_id") if state else None) or ""
    draft = db.get(DraftSnapshot, (article.id, article.generation_count))
    original = draft.originals.get(variant) if draft else None
    final = current or FinalSnapshot(article_id=article.id)
    final.generation = article.generation_count
    final.variant = variant
    final.scope = draft.scope if draft else ""
    final.title = payload.final_title or article.title
    final.body = payload.final_body or article.content_markdown
    final.external = payload.final_body is not None
    final.signals, final.changes = [], {}
    if not final.body.strip() and payload.learn_style:
        raise HTTPException(422, "稿件正文为空，请先保存正文或粘贴发布终稿")
    if original and final.body.strip():
        edits = [e for e in draft.ai_edits if e["variant"] == variant]
        final.signals, final.changes = analyze(original, final.title, final.body, edits)
    final.profile = payload.memory_id if payload.learn_style and final.changes else None
    db.add(final)
    return report(final)


def report(final: FinalSnapshot) -> dict:
    return {
        "generation": final.generation,
        "variant": final.variant,
        "title": final.title,
        "body": final.body,
        "external": final.external,
        "learning": bool(final.profile),
        "changes": final.changes,
        "signals": [RULES[key] for key in final.signals if key in RULES],
    }


def inspect_final(db: Session, article: Article) -> dict:
    final = db.get(FinalSnapshot, article.id)
    previous = db.get(DraftSnapshot, (article.id, final.generation)) if final else None
    original = previous.originals.get(final.variant) if previous and final else None
    return {
        "original": original,
        "updated_at": article.updated_at.isoformat(),
        "has_draft": db.get(DraftSnapshot, (article.id, article.generation_count)) is not None,
        "final": report(final) if final else None,
    }
