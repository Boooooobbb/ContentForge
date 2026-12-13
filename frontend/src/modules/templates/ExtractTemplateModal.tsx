import { useEffect, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  FileText,
  FlaskConical,
  Link2,
  ListChecks,
  Play,
  RotateCcw,
  Save,
  Sparkles,
} from 'lucide-react';
import { Badge, Button, Modal, NoticeBanner } from '@/shared/components/ui';
import type {
  Article,
  Template,
  TemplateCategory,
  TemplateDeconstructResult,
  TemplatePayload,
  TopicBriefing,
  TrialPreviewResult,
} from '@/shared/types';
import {
  createTemplate,
  deconstructTemplateFromUrl,
  runTemplateTrialPreview,
  updateTemplateStatus,
} from './api';
import { TemplateFormFields } from './TemplateFormFields';
import {
  CATEGORY_OPTIONS,
  createEmptyTemplatePayload,
  extractResultToPayload,
  getNumberedCategoryLabel,
  sanitizeTemplatePayload,
  validateTemplatePayload,
} from './utils';

type WizardStep = 1 | 2 | 3 | 4;

interface ExtractTemplateModalProps {
  open: boolean;
  topics: TopicBriefing[];
  prefillArticle: Article | null;
  onClose: () => void;
  onTemplateCreated: (template: Template) => void;
  onTemplateActivated: (template: Template) => void;
}

const STEP_LABELS: Array<{ step: WizardStep; title: string; subtitle: string }> = [
  { step: 1, title: '输入文章', subtitle: '链接抓全或高赞回流' },
  { step: 2, title: 'AI 结构拆解', subtitle: '4 大体裁映射骨架' },
  { step: 3, title: '人工校准', subtitle: '骨皮分离 · 绑本 IP' },
  { step: 4, title: '试写验证上线', subtitle: '确认不跑偏后启用' },
];

const PACING_LABELS: Array<{ key: keyof TemplateDeconstructResult['pacing_notes']; label: string }> =
  [
    { key: 'opening_strategy', label: '开头策略' },
    { key: 'paragraph_rhythm', label: '段落节奏' },
    { key: 'heading_style', label: '小标题风格' },
    { key: 'ending_strategy', label: '收尾策略' },
  ];

export function ExtractTemplateModal({
  open,
  topics,
  prefillArticle,
  onClose,
  onTemplateCreated,
  onTemplateActivated,
}: ExtractTemplateModalProps) {
  const [step, setStep] = useState<WizardStep>(1);

  const [articleUrl, setArticleUrl] = useState('');
  const [categoryOverride, setCategoryOverride] = useState<TemplateCategory | ''>('');
  const [highlightNote, setHighlightNote] = useState('');
  const [showManualFallback, setShowManualFallback] = useState(false);
  const [manualTitle, setManualTitle] = useState('');
  const [manualContent, setManualContent] = useState('');
  const [fetchWarning, setFetchWarning] = useState<string | null>(null);

  const [extracting, setExtracting] = useState(false);
  const [extractResult, setExtractResult] = useState<TemplateDeconstructResult | null>(null);

  const [calibratedForm, setCalibratedForm] = useState<TemplatePayload>(() =>
    createEmptyTemplatePayload('deep_dive'),
  );
  const [savingDraft, setSavingDraft] = useState(false);

  const [savedTemplate, setSavedTemplate] = useState<Template | null>(null);
  const [trialTopicId, setTrialTopicId] = useState<string>('');
  const [runningTrial, setRunningTrial] = useState(false);
  const [trialPreview, setTrialPreview] = useState<TrialPreviewResult | null>(null);
  const [activating, setActivating] = useState(false);

  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setStep(1);
    setErrorMsg(null);
    setFetchWarning(null);
    setExtractResult(null);
    setSavedTemplate(null);
    setTrialPreview(null);
    setTrialTopicId('');
    setShowManualFallback(false);

    if (prefillArticle) {
      const preCategory: TemplateCategory = prefillArticle.template_category ?? 'deep_dive';
      setArticleUrl('');
      setCategoryOverride(preCategory);
      setManualTitle(prefillArticle.title || '');
      setManualContent(prefillArticle.content_markdown || '');
      setHighlightNote(
        (prefillArticle.review_note
          ? `来自已发高赞稿件复盘：${prefillArticle.review_note}`
          : '自身已发高赞文章回流沉淀，重点保留开头抓手与分段节奏。'
        ).slice(0, 500),
      );
      setCalibratedForm(createEmptyTemplatePayload(preCategory));
    } else {
      setArticleUrl('');
      setCategoryOverride('');
      setManualTitle('');
      setManualContent('');
      setHighlightNote('');
      setCalibratedForm(createEmptyTemplatePayload('deep_dive'));
    }
  }, [open, prefillArticle]);

  useEffect(() => {
    if (open && !trialTopicId && topics.length > 0) {
      setTrialTopicId(String(topics[0].id));
    }
  }, [open, trialTopicId, topics]);

  const handleRunDeconstruct = async () => {
    setErrorMsg(null);
    setFetchWarning(null);

    if (prefillArticle) {
      const prefillBody = manualContent.trim() || prefillArticle.content_markdown.trim();
      if (!prefillBody) {
        setErrorMsg('预填稿件正文为空，无法拆解模板');
        return;
      }
      setExtracting(true);
      try {
        const res = await deconstructTemplateFromUrl({
          manual_title: (manualTitle.trim() || prefillArticle.title).slice(0, 300),
          manual_content: prefillBody,
          category_override: categoryOverride || null,
          highlight_note: highlightNote.trim().slice(0, 500) || undefined,
          source_article_id: prefillArticle.id,
        });
        setExtractResult(res.data);
        setCalibratedForm(extractResultToPayload(res.data, prefillArticle.id));
        setStep(2);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'AI 结构拆解失败，请重试');
      } finally {
        setExtracting(false);
      }
      return;
    }

    const cleanedUrl = articleUrl.trim();
    const cleanedManual = manualContent.trim();

    if (!showManualFallback) {
      if (!cleanedUrl) {
        setErrorMsg('请先粘贴公众号或文章链接');
        return;
      }
    } else if (!cleanedManual && !cleanedUrl) {
      setErrorMsg('请粘贴文章全文，或填写有效的公众号链接');
      return;
    } else if (showManualFallback && !cleanedManual) {
      setErrorMsg('由于该链接受访问验证或抓取限制，请复制文章全文粘贴到下方文本框中继续拆解');
      return;
    }

    setExtracting(true);
    try {
      const res = await deconstructTemplateFromUrl({
        url: cleanedUrl || undefined,
        manual_title: showManualFallback ? manualTitle.trim().slice(0, 300) || undefined : undefined,
        manual_content: showManualFallback ? cleanedManual || undefined : undefined,
        category_override: categoryOverride || null,
        highlight_note: highlightNote.trim().slice(0, 500) || undefined,
      });

      if (res.data.needs_manual_paste) {
        setShowManualFallback(true);
        setFetchWarning(
          res.data.fetch_error ||
            '该公众号链接触发了反爬或访问验证，无法自动绕过。请直接在浏览器打开文章后复制全文粘贴到下方，即可完成同样精度的一键拆解。',
        );
        return;
      }

      setExtractResult(res.data);
      setCalibratedForm(extractResultToPayload(res.data, res.data.source_article_id ?? null));
      setStep(2);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'AI 结构拆解失败，请重试');
    } finally {
      setExtracting(false);
    }
  };

  const handleSaveAsDraft = async () => {
    setErrorMsg(null);
    const validationErr = validateTemplatePayload(calibratedForm);
    if (validationErr) {
      setErrorMsg(validationErr);
      return;
    }

    setSavingDraft(true);
    try {
      const payload = sanitizeTemplatePayload({
        ...calibratedForm,
        status: 'draft_pending',
        source_article_id: prefillArticle?.id ?? calibratedForm.source_article_id,
      });
      const res = await createTemplate(payload);
      setSavedTemplate(res.data);
      onTemplateCreated(res.data);
      setStep(4);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '保存模板草稿失败，请重试');
    } finally {
      setSavingDraft(false);
    }
  };

  const handleRunStep4Trial = async () => {
    if (!savedTemplate) return;
    const topicIdNum = Number(trialTopicId);
    if (!topicIdNum || Number.isNaN(topicIdNum)) {
      setErrorMsg('请先选择 1 条历史话题进行试写验证');
      return;
    }

    setRunningTrial(true);
    setErrorMsg(null);
    try {
      const res = await runTemplateTrialPreview(savedTemplate.id, topicIdNum);
      setTrialPreview(res.data);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '试写生成失败，请稍后重试');
    } finally {
      setRunningTrial(false);
    }
  };

  const handleActivateSaved = async () => {
    if (!savedTemplate) return;
    setActivating(true);
    setErrorMsg(null);
    try {
      const res = await updateTemplateStatus(savedTemplate.id, 'active');
      setSavedTemplate(res.data);
      onTemplateActivated(res.data);
      onClose();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '切换启用状态失败');
    } finally {
      setActivating(false);
    }
  };

  const renderFooter = () => {
    if (step === 1) {
      return (
        <>
          <Button variant="outline" onClick={onClose} disabled={extracting}>
            取消
          </Button>
          <Button
            variant="primary"
            icon={<Sparkles className="h-4 w-4" />}
            loading={extracting}
            onClick={() => void handleRunDeconstruct()}
          >
            {showManualFallback ? '基于粘贴正文继续拆解' : '开始结构拆解'}
          </Button>
        </>
      );
    }

    if (step === 2) {
      return (
        <>
          <Button
            variant="outline"
            icon={<ArrowLeft className="h-4 w-4" />}
            onClick={() => setStep(1)}
            disabled={extracting}
          >
            返回修改输入
          </Button>
          <Button
            variant="secondary"
            icon={<RotateCcw className="h-4 w-4" />}
            loading={extracting}
            onClick={() => void handleRunDeconstruct()}
          >
            重新拆解
          </Button>
          <Button
            variant="primary"
            icon={<ArrowRight className="h-4 w-4" />}
            disabled={extracting}
            onClick={() => setStep(3)}
          >
            进入人工校准（骨皮分离）
          </Button>
        </>
      );
    }

    if (step === 3) {
      return (
        <>
          <Button
            variant="outline"
            icon={<ArrowLeft className="h-4 w-4" />}
            onClick={() => setStep(2)}
            disabled={savingDraft}
          >
            返回查看拆解结果
          </Button>
          <Button
            variant="primary"
            icon={<Save className="h-4 w-4" />}
            loading={savingDraft}
            onClick={() => void handleSaveAsDraft()}
          >
            保存为「草稿待验证」并进入试写
          </Button>
        </>
      );
    }

    return (
      <>
        <Button variant="outline" onClick={onClose} disabled={activating}>
          暂保草稿，稍后启用
        </Button>
        <Button
          variant="primary"
          icon={<CheckCircle2 className="h-4 w-4" />}
          loading={activating}
          disabled={runningTrial || !savedTemplate}
          onClick={() => void handleActivateSaved()}
        >
          确认不跑偏，切换为启用
        </Button>
      </>
    );
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="2xl"
      title="公众号爆文结构拆解与提炼"
      description="粘贴公号文章链接自动抓全结构并匹配 4 大体裁范式，完全剥离原文专有名词后绑定本 IP 风格入库。"
      footer={renderFooter()}
    >
      <div className="space-y-5">
        {/* 4 步进度导航条 */}
        <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {STEP_LABELS.map((item) => {
            const isCurrent = step === item.step;
            const isCompleted = step > item.step;
            return (
              <li
                key={item.step}
                className={`rounded-[12px] border px-3 py-2.5 transition-colors ${
                  isCurrent
                    ? 'border-[#016a71] bg-[#fdfbfa]'
                    : isCompleted
                      ? 'border-[#d1d1cd] bg-[#f4f1ea]'
                      : 'border-[#e5e3de] bg-[#faf8f5]'
                }`}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px] font-medium ${
                      isCurrent
                        ? 'bg-[#016a71] text-[#faf8f5]'
                        : isCompleted
                          ? 'bg-[#27251e] text-[#faf8f5]'
                          : 'bg-[#f2efe9] text-[#72706b]'
                    }`}
                  >
                    {isCompleted ? '✓' : item.step}
                  </span>
                  <span
                    className={`text-[12px] font-medium ${
                      isCurrent || isCompleted ? 'text-[#27251e]' : 'text-[#72706b]'
                    }`}
                  >
                    {item.title}
                  </span>
                </div>
                <p className="mt-1 pl-7 text-[11px] text-[#92918b]">{item.subtitle}</p>
              </li>
            );
          })}
        </ol>

        {errorMsg ? (
          <NoticeBanner variant="error" onDismiss={() => setErrorMsg(null)}>
            {errorMsg}
          </NoticeBanner>
        ) : null}

        {fetchWarning ? (
          <NoticeBanner variant="warning" title="需要手动复制正文以完成拆解">
            {fetchWarning}
          </NoticeBanner>
        ) : null}

        {/* STEP 1: 主链路默认仅链接输入；受限时才自动展开正文补救 */}
        {step === 1 ? (
          <div className="space-y-4">
            {prefillArticle ? (
              <div className="space-y-2 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-[12px] font-medium text-[#016a71]">
                    已承接「稿件与复盘」高赞文章回流
                  </span>
                  <Badge variant="slate">{prefillArticle.content_markdown.length} 字</Badge>
                </div>
                <h4 className="text-[15px] font-medium text-[#27251e]">
                  《{prefillArticle.title}》
                </h4>
                <p className="line-clamp-2 text-[12px] leading-[1.55] text-[#72706b]">
                  {prefillArticle.content_markdown.slice(0, 180)}
                </p>
              </div>
            ) : (
              <div>
                <label className="mb-1.5 flex items-center gap-1.5 text-[13px] font-medium text-[#27251e]">
                  <Link2 className="h-4 w-4 text-[#72706b]" />
                  粘贴公众号 / 文章链接
                </label>
                <input
                  type="url"
                  value={articleUrl}
                  onChange={(e) => {
                    setArticleUrl(e.target.value);
                    if (!manualContent.trim()) {
                      setShowManualFallback(false);
                      setFetchWarning(null);
                    }
                  }}
                  placeholder="https://mp.weixin.qq.com/s/..."
                  className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3.5 py-2.5 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
                />
                <p className="mt-1.5 text-[12px] text-[#92918b]">
                  系统会自动抓取标题、小标题层级、段落与图片结构，判定所属体裁并抽取“零品牌专有名词”的抽象模板；若目标链接触发微信验证，会自动展开正文粘贴兜底框。
                </p>
              </div>
            )}

            {showManualFallback && !prefillArticle ? (
              <div className="space-y-3 rounded-[16px] border border-[#d1d1cd] bg-[#f4f1ea] p-4">
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-[#27251e]">
                    文章标题（可选，用于识别标题公式）
                  </label>
                  <input
                    type="text"
                    maxLength={300}
                    value={manualTitle}
                    onChange={(e) => setManualTitle(e.target.value)}
                    placeholder="粘贴原文标题；不填则自动从正文首行提取"
                    className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-[#27251e]">
                    复制原文正文粘贴到此处（支持 Markdown 或纯文本）
                  </label>
                  <textarea
                    rows={8}
                    value={manualContent}
                    onChange={(e) => setManualContent(e.target.value)}
                    placeholder="请在浏览器中打开该公众号文章，全选复制正文并粘贴到这里…"
                    className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] p-3 text-[13px] leading-[1.6] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
                  />
                </div>
              </div>
            ) : null}

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
                  体裁识别方式（可选覆盖）
                </label>
                <select
                  value={categoryOverride}
                  onChange={(e) => setCategoryOverride(e.target.value as TemplateCategory | '')}
                  className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
                >
                  <option value="">AI 自动识别（4 大体裁智能判定）</option>
                  {CATEGORY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      指定：{opt.numberedLabel}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
                  亮点备注（可选）
                </label>
                <input
                  type="text"
                  maxLength={500}
                  value={highlightNote}
                  onChange={(e) => setHighlightNote(e.target.value)}
                  placeholder="如：保留前 3 句反常识抓手与对比清单节奏"
                  className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[13px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
                />
              </div>
            </div>
          </div>
        ) : null}

        {/* STEP 2: 6 段式结构拆解结果展示 */}
        {step === 2 && extractResult ? (
          <div className="space-y-4">
            {/* 1. 文章信息摘要 & 2. 体裁判定与依据 */}
            <div className="rounded-[16px] border border-[#e5e3de] bg-[#f4f1ea] p-4 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="teal">{getNumberedCategoryLabel(extractResult.category)}</Badge>
                  {typeof extractResult.genre_confidence === 'number' ? (
                    <span className="text-[12px] text-[#72706b]">
                      识别置信度 {Math.round(extractResult.genre_confidence * 100)}%
                    </span>
                  ) : null}
                </div>
                <span className="text-[12px] text-[#72706b]">
                  {extractResult.article_info.word_count} 字 ·{' '}
                  {extractResult.article_info.paragraph_count} 段 ·{' '}
                  {extractResult.article_info.heading_count} 节 ·{' '}
                  {extractResult.article_info.image_count} 图
                </span>
              </div>

              <div className="text-[14px] font-medium text-[#27251e]">
                《{extractResult.article_info.title}》
                {extractResult.article_info.author ? (
                  <span className="ml-2 text-[12px] font-normal text-[#72706b]">
                    · {extractResult.article_info.author}
                  </span>
                ) : null}
              </div>

              {extractResult.category_reasons.length > 0 ? (
                <ul className="space-y-1 text-[12px] text-[#72706b]">
                  {extractResult.category_reasons.map((reason, idx) => (
                    <li key={idx}>• {reason}</li>
                  ))}
                </ul>
              ) : null}

              <p className="border-t border-[#d1d1cd]/60 pt-2 text-[12px] leading-[1.55] text-[#27251e]">
                {extractResult.extraction_rationale}
              </p>
            </div>

            {/* 3. 原文章节 -> 抽象结构位 映射表 */}
            {extractResult.structure_map.length > 0 ? (
              <div className="overflow-hidden rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa]">
                <div className="border-b border-[#e5e3de] bg-[#faf8f5] px-4 py-2.5 text-[12px] font-medium text-[#27251e]">
                  原文章节 → 抽象结构位映射（已去专有名词）
                </div>
                <table className="w-full text-left text-[12px]">
                  <thead>
                    <tr className="border-b border-[#e5e3de] text-[#92918b]">
                      <th className="w-[42%] px-4 py-2 font-medium">原文段落 / 小标题</th>
                      <th className="px-4 py-2 font-medium">可复用抽象结构角色</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#e5e3de] text-[#27251e]">
                    {extractResult.structure_map.map((row, idx) => (
                      <tr key={idx}>
                        <td className="px-4 py-2.5 align-top text-[#72706b]">
                          {row.original_section}
                        </td>
                        <td className="px-4 py-2.5 align-top">{row.abstract_role}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}

            {/* 4. 排版与节奏参考 */}
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {PACING_LABELS.map(({ key, label }) => (
                <div
                  key={key}
                  className="rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] px-3.5 py-2.5"
                >
                  <div className="text-[11px] font-medium text-[#92918b]">{label}</div>
                  <p className="mt-1 text-[12px] leading-[1.5] text-[#27251e]">
                    {extractResult.pacing_notes[key]}
                  </p>
                </div>
              ))}
            </div>

            {/* 5. 抽离出的模板骨架预览 */}
            <div className="space-y-4 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-5 shadow-subtle">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#e5e3de] pb-3">
                <div>
                  <span className="text-[11px] text-[#92918b]">建议模板名称</span>
                  <h4 className="text-[16px] font-medium text-[#27251e]">
                    {extractResult.suggested_name}
                  </h4>
                </div>
                <Badge variant="slate">零品牌专有名词骨架</Badge>
              </div>

              <div>
                <p className="mb-1.5 text-[12px] font-medium text-[#27251e]">
                  标题公式（{extractResult.title_formulas.length} 条）
                </p>
                <ul className="space-y-1.5">
                  {extractResult.title_formulas.map((formula, idx) => (
                    <li
                      key={idx}
                      className="rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] px-3 py-2 text-[12px] text-[#27251e]"
                    >
                      {idx + 1}. {formula}
                    </li>
                  ))}
                </ul>
              </div>

              <div className="rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-3.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[12px] font-medium text-[#27251e]">开头钩子</span>
                  <Badge variant="slate">{extractResult.opening_hook.hook_type}</Badge>
                  <Badge variant="slate">
                    建议约 {extractResult.opening_hook.suggested_words} 字
                  </Badge>
                </div>
                <p className="mt-1.5 text-[12px] leading-[1.5] text-[#72706b]">
                  {extractResult.opening_hook.writing_instruction}
                </p>
              </div>

              <div className="space-y-2">
                <p className="text-[12px] font-medium text-[#27251e]">
                  正文核心论点槽位（{extractResult.argument_slots.length} 段推进逻辑）
                </p>
                <div className="grid grid-cols-1 gap-2.5 md:grid-cols-2">
                  {extractResult.argument_slots.map((slot, idx) => (
                    <div
                      key={idx}
                      className="space-y-1 rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-3"
                    >
                      <div className="text-[12px] font-medium text-[#27251e]">
                        {slot.slot_name}
                      </div>
                      <p className="text-[12px] text-[#72706b]">
                        <span className="font-medium text-[#27251e]">推进逻辑：</span>
                        {slot.progression_logic}
                      </p>
                      <p className="text-[12px] text-[#72706b]">
                        <span className="font-medium text-[#27251e]">写法指令：</span>
                        {slot.writing_guidance}
                      </p>
                    </div>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 gap-3 border-t border-[#e5e3de] pt-3 text-[12px] md:grid-cols-2">
                <div>
                  <span className="font-medium text-[#27251e]">案例位 / 引用规则：</span>
                  <p className="mt-1 leading-[1.5] text-[#72706b]">
                    {extractResult.case_citation_rules}
                  </p>
                </div>
                <div>
                  <span className="font-medium text-[#27251e]">结尾动作：</span>
                  <p className="mt-1 leading-[1.5] text-[#72706b]">{extractResult.ending_action}</p>
                </div>
              </div>
            </div>
          </div>
        ) : null}

        {/* STEP 3: 人工校准（骨皮分离） */}
        {step === 3 ? (
          <div className="space-y-4">
            {extractResult?.extraction_rationale ? (
              <div className="rounded-[12px] border border-[#e5e3de] bg-[#f4f1ea] px-4 py-3 text-[12px] text-[#72706b]">
                <span className="font-medium text-[#27251e]">AI 拆解依据参考：</span>
                {extractResult.extraction_rationale}
              </div>
            ) : null}

            <TemplateFormFields
              value={calibratedForm}
              onChange={setCalibratedForm}
              showStatusField={false}
              showCalibrationHint
            />
          </div>
        ) : null}

        {/* STEP 4: 试写验证与上线 */}
        {step === 4 && savedTemplate ? (
          <div className="space-y-4">
            <NoticeBanner variant="success" title="模板已保存为「草稿待验证」">
              模板「<span className="font-medium text-[#27251e]">{savedTemplate.name}</span>
              」已入库，目前处于草稿态。请选 1 条历史话题试写预览，确认不跑偏后再一键「切换为启用」。
            </NoticeBanner>

            <div className="flex flex-col gap-3 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-4 sm:flex-row sm:items-end">
              <div className="flex-1">
                <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
                  选择 1 条历史 / 今日话题试生成预览
                </label>
                <select
                  value={trialTopicId}
                  onChange={(e) => setTrialTopicId(e.target.value)}
                  className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#faf8f5] px-3 py-2 text-[14px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
                >
                  {topics.length === 0 ? (
                    <option value="">暂无可选话题</option>
                  ) : (
                    topics.map((topic) => (
                      <option key={topic.id} value={String(topic.id)}>
                        [{topic.briefing_date}] {topic.title}
                      </option>
                    ))
                  )}
                </select>
              </div>
              <Button
                variant="primary"
                icon={<Play className="h-4 w-4" />}
                loading={runningTrial}
                disabled={topics.length === 0}
                onClick={() => void handleRunStep4Trial()}
              >
                开始试写预览
              </Button>
            </div>

            {trialPreview ? (
              <div className="space-y-4">
                <div className="rounded-[12px] border border-[#d1d1cd] bg-[#f4f1ea] p-4 text-[12px] leading-[1.55] text-[#27251e]">
                  <span className="font-medium">对齐检查结论：</span>
                  <span className="text-[#72706b]">{trialPreview.alignment_note}</span>
                </div>

                <div className="space-y-4 rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] p-5 shadow-subtle">
                  <div>
                    <span className="text-[11px] text-[#92918b]">试写标题</span>
                    <h4 className="mt-1 text-[16px] font-medium text-[#27251e]">
                      {trialPreview.preview_title}
                    </h4>
                  </div>

                  <div className="border-t border-[#e5e3de] pt-3">
                    <div className="mb-2 flex items-center gap-1.5 text-[12px] font-medium text-[#27251e]">
                      <ListChecks className="h-4 w-4 text-[#72706b]" />
                      试写结构大纲
                    </div>
                    <ol className="space-y-1.5 text-[14px] text-[#27251e]">
                      {trialPreview.preview_outline.map((item, idx) => (
                        <li key={idx} className="flex items-start gap-2">
                          <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#f2efe9] text-[11px] font-medium text-[#72706b]">
                            {idx + 1}
                          </span>
                          <span>{item}</span>
                        </li>
                      ))}
                    </ol>
                  </div>

                  <div className="border-t border-[#e5e3de] pt-3">
                    <div className="mb-2 flex items-center gap-1.5 text-[12px] font-medium text-[#27251e]">
                      <FileText className="h-4 w-4 text-[#72706b]" />
                      试写开头预览
                    </div>
                    <div className="whitespace-pre-wrap rounded-[12px] border border-[#e5e3de] bg-[#faf8f5] p-4 text-[14px] leading-[1.6] text-[#27251e]">
                      {trialPreview.preview_opening}
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div className="flex flex-col items-center justify-center rounded-[16px] border border-dashed border-[#d1d1cd] bg-[#fdfbfa] px-6 py-9 text-center">
                <FlaskConical className="mb-2 h-7 w-7 text-[#92918b]" />
                <p className="text-[14px] font-medium text-[#27251e]">
                  点击上方「开始试写预览」验证模板效果
                </p>
                <p className="mt-1 max-w-md text-[12px] text-[#72706b]">
                  验证生成的标题公式、段落大纲与开头钩子是否贴合本 IP
                  风格，确认无误后点击右下角「切换为启用」立即上线。
                </p>
              </div>
            )}
          </div>
        ) : null}
      </div>
    </Modal>
  );
}
