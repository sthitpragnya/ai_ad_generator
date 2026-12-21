import { Link, Outlet, Route, Routes, useNavigate } from "react-router";

import { useLogout, useMe } from "./api/hooks";
import { RequireAuth } from "./auth/RequireAuth";
import { AuthPage } from "./pages/AuthPage";
import { ProjectDetailPage } from "./pages/ProjectDetailPage";
import { ProjectsPage } from "./pages/ProjectsPage";

function Shell() {
  const me = useMe();
  const logout = useLogout();
  const navigate = useNavigate();

  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="brand">
          Adgen<span>Studio</span>
        </Link>
        <div className="topbar-user">
          <span className="muted">{me.data?.email}</span>
          <button
            className="btn ghost"
            onClick={() => logout.mutate(undefined, { onSettled: () => navigate("/login") })}
          >
            Sign out
          </button>
        </div>
      </header>
      <main className="content">
        <Outlet />
      </main>
    </div>
  );
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route element={<RequireAuth />}>
        <Route element={<Shell />}>
          <Route index element={<ProjectsPage />} />
          <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
        </Route>
      </Route>
      <Route path="*" element={<p className="center muted">Page not found.</p>} />
    </Routes>
  );
}
