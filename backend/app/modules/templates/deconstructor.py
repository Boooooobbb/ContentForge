"""WeChat/article structural parser, deterministic genre classifier, and deconstruction playbooks."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

import httpx

from app.core.config import settings
from app.core.responses import TemplateCategory, TemplateStatus
from app.modules.sources import web_extractor

MAX_DECONSTRUCT_MARKDOWN_CHARS = 16000

_BLOCK_TAGS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "section", "div"}
)
_VOID_TAGS = frozenset({"br", "hr", "img", "meta", "link", "input", "source", "wbr"})

_NOISE_RE = re.compile(
    r"^(?:[-—–\s]*完[-—–\s]*|END|内容编辑[丨|:：].*|内容审核[丨|:：].*|作者[丨|:：].*|"
    r"点击上方蓝字.*|长按二维码.*|阅读原文)$"
)
_STYLED_HEADING_RE = re.compile(
    r"^(?:(?:暴论|观点|判断|步骤|阶段|Part|Step)\s*[一二三四五六七八九十0-9]+[\.、:：\s].+|"
    r"[一二三四五六七八九十]+[、．.]\s*.+|0[1-9][\s.、:：]+.+|"
    r"(?:写在最后|结语|总结|前言)(?:[:：].*)?)$",
    re.IGNORECASE,
)
_BLOCKED_MARKERS = (
    "wappoc_appmsgcaptcha",
    "环境异常",
    "该内容已被发布者删除",
    "此内容因违规无法查看",
)
_BLOCKED_FALLBACK_MSG = (
    "触发微信验证或内容不可见，请复制原文正文后粘贴到下方拆解（不绕过验证）。"
)

_IMAGE_MD_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_HEADING_MD_RE = re.compile(r"^(#{1,4})\s+(.+)$")
_SUBHEADING_NUM_RE = re.compile(r"^\d+\.\d+\b")

# ---- 4 Distilled Genre Playbooks & Built-in Presets (de-contextualized, 0 brand names) ----

CATEGORY_DECONSTRUCT_PLAYBOOKS: dict[str, dict[str, Any]] = {
    TemplateCategory.OPINION_CLASH.value: {
        "category": TemplateCategory.OPINION_CLASH.value,
        "label": "观点文章",
        "archetype_name": "观点长文 · 多论点递进暴论骨架",
        "paradigm": "赛道窗口期定调 → 编号暴论递进（断言 + 生态案例 + 底层归因）→ 终局预判与互动收口",
        "signals": [
            "标题含「暴论/观点/终局/为什么/真相」或带数字大判断",
            "小标题多为完整断言句，或呈「暴论一、二……」编号立论",
            "每节按「反常识断言 → 可核验时间/产品锚点 → 底层归因」三拍展开",
        ],
        "pacing_guide": {
            "opening_strategy": "用时间线升温与入局玩家格局做 3–4 个短段定调，约 160 字，随后抛出一组核心判断",
            "paragraph_rhythm": "短段（1–3 句）高频换气，断言句独立成段制造阅读节奏差",
            "heading_style": "编号反常识断言句作小标题，一眼能看清立场锋芒",
            "ending_strategy": "用一句长期趋势金句收口，并附评论区互动或延伸福利钩子",
        },
        "title_formulas": [
            "关于【细分赛道】的【数字】大核心判断：别再只看表象",
            "都在冲【赛道】，决定终局的其实是这【数字】个反常识真相",
            "别被表象带偏：关于【争议话题】的真实分水岭在这里",
        ],
        "opening_hook": {
            "hook_type": "赛道时间线定调 + 玩家入局格局",
            "writing_instruction": (
                "用 3–4 个短段交代近期赛道节点与入局格局，迅速抛出反对主流共识的核心立场，再顺势引出下文编号判断。"
            ),
            "suggested_words": 160,
        },
        "argument_slots": [
            {
                "slot_name": "论点位 1：赛道成立性破题（回应是不是真趋势）",
                "progression_logic": "先破「伪需求/泡沫」质疑，确立讨论成立的前提",
                "writing_guidance": "用断言句作小标题，按「断言 → 可核验事实锚点 [1] → 底层原因」三拍展开。",
            },
            {
                "slot_name": "论点位 2：玩家分层与基因差异（谁更有胜算）",
                "progression_logic": "把笼统的市场玩家按基因与资源边界拆层对比",
                "writing_guidance": "对比不同阵营的核心优势与包袱，引用真实事件 [2] 作支撑，避免贴标签。",
            },
            {
                "slot_name": "论点位 3：体验张力与能力双刃剑（被忽视的代价）",
                "progression_logic": "揭示热潮背后的能力边界、信任成本或落地摩擦",
                "writing_guidance": "用具体反例或现实制约说明「为什么还没到全面爆发期」，体现克制判断。",
            },
            {
                "slot_name": "论点位 4：长期终局壁垒研判（决定胜负的真变量）",
                "progression_logic": "跳出短期同质化竞争，指出真正决定长期格局的壁垒",
                "writing_guidance": "收束至 1–2 个不可替代的长期要素，与开篇呼应。",
            },
        ],
        "case_citation_rules": "每个断言论点至少绑定 1 条可核验的时间节点、公开事件或数据锚点并标 [n]，严禁主观臆断。",
        "ending_action": "用一句趋势定调金句收口，并在文末抛出一个让读者站队的具体互动问题。",
        "tone_style": "立场鲜明但言之有据，断言句干脆利落，拒绝模棱两可的正确废话",
        "forbidden_words": ["震惊", "史诗级", "彻底杀死", "全网疯传"],
        "case_preferences": "优先引用行业时间线节点、阵营对比案例与有边界前提的产品变化",
    },
    TemplateCategory.QUICK_COMMENT.value: {
        "category": TemplateCategory.QUICK_COMMENT.value,
        "label": "快讯文章",
        "archetype_name": "快讯速评 · 官方通告演进骨架",
        "paradigm": "官方核心事实导语 → 演进脉络回顾 → 规则与权益影响 → 克制收尾",
        "signals": [
            "标题常含「快讯/官宣/落幕/正式升级」",
            "篇幅偏紧凑（通常 ≤ 1300 字），小标题较少或采用引导句",
            "结构聚焦官方通告事实、历史脉络回顾与用户迁移影响",
        ],
        "pacing_guide": {
            "opening_strategy": "新闻导语直出（时间 + 主体 + 动作 + 影响范围），零铺垫，约 80–120 字",
            "paragraph_rhythm": "1–2 句一短段，靠事实与列表条理快速推进，控制总篇幅精炼",
            "heading_style": "少用厚重三级大标题，多用简短引导句切分「演进回顾」与「影响条款」",
            "ending_strategy": "1–2 句克制祝福或定性收尾，不强行拔高或拉长篇幅",
        },
        "title_formulas": [
            "快讯丨【主体】迎来关键变动，将于【时间】升级为【新形态】",
            "刚刚！【主体】正式公布【核心动作】，这【数字】项迁移变化最关键",
        ],
        "opening_hook": {
            "hook_type": "新闻导语直出（时间+主体+动作+范围）",
            "writing_instruction": (
                "前 2 段不铺垫背景，直接写出「谁在何时宣布了什么动作、覆盖哪些终端或人群」，约 80–120 字。"
            ),
            "suggested_words": 100,
        },
        "argument_slots": [
            {
                "slot_name": "论点位 1：官方核心动作与影响范围",
                "progression_logic": "对齐基准事实，明确发布时间、调整对象与生效边界",
                "writing_guidance": "时间节点、版本号与范围 100% 源自官方公告并标 [1]，未披露处明确留白。",
            },
            {
                "slot_name": "论点位 2：历史演进脉络与战略动因",
                "progression_logic": "解释「为什么是现在」以及新旧阶段定位变化",
                "writing_guidance": "用简明阶段对照回顾 1.0 → 2.0 演进节点，只交代关键转折。",
            },
            {
                "slot_name": "论点位 3：用户影响与权益衔接清单",
                "progression_logic": "把官方通告落回读者最关心的账号、数据与权益迁移规则",
                "writing_guidance": "分条列出账号/积分/历史数据的衔接办法，每条 1–2 句清晰可读。",
            },
        ],
        "case_citation_rules": "时间节点、版本号与迁移规则 100% 来自关联公告素材并标注 [n]，未明确条款绝不脑补。",
        "ending_action": "用 1–2 句克制定性或简洁祝愿收束全文，不强行拉长篇幅。",
        "tone_style": "客观、利落、零情绪渲染，像高频可信赖的一手消息速报",
        "forbidden_words": ["震惊", "彻底凉了", "不转不是", "史诗级"],
        "case_preferences": "优先引用一手官方公告、明确生效日期与具体用户权益迁移条款",
    },
    TemplateCategory.TOOL_REVIEW.value: {
        "category": TemplateCategory.TOOL_REVIEW.value,
        "label": "工具实测",
        "archetype_name": "工具实测 · 端到端链路算账骨架",
        "paradigm": "真实痛点故事 → 一站式链路实测 → 核心功能矩阵 → 成本调度算账 → 分层选型与福利入口",
        "signals": [
            "标题含「实测/评测/体验/上手」",
            "正文围绕「跑通链路 / 功能矩阵 / 成本算账 / 值得试」等任务型小节展开",
            "强调输入 → 过程 → 产物的真实任务流程及价格、额度与适用人群取舍",
        ],
        "pacing_guide": {
            "opening_strategy": "用一个具体的业务卡点故事开篇（约 180 字），引出实测命题而不写官方说明书",
            "paragraph_rhythm": "按任务步骤交替推进「操作场景 → 实测表现 → 边界说明」，节奏务实紧凑",
            "heading_style": "采用「问句 / 任务目标式」小标题，读目录就能看清测试维度",
            "ending_strategy": "给出一句明确选型口诀，附试用/评估指引及评论区实操提问",
        },
        "title_formulas": [
            "【工具】深度实测：【核心定位】，真能跑通【关键痛点】吗？",
            "把【工具】放进真实项目测了一遍：从链路到算账全拆解",
            "别盲目跟风！【工具】真实上手：适合谁、卡点在哪一次说清",
        ],
        "opening_hook": {
            "hook_type": "真实从业者突发卡点故事",
            "writing_instruction": (
                "先写一线工作流中旧工具或旧流程突然卡壳的具体场景（约 180 字），再引出本次把工具放进真实任务的评测命题。"
            ),
            "suggested_words": 180,
        },
        "argument_slots": [
            {
                "slot_name": "论点位 1：端到端真实任务链路实测（输入→过程→产物）",
                "progression_logic": "不孤立罗列参数，而是用一条完整业务任务检验能否跑通闭环",
                "writing_guidance": "写清输入条件、关键执行步骤与实际输出产物，注明实测前提 [1]。",
            },
            {
                "slot_name": "论点位 2：核心功能矩阵与能力边界",
                "progression_logic": "从单点链路扩展到整体模块拼图，看清覆盖面与短板",
                "writing_guidance": "分条盘点主力模块能力，同时诚实交代目前不支持或仍需人工接管的环节。",
            },
            {
                "slot_name": "论点位 3：成本、性能与调度机制算账",
                "progression_logic": "从「能用」推进到「划不划算 / 规模化稳不稳」",
                "writing_guidance": "参数、计费标准或耗时对比必须严格来自素材 [n]，未测项绝不编造百分比。",
            },
            {
                "slot_name": "论点位 4：人群分层选型建议（谁该试、谁先观望）",
                "progression_logic": "给出可落地的采纳边界，帮读者节省试错成本",
                "writing_guidance": "按不同团队规模或角色给出「立刻可用 / 暂缓观望」的明确条件。",
            },
        ],
        "case_citation_rules": "工具参数、价格额度与实测结果必须源自关联素材并标 [n]；未测项留白不杜撰。",
        "ending_action": "给出一句选型口诀 + 试用/评估入口提示，并邀请评论区交流正在用的同类工具。",
        "tone_style": "像懂一线业务的工程师帮你做避坑内测：重真实链路与算账，不吹爆、不捧杀",
        "forbidden_words": ["最强王者", "吊打", "秒杀全场", "史诗级"],
        "case_preferences": "优先引用真实任务链路输入输出、耗时/费用算账数据与清晰能力边界",
    },
    TemplateCategory.DEEP_DIVE.value: {
        "category": TemplateCategory.DEEP_DIVE.value,
        "label": "技术科普",
        "archetype_name": "技术科普 · 源码架构分层图解骨架",
        "paradigm": "反直觉研究抛锚+设问 → 最小核心循环 → 由简到繁的分层方案图解 → 横向对比 → 结语选型",
        "signals": [
            "标题含「源码/图解/报告/原理/架构/拆解」",
            "二/三级标题层级分明，结构逐层递进",
            "常包含底层最小闭环、多方案演进图解或维度横向对比",
        ],
        "pacing_guide": {
            "opening_strategy": "通俗类比降低门槛 + 可核验的反直觉研究结论 + 核心设问牵引，约 160 字",
            "paragraph_rhythm": "按「痛点 → 机制 → 代价与取舍」分层拆解，技术概念配具体工程细节",
            "heading_style": "二、三级编号小标题层级清晰，形成可速览的知识地图",
            "ending_strategy": "呼应开篇设问提炼工程原则，并附原始报告或开源仓库延伸阅读线索",
        },
        "title_formulas": [
            "【权威来源】最新拆解！超详细【技术主题】架构图解",
            "为什么同款底座效果差出这么多？一文看透【核心机制】底层设计",
            "从最小循环到生产架构：【技术主题】演进图谱与取舍一次讲清",
        ],
        "opening_hook": {
            "hook_type": "通俗类比 + 反直觉研究结论 + 核心设问",
            "writing_instruction": (
                "先用一个日常类比降低技术门槛，紧接着抛出可核验的反直觉结论或差距数据，再用一个设问把读者带入机制拆解（约 160 字）。"
            ),
            "suggested_words": 160,
        },
        "argument_slots": [
            {
                "slot_name": "论点位 1：最小原型与核心循环（建立心智模型）",
                "progression_logic": "先把复杂系统压缩成最小可运行闭环，统一读者认知底座",
                "writing_guidance": "用 3–4 步讲透核心输入、决策、工具/执行循环 [1]，避免一上来堆砌术语。",
            },
            {
                "slot_name": "论点位 2：由简到繁的分层架构演进（痛点→机制→代价）",
                "progression_logic": "逐层展示为什么需要更复杂架构，以及每升一级换来的收益与新成本",
                "writing_guidance": "每一进阶模式固定交代「旧方案卡点 → 新机制如何解 → 新增代价与复杂度」。",
            },
            {
                "slot_name": "论点位 3：关键维度横向对比与边界限定",
                "progression_logic": "将多条技术路线放到同一组工程维度下横向对齐",
                "writing_guidance": "对比必须限定场景前提并标 [n]，绝不脱离素材杜撰基准跑分。",
            },
            {
                "slot_name": "论点位 4：工程原则提炼与选型路线",
                "progression_logic": "从源码或架构机制收敛为团队可直接套用的落地准则",
                "writing_guidance": "提炼 2–3 条可检验的架构原则，并指明不同复杂度下的选型起点。",
            },
        ],
        "case_citation_rules": "所有研究结论、源码机制与对比前提均须对应素材编号 [n]，严禁编造基准百分比。",
        "ending_action": "呼应开头设问给出收束结论，并提示延伸阅读原始报告或仓库线索。",
        "tone_style": "沉稳、通透、由浅入深，善用类比与层级结构把复杂原理讲到一看就懂",
        "forbidden_words": ["颠覆一切", "彻底终结", "无脑抄作业", "史诗级"],
        "case_preferences": "优先引用官方文档、源码核心循环、架构分层图解与带前提条件的方案对比",
    },
}


def build_builtin_deconstruct_presets() -> list[dict[str, Any]]:
    """Return the 4 ready-to-seed preset templates derived from the genre playbooks."""
    presets: list[dict[str, Any]] = []
    for cat in (
        TemplateCategory.QUICK_COMMENT.value,
        TemplateCategory.DEEP_DIVE.value,
        TemplateCategory.TOOL_REVIEW.value,
        TemplateCategory.OPINION_CLASH.value,
    ):
        pb = CATEGORY_DECONSTRUCT_PLAYBOOKS[cat]
        presets.append(
            {
                "name": pb["archetype_name"],
                "category": pb["category"],
                "target_ip": settings.DEFAULT_IP_NAME,
                "status": TemplateStatus.ACTIVE.value,
                "title_formulas": list(pb["title_formulas"]),
                "opening_hook": dict(pb["opening_hook"]),
                "argument_slots": [dict(slot) for slot in pb["argument_slots"]],
                "case_citation_rules": pb["case_citation_rules"],
                "ending_action": pb["ending_action"],
                "tone_style": pb["tone_style"],
                "forbidden_words": list(pb["forbidden_words"]),
                "case_preferences": pb["case_preferences"],
                "extraction_rationale": (
                    f"内置体裁范式（{pb['label']}）：{pb['paradigm']}。"
                    f"核心特征：{'；'.join(pb['signals'])}。"
                ),
                "source_article_id": None,
            }
        )
    return presets


def get_deconstruct_playbook(category: str) -> dict[str, Any]:
    """Return playbook matching category, defaulting safely to deep_dive."""
    return CATEGORY_DECONSTRUCT_PLAYBOOKS.get(
        category,
        CATEGORY_DECONSTRUCT_PLAYBOOKS[TemplateCategory.DEEP_DIVE.value],
    )


class _WeChatStructureParser(HTMLParser):
    """Stdlib HTML parser capturing #js_content structure, headings, images, and code blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.js_depth = 0
        self.bold = 0
        self.hstack: list[int] = []
        self.name_depth = 0
        self.name_chunks: list[str] = []
        self.cur: list[str] = []
        self.tag = "p"
        self.lvl = 0
        self.allbold = True
        self.hasbold = False
        self.blocks: list[tuple[str, str, int, bool]] = []
        self.imgs = 0
        self.code = 0
        self.pre_depth = 0

    def flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.cur)).strip()
        is_all_bold = self.hasbold and self.allbold
        self.cur = []
        self.allbold = True
        self.hasbold = False
        if self.js_depth > 0 and len(text) >= 2:
            self.blocks.append((self.tag, text, self.lvl, is_all_bold))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        if lower in ("script", "style", "svg", "noscript"):
            self.flush()
            self.skip += 1
            return
        if self.skip > 0:
            return

        elem_id = attr_map.get("id", "")
        if elem_id == "js_name":
            self.name_depth = 1
        elif self.name_depth > 0 and lower not in _VOID_TAGS:
            self.name_depth += 1

        if elem_id == "js_content":
            self.flush()
            self.js_depth = 1
        elif self.js_depth > 0 and lower not in _VOID_TAGS:
            self.js_depth += 1

        if self.js_depth <= 0:
            return

        if lower == "img":
            self.imgs += 1
        if lower == "pre":
            self.pre_depth += 1
            self.code += 1
        elif lower == "code" and self.pre_depth == 0:
            self.code += 1
        if lower in ("strong", "b"):
            self.bold += 1
        if lower in ("h1", "h2", "h3", "h4"):
            self.hstack.append(int(lower[1]))
        if lower in _BLOCK_TAGS:
            self.flush()
            self.tag = lower
            self.lvl = self.hstack[-1] if self.hstack else 0

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in ("script", "style", "svg", "noscript"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip > 0:
            return

        if self.name_depth > 0 and lower not in _VOID_TAGS:
            self.name_depth -= 1

        if self.js_depth <= 0:
            return

        if lower == "pre":
            self.pre_depth = max(0, self.pre_depth - 1)
        if lower in ("strong", "b"):
            self.bold = max(0, self.bold - 1)
        if lower in _BLOCK_TAGS:
            self.flush()
        if lower in ("h1", "h2", "h3", "h4") and self.hstack:
            self.hstack.pop()
        if lower not in _VOID_TAGS:
            self.js_depth = max(0, self.js_depth - 1)

    def handle_data(self, data: str) -> None:
        if self.skip > 0 or not data:
            return
        if self.name_depth > 0:
            self.name_chunks.append(data)
        if self.js_depth <= 0:
            return
        if data.strip():
            if self.bold > 0:
                self.hasbold = True
            else:
                self.allbold = False
        self.cur.append(data)


def _extract_js_var(src: str, name: str) -> str:
    extracted = web_extractor._extract_wechat_js_var(src, name)
    if extracted:
        return extracted
    match = re.search(rf"\b(?:var\s+)?{name}\s*=\s*['\"]?(\d{{10}})['\"]?", src)
    return match.group(1) if match else ""


def _is_styled_or_bold_heading(text: str, *, all_bold: bool = False) -> bool:
    if 4 <= len(text) <= 60 and _STYLED_HEADING_RE.match(text):
        return True
    return bool(
        all_bold
        and len(text) <= 36
        and not text.endswith(("。", "！", "；"))
        and re.search(r"[:：？?]|^\d+[.、\s]", text)
    )


def analyze_pasted_markdown(
    content: str,
    *,
    title: str = "",
    url: str = "",
    author: str = "",
    publish_date: str | None = None,
    image_count_override: int | None = None,
    code_count_override: int | None = None,
) -> dict[str, Any]:
    """Analyze manually pasted Markdown or plain text into structural article telemetry."""
    raw_lines = (content or "").replace("\r\n", "\n").splitlines()
    resolved_title = (title or "").strip()

    paras: list[str] = []
    heads: list[dict[str, Any]] = []
    md_lines: list[str] = []
    code_blocks = 0
    in_fence = False
    img_count = len(_IMAGE_MD_RE.findall(content or ""))

    for idx, raw_line in enumerate(raw_lines):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("```"):
            if not in_fence:
                code_blocks += 1
            in_fence = not in_fence
            md_lines.append(stripped)
            continue
        if in_fence:
            md_lines.append(raw_line.rstrip())
            continue

        heading_match = _HEADING_MD_RE.match(stripped)
        if heading_match:
            hashes, text_body = heading_match.group(1), heading_match.group(2).strip()
            level = len(hashes)
            if level == 1 and not resolved_title and idx <= 2:
                resolved_title = text_body[:300]
                continue
            if not _NOISE_RE.match(text_body):
                norm_lvl = max(2, min(4, level))
                heads.append({"level": norm_lvl, "text": text_body[:120]})
                md_lines.append(f"{'#' * norm_lvl} {text_body}")
                paras.append(text_body)
            continue

        clean_text = re.sub(r"\s+", " ", stripped).strip()
        if _NOISE_RE.match(clean_text):
            continue
        if (
            idx == 0
            and not resolved_title
            and 4 <= len(clean_text) <= 80
            and not clean_text.endswith(("。", "！", "；"))
        ):
            resolved_title = clean_text[:300]
            continue

        if _is_styled_or_bold_heading(clean_text):
            heads.append({"level": 2, "text": clean_text[:120]})
            md_lines.append(f"## {clean_text}")
        else:
            md_lines.append(clean_text)
        paras.append(clean_text)

    resolved_title = resolved_title or (paras[0][:60] if paras else "未命名样文")
    markdown_body = "\n\n".join(md_lines).strip()[:MAX_DECONSTRUCT_MARKDOWN_CHARS]
    if not paras and content.strip():
        paras = [content.strip()]

    return {
        "success": True,
        "blocked": False,
        "url": url,
        "title": resolved_title,
        "author": author,
        "publish_date": publish_date,
        "word_count": sum(len(p) for p in paras),
        "paragraph_count": len(paras),
        "heading_count": len(heads),
        "image_count": image_count_override if image_count_override is not None else img_count,
        "code_block_count": (
            code_count_override if code_count_override is not None else code_blocks
        ),
        "headings": heads,
        "opening": " ".join(paras[:3])[:260],
        "ending": " ".join(paras[-3:])[:260],
        "content_markdown": markdown_body,
    }


def parse_wechat_structure_html(raw_html: str, url: str) -> dict[str, Any]:
    """Parse WeChat mp.weixin.qq.com HTML (or fallback generic article HTML) for deconstruction."""
    src = raw_html or ""
    is_wechat_url = "mp.weixin.qq.com" in (url or "").lower()
    has_js_content = 'id="js_content"' in src or "id='js_content'" in src

    if has_js_content:
        parser = _WeChatStructureParser()
        parser.feed(src)
        parser.close()
        parser.flush()

        blocks = [blk for blk in parser.blocks if not _NOISE_RE.match(blk[1])]
        if not blocks and any(marker in src for marker in _BLOCKED_MARKERS):
            return {
                "success": False,
                "blocked": True,
                "url": url,
                "error": _BLOCKED_FALLBACK_MSG,
            }

        heads: list[dict[str, Any]] = []
        md: list[str] = []
        for _tag, text, lvl, all_bold in blocks:
            if lvl > 0 or _is_styled_or_bold_heading(text, all_bold=all_bold):
                lv = max(2, min(4, lvl or 2))
                heads.append({"level": lv, "text": text[:120]})
                md.append(f"{'#' * lv} {text}")
            else:
                md.append(text)

        ct = _extract_js_var(src, "ct")
        publish_date = (
            datetime.fromtimestamp(int(ct), tz=UTC).strftime("%Y-%m-%d")
            if ct.isdigit()
            else None
        )
        paras = [blk[1] for blk in blocks]
        title = _extract_js_var(src, "msg_title") or (paras[0][:60] if paras else "公众号文章")
        author = re.sub(r"\s+", " ", "".join(parser.name_chunks)).strip() or _extract_js_var(
            src, "nickname"
        )
        return {
            "success": True,
            "blocked": False,
            "url": url,
            "title": html.unescape(title).strip()[:300],
            "author": html.unescape(author).strip()[:200],
            "publish_date": publish_date,
            "word_count": sum(len(p) for p in paras),
            "paragraph_count": len(paras),
            "heading_count": len(heads),
            "image_count": parser.imgs,
            "code_block_count": parser.code,
            "headings": heads,
            "opening": " ".join(paras[:3])[:260],
            "ending": " ".join(paras[-3:])[:260],
            "content_markdown": "\n\n".join(md)[:MAX_DECONSTRUCT_MARKDOWN_CHARS],
        }

    if any(marker in src for marker in _BLOCKED_MARKERS) or is_wechat_url:
        return {
            "success": False,
            "blocked": True,
            "url": url,
            "error": _BLOCKED_FALLBACK_MSG,
        }

    # Non-WeChat fallback: use hardened generic web extractor and analyze markdown structure
    parsed_web = web_extractor.parse_webpage_html(src, url)
    if not parsed_web.get("success"):
        return {
            "success": False,
            "blocked": True,
            "url": url,
            "error": str(parsed_web.get("error") or _BLOCKED_FALLBACK_MSG),
        }

    analyzed = analyze_pasted_markdown(
        str(parsed_web.get("content") or ""),
        title=str(parsed_web.get("title") or ""),
        url=url,
        author=str(parsed_web.get("source_name") or ""),
        image_count_override=src.lower().count("<img"),
        code_count_override=src.lower().count("<pre"),
    )
    return analyzed


async def fetch_article_for_deconstruct(url: str) -> dict[str, Any]:
    """Fetch an external article URL safely (SSRF-guarded) without bypassing captchas."""
    cleaned_url = (url or "").strip()
    ok_url, reason = web_extractor.validate_outbound_url(cleaned_url, resolve_dns=False)
    if not ok_url:
        return {
            "success": False,
            "blocked": False,
            "url": cleaned_url,
            "error": reason,
        }

    try:
        final_url, _content_type, body_text, _meta = await web_extractor._safe_http_get(
            cleaned_url,
            accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        )
    except ValueError as exc:
        return {
            "success": False,
            "blocked": False,
            "url": cleaned_url,
            "error": str(exc),
        }
    except httpx.HTTPError as exc:
        return {
            "success": False,
            "blocked": True,
            "url": cleaned_url,
            "error": f"抓取文章失败（{exc}），请复制原文正文后粘贴到下方拆解。",
        }

    return parse_wechat_structure_html(body_text, final_url)


def classify_article_genre(article_info: dict[str, Any]) -> dict[str, Any]:
    """Deterministically score the 4 genres based on SKILL.md structural signals."""
    title = str(article_info.get("title") or "")
    content = str(article_info.get("content_markdown") or "")
    headings = [
        h for h in (article_info.get("headings") or []) if isinstance(h, dict) and h.get("text")
    ]
    heading_texts = [str(h["text"]) for h in headings]
    heading_joined = " ".join(heading_texts)
    word_count = int(article_info.get("word_count") or len(content))
    heading_count = int(article_info.get("heading_count") or len(heading_texts))
    image_count = int(article_info.get("image_count") or 0)
    code_count = int(article_info.get("code_block_count") or 0)

    scores: dict[str, float] = {
        TemplateCategory.OPINION_CLASH.value: 0.0,
        TemplateCategory.QUICK_COMMENT.value: 0.0,
        TemplateCategory.TOOL_REVIEW.value: 0.0,
        TemplateCategory.DEEP_DIVE.value: 0.0,
    }
    signals: dict[str, list[str]] = {k: [] for k in scores}

    # 1. Opinion clash signals
    op_title_hits = [
        kw for kw in ("暴论", "观点", "终局", "为什么", "真相", "反思", "判断", "误区") if kw in title
    ]
    if op_title_hits:
        scores[TemplateCategory.OPINION_CLASH.value] += 3.0
        signals[TemplateCategory.OPINION_CLASH.value].append(
            f"标题包含立场/判断信号词（{'、'.join(op_title_hits[:2])}）"
        )
    if re.search(r"(?:暴论|观点|判断)[一二三四五六七八九十0-9]", heading_joined + content[:1500]):
        scores[TemplateCategory.OPINION_CLASH.value] += 3.5
        signals[TemplateCategory.OPINION_CLASH.value].append("采用「暴论/观点一、二…」编号立论推进")
    declarative_heads = sum(
        1 for ht in heading_texts if any(tok in ht for tok in ("不是", "而是", "其实", "必然", "？", "?"))
    )
    if declarative_heads >= 2:
        scores[TemplateCategory.OPINION_CLASH.value] += 1.5
        signals[TemplateCategory.OPINION_CLASH.value].append(
            f"检测到 {declarative_heads} 处完整断言/反问式小标题"
        )

    # 2. Quick comment / news signals
    qn_title_hits = [
        kw for kw in ("快讯", "官宣", "落幕", "升级", "刚刚", "上线", "停止", "发布") if kw in title
    ]
    if qn_title_hits:
        scores[TemplateCategory.QUICK_COMMENT.value] += 3.0
        signals[TemplateCategory.QUICK_COMMENT.value].append(
            f"标题包含快讯/动态信号词（{'、'.join(qn_title_hits[:2])}）"
        )
    if 0 < word_count <= 1300:
        scores[TemplateCategory.QUICK_COMMENT.value] += 2.5
        signals[TemplateCategory.QUICK_COMMENT.value].append(
            f"篇幅紧凑（{word_count} 字 ≤ 1300 字），符合快讯节奏"
        )
    if heading_count <= 2:
        scores[TemplateCategory.QUICK_COMMENT.value] += 1.5
        signals[TemplateCategory.QUICK_COMMENT.value].append(
            f"章节小标题极少（{heading_count} 个），以短段事实直出推进"
        )
    if any(kw in content[:2000] for kw in ("公告", "演进", "迁移", "权益", "积分")):
        scores[TemplateCategory.QUICK_COMMENT.value] += 1.5
        signals[TemplateCategory.QUICK_COMMENT.value].append("包含公告通告/历史演进或迁移权益线索")

    # 3. Tool review signals
    tr_title_hits = [
        kw for kw in ("实测", "评测", "体验", "上手", "测评", "横评") if kw in title
    ]
    if tr_title_hits:
        scores[TemplateCategory.TOOL_REVIEW.value] += 3.5
        signals[TemplateCategory.TOOL_REVIEW.value].append(
            f"标题明确为评测/上手文（{'、'.join(tr_title_hits[:2])}）"
        )
    tr_body_hits = [
        kw
        for kw in ("跑通", "链路", "矩阵", "算账", "调度", "值得试", "选型", "定价", "体验官", "免费额度")
        if kw in (heading_joined + " " + content[:3500])
    ]
    if tr_body_hits:
        scores[TemplateCategory.TOOL_REVIEW.value] += min(4.0, len(tr_body_hits) * 1.1)
        signals[TemplateCategory.TOOL_REVIEW.value].append(
            f"正文覆盖任务链路与评估信号（{'、'.join(tr_body_hits[:3])}）"
        )

    # 4. Deep dive / tech explainer signals
    dd_title_hits = [
        kw for kw in ("源码", "图解", "报告", "原理", "架构", "拆解", "底层", "机制", "深度") if kw in title
    ]
    if dd_title_hits:
        scores[TemplateCategory.DEEP_DIVE.value] += 3.0
        signals[TemplateCategory.DEEP_DIVE.value].append(
            f"标题指向深度/原理拆解（{'、'.join(dd_title_hits[:2])}）"
        )
    if heading_count >= 6:
        scores[TemplateCategory.DEEP_DIVE.value] += 2.0
        signals[TemplateCategory.DEEP_DIVE.value].append(
            f"多级结构严谨（共 {heading_count} 个章节标题）"
        )
    if image_count >= 8 or code_count >= 2:
        scores[TemplateCategory.DEEP_DIVE.value] += 2.5
        signals[TemplateCategory.DEEP_DIVE.value].append(
            f"含密集图文/技术支撑（{image_count} 图 · {code_count} 处代码）"
        )
    has_subheads = any(int(h.get("level") or 2) >= 3 or _SUBHEADING_NUM_RE.match(str(h.get("text") or "")) for h in headings)
    if has_subheads:
        scores[TemplateCategory.DEEP_DIVE.value] += 1.5
        signals[TemplateCategory.DEEP_DIVE.value].append("包含二/三级分层子标题推进机制")

    # Deterministic tie-break order: deep_dive > tool_review > opinion_clash > quick_comment
    tie_order = (
        TemplateCategory.DEEP_DIVE.value,
        TemplateCategory.TOOL_REVIEW.value,
        TemplateCategory.OPINION_CLASH.value,
        TemplateCategory.QUICK_COMMENT.value,
    )
    best_category = max(tie_order, key=lambda cat: (scores[cat], -tie_order.index(cat)))
    best_score = scores[best_category]

    if best_score <= 0.5:
        if word_count <= 1300 and heading_count <= 2:
            best_category = TemplateCategory.QUICK_COMMENT.value
        else:
            best_category = TemplateCategory.DEEP_DIVE.value
        signals[best_category].append(
            f"按篇幅节奏（{word_count} 字 · {heading_count} 节）匹配默认基准范式"
        )

    matched_reasons = signals[best_category][:3]
    if len(matched_reasons) < 2:
        matched_reasons.append(
            f"全文共 {word_count} 字 / {int(article_info.get('paragraph_count') or 0)} 段 / {heading_count} 节"
        )

    confidence = round(min(0.95, 0.55 + best_score * 0.05), 2)
    return {
        "category": best_category,
        "confidence": confidence,
        "scores": scores,
        "reasons": matched_reasons,
    }
