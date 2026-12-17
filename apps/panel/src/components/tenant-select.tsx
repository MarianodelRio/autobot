import { useQuery } from "@tanstack/react-query";
import { tenantsQueryOptions } from "@/lib/queries";
import { cn } from "@/lib/utils";

export function TenantSelect({
  value,
  onChange,
  className,
}: {
  value: string;
  onChange: (value: string) => void;
  className?: string;
}) {
  const tenants = useQuery(tenantsQueryOptions());
  return (
    <select
      className={cn(
        "h-9 rounded-md border border-input bg-background px-3 py-1 text-sm text-foreground shadow-xs outline-none transition-colors focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
        className,
      )}
      aria-label="Cliente"
      value={value}
      onChange={(event) => onChange(event.target.value)}
    >
      <option value="">Todos los clientes</option>
      {(tenants.data ?? []).map((row) => (
        <option key={row.slug} value={row.slug}>
          {row.name}
        </option>
      ))}
    </select>
  );
}
