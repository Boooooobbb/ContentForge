import type { ApiResponse } from '@/shared/types';

export const API_BASE = '/api/v1';

export function checkSession(response: Response) {
  if (response.status === 401 && !response.url.includes('/auth/')) {
    window.dispatchEvent(new Event('contentforge:session-expired'));
  }
}

function resolveUrl(path: string): string {
  if (path.startsWith('http://') || path.startsWith('https://')) {
    return path;
  }
  if (path.startsWith(API_BASE)) {
    return path;
  }
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return `${API_BASE}${normalized}`;
}

export function extractErrorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === 'object' && payload !== null) {
    const record = payload as Record<string, unknown>;
    if (typeof record.message === 'string' && record.message.trim()) {
      return record.message;
    }
    if (typeof record.detail === 'string' && record.detail.trim()) {
      return record.detail;
    }
    if (Array.isArray(record.detail) && record.detail.length > 0) {
      const first = record.detail[0] as Record<string, unknown> | undefined;
      if (first && typeof first.msg === 'string') {
        return first.msg;
      }
    }
  }
  return fallback;
}

export async function apiRequest<T>(path: string, options?: RequestInit): Promise<T> {
  const url = resolveUrl(path);
  const headers = new Headers(options?.headers);

  if (
    options?.body !== undefined &&
    !(options.body instanceof FormData) &&
    !headers.has('Content-Type')
  ) {
    headers.set('Content-Type', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      headers,
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : '网络连接失败';
    throw new Error(`无法连接后端服务（${detail}）`);
  }

  checkSession(response);
  const contentType = response.headers.get('content-type') ?? '';
  const isJson = contentType.includes('application/json');
  let parsed: unknown = null;

  if (isJson) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const structuredMessage = isJson ? extractErrorMessage(parsed, '') : '';
    const message =
      structuredMessage || `请求失败（HTTP ${response.status}）`;
    throw new Error(message);
  }

  if (!isJson || typeof parsed !== 'object' || parsed === null) {
    throw new Error('后端返回格式异常，非有效 JSON 响应');
  }

  const envelope = parsed as Partial<ApiResponse<T>>;
  if (typeof envelope.code === 'number') {
    if (envelope.code !== 0) {
      throw new Error(
        envelope.message || `业务请求失败（code=${envelope.code}）`
      );
    }
    return envelope.data as T;
  }

  return parsed as T;
}

export async function requestData<T>(path: string, options?: RequestInit): Promise<{ data: T }> {
  return { data: await apiRequest<T>(path, options) };
}

interface HealthPayload {
  status: string;
  llm_mode?: string;
  llm_model?: string;
  llm_configured?: boolean;
  database?: string;
  modules?: string[];
}

export async function checkBackendHealth(): Promise<{
  online: boolean;
  llmMode?: string;
  llmModel?: string;
  llmConfigured?: boolean;
  database?: string;
}> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 3000);

  try {
    const data = await apiRequest<HealthPayload>('/health', {
      method: 'GET',
      signal: controller.signal,
    });
    return {
      online: data.status === 'ok',
      llmMode: data.llm_mode,
      llmModel: data.llm_model,
      llmConfigured: data.llm_configured,
      database: data.database,
    };
  } catch {
    return { online: false };
  } finally {
    window.clearTimeout(timer);
  }
}
