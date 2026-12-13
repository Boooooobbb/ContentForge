import { apiRequestWithFallback } from '@/shared/api';
import { MOCK_ARTICLES, MOCK_TEMPLATES, MOCK_TOPICS } from '@/shared/mockData';
import type {
  Article,
  SeedPresetsResult,
  Template,
  TemplateCategory,
  TemplateDeconstructRequest,
  TemplateDeconstructResult,
  TemplateExtractRequest,
  TemplateExtractResult,
  TemplatePayload,
  TemplateStatus,
  TopicBriefing,
  TrialPreviewResult,
} from '@/shared/types';

export interface ApiResult<T> {
  data: T;
  fromMock: boolean;
}

let mockTemplatesStore: Template[] | null = null;

function getMockTemplates(): Template[] {
  if (!mockTemplatesStore) {
    mockTemplatesStore = MOCK_TEMPLATES.map((tpl) => ({
      ...tpl,
      title_formulas: [...tpl.title_formulas],
      opening_hook: { ...tpl.opening_hook },
      argument_slots: tpl.argument_slots.map((slot) => ({ ...slot })),
      forbidden_words: [...tpl.forbidden_words],
    }));
  }
  return mockTemplatesStore;
}

function nextTemplateId(items: ReadonlyArray<Template>): number {
  return items.reduce((max, item) => Math.max(max, item.id), 0) + 1;
}

export async function listTemplates(params?: {
  category?: TemplateCategory | 'all';
  status?: TemplateStatus | 'all';
}): Promise<ApiResult<Template[]>> {
  const search = new URLSearchParams();
  if (params?.category && params.category !== 'all') {
    search.set('category', params.category);
  }
  if (params?.status && params.status !== 'all') {
    search.set('status', params.status);
  }
  const queryStr = search.toString();
  const path = queryStr ? `/templates?${queryStr}` : '/templates';

  return apiRequestWithFallback<Template[]>(path, () =>
    getMockTemplates()
      .filter((tpl) => {
        if (params?.category && params.category !== 'all' && tpl.category !== params.category) {
          return false;
        }
        if (params?.status && params.status !== 'all' && tpl.status !== params.status) {
          return false;
        }
        return true;
      })
      .sort((a, b) => a.id - b.id),
  );
}

export async function createTemplate(payload: TemplatePayload): Promise<ApiResult<Template>> {
  return apiRequestWithFallback<Template>(
    '/templates',
    () => {
      const store = getMockTemplates();
      const now = new Date().toISOString();
      const created: Template = {
        ...payload,
        id: nextTemplateId(store),
        title_formulas: [...payload.title_formulas],
        opening_hook: { ...payload.opening_hook },
        argument_slots: payload.argument_slots.map((slot) => ({ ...slot })),
        forbidden_words: [...payload.forbidden_words],
        created_at: now,
        updated_at: now,
      };
      store.push(created);
      return created;
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateTemplate(
  templateId: number,
  payload: TemplatePayload,
): Promise<ApiResult<Template>> {
  return apiRequestWithFallback<Template>(
    `/templates/${templateId}`,
    () => {
      const store = getMockTemplates();
      const idx = store.findIndex((item) => item.id === templateId);
      const now = new Date().toISOString();
      const existing = idx >= 0 ? store[idx] : undefined;
      const updated: Template = {
        ...payload,
        id: templateId,
        title_formulas: [...payload.title_formulas],
        opening_hook: { ...payload.opening_hook },
        argument_slots: payload.argument_slots.map((slot) => ({ ...slot })),
        forbidden_words: [...payload.forbidden_words],
        created_at: existing?.created_at ?? now,
        updated_at: now,
      };
      if (idx >= 0) {
        store[idx] = updated;
      }
      return updated;
    },
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

export async function updateTemplateStatus(
  templateId: number,
  status: TemplateStatus,
): Promise<ApiResult<Template>> {
  return apiRequestWithFallback<Template>(
    `/templates/${templateId}/status`,
    () => {
      const store = getMockTemplates();
      const target = store.find((item) => item.id === templateId);
      if (!target) {
        throw new Error(`未找到 ID 为 ${templateId} 的模板`);
      }
      target.status = status;
      target.updated_at = new Date().toISOString();
      return { ...target };
    },
    {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    },
  );
}

export async function deleteTemplate(templateId: number): Promise<ApiResult<{ deleted: boolean }>> {
  return apiRequestWithFallback<{ deleted: boolean }>(
    `/templates/${templateId}`,
    () => {
      const store = getMockTemplates();
      const idx = store.findIndex((item) => item.id === templateId);
      if (idx >= 0) {
        store.splice(idx, 1);
      }
      return { deleted: true };
    },
    {
      method: 'DELETE',
    },
  );
}

export async function extractTemplateFromSamples(
  payload: TemplateExtractRequest,
): Promise<ApiResult<TemplateExtractResult>> {
  return apiRequestWithFallback<TemplateExtractResult>(
    '/templates/extract',
    () => {
      const sampleCount = payload.sample_articles.filter((s) => s.trim().length > 0).length;
      const categoryDefaults: Record<TemplateCategory, { name: string; hookType: string }> = {
        quick_comment: { name: '热点快评 · 3分钟看懂版', hookType: '反常识结论先行 + 事实锚点' },
        deep_dive: { name: '结构化深度拆解 · 机制剖面版', hookType: '现象反差切入 + 核心问题抛锚' },
        tool_review: { name: 'AI 工具实战评测 · 场景通关版', hookType: '真实痛点任务开场 + 结果前置' },
        opinion_clash: { name: '双面观点对垒 · 破除误区版', hookType: '主流共识挑战 + 立场亮明' },
      };
      const preset = categoryDefaults[payload.category];
      const highlightHint = payload.highlight_note?.trim()
        ? `结合你标注的亮点「${payload.highlight_note.trim()}」，`
        : '';

      return {
        suggested_name: preset.name,
        category: payload.category,
        title_formulas: [
          '【数字/反转】别再只看{表层热词}了，{事件对象}真正改变的是这 3 件事',
          '实测拆解：{产品/趋势}背后的底层逻辑，为什么大多数人用错了？',
          '{事件/现象}刷屏后：冷静看懂{关键指标}，普通团队该怎么跟进',
        ],
        opening_hook: {
          hook_type: preset.hookType,
          writing_instruction:
            '首段 3 句话内完成“事件事实 -> 反直觉判断 -> 读者收益承诺”，避免铺垫背景与宏大叙事，直接给出一个可核验的细节或数据锚点。',
          suggested_words: 120,
        },
        argument_slots: [
          {
            slot_name: '论点位 1：还原关键事实（去噪）',
            progression_logic: '先对齐核心事实与边界条件，剔除二手传播中的夸大说法',
            writing_guidance: '必须绑定原始素材中的时间、数据或原文表述，用 [1] 标注来源。',
          },
          {
            slot_name: '论点位 2：拆解真正的变化机制（深挖）',
            progression_logic: '从“发生了什么”推进到“为什么这次不一样 / 瓶颈卡在哪”',
            writing_guidance: '使用“表象 vs 实质”或“旧范式 vs 新范式”的对比结构展开，控制在 2–3 个小点。',
          },
          {
            slot_name: '论点位 3：给出可落地的判断框架或行动清单（迁移）',
            progression_logic: '把行业观察落回到目标读者的具体工作场景',
            writing_guidance: '提炼 2–3 条可立即执行的动作或避坑建议，严禁空泛喊口号。',
          },
        ],
        case_citation_rules:
          '所有数据、功能参数与引言必须来自关联原始素材，正文中以 [1]、[2] 显式标号；若素材未覆盖细节，宁可留白提示人工补充，严禁臆测补齐。',
        ending_action:
          '用一句凝练的长期判断收束全文，并附一个具体可回答的互动提问（引导读者在评论区分享自己的实操场景或投票站队）。',
        tone_style: '克制、清晰、像懂业务的一线同行复盘；短句为主，多用小标题与清单提升手机端可读性',
        forbidden_words: ['颠覆', '炸裂', '史诗级', '震惊', '弯道超车', '家人们', '重磅来袭'],
        case_preferences: '优先引用一手官方文档、真实工作流耗时对比、带具体前提条件的团队复盘案例',
        extraction_rationale: `${highlightHint}已对输入的 ${sampleCount} 篇标杆样文执行去内容化抽离（自动剥离具体人名、公司名与事件细节），提取出共同的“事实锚定 -> 机制反差 -> 行动迁移”三段式推进骨架，并预置本 IP 语气与禁用词供人工校准（骨皮分离）。`,
      };
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function runTemplateTrialPreview(
  templateId: number,
  topicId: number,
): Promise<ApiResult<TrialPreviewResult>> {
  return apiRequestWithFallback<TrialPreviewResult>(
    `/templates/${templateId}/trial-preview`,
    () => {
      const tpl = getMockTemplates().find((item) => item.id === templateId);
      const topic = MOCK_TOPICS.find((item) => item.id === topicId) ?? MOCK_TOPICS[0];
      const topicTitle = topic?.title ?? '近期热点话题';
      const slots = tpl?.argument_slots ?? [];

      return {
        preview_title: `别被表象带偏：深度拆解「${topicTitle.slice(0, 22)}」背后的 3 个真实信号`,
        preview_outline:
          slots.length > 0
            ? [
                `开头钩子（${tpl?.opening_hook.hook_type ?? '结论先行'} · 约 ${tpl?.opening_hook.suggested_words ?? 120} 字）`,
                ...slots.map((s) => `${s.slot_name}：${s.progression_logic}`),
                `结尾收束：${tpl?.ending_action.slice(0, 40) ?? '核心判断 + 评论区互动'}`,
              ]
            : ['开头钩子：反直觉切入', '事实核验与去噪', '核心机制拆解', '行动建议与互动结尾'],
        preview_opening: `过去 24 小时，「${topicTitle}」在圈内迅速刷屏 [1]。但如果你把情绪化的转发放在一边，只看原始信源里的几个关键数字，会发现大家讨论的重点其实偏了——真正值得一线团队立刻跟进的，不是新闻本身，而是它暴露出的工作流切换临界点 [2]。这篇文章我们不谈宏大趋势，直接把一手信息拆成 3 个可验证的判断。`,
        alignment_note: `试写结构与模板「${tpl?.name ?? `#${templateId}`}」的 ${slots.length || 3} 个论点位保持一致；未触发禁用词（${(tpl?.forbidden_words ?? []).slice(0, 4).join('、') || '无'}）；开头字数约 128 字，符合预设要求，可确认上线启用。`,
      };
    },
    {
      method: 'POST',
      body: JSON.stringify({ topic_id: topicId }),
    },
  );
}

export async function listTopicsForTrial(): Promise<ApiResult<TopicBriefing[]>> {
  return apiRequestWithFallback<TopicBriefing[]>('/topics?lite=true', () => [...MOCK_TOPICS]);
}

export async function fetchArticleById(articleId: number): Promise<ApiResult<Article | null>> {
  return apiRequestWithFallback<Article | null>(`/articles/${articleId}`, () => {
    const found = MOCK_ARTICLES.find((item) => item.id === articleId);
    return found ?? null;
  });
}

function guessMockCategory(text: string): TemplateCategory {
  if (/暴论|观点|终局|为什么|真相|反思/.test(text)) return 'opinion_clash';
  if (/实测|测评|耗时|步骤|对比|工具/.test(text)) return 'tool_review';
  if (text.length > 0 && text.length < 900) return 'quick_comment';
  return 'deep_dive';
}

export async function deconstructTemplateFromUrl(
  payload: TemplateDeconstructRequest,
): Promise<ApiResult<TemplateDeconstructResult>> {
  return apiRequestWithFallback<TemplateDeconstructResult>(
    '/templates/deconstruct-url',
    () => {
      const sampleText = [payload.manual_title, payload.manual_content, payload.url]
        .filter(Boolean)
        .join('\n');
      const category = payload.category_override ?? guessMockCategory(sampleText);
      const titles: Record<TemplateCategory, { name: string; hookType: string }> = {
        quick_comment: { name: '快讯速评·拆解骨架', hookType: '事实锚点 + 关键判断前置' },
        deep_dive: { name: '深度拆解·拆解骨架', hookType: '认知反差 + 机制解剖' },
        tool_review: { name: '工具实测·拆解骨架', hookType: '场景痛点开场 + 结论先行' },
        opinion_clash: { name: '观点对垒·拆解骨架', hookType: '常识挑战 + 立场声明' },
      };
      const meta = titles[category];
      const titleText =
        payload.manual_title?.trim() ||
        (payload.url ? '标杆公众号文章结构拆解样本' : '已导入文章结构样本');
      const highlightHint = payload.highlight_note?.trim()
        ? `（已纳入亮点备注「${payload.highlight_note.trim()}」）`
        : '';

      return {
        needs_manual_paste: false,
        blocked: false,
        fetch_error: null,
        source_mode: payload.source_article_id
          ? 'prefill_article'
          : payload.manual_content
            ? 'manual_paste'
            : 'url_fetch',
        article_info: {
          url: payload.url ?? '',
          title: titleText,
          author: payload.manual_content ? '手动投喂' : '公众号样本',
          publish_date: null,
          word_count: payload.manual_content ? payload.manual_content.length : 1850,
          paragraph_count: 14,
          heading_count: 4,
          image_count: 2,
          code_block_count: 0,
          headings: [
            { level: 2, text: '现象切入与核心冲突' },
            { level: 2, text: '底层机制拆解' },
            { level: 2, text: '关键前提与边界' },
            { level: 2, text: '可执行行动清单' },
          ],
          opening: payload.manual_content?.slice(0, 140) || '示例文章开篇导语摘录…',
          ending: '示例文章收尾与互动提问…',
        },
        genre_confidence: 0.82,
        category_reasons: [
          '文章采用结构化小标题分级推进，论证重心落在机制拆解而非单一消息播报',
          '中后段包含条件边界对比与落地建议清单，符合可复用结构特征',
        ],
        structure_map: [
          { original_section: '开篇导语与破题', abstract_role: meta.hookType },
          { original_section: '现象切入与核心冲突', abstract_role: '行业现象抛锚 + 主流误区纠偏' },
          { original_section: '底层机制拆解', abstract_role: '核心机制拆解与条件对比' },
          { original_section: '可执行行动清单', abstract_role: '收束判断 + 可执行检查清单' },
        ],
        pacing_notes: {
          opening_strategy: '前 3 句抛出反常识事实或核心结论，不铺陈过长背景',
          paragraph_rhythm: '短段快节奏推进，单段尽量控制在 3-4 行内',
          heading_style: '用可单独扫读的结论式小标题切分论述重心',
          ending_strategy: '一句凝练判断收尾，并留一个具体场景互动问题',
        },
        suggested_name: meta.name,
        category,
        title_formulas: [
          '【反差/判断】别再只看{表层热词}了，{对象}真正决定成败的是这 3 个变量',
          '拆解{方法/机制}的真实上限：什么场景提效，什么情况反而拖慢？',
        ],
        opening_hook: {
          hook_type: meta.hookType,
          writing_instruction:
            '首段 3 句话内点明现象与一线现实的反差，迅速亮明本文主判断与读者收益。',
          suggested_words: 120,
        },
        argument_slots: [
          {
            slot_name: '论点位 1：事实校准与问题定义',
            progression_logic: '先澄清被忽略的关键前提，把讨论拉回可验证现实',
            writing_guidance: '引用一手来源细节并以 [1] 标注，避免空泛概括。',
          },
          {
            slot_name: '论点位 2：核心机制拆解',
            progression_logic: '对比旧做法与新机制之间的成本/效率/效果差异',
            writing_guidance: '控制在 2-3 个清晰小点，给出明确前提与适用边界。',
          },
          {
            slot_name: '论点位 3：可迁移的落地建议',
            progression_logic: '将结构洞察转化为读者的下一步动作清单',
            writing_guidance: '给出 2-3 条具体执行建议或避坑检查项。',
          },
        ],
        case_citation_rules: '所有事实与数据均需来自关联素材并用 [1][2] 标注，严禁虚构。',
        ending_action: '用一句凝练判断收束全文，并在末尾提出一个贴合实际工作流的互动问题。',
        tone_style: '克制、务实、清晰的一线复盘口吻；多短句，少空泛形容词。',
        forbidden_words: ['颠覆一切', '震惊', '史诗级', '不转不是', '建议收藏'],
        case_preferences: '优先引用可追溯的一手材料、真实工作流耗时对比与条件明确的团队复盘。',
        extraction_rationale: `已完成原文去内容化拆解与 4 体裁判定${highlightHint}，已剥离具体专有名词，可直接进入校准。`,
        source_article_id: payload.source_article_id ?? null,
      };
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export async function seedPresetTemplates(): Promise<ApiResult<SeedPresetsResult>> {
  return apiRequestWithFallback<SeedPresetsResult>(
    '/templates/seed-presets',
    () => {
      const store = getMockTemplates();
      const now = new Date().toISOString();
      const presets: Array<Omit<Template, 'id' | 'created_at' | 'updated_at'>> = [
        {
          name: '热点快评·3分钟判断范式',
          category: 'quick_comment',
          target_ip: 'ContentForge IP',
          status: 'active',
          title_formulas: [
            '{对象}刚发布{核心动作}，真正值得注意的不是热搜而是这 2 点',
            '别被标题带偏：{事件}落地后的 3 个真实影响与边界',
          ],
          opening_hook: {
            hook_type: '核心影响判断前置',
            writing_instruction: '用 2-3 句话概括事件核心变化并直接点出对一线读者的影响。',
            suggested_words: 100,
          },
          argument_slots: [
            {
              slot_name: '变化要点提取',
              progression_logic: '剔除营销修辞，列出本次变化中最关键的 2-3 项实质能力',
              writing_guidance: '每条附一手事实或具体数据并标 [1][2]。',
            },
            {
              slot_name: '受益与受限人群判断',
              progression_logic: '明确谁最值得立刻跟进、谁暂时无需盲目切换',
              writing_guidance: '分别说明适配条件与当前局限。',
            },
          ],
          case_citation_rules: '只引用一手发布公告与实测结果并标注 [n]。',
          ending_action: '给出一句话结论，并邀请读者在评论区聊聊是否会立即试用。',
          tone_style: '信息密度高、冷静克制、直接切中重点，不夸大情绪。',
          forbidden_words: ['重磅炸弹', '颠覆一切', '彻底终结', '震惊'],
          case_preferences: '优先官方 changelog、关键规格对比与可核验数据。',
          extraction_rationale: '内置快讯速评体裁范式（适用新发布解读与短期趋势判断）。',
          source_article_id: null,
        },
        {
          name: '深度机制·五步拆解范式',
          category: 'deep_dive',
          target_ip: 'ContentForge IP',
          status: 'active',
          title_formulas: [
            '深度拆解：{现象}背后真正跑通的底层机制与 3 个关键前提',
            '为什么同样用{方法}，一线团队的结果差了 3 倍？',
          ],
          opening_hook: {
            hook_type: '现实痛点与机制反差切入',
            writing_instruction: '先点出常见误区与真实瓶颈之间的落差，再亮明本文的拆解框架。',
            suggested_words: 140,
          },
          argument_slots: [
            {
              slot_name: '表象与核心瓶颈校准',
              progression_logic: '把问题从表面症状推进到真正限制产出的环节',
              writing_guidance: '结合对比数据或工作流步骤还原难点。',
            },
            {
              slot_name: '底层机制逐层解剖',
              progression_logic: '按流程阶段或关键决策拆解新旧做法差异',
              writing_guidance: '保持每节一个清晰结论型小标题。',
            },
            {
              slot_name: '适用边界与迁移动作',
              progression_logic: '交代该机制何时有效、何时失效以及如何上手验证',
              writing_guidance: '列出 2-3 条可直接检查的落地步骤。',
            },
          ],
          case_citation_rules: '每个核心环节至少绑定 1 条可验证案例或公开数据 [1][2]。',
          ending_action: '汇总 3 条要点清单并邀请读者分享自己团队的卡点在哪一环。',
          tone_style: '沉稳扎实、逻辑递进清晰、像一线架构师复盘。',
          forbidden_words: ['颠覆', '史诗级', '无所不能', '建议收藏'],
          case_preferences: '优先具体工作流拆解、阶段耗时或成本结构案例。',
          extraction_rationale: '内置深度拆解体裁范式（适用机制分析与长文方法论）。',
          source_article_id: null,
        },
        {
          name: '工具实测·场景通关范式',
          category: 'tool_review',
          target_ip: 'ContentForge IP',
          status: 'active',
          title_formulas: [
            '实测 7 天后说真话：{工具类型}值不值得接进真实工作流？',
            '用{方法}跑通{具体任务}实录：省了多少时间，又踩了哪些坑',
          ],
          opening_hook: {
            hook_type: '真实测试任务 + 总体结论先行',
            writing_instruction: '开头交代测试任务、时间预算和直白结论，吸引同类场景读者。',
            suggested_words: 120,
          },
          argument_slots: [
            {
              slot_name: '测试条件与上手成本',
              progression_logic: '交待测试前提、投入成本与基础配置门槛',
              writing_guidance: '给出明确参数、步骤与客观限制。',
            },
            {
              slot_name: '核心场景实测表现',
              progression_logic: '展示最能体现能力边界的成功点与翻车点',
              writing_guidance: '如实记录耗时变化、人工返工率或失败样本。',
            },
            {
              slot_name: '替代方案与选用建议',
              progression_logic: '结合不同人群需求给出“立刻用 / 观望 / 不建议”判断',
              writing_guidance: '按场景分档给出建议，不做一刀切推荐。',
            },
          ],
          case_citation_rules: '实测环节必须保留具体测试条件与观察结果，不得编造跑分。',
          ending_action: '给出明确推荐分级，并请读者留言想继续测试的具体场景。',
          tone_style: '客观真诚、好坏都写、重实操细节，不堆砌宣传话术。',
          forbidden_words: ['完美无缺', '吊打一切', '最强工具', '躺赢'],
          case_preferences: '优先真实输入输出对比、失败边界记录与明确耗时。',
          extraction_rationale: '内置工具实测体裁范式（适用产品体验与工作流横评）。',
          source_article_id: null,
        },
        {
          name: '观点对垒·反转立论范式',
          category: 'opinion_clash',
          target_ip: 'ContentForge IP',
          status: 'active',
          title_formulas: [
            '为什么大家都在追{主流做法}，但我劝你先停下来看清这 3 件事',
            '关于{议题}的 3 个反向判断：多数共识可能正在过时',
          ],
          opening_hook: {
            hook_type: '直接挑战主流共识 + 抛出鲜明反论点',
            writing_instruction: '首段复述当下最普遍的做法，随后用一线事实给出相反立场。',
            suggested_words: 130,
          },
          argument_slots: [
            {
              slot_name: '共识盲区与前提失效点',
              progression_logic: '解释主流观点为什么看似合理却在当前环境下失效',
              writing_guidance: '用反常识案例或代价对比戳破表面共识。',
            },
            {
              slot_name: '反向主张的三条支撑依据',
              progression_logic: '从成本、长期复利或风险角度给出立论支撑',
              writing_guidance: '每条立场明确，同时承认相反观点的合理部分。',
            },
          ],
          case_citation_rules: '反驳共识必须配有真实反例与边界前提，避免单纯抬杠。',
          ending_action: '明确自己的选择倾向，并发起温和但有立场的评论区讨论。',
          tone_style: '犀利但不极端、判断鲜明且留有讨论空间。',
          forbidden_words: ['所有人都是错的', '蠢', '必死无疑', '绝对碾压'],
          case_preferences: '优先反直觉行业复盘、真实试错代价与正反对比案例。',
          extraction_rationale: '内置观点对垒体裁范式（适用行业思辨与误区纠偏）。',
          source_article_id: null,
        },
      ];
      const existingNames = new Set(store.map((item) => item.name));
      const inserted: Template[] = [];
      for (const preset of presets) {
        if (existingNames.has(preset.name)) continue;
        const created: Template = {
          ...preset,
          id: nextTemplateId(store),
          created_at: now,
          updated_at: now,
        };
        store.push(created);
        inserted.push(created);
      }
      return {
        inserted_count: inserted.length,
        skipped_count: presets.length - inserted.length,
        inserted,
        templates: [...store],
      };
    },
    { method: 'POST' },
  );
}
