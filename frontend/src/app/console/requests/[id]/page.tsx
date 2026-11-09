import type { Metadata } from "next";

import { RequestDetail } from "@/components/console/RequestDetail";

export const metadata: Metadata = {
  title: "Request · Northwind Fiber Operators",
  robots: { index: false },
};

export default async function RequestPage({ params }: PageProps<"/console/requests/[id]">) {
  const { id } = await params;
  return <RequestDetail id={id} />;
}
