import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { AuthProvider, useAuth } from "./AuthContext";
import { SessionNotice } from "../components/SessionNotice";
import type { Capabilities, UserProfile } from "../types/api";

const apiMock = vi.hoisted(() => ({
  getCapabilities: vi.fn(),
  getMe: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("../api/client", () => ({ api: apiMock }));

const capabilities: Capabilities = {
  totp_enabled: false,
  passkey_enabled: false,
  recovery_codes_enabled: false,
  email_verification_enabled: true,
  require_verified_email: false,
  external_step_up_enabled: false,
  admin_mfa_required: false,
  registration_mode: "closed",
};

const admin: UserProfile = {
  id: "synthetic-admin",
  username: "admin_test",
  email: "admin@example.test",
  is_active: true,
  is_superuser: true,
  email_verified: true,
  roles: ["admin"],
  has_totp: false,
  has_passkey: false,
  created_at: "2026-01-01T00:00:00Z",
  legal_acceptance_required: false,
  deletion_pending: false,
  session_purpose: "full",
};

function Probe() {
  const { user, sessionError, sessionRetrying, refreshUser, login, logout, checkSessionStatus, markPasswordOutcomeUncertain } =
    useAuth();
  const [verdict, setVerdict] = useState("none");
  return (
    <div>
      <span data-testid="user">{user?.username ?? "anonymous"}</span>
      <span data-testid="error">{sessionError ?? "none"}</span>
      <span data-testid="retrying">{String(sessionRetrying)}</span>
      <span data-testid="verdict">{verdict}</span>
      <button type="button" onClick={() => void checkSessionStatus().then(setVerdict)}>Проверить сессию</button>
      <button type="button" onClick={() => markPasswordOutcomeUncertain(user?.id)}>Неизвестный результат смены пароля</button>
      <button type="button" onClick={() => void refreshUser()}>
        Обновить
      </button>
      <span data-testid="assurance">{String(user?.mfa_verified)}</span>
      <span data-testid="admin-gate">{String(user?.admin_mfa_required)}</span>
      <button type="button" onClick={() => void logout()}>Выйти</button>
      <button type="button" onClick={() => void refreshUser({ resetAssuranceFor: user?.id })}>Сброс фактора</button>
      <button type="button" onClick={() => void login("admin_test", "pw")}>
        Войти в тесте
      </button>
    </div>
  );
}

function renderProvider() {
  return render(
    <AuthProvider>
      <SessionNotice />
      <Probe />
    </AuthProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  apiMock.getCapabilities.mockResolvedValue(capabilities);
  apiMock.getMe.mockRejectedValue({ status: 401 });
  apiMock.logout.mockResolvedValue(undefined);
});

afterEach(cleanup);

describe("AuthContext session resilience", () => {
  it("does not restore a signed-out profile when an older read completes", async () => {
    apiMock.getMe.mockResolvedValue(admin);
    renderProvider();
    await waitFor(() => expect(screen.getByTestId("user").textContent).toBe("admin_test"));
    let finish!: (value: UserProfile) => void;
    apiMock.getMe.mockReturnValueOnce(new Promise<UserProfile>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    fireEvent.click(screen.getByRole("button", { name: "Выйти" }));
    await waitFor(() => expect(screen.getByTestId("user").textContent).toBe("anonymous"));
    await act(async () => finish(admin));
    expect(screen.getByTestId("user").textContent).toBe("anonymous");
    expect(screen.getByTestId("retrying").textContent).toBe("false");
  });

  it("does not restore known-revoked assurance after an outage or an outdated read", async () => {
    apiMock.getCapabilities.mockResolvedValue({ ...capabilities, admin_mfa_required: true });
    const assured = { ...admin, mfa_verified: true, admin_mfa_required: false };
    apiMock.getMe.mockResolvedValue(assured);
    renderProvider();
    await waitFor(() => expect(screen.getByTestId("assurance").textContent).toBe("true"));
    let finish!: (value: UserProfile) => void;
    apiMock.getMe.mockReturnValueOnce(new Promise<UserProfile>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    apiMock.getMe.mockRejectedValueOnce({ status: 503 });
    fireEvent.click(screen.getByRole("button", { name: "Сброс фактора" }));
    await waitFor(() => expect(screen.getByTestId("error").textContent).toContain("503"));
    await act(async () => finish(assured));
    expect(screen.getByTestId("user").textContent).toBe("admin_test");
    expect(screen.getByTestId("assurance").textContent).toBe("false");
    expect(screen.getByTestId("admin-gate").textContent).toBe("true");
  });

  it("keeps the current user on 503 and retries without a reload", async () => {
    apiMock.getMe.mockResolvedValue(admin);
    renderProvider();
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_test"),
    );

    apiMock.getMe.mockRejectedValueOnce({ status: 503 });
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() =>
      expect(screen.getByTestId("error").textContent).toContain("503"),
    );
    expect(screen.getByTestId("user").textContent).toBe("admin_test");
    expect(screen.getByRole("alert").textContent).toContain("Сессия сохранена");

    const updated = { ...admin, username: "admin_restored" };
    apiMock.getMe.mockResolvedValueOnce(updated);
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_restored"),
    );
    expect(screen.getByTestId("error").textContent).toBe("none");
    expect(screen.queryByTestId("session-error")).toBeNull();
  });

  it("clears the user only on an explicit 401", async () => {
    apiMock.getMe.mockResolvedValue(admin);
    renderProvider();
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_test"),
    );

    apiMock.getMe.mockRejectedValueOnce({ status: 401 });
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("anonymous"),
    );
    expect(screen.getByTestId("error").textContent).toBe("none");
    expect(screen.queryByTestId("session-error")).toBeNull();
  });

  it("preserves the user and explains network and 403 failures", async () => {
    apiMock.getMe.mockResolvedValue(admin);
    renderProvider();
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_test"),
    );

    apiMock.getMe.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() =>
      expect(screen.getByTestId("error").textContent).toContain(
        "связаться с сервером",
      ),
    );
    expect(screen.getByTestId("user").textContent).toBe("admin_test");

    apiMock.getMe.mockRejectedValueOnce({ status: 403 });
    fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await waitFor(() =>
      expect(screen.getByTestId("error").textContent).toContain("403"),
    );
    expect(screen.getByTestId("user").textContent).toBe("admin_test");
  });

  it("shows retry on an initial outage and recovers the application state", async () => {
    apiMock.getMe.mockRejectedValueOnce({ status: 503 });
    renderProvider();
    await waitFor(() =>
      expect(screen.getByTestId("error").textContent).toContain("503"),
    );
    expect(screen.getByTestId("user").textContent).toBe("anonymous");

    apiMock.getMe.mockResolvedValueOnce(admin);
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_test"),
    );
    expect(screen.getByTestId("error").textContent).toBe("none");
  });

  it("keeps the login response user when the immediate /me refresh fails transiently", async () => {
    apiMock.login.mockResolvedValue({
      status: "ok",
      csrf_token: "synthetic-csrf",
      user: admin,
    });
    apiMock.getMe
      .mockRejectedValueOnce({ status: 401 })
      .mockRejectedValueOnce({ status: 503 });
    renderProvider();
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("anonymous"),
    );
    expect(screen.getByTestId("error").textContent).toBe("none");

    fireEvent.click(screen.getByRole("button", { name: "Войти в тесте" }));
    await waitFor(() =>
      expect(screen.getByTestId("user").textContent).toBe("admin_test"),
    );
    expect(screen.getByTestId("error").textContent).toContain("503");
  });
});

it("reports read-only session status for uncertain password-operation recovery", async () => {
  apiMock.getMe.mockResolvedValue({ ...admin, session_purpose: "password_change" });
  renderProvider();
  await waitFor(() => expect(screen.getByTestId("user").textContent).toBe("admin_test"));
  apiMock.getMe.mockRejectedValueOnce({ status: 503 });
  fireEvent.click(screen.getByRole("button", { name: "Проверить сессию" }));
  await waitFor(() => expect(screen.getByTestId("verdict").textContent).toBe("unavailable"));
  expect(screen.getByTestId("user").textContent).toBe("admin_test");
  apiMock.getMe.mockRejectedValueOnce({ status: 401 });
  fireEvent.click(screen.getByRole("button", { name: "Проверить сессию" }));
  await waitFor(() => expect(screen.getByTestId("verdict").textContent).toBe("revoked"));
  expect(screen.getByTestId("user").textContent).toBe("anonymous");
  expect(apiMock.logout).not.toHaveBeenCalled();
});


it("does not restore pre-mutation assurance after an uncertain password response", async () => {
  apiMock.getCapabilities.mockResolvedValue({ ...capabilities, admin_mfa_required: true });
  const assured = { ...admin, mfa_verified: true, admin_mfa_required: false };
  apiMock.getMe.mockResolvedValue(assured);
  renderProvider();
  await waitFor(() => expect(screen.getByTestId("assurance").textContent).toBe("true"));
  let finish!: (value: UserProfile) => void;
  apiMock.getMe.mockReturnValueOnce(new Promise<UserProfile>(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  fireEvent.click(screen.getByRole("button", { name: "Неизвестный результат смены пароля" }));
  expect(screen.getByTestId("assurance").textContent).toBe("false");
  expect(screen.getByTestId("admin-gate").textContent).toBe("true");
  await act(async () => finish(assured));
  expect(screen.getByTestId("assurance").textContent).toBe("false");
  expect(screen.getByTestId("admin-gate").textContent).toBe("true");
  expect(apiMock.getMe).toHaveBeenCalledTimes(2);
});
