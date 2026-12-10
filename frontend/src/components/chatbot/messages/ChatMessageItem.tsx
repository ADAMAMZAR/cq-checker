"use client";

import { useState, useMemo, useCallback, memo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  IconCopy,
  IconCheck,
  IconThumbUp,
  IconThumbDown,
  IconFileText,
} from "@tabler/icons-react";
import type { ChatMessageItemProps } from "../types";
import { formatCitationLinks } from "../utils/citationFormatter";

const REMARK_PLUGINS = [remarkGfm];

const ChatMessageItem = memo(function ChatMessageItem({
  msg,
  onOpenCitation,
  onFeedback,
}: ChatMessageItemProps) {
  const [copied, setCopied] = useState(false);
  const formattedText = useMemo(() => formatCitationLinks(msg.text), [msg.text]);

  const handleCopy = useCallback(() => {
    const textToCopy = formattedText || msg.text;
    if (!textToCopy) return;
    navigator.clipboard.writeText(textToCopy);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }, [formattedText, msg.text]);

  const markdownComponents = useMemo(
    () => ({
      h3({ children, ...props }: React.ComponentPropsWithoutRef<"h3">) {
        return (
          <h3
            className="mt-4 mb-1.5 pb-1 text-sm font-semibold text-left text-[var(--heading-color)] border-b border-[var(--border-subtle)] first:mt-0"
            {...props}
          >
            {children}
          </h3>
        );
      },
      ol({ children, ...props }: React.ComponentPropsWithoutRef<"ol">) {
        return (
          <ol className="list-decimal pl-6 my-2 space-y-1.5 text-left font-normal" {...props}>
            {children}
          </ol>
        );
      },
      ul({ children, ...props }: React.ComponentPropsWithoutRef<"ul">) {
        return (
          <ul className="list-disc pl-6 my-2 space-y-1.5 text-left font-normal" {...props}>
            {children}
          </ul>
        );
      },
      li({ children, ...props }: React.ComponentPropsWithoutRef<"li">) {
        return (
          <li className="pl-1 leading-relaxed" {...props}>
            {children}
          </li>
        );
      },
      a({ href, children, ...props }: React.ComponentPropsWithoutRef<"a">) {
        if (href?.startsWith("#cite-")) {
          const num = parseInt(href.replace("#cite-", ""), 10);
          let src = msg.sources?.[num - 1];
          if (!src && msg.sources && msg.sources.length > 0) {
            src = msg.sources.find((s) => s.page_number === num) || msg.sources[0];
          }
          if (!src) return <span>{children}</span>;

          return (
            <button
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                onOpenCitation(src);
              }}
              className="inline-flex items-center px-1.5 py-0.5 rounded bg-[var(--bg-card-solid)] text-[var(--accent-primary-text)] font-medium text-[11px] hover:bg-[var(--accent-primary)] hover:text-white hover:border-[var(--accent-primary)] transition-colors border border-[var(--accent-primary-border)] cursor-pointer mx-0.5 font-mono tabular-nums"
              title={`${src.title || "Source"} — Page ${src.page_number ?? num}`}
            >
              {children}
            </button>
          );
        }
        return (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[var(--accent-primary-text)] underline hover:text-[var(--accent-primary-text-hover)] font-medium"
            {...props}
          >
            {children}
          </a>
        );
      },
    }),
    [msg.sources, onOpenCitation]
  );

  return (
    <div
      className={`flex flex-col gap-1.5 max-w-3xl ${
        msg.sender === "user" ? "self-end items-end" : "self-start items-start"
      }`}
    >
      <div className="flex items-center gap-2 text-[11px] text-[var(--text-tertiary)] px-1">
        <span className="font-medium">
          {msg.sender === "user" ? "You" : "Procurement Assistant"}
        </span>
      </div>

      <div
        className={`px-4 py-3.5 rounded-xl text-sm leading-relaxed border ${
          msg.sender === "user"
            ? "bg-[var(--bg-surface)] border-[var(--border-visible)] text-[var(--heading-color)]"
            : "bg-[var(--bg-card-solid)] border-[var(--border-subtle)] text-[var(--text-primary)]"
        }`}
      >
        {msg.sender === "user" ? (
          <p className="whitespace-pre-wrap break-words">{msg.text}</p>
        ) : msg.isStreaming && msg.text === "" ? (
          <div className="flex items-center gap-2 py-0.5">
            <span className="text-xs text-[var(--text-secondary)]">Thinking…</span>
            <span className="flex gap-1" aria-hidden="true">
              <span
                className="w-1.5 h-1.5 rounded-full bg-[var(--accent-primary)] typing-dot"
                style={{ animationDelay: "0ms" }}
              />
              <span
                className="w-1.5 h-1.5 rounded-full bg-[var(--accent-primary)] typing-dot"
                style={{ animationDelay: "150ms" }}
              />
              <span
                className="w-1.5 h-1.5 rounded-full bg-[var(--accent-primary)] typing-dot"
                style={{ animationDelay: "300ms" }}
              />
            </span>
          </div>
        ) : (
          <div className="prose prose-sm max-w-none font-sans">
            <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={markdownComponents}>
              {formattedText}
            </ReactMarkdown>
          </div>
        )}
      </div>

      {/* Source Badges and Feedback Buttons */}
      {msg.sender === "ai" && !msg.isStreaming && (
        <div className="flex flex-wrap items-center gap-2 mt-0.5 px-1 w-full">
          {msg.sources && msg.sources.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[11px] font-medium text-[var(--text-tertiary)]">
                Sources
              </span>
              {msg.sources.map((src, i) => (
                <button
                  key={`${src.document_id ?? i}-${i}`}
                  onClick={() => onOpenCitation(src)}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-[var(--bg-card-solid)] border border-[var(--border-subtle)] hover:border-[var(--accent-primary-border-strong)] text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--accent-primary-text)] transition-colors cursor-pointer"
                >
                  <IconFileText className="w-3 h-3 text-[var(--text-tertiary)]" stroke={1.75} />
                  <span className="truncate max-w-[140px]">{src.title || "Document"}</span>
                  {src.page_number && (
                    <span className="font-mono tabular-nums text-[10px] text-[var(--text-tertiary)]">
                      p.{src.page_number}
                    </span>
                  )}
                </button>
              ))}
            </div>
          )}

          <div className="flex items-center gap-1 ml-auto">
            <button
              onClick={handleCopy}
              className="p-1.5 rounded-lg hover:bg-[var(--bg-surface-hover)] text-[var(--text-tertiary)] hover:text-[var(--heading-color)] transition-colors cursor-pointer"
              title="Copy response"
              aria-label="Copy response"
            >
              {copied ? (
                <IconCheck className="w-3.5 h-3.5 text-[var(--match-text)]" stroke={1.75} />
              ) : (
                <IconCopy className="w-3.5 h-3.5" stroke={1.75} />
              )}
            </button>

            <button
              onClick={() => onFeedback(msg, "satisfied")}
              disabled={!!msg.feedbackGiven}
              className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                msg.feedbackGiven === "satisfied"
                  ? "bg-[var(--match-bg)] text-[var(--match-text)]"
                  : "hover:bg-[var(--bg-surface-hover)] text-[var(--text-tertiary)] hover:text-[var(--match-text)]"
              }`}
              title="Helpful response"
              aria-label="Mark response as helpful"
            >
              <IconThumbUp className="w-3.5 h-3.5" stroke={1.75} />
            </button>

            <button
              onClick={() => onFeedback(msg, "not_satisfied")}
              disabled={!!msg.feedbackGiven}
              className={`p-1.5 rounded-lg transition-colors cursor-pointer ${
                msg.feedbackGiven === "not_satisfied"
                  ? "bg-[var(--mismatch-bg)] text-[var(--mismatch-text)]"
                  : "hover:bg-[var(--bg-surface-hover)] text-[var(--text-tertiary)] hover:text-[var(--mismatch-text)]"
              }`}
              title="Unhelpful response"
              aria-label="Mark response as unhelpful"
            >
              <IconThumbDown className="w-3.5 h-3.5" stroke={1.75} />
            </button>
          </div>
        </div>
      )}
    </div>
  );
});

export default ChatMessageItem;
