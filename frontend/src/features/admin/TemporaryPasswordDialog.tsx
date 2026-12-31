import React from "react";
import { api, ApiError } from "../../api/client";
import { AccessibleDialog } from "../../components/AccessibleDialog";
import { Alert, Button, PasswordInput } from "../../components/ui/controls";
import type { AdminUser } from "../../types/api";

export function canResetTemporaryPassword(
  target: AdminUser,
  currentUserId: string | undefined,
) {
  return Boolean(
    currentUserId &&
    target.id !== currentUserId &&
    target.is_active &&
    !target.is_superuser &&
    target.roles.length > 0 &&
    target.roles.every((role) => role === "user"),
  );
}

function isPasswordPolicyRefusal(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  if (error.status !== 422) return false;
  return error.code === "invalid_request";
}

export function TemporaryPasswordDialog({
  target,
  onClose,
  onSuccess,
}: {
  target: AdminUser;
  onClose: () => void;
  onSuccess: () => void;
}) {
  const [password, setPassword] = React.useState("");
  const [confirmation, setConfirmation] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const pending = React.useRef(false);
  const clear = () => {
    setPassword("");
    setConfirmation("");
  };
  const close = () => {
    if (!pending.current) {
      clear();
      onClose();
    }
  };
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (pending.current) return;
    if (password.length < 15 || password.length > 128) {
      setError("Пароль должен содержать от 15 до 128 символов.");
      return;
    }
    if (password !== confirmation) {
      setError("Пароли не совпадают.");
      return;
    }
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await api.updateAdminUser(target.id, { new_password: password });
    } catch (error: unknown) {
      clear();
      setError(
        isPasswordPolicyRefusal(error)
          ? "Пароль не соответствует требованиям безопасности. Выберите другой пароль."
          : "Не удалось подтвердить сброс пароля. Проверьте сессию и повторите действие только при необходимости.",
      );
      return;
    } finally {
      pending.current = false;
      setBusy(false);
    }
    clear();
    onSuccess();
  };
  return (
    <AccessibleDialog
      label="Сброс временного пароля"
      busy={busy}
      onClose={close}
      className="max-w-md space-y-4"
    >
      <h3 className="text-lg font-bold text-primary">
        Сброс временного пароля
      </h3>
      <p className="text-sm text-secondary">
        Пользователь: <strong>{target.username}</strong> · {target.email}
      </p>
      <p className="text-sm text-secondary">
        Прежние сессии будут отозваны. Новый пароль действует 15 минут, доступен
        для одного входа и требует смены. Передайте его пользователю безопасным
        способом.
      </p>
      {!target.email_verified && (
        <p className="text-sm text-secondary">
          Адрес не подтверждён. Если требуется подтверждение почты, дождитесь
          его завершения до сброса пароля.
        </p>
      )}
      <p className="text-sm text-secondary">
        Для подтверждения сервер может запросить ваш текущий пароль и второй
        фактор.
      </p>
      {error && <Alert>{error}</Alert>}
      <form onSubmit={submit} className="space-y-3">
        <fieldset disabled={busy} className="space-y-3">
          <label htmlFor="admin-reset-password">Новый временный пароль</label>
          <PasswordInput
            id="admin-reset-password"
            type="password"
            autoComplete="new-password"
            minLength={15}
            maxLength={128}
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full"
          />
          <label htmlFor="admin-reset-password-confirmation">
            Повторите пароль
          </label>
          <PasswordInput
            id="admin-reset-password-confirmation"
            type="password"
            autoComplete="new-password"
            minLength={15}
            maxLength={128}
            required
            value={confirmation}
            onChange={(e) => setConfirmation(e.target.value)}
            className="w-full"
          />
          <div className="flex gap-3">
            <Button
              type="submit"
              loading={busy}
              variant="danger"
              className="w-full"
            >
              Сбросить пароль
            </Button>
            <Button type="button" onClick={close} className="w-full">
              Отмена
            </Button>
          </div>
        </fieldset>
      </form>
    </AccessibleDialog>
  );
}
