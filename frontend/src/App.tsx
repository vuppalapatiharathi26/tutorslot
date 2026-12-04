import { useEffect, useState } from "react";
import { apiRequest, getErrorMessage, HEALTH_URL } from "./api";
import AuthPage from "./pages/AuthPage";
import OwnerWorkspace from "./pages/OwnerWorkspace";
import StudentWorkspace from "./pages/StudentWorkspace";
import TutorWorkspace from "./pages/TutorWorkspace";
import type { UserProfile } from "./types";

type ApiStatus = "checking" | "online" | "offline";
type OwnerView = "applications" | "tutors" | "payments" | "subjects";

const TOKEN_KEY = "tutorslot.access_token";

export default function App() {
  const [token, setToken] = useState(
    () => window.localStorage.getItem(TOKEN_KEY) ?? "",
  );
  const [user, setUser] = useState<UserProfile | null>(null);
  const [booting, setBooting] = useState(Boolean(token));
  const [apiStatus, setApiStatus] = useState<ApiStatus>("checking");
  const [ownerView, setOwnerView] = useState<OwnerView>("applications");
  const [sessionError, setSessionError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetch(HEALTH_URL, { signal: controller.signal })
      .then((response) => setApiStatus(response.ok ? "online" : "offline"))
      .catch(() => {
        if (!controller.signal.aborted) setApiStatus("offline");
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!token) return;
    let active = true;
    apiRequest<UserProfile>("/auth/me", { token })
      .then((profile) => {
        if (active) setUser(profile);
      })
      .catch((error: unknown) => {
        if (!active) return;
        window.localStorage.removeItem(TOKEN_KEY);
        setToken("");
        setSessionError(
          `Your saved session could not be restored: ${getErrorMessage(error)}`,
        );
      })
      .finally(() => {
        if (active) setBooting(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  async function establishSession(accessToken: string) {
    window.localStorage.setItem(TOKEN_KEY, accessToken);
    setToken(accessToken);
    const profile = await apiRequest<UserProfile>("/auth/me", {
      token: accessToken,
    });
    setUser(profile);
    setSessionError("");
    setOwnerView("applications");
    window.history.replaceState(null, "", "/");
  }

  function signOut() {
    window.localStorage.removeItem(TOKEN_KEY);
    setToken("");
    setUser(null);
    window.history.replaceState(null, "", "/login");
  }

  if (booting) {
    return <main className="loading-screen">Restoring your TutorSlot session…</main>;
  }

  if (!user || !token) {
    return (
      <AuthPage
        initialError={sessionError}
        onAuthenticated={establishSession}
      />
    );
  }

  const roleName =
    user.role === "org_owner"
      ? "Organization owner"
      : user.role === "tutor"
        ? "Tutor"
        : "Student";

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="TutorSlot home">
          <span className="brand-mark">T</span>
          <span>TutorSlot</span>
        </a>
        <div className="topbar-right">
          <span className={`api-pill ${apiStatus}`}>
            <span className="status-dot" />
            API {apiStatus}
          </span>
          <span className="user-chip">
            <strong>{user.full_name}</strong>
            <span>{roleName}</span>
          </span>
          <button className="button button-quiet" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>

      {user.role === "student" && (
        <StudentWorkspace token={token} user={user} />
      )}
      {user.role === "tutor" && (
        <TutorWorkspace token={token} user={user} />
      )}
      {user.role === "org_owner" && (
        <OwnerWorkspace
          token={token}
          activeView={ownerView}
          onViewChange={setOwnerView}
        />
      )}
    </div>
  );
}
