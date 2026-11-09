import type { Metadata } from "next";

import { Chat } from "@/components/chat/Chat";

export const metadata: Metadata = {
  title: "Chat · Northwind Fiber Support",
};

export default function ChatPage() {
  return <Chat />;
}
