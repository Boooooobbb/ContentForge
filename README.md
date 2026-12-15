# ContentForge · 每日图文工作台

> **GitHub 仓库**：`https://github.com/Boooooobbb/ContentForge.git`
> **线上预览（Vercel）**：`https://contentforge-pi-olive.vercel.app`（交互 API 文档：`/docs`）

面向公众号与深度图文创作者的一体化每日图文写作工作台（基于《[图文线中台-流程与功能.pdf](./图文线中台-流程与功能.pdf)》设计）。

系统聚焦 **「多维选题直出 + 爆款结构骨皮分离 + 事实溯源防幻觉 + AI 配图与专注写作 + 轻量周度闭环」**，采用暖羊皮纸极简阅读与写作风格（`#faf8f5` 暖羊皮纸画布 + `#fdfbfa` 柔纸卡片 + 克制单一深青强调色 `#016a71`），全站统一支持侧边导航栏收起/展开，集成`OpenAICompatibleLLMClient`（支持 DeepSeek 及各类 OpenAI 兼容模型）与可插拔 AI 生图抽象层（默认 SVG 占位预览，支持随时接入 OpenAI 兼容生图接口），支持本地 SQLite 开箱即用，也支持通过 Vercel Services + Neon Postgres 一键生产部署。

---

## 核心体验与功能亮点

- **今日选题（默认首屏 `/` → `/topics`）**
  - **顶部快速开写入口**：直接粘贴网页或公众号文章链接自动抓取正文，或输入一段灵感，立刻插队新建今日选题；
  - **未完成草稿快捷续写**：顶部直接承接最近编辑中的草稿，点击直达工作台继续精修；
  - **24–48h 素材智能聚类与多维推荐**：自动合并近期多源素材并按 **热度 / 时效 / IP 相关度 / 素材扎实度 / 模板历史表现** 五维打分，给出综合推荐分、维度标签与推荐理由，支持「综合多维」「多维互补」「抢时效」「强契合」「深度扎实」「高热度」6 种推荐视角切换，支持选定、标星、忽略、合并微调与一键生成初稿。
- **写作工作台（`/studio` 与专注模式 `/studio?focus=1`）**
  - **类 Codex 左中右三栏布局 + 独立专注模式**：桌面端默认采用左栏（原始素材与引用定位）、中栏（大纲与 Markdown 编辑/实时预览）、右栏（模板控制 / AI 配图 / 发布导出）三栏协同；开启 `/studio?focus=1` 后隐藏全局侧边栏，进入无干扰沉浸式长文编辑视图，并通过抽屉呼出素材与配图面板；
  - **严格「骨皮分离」出稿**：仅允许使用已启用模板生成初稿，每次生成 3 版标题方案 + 完整大纲 + 带 `[1][2]` 引用标注的 Markdown 正文；点击正文引用可高亮并定位左侧原始素材与出处链接，支持换模板或补充个人观点微循环重生成；
  - **可插拔 AI 配图工作流**：右栏 `AI 配图` 面板与专注模式抽屉支持基于文章标题/大纲/选中片段一键生成配图提示词，提供 `2.35:1`（公众号封面）、`16:9`（横版插图）、`4:3`（卡片配图）、`1:1`（方形配图）4 种比例与「编辑极简」「信息概念图」「暖调插画」「质感摄影」4 种风格预设，支持插入光标处 / 文首 / 文末、Markdown 安全预览与公众号 HTML 配图导出，生成历史按文章持久化至 `runtime_kv`；
  - **便捷精修与发布交付**：支持 `Ctrl+S` / `Cmd+S` 保存、实时字数与预计阅读时间统计、一键复制公众号富文本排版 HTML 及导出 `.md` 文件。
- **稿件与复盘（`/articles`）**
  - **自定义每周发布目标**：支持在全局左侧导航栏底部或页头进度胶囊随时设定每周目标（`1–50` 篇，默认 `5` 篇），跨页面即时联动并持久化至数据库 `runtime_kv`；
  - **轻量周复盘闭环**：记录公众号正式发布链接、「好 / 一般 / 差」自评（支持清空）与一句话复盘；按模板分组回顾表现，支持一键停用弱模板，或将高赞已发文章送回模板库提炼新结构资产。
- **写作模板（`/templates`）**
  - **4 类核心骨架**：内置快讯速评、深度拆解、工具实测、观点对垒四类实战骨架，支持独立配置本 IP 语气风格与禁用词；
  - **「从爆款图文提炼」4 步闭环**：粘贴 1–3 篇同类型标杆长文 → 多篇求同、去内容化抽骨架并附拆解依据 → 人工校准并绑定本 IP 风格 → 选历史话题试写预览验证后启用。
- **订阅与素材（`/sources`）**
  - **诚实可靠的 RSS/Atom 并发抓取**：支持 GBK/UTF-8 编码容错、HTTP 304 `ETag` / `Last-Modified` 缓存复用、抓取失败时返回错误、SSRF 防护与本地代理 Fake-IP 兼容；
  - **微信公众号与网页解析**：内置 `#js_content` 与通用网页正文抽取、URL 与中文标题混合去重、素材池单条编辑 / 补全全文 / 一键转选题、OPML 批量导入导出；
  - **健康度与云端抓取入口**：持久化记录各订阅源抓取健康度与历史日志，并预留受 `CRON_SECRET` 保护的 `POST /api/v1/sources/cron/fetch-due` 云端定时触发接口。
- **全站一致的侧边栏交互**
  - **全局统一收起/展开**：所有 5 个主页面共享同一全局左侧栏控制图标，折叠状态持久化保存在浏览器 `localStorage` 中，切换页面保持一致（专注模式 `/studio?focus=1` 自动隐藏左侧栏）。

---

## 核心工作流全景图

```text
【一、模板提炼流（冷启动 & 持续沉淀）】
  粘贴 1–3 篇同类型标杆爆文（不做自动爬公众号）
    → AI 反向拆解（多篇求同、去内容化抽骨架，附拆解依据）
    → 人工校准 + 填入本 IP 语气/禁用词（骨皮分离）
    → 选历史话题试写验证 → 保存启用进「写作模板」（内置 4 类核心骨架）

【二、日常生产主干流】
  1. 订阅源抓取（定时/手动）→ URL + 中文标题双重去重 → 原始素材池
  2. AI 聚类 + 五维打分（热度 / 时效 / 契合度 / 扎实度 / 模板表现）→ 6 种推荐视角切分「今日选题」
  3. 人工筛选（选定 / 标星 / 忽略 / 合并微调）  ◄── 【首页快捷入口：贴链接自动解析或写灵感直接插队】
  4. 选话题 + 选启用模板（+ 可选一句个人观点）
  5. 一键生成初稿（3 版标题 + 大纲 + 带 [1][2] 溯源标注正文 + 引用清单）
       └── 【微循环：换模板 / 补观点指令重新生成】
  6. 写作工作台精修（三栏对照溯源 / 专注模式长文编辑 + AI 配图插入）→ 一键复制到公众号 / 导出 Markdown
  7. 外部发布 → 标「已发」+ 回填发布链接 + 效果自评与一句复盘
  8. 轻量周复盘（自定义每周发布目标，默认 5 篇）→ 停用差模板 / 将高赞已发文章送回【模板提炼流】
```

> **核心硬约束**：**模板负责结构，素材负责事实，严禁纯编**；正文引用编号 `[1]`、`[2]` 可点击直达原始素材与原文链接核验。

---

## 功能模块与路由地图

| 菜单名称 | 模块代号 | 核心定位 | 前端路由 | 后端 API 前缀 |
| --- | --- | --- | --- | --- |
| 今日选题 | `topics` | **默认首屏（`/` → `/topics`）**：快速开写插队、草稿续写、AI 聚类简报与六视角多维推荐 | `/topics` | `/api/v1/topics` |
| 写作工作台 | `studio` | **核心创作区**：Codex 三栏对照与专注模式、`[1][2]` 引用溯源、AI 配图生成、公众号复制/MD 导出 | `/studio` | `/api/v1/studio` |
| 稿件与复盘 | `articles` | **交付与复盘闭环**：自定义每周发布目标（`1–50` 篇）、发布链接回填、按模板轻量周复盘 | `/articles` | `/api/v1/articles` |
| 写作模板 | `templates` | **结构资产库**：4 类固定骨架管理、「从爆款图文提炼」4 步拆解与历史话题试写验证 | `/templates` | `/api/v1/templates` |
| 订阅与素材 | `sources` | **信源与素材池**：RSS/Atom 抓取、网页/公众号链接解析、OPML 导入导出、健康度与 Cron 入口 | `/sources` | `/api/v1/sources` |

---

## 技术栈与数据存储

- **前端（`frontend/`，默认端口 `3000`，支持 `VITE_PORT` 覆盖）**：React 19 + Vite 6 + TypeScript（Strict）+ Tailwind CSS v3.4 + React Router v7 + Lucide Icons
- **后端（`backend/`，端口 `8000`）**：Python 3.12+ + FastAPI + SQLAlchemy 2.0 + `uv` + `httpx` + `psycopg[binary]` + Pytest + Ruff
- **数据库（7 张表）**：
  - 6 张核心业务表：`sources`、`materials`、`templates`、`topic_briefings`、`topic_material_links`、`articles`；
  - 1 张轻量化持久键值表：`runtime_kv`（用于存储每周发布目标 `editorial_settings`、订阅源调度与健康历史 `sources_state`、工作台文章配图记录等运行时数据）；
  - 本地默认使用 SQLite（`backend/data/contentforge.db`），生产环境支持 PostgreSQL / Neon（自动识别 `DATABASE_URL`、`DATABASE_URL_POOLED`、`POSTGRES_URL` 并规范化为 `postgresql+psycopg://`）。
- **AI 抽象层**：
  - 文本生成：`backend/app/core/llm.py` 统一封装 `OpenAICompatibleLLMClient`（兼容 DeepSeek、OpenAI、OpenRouter、通义千问、豆包等）；
  - AI 配图：`backend/app/core/image_gen.py` 统一封装 `PlaceholderImageClient`（默认生成 SVG 占位预览图，无需 API Key）与 `OpenAICompatibleImageClient`（兼容标准 `/images/generations` 接口）。

---

## 目录结构

```text
ContentForge/
├── .env.example                        # 环境变量模板（复制为 .env 使用）
├── .gitignore                          # 忽略规则（.venv / node_modules / *.db / .env / .vercel）
├── vercel.json                         # Vercel Services (Vite + FastAPI on Fluid Compute) 路由与部署配置
├── README.md                           # 项目说明、本地启动、模型/生图切换与生产部署指南
├── 图文线中台-流程与功能.pdf              # 产品业务流程与功能设计原稿
├── docs/
│   └── architecture.md                 # 系统架构、数据库 Schema、REST API 与 LLM 设计说明
├── .github/
│   ├── PULL_REQUEST_TEMPLATE.md        # PR 检查清单模板
│   ├── ISSUE_TEMPLATE/                 # 功能需求与缺陷反馈模板
│   └── workflows/ci.yml                # GitHub Actions CI（Backend ruff/pytest + Frontend tsc/build）
├── backend/                            # FastAPI 后端（uv 管理）
│   ├── pyproject.toml                  # Python >= 3.12、依赖与 Vercel entrypoint 配置
│   ├── uv.lock
│   ├── app/
│   │   ├── main.py                     # FastAPI 应用入口、Lifespan 建表初始化与路由挂载
│   │   ├── core/                       # 核心基础设施
│   │   │   ├── config.py               # Pydantic Settings 与 Postgres URL 规范化
│   │   │   ├── database.py             # SQLAlchemy Engine / Session 与幂等初始化
│   │   │   ├── llm.py                  # OpenAICompatibleLLMClient
│   │   │   ├── image_gen.py            # PlaceholderImageClient + OpenAICompatibleImageClient
│   │   │   ├── models.py               # 6 张业务表 + RuntimeKV ORM 模型
│   │   │   ├── responses.py            # 统一响应封套 {code, message, data} 与枚举
│   │   │   └── seed.py                 # 内置订阅源与模板初始化
│   │   └── modules/                    # 按业务域划分的后端模块
│   │       ├── sources/                # router / schemas / service / scheduler / state_store / web_extractor
│   │       ├── topics/                 # router / schemas / service
│   │       ├── templates/              # router / schemas / service
│   │       ├── studio/                 # router / schemas / service
│   │       └── articles/               # router / schemas / service
│   └── tests/                          # 后端测试套件
│       ├── conftest.py
│       ├── test_api_contract.py        # 全链路 API 契约与闭环测试
│       ├── test_sources_module.py      # 信源抓取、SSRF、WeChat 正文、OPML 与持久化单测
│       ├── test_articles_weekly_target.py # 每周发布目标配置与持久化单测
│       ├── test_llm_adapter.py         # LLM 适配器与 DeepSeek 兼容性测试
│       ├── test_topics_recommendation.py # 选题多维评分与六视角推荐排序测试
│       └── test_studio_image_gen.py    # AI 配图生成、持久化与安全预览导出测试
└── frontend/                           # React + Vite + TS 前端
    ├── package.json
    ├── vite.config.ts                  # 默认端口 3000（支持 VITE_PORT），代理 /api -> http://localhost:8000
    └── src/
        ├── App.tsx                     # 应用路由（/ -> /topics）
        ├── shared/                     # 共享底座（暖羊皮纸主题组件与状态同步）
        │   ├── api.ts                  # API 请求与错误处理
        │   ├── types.ts                # 前后端共享 TypeScript 类型
        │   ├── weeklyTarget.ts         # 每周目标校验、localStorage 缓存与跨组件事件总线
        │   ├── components/             # 统一 UI 原语（Button / Card / PillChip / Modal 等）
        │   └── layout/                 # AppShell 全局可折叠侧边栏 + 内联每周目标设置
        └── modules/                    # 按页面与功能域划分的前端模块
            ├── sources/
            ├── topics/                 # index / TopicCard / utils / api / Modals
            ├── templates/
            ├── studio/                 # index + components (SourceTracePane / DraftEditorPane / StudioInspectorPane / StudioImagePanel / MarkdownPreview)
            └── articles/
```

---

## 本地开发快速启动

### 前置依赖

- **Python**：3.12+ 与 [`uv`](https://docs.astral.sh/uv/)（用于管理后端虚拟环境与依赖）
- **Node.js**：20 LTS+ 与 `npm`（用于前端开发、类型检查与构建）

### 1. 克隆仓库并准备环境变量

```bash
git clone https://github.com/Boooooobbb/ContentForge.git
cd ContentForge
```

复制环境变量模板后，请设置模型地址、名称和 API Key。

```bash
# macOS / Linux
cp .env.example .env
```

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

### 2. 启动后端（`uv` · 端口 `8000`）

```bash
cd backend
uv sync
uv run uvicorn app.main:app --reload --port 8000
```

首次启动会初始化数据库、AIHOT 订阅源和内置写作模板。素材、选题和稿件由实际采集或编辑产生。

- Swagger 交互文档：`http://localhost:8000/docs`
- 健康检查：`http://localhost:8000/api/v1/health`
- 运行代码检查与测试：

```bash
cd backend
uv run ruff check .
uv run pytest
```

### 3. 启动前端（`npm` · 默认端口 `3000`）

新开一个终端窗口：

```bash
cd frontend
npm install
npm run dev
```

浏览器访问 `http://localhost:3000`（自动跳转至默认首屏 `/topics` 今日选题）。

> **端口说明**：为避开 Windows Hyper-V/WSL 偶发保留 `5173` 端口导致的 `EACCES` 权限冲突，前端默认监听 `3000` 端口；如需改用 `5173` 或其他端口，启动前设置 `VITE_PORT=5173` 即可，后端默认 CORS 已同时放行 `3000` 与 `5173`。

- 类型检查与生产构建：

```bash
cd frontend
npm run typecheck
npm run build
```

> 后端不可用时，侧栏会提示连接失败。请求失败时不会生成示例内容或模拟保存成功。

---

## AI 模型与生图接口配置

### 1. 大模型（LLM）切换

所有文本生成能力（素材聚类、爆款模板反向拆解、初稿生成、模板试写验证）统一由 `backend/app/core/llm.py` 调度，修改根目录 `.env`（或线上平台环境变量）后重启 / 重新部署即可切换：

| 模式 | 配置示例 | 说明与适用场景 |
| --- | --- | --- |
| **DeepSeek API（推荐）** | `LLM_MODE=openai`（或 `deepseek`）<br/>`LLM_API_KEY=sk-你的Key`<br/>`LLM_BASE_URL=https://api.deepseek.com/v1`<br/>`LLM_MODEL=deepseek-chat` | 接入真实大模型进行每日选题与成稿；也可按需改用 `deepseek-reasoner` |
| **其他 OpenAI 兼容接口** | `LLM_MODE=openai`<br/>`LLM_API_KEY=sk-...`<br/>`LLM_BASE_URL=https://api.openai.com/v1`<br/>`LLM_MODEL=gpt-4o-mini` | 兼容 OpenAI、OpenRouter、通义千问、豆包及各类中转聚合网关 |

- 请求超时默认值为 120 秒。模型调用失败时显示错误，请检查 API Key、额度和网络。

### 2. AI 生图接口（可插拔）

工作台 AI 配图由 `backend/app/core/image_gen.py` 调度，当前支持两种模式无缝切换：

| 模式 | 配置示例 | 说明与适用场景 |
| --- | --- | --- |
| **占位预览模式（默认）** | `IMAGE_MODE=placeholder` | 无需外部生图 Key，即时生成对应比例（`2.35:1` / `16:9` / `4:3` / `1:1`）的排版占位 SVG 图并走通插入/导出全流程 |
| **OpenAI 兼容生图接口** | `IMAGE_MODE=openai_compatible`<br/>`IMAGE_API_KEY=sk-...`<br/>`IMAGE_BASE_URL=https://your-image-endpoint/v1`<br/>`IMAGE_MODEL=dall-e-3` | 接入标准 `/images/generations` 接口生成真实配图；支持通过 `IMAGE_TIMEOUT_SECONDS` 调整超时（默认 `90.0` 秒） |

> **安全提示**：`.env`、`backend/.env` 与 `.vercel/` 均已在 `.gitignore` 中配置忽略，切勿将真实 `LLM_API_KEY`、`IMAGE_API_KEY` 或数据库连接串写入仓库文档或提交到 Git。

---

## Vercel + Neon Postgres 生产部署

仓库根目录已提供 [`vercel.json`](./vercel.json)，采用 **Vercel Services（Fluid Compute）** 在同域下统一托管前后端服务：

- `/api/(.*)`、`/docs`、`/openapi.json` → 路由至 `backend/` FastAPI Service
- `/(.*)` → 路由至 `frontend/` Vite 静态产物并支持 SPA 回退

在 Vercel 项目 **Settings → Environment Variables** 中配置以下生产变量即可完成上线：

| 变量名 | 必填 | 示例值 / 说明 |
| --- | :---: | --- |
| `DATABASE_URL` | 是 | Neon / PostgreSQL 连接串（如 `postgresql://...sslmode=require`，后端会自动转为 `postgresql+psycopg://`；支持 `DATABASE_URL_POOLED` / `POSTGRES_URL`） |
| `LLM_MODE` | 推荐 | `openai`（默认） 或 `deepseek` |
| `LLM_API_KEY` | 条件必填 | 使用真实大模型时填写对应服务商 API Key（建议勾选 Vercel **Sensitive**） |
| `LLM_BASE_URL` | 条件必填 | OpenAI 兼容地址（如 DeepSeek 填 `https://api.deepseek.com/v1`） |
| `LLM_MODEL` | 条件必填 | 模型名称（如 `deepseek-chat`、`gpt-4o-mini`） |
| `IMAGE_MODE` | 可选 | `placeholder`（默认，SVG 占位图）或 `openai_compatible`（真实生图接口） |
| `IMAGE_API_KEY` / `IMAGE_BASE_URL` / `IMAGE_MODEL` | 条件必填 | `IMAGE_MODE=openai_compatible` 时填写对应生图服务的密钥、兼容接口地址与模型名 |
| `CRON_SECRET` | 可选 | 配置后可通过 `Authorization: Bearer <CRON_SECRET>` 鉴权调用 `POST /api/v1/sources/cron/fetch-due`，由外部 Cron 服务定时抓取到期 RSS 订阅源 |
| `DEFAULT_IP_NAME` / `DEFAULT_IP_KEYWORDS` | 可选 | 自定义账号定位名称与相关度打分关键词（逗号分隔或 JSON 数组） |

---

## 延伸文档导航

- **系统架构、表结构与完整 API 契约**：[`docs/architecture.md`](./docs/architecture.md)
- **Vercel 部署配置**：[`vercel.json`](./vercel.json)
- **环境变量模板**：[`.env.example`](./.env.example)
