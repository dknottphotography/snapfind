import { ProductSignup } from "../components/ProductAuth";

// Dknott Events photographer signup — separate from Moments
// (/signup), with its own session. Lands in /events-admin.
export default function EventsSignupPage() {
  return <ProductSignup product="events" />;
}
