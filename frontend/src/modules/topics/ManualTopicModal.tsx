import { useEffect, useRef, useState } from 'react';
import { ArrowRight, PlusCircle } from 'lucide-react';
import { Button, Modal, NoticeBanner } from '@/shared/components/ui';
import type { ManualTopicPayload, Template } from '@/shared/types';
import { TEMPLATE_CATEGORY_LABELS } from '@/shared/types';

interface ManualTopicModalProps {
  open: boolean;
  activeTemplates: Template[];
  submittingMode: 'stay' | 'studio' | null;
  onClose: () => void;
  onSubmit: (payload: ManualTopicPayload, goStudio: boolean) => Promise<void>;
}

export function ManualTopicModal({
  open,
  activeTemplates,
  submittingMode,
  onClose,
  onSubmit,
}: ManualTopicModalProps) {
  const [title, setTitle] = useState('');
  const [url, setUrl] = useState('');
  const [content, setContent] = useState('');
  const [oneLineSummary, setOneLineSummary] = useState('');
  const [whyWorthWriting, setWhyWorthWriting] = useState('');
  const [recommendedTemplateId, setRecommendedTemplateId] = useState<string>('');
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const hasInitializedTemplateRef = useRef(false);

  useEffect(() => {
    if (!open) {
      hasInitializedTemplateRef.current = false;
      return;
    }
    hasInitializedTemplateRef.current = false;
    setTitle('');
    setUrl('');
    setContent('');
    setOneLineSummary('');
    setWhyWorthWriting('');
    setRecommendedTemplateId('');
    setErrorMsg(null);
  }, [open]);

  useEffect(() => {
    if (open && !hasInitializedTemplateRef.current && activeTemplates.length > 0) {
      setRecommendedTemplateId(String(activeTemplates[0].id));
      hasInitializedTemplateRef.current = true;
    }
  }, [open, activeTemplates]);

  const handleSubmit = async (goStudio: boolean) => {
    setErrorMsg(null);
    if (!title.trim()) {
      setErrorMsg('请填写选题名称');
      return;
    }
    if (!url.trim() && !content.trim()) {
      setErrorMsg('请至少粘贴原文链接或热点正文素材中的一项，确保写作有据可查');
      return;
    }

    const fallbackContent =
      content.trim() ||
      `突发热点链接：${url.trim()}。请结合原文一手信息核验关键事实后生成初稿。`;

    const payload: ManualTopicPayload = {
      title: title.trim(),
      url: url.trim(),
      content: fallbackContent,
      one_line_summary: oneLineSummary.trim() || undefined,
      why_worth_writing: whyWorthWriting.trim() || undefined,
      recommended_template_id: recommendedTemplateId ? Number(recommendedTemplateId) : null,
    };

    try {
      await onSubmit(payload, goStudio);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '新建手动选题失败，请重试');
    }
  };

  const isBusy = submittingMode !== null;

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title="详细录入选题"
      description="自定义选题标题、原始链接、素材摘录与推荐模板，创建后可直接进入写作工作台。"
      footer={
        <>
          <Button variant="outline" onClick={onClose} disabled={isBusy}>
            取消
          </Button>
          <Button
            variant="secondary"
            icon={<PlusCircle className="h-4 w-4" />}
            loading={submittingMode === 'stay'}
            disabled={isBusy}
            onClick={() => void handleSubmit(false)}
          >
            仅保存选题
          </Button>
          <Button
            variant="primary"
            icon={<ArrowRight className="h-4 w-4" />}
            loading={submittingMode === 'studio'}
            disabled={isBusy}
            onClick={() => void handleSubmit(true)}
          >
            创建并直接去写稿
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {errorMsg ? (
          <NoticeBanner variant="error" onDismiss={() => setErrorMsg(null)}>
            {errorMsg}
          </NoticeBanner>
        ) : null}

        <div>
          <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
            选题名称 / 热点事件标题 <span className="text-[#9a3412]">*</span>
          </label>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="例如：某大模型刚开源全新推理架构，实测成本直降 70%"
            className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              原文链接 URL（推荐填写）
            </label>
            <input
              type="text"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://..."
              className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              预选写作模板（可选）
            </label>
            <select
              value={recommendedTemplateId}
              onChange={(e) => {
                hasInitializedTemplateRef.current = true;
                setRecommendedTemplateId(e.target.value);
              }}
              className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] focus:border-[#016a71] focus:outline-none"
            >
              <option value="">暂不指定，进入工作台再选</option>
              {activeTemplates.map((tpl) => (
                <option key={tpl.id} value={String(tpl.id)}>
                  [{TEMPLATE_CATEGORY_LABELS[tpl.category]}] {tpl.name}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div>
          <label className="mb-1.5 flex items-center justify-between text-[12px] font-medium text-[#27251e]">
            <span>原始素材正文 / 关键事实摘录</span>
            <span className="font-normal text-[#92918b]">{content.trim().length} 字</span>
          </label>
          <textarea
            rows={5}
            value={content}
            onChange={(e) => setContent(e.target.value)}
            placeholder="粘贴新闻原文、官方公告要点、群聊核心结论或自己的一手实测记录..."
            className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2.5 text-[14px] leading-[1.5] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              一句话摘要（可选）
            </label>
            <input
              type="text"
              value={oneLineSummary}
              onChange={(e) => setOneLineSummary(e.target.value)}
              placeholder="留空将自动从正文提炼"
              className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-[12px] font-medium text-[#27251e]">
              为什么值得写（可选）
            </label>
            <input
              type="text"
              value={whyWorthWriting}
              onChange={(e) => setWhyWorthWriting(e.target.value)}
              placeholder="例如：切中核心受众痛点，适合做快讯速评"
              className="w-full rounded-[12px] border border-[#d1d1cd] bg-[#fdfbfa] px-3 py-2 text-[14px] text-[#27251e] placeholder:text-[#92918b] focus:border-[#016a71] focus:outline-none"
            />
          </div>
        </div>
      </div>
    </Modal>
  );
}
