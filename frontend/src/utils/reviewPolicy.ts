import type { ReviewPolicy, Stability } from "../api/types";
import { defaultFutureYmd } from "./date";

export interface ReviewPolicyFields {
  validUntil: string;
  reviewDueAt: string;
  stability: Stability;
}

/**
 * Apply the shared permanent/scheduled invariants to form state.
 *
 * Permanent memories have no dates and default to stable. Returning to
 * scheduled keeps an existing review date or fills a future default.
 */
export function applyReviewPolicy(
  value: ReviewPolicy,
  current: ReviewPolicyFields,
): ReviewPolicyFields {
  if (value === "permanent") {
    return {
      validUntil: "",
      reviewDueAt: "",
      stability: current.stability === "tentative" ? "stable" : current.stability,
    };
  }
  return {
    validUntil: current.validUntil,
    reviewDueAt: current.reviewDueAt || defaultFutureYmd(),
    stability: current.stability,
  };
}
