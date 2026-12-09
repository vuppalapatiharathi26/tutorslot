import { useEffect, useState, type FormEvent } from "react";
import { apiRequest, getErrorMessage } from "../api";
import type {
  Booking,
  BookingList,
  Subject,
  TutorProfile,
  UserProfile,
  WeeklyWindow,
} from "../types";

interface TutorWorkspaceProps {
  token: string;
  user: UserProfile;
}

interface ApplicationStatus {
  application_status: string;
  tutor_status: string;
  is_published: boolean;
  decision_note?: string | null;
}

interface Availability {
  timezone: string;
  windows: WeeklyWindow[];
}

interface DateException {
  local_date: string;
  is_closed: boolean;
  windows: { start_time: string; end_time: string }[];
  timezone: string;
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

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

function money(paise: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
  }).format(paise / 100);
}

export default function TutorWorkspace({ token, user }: TutorWorkspaceProps) {
  const [profile, setProfile] = useState<TutorProfile | null>(null);
  const [profilePreview, setProfilePreview] = useState<TutorProfile | null>(null);
  const [profilePreviewLoading, setProfilePreviewLoading] = useState(false);
  const [application, setApplication] = useState<ApplicationStatus | null>(null);
  const [subjects, setSubjects] = useState<Subject[]>([]);
  const [selectedSubjectIds, setSelectedSubjectIds] = useState<number[]>([]);
  const [availability, setAvailability] = useState<Availability>({
    timezone: user.timezone,
    windows: [],
  });
  const [bookings, setBookings] = useState<Booking[]>([]);
  const [exceptions, setExceptions] = useState<DateException[]>([]);
  const [exceptionDate, setExceptionDate] = useState(() => localDate(1, user.timezone));
  const [headline, setHeadline] = useState("");
  const [bio, setBio] = useState("");
  const [rateRupees, setRateRupees] = useState("");
  const [loading, setLoading] = useState(true);
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  async function loadWorkspace() {
    const [profileResult, applicationResult, subjectResult, availabilityResult, bookingResult] =
      await Promise.all([
        apiRequest<TutorProfile>("/tutors/me", { token }),
        apiRequest<ApplicationStatus>("/onboarding/me", { token }),
        apiRequest<Subject[]>("/subjects"),
        apiRequest<Availability>("/tutors/me/availability", { token }),
        apiRequest<BookingList>("/bookings/me", { token }),
      ]);
    setProfile(profileResult);
    setApplication(applicationResult);
    setSubjects(subjectResult);
    setSelectedSubjectIds(
      subjectResult
        .filter((subject) => profileResult.subjects.includes(subject.name))
        .map((subject) => subject.id),
    );
    setHeadline(profileResult.headline ?? "");
    setBio(profileResult.bio ?? "");
    setRateRupees(String(profileResult.hourly_rate_paise / 100));
    setAvailability(availabilityResult);
    setBookings(bookingResult.bookings);
    await loadExceptions();
  }

  async function loadExceptions() {
    const query = new URLSearchParams({
      start_date: localDate(0, user.timezone),
      end_date: localDate(30, user.timezone),
    });
    const result = await apiRequest<DateException[]>(
      `/tutors/me/availability/exceptions?${query}`,
      { token },
    );
    setExceptions(result);
  }

  async function viewMyProfile() {
    setProfilePreviewLoading(true);
    setError("");
    try {
      const currentProfile = await apiRequest<TutorProfile>("/tutors/me", {
        token,
      });
      setProfile(currentProfile);
      setHeadline(currentProfile.headline ?? "");
      setBio(currentProfile.bio ?? "");
      setRateRupees(String(currentProfile.hourly_rate_paise / 100));
      setSelectedSubjectIds(
        subjects
          .filter((subject) => currentProfile.subjects.includes(subject.name))
          .map((subject) => subject.id),
      );
      setProfilePreview(currentProfile);
    } catch (profileError: unknown) {
      setError(getErrorMessage(profileError));
    } finally {
      setProfilePreviewLoading(false);
    }
  }

  useEffect(() => {
    let active = true;
    loadWorkspace()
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
        const result = await apiRequest<BookingList>("/bookings/me", { token });
        if (active) setBookings(result.bookings);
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
  }, [token]);

  async function refreshLessons() {
    setWorking(true);
    setError("");
    try {
      const result = await apiRequest<BookingList>("/bookings/me", { token });
      setBookings(result.bookings);
      setMessage("Lessons refreshed.");
    } catch (loadError: unknown) {
      setError(getErrorMessage(loadError));
    } finally {
      setWorking(false);
    }
  }

  async function markStudentMissed(booking: Booking) {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const attendance = await apiRequest<{
        booking_id: string;
        attendance_status: "student_missed";
        emails_sent: number;
        emails_failed: number;
      }>(`/bookings/${booking.id}/student-missed`, {
        method: "POST",
        token,
      });
      const result = await apiRequest<BookingList>("/bookings/me", { token });
      setBookings(result.bookings);
      setMessage(
        attendance.emails_failed > 0
          ? `Student no-show recorded. ${attendance.emails_sent} email(s) sent; ${attendance.emails_failed} failed and can be retried by your organization owner.`
          : `Student no-show recorded. Email alerts sent to you and the student.`,
      );
    } catch (attendanceError: unknown) {
      setError(getErrorMessage(attendanceError));
    } finally {
      setWorking(false);
    }
  }

  function updateWindow(
    index: number,
    field: "weekday" | "start_time" | "end_time",
    value: string,
  ) {
    setAvailability((current) => ({
      ...current,
      windows: current.windows.map((window, currentIndex) =>
        currentIndex === index
          ? {
              ...window,
              [field]: field === "weekday" ? Number(value) : value,
            }
          : window,
      ),
    }));
  }

  function addWindow() {
    setAvailability((current) => ({
      ...current,
      windows: [
        ...current.windows,
        { weekday: 0, start_time: "09:00:00", end_time: "12:00:00" },
      ],
    }));
  }

  function removeWindow(index: number) {
    setAvailability((current) => ({
      ...current,
      windows: current.windows.filter((_, currentIndex) => currentIndex !== index),
    }));
  }

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const rate = Number(rateRupees);
      if (!Number.isFinite(rate) || rate <= 0) {
        throw new Error("Enter a valid hourly rate in rupees.");
      }
      const updated = await apiRequest<TutorProfile>("/tutors/me", {
        method: "PATCH",
        token,
        body: {
          headline,
          bio,
          hourly_rate_paise: Math.round(rate * 100),
        },
      });
      setProfile(updated);
      setMessage("Profile details saved.");
    } catch (saveError: unknown) {
      setError(getErrorMessage(saveError));
    } finally {
      setWorking(false);
    }
  }

  async function togglePublished() {
    if (!profile) return;
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const updated = await apiRequest<TutorProfile>("/tutors/me", {
        method: "PATCH",
        token,
        body: { is_published: !profile.is_published },
      });
      setProfile(updated);
      setMessage(
        updated.is_published
          ? "Your approved profile is now visible in tutor discovery."
          : "Your profile is no longer visible in tutor discovery.",
      );
    } catch (publishError: unknown) {
      setError(getErrorMessage(publishError));
    } finally {
      setWorking(false);
    }
  }

  async function saveSubjects() {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const updated = await apiRequest<Subject[]>("/tutors/me/subjects", {
        method: "PUT",
        token,
        body: { subject_ids: selectedSubjectIds },
      });
      if (profile) {
        setProfile({
          ...profile,
          subjects: updated.map((subject) => subject.name),
        });
      }
      setMessage("Your teaching subjects were updated.");
    } catch (subjectError: unknown) {
      setError(getErrorMessage(subjectError));
    } finally {
      setWorking(false);
    }
  }

  async function saveAvailability() {
    setWorking(true);
    setError("");
    setMessage("");
    try {
      const updated = await apiRequest<Availability>(
        "/tutors/me/availability",
        {
          method: "PUT",
          token,
          body: {
            windows: availability.windows.map((window) => ({
              ...window,
              start_time: window.start_time.slice(0, 8),
              end_time: window.end_time.slice(0, 8),
            })),
          },
        },
      );
      setAvailability(updated);
      setMessage("Weekly availability replaced successfully.");
    } catch (availabilityError: unknown) {
      setError(getErrorMessage(availabilityError));
    } finally {
      setWorking(false);
    }
  }

  async function saveException(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setWorking(true);
    setError("");
    setMessage("");
    try {
      await apiRequest<DateException>(
        `/tutors/me/availability/exceptions/${exceptionDate}`,
        {
          method: "PUT",
          token,
          body: { is_closed: true, windows: [] },
        },
      );
      await loadExceptions();
      setMessage(`${exceptionDate} is marked unavailable.`);
    } catch (exceptionError: unknown) {
      setError(getErrorMessage(exceptionError));
    } finally {
      setWorking(false);
    }
  }

  async function removeException(date: string) {
    setWorking(true);
    setError("");
    try {
      await apiRequest<void>(
        `/tutors/me/availability/exceptions/${date}`,
        { method: "DELETE", token },
      );
      await loadExceptions();
      setMessage(`The schedule override for ${date} was removed.`);
    } catch (exceptionError: unknown) {
      setError(getErrorMessage(exceptionError));
    } finally {
      setWorking(false);
    }
  }

  if (loading) {
    return <main className="workspace"><p className="empty-state">Loading your tutor workspace…</p></main>;
  }

  return (
    <main className="workspace">
      <section className="welcome-row">
        <div>
          <span className="section-kicker">TUTOR WORKSPACE</span>
          <h1>Build your teaching practice.</h1>
          <p>Manage your profile, schedule, and upcoming lessons.</p>
        </div>
        <div className="application-badge">
          <span className={`status-label ${application?.application_status ?? "pending"}`}>
            Application {application?.application_status ?? "unavailable"}
          </span>
          <span>{application?.tutor_status ?? "Tutor status unavailable"}</span>
        </div>
      </section>

      {error && <p className="alert alert-error" role="alert">{error}</p>}
      {message && <p className="alert alert-success" role="status">{message}</p>}

      {!profile ? (
        <section className="panel empty-state">
          <strong>Could not load your tutor profile.</strong>
          <span>Check the API response above and retry after signing in again.</span>
        </section>
      ) : (
        <div className="dashboard-grid">
          <section className="panel profile-panel">
            <div className="panel-heading">
              <div>
                <span className="section-kicker">PUBLIC PROFILE</span>
                <h2>About your teaching</h2>
              </div>
              <button
                className="button button-quiet"
                disabled={profilePreviewLoading}
                onClick={() => void viewMyProfile()}
                type="button"
              >
                {profilePreviewLoading ? "Loading…" : "View my profile"}
              </button>
              <span className={`status-label ${profile.is_published ? "confirmed" : "pending"}`}>
                {profile.is_published
                  ? "Published"
                  : profile.tutor_status === "active"
                    ? "Paused"
                    : "Not published"}
              </span>
            </div>
            <form className="form-stack" onSubmit={(event) => void saveProfile(event)}>
              <label>
                Headline
                <input
                  maxLength={160}
                  minLength={5}
                  onChange={(event) => setHeadline(event.target.value)}
                  required
                  value={headline}
                />
              </label>
              <label>
                Bio
                <textarea
                  maxLength={3000}
                  minLength={20}
                  onChange={(event) => setBio(event.target.value)}
                  required
                  rows={5}
                  value={bio}
                />
              </label>
              <label>
                Hourly rate (₹)
                <input
                  min="1"
                  onChange={(event) => setRateRupees(event.target.value)}
                  required
                  type="number"
                  value={rateRupees}
                />
              </label>
              <button className="button button-primary" disabled={working}>Save profile</button>
            </form>
            <div className="publish-row">
              <div>
                <strong>
                  {profile.is_published ? "Your profile is visible to students" : "Your profile is hidden from students"}
                </strong>
                <span>
                  Pausing hides your profile and stops new bookings. Existing lessons and active holds are not cancelled.
                </span>
              </div>
              <button
                className={`toggle-button ${profile.is_published ? "on" : ""}`}
                aria-pressed={profile.is_published}
                disabled={working || profile.tutor_status !== "active"}
                onClick={() => void togglePublished()}
                type="button"
              >
                {profile.is_published ? "Pause profile" : "Publish profile"}
              </button>
            </div>
            {profile.tutor_status !== "active" && (
              <p className="field-hint">
                {profile.tutor_status === "suspended"
                  ? "Your account is suspended by the organization owner. Contact them to restore tutor access."
                  : "Your application must be approved before you can publish."}
              </p>
            )}
          </section>

          <section className="panel">
            <div className="panel-heading">
              <div>
                <span className="section-kicker">TEACHING SUBJECTS</span>
                <h2>What do you teach?</h2>
              </div>
            </div>
            {subjects.length === 0 ? (
              <p className="empty-state">No subjects have been added by the organization owner yet.</p>
            ) : (
              <div className="checkbox-grid">
                {subjects.map((subject) => (
                  <label className="checkbox-option" key={subject.id}>
                    <input
                      checked={selectedSubjectIds.includes(subject.id)}
                      onChange={(event) =>
                        setSelectedSubjectIds((current) =>
                          event.target.checked
                            ? [...current, subject.id]
                            : current.filter((id) => id !== subject.id),
                        )
                      }
                      type="checkbox"
                    />
                    {subject.name}
                  </label>
                ))}
              </div>
            )}
            <button className="button button-secondary panel-action" onClick={() => void saveSubjects()} disabled={working}>
              Save subjects
            </button>
          </section>

          <section className="panel availability-panel">
            <div className="panel-heading">
              <div>
                <span className="section-kicker">RECURRING SCHEDULE</span>
                <h2>Weekly availability</h2>
              </div>
              <span className="timezone-tag">{availability.timezone}</span>
            </div>
            <p className="field-hint">Times use your account time zone. Multiple windows on a day are supported.</p>
            {availability.windows.length === 0 && (
              <p className="empty-inline">No weekly windows set. Add times to make lessons bookable.</p>
            )}
            <div className="window-list">
              {availability.windows.map((window, index) => (
                <div className="window-row" key={`${window.weekday}-${index}`}>
                  <select
                    aria-label="Weekday"
                    onChange={(event) => updateWindow(index, "weekday", event.target.value)}
                    value={window.weekday}
                  >
                    {WEEKDAYS.map((day, weekday) => <option key={day} value={weekday}>{day}</option>)}
                  </select>
                  <input
                    aria-label="Start time"
                    onChange={(event) => updateWindow(index, "start_time", event.target.value)}
                    type="time"
                    value={window.start_time.slice(0, 5)}
                  />
                  <span>to</span>
                  <input
                    aria-label="End time"
                    onChange={(event) => updateWindow(index, "end_time", event.target.value)}
                    type="time"
                    value={window.end_time.slice(0, 5)}
                  />
                  <button className="icon-button" aria-label="Remove time window" onClick={() => removeWindow(index)} type="button">×</button>
                </div>
              ))}
            </div>
            <div className="actions-row">
              <button className="button button-quiet" onClick={addWindow} type="button">Add time window</button>
              <button className="button button-primary" onClick={() => void saveAvailability()} disabled={working}>Replace weekly schedule</button>
            </div>
          </section>

          <section className="panel">
            <div className="panel-heading">
              <div>
                <span className="section-kicker">ONE-OFF OVERRIDES</span>
                <h2>Mark a day unavailable</h2>
              </div>
            </div>
            <p className="field-hint">Closing a date replaces that day’s weekly schedule. Removing the override restores the weekly schedule.</p>
            <form className="inline-form" onSubmit={(event) => void saveException(event)}>
              <label>
                Date
                <input
                  min={localDate(0, user.timezone)}
                  onChange={(event) => setExceptionDate(event.target.value)}
                  required
                  type="date"
                  value={exceptionDate}
                />
              </label>
              <button className="button button-secondary" disabled={working}>Mark closed</button>
            </form>
            {exceptions.length > 0 && (
              <div className="exception-list">
                {exceptions.map((exception) => (
                  <div className="exception-row" key={exception.local_date}>
                    <span>{exception.local_date} · {exception.is_closed ? "Closed" : `${exception.windows.length} custom window(s)`}</span>
                    <button className="text-button" onClick={() => void removeException(exception.local_date)} disabled={working}>Remove override</button>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="panel full-width">
            <div className="panel-heading">
              <div>
                <span className="section-kicker">UPCOMING & RECENT</span>
                <h2>Your lessons</h2>
              </div>
              <button
                className="button button-quiet"
                disabled={working}
                onClick={() => void refreshLessons()}
                type="button"
              >
                Refresh
              </button>
            </div>
            {bookings.length === 0 ? (
              <p className="empty-state">No bookings yet.</p>
            ) : (
              <div className="booking-list">
                {bookings.map((booking: Booking) => (
                  <article className="booking-row" key={booking.id}>
                    <div>
                      <strong>{formatDateTime(booking.starts_at, user.timezone)}</strong>
                      <span>{booking.duration_minutes} min · Student {booking.student_id.slice(0, 8)}</span>
                    </div>
                    <div className="booking-meta">
                      <strong>{money(booking.amount_due_paise)}</strong>
                      <span className={`status-label ${booking.attendance_status === "student_missed" ? "student-missed" : booking.status}`}>
                        {booking.attendance_status === "student_missed"
                          ? "student missed"
                          : booking.status.replace("_", " ")}
                      </span>
                    </div>
                    {booking.attendance_status === "student_missed" && (
                      <p className="booking-attendance">
                        Student no-show recorded. Payment and refunds are unchanged.
                      </p>
                    )}
                    {booking.status === "confirmed" &&
                      booking.attendance_status === "not_recorded" &&
                      new Date(booking.ends_at).getTime() <= Date.now() && (
                        <div className="booking-actions">
                          <button
                            className="button button-secondary"
                            disabled={working}
                            onClick={() => void markStudentMissed(booking)}
                            type="button"
                          >
                            Mark student missed
                          </button>
                        </div>
                      )}
                    {booking.status === "cancelled" && booking.cancellation_reason && (
                      <p className="booking-cancellation">
                        Class cancelled: {booking.cancellation_reason}
                      </p>
                    )}
                  </article>
                ))}
              </div>
            )}
          </section>
        </div>
      )}
      {profilePreview && (
        <div
          className="profile-modal-backdrop"
          onClick={() => setProfilePreview(null)}
          role="presentation"
        >
          <section
            aria-labelledby="my-profile-title"
            aria-modal="true"
            className="profile-modal"
            onClick={(event) => event.stopPropagation()}
            role="dialog"
          >
            <div className="profile-modal-heading">
              <div>
                <span className="section-kicker">MY TUTORSLOT PROFILE</span>
                <h2 id="my-profile-title">{user.full_name}</h2>
              </div>
              <button
                aria-label="Close my profile"
                className="icon-button"
                onClick={() => setProfilePreview(null)}
                type="button"
              >
                ×
              </button>
            </div>
            <p className="profile-modal-headline">{profilePreview.headline}</p>
            <p className="profile-modal-bio">{profilePreview.bio}</p>
            <dl className="profile-detail-grid">
              <div>
                <dt>Email</dt>
                <dd>{user.email}</dd>
              </div>
              <div>
                <dt>Hourly rate</dt>
                <dd>{money(profilePreview.hourly_rate_paise)}</dd>
              </div>
              <div>
                <dt>Application status</dt>
                <dd>{application?.application_status ?? "Unknown"}</dd>
              </div>
              <div>
                <dt>Profile status</dt>
                <dd>
                  {profilePreview.tutor_status === "active"
                    ? profilePreview.is_published
                      ? "Published"
                      : "Paused"
                    : profilePreview.tutor_status ?? "Unknown"}
                </dd>
              </div>
              <div>
                <dt>Experience</dt>
                <dd>
                  {profilePreview.experience_years === null
                    ? "Not provided"
                    : `${profilePreview.experience_years} years`}
                </dd>
              </div>
              <div>
                <dt>Languages</dt>
                <dd>{profilePreview.languages.length ? profilePreview.languages.join(", ") : "Not provided"}</dd>
              </div>
              <div>
                <dt>Qualifications</dt>
                <dd>{profilePreview.qualifications || "Not provided"}</dd>
              </div>
              <div>
                <dt>Subjects</dt>
                <dd>{profilePreview.subjects.length ? profilePreview.subjects.join(", ") : "Not provided"}</dd>
              </div>
              <div>
                <dt>Rating</dt>
                <dd>
                  {profilePreview.rating_avg === null
                    ? "No reviews yet"
                    : `${profilePreview.rating_avg.toFixed(1)} (${profilePreview.rating_count} reviews)`}
                </dd>
              </div>
            </dl>
          </section>
        </div>
      )}
    </main>
  );
}
