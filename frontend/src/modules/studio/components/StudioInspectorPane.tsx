import { UnderlineTabs } from '@/shared/components/ui';
import type { Article, StudioGeneratedImage, StudioImageConfig } from '@/shared/types';
import type { GenerateImagePayload } from '../api';
import { StudioAnnotationsPanel, type StudioAnnotationsPanelProps } from './StudioAnnotationsPanel';
import { StudioImagePanel } from './StudioImagePanel';

export type StudioInspectorTab = 'images' | 'annotations';

interface StudioInspectorPaneProps {
  article: Article | null;
  draftTitle: string;
  draftOutline: string[];
  activeTab: StudioInspectorTab;
  annotationPanel: StudioAnnotationsPanelProps;
  openAnnotationCount: number;
  imageConfig: StudioImageConfig | null;
  articleImages: StudioGeneratedImage[];
  isGeneratingImage: boolean;
  onTabChange: (tab: StudioInspectorTab) => void;
  onGenerateImage: (payload: GenerateImagePayload) => Promise<void>;
  onInsertImageMarkdown: (
    markdownSnippet: string,
    placement: 'top' | 'cursor' | 'end',
  ) => void;
}

export function StudioInspectorPane({
  article,
  draftTitle,
  draftOutline,
  activeTab,
  annotationPanel,
  openAnnotationCount,
  imageConfig,
  articleImages,
  isGeneratingImage,
  onTabChange,
  onGenerateImage,
  onInsertImageMarkdown,
}: StudioInspectorPaneProps) {
  return (
    <div className="flex h-full min-h-0 flex-col bg-[#faf8f5]">
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[#e5e3de] px-3.5">
        <UnderlineTabs
          size="sm"
          value={activeTab}
          onChange={(next) => onTabChange(next as StudioInspectorTab)}
          items={[
            { value: 'images', label: '配图', count: articleImages.length },
            { value: 'annotations', label: '标注', count: openAnnotationCount },
          ]}
        />

        {article ? (
          <span className="text-[11px] font-normal tabular-nums text-[#92918b]">
            v{article.generation_count}
          </span>
        ) : (
          <span className="text-[11px] font-normal text-[#92918b]">待生成</span>
        )}
      </div>

      {/* Scrollable Inspector Body */}
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-3.5">
        {activeTab === 'images' ? (
          <StudioImagePanel
            articleId={article?.id ?? null}
            draftTitle={draftTitle}
            draftOutline={draftOutline}
            imageConfig={imageConfig}
            images={articleImages}
            generating={isGeneratingImage}
            onGenerateImage={onGenerateImage}
            onInsertMarkdown={onInsertImageMarkdown}
          />
        ) : (
          <StudioAnnotationsPanel {...annotationPanel} />
        )}
      </div>
    </div>
  );
}
