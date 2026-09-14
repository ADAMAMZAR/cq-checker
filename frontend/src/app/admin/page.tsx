"use client";

import { useState, useEffect, useCallback, Suspense, useMemo } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";
import { IconLoader2, IconShieldLock, IconArrowLeft } from "@tabler/icons-react";
import type { AdminTab } from "@/components/AdminSidebar";
import AdminSidebar from "@/components/AdminSidebar";
import UserManagement from "@/components/UserManagement";
import DatabasePreview from "@/components/DatabasePreview";
import { useAuth } from "@/context/AuthContext";

const STORAGE_KEY = "admin_active_tab";

function AdminPageContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { session, isAuthenticated, loading } = useAuth();

  const userRoles = useMemo(() => session?.roles || [], [session?.roles]);
  const hasAdminConsoleAccess = useMemo(
    () => userRoles.some((r) => ["admin", "gpo_admin", "all"].includes(r)),
    [userRoles]
  );
  const canAccessDatabase = useMemo(
    () => userRoles.some((r) => ["admin", "all"].includes(r)),
    [userRoles]
  );

  const validTabs: AdminTab[] = useMemo(
    () => (canAccessDatabase ? ["users", "database"] : ["users"]),
    [canAccessDatabase]
  );

  const rawParam = searchParams.get("tab");
  const paramTab =
    rawParam && (validTabs as string[]).includes(rawParam) ? (rawParam as AdminTab) : null;

  // Always default to "users" when entering admin page unless explicitly specified in URL
  const getInitialTab = useCallback((): AdminTab => {
    if (paramTab) return paramTab;
    return "users";
  }, [paramTab]);

  const [activeTab, setActiveTab] = useState<AdminTab>(getInitialTab);
  const [visitedTabs, setVisitedTabs] = useState<Set<AdminTab>>(() => new Set([getInitialTab()]));

  // Clear any legacy stored tab on mount so admin console always enters on users
  useEffect(() => {
    if (typeof window !== "undefined") {
      try {
        localStorage.removeItem(STORAGE_KEY);
      } catch {}
    }
  }, []);

  // Auto-correct activeTab if permissions change or URL points to restricted database tab
  useEffect(() => {
    if (!canAccessDatabase && activeTab === "database") {
      setActiveTab("users");
      setVisitedTabs((prev) => new Set(prev).add("users"));
      if (typeof window !== "undefined") {
        const url = new URL(window.location.href);
        url.searchParams.set("tab", "users");
        window.history.replaceState({ tab: "users" }, "", url.toString());
      }
    }
  }, [canAccessDatabase, activeTab]);

  // 1. Initial URL synchronization without triggering a full page reload
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const current = params.get("tab");
    if (current !== activeTab) {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", activeTab);
      window.history.replaceState({ tab: activeTab }, "", url.toString());
    }
  }, [activeTab]);

  // 2. Handle browser Back/Forward navigation smoothly
  useEffect(() => {
    const handlePopState = () => {
      if (typeof window === "undefined") return;
      const params = new URLSearchParams(window.location.search);
      const raw = params.get("tab");
      if (raw && (validTabs as string[]).includes(raw)) {
        const tab = raw as AdminTab;
        setActiveTab(tab);
        setVisitedTabs((prev) => (prev.has(tab) ? prev : new Set(prev).add(tab)));
      } else if (raw === "database" && !canAccessDatabase) {
        setActiveTab("users");
      }
    };

    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [validTabs, canAccessDatabase]);

  // 3. Tab switching: 0ms latency, zero reload, preserves mounted tab instances
  const handleTabChange = useCallback(
    (newTab: AdminTab) => {
      if (newTab === "database" && !canAccessDatabase) {
        return;
      }
      setActiveTab(newTab);
      setVisitedTabs((prev) => (prev.has(newTab) ? prev : new Set(prev).add(newTab)));

      if (typeof window !== "undefined") {
        const url = new URL(window.location.href);
        if (url.searchParams.get("tab") !== newTab) {
          url.searchParams.set("tab", newTab);
          window.history.pushState({ tab: newTab }, "", url.toString());
        }
      }
    },
    [canAccessDatabase]
  );

  // Loading state during auth verification
  if (loading) {
    return (
      <div className="flex-1 flex items-center justify-center p-12 text-[var(--text-tertiary)]">
        <IconLoader2 className="w-5 h-5 animate-spin text-[var(--accent-primary-text)] mr-2" />
        <span className="text-xs font-semibold">Verifying administrator permissions...</span>
      </div>
    );
  }

  // Unauthorized state for non-admin users
  if (!isAuthenticated || !hasAdminConsoleAccess) {
    return (
      <div className="flex-1 flex items-center justify-center p-6">
        <div className="max-w-md w-full rounded-2xl border border-red-500/20 bg-[var(--bg-card-solid)] p-8 shadow-xl text-center space-y-4">
          <div className="w-14 h-14 rounded-2xl bg-red-500/10 border border-red-500/20 flex items-center justify-center text-red-500 mx-auto">
            <IconShieldLock className="w-7 h-7" />
          </div>
          <div className="space-y-1.5">
            <h2 className="text-lg font-bold text-[var(--heading-color)]">Access Denied</h2>
            <p className="text-xs text-[var(--text-secondary)] leading-relaxed">
              You do not have administrator permissions to access this console. This area is reserved for system and GPO administrators.
            </p>
          </div>
          <div className="pt-2">
            <Link
              href="/"
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-[var(--bg-elevated)] border border-[var(--border-subtle)] hover:bg-[var(--bg-elevated-hover)] text-xs font-semibold text-[var(--heading-color)] transition-colors"
            >
              <IconArrowLeft className="w-4 h-4" />
              <span>Back to Main Dashboard</span>
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 flex flex-col md:flex-row w-full p-2 md:p-4 gap-4 md:gap-5">
      {/* Left-Rail Sidebar Navigation */}
      <AdminSidebar
        active={activeTab}
        onChange={handleTabChange}
        canAccessDatabase={canAccessDatabase}
      />

      {/* Main Content Area */}
      <main className="flex-1 flex flex-col min-w-0 bg-[var(--bg-elevated)] border border-[var(--border-subtle)] rounded-2xl p-3 md:p-5 shadow-xs">
        {visitedTabs.has("users") && (
          <div className={activeTab === "users" ? "flex-1 flex flex-col min-w-0 w-full" : "hidden"}>
            <UserManagement />
          </div>
        )}
        {visitedTabs.has("database") && canAccessDatabase && (
          <div className={activeTab === "database" ? "flex-1 flex flex-col min-w-0 w-full" : "hidden"}>
            <DatabasePreview />
          </div>
        )}
        {activeTab === "database" && !canAccessDatabase && (
          <div className="flex-1 flex flex-col items-center justify-center p-8 text-center">
            <div className="w-14 h-14 rounded-2xl bg-amber-500/10 border border-amber-500/20 flex items-center justify-center text-amber-500 mb-4">
              <IconShieldLock className="w-7 h-7" />
            </div>
            <h3 className="text-base font-bold text-[var(--heading-color)] mb-1">Access Restricted</h3>
            <p className="text-xs text-[var(--text-secondary)] max-w-sm">
              The Database Browser is restricted to System Administrators only. GPO Admins are authorized for User Management only.
            </p>
            <button
              type="button"
              onClick={() => handleTabChange("users")}
              className="mt-4 px-4 py-2 text-xs font-semibold rounded-xl bg-[var(--accent-primary)] text-white hover:opacity-90 transition-opacity cursor-pointer shadow-sm"
            >
              Go to User Management
            </button>
          </div>
        )}
      </main>
    </div>
  );
}

export default function AdminPage() {
  return (
    <Suspense
      fallback={
        <div className="flex-1 flex items-center justify-center p-12 text-[var(--text-tertiary)]">
          Loading Admin Panel...
        </div>
      }
    >
      <AdminPageContent />
    </Suspense>
  );
}
