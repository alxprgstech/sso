import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, type SecurityAuthorization } from "../api/client";
import { preferredFactor } from "../utils/security";
import {
  prepareRequestOptions,
  serializeRequestResponse,
} from "../utils/webauthn";
import { Alert, Button, Field, Input, Select } from "./ui/controls";

interface Props {
  proof: SecurityAuthorization;
  signal: AbortSignal;
  complete: (proof: SecurityAuthorization) => void;
  refuse: (error: Error) => void;
}

export function PasswordChangeFactor({
  proof,
  signal,
  complete,
  refuse,
}: Props) {
  const [method, setMethod] = useState(preferredFactor(proof.methods));
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [retryAfter, setRetryAfter] = useState(0);
  const [error, setError] = useState("");
  const submitting = useRef(false);
  const first = useRef<HTMLFormElement>(null);
  useEffect(() => {
    first.current?.querySelector("select")?.focus();
  }, []);
  useEffect(() => {
    if (retryAfter <= 0) return;
    const timer = window.setTimeout(
      () => setRetryAfter((value) => Math.max(0, value - 1)),
      1000,
    );
    return () => window.clearTimeout(timer);
  }, [retryAfter]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (
      submitting.current ||
      signal.aborted ||
      !proof.methods?.includes(method) ||
      (method === "totp" && retryAfter > 0)
    )
      return;
    submitting.current = true;
    setBusy(true);
    setError("");
    const entered = code;
    setCode("");
    try {
      let credential: object | undefined;
      if (method === "passkey") {
        if (!proof.passkey_options)
          throw new Error("Нет запроса подтверждения Passkey");
        const assertion = await navigator.credentials.get({
          ...prepareRequestOptions(proof.passkey_options),
          signal,
        });
        if (!assertion) throw new Error("Passkey не подтвердил запрос");
        credential = serializeRequestResponse(assertion);
      }
      if (signal.aborted) return;
      const result = await api.confirmReauthentication(
        proof.authorization,
        method,
        method === "passkey" ? undefined : entered,
        credential,
        signal,
      );
      if (!signal.aborted) complete(result);
    } catch (caught) {
      if (!signal.aborted) {
        if (caught instanceof ApiError && caught.code === "totp_code_reused") {
          // A spent time step does not invalidate the server-side challenge.
          // Permit the next code without asking for the password yet again.
          setRetryAfter(caught.retryAfter ?? 0);
          setError(caught.message);
        } else if (
          caught instanceof ApiError &&
          caught.code === "reauthentication_required"
        ) {
          refuse(
            new Error(
              "Второй фактор не подтверждён или подтверждение истекло. Повторите смену пароля.",
            ),
          );
        } else {
          refuse(
            caught instanceof Error
              ? caught
              : new Error("Подтверждение не удалось"),
          );
        }
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <form ref={first} onSubmit={submit} className="mt-4 space-y-4">
      <p className="text-secondary" role="status">
        Текущий пароль подтверждён. Для смены пароля подтвердите настроенный
        второй фактор.
      </p>
      <Field id="password-change-factor-method" label="Второй фактор">
        <Select
          id="password-change-factor-method"
          value={method}
          disabled={busy}
          onChange={(event) => {
            setMethod(event.target.value);
            setCode("");
          }}
        >
          {proof.methods?.map((item) => (
            <option key={item} value={item}>
              {item === "totp"
                ? "Код аутентификатора"
                : item === "recovery_code"
                  ? "Резервный код"
                  : "Passkey"}
            </option>
          ))}
        </Select>
      </Field>
      {method !== "passkey" && (
        <Field id="password-change-factor-code" label="Код подтверждения">
          <Input
            id="password-change-factor-code"
            autoComplete="one-time-code"
            required
            maxLength={128}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            disabled={busy}
          />
        </Field>
      )}
      {method === "totp" && (
        <p className="text-xs text-secondary">
          Если код уже использовался, дождитесь следующего кода из
          приложения-аутентификатора.
        </p>
      )}
      {retryAfter > 0 && method === "totp" && (
        <p className="text-sm text-warning" role="status">
          Следующий код будет принят через {retryAfter} с.
        </p>
      )}
      {error && <Alert>{error}</Alert>}
      <div className="flex flex-wrap justify-end gap-3">
        <Button
          type="button"
          onClick={() => refuse(new Error("Операция отменена"))}
        >
          Отмена
        </Button>
        <Button
          type="submit"
          variant="primary"
          loading={busy}
          disabled={
            !proof.methods?.includes(method) ||
            (method === "totp" && retryAfter > 0)
          }
        >
          Подтвердить
        </Button>
      </div>
    </form>
  );
}
