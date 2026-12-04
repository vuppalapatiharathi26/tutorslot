import { useEffect, useState, type FormEvent } from "react";
import { apiRequest, getErrorMessage } from "../api";
import type { TutorApplication } from "../types";

type OwnerView = "applications" | "payments" | "subjects";

interface OwnerWorkspaceProps {
  token: string;
  activeView: OwnerView;
  onViewChange: (view: OwnerView) => void;
}

interface PaymentReviewItem {
  event_id: string;
  event_type: string;
  booking_id: string | null;
  payment_id: string | null;
  outcome: "refund_required" | "review_required" | "unmatched";
  received_at: string;
  student_email: string | null;
}

interface Subject {
  id: number;
  name: string;
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

export default function OwnerWorkspace({
  token,
  activeView,
  onViewChange,
}: OwnerWorkspaceProps) {
  const [applications, setApplications] = useState<TutorApplication[]>([]);
  const [paymentReviews, setPaymentReviews] = useState<PaymentReviewItem[]>([]);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [subjectName, setSubjectName] = useState("");
  const [rejectionNotes, setRejectionNotes] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadCurrentView() {
    if (activeView === "applications") {
      setApplications(
        await apiRequest<TutorApplication[]>("/owner/tutor-applications", { token }),
      );
    } else if (activeView === "payments") {
      setPaymentReviews(
        await apiRequest<PaymentReviewItem[]>("/owner/payments/review", { token }),
      );
    } else {
      setSubjects(await apiRequest<Subject[]>("/subjects"));
    }
  }

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    loadCurrentView()
      .catch((loadError: unknown) => {
        if (active) setError(getErrorMessage(loadError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [activeView, token]);

  async function decide(applicationId: string, decision: "approved" | "rejected") {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const decisionNote = rejectionNotes[applicationId]?.trim();
      if (decision === "rejected" && (!decisionNote || decisionNote.length < 10)) {
        throw new Error("Provide a rejection reason of at least 10 characters.");
      }
      await apiRequest(`/owner/tutor-applications/${applicationId}/decision`, {
        method: "POST",
        token,
        body: {
          status: decision,
          decision_note: decision === "rejected" ? decisionNote : null,
        },
      });
      setMessage(`Application ${decision}.`);
      await loadCurrentView();
    } catch (decisionError: unknown) {
      setError(getErrorMessage(decisionError));
    } finally {
      setWorking(false);
    }
  }

  async function createSubject(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const created = await apiRequest<Subject>("/owner/subjects", {
        method: "POST",
        token,
        body: { name: subjectName },
      });
      setSubjects((current) =>
        [...current, created].sort((first, second) =>
          first.name.localeCompare(second.name),
        ),
      );
      setSubjectName("");
      setMessage(`${created.name} added to the subject catalog.`);
    } catch (subjectError: unknown) {
      setError(getErrorMessage(subjectError));
    } finally {
      setWorking(false);
    }
  }

  return (
    <main className="workspace">
      <section className="welcome-row">
        <div>
          <span className="section-kicker">ORGANIZATION OWNER</span>
          <h1>Keep the learning community moving.</h1>
          <p>Review tutor applications and maintain the learning catalog.</p>
        </div>
      </section>

      <nav className="workspace-tabs" aria-label="Owner workspace">
        <button className={activeView === "applications" ? "selected" : ""} onClick={() => onViewChange("applications")}>
          Tutor applications
        </button>
        <button className={activeView === "payments" ? "selected" : ""} onClick={() => onViewChange("payments")}>
          Payment review
        </button>
        <button className={activeView === "subjects" ? "selected" : ""} onClick={() => onViewChange("subjects")}>
          Subjects
        </button>
      </nav>

      {error && <p className="alert alert-error" role="alert">{error}</p>}
      {message && <p className="alert alert-success" role="status">{message}</p>}
      {loading ? (
        <section className="panel empty-state">Loading owner tools…</section>
      ) : activeView === "applications" ? (
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">REVIEW QUEUE</span>
              <h2>Pending tutor applications</h2>
            </div>
            <span className="count-badge">{applications.length}</span>
          </div>
          {applications.length === 0 ? (
            <p className="empty-state">There are no pending tutor applications.</p>
          ) : (
            <div className="application-list">
              {applications.map((application) => (
                <article className="application-card" key={application.application_id}>
                  <div className="application-card-heading">
                    <div className="tutor-avatar" aria-hidden="true">
                      {application.full_name.slice(0, 1).toUpperCase()}
                    </div>
                    <div>
                      <h3>{application.full_name}</h3>
                      <span>{application.email} · Submitted {formatDate(application.submitted_at)}</span>
                    </div>
                  </div>
                  <details>
                    <summary>View application details</summary>
                    <pre className="details-json">{JSON.stringify(application.details, null, 2)}</pre>
                  </details>
                  <label>
                    Rejection reason <span className="field-hint">Required only when rejecting · 10 characters minimum</span>
                    <textarea
                      onChange={(event) =>
                        setRejectionNotes((current) => ({
                          ...current,
                          [application.application_id]: event.target.value,
                        }))
                      }
                      rows={2}
                      value={rejectionNotes[application.application_id] ?? ""}
                    />
                  </label>
                  <div className="actions-row">
                    <button className="button button-secondary" disabled={working} onClick={() => void decide(application.application_id, "rejected")}>
                      Reject application
                    </button>
                    <button className="button button-primary" disabled={working} onClick={() => void decide(application.application_id, "approved")}>
                      Approve tutor
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : activeView === "payments" ? (
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">PAYMENT OPERATIONS</span>
              <h2>Events requiring review</h2>
            </div>
            <span className="count-badge">{paymentReviews.length}</span>
          </div>
          {paymentReviews.length === 0 ? (
            <p className="empty-state">No payment events currently require review.</p>
          ) : (
            <div className="booking-list">
              {paymentReviews.map((item) => (
                <article className="booking-row payment-review-row" key={item.event_id}>
                  <div>
                    <strong>{item.event_type}</strong>
                    <span>{item.student_email ?? "Unmatched student"} · {formatDate(item.received_at)}</span>
                    <span>Event {item.event_id}</span>
                  </div>
                  <div className="booking-meta">
                    <span className={`status-label ${item.outcome}`}>{item.outcome.replace("_", " ")}</span>
                    {item.payment_id && <span>Payment {item.payment_id}</span>}
                    {item.booking_id && <span>Booking {item.booking_id.slice(0, 8)}</span>}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : (
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">LEARNING CATALOG</span>
              <h2>Manage subjects</h2>
            </div>
            <span className="count-badge">{subjects.length}</span>
          </div>
          <form className="inline-form subject-form" onSubmit={(event) => void createSubject(event)}>
            <label>
              New subject
              <input
                maxLength={80}
                minLength={2}
                onChange={(event) => setSubjectName(event.target.value)}
                required
                value={subjectName}
              />
            </label>
            <button className="button button-primary" disabled={working}>Add subject</button>
          </form>
          {subjects.length === 0 ? (
            <p className="empty-state">No catalog subjects yet.</p>
          ) : (
            <div className="subject-list">
              {subjects.map((subject) => <span className="subject-item" key={subject.id}>{subject.name}</span>)}
            </div>
          )}
        </section>
      )}
    </main>
  );
}
