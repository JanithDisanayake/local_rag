import { useSyncExternalStore } from "react";

export type Route =
  | { screen: "chat"; conversation: string | null }
  | { screen: "library" }
  | { screen: "settings" };

export function parse(path: string): Route {
  const [screen, id] = path.split("/").filter(Boolean);
  if (screen === "library" || screen === "settings") return { screen };
  return { screen: "chat", conversation: screen === "chat" && id ? decodeURIComponent(id) : null };
}

export function toPath(route: Route): string {
  if (route.screen !== "chat") return `/${route.screen}`;
  return route.conversation ? `/chat/${encodeURIComponent(route.conversation)}` : "/chat";
}

export function navigate(route: Route) {
  history.pushState(null, "", toPath(route));
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** The screen in the address bar. The server sends the page for any path. */
export function useRoute(): Route {
  const path = useSyncExternalStore(
    (listener) => {
      window.addEventListener("popstate", listener);
      return () => window.removeEventListener("popstate", listener);
    },
    () => location.pathname,
  );
  return parse(path);
}
