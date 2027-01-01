import type { StandardErrorResponse } from '../types/api';
import { getApiErrorMessage, isTenantLockoutErrorCode } from '../utils/errors';

const TOKEN_STORAGE_KEY = 'classpulse_access_token';
const BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/+$/, '') ?? '';

export class ApiError extends Error {
  status: number;
  errorCode?: string;
  fieldErrors: Record<string, string>;

  constructor(
    status: number,
    message: string,
    errorCode?: string,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.errorCode = errorCode;
    this.fieldErrors = fieldErrors;
  }
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota / restricted storage errors
  }
}

export type TenantLockoutCode = 'TRIAL_EXPIRED' | 'INSTITUTE_SUSPENDED';

export interface TenantLockoutInfo {
  error_code: TenantLockoutCode;
  detail: string;
}

type UnauthorizedHandler = () => void;
type TenantLockoutHandler = (info: TenantLockoutInfo) => void;
let onUnauthorizedCallback: UnauthorizedHandler | null = null;
let onTenantLockoutCallback: TenantLockoutHandler | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler): void {
  onUnauthorizedCallback = handler;
}

export function registerTenantLockoutHandler(handler: TenantLockoutHandler): void {
  onTenantLockoutCallback = handler;
}

function isTenantLockoutCode(code?: string): code is TenantLockoutCode {
  return isTenantLockoutErrorCode(code);
}

function buildUrl(path: string, query?: Record<string, string | number | boolean | undefined | null>): string {
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  const full = `${BASE_URL}${cleanPath}`;
  if (!query) return full;

  const params = new URLSearchParams();
  Object.entries(query).forEach(([key, val]) => {
    if (val !== undefined && val !== null && val !== '') {
      params.set(key, String(val));
    }
  });
  const qs = params.toString();
  return qs ? `${full}?${qs}` : full;
}

async function parseErrorResponse(res: Response, requestPath?: string): Promise<ApiError> {
  let rawMessage = `Request failed (${res.status})`;
  let errorCode: string | undefined;
  const fieldErrors: Record<string, string> = {};

  try {
    const contentType = res.headers.get('Content-Type') ?? '';
    let data: StandardErrorResponse | null = null;

    if (contentType.includes('application/json')) {
      data = (await res.json()) as StandardErrorResponse;
    } else {
      // Safely parse JSON error bodies returned as Blob/text (e.g. failed PDF endpoints)
      const text = await res.text();
      if (text.trim()) {
        try {
          data = JSON.parse(text) as StandardErrorResponse;
        } catch {
          rawMessage = text.trim();
        }
      }
    }

    if (data) {
      errorCode = data.error_code;
      if (typeof data.detail === 'string') {
        rawMessage = data.detail;
      } else if (Array.isArray(data.detail)) {
        const messages: string[] = [];
        for (const item of data.detail) {
          const loc = item.loc ? item.loc[item.loc.length - 1] : undefined;
          if (loc !== undefined && typeof loc === 'string') {
            fieldErrors[loc] = item.msg;
            messages.push(`${loc}: ${item.msg}`);
          } else if (item.msg) {
            messages.push(item.msg);
          }
        }
        if (messages.length > 0) {
          rawMessage = messages.join(' • ');
        }
      }
    }
  } catch {
    // Fallback to HTTP status text
    if (res.statusText) {
      rawMessage = `${res.status} ${res.statusText}`;
    }
  }

  const message = getApiErrorMessage(
    { status: res.status, errorCode, message: rawMessage },
    { path: requestPath, fallback: rawMessage },
  );

  return new ApiError(res.status, message, errorCode, fieldErrors);
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  skipAuthRedirect?: boolean;
  timeoutMs?: number;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, skipAuthRedirect = false, timeoutMs } = options;
  const token = getStoredToken();

  const headers: Record<string, string> = {
    Accept: 'application/json',
  };

  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const controller = timeoutMs ? new AbortController() : null;
  const timer =
    controller && timeoutMs
      ? setTimeout(() => controller.abort(), timeoutMs)
      : null;

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller?.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw new ApiError(
        408,
        'Request took too long — refresh delivery status before retrying.',
        'REQUEST_TIMEOUT',
      );
    }
    throw new ApiError(0, 'Network error: unable to reach the ClassPulse API server.');
  } finally {
    if (timer) clearTimeout(timer);
  }

  if (response.status === 401 && !skipAuthRedirect) {
    setStoredToken(null);
    onUnauthorizedCallback?.();
  }

  if (!response.ok) {
    const apiError = await parseErrorResponse(response, path);
    if (response.status === 403 && isTenantLockoutCode(apiError.errorCode)) {
      onTenantLockoutCallback?.({
        error_code: apiError.errorCode,
        detail: apiError.message,
      });
    }
    throw apiError;
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function extractFilename(contentDisposition: string | null, fallback: string): string {
  if (!contentDisposition) return fallback;
  const match = /filename\*?=(?:UTF-8'')?["']?([^"';]+)["']?/i.exec(contentDisposition);
  if (match && match[1]) {
    return decodeURIComponent(match[1]);
  }
  return fallback;
}

export async function fetchBlob(
  path: string,
  fallbackFilename: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): Promise<{ blob: Blob; filename: string }> {
  const token = getStoredToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, query), {
      method: 'GET',
      headers,
    });
  } catch {
    throw new ApiError(0, 'Network error: unable to download file from ClassPulse API.');
  }

  if (response.status === 401) {
    setStoredToken(null);
    onUnauthorizedCallback?.();
  }

  if (!response.ok) {
    const apiError = await parseErrorResponse(response, path);
    if (response.status === 403 && isTenantLockoutCode(apiError.errorCode)) {
      onTenantLockoutCallback?.({
        error_code: apiError.errorCode,
        detail: apiError.message,
      });
    }
    throw apiError;
  }

  const blob = await response.blob();
  const filename = extractFilename(response.headers.get('Content-Disposition'), fallbackFilename);
  return { blob, filename };
}

export async function downloadBlob(
  path: string,
  fallbackFilename: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): Promise<void> {
  const { blob, filename } = await fetchBlob(path, fallbackFilename, query);
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

export async function downloadBlobPost(
  path: string,
  body: unknown,
  fallbackFilename: string,
): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path), {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, 'Network error: unable to download file from ClassPulse API.');
  }

  if (response.status === 401) {
    setStoredToken(null);
    onUnauthorizedCallback?.();
  }

  if (!response.ok) {
    const apiError = await parseErrorResponse(response, path);
    if (response.status === 403 && isTenantLockoutCode(apiError.errorCode)) {
      onTenantLockoutCallback?.({
        error_code: apiError.errorCode,
        detail: apiError.message,
      });
    }
    throw apiError;
  }

  const blob = await response.blob();
  const filename = extractFilename(response.headers.get('Content-Disposition'), fallbackFilename);
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}
