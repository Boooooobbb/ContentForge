import { apiRequestWithFallback } from '@/shared/api';
import {
  MOCK_ARTICLES,
  MOCK_MATERIALS,
  MOCK_TEMPLATES,
  MOCK_TOPICS,
} from '@/shared/mockData';
import type {
  Article,
  ArticleAnnotation,
  ArticleStatus,
  CitationItem,
  DraftEditorialPlan,
  DraftQualityDimension,
  DraftQualityReport,
  DraftVariant,
  Material,
  StudioContext,
  StudioGeneratedImage,
  StudioImageConfig,
  Template,
  TopicBriefing,
  WeChatExportResult,
  WritingLengthPreset,
  WritingStylePreset,
} from '@/shared/types';
import { convertMarkdownToWechatHtml } from './wechatExport';

export interface GenerateImagePayload {
  article_id?: number | null;
  prompt: string;
  style: string;
  aspect_ratio: string;
  usage: string;
  alt_text: string;
}

const DEFAULT_IMAGE_CONFIG: StudioImageConfig = {
  mode: 'placeholder',
  configured: false,
  model: '',
  supported_ratios: [
    { value: '2.35:1', label: '2.35:1 公众号封面' },
    { value: '16:9', label: '16:9 横版插图' },
    { value: '4:3', label: '4:3 卡片配图' },
    { value: '1:1', label: '1:1 方形配图' },
  ],
  supported_styles: [
    { value: 'editorial_minimal', label: '编辑极简' },
    { value: 'tech_diagram', label: '信息概念图' },
    { value: 'warm_illustration', label: '暖调插画' },
    { value: 'photo_clean', label: '质感摄影' },
  ],
};

function buildOfflinePlaceholderSvg(
  prompt: string,
  ratio: string,
  styleLabel: string,
): { url: string; width: number; height: number } {
  const dims: Record<string, { w: number; h: number }> = {
    '2.35:1': { w: 1200, h: 510 },
    '16:9': { w: 1280, h: 720 },
    '4:3': { w: 1024, h: 768 },
    '1:1': { w: 1024, h: 1024 },
  };
  const { w, h } = dims[ratio] ?? { w: 1280, h: 720 };
  const esc = (s: string) =>
    s
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  const title = esc(prompt.trim().slice(0, 34) || 'AI 配图概念预览');
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect width="${w}" height="${h}" fill="#f4f1ea"/><rect x="24" y="24" width="${w - 48}" height="${h - 48}" rx="18" fill="#fdfbfa" stroke="#d1d1cd" stroke-width="2"/><text x="60" y="72" fill="#016a71" font-family="system-ui,sans-serif" font-size="18" font-weight="500">AI 生图占位预览 · 接入生图 API 后自动出图</text><text x="${w / 2}" y="${h / 2}" text-anchor="middle" fill="#27251e" font-family="system-ui,sans-serif" font-size="28" font-weight="500">${title}</text><text x="60" y="${h - 52}" fill="#92918b" font-family="system-ui,sans-serif" font-size="18">${esc(ratio)} · ${esc(styleLabel)}</text></svg>`;
  const bytes = new TextEncoder().encode(svg);
  let binary = '';
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return { url: `data:image/svg+xml;base64,${btoa(binary)}`, width: w, height: h };
}

export interface GenerateDraftPayload {
  topic_id: number;
  material_ids: number[];
  template_id: number;
  personal_viewpoint: string;
  length_preset?: WritingLengthPreset;
  style_preset?: WritingStylePreset;
  memory_id?: string;
}

export interface RegenerateArticlePayload {
  template_id?: number;
  personal_viewpoint?: string;
  instruction?: string;
  material_ids?: number[];
  length_preset?: WritingLengthPreset;
  style_preset?: WritingStylePreset;
  memory_id?: string;
}

export interface SaveArticlePayload {
  title: string;
  outline: string[];
  content_markdown: string;
  status: ArticleStatus;
  personal_viewpoint: string;
}

const FALLBACK_CLICHE_PHRASES = [
  '值得注意的是',
  '总而言之',
  '综上所述',
  '毫无疑问',
  '毋庸置疑',
  '不仅如此',
  '更重要的是',
  '与此同时',
  '显而易见',
  '众所周知',
  '是一把双刃剑',
  '带来了前所未有的',
  '赋能',
  '生态闭环',
  '全链路',
  '颗粒度',
];

function clampScore(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)));
}

function buildFallbackQualityReport(params: {
  title: string;
  titleOptions: string[];
  outline: string[];
  contentMarkdown: string;
  citations: CitationItem[];
  template?: Template | null;
  personalViewpoint?: string;
  lengthPreset?: WritingLengthPreset;
}): DraftQualityReport {
  const {
    title,
    titleOptions,
    outline,
    contentMarkdown,
    citations,
    template,
    personalViewpoint = '',
    lengthPreset = 'standard',
  } = params;

  const bodyOnly = contentMarkdown.split(/\n###\s*参考素材溯源/)[0] ?? contentMarkdown;
  const charCount = Array.from(bodyOnly.replace(/\s+/g, '')).length;
  const paragraphs = bodyOnly
    .split(/\n\s*\n/)
    .map((block) => block.trim())
    .filter(
      (block) =>
        block.length > 0 &&
        !/^#{1,6}\s/.test(block) &&
        !/^!\[.*\]\(.*\)$/.test(block) &&
        !/^-{3,}$/.test(block),
    )
    .map((block) => Array.from(block.replace(/\s+/g, '')).length);

  const paragraphCount = paragraphs.length;
  const avgParagraphChars =
    paragraphCount > 0
      ? Math.round(paragraphs.reduce((acc, n) => acc + n, 0) / paragraphCount)
      : 0;
  const maxParagraphChars = paragraphCount > 0 ? Math.max(...paragraphs) : 0;

  const maxRef = citations.length;
  const citedSet = new Set<number>();
  const invalidSet = new Set<number>();
  for (const match of bodyOnly.matchAll(/\[(\d+)\]/g)) {
    const idx = Number(match[1]);
    if (maxRef > 0 && idx >= 1 && idx <= maxRef) {
      citedSet.add(idx);
    } else if (maxRef > 0) {
      invalidSet.add(idx);
    }
  }
  const citedRefs = Array.from(citedSet).sort((a, b) => a - b);
  const invalidRefs = Array.from(invalidSet).sort((a, b) => a - b);
  const citationCoverage =
    maxRef > 0 ? Math.round((citedRefs.length / maxRef) * 100) / 100 : 0;

  const forbiddenWords = (template?.forbidden_words ?? []).filter(Boolean);
  const fullText = `${title}\n${bodyOnly}`;
  const clicheHits = FALLBACK_CLICHE_PHRASES.filter(
    (phrase) =>
      fullText.includes(phrase) &&
      !forbiddenWords.some((fw) => phrase.includes(fw) || fw.includes(phrase)),
  ).slice(0, 8);

  const antiAiScore = clampScore(95 - clicheHits.length * 9);
  const citationScore = clampScore(
    maxRef === 0
      ? 68
      : 62 + citationCoverage * 34 - invalidRefs.length * 12,
  );
  const headingCount = (bodyOnly.match(/^##\s+/gm) ?? []).length;
  const structureScore = clampScore(
    74 +
      Math.min(headingCount, 3) * 5 +
      (outline.length >= 3 ? 4 : 0) +
      (personalViewpoint.trim() ? 3 : 0),
  );

  const targetRanges: Record<WritingLengthPreset, [number, number]> = {
    concise: [650, 1350],
    standard: [950, 2150],
    deep: [1600, 3100],
  };
  const [minTarget] = targetRanges[lengthPreset];
  let readabilityScore = 92;
  if (avgParagraphChars > 160) readabilityScore -= 10;
  if (maxParagraphChars > 220) readabilityScore -= 12;
  if (paragraphCount < 3) readabilityScore -= 10;
  if (charCount < minTarget * 0.5) readabilityScore -= 6;
  readabilityScore = clampScore(readabilityScore);

  const exclamationCount = (bodyOnly.match(/[!！]/g) ?? []).length;
  const voiceScore = clampScore(
    90 +
      (personalViewpoint.trim() ? 4 : 0) -
      Math.max(0, exclamationCount - 3) * 4,
  );

  const uniqueTitles = new Set(titleOptions.map((t) => t.trim()).filter(Boolean)).size;
  const titleLen = Array.from(title.trim()).length;
  const hasPlaceholder = /[【】]/.test(title);
  const headlineScore = clampScore(
    84 +
      (uniqueTitles >= 3 ? 8 : uniqueTitles >= 2 ? 4 : 0) +
      (titleLen >= 10 && titleLen <= 36 ? 4 : -6) -
      (hasPlaceholder ? 14 : 0),
  );

  const dimensions: DraftQualityDimension[] = [
    {
      key: 'anti_ai_cliche',
      label: '去 AI 味',
      score: antiAiScore,
      note:
        clicheHits.length > 0
          ? `检测到 ${clicheHits.length} 处常见套话，建议替换为具体细节`
          : '行文克制自然，未发现明显 AI 套话',
    },
    {
      key: 'citation_grounding',
      label: '素材溯源',
      score: citationScore,
      note:
        maxRef > 0
          ? `覆盖 ${citedRefs.length}/${maxRef} 条参考素材${invalidRefs.length > 0 ? `，含 ${invalidRefs.length} 处越界编号` : ''}`
          : '当前未关联可溯源素材',
    },
    {
      key: 'structure_fit',
      label: '骨架融合',
      score: structureScore,
      note:
        headingCount >= 2
          ? `包含 ${headingCount} 处小节标题，与大纲节奏匹配`
          : '小节层次偏少，可补充清晰的分段小标题',
    },
    {
      key: 'mobile_readability',
      label: '排版节奏',
      score: readabilityScore,
      note:
        maxParagraphChars > 180
          ? `最长段落 ${maxParagraphChars} 字，手机端建议切短`
          : `均段 ${avgParagraphChars} 字，适合公众号手机端阅读`,
    },
    {
      key: 'voice_compliance',
      label: '观点合规',
      score: voiceScore,
      note: personalViewpoint.trim()
        ? '已融入个人切入立场，语气克制'
        : '语气平稳，可补充一句独立判断增强辨识度',
    },
    {
      key: 'headline_craft',
      label: '标题克制度',
      score: headlineScore,
      note:
        uniqueTitles >= 3
          ? `提供 ${uniqueTitles} 版备选标题，字数与克制度均衡`
          : '备选标题偏少，可再补充差异化角度',
    },
  ];

  const overallScore = clampScore(
    dimensions.reduce((acc, dim) => acc + dim.score, 0) / dimensions.length,
  );
  const grade =
    overallScore >= 92 ? 'A+' : overallScore >= 84 ? 'A' : overallScore >= 72 ? 'B' : 'C';

  const suggestions: string[] = [];
  if (clicheHits.length > 0) {
    suggestions.push('清理文中的过渡套话，改用具体场景、动作或数据直接承接。');
  }
  if (maxParagraphChars > 160) {
    suggestions.push('将超过 140 字的长段落拆成 60–110 字短段，减轻手机端压迫感。');
  }
  if (maxRef > 0 && citationCoverage < 1) {
    suggestions.push('仍有勾选素材未在正文引用，可核对并补齐句末 [n] 溯源编号。');
  }
  if (!personalViewpoint.trim()) {
    suggestions.push('可在开头或结尾补充一句你的独立判断，拉开与通稿的区分度。');
  }
  if (suggestions.length === 0) {
    suggestions.push('成稿结构、溯源与节奏整体均衡，可直接精修开头钩子后排版发布。');
  }

  const summary =
    grade === 'A+' || grade === 'A'
      ? `整体表现稳健，引用覆盖 ${Math.round(citationCoverage * 100)}%，均段 ${avgParagraphChars} 字，适合继续细节精修。`
      : `当前初稿骨架完整，建议重点优化${dimensions.slice().sort((a, b) => a.score - b.score)[0]?.label ?? '表达细节'}后再发布。`;

  return {
    overall_score: overallScore,
    grade,
    summary,
    char_count: charCount,
    paragraph_count: paragraphCount,
    avg_paragraph_chars: avgParagraphChars,
    max_paragraph_chars: maxParagraphChars,
    citation_coverage: citationCoverage,
    cited_refs: citedRefs,
    invalid_refs: invalidRefs,
    cliche_hits: clicheHits,
    forbidden_hits_scrubbed: 0,
    dimensions,
    suggestions: suggestions.slice(0, 3),
  };
}

function buildFallbackEditorialPlan(params: {
  topicTitle: string;
  angleSummary: string;
  outline: string[];
  citations: CitationItem[];
  personalViewpoint?: string;
}): DraftEditorialPlan {
  const { topicTitle, angleSummary, outline, citations, personalViewpoint = '' } = params;
  const coreThesis = personalViewpoint.trim()
    ? personalViewpoint.trim()
    : `围绕「${topicTitle}」，${angleSummary}。`;
  const readerTakeaway = `读完后能用一手素材核验核心结论，并带走一套可直接验证的下一步判断标准。`;
  const evidenceAllocation = outline.slice(0, 3).map((section, idx) => {
    const citation = citations[idx % Math.max(1, citations.length)];
    return {
      section,
      refs: citation ? [citation.ref_index] : [],
      key_fact: citation
        ? `${citation.source_name}：${citation.snippet.slice(0, 48)}`
        : '结合选题背景给出具体观察切口',
    };
  });
  return {
    core_thesis: coreThesis,
    reader_takeaway: readerTakeaway,
    evidence_allocation: evidenceAllocation,
  };
}

function enrichFallbackArticle(
  article: Article | null,
  topic: TopicBriefing | null,
  template: Template | null,
): Article | null {
  if (!article) return null;
  const topicTitle = topic?.title ?? article.topic_title ?? article.title;
  const enrichedVariants = article.draft_variants?.map((variant) => ({
    ...variant,
    quality_report:
      variant.quality_report ??
      buildFallbackQualityReport({
        title: variant.title,
        titleOptions: variant.title_options,
        outline: variant.outline,
        contentMarkdown: variant.content_markdown,
        citations: variant.citations,
        template,
        personalViewpoint: article.personal_viewpoint,
      }),
    editorial_plan:
      variant.editorial_plan ??
      buildFallbackEditorialPlan({
        topicTitle,
        angleSummary: variant.angle_summary,
        outline: variant.outline,
        citations: variant.citations,
        personalViewpoint: article.personal_viewpoint,
      }),
  }));
  const activeVariant = enrichedVariants?.find(
    (variant) => variant.id === article.selected_variant_id,
  );
  return {
    ...article,
    draft_variants: enrichedVariants,
    quality_report:
      article.quality_report ??
      activeVariant?.quality_report ??
      buildFallbackQualityReport({
        title: article.title,
        titleOptions: article.title_options,
        outline: article.outline,
        contentMarkdown: article.content_markdown,
        citations: article.citations,
        template,
        personalViewpoint: article.personal_viewpoint,
      }),
    editorial_plan:
      article.editorial_plan ??
      activeVariant?.editorial_plan ??
      buildFallbackEditorialPlan({
        topicTitle,
        angleSummary: '紧扣一手资料与可执行判断展开论证',
        outline: article.outline,
        citations: article.citations,
        personalViewpoint: article.personal_viewpoint,
      }),
  };
}

function buildFallbackStudioContext(params: {
  topicId?: number | null;
  articleId?: number | null;
}): StudioContext {
  const activeTemplates = MOCK_TEMPLATES.filter((t) => t.status === 'active');

  let article: Article | null = null;
  if (params.articleId != null) {
    article = MOCK_ARTICLES.find((a) => a.id === params.articleId) ?? null;
  }

  let topic: TopicBriefing | null = null;
  if (params.topicId != null) {
    topic = MOCK_TOPICS.find((t) => t.id === params.topicId) ?? null;
  } else if (article?.topic_id != null) {
    const articleTopicId = article.topic_id;
    topic = MOCK_TOPICS.find((t) => t.id === articleTopicId) ?? null;
  } else {
    topic =
      MOCK_TOPICS.find((t) => t.status !== 'ignored') ?? MOCK_TOPICS[0] ?? null;
  }

  if (!article && topic) {
    const resolvedTopicId = topic.id;
    article = MOCK_ARTICLES.find((a) => a.topic_id === resolvedTopicId) ?? null;
  }

  const linkedMaterials: Material[] = topic?.materials ?? [];
  const seenIds = new Set<number>();
  const availableMaterials: Material[] = [];
  for (const m of [...linkedMaterials, ...MOCK_MATERIALS]) {
    if (!seenIds.has(m.id)) {
      seenIds.add(m.id);
      availableMaterials.push(m);
    }
  }

  const citedIds = (article?.citations ?? [])
    .map((c) => c.material_id)
    .filter((id): id is number => typeof id === 'number');

  const selectedMaterialIds =
    citedIds.length > 0
      ? citedIds
      : linkedMaterials.length > 0
        ? linkedMaterials.map((m) => m.id)
        : availableMaterials.slice(0, 2).map((m) => m.id);

  const recommendedTemplateId =
    article?.template_id ??
    topic?.recommended_template_id ??
    activeTemplates[0]?.id ??
    null;

  const matchedTemplate =
    activeTemplates.find((t) => t.id === recommendedTemplateId) ?? null;

  return {
    topic,
    available_materials: availableMaterials,
    selected_material_ids: selectedMaterialIds,
    active_templates: activeTemplates,
    recommended_template_id: recommendedTemplateId,
    article: enrichFallbackArticle(article, topic, matchedTemplate),
  };
}

function buildFallbackDraftArticle(
  topic: TopicBriefing | null,
  materials: Material[],
  template: Template | null,
  personalViewpoint: string,
  options?: {
    existingArticle?: Article | null;
    instruction?: string;
    lengthPreset?: WritingLengthPreset;
    stylePreset?: WritingStylePreset;
  },
): Article {
  const nowIso = new Date().toISOString();
  const topicTitle = topic?.title ?? '今日热点选题';
  const usedMaterials = materials.length > 0 ? materials : MOCK_MATERIALS.slice(0, 2);

  const citations: CitationItem[] = usedMaterials.map((mat, idx) => ({
    ref_index: idx + 1,
    material_id: mat.id,
    title: mat.title,
    url: mat.url,
    source_name: mat.source_name,
    snippet: (mat.summary || mat.content).slice(0, 120),
  }));

  const tplName = template?.name ?? '标准结构模板';
  const formulas = template?.title_formulas ?? [
    `深度拆解：${topicTitle}，普通团队真正该关注的 3 个信号`,
    `${topicTitle}刷屏背后：别只看热闹，看懂这层逻辑才不掉队`,
    `实测与复盘：${topicTitle}如何直接落地到你的日常工作流？`,
  ];

  const titleOptions = [
    formulas[0]?.includes('【')
      ? `${topicTitle}：${formulas[0].replace(/【[^】]+】/g, '核心观察')}`
      : `${topicTitle}：一手资料揭示了哪些变化？`,
    `深度拆解｜${topicTitle}，现有证据支持哪些结论？`,
    personalViewpoint.trim()
      ? `${topicTitle}：${personalViewpoint.trim().slice(0, 22)}`
      : `实操指南：关于「${topicTitle}」，今天就能复用的 3 步动作`,
  ];

  const slots = template?.argument_slots ?? [
    {
      slot_name: '事实锚定与现象还原',
      progression_logic: '先交代核心事件与数据，拒绝空泛议论',
      writing_guidance: '引用一手来源并标注编号',
    },
    {
      slot_name: '底层机制拆解',
      progression_logic: '拆清变化发生的真实原因与边界条件',
      writing_guidance: '对比传统方案与新方案差异',
    },
    {
      slot_name: '团队落地动作清单',
      progression_logic: '给出可执行、低门槛的下一步操作',
      writing_guidance: '控制篇幅，给明确动作项',
    },
  ];

  const outline = [
    `开头钩子（${template?.opening_hook.hook_type ?? '痛点/反差引入'}）`,
    ...slots.map((s, idx) => `论点 ${idx + 1}：${s.slot_name}`),
    `结尾动作：${template?.ending_action || '引导评论交流与收藏转发'}`,
  ];

  const ref1 = citations[0] ? `[1]` : '';
  const ref2 = citations[1] ? `[2]` : ref1;
  const mat1 = usedMaterials[0];
  const mat2 = usedMaterials[1] ?? usedMaterials[0];

  const viewpointBlock = personalViewpoint.trim()
    ? `> **核心观点切入**：${personalViewpoint.trim()}\n\n`
    : '';

  const instructionBlock = options?.instruction?.trim()
    ? `> **微循环调优补充**：本版已按指令「${options.instruction.trim()}」重点强化论证节奏与案例锚定。\n\n`
    : '';

  const slotSections = slots
    .map((slot, index) => {
      const targetMat = usedMaterials[index % usedMaterials.length];
      const refTag = `[${(index % usedMaterials.length) + 1}]`;
      return [
        `## ${index + 1}. ${slot.slot_name}`,
        '',
        `结合最新一线素材来看，${targetMat.title} 给出了非常具体的事实切口：${targetMat.summary || targetMat.content.slice(0, 140)} ${refTag}。`,
        '',
        `按照「${slot.progression_logic}」的推进逻辑，我们拆开来看三个可验证的细节：`,
        `- **事实依据**：来源于 ${targetMat.source_name} 的一手披露，明确指向当前阶段的核心瓶颈 ${refTag}；`,
        `- **实操判断**：${slot.writing_guidance}，避免停留在泛泛而谈的概念层；`,
        `- **可执行动作**：先用最小样本跑通闭环，再决定是否全量推广。`,
      ].join('\n');
    })
    .join('\n\n');

  const contentMarkdown = [
    `围绕「${topicTitle}」，先看原始资料记录了什么：${mat1.summary || mat1.content.slice(0, 110)} ${ref1}。再对照 ${mat2.source_name} 的报道 ${ref2}。`,
    '',
    viewpointBlock + instructionBlock + `沿着「${tplName}」的结构，先核对事实、再追问原因，最后讨论这些发现适用的条件。`,
    '',
    slotSections,
    '',
    '## 写在最后',
    '',
    `${template?.ending_action || '如果这篇拆解帮你想清了下一步动作，欢迎点赞收藏，也欢迎在评论区聊聊你团队目前卡在哪个环节。'}`,
  ].join('\n');

  const opinionTitle = `${topicTitle}：先问清代价，再决定要不要跟进`;
  const checklistTitle = `${topicTitle}实战清单：从一个小试验开始`;
  const rawVariants: DraftVariant[] = [
    {
      id: 'var_1',
      label: '方案 A · 事实深挖版',
      angle_summary: '紧扣一手数据与一线案例，层层剖析底层因果与行业拐点',
      title: titleOptions[0],
      title_options: titleOptions,
      outline,
      content_markdown: contentMarkdown,
      citations,
    },
    {
      id: 'var_2',
      label: '方案 B · 观点犀利版',
      angle_summary: '反常识判断开篇切入，强化立场张力与独立洞察',
      title: opinionTitle,
      title_options: [opinionTitle, `${topicTitle}的热度，能证明多少实际价值？`, `关于「${topicTitle}」，我会先验证这个前提`],
      outline: ['开篇亮出判断', '用来源检验正反观点', '给出我的判断标准'],
      content_markdown: [
        `如果只能用一个问题判断「${topicTitle}」值不值得跟进，我会问：它究竟解决了哪个反复发生的问题？把需要投入的时间也算进去，答案往往比热搜标题更有用。`,
        `## 先把主张放到事实里检验\n\n${mat1.summary || mat1.content.slice(0, 140)} ${ref1}。这条材料给了一个观察起点。它能否代表你的场景，还要对照 ${mat2.source_name} 披露的条件 ${ref2}。`,
        `## 什么证据会让我改变判断？\n\n${viewpointBlock}${instructionBlock}记录一个已经存在的瓶颈，用同一个任务做前后对照。若收益只在演示环境出现，就把试验结果和限制一起写进结论。`,
      ].join('\n\n'),
      citations,
    },
    {
      id: 'var_3',
      label: '方案 C · 实战清单版',
      angle_summary: '聚焦读者高频痛点与可执行步骤，突出避坑与落地清单',
      title: checklistTitle,
      title_options: [checklistTitle, `跟进「${topicTitle}」之前，请核对这 3 步`, `给执行团队的「${topicTitle}」试行指南`],
      outline: ['确定试验任务与基线', '用素材校准试验条件', '复盘结果并明确下一步'],
      content_markdown: [
        `手头有个重复任务，想借「${topicTitle}」试试新流程？挑一个小任务，用下面三步记录过程，方便团队复盘时决定是否继续。`,
        `## 1. 选任务，记录基线\n\n- 写下当前做法、耗时和交付标准。\n- 参照《${mat1.title}》里描述的场景 ${ref1}，记下与你的任务不同的前提。`,
        `## 2. 用同一输入跑一遍\n\n- 对照 ${mat2.source_name} 提到的条件 ${ref2}，先排除缺少权限或输入的问题。\n- 用原标准复核结果，单独记录返工时间。`,
        `## 3. 用结果决定下一步\n\n${viewpointBlock}${instructionBlock}- 把产出、耗时和未解决的问题写入复盘。\n- 达到交付标准后，再挑一个不同的样本验证结果。`,
      ].join('\n\n'),
      citations,
    },
  ];

  const draftVariants: DraftVariant[] = rawVariants.map((variant) => ({
    ...variant,
    quality_report: buildFallbackQualityReport({
      title: variant.title,
      titleOptions: variant.title_options,
      outline: variant.outline,
      contentMarkdown: variant.content_markdown,
      citations: variant.citations,
      template,
      personalViewpoint,
      lengthPreset: options?.lengthPreset,
    }),
    editorial_plan: buildFallbackEditorialPlan({
      topicTitle,
      angleSummary: variant.angle_summary,
      outline: variant.outline,
      citations: variant.citations,
      personalViewpoint,
    }),
  }));

  const primaryVariant = draftVariants[0];
  const prev = options?.existingArticle ?? null;

  return {
    id: prev?.id ?? Date.now(),
    topic_id: topic?.id ?? prev?.topic_id ?? null,
    template_id: template?.id ?? prev?.template_id ?? null,
    topic_title: topic?.title ?? prev?.topic_title ?? null,
    template_name: template?.name ?? prev?.template_name ?? null,
    template_category: template?.category ?? prev?.template_category ?? null,
    title: titleOptions[0],
    title_options: titleOptions,
    outline,
    content_markdown: contentMarkdown,
    citations,
    draft_variants: draftVariants,
    selected_variant_id: 'var_1',
    annotations: [],
    quality_report: primaryVariant?.quality_report ?? null,
    editorial_plan: primaryVariant?.editorial_plan ?? null,
    personal_viewpoint: personalViewpoint,
    status: prev?.status ?? 'draft',
    publish_url: prev?.publish_url ?? '',
    self_rating: prev?.self_rating ?? null,
    review_note: prev?.review_note ?? '',
    generation_count: prev ? prev.generation_count + 1 : 1,
    created_at: prev?.created_at ?? nowIso,
    updated_at: nowIso,
  };
}

export async function fetchStudioContext(params: {
  topicId?: number | null;
  articleId?: number | null;
  includeRecentContent?: boolean;
}): Promise<{ data: StudioContext; fromMock: boolean }> {
  const search = new URLSearchParams();
  if (params.topicId != null) {
    search.set('topic_id', String(params.topicId));
  }
  if (params.articleId != null) {
    search.set('article_id', String(params.articleId));
  }
  search.set(
    'include_recent_content',
    params.includeRecentContent === true ? 'true' : 'false',
  );
  const qs = search.toString();
  const path = qs ? `/studio/context?${qs}` : '/studio/context';
  return apiRequestWithFallback<StudioContext>(path, () =>
    buildFallbackStudioContext(params),
  );
}

export async function fetchTopicsForStudio(): Promise<{
  data: TopicBriefing[];
  fromMock: boolean;
}> {
  return apiRequestWithFallback<TopicBriefing[]>('/topics?lite=true', () => MOCK_TOPICS);
}

export async function fetchStudioMaterialDetail(
  materialId: number,
): Promise<{ data: Material | null; fromMock: boolean }> {
  return apiRequestWithFallback<Material | null>(
    `/sources/materials/${materialId}`,
    () => MOCK_MATERIALS.find((item) => item.id === materialId) ?? null,
  );
}

export async function generateStudioDraft(
  payload: GenerateDraftPayload,
  fallbackDeps: {
    topic: TopicBriefing | null;
    materials: Material[];
    template: Template | null;
  },
): Promise<{ data: Article; fromMock: boolean }> {
  return apiRequestWithFallback<Article>(
    '/studio/generate',
    () =>
      buildFallbackDraftArticle(
        fallbackDeps.topic,
        fallbackDeps.materials,
        fallbackDeps.template,
        payload.personal_viewpoint,
        {
          lengthPreset: payload.length_preset,
          stylePreset: payload.style_preset,
        },
      ),
    {
      method: 'POST',
      body: JSON.stringify({ ...payload, variant_count: 3 }),
    },
  );
}

export async function regenerateStudioArticle(
  articleId: number,
  payload: RegenerateArticlePayload,
  fallbackDeps: {
    existingArticle: Article;
    topic: TopicBriefing | null;
    materials: Material[];
    template: Template | null;
  },
): Promise<{ data: Article; fromMock: boolean }> {
  return apiRequestWithFallback<Article>(
    `/studio/articles/${articleId}/regenerate`,
    () =>
      buildFallbackDraftArticle(
        fallbackDeps.topic,
        fallbackDeps.materials,
        fallbackDeps.template,
        payload.personal_viewpoint ?? fallbackDeps.existingArticle.personal_viewpoint,
        {
          existingArticle: fallbackDeps.existingArticle,
          instruction: payload.instruction,
          lengthPreset: payload.length_preset,
          stylePreset: payload.style_preset,
        },
      ),
    {
      method: 'POST',
      body: JSON.stringify({ ...payload, variant_count: 3 }),
    },
  );
}

export async function saveStudioArticle(
  articleId: number,
  payload: SaveArticlePayload,
  existingArticle: Article,
): Promise<{ data: Article; fromMock: boolean }> {
  return apiRequestWithFallback<Article>(
    `/studio/articles/${articleId}`,
    () => syncActiveVariant({
      ...existingArticle,
      ...payload,
      updated_at: new Date().toISOString(),
    }),
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  );
}

function syncActiveVariant(article: Article): Article {
  const { title, title_options, outline, content_markdown } = article;
  return {
    ...article,
    draft_variants: article.draft_variants?.map((variant) =>
      variant.id === article.selected_variant_id
        ? { ...variant, title, title_options, outline, content_markdown }
        : variant,
    ),
  };
}

export async function selectStudioArticleVariant(
  articleId: number,
  payload: {
    variant_id: string;
    current_title?: string;
    current_title_options?: string[];
    current_outline?: string[];
    current_content_markdown?: string;
  },
  existingArticle: Article,
): Promise<{ data: Article; fromMock: boolean }> {
  return apiRequestWithFallback<Article>(
    `/studio/articles/${articleId}/select-variant`,
    () => {
      const updated = syncActiveVariant({
        ...existingArticle,
        title: payload.current_title ?? existingArticle.title,
        title_options: payload.current_title_options ?? existingArticle.title_options,
        outline: payload.current_outline ?? existingArticle.outline,
        content_markdown: payload.current_content_markdown ?? existingArticle.content_markdown,
      });
      const next = updated.draft_variants?.find((variant) => variant.id === payload.variant_id);
      if (!next) throw new Error('未找到要采用的初稿方案');
      return {
        ...updated,
        selected_variant_id: next.id,
        title: next.title,
        title_options: next.title_options,
        outline: next.outline,
        content_markdown: next.content_markdown,
        citations: next.citations,
        quality_report:
          next.quality_report !== undefined
            ? next.quality_report
            : updated.quality_report,
        editorial_plan:
          next.editorial_plan !== undefined
            ? next.editorial_plan
            : updated.editorial_plan,
        updated_at: new Date().toISOString(),
      };
    },
    { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function fetchStudioArticleAnnotations(
  articleId: number,
  fallbackAnnotations: ArticleAnnotation[] = [],
): Promise<{ data: ArticleAnnotation[]; fromMock: boolean }> {
  return apiRequestWithFallback(
    `/studio/articles/${articleId}/annotations`,
    () => fallbackAnnotations,
  );
}

export interface CreateAnnotationPayload {
  selected_text: string;
  start_offset: number;
  end_offset: number;
  comment: string;
  variant_id?: string | null;
}

export async function createStudioArticleAnnotation(
  articleId: number,
  payload: CreateAnnotationPayload,
): Promise<{ data: ArticleAnnotation; fromMock: boolean }> {
  return apiRequestWithFallback<ArticleAnnotation>(
    `/studio/articles/${articleId}/annotations`,
    () => {
      const now = new Date().toISOString();
      return {
        ...payload,
        id: `ann_${globalThis.crypto?.randomUUID?.() ?? `${Date.now()}_${Math.random().toString(36).slice(2)}`}`,
        variant_id: payload.variant_id ?? '',
        comment: payload.comment.trim(),
        status: 'open',
        revised_text: '',
        revision_reason: '',
        created_at: now,
        updated_at: now,
      };
    },
    { method: 'POST', body: JSON.stringify(payload) },
  );
}

function annotationPath(articleId: number, annotationId: string): string {
  return `/studio/articles/${articleId}/annotations/${encodeURIComponent(annotationId)}`;
}

export async function deleteStudioArticleAnnotation(
  articleId: number,
  annotationId: string,
  existingAnnotations: ArticleAnnotation[] = [],
): Promise<{ data: { deleted: boolean; id: string; annotations: ArticleAnnotation[] }; fromMock: boolean }> {
  try {
    return await apiRequestWithFallback(
      annotationPath(articleId, annotationId),
      () => ({
        deleted: existingAnnotations.some((item) => item.id === annotationId),
        id: annotationId,
        annotations: existingAnnotations.filter((item) => item.id !== annotationId),
      }),
      { method: 'DELETE' },
    );
  } catch (error) {
    const latest = await fetchStudioArticleAnnotations(articleId).catch(() => null);
    if (!latest || latest.fromMock || latest.data.some((item) => item.id === annotationId)) throw error;
    return { data: { deleted: true, id: annotationId, annotations: latest.data }, fromMock: false };
  }
}

// Studio's API counts Unicode code points; DOM selections and JS slices count UTF-16 units.
export function toStudioOffset(text: string, index: number): number {
  return Array.from(text.slice(0, index)).length;
}

export function findNearestTextRange(text: string, excerpt: string, expectedIndex: number) {
  if (!excerpt) return null;
  if (text.slice(expectedIndex, expectedIndex + excerpt.length) === excerpt) {
    return { start: expectedIndex, end: expectedIndex + excerpt.length };
  }
  const before = expectedIndex > 0 ? text.lastIndexOf(excerpt, expectedIndex - 1) : -1;
  const after = text.indexOf(excerpt, expectedIndex);
  const index = before >= 0 && (after < 0 || expectedIndex - before <= after - expectedIndex)
    ? before
    : after;
  return index < 0 ? null : { start: index, end: index + excerpt.length };
}

export function resolveStudioAnnotationRange(markdown: string, annotation: ArticleAnnotation) {
  let expectedIndex = 0;
  let characterIndex = 0;
  for (const character of markdown) {
    if (characterIndex === annotation.start_offset) break;
    expectedIndex += character.length;
    characterIndex += 1;
  }
  const excerpt = annotation.status === 'applied' ? annotation.revised_text : annotation.selected_text;
  return findNearestTextRange(markdown, excerpt, expectedIndex);
}

function reviseFallbackSelection(text: string, comment: string, citations: CitationItem[]) {
  const leading = text.match(/^\s*/)?.[0] ?? '';
  const trailing = text.match(/\s*$/)?.[0] ?? '';
  const original = text.trim();
  let revised = original
    .replace(/需要指出的是[，,]?|值得注意的是[，,]?|在某种程度上[，,]?/g, '')
    .replace(/毫无疑问[，,]?|(?:十分|极其)(?=明确|重要|显著|复杂|严重)/g, '')
    .replace(/进行分析/g, '分析')
    .replace(/进行核对/g, '核对');
  let reason = '精简选段表述，保留原意与引用。';

  if (/清单|列表|分点/.test(comment)) {
    const lines = revised.match(/[^。！？\n]+[。！？]?/g) ?? [revised];
    revised = lines.map((line) => `- ${line.trim().replace(/^[-*+]\s+/, '')}`).join('\n');
    reason = '把选段拆成逐条可读的清单。';
  } else if (/数据|论据|案例|证据/.test(comment)) {
    const evidence = citations.find((citation) => citation.snippet && revised.includes(`[${citation.ref_index}]`))
      ?? citations.find((citation) => citation.snippet);
    const excerpt = evidence?.snippet.trim().slice(0, 100);
    revised += excerpt && evidence
      ? ` 参考资料记录：${excerpt} [${evidence.ref_index}]`
      : ' 可用实际结果与记录的基线对照，核实这一判断。';
    reason = '补充可核验的依据或核对方法。';
  } else if (/张力|犀利|开头/.test(comment)) {
    revised = `最值得追问的是什么？${revised}`;
    reason = '在选段开头加入明确的问题，突出阅读重点。';
  } else if (/克制|中立|客观/.test(comment)) {
    revised = revised.replace(/必然|一定会/g, '可能').replace(/彻底/g, '');
    if (revised === original) revised = `从现有信息来看，${revised}`;
    reason = '收紧判断范围，减少绝对化用语。';
  } else if (revised === original) {
    revised = /[；;]/.test(revised)
      ? revised.replace(/[；;]/g, '。')
      : `简单来说，${revised}`;
  }
  return {
    revisedText: leading + (revised.trim() || original) + trailing,
    reason: `离线改写：${reason}`,
  };
}

function applyFallbackAnnotation(
  article: Article,
  annotations: ArticleAnnotation[],
  annotation: ArticleAnnotation,
  markdown: string,
  comment: string,
) {
  const range = resolveStudioAnnotationRange(markdown, annotation);
  if (!range) throw new Error('未能在当前正文中定位到标注片段，请重新选中文本后添加标注');

  const { revisedText, reason } = reviseFallbackSelection(annotation.selected_text, comment, article.citations);
  const start = toStudioOffset(markdown, range.start);
  const oldEnd = toStudioOffset(markdown, range.end);
  const newEnd = start + Array.from(revisedText).length;
  const delta = newEnd - oldEnd;
  const updatedAt = new Date().toISOString();
  const applied: ArticleAnnotation = {
    ...annotation,
    comment,
    status: 'applied',
    start_offset: start,
    end_offset: newEnd,
    revised_text: revisedText,
    revision_reason: reason,
    updated_at: updatedAt,
  };
  const nextAnnotations = annotations.map((item) => {
    if (item.id === annotation.id) return applied;
    if ((item.variant_id || '') !== (annotation.variant_id || '') || item.status !== 'open' || item.start_offset < oldEnd || delta === 0) {
      return item;
    }
    return {
      ...item,
      start_offset: item.start_offset + delta,
      end_offset: item.end_offset + delta,
      updated_at: updatedAt,
    };
  });
  return {
    article: syncActiveVariant({
      ...article,
      content_markdown: markdown.slice(0, range.start) + revisedText + markdown.slice(range.end),
      annotations: nextAnnotations,
      updated_at: updatedAt,
    }),
    annotation: applied,
    annotations: nextAnnotations,
  };
}

export async function applyStudioArticleAnnotation(
  articleId: number,
  annotationId: string,
  payload: { content_markdown?: string; comment?: string },
  existingArticle: Article,
  existingAnnotations: ArticleAnnotation[] = existingArticle.annotations ?? [],
): Promise<{ data: { article: Article; annotation: ArticleAnnotation; annotations: ArticleAnnotation[] }; fromMock: boolean }> {
  return apiRequestWithFallback(
    `${annotationPath(articleId, annotationId)}/apply`,
    () => {
      const annotation = existingAnnotations.find((item) => item.id === annotationId);
      if (!annotation || annotation.status !== 'open') throw new Error('未找到待修改的标注');
      if (existingArticle.selected_variant_id && annotation.variant_id !== existingArticle.selected_variant_id) {
        throw new Error('请先切换到该标注所属的初稿方案');
      }
      return applyFallbackAnnotation(
        existingArticle,
        existingAnnotations,
        annotation,
        payload.content_markdown ?? existingArticle.content_markdown,
        payload.comment?.trim() || annotation.comment,
      );
    },
    { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function applyAllStudioArticleAnnotations(
  articleId: number,
  payload: { content_markdown?: string; variant_id?: string | null },
  existingArticle: Article,
  existingAnnotations: ArticleAnnotation[] = existingArticle.annotations ?? [],
): Promise<{ data: { article: Article; annotations: ArticleAnnotation[]; applied_count: number; skipped_ids: string[] }; fromMock: boolean }> {
  return apiRequestWithFallback(
    `/studio/articles/${articleId}/annotations/apply-all`,
    () => {
      const variantId = payload.variant_id ?? existingArticle.selected_variant_id ?? '';
      const skippedIds: string[] = [];
      let article = existingArticle;
      let annotations = existingAnnotations;
      let markdown = payload.content_markdown ?? article.content_markdown;
      const pending = existingAnnotations
        .filter((item) => item.status === 'open' && (item.variant_id || '') === variantId)
        .map((item) => ({ id: item.id, start: resolveStudioAnnotationRange(markdown, item)?.start ?? markdown.length }))
        .sort((a, b) => a.start - b.start);
      for (const { id } of pending) {
        const annotation = annotations.find((item) => item.id === id);
        if (!annotation || !resolveStudioAnnotationRange(markdown, annotation)) {
          skippedIds.push(id);
          continue;
        }
        ({ article, annotations } = applyFallbackAnnotation(article, annotations, annotation, markdown, annotation.comment));
        markdown = article.content_markdown;
      }
      return {
        article,
        annotations,
        applied_count: pending.length - skippedIds.length,
        skipped_ids: skippedIds,
      };
    },
    { method: 'POST', body: JSON.stringify(payload) },
  );
}

export async function exportStudioArticleWechat(
  articleId: number,
  localDraft: {
    title: string;
    content_markdown: string;
    citations: CitationItem[];
  },
): Promise<{ data: WeChatExportResult; fromMock: boolean }> {
  return apiRequestWithFallback<WeChatExportResult>(
    `/studio/articles/${articleId}/export-wechat`,
    () =>
      convertMarkdownToWechatHtml(
        localDraft.title,
        localDraft.content_markdown,
        localDraft.citations,
      ),
    {
      method: 'POST',
    },
  );
}

export async function fetchStudioImageConfig(): Promise<{
  data: StudioImageConfig;
  fromMock: boolean;
}> {
  return apiRequestWithFallback<StudioImageConfig>(
    '/studio/image-config',
    () => DEFAULT_IMAGE_CONFIG,
  );
}

export async function fetchStudioArticleImages(articleId: number): Promise<{
  data: StudioGeneratedImage[];
  fromMock: boolean;
}> {
  return apiRequestWithFallback<StudioGeneratedImage[]>(
    `/studio/articles/${articleId}/images`,
    () => [],
  );
}

export async function generateStudioImage(
  payload: GenerateImagePayload,
): Promise<{ data: StudioGeneratedImage; fromMock: boolean }> {
  const styleLabel =
    DEFAULT_IMAGE_CONFIG.supported_styles.find((s) => s.value === payload.style)
      ?.label ?? '编辑极简';
  return apiRequestWithFallback<StudioGeneratedImage>(
    '/studio/generate-image',
    () => {
      const svg = buildOfflinePlaceholderSvg(
        payload.prompt,
        payload.aspect_ratio,
        styleLabel,
      );
      const safeAlt = (payload.alt_text || payload.prompt)
        .trim()
        .slice(0, 60)
        .replace(/[[\]]/g, '');
      return {
        id: `img_mock_${Date.now()}`,
        article_id: payload.article_id ?? null,
        provider: 'placeholder',
        is_placeholder: true,
        image_url: svg.url,
        prompt: payload.prompt.trim(),
        revised_prompt: payload.prompt.trim(),
        style: payload.style,
        aspect_ratio: payload.aspect_ratio,
        usage: payload.usage,
        width: svg.width,
        height: svg.height,
        alt_text: safeAlt || '文章配图',
        markdown_snippet: `![${safeAlt || '文章配图'}](${svg.url})`,
        notice: '当前处于生图 API 预留占位模式；后续配置专门生图接口后即可直接出图。',
        created_at: new Date().toISOString(),
      };
    },
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}
