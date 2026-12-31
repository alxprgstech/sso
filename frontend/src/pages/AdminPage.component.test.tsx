import React from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { AdminPage } from "./AdminPage";
import { ApiError } from "../api/client";
import type { AdminUser } from "../types/api";

const mocks = vi.hoisted(() => ({
  getAdminUsers: vi.fn(),
  updateAdminUser: vi.fn(),
  notify: vi.fn(),
  confirm: vi.fn(),
}));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()),
  api: mocks,
}));
vi.mock("../context/AuthContext", () => ({
  useAuth: () => ({ user: { id: "owner" }, capabilities: null }),
}));
vi.mock("../components/ui/Feedback", () => ({ useFeedback: () => mocks }));
vi.mock("../components/SectionNavigation", () => ({
  SectionNavigation: ({ children }: { children: React.ReactNode }) => (
    <>{children}</>
  ),
}));
vi.mock("../components/ui/ActionMenu", () => ({
  ActionMenu: ({
    label,
    actions,
  }: {
    label: string;
    actions: Array<{ label: string; disabled?: boolean; run: () => void }>;
  }) => (
    <div aria-label={label}>
      {actions.map((action) => (
        <button
          key={action.label}
          disabled={action.disabled}
          onClick={action.run}
        >
          {action.label}
        </button>
      ))}
    </div>
  ),
}));

const ordinary: AdminUser = {
  id: "regular",
  username: "synthetic",
  email: "synthetic@example.test",
  is_active: true,
  is_superuser: false,
  email_verified: false,
  roles: ["user"],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};
const password = "Synthetic-test-only-123!"; // pragma: allowlist secret
const own = { ...ordinary, id: "owner", username: "owner" };
const privileged = {
  ...ordinary,
  id: "admin",
  username: "admin",
  roles: ["admin", "user"],
};
const superuser = {
  ...ordinary,
  id: "super",
  username: "super",
  is_superuser: true,
};
const blocked = {
  ...ordinary,
  id: "blocked",
  username: "blocked",
  is_active: false,
};
function renderPage() {
  render(
    <MemoryRouter initialEntries={["/admin/users"]}>
      <Routes>
        <Route path="/admin/:section" element={<AdminPage />} />
      </Routes>
    </MemoryRouter>,
  );
}
async function open() {
  renderPage();
  const button = await screen.findByRole("button", {
    name: "Сбросить временный пароль",
  });
  fireEvent.click(button);
  await screen.findByRole("dialog", { name: "Сброс временного пароля" });
}
function enter(value: string, confirmation: string) {
  fireEvent.change(screen.getByLabelText("Новый временный пароль"), {
    target: { value },
  });
  fireEvent.change(screen.getByLabelText("Повторите пароль"), {
    target: { value: confirmation },
  });
}
function submit() {
  fireEvent.click(screen.getByRole("button", { name: "Сбросить пароль" }));
}
beforeEach(() => {
  mocks.getAdminUsers.mockResolvedValue([
    ordinary,
    own,
    privileged,
    superuser,
    blocked,
  ]);
  mocks.updateAdminUser.mockResolvedValue(ordinary);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("exposes reset only for an active ordinary other user; sends only exact password upon explicit submission", async () => {
  await open();
  expect(mocks.updateAdminUser).not.toHaveBeenCalled();
  expect(
    within(screen.getByRole("dialog")).getByText(ordinary.email, {
      exact: false,
    }),
  ).toBeTruthy();
  enter(password, "different-test-password");
  submit();
  expect(await screen.findByText("Пароли не совпадают.")).toBeTruthy();
  expect(mocks.updateAdminUser).not.toHaveBeenCalled();
  enter(password, password);
  submit();
  await waitFor(() =>
    expect(mocks.updateAdminUser).toHaveBeenCalledWith(ordinary.id, {
      new_password: password,
    }),
  );
  expect(mocks.updateAdminUser).toHaveBeenCalledTimes(1);
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Сброс временного пароля" }),
    ).toBeNull(),
  );
  expect(mocks.notify).toHaveBeenCalledWith(
    "Временный пароль установлен. Прежние сессии отозваны.",
  );
});
it("clears both fields when cancelled and reopened with no mutation", async () => {
  await open();
  enter(password, password);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Сбросить временный пароль" }),
  );
  expect(
    (screen.getByLabelText("Новый временный пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(
    (screen.getByLabelText("Повторите пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(mocks.updateAdminUser).not.toHaveBeenCalled();
});
it("prevents duplicate submission and clears credentials after a refused request", async () => {
  let reject!: (reason: unknown) => void;
  mocks.updateAdminUser.mockImplementationOnce(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail;
      }),
  );
  await open();
  enter(password, password);
  submit();
  submit();
  expect(mocks.updateAdminUser).toHaveBeenCalledTimes(1);
  reject(new Error(password));
  await screen.findByText(/Не удалось подтвердить сброс пароля/);
  expect(screen.queryByText(password)).toBeNull();
  expect(
    (screen.getByLabelText("Новый временный пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(
    (screen.getByLabelText("Повторите пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(mocks.notify).not.toHaveBeenCalled();
});


it("explains a password-policy refusal without exposing the request or claiming success", async () => {
  mocks.updateAdminUser.mockRejectedValueOnce(
    new ApiError({
      message: password,
      status: 422,
      code: "invalid_request",
      route: "/api/v1/admin/users/:id",
    }),
  );
  await open();
  enter(password, password);
  submit();
  await screen.findByText(
    "Пароль не соответствует требованиям безопасности. Выберите другой пароль.",
  );
  expect(screen.queryByText(password)).toBeNull();
  expect(
    (screen.getByLabelText("Новый временный пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(
    (screen.getByLabelText("Повторите пароль") as HTMLInputElement).value,
  ).toBe("");
  expect(mocks.notify).not.toHaveBeenCalled();
});
