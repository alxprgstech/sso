// Real Chromium rendering of the session-resilience flow with deterministic API fixtures.
// Full-stack authentication is covered by privacy.spec.ts and the server suites.
import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { UserProfile } from "../src/types/api";

const screenshotDir = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../docs/tasks/sso-audit-backlog/screenshots",
);

const profile: UserProfile = {
  id: "resilience-user",
  username: "resilience_admin",
  email: "resilience@example.test",
  is_active: true,
  is_superuser: false,
  email_verified: true,
  roles: ["user"],
  has_totp: false,
  has_passkey: false,
  created_at: "2026-01-01T00:00:00Z",
  legal_acceptance_required: false,
  deletion_pending: false,
  session_purpose: "full",
};

async function mockSession(page: Page) {
  let meCalls = 0;
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const key = `${request.method()} ${new URL(request.url()).pathname}`;
    if (key === "GET /api/v1/auth/me") {
      meCalls += 1;
      if (meCalls === 1) {
        await route.fulfill({ status: 401, json: { detail: "Not authenticated" } });
        return;
      }
      if (meCalls === 2) {
        await route.fulfill({ status: 503, json: { error: "service_unavailable" } });
        return;
      }
      await route.fulfill({ status: 200, json: profile });
      return;
    }
    if (key === "GET /api/v1/auth/capabilities") {
      await route.fulfill({
        status: 200,
        json: {
          totp_enabled: false,
          passkey_enabled: false,
          recovery_codes_enabled: false,
          email_verification_enabled: true,
          require_verified_email: false,
          external_step_up_enabled: false,
          admin_mfa_required: false,
          registration_mode: "closed",
        },
      });
      return;
    }
    if (key === "POST /api/v1/auth/login") {
      await route.fulfill({
        status: 200,
        json: { status: "ok", csrf_token: "synthetic-csrf", user: profile },
      });
      return;
    }
    await route.fulfill({ status: 404, json: { detail: `Unconfigured: ${key}` } });
  });

  return () => meCalls;
}

test("503 preserves the signed-in shell and retry restores it without reload", async ({ page }) => {
  fs.mkdirSync(screenshotDir, { recursive: true });
  const calls = await mockSession(page);

  await page.goto("/login");
  await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
  await page.getByPlaceholder("user@alxprgs.tech").fill("resilience_admin");
  await page.locator('input[type="password"]').fill("SyntheticResilience2026!");
  await page.getByRole("button", { name: "Войти" }).click();

  await expect(page.getByRole("heading", { name: "Профиль", level: 1 })).toBeVisible();
  await expect(page.getByTestId("session-error")).toBeVisible();
  await expect(page.getByTestId("session-error")).toContainText(
    "Сервис временно недоступен (503). Сессия сохранена",
  );
  await expect(page.locator("header").getByText("resilience_admin", { exact: true })).toBeVisible();
  expect(calls()).toBe(2);

  await page.screenshot({
    path: path.join(screenshotDir, "01-session-503-user-preserved.png"),
    fullPage: true,
  });

  await page.evaluate(() => {
    (window as unknown as { __sessionResilienceMarker?: string }).__sessionResilienceMarker =
      "same-document";
  });
  await page.getByRole("button", { name: "Повторить" }).click();
  await expect(page.getByTestId("session-error")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Профиль", level: 1 })).toBeVisible();
  await expect(page.locator("header").getByText("resilience_admin", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __sessionResilienceMarker?: string }).__sessionResilienceMarker)).toBe("same-document");
  expect(calls()).toBe(3);

  await page.screenshot({
    path: path.join(screenshotDir, "02-session-retry-restored.png"),
    fullPage: true,
  });
});
