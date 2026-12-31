import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { LoginPage } from "./LoginPage";

const mocks = vi.hoisted(() => ({
  login: vi.fn(),
  refreshUser: vi.fn(),
  requestAnonymousEmailVerification: vi.fn(),
}));
vi.mock("../api/client", () => ({
  api: {
    requestAnonymousEmailVerification: mocks.requestAnonymousEmailVerification,
  },
}));
vi.mock("../context/AuthContext", () => ({
  useAuth: () => ({
    login: mocks.login,
    refreshUser: mocks.refreshUser,
    capabilities: { registration_mode: "closed", passkey_enabled: false },
  }),
}));
vi.mock("../components/AuthSurface", () => ({
  AuthSurface: ({
    children,
    title,
  }: {
    children: ReactNode;
    title: string;
  }) => (
    <section>
      <h1>{title}</h1>
      {children}
    </section>
  ),
}));
vi.mock("../components/RelyingPartyContext", () => ({
  RelyingPartyContext: () => null,
}));

const NEUTRAL =
  "Если указанный адрес зарегистрирован и требует подтверждения, проверьте почту и откройте ссылку из письма. Если писем несколько, используйте ссылку из последнего.";
function mount() {
  render(
    <MemoryRouter>
      <LoginPage onNavigateToRegister={vi.fn()} />
    </MemoryRouter>,
  );
}
function open() {
  fireEvent.click(
    screen.getByRole("button", { name: "Подтвердить адрес электронной почты" }),
  );
}
function emailInput() {
  return screen.getByLabelText("Email адрес") as HTMLInputElement;
}
function loginAs(value: string) {
  fireEvent.change(screen.getByLabelText("Имя пользователя или Email"), {
    target: { value },
  });
  fireEvent.change(screen.getByLabelText("Пароль"), {
    target: { value: "SyntheticPassword2026!" },
  }); // pragma: allowlist secret
  fireEvent.click(screen.getByRole("button", { name: "Войти" }));
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.requestAnonymousEmailVerification.mockResolvedValue(undefined);
});
afterEach(cleanup);

it("opens email verification even with registration closed, sends only after explicit request", async () => {
  mount();
  expect(
    screen.queryByRole("button", { name: "Зарегистрироваться" }),
  ).toBeNull();
  open();
  expect(mocks.requestAnonymousEmailVerification).not.toHaveBeenCalled();
  fireEvent.change(emailInput(), { target: { value: "new@example.test" } });
  fireEvent.click(screen.getByRole("button", { name: "Запросить письмо" }));
  await screen.findByText(NEUTRAL);
  expect(mocks.requestAnonymousEmailVerification).toHaveBeenCalledTimes(1);
  expect(mocks.requestAnonymousEmailVerification).toHaveBeenCalledWith(
    "new@example.test",
  );
  expect(mocks.login).not.toHaveBeenCalled();
});

it("accepts a Unicode email and lets the backend validate it", async () => {
  mount();
  open();
  fireEvent.change(emailInput(), { target: { value: "тест@пример.рф" } });
  expect(emailInput().type).toBe("text");
  expect(emailInput().inputMode).toBe("email");
  expect(emailInput().checkValidity()).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Запросить письмо" }));
  await screen.findByText(NEUTRAL);
  expect(mocks.requestAnonymousEmailVerification).toHaveBeenCalledWith(
    "тест@пример.рф",
  );
});

it("uses explicit email-verification error and does not send automatically or retain password", async () => {
  mocks.login.mockRejectedValue({ code: "email_verification_required" });
  mount();
  loginAs("unverified@example.test");
  await screen.findByLabelText("Email адрес");
  expect(emailInput().value).toBe("unverified@example.test");
  expect(screen.queryByLabelText("Пароль")).toBeNull();
  expect(mocks.requestAnonymousEmailVerification).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Назад ко входу" }));
  expect((screen.getByLabelText("Пароль") as HTMLInputElement).value).toBe("");
  expect(mocks.login).toHaveBeenCalledTimes(1);
});

it("does not mistake a username for an email address", async () => {
  mocks.login.mockRejectedValue({ code: "email_verification_required" });
  mount();
  loginAs("synthetic_user");
  await screen.findByLabelText("Email адрес");
  expect(emailInput().value).toBe("");
  expect(mocks.requestAnonymousEmailVerification).not.toHaveBeenCalled();
});

it("does not switch to verification for invalid credentials", async () => {
  mocks.login.mockRejectedValue(new Error("Неверный логин или пароль"));
  mount();
  loginAs("synthetic_user");
  await screen.findByText("Неверный логин или пароль");
  expect(screen.queryByLabelText("Email адрес")).toBeNull();
  expect(mocks.requestAnonymousEmailVerification).not.toHaveBeenCalled();
});

it("prevents overlapping sends, exposes a failure, and allows explicit retry", async () => {
  let reject!: (err: Error) => void;
  mocks.requestAnonymousEmailVerification.mockReturnValueOnce(
    new Promise((_, no) => {
      reject = no;
    }),
  );
  mount();
  open();
  fireEvent.change(emailInput(), { target: { value: "retry@example.test" } });
  const submit = screen.getByRole("button", { name: "Запросить письмо" });
  fireEvent.click(submit);
  expect(submit.hasAttribute("disabled")).toBe(true);
  fireEvent.click(submit);
  expect(mocks.requestAnonymousEmailVerification).toHaveBeenCalledTimes(1);
  reject(new Error("Запрос временно недоступен"));
  await screen.findByText("Запрос временно недоступен");
  await waitFor(() => expect(submit.hasAttribute("disabled")).toBe(false));
  fireEvent.click(submit);
  await screen.findByText(NEUTRAL);
  expect(mocks.requestAnonymousEmailVerification).toHaveBeenCalledTimes(2);
});

it("preserves the mandatory second factor path and does not request verification mail", async () => {
  mocks.login.mockResolvedValue({
    mfa_required: true,
    mfa_token: "synthetic-token",
    available_methods: ["totp"],
  });
  mount();
  loginAs("synthetic_user");
  await screen.findByRole("heading", { name: "Подтвердите вход" });
  expect(
    screen.queryByRole("button", {
      name: "Подтвердить адрес электронной почты",
    }),
  ).toBeNull();
  expect(mocks.requestAnonymousEmailVerification).not.toHaveBeenCalled();
});
