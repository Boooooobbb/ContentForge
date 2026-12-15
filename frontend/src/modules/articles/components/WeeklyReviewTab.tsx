import {
  AlertTriangle,
  ExternalLink,
  Layers,
  Pencil,
  Sparkles,
  Trash2,
} from 'lucide-react';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  NoticeBanner,
} from '@/shared/components/ui';
import {
  SELF_RATING_LABELS,
  TEMPLATE_CATEGORY_LABELS,
  TEMPLATE_STATUS_LABELS,
  type Article,
  type SelfRating,
  type WeeklyReviewGroup,
} from '@/shared/types';

interface WeeklyReviewTabProps {
  groups: WeeklyReviewGroup[];
  loading: boolean;
  onFocusTemplateToDisable: (templateId: number) => void;
  onSendArticleToExtract: (articleId: number) => void;
  onEditArticle: (articleId: number) => void;
  onDeleteArticle: (article: Article) => void;
}

function renderRatingPill(rating: SelfRating | null) {
  if (rating === 'good') {
    return <Badge variant="teal">自评：{SELF_RATING_LABELS.good}</Badge>;
  }
  if (rating === 'poor') {
    return (
      <span className="inline-flex items-center rounded-full border border-[#dec7ba] bg-[#f7f0eb] px-2.5 py-0.5 text-[11px] font-medium leading-[1.43] text-[#9a3412]">
        自评：{SELF_RATING_LABELS.poor}
      </span>
    );
  }
  return (
    <Badge variant="default">
      自评：{rating ? SELF_RATING_LABELS[rating] : '未自评'}
    </Badge>
  );
}

function formatDateCompact(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${month}-${day}`;
}

export function WeeklyReviewTab({
  groups,
  loading,
  onFocusTemplateToDisable,
  onSendArticleToExtract,
  onEditArticle,
  onDeleteArticle,
}: WeeklyReviewTabProps) {
  if (loading) {
    return (
      <div className="rounded-[16px] border border-[#e5e3de] bg-[#fdfbfa] px-6 py-12 text-center text-[14px] font-normal text-[#72706b] shadow-subtle">
        正在整理按模板分组的周度复盘...
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <NoticeBanner variant="info" title="轻量周度复盘">
        按模板回顾本周已发稿件与一句自评：表现不佳的模板直接去模板库停用；自身写出的高赞好文，一键送回「写作模板」反向提炼结构资产。
      </NoticeBanner>

      {groups.length === 0 ? (
        <EmptyState
          icon={<Layers className="h-5 w-5 text-[#72706b]" />}
          title="本周暂无已发复盘稿件"
          description="当稿件在外部完成发布并回填链接（状态切为「已发」）后，将自动按所用模板归集到这里。"
        />
      ) : (
        <div className="space-y-4">
          {groups.map((group) => {
            const hasPoorRating = group.rating_summary.poor > 0;
            const templateId = group.template_id;
            const groupKey =
              templateId != null
                ? `tpl-${templateId}`
                : `tpl-none-${group.template_name}`;

            return (
              <Card
                key={groupKey}
                padding="none"
                className={hasPoorRating ? 'border-[#dec7ba]' : undefined}
              >
                {/* Template Group Header */}
                <div className="flex flex-col gap-3 border-b border-[#e5e3de] bg-[#f4f1ea]/60 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-[16px] font-medium leading-[1.4] text-[#27251e]">
                        {group.template_name}
                      </h3>
                      {group.template_category && (
                        <Badge variant="default">
                          {TEMPLATE_CATEGORY_LABELS[group.template_category]}
                        </Badge>
                      )}
                      {group.template_status && (
                        <Badge
                          variant={
                            group.template_status === 'active'
                              ? 'ink'
                              : 'default'
                          }
                          dot
                        >
                          {TEMPLATE_STATUS_LABELS[group.template_status]}
                        </Badge>
                      )}
                    </div>

                    {/* Quiet compact rating summary (strictly no charts/dashboards) */}
                    <div className="flex flex-wrap items-center gap-2 text-[12px] font-normal text-[#72706b] tabular-nums">
                      <span>已发 {group.articles.length} 篇</span>
                      <span className="text-[#d1d1cd]">·</span>
                      <span className="text-[#27251e]">
                        好 {group.rating_summary.good}
                      </span>
                      <span>一般 {group.rating_summary.average}</span>
                      <span
                        className={
                          hasPoorRating ? 'font-medium text-[#9a3412]' : undefined
                        }
                      >
                        差 {group.rating_summary.poor}
                      </span>
                    </div>
                  </div>

                  {/* Closed-loop action 1: Disable weak template */}
                  {templateId != null && (
                    <div className="shrink-0">
                      <Button
                        variant={hasPoorRating ? 'danger' : 'outline'}
                        size="sm"
                        icon={<AlertTriangle className="h-3.5 w-3.5" />}
                        onClick={() => onFocusTemplateToDisable(templateId)}
                      >
                        表现差？去模板库停用
                      </Button>
                    </div>
                  )}
                </div>

                {/* Published Articles in this Template Group */}
                <div className="divide-y divide-[#e5e3de]">
                  {group.articles.map((article) => {
                    const isGood = article.self_rating === 'good';
                    return (
                      <div
                        key={article.id}
                        className="flex flex-col gap-3 px-5 py-4 lg:flex-row lg:items-center lg:justify-between"
                      >
                        <div className="min-w-0 flex-1 space-y-2">
                          <div className="flex flex-wrap items-center gap-2">
                            {renderRatingPill(article.self_rating)}
                            <span className="text-[12px] font-normal text-[#92918b] tabular-nums">
                              更新于 {formatDateCompact(article.updated_at)}
                            </span>
                            {article.publish_url && (
                              <a
                                href={article.publish_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center gap-1 text-[12px] font-normal text-[#27251e] underline decoration-[#d1d1cd] underline-offset-4 transition-colors hover:text-[#016a71] hover:decoration-[#016a71]"
                              >
                                <ExternalLink className="h-3 w-3" />
                                公众号原文
                              </a>
                            )}
                          </div>

                          <p className="text-[15px] font-medium leading-[1.45] text-[#27251e]">
                            {article.title}
                          </p>

                          <p className="border-l-2 border-[#d1d1cd] pl-3 text-[13px] font-normal leading-[1.5] text-[#72706b]">
                            {article.review_note || '暂无一句复盘备注'}
                          </p>
                        </div>

                        {/* Closed-loop action 2: Send high-performing article back to template extraction */}
                        <div className="flex shrink-0 flex-wrap items-center gap-2">
                          <Button
                            variant="ghost"
                            size="xs"
                            icon={<Pencil className="h-3 w-3" />}
                            onClick={() => onEditArticle(article.id)}
                          >
                            继续编辑
                          </Button>
                          <Button
                            variant={isGood ? 'primary' : 'outline'}
                            size="sm"
                            icon={<Sparkles className="h-3.5 w-3.5" />}
                            onClick={() => onSendArticleToExtract(article.id)}
                          >
                            送回提炼爆款结构
                          </Button>
                          <Button variant="ghost" size="xs" className="text-red-700 hover:bg-red-50"
                            icon={<Trash2 size={14} />} onClick={() => onDeleteArticle(article)}>
                            删除
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
