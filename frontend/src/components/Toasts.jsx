import React from "react";

export default function Toasts({ toasts, onClose }) {
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={"toast " + t.kind} onClick={() => onClose(t.id)} title="Click to dismiss">
          {t.text}
        </div>
      ))}
    </div>
  );
}
