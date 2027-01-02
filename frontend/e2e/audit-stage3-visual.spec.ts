// Real Chromium rendering of stage-3 audit flows with deterministic API fixtures.
// Authentication, WebAuthn and provider delivery remain covered by PostgreSQL/API
// tests and the existing full-stack Playwright suites.
import { expect, test, type Page, type Route } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type {
  Capabilities,
  StepUpDetails,
  StepUpPlan,
  UserProfile,
} from "../src/types/api";

const screenshotDir = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "../../docs/tasks/sso-audit-backlog/stage-3/screenshots",
);
const TOKEN = "abcdefghijklmnopqrstuvwxyz123456"; // pragma: allowlist secret -- synthetic route fixture
const THEME_KEY = "alxprgs.ui.theme.v1";
const CONDITIONAL_MESSAGE =
  "Если заявка ещё действительна, на почту отправлен новый код; предыдущий код и ссылка больше не действуют.";

const documents = {
  documents: ["privacy", "terms", "cookies", "data-consent"].map((id) => ({
    id,
    path: `/${id}`,
    title: `Документ ${id}`,
    version: "stage3-visual",
    status: "draft",
    paragraphs: ["Тестовый документ."],
  })),
  required_versions: { terms: "stage3-visual", "data-consent": "stage3-visual" },
};

function capabilities(overrides: Partial<Capabilities> = {}): Capabilities {
  return {
    totp_enabled: true,
    passkey_enabled: true,
    recovery_codes_enabled: true,
    email_verification_enabled: true,
    require_verified_email: false,
    external_step_up_enabled: true,
    admin_mfa_required: true,
    registration_mode: "closed",
    ...overrides,
  };
}

function profile(overrides: Partial<UserProfile> = {}): UserProfile {
  return {
    id: "stage3-user",
    username: "stage3_admin",
    email: "stage3@example.test",
    is_active: true,
    is_superuser: true,
    email_verified: true,
    roles: ["admin"],
    has_totp: true,
    has_passkey: false,
    created_at: "2026-01-01T00:00:00Z",
    legal_acceptance_required: false,
    deletion_pending: false,
    session_purpose: "full",
    mfa_verified: true,
    mfa_method: "totp",
    admin_mfa_required: false,
    ...overrides,
  };
}

function stepUpDetails(
  plans: StepUpPlan[],
  overrides: Partial<StepUpDetails> = {},
): StepUpDetails {
  return {
    client_name: "Synthetic RP",
    action: "critical_settings_change",
    description: "Изменение критических настроек приложения",
    payload_hash: "a".repeat(64),
    assurance: "reauth_password_mfa",
    assurance_label: "Пароль и второй фактор",
    plans,
    verified_methods: [],
    plan: null,
    status: "pending",
    passkey_enabled: true,
    expires_at: new Date(Date.now() + 120000).toISOString(),
    ...overrides,
  };
}

interface MockConfig {
  capabilities: Capabilities;
  profiles: UserProfile[];
  stepUp?: StepUpDetails;
  verify?: (
    body: { method: string; password?: string; code?: string },
  ) => { status?: number; json: unknown };
  register?: () => { status?: number; json: unknown };
  registerResend?: () => { status?: number; json: unknown };
  emailRequest?: () => { status?: number; json: unknown };
}

type MockReply = { status?: number; json: unknown };
type ApiHandler = (route: Route) => MockReply;

function readHandlers(config: MockConfig): Record<string, ApiHandler> {
  let meCalls = 0;
  return {
    "GET /api/v1/auth/me": () => {
      if (config.profiles.length === 0) {
        return { status: 401, json: { detail: "Not authenticated" } };
      }
      const index = Math.min(meCalls, config.profiles.length - 1);
      meCalls += 1;
      return { status: 200, json: config.profiles[index] };
    },
    "GET /api/v1/auth/capabilities": () => ({ status: 200, json: config.capabilities }),
    "GET /api/v1/legal/documents": () => ({ status: 200, json: documents }),
    "GET /api/v1/auth/telemetry-config": () => ({
      status: 200,
      json: { enabled: false, replay_enabled: false, environment: "production" },
    }),
    "GET /api/v1/auth/sessions": () => ({ status: 200, json: [] }),
    "GET /api/v1/mfa/passkey/credentials": () => ({ status: 200, json: [] }),
    [`GET /api/v1/step-up/requests/${TOKEN}`]: () => ({ status: 200, json: config.stepUp }),
  };
}

function stepUpHandlers(config: MockConfig): Record<string, ApiHandler> {
  return {
    [`POST /api/v1/step-up/requests/${TOKEN}/verify`]: (route) => {
      const body = route.request().postDataJSON() as Parameters<NonNullable<MockConfig["verify"]>>[0];
      return config.verify?.(body) ?? { status: 200, json: { error: "unconfigured_verify" } };
    },
    [`POST /api/v1/step-up/requests/${TOKEN}/deny`]: () => ({
      status: 200, json: { status: "denied" },
    }),
    "POST /api/v1/auth/reauthentication": () => ({
      status: 200,
      json: {
        authorization: "synthetic-incomplete",
        factor_required: true,
        methods: ["totp"],
        expires_at: new Date(Date.now() + 300000).toISOString(),
      },
    }),
    "POST /api/v1/auth/reauthentication/factor": () => ({
      status: 200,
      json: { authorization: "synthetic-complete", factor_required: false },
    }),
    "POST /api/v1/auth/change-password": (route) => ({
      status: route.request().headers()["x-reauthentication"] === "synthetic-complete" ? 200 : 401,
      json: {
        status: "ok",
        requires_login: false,
        message: "Пароль успешно изменён, остальные сессии отозваны",
      },
    }),
    "POST /api/v1/auth/logout": () => ({ status: 200, json: { status: "ok" } }),
  };
}

function registrationHandlers(config: MockConfig): Record<string, ApiHandler> {
  return {
    "POST /api/v1/mfa/email/request": () => config.emailRequest?.() ?? {
      status: 200,
      json: { status: "ok", message: "Письмо отправлено" },
    },
    "POST /api/v1/auth/register": () => {
      const reply = config.register?.() ?? {
        status: 202,
        json: {
          status: "verification_pending",
          message: "Введите код из письма или откройте ссылку подтверждения.",
          challenge_id: "synthetic-challenge",
          expires_at: new Date(Date.now() + 600000).toISOString(),
          request_details: { ip: "192.0.2.10", os: "Linux", browser: "Chromium" },
        },
      };
      return { ...reply, status: reply.status ?? 202 };
    },
    "POST /api/v1/auth/register/resend": () => {
      const reply = config.registerResend?.() ?? {
        status: 202, json: { error: "unconfigured_resend" },
      };
      return { ...reply, status: reply.status ?? 202 };
    },
  };
}

async function mockApi(page: Page, config: MockConfig) {
  const handlers = new Map(Object.entries({
    ...readHandlers(config),
    ...stepUpHandlers(config),
    ...registrationHandlers(config),
  }));
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const key = `${request.method()} ${new URL(request.url()).pathname}`;
    const reply = handlers.get(key)?.(route) ?? {
      status: 500, json: { detail: `Unconfigured stage-3 visual fixture: ${key}` },
    };
    return route.fulfill({ status: reply.status ?? 200, json: reply.json });
  });
}

async function setInitialTheme(page: Page, theme: "light" | "dark") {
  await page.addInitScript(
    ([key, value]) => {
      try {
        localStorage.setItem(key, value);
      } catch {
        // Storage is cosmetic in this fixture.
      }
    },
    [THEME_KEY, theme] as const,
  );
}

async function switchTheme(page: Page, theme: "light" | "dark") {
  await page.evaluate(
    ([key, value]) => {
      localStorage.setItem(key, value);
      (
        window as unknown as { alxprgsTheme?: { setPreference: (v: string) => void } }
      ).alxprgsTheme?.setPreference(value);
    },
    [THEME_KEY, theme] as const,
  );
}

async function dismissCookies(page: Page) {
  const button = page.getByRole("button", { name: "Только необходимые" });
  try {
    await button.waitFor({ state: "visible", timeout: 1200 });
    await button.click();
  } catch {
    // Banner may already be resolved by the fixture state.
  }
}

async function shot(page: Page, name: string, resetScroll = true) {
  fs.mkdirSync(screenshotDir, { recursive: true });
  if (resetScroll) {
    await page.evaluate(() => {
      window.scrollTo(0, 0);
      for (const element of document.querySelectorAll<HTMLElement>("*")) {
        if (element.scrollTop > 0) element.scrollTop = 0;
        if (element.scrollLeft > 0) element.scrollLeft = 0;
      }
    });
  }
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(screenshotDir, name), fullPage: true });
}

test("step-up shows password first then passkey on desktop light/dark", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1100 });
  await setInitialTheme(page, "light");
  let passwordVerified = false;
  await mockApi(page, {
    capabilities: capabilities(),
    profiles: [profile({ is_superuser: false, roles: ["user"], has_totp: false, has_passkey: true, mfa_verified: false })],
    stepUp: stepUpDetails([
      { id: "password_passkey", label: "Пароль и Passkey", methods: ["password", "passkey"] },
    ]),
    verify: (body) => {
      if (body.method === "password") {
        passwordVerified = true;
        return {
          json: {
            completed: false,
            status: "pending",
            verified_methods: ["password"],
            remaining_methods: ["passkey"],
            redirect_to: null,
            expires_at: new Date(Date.now() + 120000).toISOString(),
          },
        };
      }
      return {
        json: {
          completed: true,
          status: "approved",
          verified_methods: ["password", "passkey"],
          remaining_methods: [],
          redirect_to: "https://rp.example.test/callback?code=synthetic&state=synthetic",
          expires_at: new Date(Date.now() + 120000).toISOString(),
        },
      };
    },
  });
  await page.goto(`/step-up/${TOKEN}`);
  await dismissCookies(page);
  await expect(page.getByRole("heading", { name: "Подтверждение действия" })).toBeVisible();
  await expect(page.getByLabel("Текущий пароль")).toBeVisible();
  await expect(page.getByRole("button", { name: /Использовать Passkey/ })).toHaveCount(0);
  await expect(page.getByText(/Шаг 1 из 2/)).toBeVisible();
  await shot(page, "01-stepup-password-only-desktop-light.png");

  await page.getByLabel("Текущий пароль").fill("SyntheticVisualPassword2026!"); // pragma: allowlist secret -- synthetic fixture
  await page.getByRole("button", { name: "Подтвердить пароль" }).click();
  await expect(page.getByRole("button", { name: /Использовать Passkey/ })).toBeVisible();
  expect(passwordVerified).toBe(true);
  await expect(page.getByText(/Шаг 2 из 2/)).toBeVisible();
  await switchTheme(page, "dark");
  await shot(page, "02-stepup-passkey-step-desktop-dark.png");
});

test("step-up password+totp shows error recovery on mobile dark", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 1200 });
  await setInitialTheme(page, "dark");
  await mockApi(page, {
    capabilities: capabilities(),
    profiles: [profile({ is_superuser: false, roles: ["user"], mfa_verified: false })],
    stepUp: stepUpDetails([
      { id: "password_totp", label: "Пароль и код из аутентификатора", methods: ["password", "totp"] },
    ]),
    verify: (body) => {
      if (body.method === "password") {
        if (body.password !== "SyntheticVisualPassword2026!") { // pragma: allowlist secret -- synthetic fixture
          return {
            status: 401,
            json: {
              error: "step_up_factor_rejected",
              detail: "Не удалось подтвердить выбранный фактор",
            },
          };
        }
        return {
          json: {
            completed: false,
            status: "pending",
            verified_methods: ["password"],
            remaining_methods: ["totp"],
            redirect_to: null,
            expires_at: new Date(Date.now() + 120000).toISOString(),
          },
        };
      }
      return {
        json: {
          completed: true,
          status: "approved",
          verified_methods: ["password", "totp"],
          remaining_methods: [],
          redirect_to: "https://rp.example.test/callback?code=synthetic&state=synthetic",
          expires_at: new Date(Date.now() + 120000).toISOString(),
        },
      };
    },
  });
  await page.goto(`/step-up/${TOKEN}`);
  await dismissCookies(page);
  await expect(page.getByLabel("Текущий пароль")).toBeVisible();
  await page.getByLabel("Текущий пароль").fill("WrongSyntheticPassword2026!"); // pragma: allowlist secret -- synthetic fixture
  await page.getByRole("button", { name: "Подтвердить пароль" }).click();
  await expect(
    page.getByText("Не удалось проверить выбранный фактор"),
  ).toBeVisible();
  await shot(page, "03-stepup-error-mobile-dark.png");

  await page.getByLabel("Текущий пароль").fill("SyntheticVisualPassword2026!"); // pragma: allowlist secret -- synthetic fixture
  await page.getByRole("button", { name: "Подтвердить пароль" }).click();
  await expect(page.getByLabel("Код из приложения-аутентификатора")).toBeVisible();
  await expect(page.getByText(/Шаг 2 из 2/)).toBeVisible();
  await expect(
    page.getByText("Не удалось проверить выбранный фактор"),
  ).toHaveCount(0);
  await shot(page, "04-stepup-totp-step-mobile-dark.png");
});

test("password change resets assurance and next admin navigation asks for MFA", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await setInitialTheme(page, "light");
  const elevated = profile();
  const degraded = profile({
    mfa_verified: false,
    mfa_method: null,
    admin_mfa_required: true,
  });
  await mockApi(page, {
    capabilities: capabilities({ passkey_enabled: false }),
    profiles: [elevated, degraded],
  });
  await page.goto("/account/security");
  await dismissCookies(page);
  await expect(page.getByText("подтверждена вторым фактором")).toBeVisible();
  await page.getByRole("button", { name: "Изменить пароль" }).click();
  const dialog = page.getByRole("dialog", { name: "Смена пароля" });
  await expect(dialog).toBeVisible();
  const inputs = dialog.locator('input[type="password"]');
  await inputs.nth(0).fill("SyntheticCurrent2026!");
  await inputs.nth(1).fill("SyntheticChanged2026!");
  await inputs.nth(2).fill("SyntheticChanged2026!");
  await shot(page, "05-password-change-modal-desktop-light.png");

  await page.getByRole("button", { name: "Сохранить новый пароль" }).click();
  await expect(dialog.getByLabel("Код подтверждения")).toBeVisible();
  await expect(dialog.locator('input[type="password"]')).toHaveCount(0);
  await expect(page.getByRole("dialog")).toHaveCount(1);
  await shot(page, "05a-password-change-factor-desktop-light.png");
  await switchTheme(page, "dark");
  await shot(page, "05b-password-change-factor-desktop-dark.png");
  await page.setViewportSize({ width: 390, height: 844 });
  await shot(page, "05c-password-change-factor-mobile-dark.png");
  await switchTheme(page, "light");
  await shot(page, "05d-password-change-factor-mobile-light.png");
  await dialog.getByLabel("Код подтверждения").fill("123456");
  await dialog.getByRole("button", { name: "Подтвердить", exact: true }).click();
  await page.setViewportSize({ width: 1280, height: 900 });
  await expect(page.getByText(/подтверждение второго фактора сброшено/)).toBeVisible();
  await expect(page.getByText("подтверждена вторым фактором")).toHaveCount(0);
  await expect(
    page.getByText(
      /Для доступа к панели администратора необходимо настроить и подтвердить второй фактор/,
    ),
  ).toBeVisible();
  await switchTheme(page, "dark");
  await shot(page, "06-password-change-assurance-reset-desktop-dark.png");

  await page.getByRole("link", { name: "Перейти к защищённой настройке" }).click();
  await expect(
    page.getByRole("heading", { name: "Защита панели администратора" }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await switchTheme(page, "light");
  await shot(page, "07-admin-mfa-prompt-mobile-light.png");
});

test("registration resend uses neutral conditional text on mobile light", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await setInitialTheme(page, "light");
  await mockApi(page, {
    capabilities: capabilities({ registration_mode: "open", passkey_enabled: false }),
    profiles: [],
    registerResend: () => ({
      status: 202,
      json: {
        status: "verification_pending",
        message: "Введите код из письма или откройте ссылку подтверждения.",
        challenge_id: "synthetic-challenge",
        expires_at: new Date(Date.now() + 600000).toISOString(),
        request_details: {
          ip: "192.0.2.10",
          time: "2026-12-27 00:00 UTC",
          os: "Linux",
          browser: "Chromium",
          device: "Компьютер",
        },
      },
    }),
  });
  await page.goto("/register");
  await dismissCookies(page);
  await page.getByPlaceholder("alex_ivanov").fill("visual_user");
  await page.getByPlaceholder("alex@alxprgs.tech").fill("visual@example.test");
  const passwords = page.locator('input[type="password"]');
  await passwords.nth(0).fill("SyntheticPassword2026!"); // pragma: allowlist secret -- synthetic fixture
  await passwords.nth(1).fill("SyntheticPassword2026!"); // pragma: allowlist secret -- synthetic fixture
  for (const checkbox of await page.getByRole("checkbox").all()) {
    await checkbox.check();
  }
  await page.getByRole("button", { name: "Зарегистрироваться" }).click();
  await expect(page.getByLabel("Код из письма")).toBeVisible();
  await page.getByRole("button", { name: "Отправить новый код" }).click();
  const message = page.getByText(/Если заявка ещё действительна/);
  await expect(message).toBeVisible();
  await expect(message).toContainText(CONDITIONAL_MESSAGE);
  await shot(page, "08-register-resend-neutral-mobile-light.png");
});

test("email verification delivery error shows no false success and recovers on retry", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await setInitialTheme(page, "dark");
  let requestCount = 0;
  await mockApi(page, {
    capabilities: capabilities({ passkey_enabled: false }),
    profiles: [profile({ email_verified: false, mfa_verified: false })],
    emailRequest: () => {
      requestCount += 1;
      if (requestCount === 1) {
        return {
          status: 503,
          json: {
            detail: {
              error: "email_delivery_failed",
              detail:
                "Не удалось отправить письмо с подтверждением. Попробуйте позже.",
            },
          },
        };
      }
      return {
        status: 200,
        json: {
          status: "ok",
          message: "Письмо с подтверждением отправлено на stage3@example.test",
        },
      };
    },
  });
  await page.goto("/account/security");
  await dismissCookies(page);
  const requestButton = page.getByTestId("request-email-verification-button");
  await expect(requestButton).toBeVisible();
  await requestButton.click();
  await expect(page.getByTestId("email-error")).toContainText(
    "Не удалось отправить письмо с подтверждением",
  );
  await expect(page.getByTestId("email-success")).toHaveCount(0);
  await page.getByTestId("email-error").scrollIntoViewIfNeeded();
  await shot(page, "09-email-verification-error-desktop-dark.png", false);

  await requestButton.click();
  await expect(page.getByTestId("email-success")).toContainText(
    "Письмо с подтверждением отправлено на stage3@example.test",
  );
  await expect(page.getByTestId("email-error")).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 900 });
  await switchTheme(page, "light");
  await page.getByTestId("email-success").scrollIntoViewIfNeeded();
  await shot(page, "10-email-verification-recovered-mobile-light.png", false);
});
