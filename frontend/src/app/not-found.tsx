import type { Metadata } from "next";

import { Notice } from "@/components/Notice";
import { ButtonLink } from "@/components/ui/Button";

export const metadata: Metadata = {
  title: "Page not found · Northwind Fiber Support",
};

export default function NotFound() {
  return (
    <Notice title="Page not found">
      <p>There is nothing at this address. The link may be old or mistyped.</p>
      <ButtonLink href="/">Go to the start page</ButtonLink>
    </Notice>
  );
}
