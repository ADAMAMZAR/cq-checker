"use client";

import { useState } from "react";
import { IconX, IconLoader2 } from "@tabler/icons-react";
import type { CreateFolderModalProps } from "../types";

export default function CreateFolderModal({ onClose, onConfirm }: CreateFolderModalProps) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    if (!name.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      await onConfirm(name.trim());
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to create folder.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40"
      onClick={onClose}
    >
      <div
        className="w-full max-w-sm rounded-xl border border-[var(--border-visible)] bg-[var(--bg-card-solid)] p-5 shadow-lg space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[var(--border-subtle)] pb-3">
          <h3 className="font-sans text-sm font-semibold text-[var(--heading-color)]">
            Create folder
          </h3>
          <button
            onClick={onClose}
            className="p-1 rounded-lg text-[var(--text-tertiary)] hover:text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
            aria-label="Close modal"
          >
            <IconX className="w-4 h-4" stroke={1.75} />
          </button>
        </div>

        {error && (
          <p className="text-xs font-medium text-[var(--accent-danger-text)] bg-[var(--accent-danger-soft)] p-2.5 rounded-lg border border-[var(--accent-danger-border)]">
            {error}
          </p>
        )}

        <input
          type="text"
          autoFocus
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") handleSubmit();
            if (e.key === "Escape") onClose();
          }}
          placeholder="Folder name (e.g. Safety Manuals)"
          className="w-full px-3 py-2 rounded-lg bg-[var(--bg-input)] border border-[var(--border-visible)] text-xs text-[var(--heading-color)] placeholder-[var(--text-tertiary)] outline-none focus:border-[var(--accent-primary-border-focus)] focus:ring-2 focus:ring-[var(--accent-primary-ring)] transition-colors"
        />

        <div className="flex items-center justify-end gap-2 pt-1">
          <button
            onClick={onClose}
            disabled={submitting}
            className="px-3.5 py-1.5 rounded-full border border-[var(--border-visible)] bg-[var(--bg-card-solid)] text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] transition-colors cursor-pointer"
          >
            Cancel
          </button>
          <button
            onClick={handleSubmit}
            disabled={!name.trim() || submitting}
            className="btn-gpo-outline px-4 py-1.5 rounded-full text-xs font-medium cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1.5"
          >
            {submitting ? <IconLoader2 className="w-3.5 h-3.5 animate-spin" /> : "Create folder"}
          </button>
        </div>
      </div>
    </div>
  );
}
