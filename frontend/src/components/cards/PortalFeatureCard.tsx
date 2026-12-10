"use client";

import { IconArrowRight, IconExternalLink, IconLock } from "@tabler/icons-react";
import { PortalModule } from "@/config/portalFeatures";

interface PortalFeatureCardProps {
  item: PortalModule;
  isAllowed: boolean;
  onSelect: (item: PortalModule) => void;
}

export default function PortalFeatureCard({ item, isAllowed, onSelect }: PortalFeatureCardProps) {
  const { icon: Icon } = item;

  const cardContent = (
    <>
      <div className="relative z-10 flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <div className="w-9 h-9 flex items-center justify-center rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--heading-color)]">
            <Icon className="w-4 h-4" stroke={1.75} />
          </div>
        </div>

        <div className="flex flex-col gap-1 mt-1">
          <h2 className="font-sans text-base font-semibold leading-snug text-[var(--heading-color)]">
            {item.title}
          </h2>
          <p className="font-sans text-xs text-[var(--text-secondary)] line-clamp-3 leading-relaxed">
            {item.description}
          </p>
        </div>
      </div>

      <div className="relative z-10 pt-5">
        {isAllowed ? (
          <div className="btn-gpo-outline inline-flex items-center justify-center gap-2 px-4 py-2 rounded-full font-medium text-xs">
            <span>Open</span>
            {item.isExternal ? (
              <IconExternalLink className="w-3.5 h-3.5" stroke={1.75} />
            ) : (
              <IconArrowRight className="w-3.5 h-3.5" stroke={1.75} />
            )}
          </div>
        ) : (
          <div className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-full bg-[var(--bg-surface)] text-[var(--text-tertiary)] font-medium text-xs border border-[var(--border-subtle)]">
            <IconLock className="w-3.5 h-3.5" stroke={1.75} />
            <span>Restricted access</span>
          </div>
        )}
      </div>

      {!isAllowed && (
        <div className="absolute inset-0 bg-[var(--bg-card-solid)]/95 z-30 opacity-0 group-hover:opacity-100 transition-opacity duration-150 flex flex-col items-center justify-center p-4 text-center pointer-events-none">
          <div className="w-9 h-9 rounded-full bg-[var(--accent-danger-soft)] border border-[var(--accent-danger-border)] flex items-center justify-center text-[var(--accent-danger-text)] mb-2">
            <IconLock className="w-4 h-4" stroke={1.75} />
          </div>
          <span className="text-xs font-semibold text-[var(--heading-color)]">Access restricted</span>
          <span className="text-[11px] text-[var(--text-secondary)] mt-1 max-w-[180px] leading-tight">
            You do not have permission to access this feature
          </span>
        </div>
      )}
    </>
  );

  const baseStyles = `group relative flex flex-col justify-between p-5 sm:p-6 rounded-xl border transition-colors no-underline overflow-hidden text-left bg-[var(--bg-card)] cursor-pointer ${
    isAllowed
      ? "border-[var(--border-subtle)] hover:border-[var(--border-visible)]"
      : "border-[var(--border-subtle)] hover:border-[var(--accent-danger-border)]"
  }`;

  if (!isAllowed) {
    return (
      <button onClick={() => onSelect(item)} className={baseStyles} type="button">
        {cardContent}
      </button>
    );
  }

  return (
    <a
      href={item.anchor}
      target={item.isExternal ? "_blank" : "_self"}
      rel={item.isExternal ? "noopener noreferrer" : undefined}
      onClick={(e) => {
        if (!item.isExternal && item.routePath) {
          e.preventDefault();
          onSelect(item);
        }
      }}
      className={baseStyles}
    >
      {cardContent}
    </a>
  );
}
