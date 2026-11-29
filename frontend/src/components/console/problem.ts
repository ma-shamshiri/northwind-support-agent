import { ApiError } from "@/lib/api";

/**
 * What to tell an operator about a failed request. Only the API's own messages are
 * written for people; anything else is the browser's ("Failed to fetch").
 */
export function problem(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "The support service can't be reached. Check your connection and try again.";
}
