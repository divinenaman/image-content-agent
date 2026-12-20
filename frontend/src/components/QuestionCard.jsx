import React, { useId, useState } from "react";
import { api } from "../api";
import { answerToSend, isOpen, questionOptions } from "../lib/question";

/**
 * A question from the agent: pick an option or type an answer, once.
 * The chat poll shows the answered state; until then the card stays sent.
 * @param {{ m: object, brandId: string, chatId: string }} props
 */
export default function QuestionCard({ m, brandId, chatId }) {
  const [text, setText] = useState("");
  const [sent, setSent] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const inputId = useId();
  const open = isOpen(m) && !sent;
  const options = questionOptions(m);

  const answer = async (value) => {
    const a = answerToSend(value);
    if (!a || busy || !open) return;
    setBusy(true);
    setError("");
    try {
      await api.answerQuestion(brandId, chatId, m.id, a);
      setSent(a);
    } catch (e) {
      setError(`not sent: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy(false);
    }
  };

  const shown = m.status === "answered" ? m.answer : sent;
  return (
    <div className={`msg bot question${open ? "" : " answered"}`}>
      <p className="question-text">{m.question}</p>
      {open && m.blocking && <p className="question-wait">Planning waits for this.</p>}
      {!!options.length && (
        <div className="question-options">
          {options.map((o) => (
            <button key={o} type="button" onClick={() => answer(o)} disabled={!open || busy}
                    className={shown === o ? "on" : ""} aria-pressed={shown === o}>
              {o}
            </button>
          ))}
        </div>
      )}
      {open && m.allow_text && (
        <form className="question-free" onSubmit={(e) => { e.preventDefault(); answer(text); }}>
          <label htmlFor={inputId}>{options.length ? "Or say it in your words" : "Your answer"}</label>
          <div>
            <input id={inputId} value={text} onChange={(e) => setText(e.target.value)} disabled={busy} />
            <button type="submit" disabled={busy || !answerToSend(text)}>Send</button>
          </div>
        </form>
      )}
      {!open && shown && <p className="question-answer">You answered: <b>{shown}</b></p>}
      {error && <div className="chat-error" role="alert">{error}</div>}
    </div>
  );
}
