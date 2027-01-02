import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { webcrypto } from "node:crypto";
import { api } from "../api/client";
import { ForcedPasswordPage } from "./ForcedPasswordPage";

const auth = vi.hoisted(() => ({
  user: { id: "synthetic-user" },
  forgetRevokedSession: vi.fn(),
  checkSessionStatus: vi.fn(),
  logout: vi.fn(),
}));
vi.mock("../context/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("../components/AuthSurface", () => ({
  AuthSurface: ({
    children,
    title,
  }: {
    children: React.ReactNode;
    title: string;
  }) => (
    <>
      <h1>{title}</h1>
      {children}
    </>
  ),
}));

const current = "SyntheticTemporary2026!";
const next = "SyntheticPermanent2026!";
const proof = () => ({
  authorization: "synthetic-challenge",
  factor_required: true,
  methods: ["totp"],
  expires_at: new Date(Date.now() + 300_000).toISOString(),
});
const success = () =>
  Response.json({
    status: "ok",
    message: "Пароль изменён",
    requires_login: true,
  });

function submit() {
  fireEvent.change(screen.getByLabelText("Временный пароль"), {
    target: { value: current },
  });
  fireEvent.change(screen.getByLabelText("Новый пароль", { exact: true }), {
    target: { value: next },
  });
  fireEvent.change(screen.getByLabelText("Повторите новый пароль"), {
    target: { value: next },
  });
  fireEvent.click(screen.getByRole("button", { name: "Сменить пароль" }));
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ForcedPasswordPage />
    </MemoryRouter>,
  );
}

async function emptyAndFocused() {
  const input = await screen.findByLabelText("Временный пароль");
  expect(input).toHaveProperty("value", "");
  expect(screen.getByLabelText("Новый пароль", { exact: true })).toHaveProperty(
    "value",
    "",
  );
  expect(screen.getByLabelText("Повторите новый пароль")).toHaveProperty(
    "value",
    "",
  );
  await waitFor(() => expect(document.activeElement).toBe(input));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("crypto", webcrypto);
  api.setCsrfToken("synthetic-csrf");
});
afterEach(() => {
  cleanup();
  api.setCsrfToken(null);
  vi.unstubAllGlobals();
});

it("retries a spent TOTP on the same challenge without returning to password entry", async () => {
  const transport = vi
    .fn()
    .mockResolvedValueOnce(Response.json(proof()))
    .mockResolvedValueOnce(
      Response.json(
        {
          error: "totp_code_reused",
          detail: "Этот код уже был использован",
          retry_after: 1,
        },
        { status: 401 },
      ),
    )
    .mockResolvedValueOnce(
      Response.json({
        factor_required: false,
        authorization: "synthetic-confirmed",
      }),
    )
    .mockResolvedValueOnce(success());
  vi.stubGlobal("fetch", transport);
  renderPage();
  submit();
  fireEvent.change(await screen.findByLabelText("Код подтверждения"), {
    target: { value: "123456" },
  });
  expect(screen.queryByLabelText("Временный пароль")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
  await screen.findByText("Этот код уже был использован");
  expect(screen.getByLabelText("Код подтверждения")).toHaveProperty(
    "value",
    "",
  );
  expect(screen.getByRole("button", { name: "Подтвердить" })).toHaveProperty(
    "disabled",
    true,
  );
  expect(screen.queryByLabelText("Временный пароль")).toBeNull();
  await waitFor(
    () =>
      expect(
        screen.getByRole("button", { name: "Подтвердить" }),
      ).toHaveProperty("disabled", false),
    { timeout: 2500 },
  );
  fireEvent.change(screen.getByLabelText("Код подтверждения"), {
    target: { value: "654321" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить" }));
  await waitFor(() =>
    expect(auth.forgetRevokedSession).toHaveBeenCalledTimes(1),
  );
  expect(transport.mock.calls.map((call) => call[0])).toEqual([
    "/api/v1/auth/reauthentication",
    "/api/v1/auth/reauthentication/factor",
    "/api/v1/auth/reauthentication/factor",
    "/api/v1/auth/change-password",
  ]);
  expect(JSON.parse(transport.mock.calls[1][1].body).authorization).toBe(
    JSON.parse(transport.mock.calls[2][1].body).authorization,
  );
});

it("can cancel in-flight initial authorization with no mutation and returns to empty focused fields", async () => {
  const transport = vi.fn(
    (_url: string, options: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        options.signal?.addEventListener(
          "abort",
          () => reject(new DOMException("cancelled", "AbortError")),
          { once: true },
        );
      }),
  );
  vi.stubGlobal("fetch", transport);
  renderPage();
  submit();
  await waitFor(() => expect(transport).toHaveBeenCalledTimes(1));
  fireEvent.click(
    screen.getByRole("button", { name: "Отменить подтверждение" }),
  );
  await screen.findByText("Операция отменена");
  await emptyAndFocused();
  expect(transport).toHaveBeenCalledTimes(1);
  expect(auth.forgetRevokedSession).not.toHaveBeenCalled();
});

it("can cancel the inline MFA step or lose a session without sending the password change", async () => {
  const transport = vi
    .fn()
    .mockResolvedValueOnce(Response.json(proof()))
    .mockResolvedValueOnce(Response.json(proof()));
  vi.stubGlobal("fetch", transport);
  renderPage();
  submit();
  await screen.findByLabelText("Код подтверждения");
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await screen.findByText("Операция отменена");
  await emptyAndFocused();
  submit();
  await screen.findByLabelText("Код подтверждения");
  act(() => api.setCsrfToken("synthetic-other-session"));
  await screen.findByText("Операция отменена");
  await emptyAndFocused();
  expect(transport).toHaveBeenCalledTimes(2);
});

it("clears the submitted fields and shows a safe policy denial using the real 422 contract", async () => {
  const transport = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        authorization: "synthetic-proof",
        factor_required: false,
      }),
    )
    .mockResolvedValueOnce(
      Response.json(
        {
          error: "invalid_request",
          detail: "Проверьте формат и допустимые значения полей",
        },
        { status: 422 },
      ),
    );
  vi.stubGlobal("fetch", transport);
  renderPage();
  submit();
  await screen.findByText(/Пароль не соответствует требованиям безопасности/);
  await emptyAndFocused();
  expect(auth.forgetRevokedSession).not.toHaveBeenCalled();
});

it("does not allow cancellation once the final mutation is in flight and reports an ambiguous outcome", async () => {
  let fail!: (reason: Error) => void;
  const transport = vi
    .fn()
    .mockResolvedValueOnce(
      Response.json({
        authorization: "synthetic-proof",
        factor_required: false,
      }),
    )
    .mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          fail = reject;
        }),
    );
  vi.stubGlobal("fetch", transport);
  renderPage();
  submit();
  await waitFor(() => expect(fail).toBeTypeOf("function"));
  expect(
    screen.queryByRole("button", { name: "Отменить подтверждение" }),
  ).toBeNull();
  expect(screen.getByRole("button", { name: "Выйти" })).toHaveProperty(
    "disabled",
    true,
  );
  act(() => fail(new TypeError("network failed")));
  await screen.findByText(/Не удалось подтвердить результат смены пароля/);
  expect(transport).toHaveBeenCalledTimes(2);
  expect(auth.forgetRevokedSession).not.toHaveBeenCalled();
  expect(screen.queryByLabelText("Временный пароль")).toBeNull();
  auth.checkSessionStatus
    .mockResolvedValueOnce("unavailable")
    .mockResolvedValueOnce("revoked");
  fireEvent.click(
    screen.getByRole("button", { name: "Проверить состояние сессии" }),
  );
  await screen.findByText(/Не удалось проверить состояние сессии/);
  expect(transport).toHaveBeenCalledTimes(2);
  fireEvent.click(
    screen.getByRole("button", { name: "Проверить состояние сессии" }),
  );
  await waitFor(() =>
    expect(auth.forgetRevokedSession).toHaveBeenCalledTimes(1),
  );
  expect(auth.checkSessionStatus).toHaveBeenCalledTimes(2);
  expect(transport).toHaveBeenCalledTimes(2);
});
