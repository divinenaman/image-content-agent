import React from "react";
import { Link, useMatch } from "react-router-dom";
import Lightbox from "./components/Lightbox";

export default function App({ children }) {
  // App sits outside <Routes>, so useParams() is empty here: match the URL instead
  const brandMatch = useMatch("/b/:brandId/*");
  const jobMatch = useMatch("/b/:brandId/j/:jobId/*");
  const editMatch = useMatch("/b/:brandId/j/:jobId/e/:editId");
  const brandId = brandMatch?.params.brandId;
  const jobId = jobMatch?.params.jobId;
  const editId = editMatch?.params.editId;
  return (
    <div style={{ display: "grid", gridTemplateRows: "auto 1fr", height: "100%" }}>
      <Lightbox />
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "12px 16px",
          background: "#fff",
          borderBottom: "1px solid #dfe5f1",
        }}
      >
        <div style={{ display: "flex", gap: 14, alignItems: "baseline" }}>
          <Link to="/" style={{ fontWeight: 800, fontSize: 18, color: "#0b1a3a", textDecoration: "none" }}>
            Crux — Agentic Image Editor
          </Link>
          {brandId && (
            <span style={{ fontSize: 13 }}>
              / <Link to={`/b/${brandId}`} style={{ color: "#00a3e0", fontWeight: 700 }}>{brandId}</Link>
            </span>
          )}
          {jobId && (
            <span style={{ fontSize: 13, opacity: 0.7 }}>
              / <Link to={`/b/${brandId}/j/${jobId}`} style={{ color: "#00a3e0" }}>job</Link>
            </span>
          )}
          {editId && <span style={{ fontSize: 13, opacity: 0.7 }}>/ {editId}</span>}
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <Link to="/workflow" style={tabBtn}>workflow</Link>
          {brandId && (
            <>
              <Link to={`/b/${brandId}/chat`} style={tabBtn}>chat</Link>
              <Link to={`/b/${brandId}`} style={tabBtn}>assets</Link>
              <Link to={`/b/${brandId}/jobs`} style={tabBtn}>jobs</Link>
              <Link to={`/b/${brandId}/new`} style={tabBtn}>create</Link>
            </>
          )}
        </div>
      </header>
      <main style={{ minHeight: 0, overflow: "auto" }}>{children}</main>
    </div>
  );
}

const tabBtn = {
  border: "1px solid #dfe5f1",
  borderRadius: 8,
  padding: "6px 12px",
  cursor: "pointer",
  fontWeight: 600,
  color: "#0b1a3a",
  textDecoration: "none",
  fontSize: 13,
};
