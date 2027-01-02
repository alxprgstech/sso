import {
  Capabilities,
  LoginResponse,
  UserProfile,
  SessionInfo,
  AdminUser,
  AdminClient,
  AuditEventItem,
  RegisterRequest,
  RegisterResponse,
  RegistrationCompleteResponse,
  SystemStatus,
  TOTPSetupResponse,
  RecoveryCodesResponse,
  StepUpDetails,
  StepUpMethod,
  StepUpVerifyResult,
} from "../types/api";
import type { EncodedCreationOptions, EncodedRequestOptions } from "../utils/webauthn";
import { captureContractFailure } from "../telemetry/sentry";
import { canonicalRoute } from "../telemetry/privacy";
import { requestDigest } from "../utils/reauthentication";

export interface SecurityAuthorization {
  authorization: string;
  factor_required: boolean;
  methods?: string[];
  passkey_options?: EncodedRequestOptions | null;
  expires_at?: string;
}

const PASSWORD_CHANGE_ENDPOINT = "/api/v1/auth/change-password";
interface PasswordChangeResponse {
  status: string;
  message: string;
  requires_login: boolean;
}
class PasswordChangeOutcomeUnknown extends Error {
  readonly name = "PasswordChangeOutcomeUnknown";
  readonly cause: unknown;
  constructor(options: { cause: unknown }) {
    super("Не удалось подтвердить результат смены пароля. Не повторяйте автоматически: проверьте состояние сессии или войдите с новым паролем.");
    this.cause = options.cause;
  }
}
class PasswordChangeCancelled extends Error {
  readonly cause: unknown;
  constructor(options: { cause: unknown }) {
    super("Операция отменена");
    this.cause = options.cause;
  }
}
interface PasswordChangeOptions {
  signal: AbortSignal;
  confirmFactor: (proof: SecurityAuthorization, signal: AbortSignal) => Promise<SecurityAuthorization>;
  onCommitStart?: () => void;
}

export interface ApiErrorInit {
  message: string;
  status: number;
  code: string;
  route: string;
  retryAfter?: number;
}

export class ApiError extends Error {
  readonly name = "ApiError";
  readonly status: number;
  readonly code: string;
  readonly route: string;
  readonly retryAfter?: number;

  constructor(init: ApiErrorInit) {
    super(init.message);
    this.status = init.status;
    this.code = init.code;
    this.route = init.route;
    this.retryAfter = init.retryAfter;
  }
}

// Tab-scoped survival of the five-minute sessions-read grant. The server still
// owns the expiry, session binding and security revision; this only keeps the
// documented five-minute window across a page reload instead of re-prompting
// for the password and MFA on every refresh. Never used for mutations.
export const SESSIONS_READ_GRANT_KEY = "alxprgs.sso.sessions-read-grant.v1";

interface StoredSessionGrant {
  authorization: string;
  expiresAt: number;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  if (value === null) return false;
  return typeof value === "object";
}

// Anonymous verification accepts only the neutral server response contract.
function isEmailVerificationResponse(value: unknown): boolean {
  if (!isRecord(value)) return false;
  if (value.status !== "ok") return false;
  return typeof value.message === "string";
}

function isFutureTimestamp(value: unknown): value is number {
  if (typeof value !== "number") return false;
  if (!Number.isFinite(value)) return false;
  return value > Date.now();
}

function validateStoredGrant(value: unknown): StoredSessionGrant | null {
  if (!isRecord(value)) return null;
  if (typeof value.authorization !== "string") return null;
  if (!isFutureTimestamp(value.expiresAt)) return null;
  return { authorization: value.authorization, expiresAt: value.expiresAt };
}

function parseStoredGrant(raw: string): StoredSessionGrant | null {
  try {
    return validateStoredGrant(JSON.parse(raw));
  } catch {
    return null;
  }
}

function readStoredGrant(): StoredSessionGrant | null {
  try {
    const storage = globalThis.sessionStorage;
    if (!storage) return null;
    return parseStoredGrant(storage.getItem(SESSIONS_READ_GRANT_KEY) ?? "");
  } catch {
    // Storage can be disabled by the browser; the request proceeds without it.
    return null;
  }
}

interface PreparedRequest {
  readonly endpoint: string;
  readonly options: RequestInit;
  readonly headers: Headers;
  readonly method: string;
  readonly sessionRead: boolean;
}

function jsonRequestHeaders(options: RequestInit): Headers {
  const headers = new Headers(options.headers || {});
  headers.set("Accept", "application/json");
  if (options.body && typeof options.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  return headers;
}

function retryFromHeader(response: Response): number | undefined {
  const value = Number(response.headers.get("Retry-After"));
  return Number.isFinite(value) && value > 0 ? value : undefined;
}

type ErrorResponseBody = Awaited<ReturnType<Response["json"]>>;

function responseErrorMessage(data: ErrorResponseBody, fallback: string): string {
  return data.detail?.detail || data.detail || data.error_description || data.error || fallback;
}

function responseErrorCode(data: ErrorResponseBody, fallback: string): string {
  return data.error || data.detail?.error || fallback;
}

function retryFromBody(data: ErrorResponseBody): number | undefined {
  const value = data.retry_after ?? data.detail?.retry_after;
  return typeof value === "number" && Number.isFinite(value) ? value : undefined;
}

async function parseApiError(endpoint: string, response: Response): Promise<ApiErrorInit> {
  let message = `Ошибка HTTP ${response.status}`;
  let code = response.status < 500 ? "request_rejected" : "server_unavailable";
  let retryAfter: number | undefined;
  try {
    const errorData = await response.json();
    code = responseErrorCode(errorData, code);
    message = responseErrorMessage(errorData, message);
    retryAfter = retryFromBody(errorData);
  } catch {
    // The fallback still describes a non-JSON HTTP error.
  }
  return {
    message,
    status: response.status,
    code,
    route: canonicalRoute(endpoint),
    retryAfter: retryAfter ?? retryFromHeader(response),
  };
}

class ApiClient {
  private csrfToken: string | null = null;
  private sessionReadGrant: StoredSessionGrant | null = null;
  private sessionGeneration = 0;
  private pendingReadProofs = new Map<string, Promise<SecurityAuthorization>>();
  // Controllers only: never put password or mutation proofs in global state.
  private passwordChanges = new Set<AbortController>();
  private reauthenticationHandler:
    | ((action: string, digest: string) => Promise<SecurityAuthorization>)
    | null = null;

  setReauthenticationHandler(
    handler: ((action: string, digest: string) => Promise<SecurityAuthorization>) | null,
  ) {
    this.reauthenticationHandler = handler;
  }

  clearSessionReadGrant() {
    this.sessionGeneration++;
    for (const operation of this.passwordChanges) operation.abort();
    this.passwordChanges.clear();
    this.pendingReadProofs.clear();
    this.forgetSessionReadGrant();
  }

  private assertSameSession(generation: number, endpoint: string) {
    if (generation !== this.sessionGeneration) {
      throw new ApiError({
        status: 409,
        code: "session_changed",
        route: canonicalRoute(endpoint),
        message: "Контекст сессии изменился. Повторите запрос.",
      });
    }
  }

  private forgetSessionReadGrant() {
    this.sessionReadGrant = null;
    try {
      globalThis.sessionStorage?.removeItem(SESSIONS_READ_GRANT_KEY);
    } catch {
      // Storage can be disabled by the browser; the in-memory grant still works.
    }
  }

  private rememberSessionReadGrant(proof: SecurityAuthorization) {
    const parsed = proof.expires_at ? Date.parse(proof.expires_at) : NaN;
    const expiresAt = Number.isFinite(parsed) ? parsed : Date.now() + 5 * 60 * 1000;
    if (expiresAt <= Date.now()) {
      this.forgetSessionReadGrant();
      return;
    }
    this.sessionReadGrant = { authorization: proof.authorization, expiresAt };
    try {
      globalThis.sessionStorage?.setItem(
        SESSIONS_READ_GRANT_KEY,
        JSON.stringify({ authorization: proof.authorization, expiresAt }),
      );
    } catch {
      // A grant that cannot be persisted is simply requested again next reload.
    }
  }

  private storedSessionReadGrant(): string | null {
    if (this.sessionReadGrant && isFutureTimestamp(this.sessionReadGrant.expiresAt)) {
      return this.sessionReadGrant.authorization;
    }
    const stored = readStoredGrant();
    if (!stored) {
      this.forgetSessionReadGrant();
      return null;
    }
    this.sessionReadGrant = stored;
    return stored.authorization;
  }

  async startReauthentication(action: string, payload_hash: string, current_password: string, signal?: AbortSignal): Promise<SecurityAuthorization> {
    return this.request("/api/v1/auth/reauthentication", { method: "POST", body: JSON.stringify({ action, payload_hash, current_password }), signal }, false);
  }

  async confirmReauthentication(authorization: string, method: string, code?: string, credential?: object, signal?: AbortSignal): Promise<SecurityAuthorization> {
    return this.request("/api/v1/auth/reauthentication/factor", { method: "POST", body: JSON.stringify({ authorization, method, code, credential }), signal }, false);
  }

  setCsrfToken(token: string | null) {
    if (this.csrfToken !== token || token === null) this.clearSessionReadGrant();
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken;
  }

  async getClientContext(clientId: string, redirectUri: string): Promise<{client_name:string;redirect_origin:string}> {
    const query=new URLSearchParams({client_id:clientId,redirect_uri:redirectUri});
    return this.request(`/oauth/client-context?${query.toString()}`);
  }

  async getStepUpRequest(token: string): Promise<StepUpDetails> {
    return this.request<StepUpDetails>(`/api/v1/step-up/requests/${encodeURIComponent(token)}`);
  }

  async getStepUpPasskeyOptions(token: string, plan: string): Promise<EncodedRequestOptions | { publicKey: EncodedRequestOptions }> {
    return this.request(`/api/v1/step-up/requests/${encodeURIComponent(token)}/passkey/options`, {
      method: "POST",
      body: JSON.stringify({ plan }),
    });
  }

  async verifyStepUpFactor(
    token: string,
    plan: string,
    method: StepUpMethod,
    values: { password?: string; code?: string; credential?: object },
  ): Promise<StepUpVerifyResult> {
    return this.request<StepUpVerifyResult>(
      `/api/v1/step-up/requests/${encodeURIComponent(token)}/verify`,
      { method: "POST", body: JSON.stringify({ plan, method, ...values }) },
    );
  }

  async denyStepUpRequest(token: string): Promise<{ status: "denied"; redirect_to: string | null }> {
    return this.request<{ status: "denied"; redirect_to: string | null }>(
      `/api/v1/step-up/requests/${encodeURIComponent(token)}/deny`,
      { method: "POST" },
    );
  }

  async getLegalDocuments(): Promise<import("../types/api").LegalDocuments> {
    return this.request("/api/v1/legal/documents");
  }
  async acceptLegalDocuments(versions: Record<string, string>): Promise<void> {
    await this.request("/api/v1/auth/legal-acceptance", { method: "POST", body: JSON.stringify({ terms_accepted: true, data_processing_consent: true, legal_versions: versions }) });
  }
  async getDeletionStatus(): Promise<import("../types/api").DeletionStatus> {
    return this.request("/api/v1/auth/account-deletion");
  }
  async reauthenticateDeletion(action: "request" | "cancel", current_password: string): Promise<import("../types/api").DeletionAuthorization> {
    return this.request("/api/v1/auth/account-deletion/reauthenticate", { method: "POST", body: JSON.stringify({ action, current_password }) });
  }
  async confirmDeletionFactor(payload: { action: "request" | "cancel"; authorization: string; method: string; code?: string; credential?: unknown }): Promise<import("../types/api").DeletionAuthorization> {
    return this.request("/api/v1/auth/account-deletion/confirm-factor", { method: "POST", body: JSON.stringify(payload) });
  }
  async submitDeletion(action: "request" | "cancel", authorization: string): Promise<import("../types/api").DeletionStatus> {
    return this.request("/api/v1/auth/account-deletion", { method: action === "request" ? "POST" : "DELETE", body: JSON.stringify({ authorization }) });
  }

  private prepareRequest(endpoint: string, options: RequestInit): PreparedRequest {
    const headers = jsonRequestHeaders(options);
    const method = options.method?.toUpperCase() || "GET";
    const sessionRead = method === "GET" && endpoint === "/api/v1/auth/sessions";
    if (sessionRead && !headers.has("X-Reauthentication")) {
      const grant = this.storedSessionReadGrant();
      if (grant) headers.set("X-Reauthentication", grant);
    }
    if (["POST", "PUT", "DELETE", "PATCH"].includes(method) && this.csrfToken) {
      headers.set("X-CSRF-Token", this.csrfToken);
    }
    return { endpoint, options, headers, method, sessionRead };
  }

  private acceptResponseSession(generation: number, endpoint: string, response: Response): number {
    this.assertSameSession(generation, endpoint);
    const newCsrf = response.headers.get("X-CSRF-Token");
    if (!newCsrf || newCsrf === this.csrfToken) return generation;
    // On initial reload, keep the tab's grant; a known session transition
    // invalidates both stored and still-pending authorizations.
    if (this.csrfToken !== null) this.clearSessionReadGrant();
    this.csrfToken = newCsrf;
    return this.sessionGeneration;
  }

  private requestReadProof(key: string, authorize: () => Promise<SecurityAuthorization>) {
    const pending = this.pendingReadProofs.get(key);
    if (pending) return pending;
    const proofRequest = authorize();
    this.pendingReadProofs.set(key, proofRequest);
    const forget = () => {
      if (this.pendingReadProofs.get(key) === proofRequest) this.pendingReadProofs.delete(key);
    };
    proofRequest.then(forget, forget);
    return proofRequest;
  }

  private async reauthenticateRequest<T>(
    context: PreparedRequest, generation: number, failure: ApiErrorInit,
  ): Promise<T> {
    const { endpoint, options } = context;
    const digest = await requestDigest(typeof options.body === "string" ? options.body : "");
    this.assertSameSession(generation, endpoint);
    // Use the currently registered UI, never a handler detached while the
    // digest was pending. A rejected grant must not survive the next prompt.
    if (context.sessionRead) this.forgetSessionReadGrant();
    const handler = this.reauthenticationHandler;
    if (!handler) throw new ApiError(failure);
    const action = `${context.method} ${endpoint}`;
    const authorize = () => handler.call(this, action, digest);
    // Concurrent identical reads share a prompt; one-use write proofs never do.
    const proof = await (context.sessionRead
      ? this.requestReadProof(`${action}\u0000${digest}`, authorize)
      : authorize());
    this.assertSameSession(generation, endpoint);
    if (context.sessionRead) this.rememberSessionReadGrant(proof);
    context.headers.set("X-Reauthentication", proof.authorization);
    return this.request<T>(endpoint, { ...options, headers: context.headers }, false);
  }

  private async readPayload<T>(endpoint: string, response: Response, generation: number): Promise<T> {
    if (response.status === 204) return {} as T;
    try {
      const payload: unknown = await response.json();
      if (!payload || typeof payload !== "object") throw new Error("Invalid JSON contract");
      this.assertSameSession(generation, endpoint);
      return payload as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      captureContractFailure();
      throw new ApiError({
        message: "Некорректный ответ сервера",
        status: response.status,
        code: "invalid_response",
        route: canonicalRoute(endpoint),
      });
    }
  }

  private async request<T>(endpoint: string, options: RequestInit = {}, allowReauthentication = true): Promise<T> {
    const generation = this.sessionGeneration;
    const context = this.prepareRequest(endpoint, options);
    const response = await fetch(context.endpoint, {
      ...context.options,
      headers: context.headers,
      credentials: "include",
    });
    const responseGeneration = this.acceptResponseSession(generation, endpoint, response);
    if (response.ok) return this.readPayload<T>(endpoint, response, responseGeneration);
    const failure = await parseApiError(endpoint, response);
    if (failure.code === "reauthentication_required" && allowReauthentication && this.reauthenticationHandler) {
      return this.reauthenticateRequest<T>(context, responseGeneration, failure);
    }
    throw new ApiError(failure);
  }

  // --- Auth & Capabilities ---
  async getCapabilities(): Promise<Capabilities> {
    return this.request<Capabilities>("/api/v1/auth/capabilities");
  }

  async login(username: string, password: string): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    if ("csrf_token" in res) {
      this.setCsrfToken(res.csrf_token);
    }
    return res;
  }

  async logout(): Promise<void> {
    await this.request("/api/v1/auth/logout", { method: "POST" });
    this.setCsrfToken(null);
  }

  async getMe(): Promise<UserProfile> {
    return this.request<UserProfile>("/api/v1/auth/me");
  }

  async getSessionElevationPasskeyOptions(): Promise<
    EncodedRequestOptions | { publicKey: EncodedRequestOptions }
  > {
    return this.request("/api/v1/auth/session/elevate/passkey/options", {
      method: "POST",
    });
  }

  async elevateSession(
    method: "totp" | "passkey" | "recovery_code",
    values: { code?: string; credential?: object },
  ): Promise<UserProfile> {
    return this.request<UserProfile>("/api/v1/auth/session/elevate", {
      method: "POST",
      body: JSON.stringify({ method, ...values }),
    });
  }

  private async startPasswordChangeProof(current: string, digest: string, signal: AbortSignal) {
    try {
      return await this.startReauthentication(
        `POST ${PASSWORD_CHANGE_ENDPOINT}`, digest, current, signal,
      );
    } catch (caught) {
      if (signal.aborted) throw new PasswordChangeCancelled({ cause: caught });
      if (caught instanceof ApiError && caught.code === "reauthentication_required") {
        throw new ApiError({
          status: caught.status, code: caught.code, route: caught.route,
          message: "Текущий пароль не подтверждён или сессия истекла. Повторите смену пароля.",
        });
      }
      throw caught;
    }
  }

  private async commitPasswordChange(body: string, authorization: string, signal: AbortSignal) {
    try {
      const result = await this.request<PasswordChangeResponse>(PASSWORD_CHANGE_ENDPOINT, {
        method: "POST", body, headers: { "X-Reauthentication": authorization }, signal,
      }, false);
      if (result.status !== "ok" || typeof result.message !== "string" || typeof result.requires_login !== "boolean") {
        throw new Error("Unexpected password change response");
      }
      return result;
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 422 && caught.code === "invalid_request") {
        throw new ApiError({
          status: caught.status, code: caught.code, route: caught.route,
          message: "Пароль не соответствует требованиям безопасности. Выберите другой пароль.",
        });
      }
      if (caught instanceof ApiError && caught.status < 500 &&
          caught.code !== "invalid_response" && caught.code !== "session_changed") throw caught;
      throw new PasswordChangeOutcomeUnknown({ cause: caught });
    }
  }

  async changePassword(currentPassword: string, newPassword: string, options?: PasswordChangeOptions): Promise<PasswordChangeResponse> {
    const generation = this.sessionGeneration;
    const body = JSON.stringify({ current_password: currentPassword, new_password: newPassword });
    // The same body is hashed and sent exactly once. The entered current
    // password authenticates the existing server-side reauth operation; it
    // is not retained by the generic dialog, cookie, or read-grant storage.
    const operation = new AbortController();
    const abort = () => operation.abort();
    options?.signal.addEventListener("abort", abort, { once: true });
    if (options?.signal.aborted) abort();
    this.passwordChanges.add(operation);
    const check = () => {
      this.assertSameSession(generation, PASSWORD_CHANGE_ENDPOINT);
      if (operation.signal.aborted) throw new Error("Операция отменена");
    };
    try {
      check();
      const digest = await requestDigest(body);
      check();
      let proof = await this.startPasswordChangeProof(currentPassword, digest, operation.signal);
      check();
      if (proof.factor_required) {
        if (!options) throw new Error("Необходимо подтвердить второй фактор");
        proof = await options.confirmFactor(proof, operation.signal);
        check();
      }
      if (proof.factor_required !== false || typeof proof.authorization !== "string" || !proof.authorization) {
        throw new Error("Не получено подтверждение операции");
      }
      // The following send may commit even if its response is lost. Disable
      // cancellation before dispatch; never retry automatically or claim an
      // unobserved rollback. The server still owns proof expiry and one use.
      options?.onCommitStart?.();
      check();
      return await this.commitPasswordChange(body, proof.authorization, operation.signal);
    } finally {
      options?.signal.removeEventListener("abort", abort);
      this.passwordChanges.delete(operation);
    }
  }

  async getSessions(): Promise<SessionInfo[]> {
    return this.request<SessionInfo[]>("/api/v1/auth/sessions");
  }

  async revokeSession(sessionId: string): Promise<void> {
    await this.request(`/api/v1/auth/sessions/${sessionId}`, { method: "DELETE" });
  }

  async revokeOtherSessions(): Promise<{ status: string; revoked_count: number }> {
    return this.request("/api/v1/auth/sessions", { method: "DELETE" });
  }

  // --- Admin API ---
  async getAdminUsers(offset = 0, limit = 50, search?: string): Promise<AdminUser[]> {
    const query = new URLSearchParams({ offset: String(offset), limit: String(limit) });
    if (search) query.set("search", search);
    return this.request<AdminUser[]>(`/api/v1/admin/users?${query.toString()}`);
  }

  async createAdminUser(data: { username: string; email: string; password: string; roles: string[]; is_superuser: boolean }): Promise<AdminUser> {
    return this.request<AdminUser>("/api/v1/admin/users", {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  async updateAdminUser(userId: string, data: Partial<AdminUser> & { new_password?: string }): Promise<AdminUser> {
    return this.request<AdminUser>(`/api/v1/admin/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(data),
    });
  }

  async revokeUserSessions(userId: string): Promise<{ status: string; revoked_count: number }> {
    return this.request(`/api/v1/admin/users/${userId}/sessions/revoke`, { method: "POST" });
  }

  async getAdminClients(): Promise<AdminClient[]> {
    return this.request<AdminClient[]>("/api/v1/admin/clients");
  }

  async createAdminClient(data: {
    client_name: string;
    client_type: string;
    redirect_uris: string[];
    allowed_scopes?: string[];
    step_up_enabled?: boolean;
    step_up_assurance_levels?: string[];
    step_up_actions?: string[];
    step_up_max_ttl_seconds?: number;
  }): Promise<AdminClient> {
    return this.request<AdminClient>("/api/v1/admin/clients", {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  async rotateClientSecret(clientId: string): Promise<AdminClient> {
    return this.request<AdminClient>(`/api/v1/admin/clients/${clientId}/rotate-secret`, {
      method: "POST",
    });
  }

  async updateClientRedirectUris(
    clientId: string,
    data: {
      redirect_uris: string[];
      confirm_removed_redirect_uris?: string[];
    },
  ): Promise<AdminClient> {
    return this.request<AdminClient>(
      `/api/v1/admin/clients/${clientId}/redirect-uris`,
      {
        method: "PUT",
        body: JSON.stringify(data),
      },
    );
  }

  async deleteClient(clientId: string): Promise<void> {
    await this.request(`/api/v1/admin/clients/${clientId}`, {
      method: "DELETE",
    });
  }

  async register(data: RegisterRequest): Promise<RegisterResponse> {
    return this.request<RegisterResponse>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(data),
    });
  }

  async confirmRegistrationCode(challengeId: string, code: string): Promise<RegistrationCompleteResponse> {
    return this.request<RegistrationCompleteResponse>("/api/v1/auth/register/confirm-code", {
      method: "POST",
      body: JSON.stringify({ challenge_id: challengeId, code }),
    });
  }

  async confirmRegistrationLink(token: string): Promise<RegistrationCompleteResponse> {
    return this.request<RegistrationCompleteResponse>("/api/v1/auth/register/confirm-link", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  }

  async previewRegistrationLink(token: string): Promise<{ request_details: Record<string, string> }> {
    return this.request<{ request_details: Record<string, string> }>("/api/v1/auth/register/preview-link", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  }

  async resendRegistration(challengeId: string): Promise<RegisterResponse> {
    return this.request<RegisterResponse>("/api/v1/auth/register/resend", {
      method: "POST",
      body: JSON.stringify({ challenge_id: challengeId }),
    });
  }

  async getSystemStatus(): Promise<SystemStatus> {
    return this.request<SystemStatus>("/api/v1/admin/system/status");
  }

  async updateRegistrationMode(mode: string): Promise<SystemStatus> {
    // The action-bound X-Reauthentication proof (password + MFA, one use) is
    // collected by the dialog after the 401; the body must not carry the
    // administrator password a second time.
    return this.request<SystemStatus>("/api/v1/admin/system/registration-mode", {
      method: "POST",
      body: JSON.stringify({ mode }),
    });
  }

  async getAuditEvents(offset = 0, limit = 50, filter = ""): Promise<AuditEventItem[]> {
    const query = new URLSearchParams({ offset: String(offset), limit: String(limit) });
    if (filter.trim()) query.set("q", filter.trim());
    return this.request<AuditEventItem[]>(`/api/v1/admin/audit?${query}`);
  }

  async downloadAudit(format: "jsonl" | "csv", filter = ""): Promise<void> {
    const query = new URLSearchParams({ format });
    if (filter.trim()) query.set("q", filter.trim());
    const response = await fetch(`/api/v1/admin/audit/export?${query}`, { credentials: "include" });
    if (!response.ok) throw new Error(`Ошибка выгрузки аудита: HTTP ${response.status}`);
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    try {
      const link = document.createElement("a");
      link.href = url;
      link.download = `alxprgs-audit.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  // --- Passkey / WebAuthn API (G4-PASSKEY) ---
  async getPasskeyRegistrationOptions(): Promise<EncodedCreationOptions | { publicKey: EncodedCreationOptions }> {
    return this.request<EncodedCreationOptions | { publicKey: EncodedCreationOptions }>("/api/v1/mfa/passkey/register/options", {
      method: "POST",
    });
  }

  async verifyPasskeyRegistration(credential: object, name = "Passkey"): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/passkey/register/verify", {
      method: "POST",
      body: JSON.stringify({ credential, name }),
    });
  }

  async getPasskeyCredentials(): Promise<Array<{ id: string; name: string; sign_count: number }>> {
    return this.request<Array<{ id: string; name: string; sign_count: number }>>("/api/v1/mfa/passkey/credentials");
  }

  async deletePasskeyCredential(id: string): Promise<{ status: string }> {
    return this.request<{ status: string }>(`/api/v1/mfa/passkey/credentials/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  }

  async getPasskeyAuthOptions(): Promise<EncodedRequestOptions | { publicKey: EncodedRequestOptions }> {
    return this.request<EncodedRequestOptions | { publicKey: EncodedRequestOptions }>("/api/v1/mfa/passkey/auth/options", {
      method: "POST",
    });
  }

  async verifyPasskeyAuth(credential: object, mfaToken?: string): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>("/api/v1/mfa/passkey/auth/verify", {
      method: "POST",
      body: JSON.stringify({ credential, mfa_token: mfaToken }),
    });
    if ("csrf_token" in res) {
      this.csrfToken = res.csrf_token;
    }
    return res;
  }

  // --- TOTP API (SEC-FLAG-01) ---
  async setupTotp(): Promise<TOTPSetupResponse> {
    return this.request<TOTPSetupResponse>("/api/v1/mfa/totp/setup", {
      method: "POST",
    });
  }

  async confirmTotp(code: string): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/totp/confirm", {
      method: "POST",
      body: JSON.stringify({ code }),
    });
  }

  async verifyTotpLogin(code: string, mfaToken: string): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>("/api/v1/mfa/totp/verify", {
      method: "POST",
      body: JSON.stringify({ code, mfa_token: mfaToken }),
    });
    if ("csrf_token" in res) {
      this.csrfToken = res.csrf_token;
    }
    return res;
  }

  async deleteTotp(): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/totp", {
      method: "DELETE",
    });
  }

  // --- Recovery Codes API (SEC-FLAG-02) ---
  async generateRecoveryCodes(): Promise<RecoveryCodesResponse> {
    return this.request<RecoveryCodesResponse>("/api/v1/mfa/recovery-codes/generate", {
      method: "POST",
    });
  }

  async verifyRecoveryCodeLogin(recoveryCode: string, mfaToken: string): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>("/api/v1/mfa/recovery-codes/verify", {
      method: "POST",
      body: JSON.stringify({ recovery_code: recoveryCode, mfa_token: mfaToken }),
    });
    if ("csrf_token" in res) {
      this.csrfToken = res.csrf_token;
    }
    return res;
  }

  // --- Email Verification API (SEC-FLAG-07) ---
  // The login-page verification request must never enter the authenticated
  // email-change flow, even if a stale session or CSRF token is present.
  async requestAnonymousEmailVerification(email: string): Promise<void> {
    const endpoint = "/api/v1/mfa/email/request";
    const response = await fetch(endpoint, {
      method: "POST",
      credentials: "omit",
      mode: "same-origin",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    if (!response.ok) throw new ApiError(await parseApiError(endpoint, response));
    const payload: unknown = await response.json().catch(() => null);
    if (!isEmailVerificationResponse(payload)) {
      throw new ApiError({
        message: "Некорректный ответ сервера",
        status: response.status,
        code: "invalid_response",
        route: canonicalRoute(endpoint),
      });
    }
  }

  async requestEmailVerification(email?: string): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/email/request", {
      method: "POST",
      body: JSON.stringify({ email: email || null }),
    });
  }

  async confirmEmailVerification(token: string): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/email/confirm", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  }

  async confirmEmailCode(email: string, code: string): Promise<{ status: string; message: string }> {
    return this.request<{ status: string; message: string }>("/api/v1/mfa/email/confirm-code", {
      method: "POST",
      body: JSON.stringify({ email, code }),
    });
  }
}

export const api = new ApiClient();
