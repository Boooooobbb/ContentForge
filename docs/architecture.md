# ContentForge（图文线中台）系统架构与技术蓝图

> 本文档严格映射《[图文线中台-流程与功能.pdf](../图文线中台-流程与功能.pdf)》中的核心业务流程与五大功能模块，作为 5 人并行开发、前后端联调以及共享契约评审的唯一技术事实源（Single Source of Truth）。

---

## 1. 业务全景与核心设计约束

ContentForge 面向微信公众号与深度图文创作者，由 **「模板提炼流（沉淀结构资产）+ 日更主干流（稳定产稿）+ 人工插队旁路 + 成稿微循环」** 组成完整业务闭环：

```mermaid
flowchart TD
    subgraph T["一、模板提炼流（冷启动 & 持续沉淀）"]
        T1["粘贴 1-3 篇同类型标杆爆文<br/>(不自动爬公众号)"] --> T2["AI 反向拆解<br/>(多篇求同、去内容化抽骨架)"]
        T2 --> T3["人工校准 · 骨皮分离<br/>(删原口癖 + 填本 IP 语气/禁用词)"]
        T3 --> T4["选历史话题试写验证<br/>(草稿待验证 -> 启用)"]
    end

    subgraph M["二、日更生产主干流（8 步闭环）"]
        S1["1. 订阅源抓取 (定时/手动)<br/>URL SHA-256 + 标题相似去重 -> 原始素材池"] --> S2["2. AI 聚类 + 规则打分<br/>输出「今日可写清单」3-5 条"]
        S2 --> S3["3. 人工筛选<br/>(选定 / 标星 / 忽略 / 合并微调)"]
        S3 --> S4["4. 选话题 + 选启用模板<br/>(+ 可选一句个人观点)"]
        BP["【旁路：人工插队 / 非RSS兜底】<br/>手动贴链接或正文 -> 直接新建选题"] --> S4
        T4 -->|"提供 4 类固定骨架"| S4
        S4 --> S5["5. 一键生成初稿<br/>(3 版标题 + 大纲 + 正文 + 引用素材溯源)"]
        S5 --> ML["【微循环调优】<br/>换模板 / 补观点指令重新生成"]
        ML --> S5
        S5 --> S6["6. 人工精修 (20-30 分钟)<br/>左右对照核验 -> 一键复制公众号 / 导出 Markdown"]
        S6 --> S7["7. 外部发布 -> 标「已发」<br/>回填发布链接 + 效果自评 + 一句复盘"]
        S7 --> S8["8. 周度轻量复盘 (按模板分组)"]
    end

    S8 -->|"表现差模板去停用"| T4
    S8 -->|"高赞爆文送回提炼"| T1
```

### 不可违背的业务硬约束

1. **成稿硬约束**：「**模板负责结构，素材负责事实，严禁纯编**」。正文必须标注 `[1]`、`[2]` 等素材来源编号，点击可定位左侧原始素材核验事实与原文链接。
2. **模板骨皮分离**：提炼爆款结构时必须剥离原文章的具体事件/人名/产品（去内容化），人工校准时删掉原博主口癖并绑定本 IP 语气风格与禁用词；**成稿工作台仅展示 `active`（启用）状态模板**。
3. **非 RSS 兜底与插队旁路**：不做脆弱的公众号自动爬虫，支持在「信息源管理」手动录入素材（仅入库或直达写稿），以及在「今日可写清单」跳过采集聚类直接手动新建选题。
4. **轻量闭环、拒绝过度设计**：模块 5 对齐 **W8 ≥ 5 篇** 周更发布进度，**严格不做复杂数据看板/重型图表 BI**，仅保留发布进度提示、真实发布链接留存与按模板分组的轻量周复盘。

---

## 2. 系统分层与模块化单体架构

为兼顾 5 人高并行度与轻量部署成本，项目采用 **前后端分离 + 垂直模块化单体（Modular Monolith）** 架构：

```mermaid
flowchart LR
    subgraph FE["Frontend (React 19 + Vite + TypeScript + Tailwind, :5173)"]
        AppShell["AppShell + Router (shared/)"]
        F1["modules/sources"]
        F2["modules/topics (默认首屏)"]
        F3["modules/templates"]
        F4["modules/studio"]
        F5["modules/articles"]
        FShared["shared/ (types, api, ui)"]
        AppShell --> F1 & F2 & F3 & F4 & F5
        F1 & F2 & F3 & F4 & F5 --> FShared
    end

    subgraph BE["Backend (FastAPI + SQLAlchemy 2.0 + uv, :8000)"]
        Main["app/main.py (CORS + Lifespan + Route Mount)"]
        B1["modules/sources"]
        B2["modules/topics"]
        B3["modules/templates"]
        B4["modules/studio"]
        B5["modules/articles"]
        Core["app/core/ (config, database, models, responses, llm, seed)"]
        Main --> B1 & B2 & B3 & B4 & B5
        B1 & B2 & B3 & B4 & B5 --> Core
    end

    subgraph Infra["Persistence & AI Providers"]
        DB[("SQLite<br/>backend/data/contentforge.db")]
        LLM["Unified LLMClient<br/>(OpenAI-compatible)"]
    end

    FShared -->|"/api/v1/* (Vite Proxy)"| Main
    Core --> DB
    Core --> LLM
```

### 模块边界与解耦铁律

- **后端 5 模块**（`backend/app/modules/{sources,topics,templates,studio,articles}/`）：每个模块独立维护 `schemas.py`、`service.py`、`router.py`，仅依赖 `app.core.*`，**禁止跨模块 `import` 其他模块的 `service.py` 或 `schemas.py`**。
- **前端 5 模块**（`frontend/src/modules/{sources,topics,templates,studio,articles}/`）：每个模块暴露唯一入口组件（如 `SourcesPage`）与模块专属 `api.ts`，仅依赖 `@/shared/*`，**禁止跨模块直接引用组件或内部状态**，跨页面流转一律通过 URL 深度链接实现。

---

## 3. 统一 API 响应协议与状态枚举

所有后端业务接口统一返回标准信封结构（定义于 `backend/app/core/responses.py` 与 `frontend/src/shared/types.ts`）：

```json
{
  "code": 0,
  "message": "ok",
  "data": {}
}
```

业务异常通过 FastAPI `HTTPException`（`400` / `404` / `422`）返回清晰的中文错误描述。

### 核心枚举定义（前后端 1-to-1 对齐）

| 枚举名 | 允许值（Wire Value） | 中文展示标签 | 所属场景 |
| --- | --- | --- | --- |
| `SourceType` | `rss` / `manual` | RSS 订阅 / 手动录入 | 模块 1 信息源类型 |
| `TopicStatus` | `pending` / `selected` / `starred` / `ignored` / `drafted` | 待选 / 已选定 / 已标星 / 已忽略 / 已生成初稿 | 模块 2 今日可写清单状态 |
| `TemplateCategory` | `quick_comment` / `deep_dive` / `tool_review` / `opinion_clash` | ① 快讯速评 / ② 深度拆解 / ③ 工具实测 / ④ 观点对垒 | 模块 3 预置 4 类核心骨架 |
| `TemplateStatus` | `draft_pending` / `active` / `disabled` | 草稿待验证 / 启用 / 停用 | 模块 3 模板生命周期 |
| `ArticleStatus` | `draft` / `in_review` / `ready` / `published` | 草稿 / 待审 / 可发 / 已发 | 模块 4–5 稿件流转状态 |
| `SelfRating` | `good` / `average` / `poor` | 好 / 一般 / 差 | 模块 5 轻量效果自评 |

---

## 4. 数据库 Schema 设计（6 张规范 SQLite 表）

ORM 模型统一维护在 `backend/app/core/models.py`，由 SQLAlchemy 2.0 声明式模型驱动，所有时间字段统一使用 UTC（`datetime.now(timezone.utc)`）。默认数据库路径为 `backend/data/contentforge.db`（由 `DATABASE_URL` 控制）。

### 实体关系图（ER Diagram）

```mermaid
erDiagram
    sources ||--o{ materials : "1:N (SET NULL)"
    topic_briefings ||--o{ topic_material_links : "1:N (CASCADE)"
    materials ||--o{ topic_material_links : "1:N (CASCADE)"
    templates ||--o{ topic_briefings : "recommended (SET NULL)"
    topic_briefings ||--o{ articles : "1:N (SET NULL)"
    templates ||--o{ articles : "1:N (SET NULL)"

    sources {
        int id PK
        string name
        string source_type
        string url
        int fetch_interval_minutes
        json tags
        string ip_topic
        int weight
        bool is_active
        datetime last_fetched_at
    }

    materials {
        int id PK
        int source_id FK
        string title
        string url
        text summary
        text content
        string source_name
        json tags
        datetime published_at
        datetime fetched_at
        string url_hash
        string title_fingerprint
        bool is_manual
    }

    topic_briefings {
        int id PK
        string title
        text one_line_summary
        text why_worth_writing
        int source_count
        int heat_score
        int timeliness_score
        int relevance_score
        int recommended_template_id FK
        string status
        bool is_manual
        json merged_from_ids
        string briefing_date
    }

    topic_material_links {
        int id PK
        int topic_id FK
        int material_id FK
        datetime created_at
    }

    templates {
        int id PK
        string name
        string category
        string target_ip
        string status
        json title_formulas
        json opening_hook
        json argument_slots
        text case_citation_rules
        text ending_action
        text tone_style
        json forbidden_words
        text case_preferences
        text extraction_rationale
        int source_article_id
    }

    articles {
        int id PK
        int topic_id FK
        int template_id FK
        string title
        json title_options
        json outline
        text content_markdown
        json citations
        text personal_viewpoint
        string status
        string publish_url
        string self_rating
        text review_note
        int generation_count
    }
```

### 表 1：`sources`（订阅源与手动渠道表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `name` | String | NOT NULL | 信息源名称 |
| `source_type` | String | `"rss"` \| `"manual"` | 信息源类型（RSS 优先 / 手动录入） |
| `url` | String | `""` | RSS/Atom 订阅地址或渠道链接 |
| `fetch_interval_minutes` | Integer | Default `360` | 抓取频率（分钟） |
| `tags` | JSON (`list[str]`) | Default `[]` | 来源标签 |
| `ip_topic` | String | `""` | 所属 IP / 主题 |
| `weight` | Integer | `1–10`, Default `5` | 来源权重（参与模块 2 热度与相关度打分） |
| `is_active` | Boolean | Default `True` | 启停状态 |
| `last_fetched_at` | DateTime | Nullable | 最近抓取时间 |
| `created_at` / `updated_at` | DateTime | UTC | 创建与更新时间 |

### 表 2：`materials`（原始素材池表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `source_id` | Integer | FK `sources.id` (`ON DELETE SET NULL`), Nullable | 所属信息源 ID（手动录入可为空） |
| `title` | String | NOT NULL | 素材标题 |
| `url` | String | `""` | 原文链接 |
| `summary` | Text | `""` | 素材摘要 |
| `content` | Text | `""` | 素材正文 |
| `source_name` | String | `""` | 来源名称冗余（删除源后仍可溯源） |
| `tags` | JSON (`list[str]`) | Default `[]` | 素材标签 |
| `published_at` | DateTime | Nullable | 原文发布时间 |
| `fetched_at` | DateTime | UTC | 抓取 / 入库时间 |
| `url_hash` | String | Indexed | URL SHA-256 哈希，用于精确去重 |
| `title_fingerprint` | String | Indexed | 规范化标题指纹，辅助标题相似度去重 |
| `is_manual` | Boolean | Default `False` | 是否为手动补录素材 |
| `created_at` | DateTime | UTC | 创建时间 |

### 表 3：`topic_briefings`（今日可写清单简报表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `title` | String | NOT NULL | 话题名称 |
| `one_line_summary` | Text | `""` | 一句话摘要 |
| `why_worth_writing` | Text | `""` | 一句“为什么值得写” |
| `source_count` | Integer | Default `1` | 关联来源数 |
| `heat_score` | Integer | `0–100` | 规则计算热度分（来源数 / 源权重 / 时间衰减） |
| `timeliness_score` | Integer | `0–100` | 时效分 |
| `relevance_score` | Integer | `0–100` | 与 IP 定位的相关度分（账号关键词 + 源权重） |
| `recommended_template_id` | Integer | FK `templates.id` (`ON DELETE SET NULL`), Nullable | AI 建议模板 ID |
| `status` | String | Default `"pending"` | `pending` / `selected` / `starred` / `ignored` / `drafted` |
| `is_manual` | Boolean | Default `False` | 是否为人工插队旁路新建选题 |
| `merged_from_ids` | JSON (`list[int]`) | Default `[]` | 合并来源的旧简报 ID 列表 |
| `briefing_date` | String | `YYYY-MM-DD` | 简报归属日期 |
| `created_at` / `updated_at` | DateTime | UTC | 创建与更新时间 |

### 表 4：`topic_material_links`（选题-素材多对多关联表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `topic_id` | Integer | FK `topic_briefings.id` (`ON DELETE CASCADE`), Indexed | 话题简报 ID |
| `material_id` | Integer | FK `materials.id` (`ON DELETE CASCADE`), Indexed | 原始素材 ID |
| `created_at` | DateTime | UTC | 关联创建时间 |

### 表 5：`templates`（爆款结构模板表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `name` | String | NOT NULL | 模板名称 |
| `category` | String | NOT NULL | `quick_comment` / `deep_dive` / `tool_review` / `opinion_clash` |
| `target_ip` | String | Default `"AI 提效实战派"` | 适用 IP（MVP 先填 1 个） |
| `status` | String | Default `"draft_pending"` | `draft_pending` / `active` / `disabled` |
| `title_formulas` | JSON (`list[str]`) | Default `[]` | 结构骨架：标题公式（2–3 条） |
| `opening_hook` | JSON (`dict`) | `{hook_type, writing_instruction, suggested_words}` | 结构骨架：开头钩子 |
| `argument_slots` | JSON (`list[dict]`) | `[{slot_name, progression_logic, writing_guidance}]` | 结构骨架：2–4 个论点位（各段推进逻辑） |
| `case_citation_rules` | Text | `""` | 结构骨架：案例位 / 可引用素材位规则 |
| `ending_action` | Text | `""` | 结构骨架：结尾动作 |
| `tone_style` | Text | `""` | 风格约束（绑定本 IP）：语气风格 |
| `forbidden_words` | JSON (`list[str]`) | Default `[]` | 风格约束（绑定本 IP）：禁用词列表 |
| `case_preferences` | Text | `""` | 风格约束（绑定本 IP）：案例偏好 |
| `extraction_rationale` | Text | `""` | AI 反向拆解附带的“拆解依据” |
| `source_article_id` | Integer | Nullable | 若由模块 5 自身爆文反哺提炼，记录源稿件 ID |
| `created_at` / `updated_at` | DateTime | UTC | 创建与更新时间 |

### 表 6：`articles`（成稿与发布复盘表）

| 字段 | 类型 | 约束 / 默认值 | 说明 |
| --- | --- | --- | --- |
| `id` | Integer | PK, Auto | 主键 |
| `topic_id` | Integer | FK `topic_briefings.id` (`ON DELETE SET NULL`), Nullable | 关联话题 ID |
| `template_id` | Integer | FK `templates.id` (`ON DELETE SET NULL`), Nullable | 所用模板 ID |
| `title` | String | NOT NULL | 当前采用标题 |
| `title_options` | JSON (`list[str]`) | Default `[]` | 3 版备选标题（基于模板标题公式生成） |
| `outline` | JSON (`list[str]`) | Default `[]` | 结构大纲 |
| `content_markdown` | Text | `""` | Markdown 正文（含 `[1]`、`[2]` 素材引用标记） |
| `citations` | JSON (`list[dict]`) | `[{ref_index, material_id, title, url, source_name, snippet}]` | 可引用素材 / 来源链接清单（支撑左右对照点击溯源） |
| `personal_viewpoint` | Text | `""` | 一句话个人观点 / 切入角度 |
| `status` | String | Default `"draft"` | `draft` / `in_review` / `ready` / `published` |
| `publish_url` | String | `""` | 公众号正式发布链接（标记 `published` 时必填） |
| `self_rating` | String | Nullable | 效果自评标签：`good` / `average` / `poor` |
| `review_note` | Text | `""` | 一句复盘备注 |
| `generation_count` | Integer | Default `1` | 微循环生成版本号（每次重新生成递增） |
| `created_at` / `updated_at` | DateTime | UTC | 创建与更新时间 |

---

## 5. REST API 完整契约（`/api/v1/*`）

### 5.0 平台健康检查

| Method | Path | 说明 | 返回 `data` |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | 探测后端在线状态、当前 LLM 模式及已挂载模块 | `{ status: "ok", llm_mode, modules: ["sources","topics","templates","studio","articles"] }` |
| `GET` | `/api/v1/settings/models` | 查看当前浏览器的写作、生图设置，不返回密钥 | `{ writing, image }` |
| `PATCH` | `/api/v1/settings/models` | 按需传入 `writing` 或 `image`，值为 `{base_url, model, api_key}`，传 `null` 恢复默认 | `{ saved: true }` |

### 5.1 模块 1：信息源管理（`/api/v1/sources`）

| Method | Path | 请求参数 / Body | 行为与核心规则 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/sources` | 无 | 按 `id desc` 列出全部订阅源 | `Source[]` |
| `POST` | `/api/v1/sources` | `SourcePayload` | 新增订阅源 | `Source` |
| `PUT` | `/api/v1/sources/{source_id}` | `SourcePayload` | 编辑订阅源字段 | `Source` |
| `DELETE` | `/api/v1/sources/{source_id}` | 无 | 删除订阅源（已入库素材 `source_id` 置空，保留溯源信息） | `{ deleted: true, id }` |
| `PATCH` | `/api/v1/sources/{source_id}/toggle` | 无 | 切换 `is_active` 启停状态 | `Source` |
| `POST` | `/api/v1/sources/{source_id}/fetch` | 无 | 使用 `httpx` + Python 标准库 `xml.etree.ElementTree` 解析 RSS/Atom（不引入 `feedparser` 以兼容 Python 3.13/3.14）；抓取失败时返回错误；执行 **URL SHA-256 精确去重** + **标题相似度去重（`difflib.SequenceMatcher >= 0.85`）**；更新 `last_fetched_at` | `{ source_id, fetched_count, inserted_count, deduplicated_count, materials }` |
| `POST` | `/api/v1/sources/fetch-all` | 无 | 对所有 `is_active=True` 且 `source_type="rss"` 的源执行抓取汇总 | `{ fetched_count, inserted_count, deduplicated_count, ... }` |
| `GET` | `/api/v1/sources/materials` | Query: `source_id?`, `q?` | 按 `fetched_at desc` 检索已去重原始素材池 | `Material[]` |
| `POST` | `/api/v1/sources/materials/manual` | `{ title, url?, content, summary?, tags?, source_name?, create_topic_directly }` | 手动录入非 RSS 素材并入库去重；若 `create_topic_directly=true`，同步创建 `is_manual=True, status="selected"` 的 `TopicBriefing` 及关联记录 | `{ material, created_topic_id }` |

### 5.2 模块 2：今日可写清单（`/api/v1/topics`）

| Method | Path | 请求参数 / Body | 行为与核心规则 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/topics` | Query: `status?`, `date?` | 按 `heat_score desc, id desc` 返回简报列表；每条附带关联 `materials[]` 及 `recommended_template_name` | `TopicBriefing[]` |
| `GET` | `/api/v1/topics/{topic_id}` | 无 | 单条话题详情（含全部关联原始素材与推荐模板名） | `TopicBriefing` |
| `POST` | `/api/v1/topics/cluster` | 无 | 取近 48 小时素材（若为空回退最新 15 条），调用 `LLMClient.cluster_materials()` 聚类，结合透明规则计算 `heat_score`（来源数 + 源权重 + 时间衰减）与 `relevance_score`（IP 关键词匹配 + 源权重），写入 3–5 条简报及关联关系 | `TopicBriefing[]` |
| `POST` | `/api/v1/topics/manual` | `{ title, url?, content, one_line_summary?, why_worth_writing?, recommended_template_id? }` | 插队旁路：直接落库一条手动 `Material` + `TopicBriefing (is_manual=True, status="selected")` + `TopicMaterialLink` | `TopicBriefing` |
| `PATCH` | `/api/v1/topics/{topic_id}` | `{ status?, title?, one_line_summary?, why_worth_writing?, recommended_template_id? }` | 轻编辑操作：标星、忽略、选定、微调话题名或一句话摘要 | `TopicBriefing` |
| `POST` | `/api/v1/topics/merge` | `{ source_topic_id, target_topic_id, merged_title?, merged_summary? }` | 将源简报的 `TopicMaterialLink` 去重迁移至目标简报，重算 `source_count`，记录 `merged_from_ids`，并将源简报置为 `ignored` | `TopicBriefing` |

### 5.3 模块 3：模板库与爆款图文提炼（`/api/v1/templates`）

| Method | Path | 请求参数 / Body | 行为与核心规则 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/templates` | Query: `category?`, `status?` | 按 `id asc` 列出模板 | `Template[]` |
| `GET` | `/api/v1/templates/{template_id}` | 无 | 单条模板详情 | `Template` |
| `POST` | `/api/v1/templates` | `TemplatePayload` | 手动或提炼校准后保存模板（默认状态 `draft_pending`） | `Template` |
| `PUT` | `/api/v1/templates/{template_id}` | `TemplatePayload` | 更新结构骨架与本 IP 风格约束 | `Template` |
| `PATCH` | `/api/v1/templates/{template_id}/status` | `{ status }` | 生命周期切换（`draft_pending` / `active` / `disabled`） | `Template` |
| `DELETE` | `/api/v1/templates/{template_id}` | 无 | 删除模板 | `{ deleted: true, id }` |
| `POST` | `/api/v1/templates/extract` | `{ category, sample_articles (1-3篇非空), highlight_note?, source_article_id? }` | 调用 `LLMClient.extract_template()` 去内容化反向拆解，返回结构骨架 + `extraction_rationale`（拆解依据）+ 本 IP 默认风格约束，供前端先人工校准（骨皮分离）再保存 | `TemplateExtractResult` |
| `POST` | `/api/v1/templates/{template_id}/trial-preview` | `{ topic_id }` | 选取 1 条历史话题及其素材调用 `LLMClient.trial_preview()`，生成试写标题、大纲、开头预览与贴合说明，辅助决策是否启用 | `TrialPreviewResult` |

### 5.4 模块 4：成稿工作台（`/api/v1/studio`）

| Method | Path | 请求参数 / Body | 行为与核心规则 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/studio/context` | Query: `topic_id?`, `article_id?` | 聚合工作台上下文：加载 **仅 `active` 状态模板**、定位话题（按 `topic_id` -> `article.topic_id` -> 最新非忽略话题）、返回关联素材 + 素材池可选列表及已有稿件 | `StudioContext` |
| `POST` | `/api/v1/studio/generate` | `{ topic_id, material_ids, template_id, personal_viewpoint? }` | 校验模板为 `active`，加载勾选素材，调用 `LLMClient.generate_draft()` 生成 3 版标题、大纲、带 `[1][2]` 引用标注的正文初稿与溯源清单，创建 `Article(status="draft")` 并将对应话题标记为 `drafted` | `Article` |
| `POST` | `/api/v1/studio/articles/{article_id}/regenerate` | `{ template_id?, personal_viewpoint?, instruction?, material_ids? }` | 成稿微循环：支持换模板或补充观点指令重新生成，`generation_count + 1` 并覆盖更新稿件 | `Article` |
| `PUT` | `/api/v1/studio/articles/{article_id}` | `{ title?, outline?, content_markdown?, status?, personal_viewpoint? }` | 保存人工精修内容及状态推进（`draft -> in_review -> ready -> published`） | `Article` |
| `POST` | `/api/v1/studio/articles/{article_id}/export-wechat` | 无 | 将 `content_markdown` 转换为保留基础排版的内联样式公众号 HTML 与纯文本，配合前端 `ClipboardItem` 一键复制 | `{ html, plain_text, title }` |

### 5.5 模块 5：稿件与复盘列表（`/api/v1/articles`）

> **路由注册顺序注意**：FastAPI Router 中 `/weekly-review` 必须声明在 `/{article_id}` 之前，避免路径参数匹配冲突。

| Method | Path | 请求参数 / Body | 行为与核心规则 | 返回 `data` |
| --- | --- | --- | --- | --- |
| `GET` | `/api/v1/articles` | Query: `status?`, `template_id?` | 返回附带 `topic_title`、`template_name`、`template_category` 的稿件列表，以及稿件统计 | `{ items: Article[], meta: { total, published_count } }` |
| `GET` | `/api/v1/articles/weekly-review` | 无 | 轻量周度复盘：按所用模板分组展示已发稿件及 `good / average / poor` 计数汇总，不做复杂报表 | `WeeklyReviewGroup[]` |
| `GET` | `/api/v1/articles/{article_id}` | 无 | 单篇稿件完整详情（供模块 3 爆款反哺提炼拉取原文使用） | `Article` |
| `PATCH` | `/api/v1/articles/{article_id}/publish` | `{ status?, publish_url?, self_rating?, review_note? }` | 发布回填与轻量复盘：当状态切为 `published` 时强制校验 `publish_url` 非空（或已有值），落库发布链接、自评标签与一句复盘备注 | `Article` |

---

## 6. 跨模块深度链接（Deep Links）契约

模块间严禁耦合组件状态，全部通过语义化 URL Query 参数衔接：

| 来源模块与触发动作 | 目标深度链接 | 接收模块行为契约 |
| --- | --- | --- |
| 根路径访问 | `/` -> `/topics` | 自动重定向至「今日可写清单」（每天打开中台的第一屏） |
| 模块 1「手动录入素材 -> 入库并直接去写稿」<br/>模块 2「去写稿」 / 「手动新建选题直达」 | `/studio?topicId=<id>` | 模块 4 调用 `GET /api/v1/studio/context?topic_id=<id>`，自动带入该话题、关联原始素材及 AI 推荐的启用模板 |
| 模块 5 列表行操作「去工作台编辑」 | `/studio?articleId=<id>` | 模块 4 调用 `GET /api/v1/studio/context?article_id=<id>`，加载历史稿件正文、标题选项、溯源素材进入精修或微循环 |
| 模块 5 列表 / 周复盘「送回模板库提炼」 | `/templates?extractFromArticleId=<id>` | 模块 3 拉取 `GET /api/v1/articles/<id>`，自动打开「从爆款图文提炼」4 步引导弹窗并将该稿件正文预填为样本 #1，保留 `source_article_id` |
| 模块 5 周复盘「表现差？去模板库停用」 | `/templates?focusTemplateId=<id>` | 模块 3 高亮定位目标模板卡片并展开快捷启停操作，方便一键切为 `disabled`（停用） |

---

## 7. 统一 LLM 客户端抽象设计

位于 `backend/app/core/llm.py`，通过统一抽象接口隔离所有 AI 能力，使 5 位开发者在无 API Key、无外网及 CI 环境下均可零阻塞跑通全链路。

### 抽象接口 `LLMClient`（4 个核心异步方法）

1. `cluster_materials(materials: list[dict], ip_keywords: list[str]) -> list[dict]`
   - 对 24–48 小时原始素材聚类，输出 3–5 个话题候选（含标题、一句话摘要、为什么值得写、关联素材 ID 及推荐模板分类）。
2. `extract_template(category: str, sample_articles: list[str], highlight_note: str = "") -> dict`
   - 接收 1–3 篇标杆爆文正文，执行「去内容化」结构拆解，返回标准骨架字段与 `extraction_rationale`（拆解依据）。
3. `generate_draft(topic: dict, materials: list[dict], template: dict, personal_viewpoint: str = "", instruction: str = "") -> dict`
   - 严格遵循「模板负责结构，素材负责事实，严禁纯编」，按模板的 `title_formulas`、`opening_hook`、`argument_slots`、`case_citation_rules`、`ending_action` 及 `tone_style`/`forbidden_words`（结合可选的 `personal_viewpoint` 与微循环补充指令 `instruction`）生成 3 版标题、大纲、带 `[1]`/`[2]` 标注的 Markdown 正文与 `citations` 溯源数组。
4. `trial_preview(template: dict, topic: dict, materials: list[dict]) -> dict`
   - 使用指定历史话题对 `draft_pending` 模板进行轻量试写验证，输出 `preview_title`、`preview_outline`、`preview_opening` 与 `alignment_note`。

### 双实现与优雅降级策略

- **`OpenAICompatibleLLMClient`**（`LLM_MODE=openai`）：基于 `httpx.AsyncClient` 调用 `{LLM_BASE_URL}/chat/completions`（支持 JSON Mode，兼容 OpenAI / DeepSeek / 通义千问 / 豆包 / 硅基流动等任意 OpenAI-compatible 网关）。若 `LLM_API_KEY` 未配置、网络超时或响应解析异常，返回错误并提示用户检查配置或重试。
- **工厂函数 `get_llm_client()`**：根据 `settings.LLM_MODE` 返回对应实例，供模块 `service.py` 直接调用。

---

## 8. 前端架构与错误处理

- **共享底座（`frontend/src/shared/`）**：
  - `types.ts`：与后端 Pydantic/ORM 字段 1-to-1 对齐的严格 TypeScript 类型及中文标签字典。
  - `api.ts`：封装 `apiRequest<T>`（校验 `code === 0`）与 `requestData<T>`（直接传递请求错误），以及 `checkBackendHealth()`。
  - `components/ui.tsx`：统一中文 Editorial SaaS 风格的原子组件（`PageHeader`、`Card`、`Badge`、`Button`、`Modal`、`EmptyState`、`NoticeBanner`、`ScoreBar`）。
  - `layout/AppShell.tsx`：240px 左侧固定流程导航栏（按 01 → 05 呈现完整图文生产线），右侧主画布承载模块页面。
- **本地开发代理**：`frontend/vite.config.ts` 将 `/api` 代理至 `http://localhost:8000`，避免本地跨域问题。
