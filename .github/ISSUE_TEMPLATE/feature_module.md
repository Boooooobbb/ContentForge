---
name: 模块功能需求（Feature Request）
about: 为 5 大核心模块之一或共享核心层提出新功能、流程优化或契约变更
title: "[feat][module] 简述功能名称"
labels: enhancement
assignees: ""
---

## 所属模块

- [ ] 模块 1：`sources`（信息源管理 · 采集层）
- [ ] 模块 2：`topics`（今日可写清单 · 整理层）
- [ ] 模块 3：`templates`（模板库 · 结构资产层）
- [ ] 模块 4：`studio`（成稿工作台 · 成稿层）
- [ ] 模块 5：`articles`（稿件与复盘列表 · 闭环层）
- [ ] 共享核心层 / 跨模块 RFC（需 `@tech-lead` 评审）

## 业务背景与流程映射

<!-- 说明该需求解决什么痛点，对应《图文线中台-流程与功能》中的哪一步（如：模板提炼流、日更主干第 1–8 步、插队旁路、成稿微循环） -->

## 功能拆解

### 后端改动（`backend/app/modules/<mod>/`）
- 接口路径与方法：
- 核心处理逻辑 / 规则约束：

### 前端改动（`frontend/src/modules/<mod>/`）
- 页面交互与状态流转：
- 跨模块深度链接（如有）：

## 共享契约影响评估

- 是否需要改动 `backend/app/core/models.py` / `llm.py` / `responses.py`？（是 / 否）
- 是否需要改动 `frontend/src/shared/types.ts` 或公共 UI 组件？（是 / 否）
- 若需要改动共享层，请说明受影响的模块及向后兼容方案：

## 验收标准（Acceptance Criteria）

- [ ] 标准 1：
- [ ] 标准 2：
- [ ] 在真实服务配置下可端到端演示并通过 `pytest` / `tsc --noEmit`
