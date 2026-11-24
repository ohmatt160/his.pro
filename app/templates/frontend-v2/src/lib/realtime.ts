import type { QueryClient } from "@tanstack/react-query";
import type { AuthUser } from "@/api/client";
import { workspaceQueryKeys } from "@/hooks/useWorkspaceQueries";

export const HISPRO_REALTIME_EVENT = "hispro:realtime-event";

export type RealtimeEvent = {
  id?: string;
  type: string;
  facility_slug?: string;
  branch_id?: string | null;
  user_id?: string | null;
  roles?: string[];
  modules?: string[];
  resource_id?: string | null;
  payload?: Record<string, unknown>;
  occurred_at?: string;
};

export const getRealtimeWebSocketUrl = () => {
  const configuredUrl = import.meta.env.VITE_REALTIME_WS_URL?.trim();
  if (!configuredUrl) return null;

  try {
    const socketUrl = new URL(configuredUrl);
    if (socketUrl.protocol !== "wss:") return null;
    if (socketUrl.username || socketUrl.password || socketUrl.search || socketUrl.hash) return null;
    if (socketUrl.host === window.location.host) return null;
    socketUrl.pathname = `${socketUrl.pathname.replace(/\/+$/, "")}/realtime/ws`;
    return socketUrl.toString();
  } catch {
    return null;
  }
};

export const resolveRealtimeWebSocketUrl = async (): Promise<string | null> => {
  const configuredUrl = getRealtimeWebSocketUrl();
  if (configuredUrl) return configuredUrl;

  try {
    const response = await fetch("/api/realtime-config", {
      headers: { Accept: "application/json" },
      cache: "no-store",
      credentials: "same-origin",
    });
    if (!response.ok) return null;
    const payload = (await response.json()) as { url?: unknown };
    if (typeof payload.url !== "string") return null;

    const socketUrl = new URL(payload.url);
    if (
      socketUrl.protocol !== "wss:" ||
      socketUrl.username ||
      socketUrl.password ||
      socketUrl.search ||
      socketUrl.hash ||
      socketUrl.host === window.location.host ||
      !socketUrl.pathname.endsWith("/api/v1/realtime/ws")
    ) {
      return null;
    }
    return socketUrl.toString();
  } catch {
    return null;
  }
};

export const dispatchRealtimeEvent = (event: RealtimeEvent) => {
  window.dispatchEvent(new CustomEvent<RealtimeEvent>(HISPRO_REALTIME_EVENT, { detail: event }));
};

export const realtimeEventMatchesUserScope = (
  event: RealtimeEvent,
  user: AuthUser,
) => {
  if (!event.facility_slug || event.facility_slug !== user.facilitySlug) {
    return false;
  }

  if (event.user_id && (!user.id || String(event.user_id) !== String(user.id))) {
    return false;
  }

  const normalizedRole = user.role.toLowerCase();
  if (
    event.roles?.length &&
    !event.roles.some((role) => role.toLowerCase() === normalizedRole)
  ) {
    return false;
  }

  if (event.branch_id && normalizedRole !== "admin") {
    const allowedBranchIds = new Set(
      [user.branchId, ...(user.branchIds || [])]
        .filter(Boolean)
        .map(String),
    );
    if (!allowedBranchIds.has(String(event.branch_id))) {
      return false;
    }
  }

  return true;
};

export const invalidateRealtimeQueries = (
  queryClient: QueryClient,
  event: RealtimeEvent
) => {
  const facilitySlug = event.facility_slug;
  if (!facilitySlug || event.type.startsWith("system.")) {
    return;
  }

  queryClient.invalidateQueries({
    predicate: (query) => {
      const [key, slug] = query.queryKey;
      if (slug !== facilitySlug) {
        return false;
      }
      return key === "dashboard-stats" || key === "facility" || key === "facility-branches";
    },
  });

  if (event.type.startsWith("facility.") || event.type.startsWith("branch.")) {
    queryClient.invalidateQueries({ queryKey: workspaceQueryKeys.workspace(facilitySlug) });
    queryClient.invalidateQueries({ queryKey: workspaceQueryKeys.branches(facilitySlug) });
    queryClient.invalidateQueries({ queryKey: workspaceQueryKeys.facility(facilitySlug) });
  }

  if (event.type.startsWith("alert.") || event.type.startsWith("chat.")) {
    queryClient.invalidateQueries({
      predicate: (query) => query.queryKey[0] === "chat-unread",
    });
  }
};
