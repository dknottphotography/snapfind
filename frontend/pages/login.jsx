import { ProductLogin } from "../components/ProductAuth";

// Dknottai photographer login only — Dknott Events has its own at
// /events-login, with its own session.
export default function LoginPage() {
  return <ProductLogin product="moments" />;
}
