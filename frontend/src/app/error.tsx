"use client"; // Error boundaries are client components.

import { Notice } from "@/components/Notice";
import { Button, ButtonLink } from "@/components/ui/Button";

export default function ErrorPage({ retry }: { error: unknown; retry: () => void }) {
  // The error itself is not shown: its text means nothing to a visitor.
  return (
    <Notice title="Something went wrong">
      <p>The page stopped working. Try again; if it keeps happening, start over.</p>
      <Button onClick={retry}>Try again</Button>
      <ButtonLink href="/" variant="ghost">
        Go to the start page
      </ButtonLink>
    </Notice>
  );
}
