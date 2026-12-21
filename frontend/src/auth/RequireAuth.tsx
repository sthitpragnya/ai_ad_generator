import { Navigate, Outlet, useLocation } from "react-router";

import { ApiError } from "../api/client";
import { useMe } from "../api/hooks";

/** Route guard: renders child routes for a signed-in user, otherwise redirects to /login. */
export function RequireAuth() {
  const me = useMe();
  const location = useLocation();

  if (me.isPending) return <p className="muted center">Loading…</p>;
  if (me.error instanceof ApiError && me.error.status === 401) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  if (me.isError) return <p className="error center">Could not reach the server. Try again.</p>;
  return <Outlet />;
}
