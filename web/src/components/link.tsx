import type { ComponentProps, MouseEvent } from "react";
import { navigate, toPath, type Route } from "@/lib/router";

/** A link to a screen: no page load, but Cmd/Ctrl-click still opens a tab. */
export function Link({ to, ...props }: Omit<ComponentProps<"a">, "href"> & { to: Route }) {
  function onClick(event: MouseEvent) {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault();
    navigate(to);
  }
  return <a {...props} href={toPath(to)} onClick={onClick} />;
}
