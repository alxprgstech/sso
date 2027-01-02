import React, { createContext, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { Capabilities, LoginResponse, UserProfile } from "../types/api";

type SessionRefreshResult = "active" | "revoked" | "unavailable" | "superseded";

interface AuthContextType {
  user: UserProfile | null;
  capabilities: Capabilities | null;
  isLoading: boolean;
  sessionError: string | null;
  sessionRetrying: boolean;
  login: (username: string, password: string) => Promise<LoginResponse>;
  logout: () => Promise<void>;
  forgetRevokedSession: () => void;
  markPasswordOutcomeUncertain: (ownerId: string | undefined) => void;
  refreshUser: (options?: { resetAssuranceFor?: string }) => Promise<void>;
  checkSessionStatus: () => Promise<SessionRefreshResult>;
  refreshCapabilities: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

function errorStatus(error: unknown): number | null {
  if (typeof error !== "object" || error === null || !("status" in error)) {
    return null;
  }
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" && Number.isFinite(status) ? status : null;
}

function sessionFailureMessage(error: unknown): string {
  const status = errorStatus(error);
  if (status === null) {
    return "Не удалось связаться с сервером. Проверьте подключение и повторите попытку.";
  }
  if (status === 403) {
    return "Доступ к данным сессии ограничен (403). Повторите попытку или войдите снова.";
  }
  if (status >= 500) {
    return `Сервис временно недоступен (${status}). Сессия сохранена; повторите попытку позже.`;
  }
  return `Не удалось обновить данные сессии (${status}). Повторите попытку.`;
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [sessionRetrying, setSessionRetrying] = useState<boolean>(false);

  // Only the most recent profile read in the current login/logout generation may publish.
  const profileVersion = useRef(0);
  const currentUserId = useRef(user?.id);
  currentUserId.current = user?.id;

  const refreshCapabilities = async () => {
    try {
      const caps = await api.getCapabilities();
      setCapabilities(caps);
    } catch {
      console.error("Не удалось получить возможности сервера");
    }
  };

  function resetLocalAssurance(owner: string | undefined) {
    if (!owner) return;
    setUser((previous) =>
      previous?.id === owner
        ? {
            ...previous,
            mfa_verified: false,
            mfa_method: null,
            admin_mfa_required:
              previous.admin_mfa_required ||
              (capabilities?.admin_mfa_required !== false &&
                (previous.is_superuser || previous.roles.includes("admin"))),
          }
        : previous,
    );
  }

  const markPasswordOutcomeUncertain = (ownerId: string | undefined) => {
    if (!ownerId || currentUserId.current !== ownerId) return;
    // A lost mutation response may conceal a successful assurance revocation.
    // Invalidate pre-mutation /me reads and never restore unobserved MFA.
    ++profileVersion.current;
    setSessionRetrying(false);
    resetLocalAssurance(ownerId);
  };

  const refreshProfile = async (options?: { resetAssuranceFor?: string }): Promise<SessionRefreshResult> => {
    const version = ++profileVersion.current;
    // Successful password change already revoked assurance; keep the known
    // fact even if /me is temporarily unavailable (#48/#58).
    resetLocalAssurance(options?.resetAssuranceFor);
    setSessionRetrying(true);
    try {
      const me = await api.getMe();
      if (version !== profileVersion.current) return "superseded";
      setUser(me);
      setSessionError(null);
      return "active";
    } catch (error: unknown) {
      if (version !== profileVersion.current) return "superseded";
      if (errorStatus(error) === 401) {
        setUser(null);
        setSessionError(null);
        return "revoked";
      } else {
        // Keep the known user on 5xx/network/403; only an explicit 401 proves
        // the server session is invalid. Never log response bodies or tokens.
        setSessionError(sessionFailureMessage(error));
        return "unavailable";
      }
    } finally {
      if (version === profileVersion.current) setSessionRetrying(false);
    }
  };

  // Existing callers refresh the profile without depending on a return value.
  // Only uncertain-operation recovery needs the explicit read-only verdict.
  const refreshUser = async (options?: { resetAssuranceFor?: string }) => {
    await refreshProfile(options);
  };
  const checkSessionStatus = () => refreshProfile();

  useEffect(() => {
    const init = async () => {
      setIsLoading(true);
      await Promise.all([refreshCapabilities(), refreshUser()]);
      setIsLoading(false);
    };

    init();
  }, []);

  const login = async (
    username: string,
    password: string,
  ): Promise<LoginResponse> => {
    const res = await api.login(username, password);
    if ("user" in res) {
      // Render the authenticated shell immediately; a transient /me failure
      // must not turn a successful login into a false logout.
      setUser(res.user);
      setSessionError(null);
      await refreshUser();
    }
    return res;
  };

  const forgetRevokedSession = () => {
    // Used only after the server confirms a password change revoked the
    // restricted session. A failed /me probe must not retain that session.
    api.setCsrfToken(null);
    ++profileVersion.current;
    setSessionRetrying(false);
    setUser(null);
    setSessionError(null);
  };

  const logout = async () => {
    await api.logout();
    ++profileVersion.current;
    setSessionRetrying(false);
    setUser(null);
    setSessionError(null);
    await refreshCapabilities();
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        capabilities,
        isLoading,
        sessionError,
        sessionRetrying,
        login,
        logout,
        forgetRevokedSession,
        markPasswordOutcomeUncertain,
        refreshUser,
        checkSessionStatus,
        refreshCapabilities,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth должен использоваться внутри AuthProvider");
  }
  return context;
};
