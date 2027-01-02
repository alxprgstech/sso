import { Alert, Button, Field, PasswordInput } from "../components/ui/controls";
import { AuthSurface } from "../components/AuthSurface";
import { useNavigate } from "react-router";
import { FormEvent, useEffect, useRef, useState } from "react";
import { PasswordChangeFactor } from "../components/PasswordChangeFactor";
import { usePasswordChange } from "../features/account/usePasswordChange";
import { useAuth } from "../context/AuthContext";

export function ForcedPasswordPage() {
  const navigate = useNavigate();
  const { user, forgetRevokedSession, checkSessionStatus, logout } = useAuth();
  const operation = usePasswordChange(user?.id);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [checking, setChecking] = useState(false);
  const currentInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (error && !busy && !operation.challenge && !uncertain)
      currentInput.current?.focus();
  }, [error, busy, operation.challenge, uncertain]);
  useEffect(() => {
    setCurrent("");
    setNext("");
    setConfirmation("");
  }, [user?.id]);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (operation.running()) return;
    setError("");
    if (next !== confirmation) {
      setError("Новые пароли не совпадают");
      setCurrent("");
      setNext("");
      setConfirmation("");
      return;
    }
    setBusy(true);
    const result = operation.run(current, next);
    setCurrent("");
    setNext("");
    setConfirmation("");
    try {
      const response = await result;
      if (response.requires_login !== true) {
        setUncertain(true);
        throw new Error(
          "Сервер не подтвердил завершение временной сессии. Войдите заново.",
        );
      }
      forgetRevokedSession();
      navigate("/login", { replace: true });
    } catch (caught) {
      if (
        caught instanceof Error &&
        caught.name === "PasswordChangeOutcomeUnknown"
      ) {
        setUncertain(true);
      }
      setError(
        caught instanceof Error ? caught.message : "Не удалось сменить пароль",
      );
    } finally {
      setBusy(false);
    }
  }
  async function checkSession() {
    setChecking(true);
    try {
      const result = await checkSessionStatus();
      if (result === "revoked") {
        forgetRevokedSession();
        navigate("/login", { replace: true });
      } else if (result === "active") {
        setUncertain(false);
        setError(
          "Состояние сессии проверено. Если смена пароля ещё требуется, повторите операцию.",
        );
      } else {
        setError(
          "Не удалось проверить состояние сессии. Повторите проверку; смену пароля автоматически не повторяем.",
        );
      }
    } finally {
      setChecking(false);
    }
  }

  return (
    <AuthSurface
      step="password-change"
      title="Смените временный пароль"
      description="До смены пароля доступ к приложениям и настройкам ограничен. После смены потребуется новый вход."
    >
      {uncertain ? (
        <div className="mt-6 space-y-4">
          <Alert>{error}</Alert>
          <Button
            type="button"
            loading={checking}
            onClick={() => void checkSession()}
            className="w-full"
          >
            Проверить состояние сессии
          </Button>
        </div>
      ) : operation.challenge ? (
        <PasswordChangeFactor {...operation.challenge} />
      ) : (
        <form onSubmit={submit} className="mt-6 space-y-4">
          <Field id="temporary-password" label="Временный пароль">
            <PasswordInput
              id="temporary-password"
              ref={currentInput}
              required
              autoComplete="current-password"
              maxLength={128}
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              disabled={busy}
            />
          </Field>
          <Field
            id="replacement-password"
            label="Новый пароль"
            description="От 15 до 128 символов"
          >
            <PasswordInput
              id="replacement-password"
              required
              autoComplete="new-password"
              minLength={15}
              maxLength={128}
              aria-describedby="replacement-password-description"
              value={next}
              onChange={(e) => setNext(e.target.value)}
              disabled={busy}
            />
          </Field>
          <Field id="replacement-confirmation" label="Повторите новый пароль">
            <PasswordInput
              id="replacement-confirmation"
              required
              autoComplete="new-password"
              minLength={15}
              maxLength={128}
              value={confirmation}
              onChange={(e) => setConfirmation(e.target.value)}
              disabled={busy}
            />
          </Field>
          {error && <Alert>{error}</Alert>}
          <Button
            type="submit"
            loading={busy}
            variant="primary"
            className="w-full"
          >
            Сменить пароль
          </Button>
          {operation.cancellable && (
            <Button
              type="button"
              className="w-full"
              onClick={() => operation.cancel()}
            >
              Отменить подтверждение
            </Button>
          )}
          <Button
            disabled={busy}
            onClick={() => {
              setCurrent("");
              setNext("");
              setConfirmation("");
              void logout().catch((caught) =>
                setError(
                  caught instanceof Error ? caught.message : "Не удалось выйти",
                ),
              );
            }}
            className="w-full"
          >
            Выйти
          </Button>
        </form>
      )}
    </AuthSurface>
  );
}
