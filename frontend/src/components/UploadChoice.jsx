import React, { useId } from "react";
import { uploadSummary } from "../lib/chatUpload";

/**
 * Shown once files are picked in chat: use them as brand assets or as
 * style references, and whether to keep them in the brand library.
 * @param {{ files: File[], useAs: "asset"|"reference", save: boolean, busy: boolean,
 *           onUseAs: (v: string) => void, onSave: (v: boolean) => void,
 *           onUpload: () => void, onCancel: () => void }} props
 */
export default function UploadChoice({ files, useAs, save, busy, onUseAs, onSave, onUpload, onCancel }) {
  const name = useId();
  return (
    <div className="upload-choice" role="group" aria-label="How to use the picked files">
      <div className="upload-files">{files.map((f) => f.name).join(", ")}</div>
      <fieldset className="upload-roles">
        <legend>Use as</legend>
        <label>
          <input type="radio" name={name} value="asset" checked={useAs === "asset"} onChange={() => onUseAs("asset")} />
          Asset <span>placed in the design</span>
        </label>
        <label>
          <input type="radio" name={name} value="reference" checked={useAs === "reference"} onChange={() => onUseAs("reference")} />
          Reference <span>inspiration only, never placed</span>
        </label>
      </fieldset>
      <label className="upload-save">
        <input type="checkbox" checked={save} onChange={(e) => onSave(e.target.checked)} />
        Save to brand library
      </label>
      <div className="upload-actions">
        <span className="upload-summary">{uploadSummary(files.length, { useAs, save })}</span>
        <button type="button" onClick={onCancel} disabled={busy}>Cancel</button>
        <button type="button" className="proposal-go" onClick={onUpload} disabled={busy}>{busy ? "Uploading…" : "Upload"}</button>
      </div>
    </div>
  );
}
