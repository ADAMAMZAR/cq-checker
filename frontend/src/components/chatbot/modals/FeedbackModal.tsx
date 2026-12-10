"use client";

import { useState } from "react";
import { IconX, IconLoader2 } from "@tabler/icons-react";
import type { FeedbackModalProps } from "../types";

const FEEDBACK_REASONS = [
  "Incorrect information",
  "Incomplete answer",
  "Off-topic response",
  "Too verbose",
  "Other",
] as const;

export default function FeedbackModal({ messageId, onClose, onSubmit }: FeedbackModalProps) {
  const [reason, setReason] = useState<string>("");
  const [customText, setCustomText] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async () => {
    if (submitting) return;
    setSubmitting(true);
    try {
      const finalReason = reason === "Other" && customText.trim() ? customText.trim() : reason;
      await onSubmit(messageId, "not_satisfied", finalReason || undefined);
      onClose();
    } catch (err: unknown) {
      console.error("Feedback submit error:", err);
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
            Response feedback
          </h3>
          <button
            onClick={onClose}
            className="p-1 rounded-lg text-[var(--text-tertiary)] hover:text-[var(--heading-color)] hover:bg-[var(--bg-surface-hover)] transition-colors cursor-pointer"
            aria-label="Close modal"
          >
            <IconX className="w-4 h-4" stroke={1.75} />
          </button>
        </div>

        <p className="text-xs text-[var(--text-secondary)] leading-relaxed">
          What was wrong with this response? Select a reason to help improve accuracy.
        </p>

        <div className="space-y-1.5">
          {FEEDBACK_REASONS.map((r) => (
            <label
              key={r}
              className={`flex items-center gap-2.5 px-3 py-2 rounded-lg border text-xs cursor-pointer transition-colors ${
                reason === r
                  ? "bg-[var(--accent-primary-soft)] border-[var(--accent-primary-border-strong)] text-[var(--heading-color)] font-medium"
                  : "bg-[var(--bg-card-solid)] border-[var(--border-subtle)] text-[var(--text-secondary)] hover:border-[var(--border-visible)]"
              }`}
            >
              <input
                type="radio"
                name="feedback_reason"
                value={r}
                checked={reason === r}
                onChange={() => setReason(r)}
                className="accent-[var(--accent-primary)] cursor-pointer"
              />
              <span>{r}</span>
            </label>
          ))}
        </div>

        {reason === "Other" && (
          <textarea
            rows={2}
            value={customText}
            onChange={(e) => setCustomText(e.target.value)}
            placeholder="Describe the issue…"
            className="w-full p-2.5 rounded-lg bg-[var(--bg-input)] border border-[var(--border-visible)] text-xs text-[var(--heading-color)] placeholder-[var(--text-tertiary)] outline-none focus:border-[var(--accent-primary-border-focus)] focus:ring-2 focus:ring-[var(--accent-primary-ring)] resize-none"
          />
        )}

        <div className="flex items-center justify-end gap-2 pt-1">
          <button
            onClick={onClose}
            disabled={submitting}
            className="px-3.5 py-1.5 rounded-full border border-[var(--border-visible)] bg-[var(--bg-card-solid)] text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] transition-colors cursor-pointer"
          >
            Skip
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitting}
            className="btn-gpo-outline px-4 py-1.5 rounded-full text-xs font-medium cursor-pointer disabled:opacity-40 flex items-center gap-1.5"
          >
            {submitting ? <IconLoader2 className="w-3.5 h-3.5 animate-spin" /> : "Submit feedback"}
          </button>
        </div>
      </div>
    </div>
  );
}
