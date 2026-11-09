import type { Metadata } from "next";

import { LoginForm } from "@/components/console/LoginForm";

export const metadata: Metadata = {
  title: "Sign in · Northwind Fiber Operators",
  robots: { index: false },
};

export default function LoginPage() {
  return <LoginForm />;
}
