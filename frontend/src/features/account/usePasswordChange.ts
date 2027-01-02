import { useEffect, useRef, useState } from "react";
import { api, type SecurityAuthorization } from "../../api/client";

interface FactorChallenge {
  readonly proof: SecurityAuthorization;
  readonly signal: AbortSignal;
  complete: (proof: SecurityAuthorization) => void;
  refuse: (error: Error) => void;
}

// The password remains in the active API request closure, not the hook,
// generic dialog, storage or queue. Only the incomplete factor challenge is
// exposed to the form. Cancellation/refusal/expiry always ends that operation.
export function usePasswordChange(scope: string | undefined) {
  const active = useRef<{
    controller: AbortController;
    committing: boolean;
  } | null>(null);
  const [phase, setPhase] = useState<"idle" | "authorizing" | "committing">(
    "idle",
  );
  const [challenge, setChallenge] = useState<FactorChallenge | null>(null);

  function cancel(): boolean {
    if (!active.current) return true;
    if (active.current.committing) return false;
    active.current.controller.abort();
    return true;
  }

  useEffect(
    () => () => {
      const operation = active.current;
      if (operation && !operation.committing) operation.controller.abort();
    },
    [scope],
  );

  async function run(current: string, next: string) {
    if (active.current) throw new Error("Подтверждение уже выполняется");
    const controller = new AbortController();
    const operation = { controller, committing: false };
    active.current = operation;
    setPhase("authorizing");
    try {
      return await api.changePassword(current, next, {
        signal: controller.signal,
        onCommitStart: () => {
          operation.committing = true;
          setPhase("committing");
        },
        confirmFactor: (proof, signal) =>
          new Promise<SecurityAuthorization>((resolve, reject) => {
            const expires = Date.parse(proof.expires_at ?? "");
            if (
              signal.aborted ||
              !Number.isFinite(expires) ||
              expires <= Date.now()
            ) {
              reject(
                new Error("Подтверждение истекло. Повторите смену пароля."),
              );
              return;
            }
            if (
              !Array.isArray(proof.methods) ||
              proof.methods.length === 0 ||
              proof.methods.some(
                (method) =>
                  !["totp", "passkey", "recovery_code"].includes(method),
              )
            ) {
              reject(
                new Error(
                  "Сервер не подтвердил доступный второй фактор. Повторите смену пароля.",
                ),
              );
              return;
            }

            let settled = false;
            function settle(result?: SecurityAuthorization, error?: Error) {
              if (settled) return;
              settled = true;
              window.clearTimeout(timer);
              signal.removeEventListener("abort", cancelled);
              setChallenge(null);
              if (result) resolve(result);
              else reject(error ?? new Error("Операция отменена"));
            }
            const cancelled = () =>
              settle(undefined, new Error("Операция отменена"));
            const timer = window.setTimeout(
              () =>
                settle(
                  undefined,
                  new Error("Подтверждение истекло. Повторите смену пароля."),
                ),
              Math.min(expires - Date.now(), 300_000),
            );
            signal.addEventListener("abort", cancelled, { once: true });
            setChallenge({
              proof,
              signal,
              complete: (result) => settle(result),
              refuse: (error) => settle(undefined, error),
            });
          }),
      });
    } finally {
      controller.abort();
      if (active.current === operation) {
        active.current = null;
        setPhase("idle");
      }
    }
  }

  return {
    run,
    challenge,
    cancel,
    cancellable: phase === "authorizing",
    running: () => active.current !== null,
  };
}
