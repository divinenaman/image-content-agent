import { useEffect, useState } from "react";
import { api } from "../api";

/**
 * Runs one judge-and-refine pass on a draft's placement. The result arrives in
 * the chat as a new draft card (when chatId is given).
 * @param {{ brandId: string, jobId: string, draft: string, chatId?: string, className?: string }} props
 */
export default function AutofixButton({ brandId, jobId, draft, chatId = "", className = "run-edit" }) {
  const [state, setState] = useState("idle"); // idle | busy | started | error
  const [error, setError] = useState("");

  useEffect(() => {
    if (state !== "started" && state !== "error") return undefined;
    const t = setTimeout(() => setState("idle"), 5000);
    return () => clearTimeout(t);
  }, [state]);

  const run = async () => {
    setState("busy");
    try {
      await api.autofix(brandId, jobId, draft, chatId);
      setState("started");
    } catch (e) {
      setError(e instanceof Error ? e.message : "request failed");
      setState("error");
    }
  };

  const label = {
    idle: "Auto-fix placement",
    busy: "Starting…",
    started: "Auto-fix started — result appears below",
    error: `Auto-fix failed: ${error}`,
  }[state];

  return (
    <button
      className={className}
      onClick={run}
      disabled={state === "busy" || state === "started"}
      title="One art-director pass: checks the design against its plan and moves, resizes or drops pieces. Makes a new draft."
    >
      {label}
    </button>
  );
}
