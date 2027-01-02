import { test, expect, type Page } from "@playwright/test";
import { execFileSync, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import { acceptDocumentsAfterLogin } from "./helpers/legal";
import { confirmSensitiveAction } from "./helpers/reauthentication";
import { prepareIndependentScenario } from "./helpers/prepare";

const password = "TOTPBrowserSynthetic2026!";

test.beforeEach(prepareIndependentScenario);

function otp(secret: string): string {
  const python = process.env.PYTHON_BIN;
  if (!python) throw new Error("Installed test Python is required");
  const result = spawnSync(python, ["-c", "import sys,pyotp; print(pyotp.TOTP(sys.stdin.read().strip()).now())"], { input: secret, encoding: "utf8" });
  if (result.status !== 0 || !/^\d{6}$/.test(result.stdout.trim())) throw new Error("Synthetic OTP computation failed");
  return result.stdout.trim();
}

async function nextTotpWindow(): Promise<void> {
  // Wait for an actual RFC6238 step. Do not rewrite server clocks or reset replay state.
  const remaining = 30000 - Date.now() % 30000 + 1000;
  await new Promise(resolve => setTimeout(resolve, remaining));
}

async function passwordLogin(page: Page) {
  await page.getByLabel("Имя пользователя или Email").fill("e2e_totp_user");
  await page.getByLabel("Пароль", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Войти", exact: true }).click();
}

test("Real TOTP enrollment, factor reauthentication, recovery replay and password+TOTP login", async ({ page }) => {
  // Two real 30-second anti-replay windows are part of this lifecycle.
  test.setTimeout(100000);
  await page.goto("/");
  const caps = await (await page.request.get("/api/v1/auth/capabilities")).json();
  expect(caps.capabilities?.totp_enabled ?? caps.totp_enabled).toBe(true);
  await passwordLogin(page);
  await acceptDocumentsAfterLogin(page);
  await page.goto("/account/security");
  await page.getByTestId("setup-totp-button").click();
  await confirmSensitiveAction(page, password);
  await expect(page.getByTestId("totp-qr-code").locator("svg")).toBeVisible();
  const secret = (await page.getByTestId("totp-secret").innerText()).trim();
  expect(secret.length).toBeGreaterThanOrEqual(16);
  await page.getByTestId("totp-code-input").fill(otp(secret));
  await page.getByTestId("confirm-totp-button").click();
  await confirmSensitiveAction(page, password);
  await expect(page.getByTestId("totp-success")).toBeVisible();
  await expect(page.getByTestId("disable-totp-button")).toBeVisible();
  await nextTotpWindow();
  await page.getByTestId("generate-recovery-codes-button").click();
  const dialog = page.getByRole("dialog", { name: "Подтверждение чувствительной операции" });
  await dialog.getByLabel("Текущий пароль").fill(password);
  await dialog.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await dialog.getByLabel("Второй фактор").selectOption("totp");
  await dialog.getByLabel("Код подтверждения").fill(otp(secret));
  await dialog.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await expect(page.getByTestId("recovery-codes-display")).toBeVisible();
  const recovery = await page.getByTestId("recovery-codes-display").locator(".grid > div").first().innerText();
  expect(recovery.trim()).toMatch(/^[A-Z0-9]{8}(?:-[A-Z0-9]{8}){3}$/);

  const downloadPromise = page.waitForEvent("download");
  await page.getByTestId("download-recovery-codes-button").click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(
    /^alxprgs-sso-recovery-codes-\d{4}-\d{2}-\d{2}\.txt$/,
  );
  const downloadPath = await download.path();
  expect(downloadPath).not.toBeNull();
  const downloaded = readFileSync(downloadPath!, "utf8");
  expect(downloaded.charCodeAt(0)).toBe(0xfeff);
  expect(downloaded).toContain("Учётная запись: e2e_totp@example.test");
  expect(downloaded).toContain("ИНСТРУКЦИЯ");
  expect(downloaded).toContain(recovery.trim());

  await page.getByRole("button", { name: "Выйти", exact: true }).click();
  await passwordLogin(page);
  await expect(page.getByLabel("Одноразовый код или код восстановления")).toBeVisible();
  expect((await page.request.get("/api/v1/auth/me")).status()).toBe(401);
  await page.getByLabel("Одноразовый код или код восстановления").fill(recovery.trim());
  await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await expect(page.getByText("Личный кабинет", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Выйти", exact: true }).click();
  await passwordLogin(page);
  await page.getByLabel("Одноразовый код или код восстановления").fill(recovery.trim());
  await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  expect((await page.request.get("/api/v1/auth/me")).status()).toBe(401);
  await nextTotpWindow();
  await page.getByLabel("Одноразовый код или код восстановления").fill(otp(secret));
  await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await expect(page.getByText("Личный кабинет", { exact: true })).toBeVisible();
  expect((await page.request.get("/api/v1/auth/me")).status()).toBe(200);
});

test("Forced password with real configured MFA, cancel/retry, spent TOTP and fresh login", async ({ page }) => {
  test.setTimeout(120000);
  const origin = new URL(process.env.PLAYWRIGHT_BASE_URL || "http://localhost:5173");
  if (!["localhost", "127.0.0.1"].includes(origin.hostname) || origin.protocol !== "http:") {
    throw new Error("Forced password fixture requires isolated loopback");
  }
  const python = process.env.PYTHON_BIN;
  if (!python || !process.env.TEST_DATABASE_URL || process.env.REQUIRE_ADMIN_MFA !== "true") {
    throw new Error("Guarded default-on test fixture is required");
  }
  const username = `force_pw_e2e_${randomUUID().replace(/-/g, "").slice(0, 12)}`;
  const seed = fileURLToPath(new URL("../../scripts/prepare_e2e_data.py", import.meta.url));
  execFileSync(python, [seed, "--forced-password-user", username], { env: process.env, stdio: "inherit" });
  const temporary = "ForcedMfaSyntheticTemp2026!"; // pragma: allowlist secret
  const permanent = "ForcedMfaSyntheticPermanent2026!"; // pragma: allowlist secret
  const secret = "JBSWY3DPEHPK3PXP"; // pragma: allowlist secret -- synthetic fixture
  const recover = (label: string) => createHash("sha256").update(`${username}:${label}`).digest("hex").slice(0, 32).toUpperCase().match(/.{8}/g)!.join("-");
  const login = async (value: string, second: string) => {
    await page.goto("/login");
    await page.getByLabel("Имя пользователя или Email").fill(username);
    await page.getByLabel("Пароль", { exact: true }).fill(value);
    await page.getByRole("button", { name: "Войти", exact: true }).click();
    await page.getByLabel("Одноразовый код или код восстановления").fill(second);
    await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  };

  // Use a real code for login, then exercise the same-step refusal during
  // reauthentication. Advance only by waiting for the next RFC6238 window.
  const loginCode = otp(secret);
  await login(temporary, loginCode);
  await expect(page.getByRole("heading", { name: "Смените временный пароль" })).toBeVisible();
  expect((await (await page.request.get("/api/v1/auth/me")).json()).session_purpose).toBe("password_change");

  const submit = async () => {
    await expect(page.getByLabel("Временный пароль")).toHaveValue("");
    await page.getByLabel("Временный пароль").fill(temporary);
    await page.getByLabel("Новый пароль", { exact: true }).fill(permanent);
    await page.getByLabel("Повторите новый пароль").fill(permanent);
    const started = page.waitForResponse(r => r.url().endsWith("/api/v1/auth/reauthentication") && r.request().method() === "POST");
    await page.getByRole("button", { name: "Сменить пароль" }).click();
    const receipt = await started;
    expect(receipt.status()).toBe(200);
    expect((await receipt.json()).factor_required).toBe(true);
    await expect(page.getByLabel("Код подтверждения")).toBeVisible();
    await expect(page.getByLabel("Временный пароль")).toHaveCount(0);
    await expect(page.getByRole("dialog", { name: "Подтверждение чувствительной операции" })).toHaveCount(0);
  };
  await submit();
  await page.getByRole("button", { name: "Отмена", exact: true }).click();
  await expect(page.getByLabel("Временный пароль")).toBeFocused();
  await expect(page.getByLabel("Новый пароль", { exact: true })).toHaveValue("");
  expect((await (await page.request.get("/api/v1/auth/me")).json()).session_purpose).toBe("password_change");
  await submit();

  await page.getByLabel("Код подтверждения").fill(loginCode);
  await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await expect(page.getByText(/Этот код уже был использован/)).toBeVisible();
  await expect(page.getByLabel("Код подтверждения")).toHaveValue("");
  await expect(page.getByLabel("Временный пароль")).toHaveCount(0);
  await nextTotpWindow();
  await page.getByLabel("Код подтверждения").fill(otp(secret));
  await expect(page.getByRole("button", { name: "Подтвердить", exact: true })).toBeEnabled();
  const changed = page.waitForResponse(r => r.url().endsWith("/api/v1/auth/change-password") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Подтвердить", exact: true }).click();
  const receipt = await changed;
  expect(receipt.status()).toBe(200);
  expect((await receipt.json()).requires_login).toBe(true);
  expect(receipt.request().headers()["x-reauthentication"]).toBeTruthy();
  await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
  expect((await page.request.get("/api/v1/auth/me")).status()).toBe(401);
  await login(permanent, recover("fresh-login"));
  await acceptDocumentsAfterLogin(page);
  expect((await (await page.request.get("/api/v1/auth/me")).json()).session_purpose).toBe("full");
});
