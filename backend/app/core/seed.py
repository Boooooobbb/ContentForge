"""Idempotent initial database seeder aligned with ContentForge product workflow."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.models import (
    Article,
    Material,
    RuntimeKV,
    Source,
    Template,
    TopicBriefing,
    TopicMaterialLink,
)
from app.core.responses import (
    ArticleStatus,
    SelfRating,
    SourceType,
    TemplateCategory,
    TemplateStatus,
    TopicStatus,
)

AIHOT_SOURCE_URL = "https://aihot.news/feed/full.xml"
AIHOT_MIGRATION_KV_KEY = "builtin_source_migrated:aihot_news_v1"
DECONSTRUCT_PRESETS_MIGRATION_KV_KEY = "builtin_templates_migrated:deconstruct_presets_v1"


def _new_aihot_source(*, ip_topic: str) -> Source:
    return Source(
        name="AIHOT · 数字生命卡兹克 AI 精选",
        source_type=SourceType.RSS.value,
        url=AIHOT_SOURCE_URL,
        fetch_interval_minutes=180,
        tags=["AI", "大模型", "快讯", "产品", "精选"],
        ip_topic=ip_topic,
        weight=9,
        is_active=True,
        last_fetched_at=None,
    )


def ensure_builtin_sources(db: Session) -> bool:
    """Backfill newly introduced built-in sources once without resurrecting deletions."""
    if db.get(RuntimeKV, AIHOT_MIGRATION_KV_KEY) is not None:
        return False

    existing = (
        db.query(Source)
        .filter(func.lower(Source.url).contains("aihot.news"))
        .first()
    )
    inserted = existing is None
    if inserted:
        db.add(_new_aihot_source(ip_topic=settings.DEFAULT_IP_NAME))

    db.add(
        RuntimeKV(
            key=AIHOT_MIGRATION_KV_KEY,
            value={"migrated": True, "url": AIHOT_SOURCE_URL},
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Another startup may have completed the same migration concurrently.
        db.rollback()
        return False
    return inserted


def seed_deconstruct_preset_templates(
    db: Session, *, respect_migration_flag: bool = False
) -> dict[str, Any]:
    """Idempotently seed the 4 genre deconstruction presets without resurrecting user deletions."""
    from app.modules.templates.deconstructor import build_builtin_deconstruct_presets

    if respect_migration_flag and db.get(RuntimeKV, DECONSTRUCT_PRESETS_MIGRATION_KV_KEY) is not None:
        return {"inserted_count": 0, "skipped_count": 4, "inserted": []}

    presets = build_builtin_deconstruct_presets()
    existing_names = {str(row[0]) for row in db.query(Template.name).all()}

    now = datetime.now(UTC)
    inserted_models: list[Template] = []
    skipped_count = 0

    for preset in presets:
        if preset["name"] in existing_names:
            skipped_count += 1
            continue
        tpl = Template(
            name=preset["name"],
            category=preset["category"],
            target_ip=preset["target_ip"],
            status=preset["status"],
            title_formulas=preset["title_formulas"],
            opening_hook=preset["opening_hook"],
            argument_slots=preset["argument_slots"],
            case_citation_rules=preset["case_citation_rules"],
            ending_action=preset["ending_action"],
            tone_style=preset["tone_style"],
            forbidden_words=preset["forbidden_words"],
            case_preferences=preset["case_preferences"],
            extraction_rationale=preset["extraction_rationale"],
            source_article_id=None,
            created_at=now,
            updated_at=now,
        )
        db.add(tpl)
        inserted_models.append(tpl)

    kv_row = db.get(RuntimeKV, DECONSTRUCT_PRESETS_MIGRATION_KV_KEY)
    if kv_row is None:
        db.add(
            RuntimeKV(
                key=DECONSTRUCT_PRESETS_MIGRATION_KV_KEY,
                value={"migrated": True, "preset_names": [p["name"] for p in presets]},
            )
        )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"inserted_count": 0, "skipped_count": len(presets), "inserted": []}

    for tpl in inserted_models:
        db.refresh(tpl)

    return {
        "inserted_count": len(inserted_models),
        "skipped_count": skipped_count,
        "inserted": inserted_models,
    }


def ensure_builtin_preset_templates(db: Session) -> bool:
    """Backfill the 4 deconstruct genre preset templates once on existing databases."""
    result = seed_deconstruct_preset_templates(db, respect_migration_flag=True)
    return int(result["inserted_count"]) > 0


def _hash_url(url: str) -> str:
    return hashlib.sha256(url.strip().lower().encode("utf-8")).hexdigest() if url.strip() else ""


def _title_fingerprint(title: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", title.strip().lower())


def seed_database(db: Session) -> bool:
    """Seed realistic Chinese demo data once. Returns True if seeded, False if skipped."""
    if db.query(Template).first() is not None or db.query(Source).first() is not None:
        return False

    now = datetime.now(UTC)
    today = now.strftime("%Y-%m-%d")
    ip_name = settings.DEFAULT_IP_NAME

    # 1. Seed 5 Templates: 4 canonical active skeletons + 1 draft_pending extracted template
    tpl_quick = Template(
        name="热点快讯三段速评",
        category=TemplateCategory.QUICK_COMMENT.value,
        target_ip=ip_name,
        status=TemplateStatus.ACTIVE.value,
        title_formulas=[
            "刚刚！【事件/热点】落地，背后最值得关注的【数字】个实战信号",
            "别只看热闹：【事件/热点】之后，【核心变化】才是关键分水岭",
            "3 分钟看懂【事件/热点】：对普通 AI 实战者意味着什么？",
        ],
        opening_hook={
            "hook_type": "事实速报 + 反差定性",
            "writing_instruction": "前两句直接交代发生了什么，第 3 句抛出一句反常识判断，不绕弯子。",
            "suggested_words": 120,
        },
        argument_slots=[
            {
                "slot_name": "一、核心事实：到底变了什么",
                "progression_logic": "对齐基准事实，提炼最关键的 1-2 个硬变化",
                "writing_guidance": "每条变化必须标注素材来源编号 [1]/[2]，用短句分段。",
            },
            {
                "slot_name": "二、深层原因：为什么是现在",
                "progression_logic": "从表层新闻切入成本、生态或工作流拐点",
                "writing_guidance": "至少交叉引用 2 份素材说明趋势并非偶然。",
            },
            {
                "slot_name": "三、行动清单：普通人接下来怎么用",
                "progression_logic": "从行业新闻落回读者明天就能做的 2 件事",
                "writing_guidance": "区分「立刻可试」和「先别盲跟」，增强收藏价值。",
            },
        ],
        case_citation_rules="关键数据与发布时间必须带 [1]/[2] 溯源编号，严禁脱离素材补充未证实细节。",
        ending_action="用 1 句判断收束，并抛一个低门槛二选一问题引导评论区讨论。",
        tone_style="利落、克制、信息密度高，像一线从业者的早报速评",
        forbidden_words=["颠覆", "震撼", "炸裂", "史诗级", "吊打"],
        case_preferences="优先引用官方发布日志、价格变化与开发者一线反馈",
        extraction_rationale="预置核心骨架 ①：针对高时效 AI 热点设计的快速出稿结构。",
    )

    tpl_deep = Template(
        name="AI 工作流底层深度拆解",
        category=TemplateCategory.DEEP_DIVE.value,
        target_ip=ip_name,
        status=TemplateStatus.ACTIVE.value,
        title_formulas=[
            "拆透【产品/方法】：为什么别人提效 3 倍，你却越用越累？",
            "深度复盘【主题】：把复杂流程缩成【数字】步的底层设计",
            "别再零散试错了！【主题】可复用的完整工作流一次讲透",
        ],
        opening_hook={
            "hook_type": "场景痛点共鸣 + 结果承诺",
            "writing_instruction": "先戳中读者每天遇到的重复耗时痛点，再用对比引出本文的可复用框架。",
            "suggested_words": 160,
        },
        argument_slots=[
            {
                "slot_name": "一、先破误区：为什么大多数人卡在半路",
                "progression_logic": "先破后立，揭示表层堆工具为何无法稳定产稿",
                "writing_guidance": "用原始素材中的典型瓶颈现象做锚点，不空谈概念。",
            },
            {
                "slot_name": "二、核心骨架：可复用的三段式流程",
                "progression_logic": "按输入 → 处理 → 输出拆清每个环节的职责边界",
                "writing_guidance": "每段配 1 个来自素材的真实实践细节 [n]，让读者看得懂、抄得走。",
            },
            {
                "slot_name": "三、边界与避坑：这套打法什么时候会失效",
                "progression_logic": "主动说明适用边界，建立专业可信度",
                "writing_guidance": "列出 2 个容易跑偏的细节及人工校准方式。",
            },
        ],
        case_citation_rules="每个核心论点至少锚定 1 条原始素材 [n]，模板负责结构、素材负责事实。",
        ending_action="附 3 条可直接落地的行动清单，并引导读者点赞收藏备用。",
        tone_style="沉稳、有条理、重实操，先给结论再拆过程，拒绝空泛宏大叙事",
        forbidden_words=["颠覆", "弯道超车", "全网疯传", "家人们", "保姆级神器"],
        case_preferences="优先采用真实团队工作流、开源工程架构与可量化耗时对比",
        extraction_rationale="预置核心骨架 ②：沉淀自高收藏深度方法论爆文，适合日更主力长文。",
    )

    tpl_review = Template(
        name="效率工具 30 分钟实测报告",
        category=TemplateCategory.TOOL_REVIEW.value,
        target_ip=ip_name,
        status=TemplateStatus.ACTIVE.value,
        title_formulas=[
            "实测【工具名】【时间】：它真能解决【场景痛点】吗？",
            "把【工具名】放进真实工作流跑了一遍，这【数字】个优缺点必须说透",
            "别急着冲！【工具名】深度上手：适合谁、不适合谁一文看清",
        ],
        opening_hook={
            "hook_type": "先亮结论 + 交代测试场景",
            "writing_instruction": "开头 3 句话直接给出是否值得上手的结论，再说明真实测试场景与标准。",
            "suggested_words": 140,
        },
        argument_slots=[
            {
                "slot_name": "一、上手门槛与核心能力",
                "progression_logic": "从安装配置与主流程闭环切入",
                "writing_guidance": "只写素材中确认存在的特性与限制，标注 [1]。",
            },
            {
                "slot_name": "二、真实亮点 vs 明显短板",
                "progression_logic": "优点克制表达、短板如实摊开，建立客观评测口碑",
                "writing_guidance": "用对比条理呈现 2 个真亮点与 2 个待补齐卡点。",
            },
            {
                "slot_name": "三、选型建议：谁该立刻用、谁先观望",
                "progression_logic": "按不同人群给出明确取舍，帮读者省时间",
                "writing_guidance": "区分个人创作者、研发工程师与小团队场景。",
            },
        ],
        case_citation_rules="工具版本、开源协议、能力边界严格以关联素材为准并标 [n]，绝不脑补跑分。",
        ending_action="给出一句选型口诀，邀请评论区交流大家目前在用的同类工具。",
        tone_style="坦诚、客观、像帮朋友做避坑测评，不吹不黑",
        forbidden_words=["神仙工具", "吊打", "彻底取代", "零门槛躺赚"],
        case_preferences="优先引用 GitHub 开源仓库、官方文档特性与真实场景耗时体验",
        extraction_rationale="预置核心骨架 ③：面向开源项目与 AI 效率工具的评测转化结构。",
    )

    tpl_clash = Template(
        name="行业争议双面观点对垒",
        category=TemplateCategory.OPINION_CLASH.value,
        target_ip=ip_name,
        status=TemplateStatus.ACTIVE.value,
        title_formulas=[
            "都在吵【争议话题】，其实正反双方都漏看了最关键的一层",
            "关于【争议话题】，为什么我不赞同「【主流观点】」？",
            "【争议话题】引发激辩：【反方洞察】才是真正分水岭",
        ],
        opening_hook={
            "hook_type": "正反观点冲突 + 亮明第三视角",
            "writing_instruction": "并排抛出当下最激烈的两种对立声音，再明确给出本文的独立判断坐标。",
            "suggested_words": 150,
        },
        argument_slots=[
            {
                "slot_name": "一、正方立场：为什么很多人深信不疑",
                "progression_logic": "公平还原支持方的核心逻辑与事实依据",
                "writing_guidance": "援引素材中的正面数据与案例 [1]，避免片面贴标签。",
            },
            {
                "slot_name": "二、反方警钟：被忽视的代价与边界",
                "progression_logic": "切入对立面，拆解现实落地中的反噬或隐患",
                "writing_guidance": "结合另一侧素材事实 [2]，点破表象之下的真实摩擦。",
            },
            {
                "slot_name": "三、我的判断：跳出非黑即白的实操标准",
                "progression_logic": "给出可落地的判断框架，沉淀账号个人辨识度",
                "writing_guidance": "用 2 条清晰的区分维度帮读者形成自己的决策依据。",
            },
        ],
        case_citation_rules="正反观点引用的事件与声音均需对应素材编号 [n]，严禁虚构业内人士语录。",
        ending_action="用一句开放式反问收尾，鼓励读者在评论区分享自己站哪一边。",
        tone_style="犀利但有理据、逻辑严密，不情绪化站队",
        forbidden_words=["无脑", "智商税", "全完了", "彻底凉了"],
        case_preferences="优先引用一线创作者公开复盘、社区高赞讨论与行业调研结论",
        extraction_rationale="预置核心骨架 ④：用于行业争议话题，拉动评论互动与 IP 观点辨识度。",
    )

    tpl_draft_pending = Template(
        name="高赞爆文反常识提炼模板（待验证）",
        category=TemplateCategory.DEEP_DIVE.value,
        target_ip=ip_name,
        status=TemplateStatus.DRAFT_PENDING.value,
        title_formulas=[
            "实话实说：90% 的人用【对象】都用反了，正确姿势其实只有【数字】步",
            "为什么越折腾【主题】越没产出？拆完 3 篇高赞文我发现了共同规律",
        ],
        opening_hook={
            "hook_type": "反常识断言 + 数据/案例证伪",
            "writing_instruction": "第 1 句直接推翻常见直觉，第 2 句用素材里的真实对比把悬念坐实。",
            "suggested_words": 130,
        },
        argument_slots=[
            {
                "slot_name": "一、反直觉现象：为什么努力反而低效",
                "progression_logic": "放大读者共鸣的投入产出倒挂问题",
                "writing_guidance": "引用素材中的对比案例 [1]，控制在 300 字内。",
            },
            {
                "slot_name": "二、底层解法：把不确定环节标准化",
                "progression_logic": "从偶发灵感切换到结构资产沉淀",
                "writing_guidance": "拆出 2-3 个可验证检查点，并标明素材出处 [2]。",
            },
        ],
        case_citation_rules="严禁空喊口号，每个反转论断必须配 1 条可点击核验的原始素材 [n]。",
        ending_action="提醒读者对照自检，并邀请留言交流卡点。",
        tone_style="直击要害、去水话、短句密集",
        forbidden_words=["颠覆", "炸裂", "震惊", "速看"],
        case_preferences="优先采用自身已发布高赞实战复盘与一线效率案例",
        extraction_rationale=(
            "由 2 篇同类型高赞方法论爆文反向拆解生成：已剥离原文具体工具名与人物案例，"
            "提取出「反常识开头 + 2 段式对比拆解」骨架。当前为草稿待验证状态，建议先选 1 条历史话题试写预览。"
        ),
    )

    db.add_all([tpl_quick, tpl_deep, tpl_review, tpl_clash, tpl_draft_pending])
    db.flush()

    # 2. Seed 6 Sources (5 RSS + 1 Manual channel)
    src_jiqizhixin = Source(
        name="机器之心 RSS",
        source_type=SourceType.RSS.value,
        url="https://www.jiqizhixin.com/rss",
        fetch_interval_minutes=180,
        tags=["AI", "大模型", "产业观察"],
        ip_topic=ip_name,
        weight=9,
        is_active=True,
        last_fetched_at=now - timedelta(hours=1),
    )
    src_hn = Source(
        name="Hacker News AI 精选",
        source_type=SourceType.RSS.value,
        url="https://hnrss.org/newest?q=AI+Agent",
        fetch_interval_minutes=240,
        tags=["AI", "Agent", "开源"],
        ip_topic=ip_name,
        weight=8,
        is_active=True,
        last_fetched_at=now - timedelta(hours=2),
    )
    src_ruanyf = Source(
        name="阮一峰科技爱好者周刊",
        source_type=SourceType.RSS.value,
        url="https://www.ruanyifeng.com/blog/atom.xml",
        fetch_interval_minutes=720,
        tags=["效率工具", "开源", "工作流"],
        ip_topic=ip_name,
        weight=8,
        is_active=True,
        last_fetched_at=now - timedelta(hours=3),
    )
    src_github = Source(
        name="GitHub Trending AI 开源雷达",
        source_type=SourceType.RSS.value,
        url="https://mshibanami.github.io/GitHubTrendingRSS/daily/python.xml",
        fetch_interval_minutes=360,
        tags=["开源", "Agent", "效率工具"],
        ip_topic=ip_name,
        weight=7,
        is_active=True,
        last_fetched_at=now - timedelta(hours=2),
    )
    src_manual = Source(
        name="公众号与邮件手动补料通道",
        source_type=SourceType.MANUAL.value,
        url="",
        fetch_interval_minutes=1440,
        tags=["手动录入", "工作流", "实战案例"],
        ip_topic=ip_name,
        weight=8,
        is_active=True,
        last_fetched_at=now - timedelta(hours=4),
    )

    db.add_all([src_jiqizhixin, src_hn, src_ruanyf, src_github, src_manual])
    db.flush()

    # Keep the original five inserts above stable so their database IDs remain 1..5.
    src_aihot = _new_aihot_source(ip_topic=ip_name)
    db.add(src_aihot)
    db.flush()

    # 3. Seed 8 rich, grounded Chinese Materials
    raw_materials_data = [
        {
            "source": src_jiqizhixin,
            "title": "多智能体工作流走向工程化：头部团队如何用固定节点替代自由对话 Agent",
            "url": "https://example.com/articles/multi-agent-workflow-engineering",
            "summary": "越来越多团队放弃完全开放式对话 Agent，转而采用「采集-聚类-结构化模板-人工精修」的确定性流水线，产稿稳定性显著提升。",
            "content": (
                "最新一线工程实践显示，纯自由探索型 Agent 在日更内容生产与研发交付中往往面临输出漂移与幻觉成本高的问题。"
                "多家内容与效率团队开始将流程拆分为固定节点：上游负责 RSS 采集与去重，中游做聚合打分与选题筛选，下游严格绑定结构化模板生成初稿，并强制每条事实附带原文出处。\n"
                "团队反馈称，把自由提示词改造成「模板负责结构、素材负责事实」的半自动流水线后，单篇长文的人工精修时间从 2 小时压缩至 25 分钟左右，且每周稳定输出 5 篇以上的达标率大幅提高。"
            ),
            "tags": ["AI", "Agent", "工作流"],
            "hours_ago": 3,
            "is_manual": False,
        },
        {
            "source": src_hn,
            "title": "Show HN: 为什么我们把 Prompt 拆成「结构骨架」与「风格约束」两层资产",
            "url": "https://example.com/articles/prompt-skeleton-style-separation",
            "summary": "开发者分享将爆款写作结构与账号语气解耦的实践，避免直接抄袭原博主口癖，同时支持多篇样文求同存异。",
            "content": (
                "在 Hacker News 的高赞讨论中，一位独立创作者总结了 AI 写稿同质化的根源：把具体案例、口头禅和文章结构混写进同一段 Prompt。\n"
                "他们采用「骨皮分离」设计：先从 2–3 篇同类型标杆文章中剥离具体人名、产品名和单次事件，只留下标题公式、开头钩子与 3 个递进论点位；再单独维护一套绑定自身 IP 的语气风格与禁用词表。"
                "在正式上线前，先拿 1 条历史话题试写大纲与开头，确认不跑偏后再启用，极大降低了生成内容「AI 味过重」的问题。"
            ),
            "tags": ["AI", "工作流", "Agent"],
            "hours_ago": 4,
            "is_manual": False,
        },
        {
            "source": src_manual,
            "title": "公众号团队内部复盘：日更 5 篇的瓶颈从来不是文笔，而是每天早上不知道写什么",
            "url": "https://example.com/articles/daily-editorial-bottleneck-review",
            "summary": "通过每日固定 3–5 条简报清单与人工插队旁路，内容负责人将每天找选题的耗时从 90 分钟降到 15 分钟。",
            "content": (
                "根据某 AI 垂直号近 8 周的运营复盘，真正拖垮日更节奏的环节排第一的是「选题焦虑」，而非行文速度。"
                "在引入每日聚合简报后，编辑每天早上只需面对 3–5 条按热度、时效与 IP 相关度排好序的候选话题，快速完成标星、忽略或合并，遇到突发热点则直接通过手动贴链接插队写稿。\n"
                "此外，团队取消了复杂的阅读量折线看板，只保留发布链接回填与「好/一般/差」轻量自评，每周集中淘汰表现差的模板，并把自身高赞文章反哺回模板库。"
            ),
            "tags": ["工作流", "实战案例", "效率工具"],
            "hours_ago": 5,
            "is_manual": True,
        },
        {
            "source": src_github,
            "title": "开源 MCP 工具链迎来爆发：本地知识库与飞书/Notion 双向连接器实测汇总",
            "url": "https://example.com/articles/mcp-toolchain-open-source-review",
            "summary": "一周内新增 40+ 轻量 MCP Server，开发者可在 10 分钟内把本地 Markdown、RSS 源与常用办公文档接入统一工作台。",
            "content": (
                "本周 GitHub Trending Python 榜出现多个面向个人创作者的开源 MCP（Model Context Protocol）连接器，覆盖 RSS 抓取、本地 SQLite 检索与 Markdown 导出。\n"
                "实测表明，借助标准协议接入后，模型可以直接读取结构化原始素材并返回精确引用索引，无需反复复制粘贴长文；但目前部分社区插件在鉴权配置与错误提示上仍不够友好，更适合具备基础命令行经验的效率用户优先尝鲜。"
            ),
            "tags": ["开源", "效率工具", "Agent"],
            "hours_ago": 6,
            "is_manual": False,
        },
        {
            "source": src_ruanyf,
            "title": "科技爱好者周刊精选：纯标准库 RSS 解析与轻量本地 SQLite 架构为何重新流行",
            "url": "https://example.com/articles/sqlite-local-first-rss-tools",
            "summary": "越来越多个人中台回归「零重型依赖 + 本地 SQLite + OpenAI 兼容接口」架构，启动快、易备份、团队协作零环境摩擦。",
            "content": (
                "在最新一期技术周刊中，作者观察到一个明显回潮：中小团队搭建内部效率中台时，不再动辄引入复杂消息队列和分布式数据库，而是用 Python FastAPI + SQLite + 轻量前端在几分钟内拉起完整闭环。\n"
                "尤其在 Python 3.13/3.14 环境下，绕开老旧第三方 RSS 库、直接用 httpx 加标准库 xml.etree.ElementTree 完成抓取与 URL 哈希去重，既避免了依赖冲突，也让 CI 构建稳定可靠。"
            ),
            "tags": ["效率工具", "开源", "工作流"],
            "hours_ago": 8,
            "is_manual": False,
        },
        {
            "source": src_jiqizhixin,
            "title": "多家模型厂商同步下调轻量推理 API 价格，长上下文批处理成本再降 50%",
            "url": "https://example.com/articles/lightweight-reasoning-api-price-drop",
            "summary": "新一轮价格调整后，对 48 小时百条行业素材做每日自动聚类与结构化草稿生成的单日 API 成本已降至不足 1 元。",
            "content": (
                "本周多家主流大模型 API 提供商宣布下调轻量推理与 JSON 结构化输出接口价格，批处理与长上下文调用成本降幅达 40%–55%。\n"
                "对于高频调用模型的图文生产中台而言，这意味着每日定时聚类、多版本标题生成与模板试写预览的边际成本几乎可以忽略不计，个人创作者也能低门槛运行全天候信息监测与初稿辅助流水线。"
            ),
            "tags": ["AI", "大模型", "快讯"],
            "hours_ago": 2,
            "is_manual": False,
        },
        {
            "source": src_hn,
            "title": "Structured Outputs 成为内容应用标配：JSON Schema 约束如何消除下游解析故障",
            "url": "https://example.com/articles/structured-outputs-json-reliability",
            "summary": "实测对比显示，强制 JSON 输出与清晰字段定义可让 AI 生成的标题、大纲与引用清单直接入库，大幅减少人工清洗。",
            "content": (
                "来自一线应用开发者的基准测试表明，在启用 JSON 模式并明确字段契约后，AI 输出结构化选题简报与引用列表的解析成功率超过 99%。"
                "结合本地 Mock 降级策略，团队成员在无 API Key 的本地开发与 CI 测试阶段也能无缝联调完整业务流，仅在生产环境切换为真实模型即可。"
            ),
            "tags": ["大模型", "AI", "工作流"],
            "hours_ago": 5,
            "is_manual": False,
        },
        {
            "source": src_manual,
            "title": "AI 辅助写作真的让公众号越来越像流水线吗？来自 20 位创作者的两极反馈",
            "url": "https://example.com/articles/ai-writing-homogenization-debate",
            "summary": "支持者称 AI 帮他们守住日更底线，反对者认为泛滥的「总分总」八股文正在劝退老读者，核心分歧在于是否注入个人视角与真实素材。",
            "content": (
                "在一场针对 20 位科技与效率类公众号作者的访谈中，双方对 AI 辅助写作呈现明显分歧。\n"
                "正方创作者表示，没有 AI 帮做素材整理和初稿搭建，个人根本无法兼顾本职工作与每周 5 篇的更新节奏；"
                "反方读者与主编则直言，直接让模型凭空生成观点的文章充斥着「颠覆」「赋能」等套话，缺乏一手案例与真实立场。\n"
                "多位高赞作者指出，破局点不是放弃 AI，而是把 AI 严格限制在「按验证过的骨架整合真实素材」，同时强制自己在生成前写下一句个人观点，再花 20–30 分钟精修打磨。"
            ),
            "tags": ["AI", "效率工具", "实战案例"],
            "hours_ago": 7,
            "is_manual": True,
        },
    ]

    materials: list[Material] = []
    for item in raw_materials_data:
        pub_time = now - timedelta(hours=int(item["hours_ago"]))
        mat = Material(
            source_id=item["source"].id,
            title=item["title"],
            url=item["url"],
            summary=item["summary"],
            content=item["content"],
            source_name=item["source"].name,
            tags=list(item["tags"]),
            published_at=pub_time,
            fetched_at=pub_time + timedelta(minutes=15),
            url_hash=_hash_url(item["url"]),
            title_fingerprint=_title_fingerprint(item["title"]),
            is_manual=bool(item["is_manual"]),
        )
        materials.append(mat)

    db.add_all(materials)
    db.flush()

    # 4. Seed 4 TopicBriefing cards for today + TopicMaterialLinks (2-3 materials each)
    topic_1 = TopicBriefing(
        title="从自由 Agent 到固定图文流水线：为什么「骨皮分离」正在取代万能 Prompt",
        one_line_summary="综合 3 份一线实践与复盘，团队正用「素材去重 + 结构骨架 + IP 风格约束」替代自由生成，将精修耗时压至 25 分钟。",
        why_worth_writing="精准命中本 IP「AI 工作流 + 效率实战」核心受众，有真实耗时对比与可复用架构，极易引发收藏转发。",
        source_count=3,
        heat_score=93,
        timeliness_score=91,
        relevance_score=96,
        recommended_template_id=tpl_deep.id,
        status=TopicStatus.STARRED.value,
        is_manual=False,
        merged_from_ids=[],
        briefing_date=today,
    )
    topic_2 = TopicBriefing(
        title="轻量 MCP 连接器 + 本地 SQLite 架构回潮：个人效率中台 30 分钟上手实测",
        one_line_summary="GitHub 开源生态涌现多款轻量 MCP 与零重型依赖工具，适合创作者快速打通 RSS、知识库与写稿工作台。",
        why_worth_writing="工具实测类选题自带强实操价值，结合开源生态热点给出明确人群避坑建议，读者转化高。",
        source_count=2,
        heat_score=86,
        timeliness_score=88,
        relevance_score=90,
        recommended_template_id=tpl_review.id,
        status=TopicStatus.SELECTED.value,
        is_manual=False,
        merged_from_ids=[],
        briefing_date=today,
    )
    topic_3 = TopicBriefing(
        title="轻量推理 API 再降价 50% + 结构化 JSON 标配化：个人日更中台成本跌破 1 元/天",
        one_line_summary="模型价格下探叠加结构化输出成熟，每日百条素材聚类与多版本初稿生成进入极低成本区间。",
        why_worth_writing="强时效行业快讯，适合用「快讯速评」模板在 30 分钟内快速抢占当日讨论窗口。",
        source_count=2,
        heat_score=89,
        timeliness_score=95,
        relevance_score=85,
        recommended_template_id=tpl_quick.id,
        status=TopicStatus.PENDING.value,
        is_manual=False,
        merged_from_ids=[],
        briefing_date=today,
    )
    topic_4 = TopicBriefing(
        title="AI 写作到底是在帮创作者守住日更，还是在批量制造同质化八股文？",
        one_line_summary="20 位科技创作者反馈两极分化，核心分水岭在于是否坚持「真实素材溯源 + 一句话个人观点」。",
        why_worth_writing="高讨论度行业争议话题，适合用「观点对垒」模板引爆评论区互动并强化账号独立立场。",
        source_count=2,
        heat_score=82,
        timeliness_score=84,
        relevance_score=88,
        recommended_template_id=tpl_clash.id,
        status=TopicStatus.DRAFTED.value,
        is_manual=False,
        merged_from_ids=[],
        briefing_date=today,
    )

    db.add_all([topic_1, topic_2, topic_3, topic_4])
    db.flush()

    topic_links = [
        # Topic 1 -> materials 0, 1, 2
        TopicMaterialLink(topic_id=topic_1.id, material_id=materials[0].id),
        TopicMaterialLink(topic_id=topic_1.id, material_id=materials[1].id),
        TopicMaterialLink(topic_id=topic_1.id, material_id=materials[2].id),
        # Topic 2 -> materials 3, 4
        TopicMaterialLink(topic_id=topic_2.id, material_id=materials[3].id),
        TopicMaterialLink(topic_id=topic_2.id, material_id=materials[4].id),
        # Topic 3 -> materials 5, 6
        TopicMaterialLink(topic_id=topic_3.id, material_id=materials[5].id),
        TopicMaterialLink(topic_id=topic_3.id, material_id=materials[6].id),
        # Topic 4 -> materials 7, 1
        TopicMaterialLink(topic_id=topic_4.id, material_id=materials[7].id),
        TopicMaterialLink(topic_id=topic_4.id, material_id=materials[1].id),
    ]
    db.add_all(topic_links)
    db.flush()

    # 5. Seed Articles covering draft, in_review, ready, and 2 published (good + poor)
    def _cite(idx: int, mat: Material) -> dict[str, object]:
        return {
            "ref_index": idx,
            "material_id": mat.id,
            "title": mat.title,
            "url": mat.url,
            "source_name": mat.source_name,
            "snippet": mat.summary,
        }

    art_draft = Article(
        topic_id=topic_1.id,
        template_id=tpl_deep.id,
        title="拆透固定节点图文流水线：为什么别人提效 3 倍，你却越用越累？",
        title_options=[
            "拆透固定节点图文流水线：为什么别人提效 3 倍，你却越用越累？",
            "深度复盘骨皮分离写作法：把复杂 AI 写稿缩成 3 步的底层设计",
            "别再零散试错了！日更 5 篇可复用的图文工作流一次讲透",
        ],
        outline=[
            "开头（场景痛点共鸣 + 结果承诺）：直击日更选题与 AI 味痛点",
            "一、先破误区：为什么万能 Prompt 跑不出稳定日更",
            "二、核心骨架：用「模板负责结构 + 素材负责事实」拆解三段流水线",
            "三、边界与避坑：25 分钟人工精修该把关什么",
            "结尾收束与行动清单",
        ],
        content_markdown=(
            "# 拆透固定节点图文流水线：为什么别人提效 3 倍，你却越用越累？\n\n"
            "很多创作者上手大模型后都有同一个困惑：对话聊了半小时，产出的初稿却满屏套话，改起来比自己重写还累。"
            "一线团队最新工程实践给出了清晰答案——纯自由对话型 Agent 很容易输出漂移，真正稳产的团队都在转向固定节点流水线 [1]。\n\n"
            "## 一、先破误区：为什么万能 Prompt 跑不出稳定日更\n\n"
            "把案例、口癖和文章结构全塞进同一段提示词，往往会导致模型既学不像原博主，又频频编造事实 [2]。"
            "更致命的是，某垂直号近 8 周复盘发现，真正拖垮日更的其实是每天早上 90 分钟的「选题焦虑」 [3]。\n\n"
            "## 二、核心骨架：用「骨皮分离」搭出可复用三段流程\n\n"
            "成熟做法是先从 2–3 篇标杆文去内容化抽骨架，再绑定本 IP 的语气与禁用词 [2]；"
            "上游靠 RSS 抓取去重生成 3–5 条简报，下游严格按骨架整合真实素材并标注编号，把人工精修时间压到 25 分钟左右 [1][3]。\n\n"
            "## 三、边界与避坑：25 分钟人工精修该把关什么\n\n"
            "AI 只负责按骨架拼装已核验事实，上线前仍需人工补充一句独立观点，并逐条点击溯源核验关键数字 [1][3]。\n\n"
            "## 写在最后\n\n"
            "今天起可以先挑 1 篇自己写过的高赞文提炼结构骨架，明天试着跑通一次「简报 → 选模板 → 25 分钟精修」小闭环。"
        ),
        citations=[
            _cite(1, materials[0]),
            _cite(2, materials[1]),
            _cite(3, materials[2]),
        ],
        personal_viewpoint="稳定日更靠的不是更长的 Prompt，而是把结构资产和真实素材拆开管理。",
        status=ArticleStatus.DRAFT.value,
        publish_url="",
        self_rating=None,
        review_note="",
        generation_count=2,
    )

    art_review = Article(
        topic_id=topic_2.id,
        template_id=tpl_review.id,
        title="实测轻量 MCP + 本地 SQLite 工作台 30 分钟：它真能解决素材碎片化吗？",
        title_options=[
            "实测轻量 MCP + 本地 SQLite 工作台 30 分钟：它真能解决素材碎片化吗？",
            "把开源 MCP 工具链放进真实写稿流跑了一遍，这 2 个优缺点必须说透",
            "别急着冲！个人效率中台轻量架构上手：适合谁、不适合谁一文看清",
        ],
        outline=[
            "开头（先亮结论 + 交代测试场景）：直接给出是否推荐上手",
            "一、上手门槛与核心能力",
            "二、真实亮点 vs 明显短板",
            "三、选型建议：谁该立刻用、谁先观望",
        ],
        content_markdown=(
            "# 实测轻量 MCP + 本地 SQLite 工作台 30 分钟：它真能解决素材碎片化吗？\n\n"
            "先说结论：如果你每周都要从十几个信息源里挑选题、做整理，这套轻量 MCP + 本地 SQLite 方案值得立刻试试 [1][2]。\n\n"
            "## 一、上手门槛与核心能力\n\n"
            "近期开源社区一周新增 40 余个轻量 MCP 连接器，10 分钟即可把本地 Markdown 与 RSS 源接入工作台 [1]；"
            "配合 Python 标准库 XML 解析与 SQLite 本地持久化，免去了复杂中间件维护成本 [2]。\n\n"
            "## 二、真实亮点 vs 明显短板\n\n"
            "- **亮点**：模型可直接读取结构化素材并返回精确编号，避免反复复制粘贴 [1]。\n"
            "- **短板**：部分社区插件鉴权配置与错误提示仍不够友好，对非技术背景创作者存在一定门槛 [1]。\n\n"
            "## 三、选型建议\n\n"
            "熟悉基础命令行的效率创作者与小团队可直接落地；纯零基础用户建议先使用内置 RSS + 手动录入兜底的成套中台 [2]。"
        ),
        citations=[_cite(1, materials[3]), _cite(2, materials[4])],
        personal_viewpoint="轻量工具的价值在于 10 分钟跑通闭环，而不是堆砌看似高级的重型基础设施。",
        status=ArticleStatus.IN_REVIEW.value,
        publish_url="",
        self_rating=None,
        review_note="待二次核对文末实测步骤描述。",
        generation_count=1,
    )

    art_ready = Article(
        topic_id=topic_3.id,
        template_id=tpl_quick.id,
        title="刚刚！轻量推理 API 再降价 50%，背后最值得关注的 3 个实战信号",
        title_options=[
            "刚刚！轻量推理 API 再降价 50%，背后最值得关注的 3 个实战信号",
            "别只看热闹：模型降价之后，结构化 JSON 标配化才是关键分水岭",
            "3 分钟看懂本轮 API 降价潮：对个人内容中台意味着什么？",
        ],
        outline=[
            "开头（事实速报 + 反差定性）",
            "一、核心事实：成本与解析稳定性双拐点",
            "二、深层原因：为什么个人中台现在进入甜蜜期",
            "三、行动清单：本周可落地的 2 个微调",
        ],
        content_markdown=(
            "# 刚刚！轻量推理 API 再降价 50%，背后最值得关注的 3 个实战信号\n\n"
            "本周多家模型厂商同步下调轻量推理与长上下文批处理价格，降幅达到 40%–55% [1]。"
            "但对一线创作者来说，真正值得留意的不是省了几块钱，而是自动化素材聚类和试写验证彻底没有了成本顾虑 [1][2]。\n\n"
            "## 一、核心事实：成本与解析稳定性双拐点\n\n"
            "新价格下，每日对百条行业素材执行自动聚类与多版初稿生成的单日 API 成本已不足 1 元 [1]；"
            "与此同时，JSON Schema 约束使结构化输出解析成功率超过 99% [2]。\n\n"
            "## 二、行动清单\n\n"
            "建议立刻将信息源定时抓取与每日简报聚类跑起来，同时保留本地 Mock 模式方便团队协作联调 [2]。"
        ),
        citations=[_cite(1, materials[5]), _cite(2, materials[6])],
        personal_viewpoint="价格打穿地板后，决定内容中台上限的只剩你的结构模板和素材质量。",
        status=ArticleStatus.READY.value,
        publish_url="",
        self_rating=None,
        review_note="已校对完毕，排期明早 8:30 推送。",
        generation_count=1,
    )

    art_pub_good = Article(
        topic_id=topic_1.id,
        template_id=tpl_deep.id,
        title="深度复盘 AI 图文生产闭环：把单篇精修从 2 小时压到 25 分钟的 3 层设计",
        title_options=[
            "深度复盘 AI 图文生产闭环：把单篇精修从 2 小时压到 25 分钟的 3 层设计",
            "拆透高效公众号中台：为什么只保留 5 个核心页面反而周更更稳？",
            "别再被数据看板分心了！实测有效的周更 5 篇轻量闭环分享",
        ],
        outline=[
            "开头：先抛耗时对比与核心结论",
            "一、采集与简报分离：每天只做 15 分钟选题决策",
            "二、模板骨皮分离：让结构可复用、语气不撞车",
            "三、轻量周复盘：用发布链接与自评驱动模板淘汰",
        ],
        content_markdown=(
            "# 深度复盘 AI 图文生产闭环：把单篇精修从 2 小时压到 25 分钟的 3 层设计\n\n"
            "过去三个月我们帮多个垂直号重构写稿流程，发现真正让团队坚持周更 5 篇以上的秘密，"
            "不是堆了多少酷炫功能，而是把链路克制在「采集 → 简报 → 模板 → 工作台 → 轻量复盘」五步 [1][3]。\n\n"
            "## 一、采集与简报分离：每天只做 15 分钟选题决策\n\n"
            "上游自动完成 RSS 抓取与去重，中游每天只吐出 3–5 条按热度与相关度排序的简报，突发热点走手动插队旁路，"
            "选题耗时直接从 90 分钟降到 15 分钟 [3]。\n\n"
            "## 二、模板骨皮分离：结构抽自标杆，皮囊绑定本 IP\n\n"
            "通过多篇爆文求同存异剥离具体案例，再填入本账号语气与禁用词，彻底摆脱千篇一律的 AI 八股味 [2]。\n\n"
            "## 三、轻量周复盘：停用差模板，反哺好结构\n\n"
            "放弃沉重的数据看板，只记录发布链接和「好/一般/差」自评，每周把表现好的高赞结构沉淀回模板库 [3]。"
        ),
        citations=[
            _cite(1, materials[0]),
            _cite(2, materials[1]),
            _cite(3, materials[2]),
        ],
        personal_viewpoint="中台越克制，日更越稳定；把好文章再提炼回模板库才是复利起点。",
        status=ArticleStatus.PUBLISHED.value,
        publish_url="https://mp.weixin.qq.com/s/contentforge-demo-workflow-001",
        self_rating=SelfRating.GOOD.value,
        review_note="完读率与收藏率明显高于均值，开头痛点对比和 3 层拆解节奏极稳，建议送回模块 3「从爆款图文提炼」沉淀新变体。",
        generation_count=2,
        created_at=now - timedelta(days=2),
        updated_at=now - timedelta(days=1),
    )

    art_pub_poor = Article(
        topic_id=topic_4.id,
        template_id=tpl_clash.id,
        title="都在吵 AI 写作同质化，其实正反双方都漏看了最关键的一层",
        title_options=[
            "都在吵 AI 写作同质化，其实正反双方都漏看了最关键的一层",
            "关于 AI 辅助写作，为什么我不赞同「用 AI 就一定没灵魂」？",
            "AI 写稿引发激辩：素材溯源能力才是真正分水岭",
        ],
        outline=[
            "开头：正反声音冲突切入",
            "一、正方立场：守住日更底线的效率杠杆",
            "二、反方警钟：无素材空转带来的八股文泛滥",
            "三、第三视角：以事实溯源 + 个人观点破局",
        ],
        content_markdown=(
            "# 都在吵 AI 写作同质化，其实正反双方都漏看了最关键的一层\n\n"
            "围绕 AI 辅助写作，20 位一线创作者给出了截然相反的评价：一边视其为日更救星，另一边吐槽它正在制造大量流水线套话 [1]。\n\n"
            "## 一、正方立场：守住日更底线的效率杠杆\n\n"
            "兼职创作者普遍提到，如果没有 AI 辅助整理素材和搭建初稿，很难稳定维持每周 5 篇以上的更新节奏 [1]。\n\n"
            "## 二、反方警钟：无素材空转带来的八股文泛滥\n\n"
            "反方主编则指出，直接丢一句主题让模型自由发挥的文章缺少一手案例和真实立场，老读者一眼就能看穿 [1][2]。\n\n"
            "## 三、破局标准\n\n"
            "真正区分好坏的不是用没用 AI，而是有没有先锁定真实素材，并在生成前输入自己的一句话判断 [1][2]。"
        ),
        citations=[_cite(1, materials[7]), _cite(2, materials[1])],
        personal_viewpoint="问题不在 AI 本身，而在把 AI 当成凭空编造器而不是结构化助手。",
        status=ArticleStatus.PUBLISHED.value,
        publish_url="https://mp.weixin.qq.com/s/contentforge-demo-debate-002",
        self_rating=SelfRating.POOR.value,
        review_note="正反铺垫偏长导致中段跳出较高，本模板在当前受众中的打开与转发表现偏弱，建议去模块 3 评估是否切为停用或重构开头钩子。",
        generation_count=1,
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=2),
    )

    db.add_all([art_draft, art_review, art_ready, art_pub_good, art_pub_poor])
    db.flush()

    # Link the draft_pending extracted template back to the high-performing published article
    tpl_draft_pending.source_article_id = art_pub_good.id

    db.commit()
    return True
