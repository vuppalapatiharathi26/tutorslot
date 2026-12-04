import { useEffect, useMemo, useState, type FormEvent } from "react";
import { apiRequest, getErrorMessage } from "../api";
import type {
  Booking,
  BookingList,
  PaymentOrder,
  Slot,
  Subject,
  TutorProfile,
  UserProfile,
} from "../types";

interface StudentWorkspaceProps {
  token: string;
  user: UserProfile;
}

interface RazorpayOptions {
  key: string;
  amount: number;
  currency: string;
  name: string;
  description: string;
  order_id: string;
  prefill: { name: string; email: string };
  handler: () => void;
  modal: { ondismiss: () => void };
}

interface RazorpayInstance {
  open: () => void;
  on: (event: "payment.failed", callback: (response: {
    error?: { description?: string };
  }) => void) => void;
}

declare global {
  interface Window {
    Razorpay?: new (options: RazorpayOptions) => RazorpayInstance;
  }
}

function localDate(daysFromToday: number, timeZone: string): string {
  const today = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  const date = new Date(`${today}T00:00:00Z`);
  date.setUTCDate(date.getUTCDate() + daysFromToday);
  return date.toISOString().slice(0, 10);
}

function formatDateTime(value: string, timeZone: string): string {
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone,
  }).format(new Date(value));
}

function formatRupees(paise: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(paise / 100);
}

async function loadRazorpay(): Promise<void> {
  if (window.Razorpay) return;
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve();
    script.onerror = () => reject(new Error("Could not load Razorpay Checkout."));
    document.body.appendChild(script);
  });
  if (!window.Razorpay) {
    throw new Error("Razorpay Checkout did not initialize.");
  }
}

export default function StudentWorkspace({
  token,
  user,
}: StudentWorkspaceProps) {
  const [tutors, setTutors] = useState<TutorProfile[]>([]);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [selectedTutor, setSelectedTutor] = useState<TutorProfile | null>(null);
  const [slots, setSlots] = useState<Slot[]>([]);
  const [selectedSlot, setSelectedSlot] = useState<Slot | null>(null);
  const [search, setSearch] = useState("");
  const [subjectId, setSubjectId] = useState("");
  const [duration, setDuration] = useState<30 | 60 | 90>(60);
  const [startDate, setStartDate] = useState(() => localDate(0, user.timezone));
  const [endDate, setEndDate] = useState(() => localDate(7, user.timezone));
  const [slotTimezone, setSlotTimezone] = useState(user.timezone);
  const [activeBooking, setActiveBooking] = useState<Booking | null>(null);
  const [paymentOrder, setPaymentOrder] = useState<PaymentOrder | null>(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [showBookings, setShowBookings] = useState(false);

  async function loadBookings() {
    const result = await apiRequest<BookingList>("/bookings/me", { token });
    setBookings(result.bookings);
  }

  async function loadDirectory() {
    const [tutorResult, subjectResult] = await Promise.all([
      apiRequest<TutorProfile[]>("/tutors?limit=50"),
      apiRequest<Subject[]>("/subjects"),
    ]);
    setTutors(tutorResult);
    setSubjects(subjectResult);
  }

  useEffect(() => {
    let active = true;
    Promise.all([loadDirectory(), loadBookings()])
      .catch((loadError: unknown) => {
        if (active) setError(getErrorMessage(loadError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  const visibleTutors = useMemo(() => {
    const normalized = search.trim().toLocaleLowerCase();
    return tutors.filter((tutor) => {
      const matchesSearch =
        !normalized ||
        `${tutor.full_name} ${tutor.headline ?? ""} ${tutor.subjects.join(" ")}`
          .toLocaleLowerCase()
          .includes(normalized);
      const selectedSubject = subjects.find(
        (subject) => String(subject.id) === subjectId,
      );
      return (
        matchesSearch &&
        (!selectedSubject || tutor.subjects.includes(selectedSubject.name))
      );
    });
  }, [search, subjectId, subjects, tutors]);

  async function searchSlots(tutor: TutorProfile) {
    setSelectedTutor(tutor);
    setSelectedSlot(null);
    setSlots([]);
    setError("");
    setMessage("");
    setWorking(true);
    try {
      const query = new URLSearchParams({
        start_date: startDate,
        end_date: endDate,
        duration_minutes: String(duration),
      });
      const result = await apiRequest<{ slots: Slot[]; timezone: string }>(
        `/tutors/${tutor.tutor_id}/slots?${query}`,
      );
      setSlots(result.slots);
      setSlotTimezone(result.timezone);
      if (result.slots.length === 0) setMessage("No times available for those dates.");
    } catch (slotError: unknown) {
      setError(getErrorMessage(slotError));
    } finally {
      setWorking(false);
    }
  }

  async function createHold() {
    if (!selectedTutor || !selectedSlot) return;
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const result = await apiRequest<Booking>("/bookings/holds", {
        method: "POST",
        token,
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: {
          tutor_id: selectedTutor.tutor_id,
          starts_at: selectedSlot.starts_at,
          duration_minutes: duration,
        },
      });
      setActiveBooking(result);
      setPaymentOrder(null);
      await loadBookings();
      setMessage("Your lesson time is held for 10 minutes. Create a payment order to continue.");
    } catch (holdError: unknown) {
      setError(getErrorMessage(holdError));
    } finally {
      setWorking(false);
    }
  }

  async function createPaymentOrder() {
    if (!activeBooking) return;
    setWorking(true);
    setError("");
    try {
      const order = await apiRequest<PaymentOrder>(
        `/bookings/${activeBooking.id}/payment-order`,
        { method: "POST", token },
      );
      setPaymentOrder(order);
      setMessage("Secure payment order created. Complete payment before the hold expires.");
    } catch (paymentError: unknown) {
      setError(getErrorMessage(paymentError));
    } finally {
      setWorking(false);
    }
  }

  async function openCheckout() {
    if (!paymentOrder) return;
    setWorking(true);
    setError("");
    try {
      await loadRazorpay();
      if (!window.Razorpay) throw new Error("Razorpay Checkout is unavailable.");
      const checkout = new window.Razorpay({
        key: paymentOrder.key_id,
        amount: paymentOrder.amount_paise,
        currency: paymentOrder.currency,
        name: "TutorSlot",
        description: "Tutor lesson",
        order_id: paymentOrder.order_id,
        prefill: { name: user.full_name, email: user.email },
        handler: () => {
          setMessage(
            "Payment submitted. The booking becomes confirmed only after the backend verifies Razorpay’s webhook. Refresh lessons in a moment.",
          );
          void loadBookings().catch((loadError: unknown) =>
            setError(getErrorMessage(loadError)),
          );
        },
        modal: {
          ondismiss: () => setMessage("Checkout closed. Your hold may still be active."),
        },
      });
      checkout.on("payment.failed", (response) => {
        setError(response.error?.description ?? "Payment did not complete.");
      });
      checkout.open();
    } catch (checkoutError: unknown) {
      setError(getErrorMessage(checkoutError));
    } finally {
      setWorking(false);
    }
  }

  async function refresh() {
    setWorking(true);
    setError("");
    try {
      await loadBookings();
      setMessage("Lessons refreshed.");
    } catch (loadError: unknown) {
      setError(getErrorMessage(loadError));
    } finally {
      setWorking(false);
    }
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    void apiRequest<TutorProfile[]>(
      `/tutors?${new URLSearchParams({
        ...(search.trim() ? { search: search.trim() } : {}),
        ...(subjectId ? { subject_id: subjectId } : {}),
        limit: "50",
      })}`,
    )
      .then(setTutors)
      .catch((searchError: unknown) => setError(getErrorMessage(searchError)));
  }

  return (
    <main className="workspace">
      <section className="welcome-row">
        <div>
          <span className="section-kicker">STUDENT SPACE</span>
          <h1>Find a tutor. Book a lesson.</h1>
          <p>Browse published tutor profiles and book an available time.</p>
        </div>
        <p className="field-hint">Available times are shown in {slotTimezone}.</p>
        <button
          className="button button-secondary"
          onClick={() => setShowBookings((shown) => !shown)}
          type="button"
        >
          {showBookings ? "Browse tutors" : `My lessons${bookings.length ? ` · ${bookings.length}` : ""}`}
        </button>
      </section>

      {error && <p className="alert alert-error" role="alert">{error}</p>}
      {message && <p className="alert alert-success" role="status">{message}</p>}

      {showBookings ? (
        <section className="panel">
          <div className="panel-heading">
            <div>
              <span className="section-kicker">YOUR SCHEDULE</span>
              <h2>My lessons</h2>
            </div>
            <button className="button button-quiet" onClick={() => void refresh()} disabled={working}>
              Refresh
            </button>
          </div>
          {bookings.length === 0 ? (
            <p className="empty-state">No lessons or active holds yet. Find a tutor to get started.</p>
          ) : (
            <div className="booking-list">
              {bookings.map((booking) => (
                <article className="booking-row" key={booking.id}>
                  <div>
                    <strong>{formatDateTime(booking.starts_at, user.timezone)}</strong>
                    <span>{booking.duration_minutes} min · Tutor {booking.tutor_id.slice(0, 8)}</span>
                  </div>
                  <div className="booking-meta">
                    <strong>{formatRupees(booking.amount_due_paise)}</strong>
                    <span className={`status-label ${booking.status}`}>{booking.status.replace("_", " ")}</span>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : (
        <>
          <form className="search-bar panel" onSubmit={submitSearch}>
            <label>
              Search tutors
              <input
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Name, subject, or teaching style"
                value={search}
              />
            </label>
            <label>
              Subject
              <select onChange={(event) => setSubjectId(event.target.value)} value={subjectId}>
                <option value="">All subjects</option>
                {subjects.map((subject) => (
                  <option key={subject.id} value={subject.id}>{subject.name}</option>
                ))}
              </select>
            </label>
            <button className="button button-primary" type="submit">Search tutors</button>
          </form>

          {loading ? (
            <p className="empty-state">Loading tutors and subjects…</p>
          ) : visibleTutors.length === 0 ? (
            <section className="panel empty-state">
              <strong>No published tutors found.</strong>
              <span>Approved tutors appear here after they publish their profiles.</span>
            </section>
          ) : (
            <section className="tutor-grid">
              {visibleTutors.map((tutor) => (
                <article className="tutor-card" key={tutor.tutor_id}>
                  <div className="tutor-avatar" aria-hidden="true">
                    {tutor.full_name.slice(0, 1).toUpperCase()}
                  </div>
                  <div className="tutor-card-title">
                    <h2>{tutor.full_name}</h2>
                    <p>{tutor.headline}</p>
                  </div>
                  <div className="subject-tags">
                    {tutor.subjects.map((subject) => <span key={subject}>{subject}</span>)}
                  </div>
                  <p className="tutor-bio">{tutor.bio}</p>
                  <div className="tutor-card-footer">
                    <span className="rate">{formatRupees(tutor.hourly_rate_paise)} <small>/ hour</small></span>
                    <button className="button button-secondary" onClick={() => void searchSlots(tutor)} disabled={working}>
                      View times
                    </button>
                  </div>
                  {tutor.rating_avg !== null && (
                    <span className="rating">★ {tutor.rating_avg.toFixed(1)} ({tutor.rating_count})</span>
                  )}
                  {selectedTutor?.tutor_id === tutor.tutor_id && (
                    <div className="slot-panel">
                      <div className="slot-filter">
                        <label>
                          From
                          <input type="date" min={localDate(0, user.timezone)} value={startDate} onChange={(event) => setStartDate(event.target.value)} />
                        </label>
                        <label>
                          To
                          <input type="date" min={startDate} value={endDate} onChange={(event) => setEndDate(event.target.value)} />
                        </label>
                        <label>
                          Lesson
                          <select value={duration} onChange={(event) => setDuration(Number(event.target.value) as 30 | 60 | 90)}>
                            <option value={30}>30 minutes</option>
                            <option value={60}>60 minutes</option>
                            <option value={90}>90 minutes</option>
                          </select>
                        </label>
                        <button className="button button-quiet" onClick={() => void searchSlots(tutor)} type="button" disabled={working}>
                          Find times
                        </button>
                      </div>
                      <div className="slot-list">
                        {slots.map((slot) => (
                          <button
                            className={`slot-option ${selectedSlot?.starts_at === slot.starts_at ? "selected" : ""}`}
                            key={slot.starts_at}
                            onClick={() => setSelectedSlot(slot)}
                            type="button"
                          >
                            {formatDateTime(slot.starts_at, slotTimezone)}
                          </button>
                        ))}
                        {slots.length === 0 && <span className="field-hint">Search a date range to see open lesson times.</span>}
                      </div>
                      {selectedSlot && (
                        <div className="hold-action">
                          <span>{duration} minutes · {formatRupees(Math.round(tutor.hourly_rate_paise * duration / 60))}</span>
                          <button className="button button-primary" onClick={() => void createHold()} disabled={working}>
                            {working ? "Working…" : "Hold this time"}
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </article>
              ))}
            </section>
          )}
        </>
      )}

      {activeBooking && !showBookings && (
        <section className="payment-panel">
          <div>
            <span className="section-kicker">10-MINUTE HOLD</span>
            <h2>Continue with your booking</h2>
            <p>{formatDateTime(activeBooking.starts_at, user.timezone)} · {formatRupees(activeBooking.amount_due_paise)}</p>
            {activeBooking.hold_expires_at && (
              <span className="field-hint">Hold expires {formatDateTime(activeBooking.hold_expires_at, user.timezone)}</span>
            )}
          </div>
          {!paymentOrder ? (
            <button className="button button-primary" onClick={() => void createPaymentOrder()} disabled={working}>
              Create payment order
            </button>
          ) : (
            <button className="button button-primary" onClick={() => void openCheckout()} disabled={working}>
              {working ? "Opening checkout…" : "Pay with Razorpay"}
            </button>
          )}
        </section>
      )}
    </main>
  );
}
