import { useEffect, useState } from "react";

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

type ApiStatus = "checking" | "online" | "offline";

export default function App() {
  const [apiStatus, setApiStatus] = useState<ApiStatus>("checking");

  useEffect(() => {
    const controller = new AbortController();

    fetch(`${apiBaseUrl}/health`, { signal: controller.signal })
      .then((response) => {
        setApiStatus(response.ok ? "online" : "offline");
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setApiStatus("offline");
        }
      });

    return () => controller.abort();
  }, []);

  return (
    <main className="page">
      <nav className="nav">
        <a className="brand" href="/" aria-label="TutorSlot home">
          <span className="brand-mark">T</span>
          <span>TutorSlot</span>
        </a>
        <span className="nav-note">A little more learning, every day.</span>
      </nav>

      <section className="hero">
        <p className="eyebrow">PERSONALIZED LEARNING STARTS HERE</p>
        <h1>Find your next<br />great lesson.</h1>
        <p className="intro">
          Meet expert tutors, discover the right subject, and make time for
          learning that moves you forward.
        </p>
        <div className="status-card" role="status">
          <span className={`status-dot ${apiStatus}`} />
          <span>
            API {apiStatus === "checking" ? "checking…" : apiStatus}
          </span>
          <a href={`${apiBaseUrl}/docs`} target="_blank" rel="noreferrer">
            Explore API
          </a>
        </div>
      </section>

      <footer>
        <span>Built for curious minds.</span>
        <span>Learn at your pace.</span>
      </footer>
    </main>
  );
}
