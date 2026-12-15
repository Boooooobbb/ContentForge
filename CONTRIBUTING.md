# ContentForge 5 人 GitHub 协作开发规范（CONTRIBUTING）

> **GitHub 仓库**：`https://github.com/huaichuan-li/ContentForge.git`

本仓库采用 **「垂直模块自治 + 共享核心受控 + CI 强门禁」** 的 5 人协同研发模式。请每位成员在拉取代码与发起第一个 PR 前仔细阅读本规范，从源头杜绝合并冲突与跨模块破坏。

---

## 1. 团队角色与垂直分工

5 位业务开发者每人 **垂直负责 1 个核心模块的前后端全栈实现**，`@tech-lead` 负责守护共享核心层、CI 与合流发版（详细文件矩阵与验收清单见 [`docs/module-ownership.md`](./docs/module-ownership.md)）：

| 角色占位（见 CODEOWNERS） | 负责模块 | 专属后端目录 | 专属前端目录 |
| --- | --- | --- | --- |
| `@member-sources` | 模块 1：`sources`（信息源管理） | `backend/app/modules/sources/` | `frontend/src/modules/sources/` |
| `@member-topics` | 模块 2：`topics`（今日可写清单） | `backend/app/modules/topics/` | `frontend/src/modules/topics/` |
| `@member-templates` | 模块 3：`templates`（模板库 & 提炼流） | `backend/app/modules/templates/` | `frontend/src/modules/templates/` |
| `@member-studio` | 模块 4：`studio`（成稿工作台） | `backend/app/modules/studio/` | `frontend/src/modules/studio/` |
| `@member-articles` | 模块 5：`articles`（稿件与复盘列表） | `backend/app/modules/articles/` | `frontend/src/modules/articles/` |
| `@tech-lead` | 共享核心层、CI、文档与发布 | `backend/app/core/`、`app/main.py` | `frontend/src/shared/`、`src/App.tsx` |

> **团队初始化提醒**：仓库建好后，请 `@tech-lead` 第一时间将 [`.github/CODEOWNERS`](./.github/CODEOWNERS) 中的占位用户名替换为 5 位成员及 Tech Lead 的真实 GitHub Handle。

---

## 2. 分支策略（轻量 Git Flow：`main` + `dev` + 功能分支）

```text
main  ●───────────────────────────● (里程碑验收 / 演示稳定版，受保护)
       \                         /
dev     ●───●───●───●───●───●───●   (5 人日常集成分支，受保护)
             \ /     \ /     \ /
feat/*        ●       ●       ●     (个人模块短期分支，Squash Merge 后删除)
```

### 2.1 常驻分支规则

- **`main`（稳定主干）**：随时可演示、可部署。禁止直接 `git push`，仅接受来自 `dev` 的发布 PR（或紧急 `hotfix/*` PR），需 CI 全绿 + `@tech-lead` 审批。
- **`dev`（日常集成分支）**：所有模块开发的基线分支。禁止直接 `git push`，所有功能/修复必须通过 Pull Request 合入，推荐采用 **Squash and merge** 保持提交历史整洁。

### 2.2 个人开发分支命名规范

统一从最新的 `dev` 分支切出，命名格式为 `<type>/<module>-<short-desc>`（全小写、短横线分隔）：

- `feat/<module>-<desc>`：新功能，例如 `feat/studio-citation-jump`、`feat/templates-extract-wizard`
- `fix/<module>-<desc>`：缺陷修复，例如 `fix/sources-rss-dedup`、`fix/articles-publish-validation`
- `refactor/<module>-<desc>`：模块内重构，例如 `refactor/topics-score-rules`
- `docs/<desc>`：文档更新，例如 `docs/update-api-contract`
- `chore/<desc>`：工程/CI 配置，例如 `chore/ci-cache-tuning`
- `hotfix/<desc>`：基于 `main` 的线上紧急修复，合入 `main` 后需同步回合 `dev`

其中 `<module>` 必须取自：`sources`、`topics`、`templates`、`studio`、`articles`、`core`。

```bash
# 首次克隆仓库（团队日常开发基于 dev 分支）
git clone https://github.com/huaichuan-li/ContentForge.git
cd ContentForge

# 标准日常开工流程
git checkout dev
git pull origin dev
git checkout -b feat/studio-wechat-export
```

---

## 3. Conventional Commits 提交规范

所有 Commit Message 与 Squash PR 标题必须遵循 [Conventional Commits](https://www.conventionalcommits.org/)：

```text
<type>(<scope>): <简明中文或英文动词短语描述>
```

- **合法 `type`**：
  - `feat`：新增业务功能
  - `fix`：修复 Bug
  - `refactor`：既不修复 Bug 也不新增功能的代码重构
  - `docs`：仅修改文档或注释
  - `style`：代码格式化/样式微调（不影响逻辑）
  - `test`：补充或修正自动化测试
  - `chore`：构建脚本、依赖或脚手架维护
  - `ci`：GitHub Actions 等 CI 配置调整
- **合法 `scope`**：`sources`、`topics`、`templates`、`studio`、`articles`、`core`、`shared`、`docs`、`ci`

**正确示例**：
```text
feat(templates): 实现从爆款图文提炼 4 步引导弹窗与试写预览
fix(sources): 修复标题相似度去重对空标题的边界处理
test(articles): 补充发布回填 publish_url 必填校验单测
feat(core): 为 templates 表新增 source_article_id 溯源字段
```

**反例（禁止）**：`update code`、`fix bug`、`改完了`、`wip`。

---

## 4. 严格目录边界规则（5 人零冲突铁律）

为保证 5 人并行提交时不会互相踩文件，所有日常功能 PR 必须严格遵守以下 **红线**：

1. **只改自己领地**：模块开发者在日常 `feat/<mod>-*` PR 中，**只能修改**：
   - `backend/app/modules/<your-mod>/**`
   - `frontend/src/modules/<your-mod>/**`
   - （可选）自己模块的独立测试文件，如 `backend/tests/test_<your-mod>.py`
2. **禁止修改他人模块**：严禁顺手改动其他同学的 `modules/<other>/` 目录；若发现上游接口 Bug，请提 `bug_report` Issue 并 `@对应 Owner`。
3. **禁止跨模块内部 `import`**：
   - 后端：模块 A **不得** `from app.modules.b.service import ...`。需要读其他模块产生的数据时，统一通过 `app.core.models` 查表读取，保证 5 个模块彼此完全独立。
   - 前端：模块 A **不得** `import ... from '@/modules/b/...'`。跨页面流转一律通过 [`docs/architecture.md`](./docs/architecture.md) 约定的 URL Deep Links（如 `/studio?topicId=`、`/templates?extractFromArticleId=`）与 REST API 衔接。
4. **共享核心层只读保护**：以下路径由 `@tech-lead` 守护（已在 `CODEOWNERS` 中绑定），模块业务 PR **不得夹带** 对这些文件的顺手修改：
   - `backend/app/core/*`、`backend/app/main.py`、`backend/pyproject.toml`
   - `frontend/src/shared/*`、`frontend/src/App.tsx`、`frontend/package.json`
   - `.github/*`、`docs/architecture.md`

---

## 5. 共享 Schema / API / Types 变更流程（轻量 RFC + 前置小 PR）

当某模块开发确实需要新增数据库字段、调整通用响应/LLM 接口、或扩展前端共享类型与公共 UI 组件时，**切勿**直接把改动混在几百行的业务 PR 里，请按以下 4 步走：

1. **发起轻量提案（Issue / RFC）**：使用 `feature_module.md` 模板新建 Issue，勾选「共享核心层 / 跨模块 RFC」，写清：
   - 要变更的字段/接口/类型；
   - 受影响的上下游模块清单；
   - **向后兼容策略**（强烈优先“新增带默认值的可选字段”，避免破坏性重命名或删除已有字段）。
2. **拆出独立前置小 PR**：切出 `feat/core-<short-desc>` 分支，**仅包含** 共享层代码变更（如 `models.py`、`responses.py`、`llm.py`、`shared/types.ts`、`shared/components/ui.tsx`）以及同步更新后的 [`docs/architecture.md`](./docs/architecture.md)。
3. **多方 Review 合入**：该 PR 自动触发 `@tech-lead` 审阅，并在评论区 `@受影响的模块 Owner` 确认无异议后，优先合入 `dev`。
4. **全员 Rebase 后继续开发**：前置 PR 合入 `dev` 后，在群里同步通知，相关模块执行 `git fetch origin && git rebase origin/dev` 即可基于新契约无冲突开发。

---

## 6. Pull Request、Code Review 与 CI 门禁规则

### 6.1 提交 PR 前的本地必检命令

```bash
# 1. 确认没有误改他人目录或共享核心区
git status
git diff --stat origin/dev

# 2. 后端检查（在 backend/ 目录）
cd backend
uv run ruff check .
uv run pytest

# 3. 前端检查（在 frontend/ 目录）
cd ../frontend
npx tsc --noEmit
npm run build
```

### 6.2 PR 规范与 Review 要求

- **粒度控制**：坚持小步快跑，单个 PR 尽量聚焦一个明确子任务（核心代码改动建议控制在 400 行以内）。
- **必填模板**：创建 PR 时会自动加载 [`.github/PULL_REQUEST_TEMPLATE.md`](./.github/PULL_REQUEST_TEMPLATE.md)，请如实勾选模块、API/Schema 影响项与自测清单，UI 改动建议附截图。
- **审阅门槛**：
  - 普通模块 PR：至少 1 位协作者（或对应 CODEOWNER / `@tech-lead`）Approve；
  - 涉及共享核心层或跨模块契约的 PR：必须获得 `@tech-lead` Approve。

### 6.3 GitHub Actions CI 门禁（`.github/workflows/ci.yml`）

向 `dev` 或 `main` 发起 PR / Push 时，自动触发两项并行门禁，**必须全部通过才允许合并**：

1. **`backend-check`**：基于 `astral-sh/setup-uv` 在 `backend/` 下依次执行：
   - `uv sync`
   - `uv run ruff check .`
   - `uv run pytest`（使用独立测试数据运行全模块 API 契约与闭环测试）
2. **`frontend-check`**：基于 Node 20 在 `frontend/` 下依次执行：
   - `npm install`
   - `npx tsc --noEmit`（严格模式零类型错误）
   - `npm run build`（Vite 生产构建验证）

---

## 7. 安全与仓库卫生铁律

- **严禁提交密钥与本地库**：`.env`、真实 `LLM_API_KEY`、`backend/data/*.db` 均已在 `.gitignore` 中排除，若误暂存请立刻 `git reset` 并吊销已泄露 Key。
- **不引入不兼容 Python 3.13/3.14 的旧依赖**：后端解析 RSS/Atom 统一使用 `httpx` + Python 标准库 `xml.etree.ElementTree`，禁止添加 `feedparser` 等在最新 Python 版本下破损的包。
