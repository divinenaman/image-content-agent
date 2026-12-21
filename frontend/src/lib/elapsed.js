/** "m:ss" for a number of seconds (never negative). */
export function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** Seconds since `startSec` (a unix time in seconds, as the server stamps
 * messages) at `nowMs`; null when there is no start time. */
export function sinceSeconds(startSec, nowMs) {
  return startSec ? nowMs / 1000 - startSec : null;
}
