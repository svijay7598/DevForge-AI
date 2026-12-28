import { PROJECT_STYLES } from "@features/projects/project.styles";

/**
 * Chat chrome on top of the shared project styles.
 *
 * The citation block gets the most attention here on purpose: it is the
 * part of the screen a reader uses to decide whether to believe the answer,
 * so it has to be legible and has to show its page reference and the
 * confidence of that page reference together.
 */
export const RAG_STYLES = `
  ${PROJECT_STYLES}

  .chat-layout { display: grid; grid-template-columns: minmax(0, 1fr) 230px; gap: 1rem; align-items: start; }
  @media (max-width: 900px) { .chat-layout { grid-template-columns: minmax(0, 1fr); } }

  .thread {
    display: flex; flex-direction: column; gap: 0.9rem;
    min-height: 240px; padding: 0.2rem;
  }

  .turn { display: flex; flex-direction: column; gap: 0.35rem; }
  .turn .who { font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-3); }
  .bubble {
    border: 1px solid var(--border); border-radius: 12px;
    padding: 0.7rem 0.85rem; background: var(--surface-1);
    white-space: pre-wrap; line-height: 1.5; font-size: 0.9rem;
  }
  .turn[data-role='user'] .bubble { background: var(--surface-2); }
  .turn[data-role='assistant'][data-status='failed'] .bubble { border-color: var(--danger, #b4433a); }
  .turn[data-role='assistant'][data-status='insufficient_evidence'] .bubble { border-style: dashed; }

  .answer-meta { display: flex; gap: 0.5rem; flex-wrap: wrap; font-size: 0.73rem; color: var(--text-3); }
  .chip {
    border: 1px solid var(--border); border-radius: 999px;
    padding: 0.08rem 0.5rem; background: var(--surface-2);
  }
  .chip[data-tone='warn'] { border-color: var(--warn, #b8860b); color: var(--warn, #b8860b); }
  /* Retrieval provenance sits beside the page number and must not compete
     with it: this is context for a reader who goes looking, not a label. */
  .chip[data-tone='muted'] {
    border-color: transparent; background: var(--surface-2);
    color: var(--text-3); font-size: 0.7rem; padding: 0.02rem 0.4rem;
  }

  .citation .support-detail {
    margin: 0.3rem 0 0; font-size: 0.76rem; color: var(--warn, #b8860b);
  }

  .reformulated, .refusal-reason {
    margin: 0.3rem 0 0; font-size: 0.78rem; color: var(--text-2);
  }
  .reformulated strong { color: var(--text-1); font-weight: 600; }
  .refusal-reason { font-style: italic; }

  .citations { display: flex; flex-direction: column; gap: 0.4rem; margin-top: 0.15rem; }
  .citations h4 { margin: 0; font-size: 0.73rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-3); font-weight: 600; }
  .citation {
    border: 1px solid var(--border); border-left-width: 3px; border-radius: 8px;
    padding: 0.45rem 0.6rem; background: var(--surface-1); font-size: 0.82rem;
  }
  .citation[data-fidelity='exact'] { border-left-color: var(--ok, #2f855a); }
  .citation[data-fidelity='approximate'] { border-left-color: var(--warn, #b8860b); }
  .citation[data-fidelity='none'] { border-left-color: var(--border); }
  .citation .source { display: flex; gap: 0.4rem; align-items: baseline; flex-wrap: wrap; }
  .citation .ordinal { font-variant-numeric: tabular-nums; color: var(--text-3); }
  .citation .page { color: var(--text-2); font-size: 0.78rem; }
  .citation .snippet { margin: 0.25rem 0 0; color: var(--text-2); font-size: 0.78rem; line-height: 1.45; }

  .composer { display: flex; gap: 0.5rem; margin-top: 1rem; align-items: flex-end; }
  .composer textarea {
    flex: 1; min-height: 62px; resize: vertical; padding: 0.55rem 0.7rem;
    border: 1px solid var(--border); border-radius: 10px;
    background: var(--surface-1); color: var(--text-1); font: inherit; font-size: 0.9rem;
  }

  .index-note {
    border: 1px solid var(--border); border-left-width: 3px; border-radius: 8px;
    padding: 0.5rem 0.7rem; margin-bottom: 0.9rem;
    background: var(--surface-1); font-size: 0.82rem; color: var(--text-2);
  }
  .index-note[data-tone='warn'] { border-left-color: var(--warn, #b8860b); }
  .index-note[data-tone='info'] { border-left-color: var(--border); }

  .history { border: 1px solid var(--border); border-radius: 10px; background: var(--surface-1); overflow: hidden; }
  .history h3 { margin: 0; padding: 0.55rem 0.7rem; font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--text-3); border-bottom: 1px solid var(--border); }
  .history ul { list-style: none; margin: 0; padding: 0; }
  .history li { border-bottom: 1px solid var(--border); }
  .history li:last-child { border-bottom: none; }
  .history button {
    display: block; width: 100%; text-align: left; border: 0; background: none;
    padding: 0.5rem 0.7rem; font: inherit; font-size: 0.8rem; color: var(--text-1); cursor: pointer;
  }
  .history button:hover { background: var(--surface-2); }
  .history button[data-active='true'] { background: var(--surface-2); font-weight: 600; }
  .history .empty { padding: 0.6rem 0.7rem; font-size: 0.78rem; color: var(--text-3); }
`;
