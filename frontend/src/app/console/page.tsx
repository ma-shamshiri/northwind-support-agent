import type { Metadata } from "next";

import { Queue } from "@/components/console/Queue";

export const metadata: Metadata = {
  title: "Approval queue · Northwind Fiber Operators",
  robots: { index: false },
};

export default function ConsolePage() {
  return <Queue />;
}
