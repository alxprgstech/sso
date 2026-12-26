import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { RegisterPage } from "./RegisterPage";

const apiMock = vi.hoisted(() => ({
  getLegalDocuments: vi.fn(),
  register: vi.fn(),
  resendRegistration: vi.fn(),
}));

vi.mock("../api/client", () => ({ api: apiMock }));
vi.mock("../context/AuthContext", () => ({
  useAuth: () => ({ capabilities: { registration_mode: "open" } }),
}));

const CONDITIONAL_MESSAGE =
  "Если заявка ещё действительна, на почту отправлен новый код; предыдущий код и ссылка больше не действуют.";

const challenge = {
  status: "verification_pending",
  message: "Введите код из письма или откройте ссылку подтверждения.",
  challenge_id: "synthetic-challenge",
  expires_at: "2026-12-27T01:00:00Z",
  request_details: { ip: "192.0.2.1", os: "Windows" },
};

async function startChallenge() {
  render(<RegisterPage onNavigateToLogin={vi.fn()} />);
  fireEvent.change(await screen.findByPlaceholderText("alex_ivanov"), {
    target: { value: "alex" },
  });
  fireEvent.change(screen.getByPlaceholderText("alex@alxprgs.tech"), {
    target: { value: "alex@example.test" },
  });
  const passwords = document.querySelectorAll<HTMLInputElement>(
    'input[type="password"]',
  );
  fireEvent.change(passwords[0], {
    target: { value: "SyntheticPassword2026!" }, // pragma: allowlist secret -- synthetic fixture
  });
  fireEvent.change(passwords[1], {
    target: { value: "SyntheticPassword2026!" }, // pragma: allowlist secret -- synthetic fixture
  });
  for (const checkbox of screen.getAllByRole("checkbox")) {
    fireEvent.click(checkbox);
  }
  const submit = screen.getByRole("button", { name: "Зарегистрироваться" });
  await waitFor(() => expect(submit.hasAttribute("disabled")).toBe(false));
  fireEvent.click(submit);
  await screen.findByLabelText("Код из письма");
}

beforeEach(() => {
  vi.clearAllMocks();
  apiMock.getLegalDocuments.mockResolvedValue({
    documents: [],
    required_versions: { terms: "2026-01-01", "data-consent": "2026-01-01" },
  });
  apiMock.register.mockResolvedValue(challenge);
});

afterEach(cleanup);

it("does not claim delivery for a neutral resend 202", async () => {
  apiMock.resendRegistration.mockResolvedValue({
    ...challenge,
    request_details: {},
  });
  await startChallenge();
  fireEvent.click(screen.getByRole("button", { name: "Отправить новый код" }));
  await waitFor(() =>
    expect(apiMock.resendRegistration).toHaveBeenCalledWith("synthetic-challenge"),
  );
  const alert = await screen.findByText(/Если заявка ещё действительна/);
  expect(alert.textContent).toBe(CONDITIONAL_MESSAGE);
  expect(screen.queryByText(/^Новый код отправлен\./)).toBeNull();
  expect(alert.textContent).not.toMatch(/^Новый код отправлен/);
});

it("keeps the explicit conditional resend message for a real resend", async () => {
  apiMock.resendRegistration.mockResolvedValue({
    ...challenge,
    request_details: { ip: "192.0.2.1", os: "Windows", browser: "Chrome" },
  });
  await startChallenge();
  fireEvent.click(screen.getByRole("button", { name: "Отправить новый код" }));
  await waitFor(() =>
    expect(apiMock.resendRegistration).toHaveBeenCalledWith("synthetic-challenge"),
  );
  const alert = await screen.findByText(/Если заявка ещё действительна/);
  expect(alert.textContent).toBe(CONDITIONAL_MESSAGE);
  expect(alert.textContent).toMatch(/отправлен новый код/);
  expect(alert.textContent).not.toBe(
    "Новый код отправлен. Предыдущий код и ссылка больше не действуют.",
  );
});
