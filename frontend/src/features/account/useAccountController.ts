import { useParams } from "react-router";
import React, { useEffect, useRef, useState } from "react";
import { useAuth } from "../../context/AuthContext";
import { useFeedback } from "../../components/ui/Feedback";
import { api } from "../../api/client";
import { errorMessage } from "../../utils/error";
import type { SessionInfo, TOTPSetupResponse } from "../../types/api";
import {
  formatPasskeyFallbackName,
  prepareCreationOptions,
  serializeCreationResponse,
  suggestPasskeyName,
} from "../../utils/webauthn";
import { usePasswordChange } from "./usePasswordChange";

export function useAccountController() {
  const { section = "profile" } = useParams();
  const {
    user, capabilities, refreshUser, markPasswordOutcomeUncertain,
    checkSessionStatus, forgetRevokedSession,
  } = useAuth();

  const { confirm, notify } = useFeedback();
  const passwordOperation = usePasswordChange(`${user?.id ?? ""}:${section}:${capabilities?.passkey_enabled ?? ""}`);
  const [pageError, setPageError] = useState("");
  // Состояние смены пароля
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordSuccess, setPasswordSuccess] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordLoading, setPasswordLoading] = useState(false);
  const [passwordOutcomeUnknown, setPasswordOutcomeUnknown] = useState(false);
  const [recoveryStatus, setPasswordCheck] = useState<"unchecked" | "active" | "unavailable">("unchecked");
  const [passwordChecking, setPasswordChecking] = useState(false);
  const passwordCheckBusy = useRef(false);
  const [showPasswordModal, setShowPasswordModal] = useState(false);
  const passwordTriggerRef = useRef<HTMLButtonElement>(null);
  const currentPasswordRef = useRef<HTMLInputElement>(null);

  const closePasswordModal = () => {
    if (!passwordOperation.cancel()) return;
    setShowPasswordModal(false);
    setPasswordError(null);
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    window.setTimeout(() => passwordTriggerRef.current?.focus(), 0);
  };

  useEffect(() => {
    if (showPasswordModal) setPasswordError(null);
  }, [showPasswordModal]);
  useEffect(() => {
    setPasswordOutcomeUnknown(false);
    setPasswordCheck("unchecked");
  }, [user?.id]);

  // Состояние сессий
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [sessionError, setSessionError] = useState<string | null>(null);

  // Состояние Passkeys (G4-PASSKEY)
  const [passkeys, setPasskeys] = useState<
    Array<{ id: string; name: string; sign_count: number }>
  >([]);
  const [passkeyName, setPasskeyName] = useState("");
  const [passkeyLoading, setPasskeyLoading] = useState(false);
  const [passkeySuccess, setPasskeySuccess] = useState<string | null>(null);
  const [passkeyError, setPasskeyError] = useState<string | null>(null);
  const [passkeyWarning, setPasskeyWarning] = useState<string | null>(null);
  const [passkeyNamingOpen, setPasskeyNamingOpen] = useState(false);
  const [passkeyNoNameConfirmOpen, setPasskeyNoNameConfirmOpen] = useState(false);
  const [passkeysReadState, setPasskeysReadState] = useState<
    "idle" | "loading" | "ready" | "error"
  >("idle");
  // Незавершённая регистрация хранится только в памяти компонента.
  const pendingPasskeyRef = useRef<object | null>(null);
  const passkeyBusyRef = useRef(false);
  const passkeyNameRef = useRef<HTMLInputElement>(null);
  const passkeyReturnRef = useRef<HTMLButtonElement>(null);

  // Состояние TOTP (SEC-FLAG-01)
  const [totpSetupData, setTotpSetupData] = useState<TOTPSetupResponse | null>(
    null,
  );
  const [totpCode, setTotpCode] = useState("");
  const [totpLoading, setTotpLoading] = useState(false);
  const [totpSuccess, setTotpSuccess] = useState<string | null>(null);
  const [totpError, setTotpError] = useState<string | null>(null);
  const [totpCopyMessage, setTotpCopyMessage] = useState<string | null>(null);

  // Состояние Recovery Codes (SEC-FLAG-02)
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [recoveryLoading, setRecoveryLoading] = useState(false);
  const [recoverySuccess, setRecoverySuccess] = useState<string | null>(null);
  const [recoveryError, setRecoveryError] = useState<string | null>(null);

  // Состояние Email Verification (SEC-FLAG-07)
  const [emailToken, setEmailToken] = useState("");
  const [emailLoading, setEmailLoading] = useState(false);
  const [emailSuccess, setEmailSuccess] = useState<string | null>(null);
  const [emailError, setEmailError] = useState<string | null>(null);

  const handleSetupTotp = async () => {
    setTotpLoading(true);
    setTotpError(null);
    setTotpSuccess(null);
    setTotpCopyMessage(null);
    try {
      const data = await api.setupTotp();
      setTotpSetupData(data);
    } catch (err: unknown) {
      setTotpError(errorMessage(err, "Не удалось настроить TOTP"));
    } finally {
      setTotpLoading(false);
    }
  };

  const handleCopyTotpSecret = async () => {
    if (!totpSetupData) return;
    try {
      await navigator.clipboard.writeText(totpSetupData.secret);
      setTotpCopyMessage("Ключ скопирован");
    } catch {
      setTotpCopyMessage(
        "Не удалось скопировать ключ. Выделите его и скопируйте вручную.",
      );
    }
  };

  const handleConfirmTotp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!totpCode.trim()) return;
    setTotpLoading(true);
    setTotpError(null);
    try {
      const res = await api.confirmTotp(totpCode.trim());
      setTotpSuccess(res.message || "TOTP успешно активирован");
      setTotpSetupData(null);
      setTotpCode("");
      setTotpCopyMessage(null);
      await refreshUser();
    } catch (err: unknown) {
      setTotpError(errorMessage(err, "Неверный код TOTP"));
    } finally {
      setTotpLoading(false);
    }
  };

  const handleDeleteTotp = async () => {
    if (
      !(await confirm(
        "Вы уверены, что хотите отключить TOTP? Связанные резервные коды также будут отозваны.",
      ))
    )
      return;
    setTotpLoading(true);
    setTotpError(null);
    try {
      const res = await api.deleteTotp();
      setTotpSuccess(res.message || "TOTP успешно отключен");
      setTotpSetupData(null);
      setRecoveryCodes(null);
      await refreshUser();
    } catch (err: unknown) {
      setTotpError(errorMessage(err, "Ошибка при отключении TOTP"));
    } finally {
      setTotpLoading(false);
    }
  };

  const handleGenerateRecoveryCodes = async () => {
    setRecoveryLoading(true);
    setRecoveryError(null);
    setRecoverySuccess(null);
    try {
      const data = await api.generateRecoveryCodes();
      setRecoveryCodes(data.recovery_codes);
      setRecoverySuccess(
        "Резервные коды успешно сформированы. Сохраните их в безопасном месте!",
      );
    } catch (err: unknown) {
      setRecoveryError(errorMessage(err, "Ошибка генерации резервных кодов"));
    } finally {
      setRecoveryLoading(false);
    }
  };

  const handleRequestEmailVerification = async () => {
    setEmailLoading(true);
    setEmailError(null);
    setEmailSuccess(null);
    try {
      const res = await api.requestEmailVerification();
      setEmailSuccess(res.message || "Письмо с подтверждением отправлено");
    } catch (err: unknown) {
      setEmailError(errorMessage(err, "Ошибка отправки подтверждения"));
    } finally {
      setEmailLoading(false);
    }
  };

  const handleConfirmEmailVerification = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!user || !emailToken.trim()) return;
    setEmailLoading(true);
    setEmailError(null);
    setEmailSuccess(null);
    try {
      const res = await api.confirmEmailCode(user.email, emailToken.trim());
      setEmailSuccess(res.message || "Email успешно подтвержден!");
      setEmailToken("");
      await refreshUser();
    } catch (err: unknown) {
      setEmailError(
        errorMessage(err, "Неверный или просроченный код подтверждения"),
      );
    } finally {
      setEmailLoading(false);
    }
  };

  const fetchSessions = async () => {
    setSessionError(null);
    setSessionsLoading(true);
    try {
      const data = await api.getSessions();
      setSessions(data);
    } catch (err: unknown) {
      setSessionError(errorMessage(err, "Не удалось загрузить список сессий"));
    } finally {
      setSessionsLoading(false);
    }
  };

  const fetchPasskeys = async () => {
    if (!capabilities?.passkey_enabled) return;
    setPasskeysReadState("loading");
    try {
      const data = await api.getPasskeyCredentials();
      setPasskeys(data);
      setPasskeysReadState("ready");
    } catch {
      setPasskeysReadState("error");
    }
  };

  useEffect(() => {
    if (section === "sessions") void fetchSessions();
    if (section === "security") void fetchPasskeys();
    setTotpSetupData(null);
    setRecoveryCodes(null);
    setTotpCode("");
    setEmailToken("");
    setShowPasswordModal(false);
    setPasswordError(null);
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setPasskeyNamingOpen(false);
    setPasskeyNoNameConfirmOpen(false);
    setPasskeyName("");
    pendingPasskeyRef.current = null;
  }, [section, capabilities?.passkey_enabled, user?.id]);

  const handleStartPasskeyRegistration = async () => {
    if (passkeyBusyRef.current) return;
    passkeyBusyRef.current = true;
    setPasskeyLoading(true);
    setPasskeyError(null);
    setPasskeyWarning(null);
    setPasskeySuccess(null);
    let credentialCreated = false;
    try {
      const serverOptions = await api.getPasskeyRegistrationOptions();
      const creationOptions = prepareCreationOptions(serverOptions);
      const credential = await navigator.credentials.create(creationOptions);
      if (!credential) {
        throw new Error("Аутентификатор не вернул учётные данные");
      }
      credentialCreated = true;
      const publicKeyCredential = credential as PublicKeyCredential;
      pendingPasskeyRef.current = serializeCreationResponse(publicKeyCredential);
      setPasskeyName(suggestPasskeyName(publicKeyCredential));
      setPasskeyNamingOpen(true);
    } catch (err: unknown) {
      if (
        err instanceof DOMException &&
        (err.name === "NotAllowedError" || err.name === "AbortError")
      ) {
        setPasskeyError("Создание ключа доступа отменено или не разрешено браузером.");
      } else {
        setPasskeyError(
          errorMessage(err, "Не удалось создать ключ доступа"),
        );
      }
      if (credentialCreated) {
        setPasskeyWarning(
          "Ключ мог остаться в менеджере паролей или на устройстве, но сервер его не подтвердил. Удалите неиспользуемый ключ вручную или повторите регистрацию.",
        );
      }
    } finally {
      passkeyBusyRef.current = false;
      setPasskeyLoading(false);
    }
  };

  const verifyPendingPasskey = async (name: string) => {
    const credential = pendingPasskeyRef.current;
    if (!credential || passkeyBusyRef.current) return;
    passkeyBusyRef.current = true;
    setPasskeyLoading(true);
    setPasskeyError(null);
    setPasskeyWarning(null);
    setPasskeySuccess(null);
    try {
      const res = await api.verifyPasskeyRegistration(credential, name);
      pendingPasskeyRef.current = null;
      setPasskeyNamingOpen(false);
      setPasskeyNoNameConfirmOpen(false);
      setPasskeyName("");
      setPasskeySuccess(res.message || "Passkey успешно зарегистрирован");
      await Promise.all([fetchPasskeys(), refreshUser()]);
    } catch (err: unknown) {
      pendingPasskeyRef.current = null;
      setPasskeyNamingOpen(false);
      setPasskeyNoNameConfirmOpen(false);
      setPasskeyName("");
      setPasskeyError(errorMessage(err, "Ошибка при регистрации Passkey"));
      setPasskeyWarning(
        "Ключ мог остаться в менеджере паролей или на устройстве, но сервер его не подтвердил. Удалите неиспользуемый ключ вручную или повторите регистрацию.",
      );
    } finally {
      passkeyBusyRef.current = false;
      setPasskeyLoading(false);
    }
  };

  const handlePasskeyNameSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (passkeyLoading || passkeyBusyRef.current) return;
    const name = passkeyName.trim();
    if (!name) {
      setPasskeyNamingOpen(false);
      setPasskeyNoNameConfirmOpen(true);
      return;
    }
    await verifyPendingPasskey(name);
  };

  const handleReturnToPasskeyName = () => {
    if (passkeyLoading) return;
    setPasskeyNoNameConfirmOpen(false);
    setPasskeyNamingOpen(true);
  };

  const handleConfirmEmptyPasskeyName = async () => {
    if (passkeyLoading || passkeyBusyRef.current) return;
    const name = formatPasskeyFallbackName(new Date());
    setPasskeyName(name);
    await verifyPendingPasskey(name);
  };

  const handleCancelPasskeyNaming = () => {
    if (passkeyLoading) return;
    const hadPendingCredential = pendingPasskeyRef.current !== null;
    pendingPasskeyRef.current = null;
    setPasskeyNamingOpen(false);
    setPasskeyNoNameConfirmOpen(false);
    setPasskeyName("");
    if (hadPendingCredential) {
      setPasskeyWarning(
        "Регистрация ключа доступа не завершена. Ключ мог остаться в менеджере паролей или на устройстве и не используется в ALXPRGS SSO.",
      );
    }
  };

  const handleDeletePasskey = async (id: string) => {
    const key = passkeys.find((item) => item.id === id);
    if (
      !(await confirm(
        `Удалить ключ доступа «${key?.name || "Ключ доступа"}»? Вход с ним станет недоступен.`,
      ))
    )
      return;
    setPasskeyLoading(true);
    setPasskeyError(null);
    setPasskeySuccess(null);
    try {
      await api.deletePasskeyCredential(id);
      setPasskeySuccess("Passkey успешно удален");
      await Promise.all([fetchPasskeys(), refreshUser()]);
    } catch (err: unknown) {
      setPasskeyError(errorMessage(err, "Ошибка при удалении Passkey"));
    } finally {
      setPasskeyLoading(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (passwordOperation.running() || passwordOutcomeUnknown) return;
    setPasswordError(null);
    setPasswordSuccess(null);

    if (newPassword !== confirmPassword) {
      setPasswordError("Новые пароли не совпадают");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      return;
    }
    if (newPassword.length < 15) {
      setPasswordError("Пароль должен содержать минимум 15 символов");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      return;
    }

    setPasswordLoading(true);
    const hadAssurance = Boolean(user?.mfa_verified);
    const result = passwordOperation.run(currentPassword, newPassword);
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    try {
      const res = await result;
      api.clearSessionReadGrant();
      setSessions([]);
      await refreshUser({ resetAssuranceFor: user?.id });
      setPasswordSuccess(
        hadAssurance
          ? "Пароль изменён. Текущая сессия сохранена, подтверждение второго фактора сброшено — для действий администратора подтвердите фактор заново."
          : res.message || "Пароль успешно обновлён",
      );
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setShowPasswordModal(false);
      window.setTimeout(() => passwordTriggerRef.current?.focus(), 0);
    } catch (err: unknown) {
      if (err instanceof Error && err.name === "PasswordChangeOutcomeUnknown") {
        // The server may have committed and revoked assurance/other sessions.
        // Do not leave a stale privileged UI or cached read grant in place.
        api.clearSessionReadGrant();
        setSessions([]);
        markPasswordOutcomeUncertain(user?.id);
        setPasswordOutcomeUnknown(true);
        setPasswordCheck("unchecked");
      }
      setPasswordError(errorMessage(err, "Ошибка смены пароля"));
    } finally {
      setPasswordLoading(false);
    }
  };

  const checkPasswordOutcome = async () => {
    if (!passwordOutcomeUnknown || passwordCheckBusy.current) return;
    passwordCheckBusy.current = true;
    setPasswordChecking(true);
    try {
      const verdict = await checkSessionStatus();
      if (verdict === "revoked") {
        forgetRevokedSession();
        setShowPasswordModal(false);
      } else {
        setPasswordCheck(verdict === "active" ? "active" : "unavailable");
      }
    } finally {
      passwordCheckBusy.current = false;
      setPasswordChecking(false);
    }
  };

  const beginFreshPasswordChange = () => {
    if (!passwordOutcomeUnknown || recoveryStatus !== "active" || passwordCheckBusy.current) return;
    // An active ordinary session does not establish whether the change
    // committed. A deliberate new operation must ask for fresh credentials
    // and a new action-bound authorization; never replay an old request.
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setPasswordError(null);
    setPasswordOutcomeUnknown(false);
    setPasswordCheck("unchecked");
  };

  const handleRevokeSession = async (sessionId: string) => {
    try {
      await api.revokeSession(sessionId);
      await fetchSessions();
    } catch (err: unknown) {
      setPageError(errorMessage(err, "Не удалось завершить сессию"));
    }
  };

  const handleRevokeOtherSessions = async () => {
    if (
      !(await confirm(
        "Вы уверены, что хотите завершить все остальные активные сессии?",
      ))
    )
      return;
    try {
      const res = await api.revokeOtherSessions();
      notify(`Отозвано сессий: ${res.revoked_count}`);
      await fetchSessions();
    } catch (err: unknown) {
      setPageError(errorMessage(err, "Не удалось отозвать сессии"));
    }
  };

  return {
    user,
    capabilities,
    pageError,
    currentPassword,
    setCurrentPassword,
    newPassword,
    setNewPassword,
    confirmPassword,
    setConfirmPassword,
    passwordSuccess,
    setPasswordSuccess,
    passwordError,
    passwordLoading,
    passwordChallenge: passwordOperation.challenge,
    passwordCancellable: passwordOperation.cancellable,
    passwordOutcomeUnknown,
    passwordCheck: recoveryStatus,
    passwordChecking,
    checkPasswordOutcome,
    beginFreshPasswordChange,
    showPasswordModal,
    setShowPasswordModal,
    passwordTriggerRef,
    currentPasswordRef,
    closePasswordModal,
    sessions,
    sessionsLoading,
    sessionError,
    passkeys,
    passkeyName,
    setPasskeyName,
    passkeyLoading,
    passkeySuccess,
    passkeyError,
    passkeyWarning,
    passkeyNamingOpen,
    passkeyNoNameConfirmOpen,
    passkeyNameRef,
    passkeyReturnRef,
    passkeysReadState,
    fetchPasskeys,
    totpSetupData,
    setTotpSetupData,
    totpCode,
    setTotpCode,
    totpLoading,
    totpSuccess,
    totpError,
    totpCopyMessage,
    recoveryCodes,
    recoveryLoading,
    recoverySuccess,
    recoveryError,
    emailToken,
    setEmailToken,
    emailLoading,
    emailSuccess,
    emailError,
    handleSetupTotp,
    handleCopyTotpSecret,
    handleConfirmTotp,
    handleDeleteTotp,
    handleGenerateRecoveryCodes,
    handleRequestEmailVerification,
    handleConfirmEmailVerification,
    handleStartPasskeyRegistration,
    handlePasskeyNameSubmit,
    handleReturnToPasskeyName,
    handleConfirmEmptyPasskeyName,
    handleCancelPasskeyNaming,
    handleDeletePasskey,
    handleChangePassword,
    handleRevokeSession,
    handleRevokeOtherSessions,
  };
}
