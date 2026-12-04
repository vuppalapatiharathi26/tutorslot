import { useEffect, useState, type FormEvent } from "react";
import { apiRequest, getErrorMessage } from "../api";

type AuthMode = "login" | "student" | "tutor";

function modeFromPath(pathname: string): AuthMode {
  if (pathname === "/register") return "student";
  if (pathname === "/tutor/apply") return "tutor";
  return "login";
}

interface AuthPageProps {
  initialError: string;
  onAuthenticated: (token: string) => Promise<void>;
}

export default function AuthPage({
  initialError,
  onAuthenticated,
}: AuthPageProps) {
  const [mode, setMode] = useState<AuthMode>(() =>
    modeFromPath(window.location.pathname),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [headline, setHeadline] = useState("");
  const [bio, setBio] = useState("");
  const [rateRupees, setRateRupees] = useState("500");
  const [languages, setLanguages] = useState("");
  const [qualifications, setQualifications] = useState("");
  const [experienceYears, setExperienceYears] = useState("");

  useEffect(() => {
    if (initialError) setError(initialError);
  }, [initialError]);

  useEffect(() => {
    function syncModeWithPath() {
      setMode(modeFromPath(window.location.pathname));
      setError("");
    }
    window.addEventListener("popstate", syncModeWithPath);
    return () => window.removeEventListener("popstate", syncModeWithPath);
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (mode === "login") {
        const result = await apiRequest<{ access_token: string }>("/auth/login", {
          method: "POST",
          body: { email, password },
        });
        await onAuthenticated(result.access_token);
      } else if (mode === "student") {
        await apiRequest("/auth/register", {
          method: "POST",
          body: { full_name: fullName, email, password, timezone },
        });
        const result = await apiRequest<{ access_token: string }>(
          "/auth/login",
          {
            method: "POST",
            body: { email, password },
          },
        );
        await onAuthenticated(result.access_token);
      } else {
        const rate = Number(rateRupees);
        if (!Number.isFinite(rate) || rate <= 0) {
          throw new Error("Enter a valid hourly rate in rupees.");
        }
        const result = await apiRequest<{ access_token: string }>(
          "/onboarding/tutors",
          {
            method: "POST",
            body: {
              full_name: fullName,
              email,
              password,
              timezone,
              headline,
              bio,
              hourly_rate_paise: Math.round(rate * 100),
              languages: languages
                .split(",")
                .map((language) => language.trim())
                .filter(Boolean),
              qualifications: qualifications || null,
              experience_years:
                experienceYears === "" ? null : Number(experienceYears),
              work_history: [],
            },
          },
        );
        await onAuthenticated(result.access_token);
      }
    } catch (submitError: unknown) {
      setError(getErrorMessage(submitError));
    } finally {
      setBusy(false);
    }
  }

  function changeMode(nextMode: AuthMode) {
    setMode(nextMode);
    setError("");
    const path =
      nextMode === "student"
        ? "/register"
        : nextMode === "tutor"
          ? "/tutor/apply"
          : "/login";
    window.history.pushState(null, "", path);
  }

  return (
    <main className="auth-layout">
      <section className="auth-brand-panel">
        <a className="brand brand-light" href="/" aria-label="TutorSlot home">
          <span className="brand-mark">T</span>
          <span>TutorSlot</span>
        </a>
        <div className="auth-message">
          <p className="eyebrow">PERSONALIZED LEARNING STARTS HERE</p>
          <h1>Make room<br />for what’s next.</h1>
          <p>
            Discover trusted tutors, build a teaching practice, and make every
            lesson count.
          </p>
        </div>
        <span className="brand-footnote">A little more learning, every day.</span>
      </section>

      <section className="auth-content">
        <div className="auth-card">
          <div className="auth-heading">
            <span className="section-kicker">WELCOME TO TUTORSLOT</span>
            <h2>
              {mode === "login"
                ? "Welcome back"
                : mode === "student"
                  ? "Create your student account"
                  : "Apply to teach"}
            </h2>
            <p>
              {mode === "login"
                ? "Sign in to continue to your learning space."
                : mode === "student"
                  ? "Join TutorSlot and find your next great lesson."
                  : "Submit your tutor profile for owner review."}
            </p>
          </div>

          <div className="auth-tabs" role="tablist" aria-label="Account options">
            <button
              className={mode === "login" ? "selected" : ""}
              onClick={() => changeMode("login")}
              role="tab"
              aria-selected={mode === "login"}
              type="button"
            >
              Sign in
            </button>
            <button
              className={mode === "student" ? "selected" : ""}
              onClick={() => changeMode("student")}
              role="tab"
              aria-selected={mode === "student"}
              type="button"
            >
              Student
            </button>
            <button
              className={mode === "tutor" ? "selected" : ""}
              onClick={() => changeMode("tutor")}
              role="tab"
              aria-selected={mode === "tutor"}
              type="button"
            >
              Tutor
            </button>
          </div>

          <form className="form-stack" onSubmit={submit}>
            {mode !== "login" && (
              <label>
                Full name
                <input
                  autoComplete="name"
                  minLength={2}
                  maxLength={120}
                  onChange={(event) => setFullName(event.target.value)}
                  required
                  value={fullName}
                />
              </label>
            )}
            <label>
              Email
              <input
                autoComplete="email"
                onChange={(event) => setEmail(event.target.value)}
                required
                type="email"
                value={email}
              />
            </label>
            <label>
              Password
              <input
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                minLength={mode === "login" ? undefined : 8}
                onChange={(event) => setPassword(event.target.value)}
                required
                type="password"
                value={password}
              />
            </label>
            {mode !== "login" && (
              <label>
                Time zone
                <input
                  onChange={(event) => setTimezone(event.target.value)}
                  required
                  value={timezone}
                />
              </label>
            )}
            {mode === "tutor" && (
              <>
                <label>
                  Profile headline
                  <input
                    maxLength={160}
                    minLength={5}
                    onChange={(event) => setHeadline(event.target.value)}
                    required
                    value={headline}
                  />
                </label>
                <label>
                  About you
                  <textarea
                    maxLength={3000}
                    minLength={20}
                    onChange={(event) => setBio(event.target.value)}
                    required
                    rows={4}
                    value={bio}
                  />
                </label>
                <div className="form-row">
                  <label>
                    Hourly rate (₹)
                    <input
                      min="1"
                      onChange={(event) => setRateRupees(event.target.value)}
                      required
                      step="1"
                      type="number"
                      value={rateRupees}
                    />
                  </label>
                  <label>
                    Experience (years)
                    <input
                      min="0"
                      onChange={(event) => setExperienceYears(event.target.value)}
                      type="number"
                      value={experienceYears}
                    />
                  </label>
                </div>
                <label>
                  Languages <span className="field-hint">Comma-separated</span>
                  <input
                    onChange={(event) => setLanguages(event.target.value)}
                    placeholder="English, Hindi"
                    value={languages}
                  />
                </label>
                <label>
                  Qualifications <span className="field-hint">Optional</span>
                  <textarea
                    maxLength={2000}
                    onChange={(event) => setQualifications(event.target.value)}
                    rows={2}
                    value={qualifications}
                  />
                </label>
              </>
            )}

            {error && <p className="alert alert-error" role="alert">{error}</p>}
            <button className="button button-primary button-wide" disabled={busy}>
              {busy
                ? "Please wait…"
                : mode === "login"
                  ? "Sign in"
                  : mode === "student"
                    ? "Create student account"
                    : "Submit tutor application"}
            </button>
          </form>

          <p className="auth-api-note">
            Your account and session are handled by the TutorSlot API.
          </p>
          <p className="auth-switch">
            {mode === "login" ? (
              <>
                New to TutorSlot?{" "}
                <a
                  href="/register"
                  onClick={(event) => {
                    event.preventDefault();
                    changeMode("student");
                  }}
                >
                  Create a student account
                </a>
              </>
            ) : (
              <>
                Already have an account?{" "}
                <a
                  href="/login"
                  onClick={(event) => {
                    event.preventDefault();
                    changeMode("login");
                  }}
                >
                  Sign in
                </a>
              </>
            )}
          </p>
        </div>
      </section>
    </main>
  );
}
