## 所属模块（勾选本次 PR 涉及的范围）

- [ ] 模块 1：`sources` — 信息源管理（采集层）
- [ ] 模块 2：`topics` — 今日可写清单（整理层）
- [ ] 模块 3：`templates` — 模板库（结构资产层 · 含爆款图文提炼流）
- [ ] 模块 4：`studio` — 成稿工作台（成稿层）
- [ ] 模块 5：`articles` — 稿件与复盘列表（闭环层）
- [ ] 共享核心层：`backend/app/core/` 或 `frontend/src/shared/`（需 `@tech-lead` 审批）
- [ ] 文档 / CI / 仓库配置

## 关联 Issue

- Closes #

## 变更摘要

<!-- 简明说明本次改动的业务目的、核心实现与取舍；若含 UI 改动，建议贴出页面截图或动图 -->

- **做了什么（What）**：
- **为什么这么做（Why）**：
- **界面截图 / 接口示例（可选）**：

## API / Schema / 跨模块契约影响检查

> 若任一项勾选“是”，请在 PR 评论中 `@tech-lead` 及受影响的模块 Owner 进行联调确认，并同步更新 `docs/architecture.md`。

- [ ] 本次改动 **不涉及** 共享核心层文件修改（严格遵守模块目录边界）
- [ ] 是否修改了 6 张核心表结构（`backend/app/core/models.py`）？ -> （是 / 否，若“是”请说明兼容策略）
- [ ] 是否新增或变更了 `/api/v1/*` 请求/响应字段？ -> （是 / 否，若“是”请列出变更接口）
- [ ] 是否修改了前端共享类型（`frontend/src/shared/types.ts`）或公共组件？ -> （是 / 否）
- [ ] 是否影响了跨模块深度链接（`/studio?topicId=`、`/studio?articleId=`、`/templates?extractFromArticleId=`、`/templates?focusTemplateId=`）？ -> （是 / 否）

## 本地自测清单

- [ ] **目录边界确认**：未擅自修改其他同学负责的 `modules/<other>/` 目录，也未产生跨模块内部代码 import
- [ ] **后端代码检查**：在 `backend/` 下运行 `uv run ruff check .` 通过
- [ ] **后端测试通过**：在 `backend/` 下运行 `uv run pytest` 通过（已为新增核心逻辑补充用例）
- [ ] **前端类型检查**：在 `frontend/` 下运行 `npx tsc --noEmit` 通过（无 `any` 滥用与未用引用）
- [ ] **前端构建检查**：在 `frontend/` 下运行 `npm run build` 通过
- [ ] **业务链路验证**：已在真实服务配置下手动验证核心交互，浏览器 Console 与后端日志无异常报错
- [ ] **安全与配置检查**：未提交 `.env`、真实 API Key 或本地 `*.db` 数据库文件
