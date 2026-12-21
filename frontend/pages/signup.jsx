import { ProductSignup } from "../components/ProductAuth";

// Dknottai photographer signup only — Dknott Events has its own at
// /events-signup, with its own session.
export default function SignupPage() {
  return <ProductSignup product="moments" />;
}
