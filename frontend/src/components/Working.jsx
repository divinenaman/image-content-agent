import { clock, sinceSeconds } from "../lib/elapsed";
import useNow from "../lib/useNow";

/**
 * An animated "something is happening" line: a spinner, what is being done
 * and, when `since` (unix seconds) is given, how long it has been going.
 * @param {{ label: string, since?: number, className?: string }} props
 */
export default function Working({ label, since, className = "" }) {
  const now = useNow(Boolean(since));
  const secs = sinceSeconds(since, now);
  return (
    <div className={`working ${className}`} role="status" aria-live="polite">
      <span className="working-spin" aria-hidden="true" />
      <span className="working-label">{label}</span>
      <span className="working-dots" aria-hidden="true"><span /><span /><span /></span>
      {secs !== null && <span className="working-clock">{clock(secs)}</span>}
    </div>
  );
}
