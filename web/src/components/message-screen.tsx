import type { ReactNode } from "react";

/** A short message in the middle of the space it is given. */
export function MessageScreen({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 p-8 text-center">
      <h1 className="text-xl font-semibold text-balance">{title}</h1>
      <div className="text-muted-foreground max-w-[52ch] text-pretty">{children}</div>
    </div>
  );
}
