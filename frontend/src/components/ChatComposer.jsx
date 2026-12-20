import React, { useRef, useState } from "react";
import { api } from "../api";
import ChatAttachments from "./ChatAttachments";
import UploadChoice from "./UploadChoice";

const SUGGESTIONS = [
  "Make a flyer for our summer challenge",
  "Infographic: our product by the numbers",
  "Show me the brand's logos and icons",
  "What are the brand rules?",
];

const message = (e) => (e instanceof Error ? e.message : String(e));

/** The message box, with uploads (asset or reference) and the pending refs / pins. */
export default function ChatComposer({ brandId, chatId, empty, onSent, focused, pendingRefs = [], pins = [], onUnpin }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState([]); // files waiting for the asset / reference choice
  const [useAs, setUseAs] = useState("asset");
  const [save, setSave] = useState(true);
  const [removed, setRemoved] = useState([]); // hidden at once; the next poll confirms
  const file = useRef(null);
  const refs = pendingRefs.filter((r) => !removed.includes(r.id));

  const send = async (value) => {
    const t = (value ?? text).trim();
    if (!t || busy) return;
    setBusy(true);
    setError("");
    try {
      await api.chatSend(brandId, chatId, t);
      setText("");
      onSent();
    } catch (e) {
      setError(`not sent: ${message(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const clearPicked = () => {
    setPicked([]);
    if (file.current) file.current.value = "";
  };

  const upload = async () => {
    if (!picked.length) return;
    setBusy(true);
    setError("");
    try {
      await api.chatUpload(brandId, chatId, picked, { useAs, save });
      clearPicked();
    } catch (e) {
      setError(`upload failed: ${message(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const removeRef = async (id) => {
    setRemoved((r) => [...r, id]);
    try {
      await api.removeChatRef(brandId, chatId, id);
    } catch (e) {
      setRemoved((r) => r.filter((x) => x !== id));
      setError(`could not remove the reference: ${message(e)}`);
    }
  };

  const unpin = async (id) => {
    setError("");
    try {
      await onUnpin(id);
    } catch (e) {
      setError(`could not unpin: ${message(e)}`);
    }
  };

  return (
    <div className="chat-compose">
      <div className="chat-col">
        <ChatAttachments brandId={brandId} refs={refs} pins={pins} busy={busy} onRemoveRef={removeRef} onUnpin={unpin} />
        {!!picked.length && (
          <UploadChoice files={picked} useAs={useAs} save={save} busy={busy} onUseAs={setUseAs} onSave={setSave}
                        onUpload={upload} onCancel={clearPicked} />
        )}
        {empty && (
          <div className="chat-chips">
            {SUGGESTIONS.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}
          </div>
        )}
        {error && <div className="chat-error" role="alert">{error}</div>}
        <div className="chat-box">
          <button className="chat-clip" title="Add files (assets or references)" aria-label="Add files"
                  onClick={() => file.current?.click()} disabled={busy}>
            ＋
          </button>
          <input ref={file} type="file" multiple hidden aria-label="Files to upload"
                 accept="image/png,image/jpeg,image/webp,image/svg+xml"
                 onChange={(e) => setPicked(Array.from(e.target.files || []))} />
          <textarea
            rows={1}
            aria-label="Message"
            value={text}
            placeholder={focused ? `Editing ${focused} — ask for a change, or for a new design…` : "Ask for a design…"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button className="chat-send" aria-label="Send" onClick={() => send()} disabled={busy || !text.trim()}>↑</button>
        </div>
      </div>
    </div>
  );
}
