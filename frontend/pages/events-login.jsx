import { ProductLogin } from "../components/ProductAuth";

// Dknott Events photographer login — separate from Moments (/login),
// with its own session. Lands in the Events studio at /events-admin.
export default function EventsLoginPage() {
  return <ProductLogin product="events" />;
}
