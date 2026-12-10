"use client";

import { IconHome } from "@tabler/icons-react";
import UserNav from "./UserNav";

interface HeaderProps {
  error: string | null;
  isLoading: boolean;
  isEvidenceLoading: boolean;
  onRefresh: () => void;
  onGoHome?: () => void;
  hideHomeIcon?: boolean;
}

export default function Header({ onGoHome, hideHomeIcon }: HeaderProps) {
  const isClickable = Boolean(onGoHome);
  const showHomeIcon = Boolean(onGoHome) && !hideHomeIcon;

  return (
    <header className="sticky top-0 z-40 -mx-4 -mt-4 md:-mx-8 md:-mt-8 px-4 md:px-8 py-3 mb-4 flex justify-between items-center bg-[var(--bg-page)] border-b border-[var(--border-subtle)] transition-colors">
      {isClickable ? (
        <button
          type="button"
          onClick={onGoHome}
          className="flex items-center gap-2.5 text-left cursor-pointer group"
          title="Return to Main Home"
          aria-label="Return to Main Home"
        >
          {showHomeIcon && (
            <span className="w-8 h-8 flex items-center justify-center rounded-lg bg-[var(--bg-card-solid)] text-[var(--text-secondary)] border border-[var(--border-subtle)] group-hover:border-[var(--border-visible)] group-hover:text-[var(--heading-color)] transition-colors">
              <IconHome className="h-4 w-4" stroke={1.75} />
            </span>
          )}
          <h1 className="font-sans text-sm sm:text-base font-semibold tracking-tight text-[var(--heading-color)] group-hover:text-[var(--accent-primary-text)] transition-colors">
            Gamuda Group Procurement Office
          </h1>
        </button>
      ) : (
        <div className="flex items-center gap-2.5">
          {showHomeIcon && (
            <span className="w-8 h-8 flex items-center justify-center rounded-lg bg-[var(--bg-card-solid)] text-[var(--text-secondary)] border border-[var(--border-subtle)]">
              <IconHome className="h-4 w-4" stroke={1.75} />
            </span>
          )}
          <h1 className="font-sans text-sm sm:text-base font-semibold tracking-tight text-[var(--heading-color)]">
            Gamuda Group Procurement Office
          </h1>
        </div>
      )}
      <div className="flex items-center gap-2 sm:gap-2.5">
        <UserNav />
      </div>
    </header>
  );
}
