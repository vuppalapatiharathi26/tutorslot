import { useEffect, useState, type FormEvent } from "react";
import { apiRequest, getErrorMessage } from "../api";
import type { TutorApplication } from "../types";

type OwnerView = "applications" | "tutors" | "payments" | "subjects";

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

interface OwnerTutor {
  tutor_id: string;
  full_name: string;
  email: string;
  tutor_status: "pending" | "active" | "rejected" | "suspended";
  is_published: boolean;
  pending_refunds: number;
  pending_emails: number;
}

interface TutorStatusChangeResult {
  tutor_id: string;
  tutor_status: "active" | "suspended";
  is_published: boolean;
  cancelled_lessons: number;
  released_holds: number;
  refunds_requested: number;
  refunds_failed: number;
  emails_sent: number;
  emails_failed: number;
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
  const [tutors, setTutors] = useState<OwnerTutor[]>([]);
  const [paymentReviews, setPaymentReviews] = useState<PaymentReviewItem[]>([]);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [subjectName, setSubjectName] = useState("");
  const [rejectionNotes, setRejectionNotes] = useState<Record<string, string>>({});
  const [suspensionReasons, setSuspensionReasons] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadCurrentView() {
    if (activeView === "applications") {
      setApplications(
        await apiRequest<TutorApplication[]>("/owner/tutor-applications", { token }),
      );
    } else if (activeView === "tutors") {
      setTutors(await apiRequest<OwnerTutor[]>("/owner/tutors", { token }));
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

  async function suspendTutor(tutor: OwnerTutor) {
    if (
      !window.confirm(
        `Suspend ${tutor.full_name}? Future confirmed lessons will be cancelled and full refunds requested. Unpaid holds will be released.`,
      )
    ) {
      return;
    }
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const reason = suspensionReasons[tutor.tutor_id]?.trim() ?? "";
      if (reason.length < 10) {
        throw new Error("Provide a suspension reason of at least 10 characters.");
      }
      const result = await apiRequest<TutorStatusChangeResult>(
        `/owner/tutors/${tutor.tutor_id}/suspend`,
        {
          method: "POST",
          token,
          body: { reason },
        },
      );
      setMessage(
        `Tutor suspended. ${result.cancelled_lessons} future lesson(s) cancelled; ` +
          `${result.refunds_requested} refund(s) requested; ` +
          `${result.emails_sent} email(s) sent; ` +
          `${result.refunds_failed} refund(s) and ${result.emails_failed} email(s) need retry.`,
      );
      await loadCurrentView();
    } catch (suspensionError: unknown) {
      setError(getErrorMessage(suspensionError));
    } finally {
      setWorking(false);
    }
  }

  async function reinstateTutor(tutor: OwnerTutor) {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      await apiRequest<TutorStatusChangeResult>(
        `/owner/tutors/${tutor.tutor_id}/reinstate`,
        { method: "POST", token },
      );
      setMessage("Tutor account reinstated. Their profile remains unpublished until republished.");
      await loadCurrentView();
    } catch (reinstatementError: unknown) {
      setError(getErrorMessage(reinstatementError));
    } finally {
      setWorking(false);
    }
  }

  async function retryTutorOperation(
    tutor: OwnerTutor,
    operation: "refunds" | "notifications",
  ) {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      if (operation === "refunds") {
        const result = await apiRequest<TutorStatusChangeResult>(
          `/owner/tutors/${tutor.tutor_id}/refunds/retry`,
          { method: "POST", token },
        );
        setMessage(
          `${result.refunds_requested} refund retry(ies) attempted; ` +
            `${result.refunds_failed} still need attention.`,
        );
      } else {
        const result = await apiRequest<{ attempted: number; sent: number; failed: number }>(
          `/owner/tutors/${tutor.tutor_id}/notifications/retry`,
          { method: "POST", token },
        );
        setMessage(
          `${result.sent} email(s) sent; ${result.failed} still failed.`,
        );
      }
      await loadCurrentView();
    } catch (retryError: unknown) {
      setError(getErrorMessage(retryError));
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
        <button className={activeView === "tutors" ? "selected" : ""} onClick={() => onViewChange("tutors")}>
          Tutor accounts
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
      ) : activeView === "tutors" ? (
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">ACCOUNT MANAGEMENT</span>
              <h2>Tutor accounts</h2>
            </div>
            <span className="count-badge">{tutors.length}</span>
          </div>
          {tutors.length === 0 ? (
            <p className="empty-state">There are no tutor accounts in your organization.</p>
          ) : (
            <div className="application-list">
              {tutors.map((tutor) => (
                <article className="application-card owner-tutor-card" key={tutor.tutor_id}>
                  <div className="application-card-heading">
                    <div className="tutor-avatar" aria-hidden="true">
                      {tutor.full_name.slice(0, 1).toUpperCase()}
                    </div>
                    <div>
                      <h3>{tutor.full_name}</h3>
                      <span>{tutor.email}</span>
                    </div>
                    <span className={`status-label ${tutor.tutor_status}`}>
                      {tutor.tutor_status}
                    </span>
                  </div>
                  {tutor.tutor_status === "active" ? (
                    <>
                      <p className="field-hint">
                        Suspension hides the profile, cancels upcoming confirmed lessons,
                        releases unpaid holds, requests full refunds, and emails affected
                        users. Past lessons are unchanged.
                      </p>
                      <label>
                        Suspension reason
                        <textarea
                          minLength={10}
                          onChange={(event) =>
                            setSuspensionReasons((current) => ({
                              ...current,
                              [tutor.tutor_id]: event.target.value,
                            }))
                          }
                          required
                          rows={2}
                          value={suspensionReasons[tutor.tutor_id] ?? ""}
                        />
                      </label>
                      <button
                        className="button button-secondary"
                        disabled={
                          working ||
                          (suspensionReasons[tutor.tutor_id]?.trim().length ?? 0) < 10
                        }
                        onClick={() => void suspendTutor(tutor)}
                        type="button"
                      >
                        Suspend tutor
                      </button>
                    </>
                  ) : tutor.tutor_status === "suspended" ? (
                    <>
                      <p className="field-hint">
                        Tutor access is suspended. Cancelled lessons stay cancelled after
                        reinstatement; the profile must be republished separately.
                      </p>
                      <button
                        className="button button-primary"
                        disabled={working}
                        onClick={() => void reinstateTutor(tutor)}
                        type="button"
                      >
                        Reinstate tutor
                      </button>
                    </>
                  ) : (
                    <p className="field-hint">
                      Only active tutors can be suspended. Application status: {tutor.tutor_status}.
                    </p>
                  )}
                  {(tutor.pending_refunds > 0 || tutor.pending_emails > 0) && (
                    <div className="actions-row">
                      {tutor.pending_refunds > 0 && (
                        <button
                          className="button button-secondary"
                          disabled={working}
                          onClick={() => void retryTutorOperation(tutor, "refunds")}
                          type="button"
                        >
                          Retry {tutor.pending_refunds} refund(s)
                        </button>
                      )}
                      {tutor.pending_emails > 0 && (
                        <button
                          className="button button-secondary"
                          disabled={working}
                          onClick={() => void retryTutorOperation(tutor, "notifications")}
                          type="button"
                        >
                          Retry {tutor.pending_emails} email(s)
                        </button>
                      )}
                    </div>
                  )}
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
