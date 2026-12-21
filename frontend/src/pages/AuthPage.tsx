import { type FormEvent, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { useLogin, useRegister } from "../api/hooks";

export function AuthPage({ mode }: { mode: "login" | "register" }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useLogin();
  const register = useRegister();
  const mutation = mode === "login" ? login : register;
  const navigate = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/";

  function submit(e: FormEvent) {
    e.preventDefault();
    mutation.mutate({ email, password }, { onSuccess: () => navigate(from, { replace: true }) });
  }

  return (
    <div className="auth">
      <form className="card auth-card" onSubmit={submit}>
        <h1 className="brand">
          Adgen<span>Studio</span>
        </h1>
        <p className="muted">
          {mode === "login" ? "Sign in to your workspace." : "Create your account (invite only)."}
        </p>
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
            minLength={mode === "register" ? 10 : undefined}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {mutation.error && (
          <p className="error" role="alert">
            {mutation.error.message}
          </p>
        )}
        <button className="btn primary" disabled={mutation.isPending}>
          {mode === "login" ? "Sign in" : "Create account"}
        </button>
        <p className="muted small">
          {mode === "login" ? (
            <>
              Invited? <Link to="/register">Create your account</Link>
            </>
          ) : (
            <>
              Already registered? <Link to="/login">Sign in</Link>
            </>
          )}
        </p>
      </form>
    </div>
  );
}
