import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router";
import { StepUpPage } from "./StepUpPage";

const apiMock = vi.hoisted(() => ({
  getStepUpRequest: vi.fn(),
  getStepUpPasskeyOptions: vi.fn(),
  verifyStepUpFactor: vi.fn(),
  denyStepUpRequest: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("../api/client", () => {
  class ApiError extends Error {
    readonly name = "ApiError";
    constructor(
      message: string,
      readonly status: number,
      readonly code: string,
      readonly route = "",
    ) {
      super(message);
    }
  }
  return { api: apiMock, ApiError };
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  Reflect.deleteProperty(navigator, "credentials");
});

const TOKEN = "abcdefghijklmnopqrstuvwxyz123456"; // pragma: allowlist secret

function renderPage() {
  return render(
    <MemoryRouter initialEntries={[`/step-up/${TOKEN}`]}>
      <Routes>
        <Route path="/step-up/:token" element={<StepUpPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

it("shows the trusted client and bound operation, then denies without proof", async () => {
  apiMock.getStepUpRequest.mockResolvedValue({
    client_name: "Synthetic RP",
    action: "critical_settings_change",
    description: "Изменение критических настроек приложения",
    payload_hash: "a".repeat(64),
    assurance: "reauth_basic",
    assurance_label: "Базовая повторная проверка",
    plans: [
      {
        id: "password",
        label: "Текущий пароль",
        methods: ["password"],
      },
    ],
    verified_methods: [],
    plan: null,
    status: "pending",
    passkey_enabled: false,
    expires_at: new Date(Date.now() + 120000).toISOString(),
  });
  apiMock.denyStepUpRequest.mockResolvedValue({
    status: "denied",
    redirect_to: "https://rp.example.test/step-up/callback?error=access_denied&state=s",
  });

  renderPage();

  expect(await screen.findByText("Synthetic RP")).toBeTruthy();
  expect(screen.getByText("Изменение критических настроек приложения")).toBeTruthy();
  expect(screen.getByText("critical_settings_change")).toBeTruthy();
  expect(screen.getByLabelText("Текущий пароль")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Отменить действие" }));
  expect(await screen.findByText("Действие отменено")).toBeTruthy();
  expect(apiMock.denyStepUpRequest).toHaveBeenCalledWith(TOKEN);
  expect(screen.getByRole("button", { name: "Вернуться в приложение" })).toBeTruthy();
  expect(
    screen.getByText(/Возвращаем вас в приложение — запись не изменена/),
  ).toBeTruthy();
});

it("does not render a challenge for an invalid step-up URL", async () => {
  render(
    <MemoryRouter initialEntries={["/step-up/short"]}>
      <Routes>
        <Route path="/step-up/:token" element={<StepUpPage />} />
      </Routes>
    </MemoryRouter>,
  );
  expect(await screen.findByText("Некорректная ссылка подтверждения.")).toBeTruthy();
  expect(apiMock.getStepUpRequest).not.toHaveBeenCalled();
});

function details(plans: Array<{ id: string; label: string; methods: string[] }>, plan: string | null = null) {
  return {
    client_name: "Synthetic RP",
    action: "critical_settings_change",
    description: "Изменение критических настроек приложения",
    payload_hash: "a".repeat(64),
    assurance: "reauth_password_mfa",
    assurance_label: "Пароль и второй фактор",
    plans,
    verified_methods: [],
    plan,
    status: "pending",
    passkey_enabled: true,
    expires_at: new Date(Date.now() + 120000).toISOString(),
  };
}

it("shows only password first for password+passkey and unlocks passkey after success", async () => {
  apiMock.getStepUpRequest.mockResolvedValue(
    details([{ id: "password_passkey", label: "Пароль и Passkey", methods: ["password", "passkey"] }]),
  );
  apiMock.verifyStepUpFactor
    .mockResolvedValueOnce({
      completed: false,
      status: "pending",
      verified_methods: ["password"],
      remaining_methods: ["passkey"],
      redirect_to: null,
      expires_at: new Date(Date.now() + 120000).toISOString(),
    })
    .mockResolvedValueOnce({
      completed: true,
      status: "approved",
      verified_methods: ["password", "passkey"],
      remaining_methods: [],
      redirect_to: "https://rp.example.test/callback?code=synthetic&state=synthetic",
      expires_at: new Date(Date.now() + 120000).toISOString(),
    });
  apiMock.getStepUpPasskeyOptions.mockResolvedValue({
    challenge: "AA",
    rpId: "localhost",
    allowCredentials: [],
  });
  const assertion = {
    id: "synthetic-credential",
    rawId: new Uint8Array([1]).buffer,
    type: "public-key",
    response: {
      clientDataJSON: new Uint8Array([2]).buffer,
      authenticatorData: new Uint8Array([3]).buffer,
      signature: new Uint8Array([4]).buffer,
      userHandle: null,
    },
  };
  Object.defineProperty(navigator, "credentials", {
    configurable: true,
    value: { get: vi.fn().mockResolvedValue(assertion) },
  });

  renderPage();
  expect(await screen.findByText("Synthetic RP")).toBeTruthy();
  expect(screen.getByLabelText("Текущий пароль")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Использовать Passkey/ })).toBeNull();
  expect(screen.getByText(/Шаг 1 из 2/)).toBeTruthy();
  expect(screen.getByText(/далее: Passkey/)).toBeTruthy();

  fireEvent.change(screen.getByLabelText("Текущий пароль"), {
    target: { value: "SyntheticPassword2026!" }, // pragma: allowlist secret -- synthetic fixture
  });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить пароль" }));
  await waitFor(() =>
    expect(apiMock.verifyStepUpFactor).toHaveBeenCalledWith(
      TOKEN,
      "password_passkey",
      "password",
      { password: "SyntheticPassword2026!" }, // pragma: allowlist secret -- synthetic fixture
    ),
  );
  expect(screen.queryByLabelText("Текущий пароль")).toBeNull();
  const passkeyButton = await screen.findByRole("button", {
    name: /Использовать Passkey/,
  });
  expect(screen.getByText(/Шаг 2 из 2/)).toBeTruthy();

  fireEvent.click(passkeyButton);
  await waitFor(() =>
    expect(apiMock.verifyStepUpFactor).toHaveBeenLastCalledWith(
      TOKEN,
      "password_passkey",
      "passkey",
      { credential: expect.any(Object) },
    ),
  );
  expect(apiMock.getStepUpPasskeyOptions).toHaveBeenCalledWith(TOKEN, "password_passkey");
  expect(await screen.findByText("Личность подтверждена")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Вернуться в приложение" })).toBeTruthy();
});

it("shows only password first for password+totp and then requests the code", async () => {
  apiMock.getStepUpRequest.mockResolvedValue(
    details([{ id: "password_totp", label: "Пароль и TOTP", methods: ["password", "totp"] }]),
  );
  apiMock.verifyStepUpFactor
    .mockResolvedValueOnce({
      completed: false,
      status: "pending",
      verified_methods: ["password"],
      remaining_methods: ["totp"],
      redirect_to: null,
      expires_at: new Date(Date.now() + 120000).toISOString(),
    })
    .mockResolvedValueOnce({
      completed: true,
      status: "approved",
      verified_methods: ["password", "totp"],
      remaining_methods: [],
      redirect_to: "https://rp.example.test/callback?code=synthetic&state=synthetic",
      expires_at: new Date(Date.now() + 120000).toISOString(),
    });

  renderPage();
  expect(await screen.findByText("Synthetic RP")).toBeTruthy();
  expect(screen.getByLabelText("Текущий пароль")).toBeTruthy();
  expect(
    screen.queryByLabelText("Код из приложения-аутентификатора"),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: /Использовать Passkey/ })).toBeNull();

  fireEvent.change(screen.getByLabelText("Текущий пароль"), {
    target: { value: "SyntheticPassword2026!" }, // pragma: allowlist secret -- synthetic fixture
  });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить пароль" }));
  const codeInput = await screen.findByLabelText(
    "Код из приложения-аутентификатора",
  );
  expect(screen.queryByLabelText("Текущий пароль")).toBeNull();
  expect(screen.getByText(/Шаг 2 из 2/)).toBeTruthy();
  fireEvent.change(codeInput, { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить код" }));
  await waitFor(() =>
    expect(apiMock.verifyStepUpFactor).toHaveBeenLastCalledWith(
      TOKEN,
      "password_totp",
      "totp",
      { code: "123456" },
    ),
  );
  expect(await screen.findByText("Личность подтверждена")).toBeTruthy();
});

it("shows passkey immediately for a plan without password", async () => {
  apiMock.getStepUpRequest.mockResolvedValue(
    details([{ id: "passkey", label: "Passkey", methods: ["passkey"] }], "passkey"),
  );
  renderPage();
  expect(await screen.findByText("Synthetic RP")).toBeTruthy();
  expect(screen.queryByLabelText("Текущий пароль")).toBeNull();
  expect(
    screen.getByRole("button", { name: /Использовать Passkey/ }),
  ).toBeTruthy();
  expect(screen.getByText(/Шаг 1 из 1/)).toBeTruthy();
});


it("keeps a late response from a previous URL out of the active transaction", async () => {
  const second = "another_synthetic_transaction_1234";
  const sample = details([{ id: "password", label: "Пароль", methods: ["password"] }]);
  let release!: (value: typeof sample) => void;
  apiMock.getStepUpRequest.mockImplementation((token: string) =>
    token === TOKEN
      ? new Promise<typeof sample>((resolve) => { release = resolve; })
      : Promise.resolve({ ...sample, client_name: "Current RP" }),
  );
  render(
    <MemoryRouter initialEntries={[`/step-up/${TOKEN}`]}>
      <Link to={`/step-up/${second}`}>Другой запрос</Link>
      <Routes><Route path="/step-up/:token" element={<StepUpPage />} /></Routes>
    </MemoryRouter>,
  );
  await waitFor(() => expect(apiMock.getStepUpRequest).toHaveBeenCalledWith(TOKEN));
  fireEvent.click(screen.getByText("Другой запрос"));
  expect(await screen.findByText("Current RP")).toBeTruthy();
  await act(async () => release({ ...sample, client_name: "Previous RP" }));
  expect(screen.queryByText("Previous RP")).toBeNull();
  expect(screen.getByText("Current RP")).toBeTruthy();
});
