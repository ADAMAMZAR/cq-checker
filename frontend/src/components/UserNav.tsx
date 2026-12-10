"use client";

import { useEffect, useState, useRef } from "react";
import { useRouter } from "next/navigation";
import {
  IconChevronDown,
  IconSettings,
  IconWorld,
  IconSun,
  IconMoon,
  IconX,
  IconCheck,
} from "@tabler/icons-react";
import {
  SUPPORTED_LOCALES,
  SupportedLocale,
  getStoredLocale,
  setStoredLocale,
  LANGUAGE_CHANGED_EVENT,
} from "@/lib/i18nStore";
import { useTheme } from "./ThemeProvider";
import { useAuth } from "@/context/AuthContext";

export default function UserNav() {
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const { session } = useAuth();

  const [isDropdownOpen, setIsDropdownOpen] = useState<boolean>(false);
  const [showLanguageModal, setShowLanguageModal] = useState<boolean>(false);
  const [showThemeModal, setShowThemeModal] = useState<boolean>(false);

  const [activeLocale, setActiveLocale] = useState<SupportedLocale>(getStoredLocale());

  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleLocaleChanged = (e: Event) => {
      const customEv = e as CustomEvent;
      if (customEv.detail?.locale) {
        setActiveLocale(customEv.detail.locale);
      }
    };

    window.addEventListener(LANGUAGE_CHANGED_EVENT, handleLocaleChanged);
    return () => {
      window.removeEventListener(LANGUAGE_CHANGED_EVENT, handleLocaleChanged);
    };
  }, []);

  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (dropdownRef.current && !dropdownRef.current.contains(event.target as Node)) {
        setIsDropdownOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  const isAdmin = session?.roles?.some((r) => ["admin", "gpo_admin", "all"].includes(r)) ?? true;

  const currentLocaleObj =
    SUPPORTED_LOCALES.find((l) => l.code === activeLocale) || SUPPORTED_LOCALES[0];

  const handleSelectLocale = (code: SupportedLocale) => {
    setStoredLocale(code);
    setActiveLocale(code);
    setShowLanguageModal(false);
  };

  const handleSelectTheme = (newTheme: "dark" | "light") => {
    setTheme(newTheme);
    setShowThemeModal(false);
  };

  return (
    <div className="relative inline-block text-left" ref={dropdownRef}>
      {/* Profile Trigger Pill */}
      <button
        type="button"
        onClick={() => setIsDropdownOpen(!isDropdownOpen)}
        className="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border border-[var(--border-visible)] bg-[var(--bg-card-solid)] hover:bg-[var(--bg-surface)] text-[var(--heading-color)] text-xs font-medium transition-colors cursor-pointer"
        aria-expanded={isDropdownOpen}
      >
        <span className="truncate max-w-[140px] sm:max-w-[180px]">
          {session?.display_name || "Portal User"}
        </span>
        <IconChevronDown
          className={`w-3.5 h-3.5 text-[var(--text-secondary)] transition-transform duration-150 ${
            isDropdownOpen ? "rotate-180" : ""
          }`}
          stroke={1.75}
        />
      </button>

      {/* Dropdown Menu */}
      {isDropdownOpen && (
        <div className="absolute right-0 mt-2 w-64 rounded-xl border border-[var(--border-visible)] bg-[var(--bg-card-solid)] shadow-md overflow-hidden animate-fade-in divide-y divide-[var(--border-subtle)] z-50">
          <div className="px-3.5 py-3 bg-[var(--bg-surface)]">
            <h4 className="text-xs font-semibold text-[var(--heading-color)] truncate">
              {session?.display_name || "Portal Settings"}
            </h4>
            {session?.email && (
              <p className="text-[11px] text-[var(--text-secondary)] truncate font-mono mt-0.5">
                {session.email}
              </p>
            )}
          </div>

          <div className="p-1.5 space-y-0.5">
            {isAdmin && (
              <button
                type="button"
                onClick={() => {
                  setIsDropdownOpen(false);
                  router.push("/admin");
                }}
                className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-xs font-medium text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
              >
                <IconSettings className="w-4 h-4 text-[var(--text-secondary)]" stroke={1.75} />
                <span>Admin Console</span>
              </button>
            )}

            <button
              type="button"
              onClick={() => {
                setIsDropdownOpen(false);
                setShowLanguageModal(true);
              }}
              className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
            >
              <div className="flex items-center gap-2.5">
                <IconWorld className="w-4 h-4 text-[var(--text-secondary)]" stroke={1.75} />
                <span>Language</span>
              </div>
              <span className="text-[11px] font-medium text-[var(--text-tertiary)] bg-[var(--bg-surface)] px-2 py-0.5 rounded-md border border-[var(--border-subtle)]">
                {currentLocaleObj.nativeName}
              </span>
            </button>

            <button
              type="button"
              onClick={() => {
                setIsDropdownOpen(false);
                setShowThemeModal(true);
              }}
              className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
            >
              <div className="flex items-center gap-2.5">
                {theme === "dark" ? (
                  <IconMoon className="w-4 h-4 text-[var(--text-secondary)]" stroke={1.75} />
                ) : (
                  <IconSun className="w-4 h-4 text-[var(--text-secondary)]" stroke={1.75} />
                )}
                <span>Theme</span>
              </div>
              <span className="text-[11px] font-medium text-[var(--text-tertiary)] capitalize bg-[var(--bg-surface)] px-2 py-0.5 rounded-md border border-[var(--border-subtle)]">
                {theme}
              </span>
            </button>
          </div>
        </div>
      )}

      {/* Language Selection Modal */}
      {showLanguageModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40"
          onClick={() => setShowLanguageModal(false)}
        >
          <div
            className="relative w-full max-w-sm rounded-xl border border-[var(--border-visible)] bg-[var(--bg-card-solid)] p-5 shadow-lg space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <h3 className="font-sans text-sm font-semibold text-[var(--heading-color)]">
                Select language
              </h3>
              <button
                type="button"
                onClick={() => setShowLanguageModal(false)}
                className="p-1 rounded-lg text-[var(--text-tertiary)] hover:text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
              >
                <IconX className="w-4 h-4" stroke={1.75} />
              </button>
            </div>

            <div className="space-y-1.5">
              {SUPPORTED_LOCALES.map((option) => {
                const isSelected = option.code === activeLocale;
                return (
                  <button
                    key={option.code}
                    type="button"
                    onClick={() => handleSelectLocale(option.code)}
                    className={`w-full flex items-center justify-between p-3 rounded-lg border text-xs transition-colors cursor-pointer ${
                      isSelected
                        ? "bg-[var(--accent-primary-soft)] border-[var(--accent-primary-border-strong)] text-[var(--heading-color)] font-semibold"
                        : "bg-[var(--bg-card-solid)] border-[var(--border-subtle)] hover:border-[var(--border-visible)] text-[var(--text-secondary)] hover:text-[var(--heading-color)]"
                    }`}
                  >
                    <div className="text-left">
                      <div className="font-medium text-xs text-[var(--heading-color)]">
                        {option.nativeName}
                      </div>
                      <div className="text-[11px] text-[var(--text-tertiary)]">{option.name}</div>
                    </div>
                    {isSelected && (
                      <IconCheck className="w-4 h-4 text-[var(--accent-primary-text)]" stroke={2} />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* Theme Selection Modal */}
      {showThemeModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40"
          onClick={() => setShowThemeModal(false)}
        >
          <div
            className="relative w-full max-w-sm rounded-xl border border-[var(--border-visible)] bg-[var(--bg-card-solid)] p-5 shadow-lg space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
              <h3 className="font-sans text-sm font-semibold text-[var(--heading-color)]">
                Appearance
              </h3>
              <button
                type="button"
                onClick={() => setShowThemeModal(false)}
                className="p-1 rounded-lg text-[var(--text-tertiary)] hover:text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
              >
                <IconX className="w-4 h-4" stroke={1.75} />
              </button>
            </div>

            <div className="space-y-2">
              <button
                type="button"
                onClick={() => handleSelectTheme("light")}
                className={`w-full flex items-center justify-between p-3 rounded-lg border text-xs transition-colors cursor-pointer ${
                  theme === "light"
                    ? "bg-[var(--accent-primary-soft)] border-[var(--accent-primary-border-strong)] text-[var(--heading-color)]"
                    : "bg-[var(--bg-card-solid)] border-[var(--border-subtle)] hover:border-[var(--border-visible)] text-[var(--text-secondary)]"
                }`}
              >
                <div className="flex items-center gap-3">
                  <div className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-center text-[var(--heading-color)]">
                    <IconSun className="w-4 h-4" stroke={1.75} />
                  </div>
                  <div className="text-left">
                    <div className="font-semibold text-xs text-[var(--heading-color)]">Light</div>
                    <div className="text-[11px] text-[var(--text-tertiary)]">
                      Default GPO white and red workspace
                    </div>
                  </div>
                </div>
                {theme === "light" && (
                  <IconCheck className="w-4 h-4 text-[var(--accent-primary-text)]" stroke={2} />
                )}
              </button>

              <button
                type="button"
                onClick={() => handleSelectTheme("dark")}
                className={`w-full flex items-center justify-between p-3 rounded-lg border text-xs transition-colors cursor-pointer ${
                  theme === "dark"
                    ? "bg-[var(--accent-primary-soft)] border-[var(--accent-primary-border-strong)] text-[var(--heading-color)]"
                    : "bg-[var(--bg-card-solid)] border-[var(--border-subtle)] hover:border-[var(--border-visible)] text-[var(--text-secondary)]"
                }`}
              >
                <div className="flex items-center gap-3">
                  <div className="w-8 h-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] flex items-center justify-center text-[var(--heading-color)]">
                    <IconMoon className="w-4 h-4" stroke={1.75} />
                  </div>
                  <div className="text-left">
                    <div className="font-semibold text-xs text-[var(--heading-color)]">Dark</div>
                    <div className="text-[11px] text-[var(--text-tertiary)]">
                      Graphite surfaces for low light
                    </div>
                  </div>
                </div>
                {theme === "dark" && (
                  <IconCheck className="w-4 h-4 text-[var(--accent-primary-text)]" stroke={2} />
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
