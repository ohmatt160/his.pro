import { createIdempotencyKey } from "../lib/idempotency";

export type AuthUser = {
  id?: string;
  facilityId?: string;
  facilitySlug: string;
  branchId?: string | null;
  branchIds?: string[];
  branchSlug?: string | null;
  branchSlugs?: string[];
  loginId: string;
  role: string;
  fullName: string;
  email?: string;
};

const USER_STORAGE_KEY = "hispro.auth.user";
export const AUTH_EXPIRED_EVENT = "hispro:auth-expired";
let inMemoryAuthToken: string | null = null;
let refreshRequest: Promise<string | null> | null = null;

const getApiBaseUrl = () => {
  const configuredUrl = import.meta.env.VITE_API_BASE_URL?.replace(/\/+$/, "");
  if (configuredUrl) {
    return configuredUrl;
  }

  return "/api/v1";
};

const getCookie = (name: string) => {
  if (typeof document === "undefined") {
    return null;
  }

  return document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${name}=`))
    ?.substring(name.length + 1) ?? null;
};

type ApiRequestOptions = Omit<RequestInit, "body"> & {
  body?: unknown;
  authToken?: string | null;
};

export const getToken = () => {
  return inMemoryAuthToken;
};

export const setToken = (token: string) => {
  inMemoryAuthToken = token;
};

export const clearToken = () => {
  inMemoryAuthToken = null;
};

export const getUser = (): AuthUser | null => {
  if (typeof window === "undefined") {
    return null;
  }

  const raw = window.localStorage.getItem(USER_STORAGE_KEY);
  if (!raw) {
    return null;
  }

  try {
    return JSON.parse(raw) as AuthUser;
  } catch {
    window.localStorage.removeItem(USER_STORAGE_KEY);
    return null;
  }
};

export const setUser = (user: AuthUser) => {
  if (typeof window === "undefined") {
    return;
  }

  window.localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(user));
};

export const clearUser = () => {
  if (typeof window === "undefined") {
    return;
  }

  window.localStorage.removeItem(USER_STORAGE_KEY);
};

const notifyAuthExpired = () => {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT));
  }
};

const toHeaders = (headers?: HeadersInit, authToken?: string | null) => {
  const normalized = new Headers(headers);

  const token = authToken === undefined ? getToken() : authToken;
  if (token) {
    normalized.set("Authorization", `Bearer ${token}`);
  }

  return normalized;
};

const withCsrfHeader = (headers: Headers, method?: string) => {
  const normalizedMethod = (method || "GET").toUpperCase();
  if (!["POST", "PUT", "PATCH", "DELETE"].includes(normalizedMethod)) {
    return headers;
  }

  const csrfToken = getCookie("hispro_csrf_token");
  if (csrfToken && !headers.has("X-CSRF-Token")) {
    headers.set("X-CSRF-Token", decodeURIComponent(csrfToken));
  }
  return headers;
};

const withIdempotencyHeader = (headers: Headers, method?: string) => {
  const normalizedMethod = (method || "GET").toUpperCase();
  if (
    ["POST", "PUT", "PATCH", "DELETE"].includes(normalizedMethod) &&
    !headers.has("Idempotency-Key")
  ) {
    headers.set("Idempotency-Key", createIdempotencyKey("hispro-write"));
  }
  return headers;
};

const buildUrl = (path: string) => {
  if (path.startsWith("http://") || path.startsWith("https://")) {
    return path;
  }

  const baseUrl = getApiBaseUrl();
  const normalizedPath = path.startsWith("/") ? path.substring(1) : path;
  return baseUrl ? `${baseUrl}/${normalizedPath}` : `/${normalizedPath}`;
};

// User-facing error messages - safe, friendly messages shown to users
type UserErrorMessage = {
  message: string;
  action?: string;
};

// Map of status codes to user-friendly messages
const userMessageByStatus: Record<number, UserErrorMessage> = {
  400: { message: "Please check the form and try again.", action: "Review your input and correct any errors." },
  422: { message: "Validation failed. Please check the form and try again.", action: "Review the error details below." },
  401: { message: "Your session has expired. Please sign in again.", action: "Use the login page to refresh your session." },
  403: { message: "You do not have permission to do that.", action: "Contact your administrator if you believe this is an error." },
  404: { message: "The record you're looking for could not be found.", action: "Verify the ID or path is correct." },
  409: { message: "This record already exists. Please check and try again.", action: "Use a different name or update the existing record." },
  429: { message: "Too many attempts. Please wait a moment and try again.", action: "Wait before retrying your request." },
  500: { message: "An unexpected error occurred. Our team has been notified.", action: "Try again later or contact support." },
  502: { message: "The service is temporarily unavailable. Please try again.", action: "Try again in a few moments." },
  503: { message: "The service is temporarily unavailable. Please try again.", action: "Try again later." },
};

// Developer-facing error info - logged internally, never shown to users
type DevErrorInfo = {
  status: number;
  statusText: string;
  payload?: unknown;
  rawBody?: string;
  path: string;
};

// Enhanced error parsing that separates developer info from user messages
const parseErrorMessage = async (response: Response, path: string): Promise<{ user: UserErrorMessage; dev?: DevErrorInfo }> => {
  const fallback = userMessageByStatus[response.status];
  const text = await response.text();

  // Store developer info for logging (never sent to client)
  const devInfo: DevErrorInfo = {
    status: response.status,
    statusText: response.statusText,
    path,
  };

  if (!text) {
    return { user: fallback ?? { message: "An error occurred. Please try again." } };
  }

  try {
    const payload = JSON.parse(text) as {
      detail?: unknown;
      error?: unknown;
      message?: unknown;
    };

    const rawError =
      payload.error && typeof payload.error === "object"
        ? (payload.error as { message?: unknown; details?: unknown })
        : null;
    const details =
      rawError?.details ??
      (payload.detail && typeof payload.detail === "object" ? payload.detail : null);
    const message =
      payload.detail ||
      rawError?.message ||
      payload.error ||
      payload.message;

    // Log developer information internally
    console.error("API request failed", {
      status: response.status,
      statusText: response.statusText,
      path,
      payload,
    });

    const validationMessage = parseValidationMessage(details);
    if (validationMessage) {
      return { user: { message: validationMessage } };
    }

    if (typeof message === "string" && isSafeUserMessage(message)) {
      return { user: { message } };
    }

    // Return user-friendly message, developer info is logged internally
    return {
      user: fallback
        ? { message: fallback.message, action: fallback.action }
        : { message: "The request could not be completed. Please try again." },
    };
  } catch {
    // Log raw error for developers, show generic message to user
    console.error("API request failed - parse error", {
      status: response.status,
      statusText: response.statusText,
      path,
      body: text,
    });

    return {
      user: fallback
        ? { message: fallback.message, action: fallback.action }
        : { message: "The request could not be completed. Please try again." },
    };
  }
};

// Safe user message check - ensures no sensitive info leaks
const isSafeUserMessage = (message: string) => {
  const normalized = message.trim();
  if (!normalized || normalized.length > 160) {
    return false;
  }

  return !/[{}[\]"\\]/.test(normalized) &&
    !/(traceback|sql|database error|stack|exception|internal server error|password|token|secret)/i.test(normalized);
};

const parseValidationMessage = (details: unknown) => {
  if (!Array.isArray(details) || details.length === 0) {
    return null;
  }

  const firstDetail = details[0] as { loc?: unknown[]; msg?: unknown } | undefined;
  const field = firstDetail?.loc?.at(-1);
  if (typeof field === "string") {
    return `Please check ${field.replaceAll("_", " ")} and try again.`;
  }

  return "Please check the form and try again.";
};

const parseResponse = async <T>(response: Response, path: string): Promise<T> => {
  if (!response.ok) {
    const errorInfo = await parseErrorMessage(response, path);
    throw new Error(errorInfo.user.message);
  }

  if (response.status === 204) {
    return undefined as unknown as T;
  }

  const body = await response.text();
  if (!body) {
    return undefined as unknown as T;
  }

  try {
    return JSON.parse(body) as T;
  } catch {
    throw new Error("API response was not valid JSON");
  }
};

const isAuthRefreshable = (path: string, options: ApiRequestOptions) =>
  options.authToken === undefined &&
  !path.includes("/auth/login") &&
  !path.includes("/auth/register") &&
  !path.includes("/auth/ensure") &&
  !path.includes("/auth/onboard") &&
  !path.includes("/auth/refresh") &&
  !path.includes("/auth/logout");

const refreshAccessToken = async () => {
  if (!refreshRequest) {
    const headers = withCsrfHeader(new Headers(), "POST");
    refreshRequest = fetch(buildUrl("/auth/refresh"), {
      method: "POST",
      headers,
      credentials: "include",
    })
      .then(async (response) => {
        if (!response.ok) {
          clearToken();
          clearUser();
          notifyAuthExpired();
          return null;
        }

        const refreshed = (await parseResponse<{
          access_token: string;
          refresh_token: string;
          token_type: "bearer";
        }>(response, "/auth/refresh")) as { access_token: string };
        setToken(refreshed.access_token);
        return refreshed.access_token;
      })
      .catch(() => {
        clearToken();
        clearUser();
        notifyAuthExpired();
        return null;
      })
      .finally(() => {
        refreshRequest = null;
      });
  }

  return refreshRequest;
};

const isJsonBody = (body: unknown) =>
  body !== undefined &&
  body !== null &&
  typeof body !== "string" &&
  !(typeof FormData !== "undefined" && body instanceof FormData) &&
  !(typeof Blob !== "undefined" && body instanceof Blob) &&
  !(typeof URLSearchParams !== "undefined" && body instanceof URLSearchParams) &&
  !(typeof ArrayBuffer !== "undefined" && body instanceof ArrayBuffer);

const prepareRequest = (options: ApiRequestOptions) => {
  const headers = toHeaders(options.headers, options.authToken);
  withCsrfHeader(headers, options.method);
  withIdempotencyHeader(headers, options.method);
  const body = options.body;

  if (isJsonBody(body)) {
    if (!headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }

    return {
      headers,
      body: JSON.stringify(body),
    };
  }

  return {
    headers,
    body: body as BodyInit | null | undefined,
  };
};

export const request = async <T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<T> => {
  const url = buildUrl(path);
  const { headers, body } = prepareRequest(options);
  const { authToken: _authToken, body: _body, ...fetchOptions } = options;
  let response = await fetch(url, {
    ...fetchOptions,
    headers,
    body,
    credentials: fetchOptions.credentials ?? "include",
  });

  if (response.status === 401 && isAuthRefreshable(path, options)) {
    const refreshedToken = await refreshAccessToken();
    if (refreshedToken) {
      const retryHeaders = new Headers(headers);
      retryHeaders.set("Authorization", `Bearer ${refreshedToken}`);
      withCsrfHeader(retryHeaders, options.method);
      response = await fetch(url, {
        ...fetchOptions,
        headers: retryHeaders,
        body,
        credentials: fetchOptions.credentials ?? "include",
      });
    } else {
      notifyAuthExpired();
    }
  }

  return parseResponse<T>(response, path);
};

export const get = async <T>(path: string) => request<T>(path, { method: "GET" });
export const post = async <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body });
export const put = async <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "PUT", body });
export const del = async <T>(path: string) =>
  request<T>(path, { method: "DELETE" });
export const downloadBlob = async (path: string) => {
  const url = buildUrl(path);
  const response = await fetch(url, {
    method: "GET",
    headers: toHeaders(),
    credentials: "include",
  });

  if (!response.ok) {
    const errorInfo = await parseErrorMessage(response, path);
    throw new Error(errorInfo.user.message);
  }

  return response.blob();
};

export const apiClient = {
  getToken,
  setToken,
  clearToken,
  getUser,
  setUser,
  clearUser,
  get,
  post,
  put,
  del,
  downloadBlob,
  request,
  isSignedIn: () => Boolean(getToken()),
};