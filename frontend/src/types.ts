export interface UserProfile {
  id: string;
  full_name: string;
  email: string;
  role: "student" | "tutor" | "org_owner";
  timezone: string;
  is_active: boolean;
}

export interface Subject {
  id: number;
  name: string;
}

export interface TutorProfile {
  tutor_id: string;
  full_name: string;
  headline: string | null;
  bio: string | null;
  hourly_rate_paise: number;
  languages: string[];
  qualifications: string | null;
  experience_years: number | null;
  subjects: string[];
  rating_avg: number | null;
  rating_count: number;
  tutor_status?: string;
  is_published?: boolean;
}

export interface Slot {
  starts_at: string;
  ends_at: string;
}

export interface Booking {
  id: string;
  tutor_id: string;
  student_id: string;
  starts_at: string;
  ends_at: string;
  duration_minutes: 30 | 60 | 90;
  hourly_rate_paise: number;
  amount_due_paise: number;
  status: "pending_payment" | "confirmed" | "expired" | "cancelled";
  attendance_status: "not_recorded" | "student_missed";
  payment_status:
    | "unpaid"
    | "order_created"
    | "paid"
    | "refund_required"
    | "refund_pending"
    | "refunded";
  cancellation_reason: string | null;
  hold_expires_at: string | null;
  created_at: string;
}

export interface BookingList {
  bookings: Booking[];
  total: number;
}

export interface PaymentOrder {
  booking_id: string;
  order_id: string;
  key_id: string;
  amount_paise: number;
  currency: "INR";
  hold_expires_at: string;
}

export interface WeeklyWindow {
  weekday: number;
  start_time: string;
  end_time: string;
}

export interface TutorApplication {
  application_id: string;
  tutor_id: string;
  full_name: string;
  email: string;
  submitted_at: string;
  details: Record<string, unknown>;
}
