"use client";

import React, { createContext, useContext } from "react";

export interface UserSession {
  id: string;
  email: string;
  display_name: string;
  roles: string[];
  is_active?: boolean;
  last_login_at?: string | null;
}

interface AuthContextType {
  session: UserSession | null;
  isAuthenticated: boolean;
  loading: boolean;
  refreshAuth: () => Promise<void>;
}

const DEFAULT_SESSION: UserSession = {
  id: "local-user",
  email: "",
  display_name: "Portal User",
  roles: ["admin"],
  is_active: true,
};

const AuthContext = createContext<AuthContextType>({
  session: DEFAULT_SESSION,
  isAuthenticated: true,
  loading: false,
  refreshAuth: async () => {},
});

export const UNAUTHORIZED_EVENT = "gpo-unauthorized-session-event";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  return (
    <AuthContext.Provider
      value={{
        session: DEFAULT_SESSION,
        isAuthenticated: true,
        loading: false,
        refreshAuth: async () => {},
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
