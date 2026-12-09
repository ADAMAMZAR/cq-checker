"use client";

export const REGION_CODES = ["MY", "AU", "TW", "VN"] as const;

const REGION_NAMES: Record<string, string> = {
  MY: "Malaysia",
  AU: "Australia",
  TW: "Taiwan",
  VN: "Vietnam",
};

interface RegionPickerProps {
  value: string[];
  disabled?: boolean;
  onChange: (regions: string[]) => void;
}

export default function RegionPicker({ value, disabled, onChange }: RegionPickerProps) {
  const toggle = (code: string) => {
    const next = value.includes(code) ? value.filter((r) => r !== code) : [...value, code];
    onChange(REGION_CODES.filter((r) => next.includes(r)));
  };

  return (
    <div className="inline-flex items-center gap-2 whitespace-nowrap">
      {REGION_CODES.map((code) => (
        <label
          key={code}
          title={REGION_NAMES[code]}
          className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--heading-color)] cursor-pointer"
        >
          <input
            type="checkbox"
            checked={value.includes(code)}
            disabled={disabled}
            onChange={() => toggle(code)}
            className="accent-[var(--accent-primary)] w-3.5 h-3.5 cursor-pointer disabled:cursor-not-allowed"
          />
          {code}
        </label>
      ))}
    </div>
  );
}
