import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { ApiError, apiRequest, getErrorMessage } from "../api";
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

const BOOKING_PAGE_SIZE = 20;

function mergeBookingPages(fresh: Booking[], existing: Booking[]): Booking[] {
  const freshIds = new Set(fresh.map((booking) => booking.id));
  return [...fresh, ...existing.filter((booking) => !freshIds.has(booking.id))];
}

interface RazorpayOptions {
  key: string;
  amount: number;
  currency: string;
  name: string;
  description: string;
  order_id: string;
  prefill: { name: string; email: string };
  handler: (response: RazorpaySuccessResponse) => void;
  modal: { ondismiss: () => void };
}

interface RazorpaySuccessResponse {
  razorpay_order_id: string;
  razorpay_payment_id: string;
  razorpay_signature: string;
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
  const [bookingTotal, setBookingTotal] = useState(0);
  const [selectedTutor, setSelectedTutor] = useState<TutorProfile | null>(null);
  const [profileDetail, setProfileDetail] = useState<TutorProfile | null>(null);
  const [profileDetailLoading, setProfileDetailLoading] = useState(false);
  const profileDetailRequestId = useRef(0);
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
  const [checkoutResponse, setCheckoutResponse] =
    useState<RazorpaySuccessResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [showBookings, setShowBookings] = useState(false);

  async function loadBookings(restorePending = false) {
    const limit = Math.min(
      Math.max(BOOKING_PAGE_SIZE, bookings.length),
      100,
    );
    const query = new URLSearchParams({ limit: String(limit), offset: "0" });
    const result = await apiRequest<BookingList>(`/bookings/me?${query}`, {
      token,
    });
    setBookings((current) => mergeBookingPages(result.bookings, current));
    setBookingTotal(result.total);
    setActiveBooking((current) => {
      const currentBooking = current
        ? result.bookings.find((booking) => booking.id === current.id)
        : undefined;
      if (currentBooking?.status === "pending_payment") return currentBooking;
      if (restorePending) {
        return (
          result.bookings.find(
            (booking) =>
              booking.status === "pending_payment" &&
              booking.hold_expires_at !== null &&
              new Date(booking.hold_expires_at).getTime() > Date.now(),
          ) ?? null
        );
      }
      return null;
    });
  }

  async function loadMoreBookings() {
    setWorking(true);
    setError("");
    try {
      const query = new URLSearchParams({
        limit: String(BOOKING_PAGE_SIZE),
        offset: String(bookings.length),
      });
      const result = await apiRequest<BookingList>(`/bookings/me?${query}`, {
        token,
      });
      setBookings((current) => mergeBookingPages(current, result.bookings));
      setBookingTotal(result.total);
    } catch (loadError: unknown) {
      setError(getErrorMessage(loadError));
    } finally {
      setWorking(false);
    }
  }

  async function cancelBooking(booking: Booking) {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const result = await apiRequest<{
        booking_id: string;
        booking_status: "cancelled";
        payment_status: Booking["payment_status"];
        emails_sent: number;
        emails_failed: number;
      }>(`/bookings/${booking.id}/cancel`, {
        method: "POST",
        token,
      });
      const cancellingActiveBooking = activeBooking?.id === booking.id;
      await loadBookings();
      if (cancellingActiveBooking) {
        setActiveBooking(null);
        setPaymentOrder(null);
        setCheckoutResponse(null);
      }
      const cancellationMessage =
        result.payment_status === "refund_pending"
          ? "Lesson cancelled. A full refund was requested through Razorpay."
          : result.payment_status === "refunded"
            ? "Lesson cancelled and the full refund has been processed."
            : result.payment_status === "refund_required"
              ? "Lesson cancelled. The organization owner needs to follow up on your refund."
              : "Booking hold cancelled. If a payment was captured in the meantime, the payment system will flag it for refund.";
      setMessage(
        result.emails_failed > 0
          ? `${cancellationMessage} Email delivery failed; the organization owner can retry the alerts.`
          : cancellationMessage,
      );
    } catch (cancelError: unknown) {
      setError(getErrorMessage(cancelError));
    } finally {
      setWorking(false);
    }
  }

  function resumeBooking(booking: Booking) {
    setActiveBooking(booking);
    setPaymentOrder(null);
    setCheckoutResponse(null);
    setShowBookings(false);
    setError("");
    setMessage("Resume payment before this booking hold expires.");
  }

  async function findAnotherTime(booking: Booking) {
    const tutor = tutors.find((item) => item.tutor_id === booking.tutor_id);
    if (!tutor) {
      setShowBookings(false);
      setError("This tutor is no longer available. Choose another tutor to book a lesson.");
      return;
    }
    setShowBookings(false);
    setActiveBooking(null);
    setPaymentOrder(null);
    setCheckoutResponse(null);
    await searchSlots(tutor);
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
    Promise.all([loadDirectory(), loadBookings(true)])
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

  useEffect(() => {
    let active = true;
    const refreshBookings = async () => {
      try {
        const limit = Math.min(
          Math.max(BOOKING_PAGE_SIZE, bookings.length),
          100,
        );
        const query = new URLSearchParams({ limit: String(limit), offset: "0" });
        const result = await apiRequest<BookingList>(`/bookings/me?${query}`, {
          token,
        });
        if (active) {
          setBookings((current) => mergeBookingPages(result.bookings, current));
          setBookingTotal(result.total);
        }
      } catch (loadError: unknown) {
        if (active) setError(getErrorMessage(loadError));
      }
    };
    const intervalId = window.setInterval(() => {
      void refreshBookings();
    }, 15000);
    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, [token, bookings.length]);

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

  async function viewTutorProfile(tutorId: string) {
    const requestId = ++profileDetailRequestId.current;
    setProfileDetail(null);
    setProfileDetailLoading(true);
    setError("");
    try {
      const profile = await apiRequest<TutorProfile>(`/tutors/${tutorId}`);
      if (profileDetailRequestId.current === requestId) {
        setProfileDetail(profile);
      }
    } catch (profileError: unknown) {
      if (profileDetailRequestId.current === requestId) {
        setError(getErrorMessage(profileError));
      }
    } finally {
      if (profileDetailRequestId.current === requestId) {
        setProfileDetailLoading(false);
      }
    }
  }

  function closeTutorProfile() {
    profileDetailRequestId.current += 1;
    setProfileDetail(null);
    setProfileDetailLoading(false);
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
      setCheckoutResponse(null);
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
      setCheckoutResponse(null);
      setMessage("Secure payment order created. Complete payment before the hold expires.");
    } catch (paymentError: unknown) {
      if (paymentError instanceof ApiError && paymentError.status === 409) {
        setActiveBooking(null);
        setPaymentOrder(null);
        setMessage("This booking hold has expired or is no longer awaiting payment. Refresh your lessons and choose another available time.");
        await loadBookings().catch((loadError: unknown) =>
          setError(getErrorMessage(loadError)),
        );
      } else {
        setError(getErrorMessage(paymentError));
      }
    } finally {
      setWorking(false);
    }
  }

  async function verifyCheckoutPayment(response: RazorpaySuccessResponse) {
    if (!activeBooking) return;
    setCheckoutResponse(response);
    setWorking(true);
    setError("");
    setMessage("Verifying your payment and confirming the lesson…");
    try {
      for (let attempt = 0; attempt < 6; attempt += 1) {
        const result = await apiRequest<{
          booking_id: string;
          booking_status: string;
          payment_status: string;
          outcome: "pending" | "confirmed" | "expired" | "refund_review";
        }>(`/bookings/${activeBooking.id}/verify-payment`, {
          method: "POST",
          token,
          body: response,
        });

        if (result.outcome === "confirmed") {
          setCheckoutResponse(null);
          setActiveBooking(null);
          setPaymentOrder(null);
          await loadBookings();
          setMessage("Payment verified — your lesson is booked successfully.");
          return;
        }
        if (result.outcome === "refund_review") {
          setCheckoutResponse(null);
          setActiveBooking(null);
          setPaymentOrder(null);
          await loadBookings();
          setMessage(
            result.payment_status === "refund_pending"
              ? "Payment was captured after the tutor suspension cancellation. A full refund was requested; check My lessons for updates."
              : result.payment_status === "refunded"
                ? "The cancelled lesson's payment has been refunded."
                : "Payment was captured after the booking ended and needs owner refund follow-up; the lesson is not confirmed.",
          );
          return;
        }
        if (result.outcome === "expired") {
          setCheckoutResponse(null);
          setActiveBooking(null);
          setPaymentOrder(null);
          await loadBookings();
          setMessage("The booking hold expired before payment was captured. Choose another available lesson time.");
          return;
        }
        if (attempt < 5) {
          await new Promise<void>((resolve) => window.setTimeout(resolve, 2000));
        }
      }
      setMessage("Razorpay has not confirmed capture yet. Use Check payment status to retry shortly; your lesson is not confirmed until verification completes.");
    } catch (verificationError: unknown) {
      setError(
        `We could not verify the payment yet. Your payment is not marked as a confirmed lesson. ${getErrorMessage(verificationError)}`,
      );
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
        handler: (response) => {
          void verifyCheckoutPayment(response);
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
        <button
          className="button button-secondary"
          onClick={() => setShowBookings((shown) => !shown)}
          type="button"
        >
          {showBookings ? "Browse tutors" : `My lessons${bookingTotal ? ` · ${bookingTotal}` : ""}`}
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
                    <span>
                      {booking.duration_minutes} min ·{" "}
                      {tutors.find((tutor) => tutor.tutor_id === booking.tutor_id)?.full_name ??
                        `Tutor ${booking.tutor_id.slice(0, 8)}`}
                    </span>
                  </div>
                  <div className="booking-meta">
                    <strong>{formatRupees(booking.amount_due_paise)}</strong>
                    <span className={`status-label ${booking.attendance_status === "student_missed" ? "student-missed" : booking.status}`}>
                      {booking.attendance_status === "student_missed"
                        ? "student missed"
                        : booking.status.replace("_", " ")}
                    </span>
                  </div>
                  {booking.attendance_status === "student_missed" && (
                    <p className="booking-attendance">
                      Your tutor recorded this lesson as missed. This is an attendance record only and does not change payment or refunds.
                    </p>
                  )}
                  {booking.status === "cancelled" && booking.cancellation_reason && (
                    <p className="booking-cancellation">
                      Class cancelled: {booking.cancellation_reason}
                      {booking.payment_status === "refund_pending" &&
                        " · Full refund requested; bank processing may take time."}
                      {booking.payment_status === "refunded" &&
                        " · Full refund processed."}
                      {booking.payment_status === "refund_required" &&
                        " · Refund needs follow-up; the organization owner has been notified."}
                    </p>
                  )}
                  {booking.status === "pending_payment" && (
                    <div className="booking-actions">
                      {booking.hold_expires_at &&
                      new Date(booking.hold_expires_at).getTime() > Date.now() ? (
                        <>
                          <button
                            className="button button-primary"
                            onClick={() => resumeBooking(booking)}
                            type="button"
                          >
                            Continue payment
                          </button>
                          <button
                            className="button button-secondary"
                            disabled={working}
                            onClick={() => void cancelBooking(booking)}
                            type="button"
                          >
                            Cancel hold
                          </button>
                        </>
                      ) : (
                        <span className="field-hint">
                          Hold expired. Find another time to book.
                        </span>
                      )}
                    </div>
                  )}
                  {booking.status === "expired" && (
                    <div className="booking-actions">
                      <button
                        className="button button-secondary"
                        disabled={working}
                        onClick={() => void findAnotherTime(booking)}
                        type="button"
                      >
                        Find another time
                      </button>
                    </div>
                  )}
                  {booking.status === "confirmed" &&
                    new Date(booking.starts_at).getTime() >=
                      Date.now() + 24 * 60 * 60 * 1000 && (
                      <div className="booking-actions">
                        <button
                          className="button button-secondary"
                          disabled={working}
                          onClick={() => void cancelBooking(booking)}
                          type="button"
                        >
                          Cancel lesson
                        </button>
                      </div>
                    )}
                  {booking.status === "confirmed" &&
                    new Date(booking.starts_at).getTime() > Date.now() &&
                    new Date(booking.starts_at).getTime() <=
                      Date.now() + 24 * 60 * 60 * 1000 && (
                      <span className="field-hint">
                        Cancellations close 24 hours before the lesson.
                      </span>
                    )}
                </article>
              ))}
            </div>
          )}
          {bookings.length < bookingTotal && (
            <div className="booking-actions booking-history-more">
              <span className="field-hint">
                Showing {bookings.length} of {bookingTotal} lessons
              </span>
              <button
                className="button button-secondary"
                disabled={working}
                onClick={() => void loadMoreBookings()}
                type="button"
              >
                {working ? "Loading…" : "Load older lessons"}
              </button>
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
                    <div className="tutor-card-actions">
                      <button
                        className="button button-quiet"
                        onClick={() => void viewTutorProfile(tutor.tutor_id)}
                        disabled={profileDetailLoading}
                        type="button"
                      >
                        View profile
                      </button>
                      <button className="button button-secondary" onClick={() => void searchSlots(tutor)} disabled={working}>
                        View times
                      </button>
                    </div>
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
                      <p className="field-hint">Available times are shown in {slotTimezone}.</p>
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

      {activeBooking && (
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
          ) : checkoutResponse ? (
            <button
              className="button button-primary"
              onClick={() => void verifyCheckoutPayment(checkoutResponse)}
              disabled={working}
            >
              {working ? "Checking payment…" : "Check payment status"}
            </button>
          ) : (
            <button className="button button-primary" onClick={() => void openCheckout()} disabled={working}>
              {working ? "Opening checkout…" : "Pay with Razorpay"}
            </button>
          )}
        </section>
      )}

      {(profileDetailLoading || profileDetail) && (
        <div
          className="profile-modal-backdrop"
          onClick={closeTutorProfile}
          role="presentation"
        >
          <section
            aria-labelledby="student-tutor-profile-title"
            aria-modal="true"
            className="profile-modal"
            onClick={(event) => event.stopPropagation()}
            role="dialog"
          >
            <div className="profile-modal-heading">
              <div>
                <span className="section-kicker">TUTOR PROFILE</span>
                <h2 id="student-tutor-profile-title">
                  {profileDetail?.full_name ?? "Loading profile…"}
                </h2>
              </div>
              <button
                aria-label="Close tutor profile"
                className="icon-button"
                onClick={closeTutorProfile}
                type="button"
              >
                ×
              </button>
            </div>
            {profileDetailLoading ? (
              <p className="empty-state">Loading the latest tutor details…</p>
            ) : profileDetail ? (
              <>
                <p className="profile-modal-headline">{profileDetail.headline}</p>
                <p className="profile-modal-bio">{profileDetail.bio}</p>
                <dl className="profile-detail-grid">
                  <div>
                    <dt>Hourly rate</dt>
                    <dd>{formatRupees(profileDetail.hourly_rate_paise)}</dd>
                  </div>
                  <div>
                    <dt>Experience</dt>
                    <dd>
                      {profileDetail.experience_years === null
                        ? "Not provided"
                        : `${profileDetail.experience_years} years`}
                    </dd>
                  </div>
                  <div>
                    <dt>Languages</dt>
                    <dd>{profileDetail.languages.length ? profileDetail.languages.join(", ") : "Not provided"}</dd>
                  </div>
                  <div>
                    <dt>Qualifications</dt>
                    <dd>{profileDetail.qualifications || "Not provided"}</dd>
                  </div>
                  <div>
                    <dt>Rating</dt>
                    <dd>
                      {profileDetail.rating_avg === null
                        ? "No reviews yet"
                        : `${profileDetail.rating_avg.toFixed(1)} (${profileDetail.rating_count} reviews)`}
                    </dd>
                  </div>
                  <div>
                    <dt>Subjects</dt>
                    <dd>{profileDetail.subjects.length ? profileDetail.subjects.join(", ") : "Not provided"}</dd>
                  </div>
                </dl>
              </>
            ) : null}
          </section>
        </div>
      )}
    </main>
  );
}
