import React, { createContext, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { Capabilities, LoginResponse, UserProfile } from "../types/api";

interface AuthContextType {
  user: UserProfile | null;
  capabilities: Capabilities | null;
  isLoading: boolean;
  sessionError: string | null;
  sessionRetrying: boolean;
  login: (username: string, password: string) => Promise<LoginResponse>;
  logout: () => Promise<void>;
  refreshUser: (options?: { resetAssuranceFor?: string }) => Promise<void>;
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

  const refreshCapabilities = async () => {
    try {
      const caps = await api.getCapabilities();
      setCapabilities(caps);
    } catch {
      console.error("Не удалось получить возможности сервера");
    }
  };

  const refreshUser = async (options?: { resetAssuranceFor?: string }) => {
    const version = ++profileVersion.current;
    const owner = options?.resetAssuranceFor;
    if (owner) {
      // A successful password change already revoked this session's assurance.
      // Keep that known fact even if /me is temporarily unavailable (#48/#58).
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
    setSessionRetrying(true);
    try {
      const me = await api.getMe();
      if (version !== profileVersion.current) return;
      setUser(me);
      setSessionError(null);
    } catch (error: unknown) {
      if (version !== profileVersion.current) return;
      if (errorStatus(error) === 401) {
        setUser(null);
        setSessionError(null);
      } else {
        // Keep the known user on 5xx/network/403; only an explicit 401 proves
        // the server session is invalid. Never log response bodies or tokens.
        setSessionError(sessionFailureMessage(error));
      }
    } finally {
      if (version === profileVersion.current) setSessionRetrying(false);
    }
  };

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
        refreshUser,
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
