import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { webcrypto } from "node:crypto";
import { api, type SecurityAuthorization } from "./client";
import { requestDigest } from "../utils/reauthentication";

const path = "/api/v1/auth/change-password";
const current = "SyntheticOldPassword2026!";
const next = "SyntheticNewPassword2026!";
const body = JSON.stringify({ current_password: current, new_password: next });
const csrf = "synthetic-csrf";
const complete = { authorization: "synthetic-one-use", factor_required: false };
const challenge = {
  authorization: "synthetic-incomplete",
  factor_required: true,
  methods: ["totp"],
  expires_at: new Date(Date.now() + 300_000).toISOString(),
};
const response = () =>
  Response.json({
    status: "ok",
    requires_login: true,
    message: "synthetic success",
  });

beforeEach(() => {
  api.setCsrfToken(csrf);
  vi.stubGlobal("crypto", webcrypto);
});
afterEach(() => {
  api.setCsrfToken(null);
  api.setReauthenticationHandler(null);
  vi.unstubAllGlobals();
  window.sessionStorage.clear();
  window.localStorage.clear();
});

function mockTransport(started: SecurityAuthorization, changed = response()) {
  const calls: {
    path: string;
    method: string;
    body: string;
    csrf: string | null;
    proof: string | null;
  }[] = [];
  const fetch = vi.fn(async (url: string, options: RequestInit) => {
    const headers = new Headers(options.headers);
    calls.push({
      path: url,
      method: options.method!,
      body: String(options.body),
      csrf: headers.get("X-CSRF-Token"),
      proof: headers.get("X-Reauthentication"),
    });
    if (url === "/api/v1/auth/reauthentication") return Response.json(started);
    if (url === "/api/v1/auth/reauthentication/factor")
      return Response.json(complete);
    if (url === path) return changed;
    throw new Error("Unexpected route");
  });
  vi.stubGlobal("fetch", fetch);
  return calls;
}

it("confirms the entered password once for the exact action/body and sends only one authorized mutation", async () => {
  const calls = mockTransport(complete);
  const generic = vi.fn();
  api.setReauthenticationHandler(generic);
  const factor = vi.fn();
  await expect(
    api.changePassword(current, next, {
      signal: new AbortController().signal,
      confirmFactor: factor,
    }),
  ).resolves.toMatchObject({ requires_login: true });
  expect(calls).toEqual([
    {
      path: "/api/v1/auth/reauthentication",
      method: "POST",
      csrf,
      proof: null,
      body: JSON.stringify({
        action: `POST ${path}`,
        payload_hash: await requestDigest(body),
        current_password: current,
      }),
    },
    { path, method: "POST", csrf, proof: complete.authorization, body },
  ]);
  expect(generic).not.toHaveBeenCalled();
  expect(factor).not.toHaveBeenCalled();
  expect(window.sessionStorage.length).toBe(0);
  expect(window.localStorage.length).toBe(0);
});

it("completes configured MFA before a single password mutation, without a generic password prompt", async () => {
  const calls = mockTransport(challenge);
  const factor = vi.fn((issued: SecurityAuthorization, signal: AbortSignal) =>
    api.confirmReauthentication(
      issued.authorization,
      "totp",
      "123456",
      undefined,
      signal,
    ),
  );
  const generic = vi.fn();
  api.setReauthenticationHandler(generic);
  await api.changePassword(current, next, {
    signal: new AbortController().signal,
    confirmFactor: factor,
  });
  expect(factor).toHaveBeenCalledExactlyOnceWith(
    challenge,
    expect.any(AbortSignal),
  );
  expect(calls.map((call) => call.path)).toEqual([
    "/api/v1/auth/reauthentication",
    "/api/v1/auth/reauthentication/factor",
    path,
  ]);
  expect(calls[1].proof).toBeNull();
  expect(calls[2].proof).toBe(complete.authorization);
  expect(generic).not.toHaveBeenCalled();
});

it("does not mutate on refused current password", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValue(
      Response.json({ error: "reauthentication_required" }, { status: 401 }),
    );
  vi.stubGlobal("fetch", fetch);
  const factor = vi.fn();
  await expect(
    api.changePassword(current, next, {
      signal: new AbortController().signal,
      confirmFactor: factor,
    }),
  ).rejects.toMatchObject({
    code: "reauthentication_required",
    status: 401,
  });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(factor).not.toHaveBeenCalled();
});

it("does not mutate on missing, cancelled or denied second factor", async () => {
  const first = mockTransport(challenge);
  await expect(api.changePassword(current, next)).rejects.toThrow(
    "второй фактор",
  );
  expect(first).toHaveLength(1);

  const second = mockTransport(challenge);
  const factor = vi.fn().mockRejectedValue(new Error("Операция отменена"));
  await expect(
    api.changePassword(current, next, {
      signal: new AbortController().signal,
      confirmFactor: factor,
    }),
  ).rejects.toThrow("Операция отменена");
  expect(second).toHaveLength(1);

  const third = mockTransport(challenge);
  await expect(
    api.changePassword(current, next, {
      signal: new AbortController().signal,
      confirmFactor: async () => challenge,
    }),
  ).rejects.toThrow("Не получено подтверждение");
  expect(third).toHaveLength(1);
});

it("does not retry an expired/consumed proof or invalid password policy automatically", async () => {
  for (const status of [401, 422]) {
    const calls = mockTransport(
      complete,
      Response.json(
        {
          error:
            status === 401 ? "reauthentication_required" : "invalid_request",
        },
        { status },
      ),
    );
    const generic = vi.fn();
    api.setReauthenticationHandler(generic);
    await expect(api.changePassword(current, next)).rejects.toMatchObject({
      status,
    });
    expect(calls.map((call) => call.path)).toEqual([
      "/api/v1/auth/reauthentication",
      path,
    ]);
    expect(generic).not.toHaveBeenCalled();
  }
});

it("fails closed on a session generation change or explicit cancel during factor confirmation", async () => {
  for (const switchSession of [false, true]) {
    const calls = mockTransport(challenge);
    const controller = new AbortController();
    let finish!: (proof: SecurityAuthorization) => void;
    const pending = api.changePassword(current, next, {
      signal: controller.signal,
      confirmFactor: () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    const refusal = expect(pending).rejects.toThrow();
    await vi.waitFor(() => expect(finish).toBeTypeOf("function"));
    if (switchSession) api.setCsrfToken("synthetic-different-session");
    else controller.abort();
    finish(complete);
    await refusal;
    expect(calls).toHaveLength(1);
  }
});

it("reports a lost final response as ambiguous and does not retry automatically", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json(complete))
    .mockRejectedValueOnce(new TypeError("network interrupted"));
  vi.stubGlobal("fetch", fetch);
  const committing = vi.fn();
  await expect(
    api.changePassword(current, next, {
      signal: new AbortController().signal,
      confirmFactor: vi.fn(),
      onCommitStart: committing,
    }),
  ).rejects.toThrow("Не удалось подтвердить результат смены пароля");
  expect(committing).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledTimes(2);
});
