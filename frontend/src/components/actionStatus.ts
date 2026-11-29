/** How an action request is named and coloured, for the customer and the operator. */

import type { Tone } from "@/components/ui/Feedback";
import type { IconName } from "@/components/ui/Icon";
import type { ActionStatus } from "@/lib/api";

const ACTION_NAMES: Record<string, string> = {
  issue_credit: "Service credit",
  book_appointment: "Technician visit",
  reschedule_appointment: "New visit time",
  cancel_appointment: "Visit cancellation",
  change_plan: "Plan change",
};

export function actionName(action: string): string {
  return ACTION_NAMES[action] ?? "Requested action";
}

/** A request's status in plain words. */
export const STATUS_LABELS: Record<ActionStatus, string> = {
  proposed: "Waiting for your answer",
  confirmed: "Confirmed, in progress",
  pending_approval: "Waiting for a colleague's review",
  approved: "Approved, in progress",
  executed: "Done",
  failed: "Could not be done",
  rejected: "Not approved",
  cancelled: "Withdrawn",
  expired: "Expired",
};

export const STATUS_LOOK: Record<ActionStatus, { tone: Tone; icon: IconName }> = {
  proposed: { tone: "warning", icon: "info" },
  confirmed: { tone: "info", icon: "clock" },
  pending_approval: { tone: "warning", icon: "person" },
  approved: { tone: "info", icon: "clock" },
  executed: { tone: "success", icon: "check" },
  failed: { tone: "danger", icon: "alert" },
  rejected: { tone: "danger", icon: "close" },
  cancelled: { tone: "neutral", icon: "close" },
  expired: { tone: "neutral", icon: "clock" },
};
