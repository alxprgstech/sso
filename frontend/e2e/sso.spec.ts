import { acceptDocumentsAfterLogin } from "./helpers/legal";
import { confirmSensitiveAction } from "./helpers/reauthentication";
import { test, expect } from "@playwright/test";
import { execFileSync } from "child_process";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

test.describe("ALXPRGS SSO End-to-End Suite", () => {
  test.use({ baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://localhost:5173" });

  test.beforeAll(async () => {
    const testDbUrl = process.env.TEST_DATABASE_URL;
    if (!testDbUrl) {
      throw new Error("TEST_DATABASE_URL environment variable is required for E2E tests");
    }
    let pythonExe =
      process.env.PYTHON_BIN ||
      (process.platform === "win32"
        ? path.resolve(__dirname, "../../.venv/Scripts/python.exe")
        : path.resolve(__dirname, "../../.venv/bin/python"));
    if (!fs.existsSync(pythonExe)) {
      pythonExe = process.platform === "win32" ? "python" : "python3";
    }
    const scriptPath = path.resolve(__dirname, "../../scripts/prepare_e2e_data.py");
    execFileSync(pythonExe, [scriptPath], {
      env: {
        ...process.env,
        TEST_DATABASE_URL: testDbUrl,
      },
      stdio: "inherit",
    });

    // G6-PREFLIGHT: Проверка соответствия профиля default-off до запуска UI тестов
    const baseUrl = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:5173";
    const capsRes = await fetch(`${baseUrl}/api/v1/auth/capabilities`);
    if (!capsRes.ok) {
      throw new Error(`[G6-PREFLIGHT-FAIL] /api/v1/auth/capabilities вернул HTTP ${capsRes.status}`);
    }
    const capsData = await capsRes.json();
    const caps = capsData?.capabilities ?? capsData;
    if (caps.passkey_enabled !== false || caps.totp_enabled !== false) {
      throw new Error(
        `[G6-PREFLIGHT-FAIL] Default-off SSO Suite требует отключенных флагов (false), ` +
        `но получено: ${JSON.stringify(caps)}. Остановка до таймаутов браузера!`
      );
    }
  });
  test("01. Default Profile: Capabilities & Security Invariants UI", async ({ page }) => {
    // 1. Открываем главную страницу входа
    await page.goto("/");

    // Проверяем ключевые элементы страницы входа
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
    const caps=await (await page.request.get("/api/v1/auth/capabilities")).json();
    expect(caps.totp_enabled).toBe(false); expect(caps.passkey_enabled).toBe(false); expect(caps.recovery_codes_enabled).toBe(false);
    await expect(page.getByTestId("passkey-login-button")).toHaveCount(0);
    await expect(page.getByLabel("Пароль",{exact:true})).toBeEditable();
  });

  test("02. Admin Login, Dashboard, and Switch Registration Mode to Open", async ({ page }) => {
    await page.goto("/");

    // Вводим данные первого администратора Compose
    await page.fill('input[placeholder="user@alxprgs.tech"]', "compose_admin");
    await page.fill('input[type="password"]', "ComposeAdminPass2026!");
    await page.click('button[type="submit"]');

    // Ожидаем загрузки личного кабинета и отображения сессии
    await acceptDocumentsAfterLogin(page);
    await expect(page.getByText("Личный кабинет")).toBeVisible({ timeout: 10000 });
    await expect(page.locator("header").getByText("compose_admin", { exact: true })).toBeVisible();
    await expect(page.locator("header").getByText("Admin", { exact: true })).toBeVisible();

    // Переходим в панель администрирования
    await page.click('a:has-text("Администрирование")');
    await expect(page.getByText("Административная панель")).toBeVisible();

    // Переключаемся на вкладку "Конфигурация"
    await page.click('a:has-text("Конфигурация")');
    await expect(page.getByText("Управление политикой самостоятельной регистрации")).toBeVisible();
    await expect(page.getByText("Закрыта (closed)")).toBeVisible();

    // Выбираем открытый режим. The form must not ask for the administrator
    // password a second time: one action-bound proof (password + configured
    // factor) is collected by the confirmation dialog after the 401.
    await page.locator('input[value="open"]').check();
    expect(await page.locator('form input[type="password"]').count()).toBe(0);

    // Сохраняем
    await page.click('button:has-text("Применить режим регистрации")');
    await expect(
      page.getByRole("dialog", { name: "Подтверждение чувствительной операции" })
        .locator('input[type="password"]')
    ).toHaveCount(1);
    await confirmSensitiveAction(page, "ComposeAdminPass2026!");

    // Проверяем сообщение об успешном изменении
    await expect(
      page.getByText('Режим регистрации успешно изменён на "open"')
    ).toBeVisible({ timeout: 10000 });

    // Выходим из системы
    await page.click('button:has-text("Выйти")');
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible({ timeout: 10000 });
  });

  test("03. Open Mode: Self-Registration of New User and Standard User Access", async ({ page, context }) => {
    await page.goto("/");

    // Ссылка на регистрацию теперь должна отображаться
    const registerLink = page.getByRole("button", { name: "Зарегистрироваться" });
    await expect(registerLink).toBeVisible({ timeout: 5000 });
    await registerLink.click();

    // Проверяем форму регистрации
    await expect(page.getByRole("heading", { name: "Регистрация в ALXPRGS SSO" })).toBeVisible();

    // Заполняем форму
    const uniqueId = Date.now().toString().slice(-6);
    const testUsername = `pw_user_${uniqueId}`;
    const testEmail = `pw_user_${uniqueId}@alxprgs.tech`;
    const testPassword = "UserPassword2026!";

    await page.fill('input[placeholder="alex_ivanov"]', testUsername);
    await page.fill('input[placeholder="alex@alxprgs.tech"]', testEmail);

    const passwordInputs = page.locator('input[type="password"]');
    await passwordInputs.nth(0).fill(testPassword);
    await passwordInputs.nth(1).fill(testPassword);

    await page.getByRole("checkbox").nth(0).check();
    await page.getByRole("checkbox").nth(1).check();
    await page.click('button:has-text("Зарегистрироваться")');

    // Код берётся из локального SMTP-приёмника CI, без подмены проверки на backend.
    await expect(page.getByLabel("Код из письма")).toBeVisible({ timeout: 10000 });
    const mailboxPath = process.env.E2E_MAILBOX_PATH;
    if (!mailboxPath) throw new Error("E2E_MAILBOX_PATH is required");
    let emailCode = "";
    await expect.poll(() => {
      const entries = fs.readFileSync(mailboxPath, "utf8").trim().split("\n").filter(Boolean);
      const message = entries.map((line) => JSON.parse(line) as { to: string[]; code: string })
        .find((entry) => entry.to.includes(testEmail));
      emailCode = message?.code ?? "";
      return emailCode;
    }, { timeout: 10000 }).toMatch(/^\d{6}$/);
    await page.getByLabel("Код из письма").fill(emailCode);
    await page.getByRole("button", { name: "Подтвердить адрес" }).click();
    await expect(page.getByText("Адрес подтверждён, учётная запись создана. Теперь можно войти.")).toBeVisible();
    await page.getByRole("button", { name: "Перейти ко входу" }).click();
    const loginHeader = page.getByRole("heading", { name: "Вход в ALXPRGS" });
    await expect(loginHeader).toBeVisible();

    // Входим созданным пользователем
    await page.fill('input[placeholder="user@alxprgs.tech"]', testUsername);
    await page.fill('input[type="password"]', testPassword);
    await page.click('button[type="submit"]');

    // Проверяем загрузку личного кабинета
    await acceptDocumentsAfterLogin(page);
    await expect(page.getByText("Личный кабинет")).toBeVisible({ timeout: 10000 });
    await expect(page.locator("header").getByText(testUsername, { exact: true })).toBeVisible();

    // Проверяем RBAC: кнопка "Администрирование" НЕ должна отображаться для обычного пользователя
    await expect(page.getByRole("link", { name: "Администрирование" })).not.toBeVisible();

    // Выходим
    await page.click('button:has-text("Выйти")');
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible({ timeout: 10000 });
    expect((await context.cookies()).map((cookie) => cookie.name)).not.toContain("alx_session");
  });

  test("04. Restore Default Closed Registration Mode as Admin", async ({ page }) => {
    await page.goto("/");

    // Входим как администратор
    await page.fill('input[placeholder="user@alxprgs.tech"]', "compose_admin");
    await page.fill('input[type="password"]', "ComposeAdminPass2026!");
    await page.click('button[type="submit"]');

    await acceptDocumentsAfterLogin(page);
    await expect(page.getByText("Личный кабинет")).toBeVisible({ timeout: 10000 });
    await expect(page.locator("header").getByText("compose_admin", { exact: true })).toBeVisible();

    // Переходим в админку -> Конфигурация
    await page.click('a:has-text("Администрирование")');
    await page.click('a:has-text("Конфигурация")');
    await expect(page.getByText("Управление политикой самостоятельной регистрации")).toBeVisible();
    await expect(page.getByText("Открыта (open)")).toBeVisible();

    // Возвращаем режим closed. The password is requested once, by the
    // action-bound confirmation dialog, not by the form body.
    await page.locator('input[value="closed"]').check();
    expect(await page.locator('form input[type="password"]').count()).toBe(0);
    await page.click('button:has-text("Применить режим регистрации")');
    await confirmSensitiveAction(page, "ComposeAdminPass2026!");

    await expect(
      page.getByText('Режим регистрации успешно изменён на "closed"')
    ).toBeVisible({ timeout: 10000 });

    // Выходим
    await page.click('button:has-text("Выйти")');
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible({ timeout: 10000 });

    // Проверяем, что ссылка на регистрацию снова скрыта
    await expect(page.getByRole("button", { name: "Зарегистрироваться" })).not.toBeVisible();
  });
  test("05. Session view and revocation require separate real confirmations", async ({ page, browser }) => {
    const login = async (target: import("@playwright/test").Page) => {
      await target.goto("/");
      await target.fill('input[placeholder="user@alxprgs.tech"]', "compose_admin");
      await target.fill('input[type="password"]', "ComposeAdminPass2026!");
      await target.click('button[type="submit"]');
      await acceptDocumentsAfterLogin(target);
      await expect(target.getByText("Личный кабинет")).toBeVisible();
    };
    await login(page);
    const other = await browser.newContext();
    try {
      await login(await other.newPage());
      expect((await page.request.get("/api/v1/auth/sessions")).status()).toBe(401);
      await page.goto("/account/sessions");
      const viewed = page.waitForResponse(response => response.url().endsWith("/api/v1/auth/sessions") && response.status() === 200);
      await confirmSensitiveAction(page, "ComposeAdminPass2026!");
      const viewRequest = (await viewed).request();
      const readGrant = viewRequest.headers()["x-reauthentication"];
      expect(readGrant).toBeTruthy();
      expect((await page.request.get("/api/v1/auth/sessions", { headers: { "X-Reauthentication": readGrant } })).status()).toBe(200);
      const csrf = (await page.request.get("/api/v1/auth/me")).headers()["x-csrf-token"];
      expect(csrf).toBeTruthy();
      expect((await page.request.delete("/api/v1/auth/sessions", { headers: { "X-CSRF-Token": csrf, "X-Reauthentication": readGrant } })).status()).toBe(401);
      const revoked = page.waitForResponse(response => response.request().method() === "DELETE" && response.status() === 200);
      await page.getByRole("button", { name: "Отозвать", exact: true }).last().click();
      await confirmSensitiveAction(page, "ComposeAdminPass2026!");
      const request = (await revoked).request();
      expect(request.headers()["x-reauthentication"]).not.toBe(readGrant);
      expect((await page.request.delete(request.url(), { headers: { "X-CSRF-Token": csrf, "X-Reauthentication": request.headers()["x-reauthentication"] } })).status()).toBe(401);
      await page.getByRole("button", { name: "Выйти", exact: true }).click();
      await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
    } finally {
      await other.close();
    }
  });
  test("06. The five-minute sessions read grant survives a reload without a new prompt", async ({ page }) => {
    await page.goto("/");
    await page.fill('input[placeholder="user@alxprgs.tech"]', "e2e_sso_user");
    await page.fill('input[type="password"]', "SSOBrowserSynthetic2026!");
    await page.click('button[type="submit"]');
    await acceptDocumentsAfterLogin(page);
    await expect(page.getByText("Личный кабинет")).toBeVisible();
    await page.goto("/account/sessions");
    const viewed = page.waitForResponse(
      response => response.url().endsWith("/api/v1/auth/sessions") && response.status() === 200
    );
    await confirmSensitiveAction(page, "SSOBrowserSynthetic2026!");
    const request = (await viewed).request();
    expect(request.headers()["x-reauthentication"]).toBeTruthy();
    const stored = await page.evaluate(() =>
      window.sessionStorage.getItem("alxprgs.sso.sessions-read-grant.v1")
    );
    expect(stored).toBeTruthy();
    expect(JSON.parse(stored!).expiresAt).toBeGreaterThan(Date.now());
    await page.reload();
    await expect(page.getByRole("heading", { name: "Активные сессии", level: 1 })).toBeVisible();
    await expect(
      page.getByRole("dialog", { name: "Подтверждение чувствительной операции" })
    ).toHaveCount(0);
    await expect(page.getByText("Активные сессии").first()).toBeVisible();
    await page.getByRole("button", { name: "Выйти", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
    expect(
      await page.evaluate(() =>
        window.sessionStorage.getItem("alxprgs.sso.sessions-read-grant.v1")
      )
    ).toBeNull();
  });
});

test.describe("Existing-account onboarding on guarded default-off PostgreSQL", () => {
  const origin = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:5173";
  const target = `privacy_e2e_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`;
  const original = "PasskeyE2E2026!"; // pragma: allowlist secret
  const temporary = "OnboardingSyntheticTemporary2026!"; // pragma: allowlist secret
  const permanent = "OnboardingSyntheticPermanent2026!"; // pragma: allowlist secret
  const administrator = "ComposeAdminPass2026!"; // pragma: allowlist secret

  test.beforeAll(async () => {
    const url = new URL(origin);
    if (!["localhost", "127.0.0.1"].includes(url.hostname) || url.protocol !== "http:") {
      throw new Error("Onboarding test requires loopback fixture");
    }
    if (!process.env.PYTHON_BIN || !process.env.TEST_DATABASE_URL || process.env.REQUIRE_ADMIN_MFA !== "false") {
      throw new Error("Guarded default-off test fixture is required");
    }
    const capabilities = await fetch(`${origin}/api/v1/auth/capabilities`);
    expect(capabilities.status).toBe(200);
    const caps = await capabilities.json();
    expect(caps.totp_enabled).toBe(false);
    expect(caps.passkey_enabled).toBe(false);
    execFileSync(process.env.PYTHON_BIN, [path.resolve(__dirname, "../../scripts/prepare_e2e_data.py"), "--reset-rate-limits"], {
      env: { ...process.env, PRIVACY_E2E_USERNAME: target },
      stdio: "inherit",
    });
  });

  test("anonymous Unicode and verified-address requests have identical neutral receipts", async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Зарегистрироваться" })).toHaveCount(0);
    await page.getByRole("button", { name: "Подтвердить адрес электронной почты" }).click();
    const receipts: unknown[] = [];
    for (const address of [`Тест-${target}@example.test`, "e2e_sso@example.test"]) {
      await page.getByLabel("Email адрес").fill(address);
      const received = page.waitForResponse(response => response.url().endsWith("/api/v1/mfa/email/request") && response.request().method() === "POST");
      await page.getByRole("button", { name: "Запросить письмо" }).click();
      const response = await received;
      expect(response.status()).toBe(200);
      expect(response.request().postDataJSON()).toEqual({ email: address });
      const headers = await response.request().allHeaders();
      expect(headers.cookie).toBeUndefined();
      expect(headers["x-csrf-token"]).toBeUndefined();
      expect(headers["x-reauthentication"]).toBeUndefined();
      receipts.push(await response.json());
      await expect(page.getByText(/Если указанный адрес зарегистрирован и требует подтверждения/)).toBeVisible();
      await expect(page.getByText(/ссылку из последнего/)).toBeVisible();
    }
    expect(receipts[0]).toEqual(receipts[1]);
    await page.getByRole("button", { name: "Назад ко входу" }).click();
    await expect(page.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
  });

  test("password policy refusal, real admin reset and one-time restricted password lifecycle", async ({ page, browser }) => {
    test.setTimeout(90000);
    async function loginUi(destination: import("@playwright/test").Page, username: string, password: string) {
      await destination.goto("/login");
      await destination.getByLabel("Имя пользователя или Email").fill(username);
      await destination.getByLabel("Пароль", { exact: true }).fill(password);
      await destination.getByRole("button", { name: "Войти", exact: true }).click();
    }
    const old = await browser.newContext({ baseURL: origin });
    const replacement = await browser.newContext({ baseURL: origin });
    const negative = await browser.newContext({ baseURL: origin });
    try {
      const oldPage = await old.newPage();
      await loginUi(oldPage, target, original);
      await acceptDocumentsAfterLogin(oldPage);
      const oldMe = await old.request.get("/api/v1/auth/me");
      expect(oldMe.status()).toBe(200);
      const targetId = (await oldMe.json()).id;
      expect(typeof targetId).toBe("string");
      await loginUi(page, "compose_admin", administrator);
      await acceptDocumentsAfterLogin(page);
      await page.goto("/admin/users");
      await page.getByLabel("Поиск пользователей").fill(target);
      await page.getByRole("button", { name: `Действия: ${target}` }).click();
      await page.getByRole("menuitem", { name: "Сбросить временный пароль" }).click();
      const dialog = page.getByRole("dialog", { name: "Сброс временного пароля" });
      await expect(dialog.getByText(`${target}@example.test`, { exact: false })).toBeVisible();
      const patchPath = `/api/v1/admin/users/${targetId}`;
      const reset = async (value: string, status: number) => {
        await dialog.getByLabel("Новый временный пароль").fill(value);
        await dialog.getByLabel("Повторите пароль").fill(value);
        const challenged = page.waitForResponse(r => r.url().endsWith(patchPath) && r.request().method() === "PATCH" && r.status() === 401);
        const completed = page.waitForResponse(r => r.url().endsWith(patchPath) && r.request().method() === "PATCH" && r.status() === status);
        await dialog.getByRole("button", { name: "Сбросить пароль" }).click();
        await challenged;
        await confirmSensitiveAction(page, administrator);
        const receipt = await completed;
        expect(receipt.request().postDataJSON()).toEqual({ new_password: value });
        expect(receipt.request().headers()["x-reauthentication"]).toBeTruthy();
        return receipt;
      };
      const weak = "123456789012345"; // pragma: allowlist secret -- blocked fixture
      await reset(weak, 422);
      await expect(dialog.getByText(/Пароль не соответствует требованиям безопасности/)).toBeVisible();
      await expect(dialog.getByLabel("Новый временный пароль")).toHaveValue("");
      await expect(dialog.getByLabel("Повторите пароль")).toHaveValue("");
      expect((await old.request.get("/api/v1/auth/me")).status()).toBe(200);
      const receipt = await reset(temporary, 200);
      expect((await receipt.json()).id).toBe(targetId);
      await expect(dialog).toBeHidden();
      expect((await old.request.get("/api/v1/auth/me")).status()).toBe(401);
      const denied = async (password: string) => {
        expect((await negative.request.post("/api/v1/auth/login", { data: { username: target, password } })).status()).toBe(401);
        expect((await negative.request.get("/api/v1/auth/me")).status()).toBe(401);
      };
      await denied(original);
      const newPage = await replacement.newPage();
      await loginUi(newPage, target, temporary);
      await expect(newPage.getByRole("heading", { name: "Смените временный пароль" })).toBeVisible();
      expect((await (await replacement.request.get("/api/v1/auth/me")).json()).session_purpose).toBe("password_change");
      expect((await replacement.request.get("/api/v1/auth/sessions")).status()).toBe(401);
      await denied(temporary);
      const submit = async (current: string, replacementPassword: string) => {
        await expect(newPage.getByLabel("Временный пароль", { exact: true })).toHaveValue("");
        await newPage.getByLabel("Временный пароль", { exact: true }).fill(current);
        await newPage.getByLabel("Новый пароль", { exact: true }).fill(replacementPassword);
        await newPage.getByLabel("Повторите новый пароль").fill(replacementPassword);
        await newPage.getByRole("button", { name: "Сменить пароль" }).click();
      };
      const refusedCurrent = newPage.waitForResponse(r => r.url().endsWith("/api/v1/auth/reauthentication") && r.request().method() === "POST" && r.status() === 401);
      await submit("WrongSyntheticCurrentPassword", permanent);
      await refusedCurrent;
      await expect(newPage.getByText(/Текущий пароль не подтверждён/)).toBeVisible();
      await expect(newPage.getByLabel("Временный пароль", { exact: true })).toHaveValue("");
      await expect(newPage.getByLabel("Новый пароль", { exact: true })).toHaveValue("");
      const refusedWeak = newPage.waitForResponse(r => r.url().endsWith("/api/v1/auth/change-password") && r.request().method() === "POST" && r.status() === 422);
      await submit(temporary, weak);
      await refusedWeak;
      await expect(newPage.getByText(/Пароль не соответствует требованиям безопасности/)).toBeVisible();
      await expect(newPage.getByLabel("Временный пароль", { exact: true })).toHaveValue("");
      expect((await (await replacement.request.get("/api/v1/auth/me")).json()).session_purpose).toBe("password_change");

      const started = newPage.waitForResponse(r => r.url().endsWith("/api/v1/auth/reauthentication") && r.request().method() === "POST");
      const changed = newPage.waitForResponse(r => r.url().endsWith("/api/v1/auth/change-password") && r.request().method() === "POST" && r.status() === 200);
      await submit(temporary, permanent);
      const startedResponse = await started;
      expect(startedResponse.status()).toBe(200);
      expect((await startedResponse.json()).factor_required).toBe(false);
      expect((await changed).request().headers()["x-reauthentication"]).toBeTruthy();
      await expect(newPage.getByRole("dialog", { name: "Подтверждение чувствительной операции" })).toHaveCount(0);
      expect((await (await changed).json()).requires_login).toBe(true);
      await expect(newPage.getByRole("heading", { name: "Вход в ALXPRGS" })).toBeVisible();
      expect((await replacement.request.get("/api/v1/auth/me")).status()).toBe(401);
      await loginUi(newPage, target, permanent);
      await acceptDocumentsAfterLogin(newPage);
      const full = await replacement.request.get("/api/v1/auth/me");
      expect(full.status()).toBe(200);
      expect((await full.json()).session_purpose).toBe("full");
      await expect(newPage.getByRole("link", { name: "Администрирование" })).toHaveCount(0);
    } finally {
      await old.close();
      await replacement.close();
      await negative.close();
    }
  });
});
