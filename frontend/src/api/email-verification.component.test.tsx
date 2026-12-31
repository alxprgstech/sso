import { afterEach, expect, it, vi } from "vitest";
import { api } from "./client";

vi.mock("../telemetry/sentry", () => ({ captureContractFailure: vi.fn() }));

afterEach(() => {
  api.setCsrfToken(null);
  api.setReauthenticationHandler(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("uses the anonymous email route without credentials, CSRF or reauthentication even with existing session state", async () => {
  api.setCsrfToken("synthetic-stale-csrf");
  const handler = vi.fn();
  api.setReauthenticationHandler(handler);
  const fetchMock = vi.fn<
    (url: string, options: RequestInit) => Promise<Response>
  >(
    async () =>
      new Response(JSON.stringify({ status: "ok", message: "neutral" }), {
        headers: { "X-CSRF-Token": "synthetic-unexpected-csrf" },
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  await api.requestAnonymousEmailVerification("viewer@example.test");
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/mfa/email/request", {
    method: "POST",
    credentials: "omit",
    mode: "same-origin",
    redirect: "error",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: "viewer@example.test" }),
  });
  expect(api.getCsrfToken()).toBe("synthetic-stale-csrf");
  expect(handler).not.toHaveBeenCalled();
});

it("does not enter reauthentication on an anonymous email refusal", async () => {
  const handler = vi.fn();
  api.setReauthenticationHandler(handler);
  const fetchMock = vi.fn(
    async () =>
      new Response(JSON.stringify({ error: "reauthentication_required" }), {
        status: 401,
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  await expect(
    api.requestAnonymousEmailVerification("viewer@example.test"),
  ).rejects.toMatchObject({
    code: "reauthentication_required",
    status: 401,
  });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(handler).not.toHaveBeenCalled();
});

it("retains the authenticated account email request", async () => {
  api.setCsrfToken("synthetic-csrf");
  const fetchMock = vi.fn<
    (url: string, options: RequestInit) => Promise<Response>
  >(
    async () => new Response(JSON.stringify({ status: "ok", message: "sent" })),
  );
  vi.stubGlobal("fetch", fetchMock);
  await api.requestEmailVerification();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  const [url, options] = fetchMock.mock.calls[0];
  expect(url).toBe("/api/v1/mfa/email/request");
  expect(options.credentials).toBe("include");
  expect(new Headers(options.headers).get("X-CSRF-Token")).toBe(
    "synthetic-csrf",
  );
  expect(options.body).toBe(JSON.stringify({ email: null }));
});

it.each([
  "null",
  "[]",
  "not JSON",
  JSON.stringify({ status: "incorrect", message: "neutral" }),
  JSON.stringify({ status: "ok" }),
  JSON.stringify({ status: "ok", message: 123 }),
])("rejects a malformed or non-neutral response: %s", async (body) => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(body)));
  await expect(
    api.requestAnonymousEmailVerification("viewer@example.test"),
  ).rejects.toMatchObject({
    code: "invalid_response",
  });
});
