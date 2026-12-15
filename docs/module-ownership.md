# ContentForge（图文线中台）5 人模块责任矩阵

> 本文档定义 5 人垂直分工的文件所有权、共享只读依赖、跨模块契约与 MVP 验收清单。配合 [`.github/CODEOWNERS`](../.github/CODEOWNERS) 与 [`CONTRIBUTING.md`](../CONTRIBUTING.md) 执行，确保 5 人在 `dev` 分支高并发开发时 **零合并冲突**。

---

## 1. 团队垂直分工总览

| 编号 | 模块代号 | 中文模块名与业务分层 | CODEOWNERS 占位 | 前端路由 | 后端 API 前缀 | 后端专属目录 | 前端专属目录 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | `core` / `shared` | 共享核心层与工程脚手架 | `@tech-lead` | `/`（重定向至 `/topics`） | `/api/v1/health` | `backend/app/core/`<br/>`backend/app/main.py` | `frontend/src/shared/`<br/>`frontend/src/App.tsx` |
| 1 | `sources` | 信息源管理（采集层） | `@member-sources` | `/sources` | `/api/v1/sources` | `backend/app/modules/sources/` | `frontend/src/modules/sources/` |
| 2 | `topics` | 今日可写清单（整理层 · 默认首屏） | `@member-topics` | `/topics` | `/api/v1/topics` | `backend/app/modules/topics/` | `frontend/src/modules/topics/` |
| 3 | `templates` | 模板库（结构资产层 · 含爆款提炼流） | `@member-templates` | `/templates` | `/api/v1/templates` | `backend/app/modules/templates/` | `frontend/src/modules/templates/` |
| 4 | `studio` | 成稿工作台（成稿层 · 最核心体验区） | `@member-studio` | `/studio` | `/api/v1/studio` | `backend/app/modules/studio/` | `frontend/src/modules/studio/` |
| 5 | `articles` | 稿件与复盘列表（闭环层 · 流程 7–8 步） | `@member-articles` | `/articles` | `/api/v1/articles` | `backend/app/modules/articles/` | `frontend/src/modules/articles/` |

---

## 2. 共享只读基础设施（5 位模块 Owner 可引用、不可擅改）

如需扩展以下文件，请按 [`CONTRIBUTING.md`](../CONTRIBUTING.md) 走轻量 RFC 与前置 `feat(core)` PR，经 `@tech-lead` 审阅合入。

- **后端共享层（`backend/app/core/`）**：
  - `app.core.config`：`settings`（`DATABASE_URL`、`LLM_MODE`、`DEFAULT_IP_NAME`、`DEFAULT_IP_KEYWORDS` 等）
  - `app.core.database`：`Base`、`get_db`、`SessionLocal`、`init_db`
  - `app.core.models`：`Source`、`Material`、`TopicBriefing`、`TopicMaterialLink`、`Template`、`Article`
  - `app.core.responses`：`ApiResponse`、`ok`、`SourceType`、`TopicStatus`、`TemplateCategory`、`TemplateStatus`、`ArticleStatus`、`SelfRating`
  - `app.core.llm`：`LLMClient`、`get_llm_client`
  - `app.core.seed`：`seed_database`
- **前端共享层（`frontend/src/shared/`）**：
  - `@/shared/types`：全量前后端对齐接口类型与 `*_LABELS` 中文字典
  - `@/shared/api`：`apiRequest`、`requestData`、`checkBackendHealth`
  - `@/shared/components/ui`：`PageHeader`、`Card`、`Badge`、`Button`、`Modal`、`EmptyState`、`NoticeBanner`、`ScoreBar`
  - `@/shared/layout/AppShell`：全局侧边栏与布局容器

---

## 3. 五大模块详细责任与 MVP 验收清单

### 模块 1：`sources` — 信息源管理（采集层）

- **负责人**：`@member-sources`
- **后端专属文件**：
  - `backend/app/modules/sources/__init__.py`
  - `backend/app/modules/sources/schemas.py`
  - `backend/app/modules/sources/service.py`
  - `backend/app/modules/sources/router.py`（导出 `router = APIRouter()`）
- **前端专属文件**：
  - `frontend/src/modules/sources/index.tsx`（必须具名导出 `SourcesPage`）
  - `frontend/src/modules/sources/api.ts`（及本模块私有子组件）
- **共享只读依赖**：
  - 后端：`get_db`、`ok`、`Source`、`Material`、`TopicBriefing`、`TopicMaterialLink`、`SourceType`、`TopicStatus`、`settings`
  - 前端：`Source`、`SourcePayload`、`SourceType`、`Material`、`ManualMaterialPayload`、`FetchResult`、`apiRequest`、`requestData`、共享 UI 组件
- **跨模块输入 / 输出契约**：
  - **数据表写入**：主导写 `sources`、`materials`；在「手动录入并直接去写稿」场景下协同插入 `topic_briefings (is_manual=True, status="selected")` 与 `topic_material_links`。
  - **向下游输出**：
    - 为模块 2 聚类提供已去重的 `materials` 原始素材池与 `sources.weight` 权重字段。
    - 前端 Deep Link 流出：「入库并直接去写稿」成功后跳转 `/studio?topicId=<created_topic_id>`。
- **MVP 验收清单**：
  - [ ] 完整支持订阅源新增、编辑、删除、启停开关（覆盖名称、类型 RSS/手动、URL、抓取频率、标签、所属 IP/主题、权重、启停状态、最近抓取时间）。
  - [ ] 支持单源「立即抓取」与「全部立即抓取」，基于 `httpx` + `xml.etree.ElementTree` 解析 RSS/Atom，抓取失败时显示错误。
  - [ ] 落地双重去重：URL SHA-256（`url_hash`）精确去重 + 标题相似度（`SequenceMatcher >= 0.85`）去重，返回本次抓取/入库/去重统计。
  - [ ] 原始素材池 Tab 支持关键词搜索与按信息源筛选。
  - [ ] 「手动录入素材」弹窗同时提供「仅入素材库」和「入库并直接去写稿（跳转 `/studio?topicId=...`）」两种路径。

---

### 模块 2：`topics` — 今日可写清单（整理层 · 默认首屏）

- **负责人**：`@member-topics`
- **后端专属文件**：
  - `backend/app/modules/topics/__init__.py`
  - `backend/app/modules/topics/schemas.py`
  - `backend/app/modules/topics/service.py`
  - `backend/app/modules/topics/router.py`（导出 `router = APIRouter()`）
- **前端专属文件**：
  - `frontend/src/modules/topics/index.tsx`（必须具名导出 `TopicsPage`）
  - `frontend/src/modules/topics/api.ts`（及本模块私有子组件）
- **共享只读依赖**：
  - 后端：`get_db`、`ok`、`get_llm_client`、`settings`、`Material`、`Source`、`TopicBriefing`、`TopicMaterialLink`、`Template`、`TopicStatus`
  - 前端：`TopicBriefing`、`TopicStatus`、`ManualTopicPayload`、`TOPIC_STATUS_LABELS`、`apiRequest`、`requestData`、共享 UI 组件（含 `ScoreBar`）
- **跨模块输入 / 输出契约**：
  - **上游输入**：读取模块 1 产出的近 24–48 小时 `materials` 与 `sources.weight`，读取模块 3 启用中的 `templates` 以回填 `recommended_template_id` / `recommended_template_name`。
  - **数据表写入**：主导写 `topic_briefings`、`topic_material_links`；「手动新建选题」插队旁路同步写入 1 条 `is_manual=True` 的 `materials`。
  - **向下游输出**：
    - 前端 Deep Link 流出：卡片主按钮「去写稿」及手动新建直达跳转 `/studio?topicId=<topic.id>`。
    - 响应体每条 `TopicBriefing` 必须携带 `materials[]` 与 `recommended_template_name`。
- **MVP 验收清单**：
  - [ ] 作为访问 `/` 默认首屏（重定向至 `/topics`），直观呈现今日 3–5 条可写简报。
  - [ ] 每条简报完整展示：话题名、一句话摘要、一句“为什么值得写”、来源数与可展开原文链接、热度/时效/IP 相关度三项评分条、AI 建议模板、当前状态。
  - [ ] 支持一键触发「AI 聚类生成今日清单」（`POST /api/v1/topics/cluster`），规则透明计算热度与相关度。
  - [ ] 支持「手动新建选题（插队旁路）」（`POST /api/v1/topics/manual`），贴链接或正文直接建选题并可选跳转写稿。
  - [ ] 支持轻编辑操作：状态筛选、标星、忽略、inline 微调标题/摘要，以及勾选两条简报一键合并（`POST /api/v1/topics/merge`，源简报置 `ignored` 且关联素材去重并入目标简报）。

---

### 模块 3：`templates` — 模板库（结构资产层 · 含爆款图文提炼流）

- **负责人**：`@member-templates`
- **后端专属文件**：
  - `backend/app/modules/templates/__init__.py`
  - `backend/app/modules/templates/schemas.py`
  - `backend/app/modules/templates/service.py`
  - `backend/app/modules/templates/router.py`（导出 `router = APIRouter()`）
- **前端专属文件**：
  - `frontend/src/modules/templates/index.tsx`（必须具名导出 `TemplatesPage`）
  - `frontend/src/modules/templates/api.ts`（及本模块私有子组件）
- **共享只读依赖**：
  - 后端：`get_db`、`ok`、`get_llm_client`、`Template`、`TopicBriefing`、`TopicMaterialLink`、`Material`、`TemplateCategory`、`TemplateStatus`
  - 前端：`Template`、`TemplatePayload`、`TemplateCategory`、`TemplateStatus`、`TemplateExtractRequest`、`TemplateExtractResult`、`TrialPreviewResult`、`OpeningHook`、`ArgumentSlot`、`Article`、`TEMPLATE_CATEGORY_LABELS`、`TEMPLATE_STATUS_LABELS`、`apiRequest`、`requestData`、共享 UI 组件
- **跨模块输入 / 输出契约**：
  - **上游流入（Deep Links）**：
    - 接收 `/templates?extractFromArticleId=<id>`（来自模块 5）：拉取 `GET /api/v1/articles/<id>` 自动预填样本 #1 并打开「从爆款图文提炼」引导流。
    - 接收 `/templates?focusTemplateId=<id>`（来自模块 5 周复盘）：高亮定位对应模板卡片并便于一键切为 `disabled`（停用）。
  - **数据表读写**：主导读写 `templates`；试写验证时只读查询 `topic_briefings`、`topic_material_links`、`materials`。
  - **向下游输出**：向模块 2 提供推荐模板，向模块 4 提供 `status == "active"` 的可用结构骨架与风格约束。
- **MVP 验收清单**：
  - [ ] 预置并支持筛选 4 类核心骨架：① 快讯速评、② 深度拆解、③ 工具实测、④ 观点对垒，以及按状态筛选（草稿待验证 / 启用 / 停用）。
  - [ ] 完整维护固定字段：模板名、分类、适用 IP、状态、标题公式（2–3 条）、开头钩子（类型+写法指令+字数建议）、2–4 个论点位、案例位规则、结尾动作、语气风格、禁用词、案例偏好。
  - [ ] 具备双创建入口：「手动新建 / 编辑模板」与核心功能「从爆款图文提炼」。
  - [ ] 「从爆款图文提炼」完整跑通 4 步流：① 粘贴 1–3 篇同类型爆文（不自动爬公众号）+ 可选亮点备注 -> ② AI 去内容化反向拆解并展示「拆解依据」 -> ③ 人工校准骨皮分离后默认存为 `草稿待验证` -> ④ 选 1 条历史话题调用试写验证预览，确认不跑偏后切换为 `启用`。
  - [ ] 正确响应 `?extractFromArticleId=` 与 `?focusTemplateId=` 两个跨模块 Deep Link。

---

### 模块 4：`studio` — 成稿工作台（成稿层 · 最核心体验区）

- **负责人**：`@member-studio`
- **后端专属文件**：
  - `backend/app/modules/studio/__init__.py`
  - `backend/app/modules/studio/schemas.py`
  - `backend/app/modules/studio/service.py`
  - `backend/app/modules/studio/router.py`（导出 `router = APIRouter()`）
- **前端专属文件**：
  - `frontend/src/modules/studio/index.tsx`（必须具名导出 `StudioPage`）
  - `frontend/src/modules/studio/api.ts`（及本模块私有子组件）
- **共享只读依赖**：
  - 后端：`get_db`、`ok`、`get_llm_client`、`TopicBriefing`、`TopicMaterialLink`、`Material`、`Template`、`Article`、`TemplateStatus`、`TopicStatus`、`ArticleStatus`
  - 前端：`StudioContext`、`Article`、`ArticleStatus`、`CitationItem`、`TopicBriefing`、`Material`、`Template`、`TEMPLATE_CATEGORY_LABELS`、`ARTICLE_STATUS_LABELS`、`apiRequest`、`requestData`、共享 UI 组件
- **跨模块输入 / 输出契约**：
  - **上游流入（Deep Links）**：
    - 接收 `/studio?topicId=<id>`（来自模块 1、2）：自动载入该话题、关联原始素材及推荐的启用模板。
    - 接收 `/studio?articleId=<id>`（来自模块 5）：加载指定稿件进入二次精修或微循环重新生成。
  - **数据表读写**：只读 `materials`、`templates`（仅允许选用 `active` 模板）；写入 `articles` 并在初稿生成后更新对应 `topic_briefings.status = "drafted"`。
  - **向下游输出**：产出的 `articles` 记录由模块 5 承接进行状态追踪、发布回填与周度复盘。
- **MVP 验收清单**：
  - [ ] 生成前配置区：支持确认/切换话题、手动勾选增删参考素材、下拉选择模板（**严格仅展示 `active` 启用模板**且默认带入简报推荐模板）、可选填写「一句话个人观点 / 切入角度」。
  - [ ] 一键生成初稿严格遵循「模板负责结构，素材负责事实，严禁纯编」，输出：3 版备选标题（可点击切换主标题）、可折叠结构大纲、带 `[1]`/`[2]` 标注的正文初稿、可引用素材/来源链接清单。
  - [ ] 左右对照编辑体验：左侧原始素材溯源面板 + 右侧编辑器/渲染预览切换；点击右侧 `[1]`/`[2]` 引用标记，左侧对应素材卡片自动滚动定位并高亮，便于核验事实。
  - [ ] 微循环调优：支持「换模板重新生成」与「补充观点指令重新生成」，生成版本号 `generation_count` 正确递增。
  - [ ] 精修与导出：支持保存编辑、状态流转（`草稿 → 待审 → 可发 → 已发`）、「一键复制到公众号」（保留基础排版 HTML 写入剪贴板）与「导出 Markdown」（浏览器下载 `.md` 文件）。

---

### 模块 5：`articles` — 稿件与复盘列表（闭环层 · 承接流程 7–8 步）

- **负责人**：`@member-articles`
- **后端专属文件**：
  - `backend/app/modules/articles/__init__.py`
  - `backend/app/modules/articles/schemas.py`
  - `backend/app/modules/articles/service.py`
  - `backend/app/modules/articles/router.py`（导出 `router = APIRouter()`；注意 `/weekly-review` 必须在 `/{article_id}` 之前声明）
- **前端专属文件**：
  - `frontend/src/modules/articles/index.tsx`（必须具名导出 `ArticlesPage`）
  - `frontend/src/modules/articles/api.ts`（及本模块私有子组件）
- **共享只读依赖**：
  - 后端：`get_db`、`ok`、`Article`、`TopicBriefing`、`Template`、`ArticleStatus`、`SelfRating`
  - 前端：`Article`、`ArticleStatus`、`ArticleListResult`、`SelfRating`、`WeeklyReviewGroup`、`TEMPLATE_CATEGORY_LABELS`、`TEMPLATE_STATUS_LABELS`、`ARTICLE_STATUS_LABELS`、`SELF_RATING_LABELS`、`apiRequest`、`requestData`、共享 UI 组件
- **跨模块输入 / 输出契约**：
  - **上游输入**：读取模块 4 产出的 `articles` 并关联 `topic_briefings`、`templates` 展示完整上下文。
  - **数据表写入**：仅更新 `articles` 的发布与复盘字段（`status`、`publish_url`、`self_rating`、`review_note`）。
  - **向下游回流（Deep Links）**：
    - 「去工作台编辑」 -> `/studio?articleId=<id>`（回流模块 4）
    - 「送回模板库提炼」 -> `/templates?extractFromArticleId=<id>`（回流模块 3 爆款提炼流）
    - 周复盘「表现差？去模板库停用」 -> `/templates?focusTemplateId=<template_id>`（回流模块 3 淘汰差模板）
- **MVP 验收清单**：
  - [ ] 顶部仅保留轻量周更进度提示（`本周已发进度：X / 5 篇（对齐 W8 ≥ 5 篇）`），**严格不做复杂数据看板/图表 BI**。
  - [ ] 稿件进度列表支持按状态（全部/草稿/待审/可发/已发）与按所用模板筛选，完整展示：稿件标题、关联话题、所用模板、当前状态、可点击发布链接、效果自评标签（好/一般/差）、一句复盘备注、更新时间。
  - [ ] 发布回填弹窗（`PATCH /api/v1/articles/{id}/publish`）：状态切为 `published` 时强制校验回填公众号正式发布链接，支持勾选自评与填写一句复盘备注。
  - [ ] 周度轻量复盘 Tab（`GET /api/v1/articles/weekly-review`）：按所用模板分组展示已发稿件与好/一般/差计数，清晰提供「表现差？去模板库停用」和「送回提炼爆款结构」两个闭环跳转入口。

---

## 4. 端到端闭环联调冒烟路径（5 人合流验收）

每次从 `dev` 合并到 `main` 发布前，建议 5 人共同过一遍以下 6 分钟端到端闭环：

1. **采集与补料（模块 1）**：在 `/sources` 触发一次抓取确认去重计数 -> 手动录入一条热点素材并点击「入库并直接去写稿」。
2. **选题筛选（模块 2）**：回到 `/topics` 点击「AI 聚类生成今日清单」 -> 对两条简报做合并或微调 -> 点击「去写稿」带入 `/studio?topicId=...`。
3. **模板沉淀（模块 3）**：在 `/templates` 走完「从爆款图文提炼」4 步流（拆解 -> 骨皮分离校准 -> 存为草稿待验证 -> 选历史话题试写验证 -> 启用）。
4. **成稿与溯源（模块 4）**：在 `/studio` 勾选素材 + 选刚启用的模板 + 填一句观点 -> 一键生成初稿 -> 点击 `[1]` 引用标记核验左侧原文 -> 试一次微循环重新生成 -> 一键复制公众号 & 导出 Markdown -> 状态切为 `可发`。
5. **发布闭环与反哺（模块 5 -> 模块 3）**：在 `/articles` 标记稿件为 `已发` 并回填公众号链接 + 自评「好」+ 复盘备注 -> 切到「周度轻量复盘」Tab -> 分别点击「送回提炼爆款结构」与「表现差？去模板库停用」，确认两个深度链接在 `/templates` 正常回填与聚焦。
