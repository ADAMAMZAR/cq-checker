"use client";

import RegionPicker from "@/components/RegionPicker";

interface RegionSelectCellProps {
  cell: string;
  docId: string | null;
  updatingCell: boolean;
  onRegionsChange: (docId: string, regions: string[]) => void;
}

/** The preview API serves the `regions` array column as a JSON string. */
function parseRegions(cell: string): string[] {
  try {
    const parsed: unknown = JSON.parse(cell || "[]");
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

export default function RegionSelectCell({
  cell,
  docId,
  updatingCell,
  onRegionsChange,
}: RegionSelectCellProps) {
  return (
    <td className="py-1.5 px-2 align-middle border-b border-[var(--border-subtle)]">
      <RegionPicker
        value={parseRegions(cell)}
        disabled={updatingCell || !docId}
        // A document must apply to at least one region, so the last box cannot be cleared.
        onChange={(regions) => {
          if (docId && regions.length > 0) onRegionsChange(docId, regions);
        }}
      />
    </td>
  );
}
