"use client";

// TEMPORARY: attach original files to documents whose stored file is missing.
// Delete this folder together with backend/app/api/v1/file_links.py once every document has its file.

import { useCallback, useEffect, useState } from "react";
import { API_BASE, UPLOAD_API_BASE, authFetch, errorDetail } from "@/lib/api";

interface Doc {
  id: string;
  title: string;
  folder: string;
  regions: string[];
  pages: number;
  has_file: boolean;
}

interface FilePick {
  file: File;
  documentId: string;
  state: "ready" | "busy" | "linked" | "mismatch" | "failed";
  message: string;
}

const REGION_WORDS = ["australia", "malaysia", "taiwan", "vietnam"];

function words(name: string): Set<string> {
  const cleaned = name.toLowerCase().replace(/\.(pdf|md|markdown|txt)$/, "").replace(/\(aus\)/, "australia");
  return new Set(cleaned.split(/[^\p{L}\p{N}]+/u).filter(Boolean));
}

/** The document whose title shares the most words with the file name, or "" when none is close. */
function bestMatch(fileName: string, docs: Doc[]): string {
  const file = words(fileName);
  let best = "";
  let bestScore = 0.45;
  for (const doc of docs) {
    const title = words(doc.title);
    // A file that names one region never matches a document of another.
    if (REGION_WORDS.some((r) => file.has(r) !== title.has(r) && file.has(r))) continue;
    const shared = [...file].filter((w) => title.has(w)).length;
    const score = shared / (file.size + title.size - shared);
    if (score > bestScore) {
      best = doc.id;
      bestScore = score;
    }
  }
  return best;
}

export default function LinkFilesPage() {
  const [docs, setDocs] = useState<Doc[]>([]);
  const [picks, setPicks] = useState<FilePick[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(
    () =>
      authFetch(`${API_BASE}/file-links`)
        .then(async (res) => {
          if (!res.ok) throw new Error(await errorDetail(res));
          return res.json() as Promise<Doc[]>;
        })
        .then(setDocs)
        .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e))),
    []
  );

  useEffect(() => {
    void load();
  }, [load]);

  const update = (index: number, change: Partial<FilePick>) =>
    setPicks((list) => list.map((p, i) => (i === index ? { ...p, ...change } : p)));

  const addFiles = (files: File[]) =>
    setPicks((list) => [
      ...list,
      ...files.map((file) => ({
        file,
        documentId: bestMatch(file.name, docs.filter((d) => !d.has_file)),
        state: "ready" as const,
        message: "",
      })),
    ]);

  const link = async (index: number, pick: FilePick, force = false) => {
    update(index, { state: "busy", message: "" });
    const form = new FormData();
    form.append("file", pick.file);
    form.append("force", String(force));
    try {
      const res = await authFetch(`${UPLOAD_API_BASE}/file-links/${pick.documentId}`, { method: "POST", body: form });
      if (!res.ok) {
        update(index, { state: res.status === 409 ? "mismatch" : "failed", message: await errorDetail(res) });
        return;
      }
      update(index, { state: "linked", message: "Linked" });
      await load();
    } catch (e) {
      update(index, { state: "failed", message: e instanceof Error ? e.message : "Upload failed." });
    }
  };

  const linkAll = async () => {
    for (let i = 0; i < picks.length; i++) {
      if (picks[i].documentId && picks[i].state === "ready") await link(i, picks[i]);
    }
  };

  const missing = docs.filter((d) => !d.has_file).length;
  const button = "px-3 py-1.5 rounded-lg text-xs font-bold border border-[var(--accent-primary-border)] bg-[var(--accent-primary-soft)] text-[var(--accent-primary-text)] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed";
  const card = "rounded-2xl border border-[var(--border-visible)] bg-[var(--bg-card)] p-5";

  return (
    <div className="max-w-5xl mx-auto w-full p-4 md:p-8 flex flex-col gap-5 text-sm text-[var(--text-primary)]">
      <div>
        <h1 className="text-xl font-bold text-[var(--heading-color)]">Link original files</h1>
        <p className="text-xs text-[var(--text-tertiary)] mt-1">
          Temporary page. {docs.length - missing} of {docs.length} documents have a file. Linking does not re-read or
          change any page text.
        </p>
      </div>
      {error && <p className="text-red-400">{error}</p>}

      <div className={card}>
        <label className="block text-xs font-bold mb-2" htmlFor="files">
          Choose one or many files, then check the document each one belongs to
        </label>
        <input
          id="files"
          type="file"
          multiple
          accept=".pdf,.md,.markdown,.txt"
          onChange={(e) => {
            addFiles(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
          className="text-xs"
        />
        {picks.length > 0 && (
          <div className="mt-4 flex flex-col gap-3">
            {picks.map((p, i) => (
              <div key={`${p.file.name}-${i}`} className="border-t border-[var(--border-subtle)] pt-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-mono flex-1 min-w-48 break-all">{p.file.name}</span>
                  <select
                    aria-label={`Document for ${p.file.name}`}
                    value={p.documentId}
                    disabled={p.state === "busy" || p.state === "linked"}
                    onChange={(e) => update(i, { documentId: e.target.value, state: "ready", message: "" })}
                    className="text-xs rounded-lg bg-[var(--bg-input)] border border-[var(--border-subtle)] p-1.5 max-w-md"
                  >
                    <option value="">— choose a document —</option>
                    {docs.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.has_file ? "✓ " : ""}
                        {d.title} ({d.pages} p)
                      </option>
                    ))}
                  </select>
                  <button
                    className={button}
                    disabled={!p.documentId || p.state === "busy" || p.state === "linked"}
                    onClick={() => link(i, p)}
                  >
                    {p.state === "busy" ? "Uploading…" : p.state === "linked" ? "Linked ✓" : "Link"}
                  </button>
                </div>
                {p.state === "mismatch" && (
                  <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-amber-400">
                    <span>{p.message}</span>
                    <button className={button} onClick={() => link(i, p, true)}>
                      Link anyway
                    </button>
                  </div>
                )}
                {p.state === "failed" && <p className="mt-2 text-xs text-red-400">{p.message}</p>}
              </div>
            ))}
            <button className={`${button} self-start`} onClick={linkAll}>
              Link all that have a document
            </button>
          </div>
        )}
      </div>

      <div className={card}>
        <h2 className="text-xs font-bold mb-2">Documents</h2>
        <table className="w-full text-xs">
          <tbody>
            {docs.map((d) => (
              <tr key={d.id} className="border-t border-[var(--border-subtle)]">
                <td className="py-1.5 pr-3 whitespace-nowrap">{d.has_file ? "✓ linked" : "missing"}</td>
                <td className="py-1.5 pr-3">{d.title}</td>
                <td className="py-1.5 pr-3 whitespace-nowrap">{d.pages} pages</td>
                <td className="py-1.5 whitespace-nowrap text-[var(--text-tertiary)]">{d.folder}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
