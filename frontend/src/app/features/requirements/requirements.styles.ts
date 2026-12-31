/**
 * Styles for the requirements review page.
 *
 * Uses the app's own tokens (`--surface-*`, `--text-*`, `--border`,
 * `--accent`, `--warn`, `--ok`, `--danger`, `--radius`) rather than
 * hard-coded colours, so the page themes in dark mode with everything else.
 *
 * One rule carries meaning rather than decoration: `.requirement.unresolved`
 * is visually distinct from every other row. An open question the system
 * could not source must not look like a requirement the documents state,
 * because the entire value of recording it depends on a reader noticing the
 * difference at a glance.
 */
export const REQUIREMENTS_STYLES = `
  .page-head { display: flex; align-items: flex-start; gap: 1rem; margin-bottom: 1.25rem; }
  .page-head h1 { margin: 0 0 0.25rem; }
  .page-head p { margin: 0; color: var(--text-2); }
  .spacer { flex: 1; }

  .picker { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; margin-bottom: 1rem; }
  select, input[type="text"], textarea {
    padding: 0.45rem 0.6rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface-1);
    color: var(--text-1);
    font: inherit;
  }
  textarea { width: 100%; min-height: 4.5rem; resize: vertical; }

  button {
    padding: 0.45rem 0.9rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface-2);
    color: var(--text-1);
    font: inherit;
    cursor: pointer;
  }
  button:hover:not(:disabled) { border-color: var(--accent); }
  button:disabled { opacity: 0.55; cursor: not-allowed; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button.danger:hover:not(:disabled) { border-color: var(--danger); color: var(--danger); }

  .state {
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 0.75rem 1rem;
    color: var(--text-2);
    margin-bottom: 1rem;
  }
  .state[role="alert"] { border-left: 3px solid var(--danger); color: var(--text-1); }

  .run-strip {
    display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center;
    border: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    border-radius: var(--radius);
    padding: 0.7rem 0.95rem;
    margin-bottom: 1rem;
    font-size: 0.9rem;
  }
  .run-strip.warn { border-left-color: var(--warn); }
  .run-strip.bad { border-left-color: var(--danger); }
  .run-strip .detail { color: var(--text-2); }

  .filters { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-bottom: 1rem; }
  .filters button.active { border-color: var(--accent); color: var(--accent); }
  .filters .count { color: var(--text-2); margin-left: 0.3rem; }

  .requirement {
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 0.9rem 1rem;
    margin-bottom: 0.75rem;
    background: var(--surface-1);
  }
  /* Deliberately unlike the rest: this is a question, not a requirement. */
  .requirement.unresolved {
    border-left: 3px solid var(--warn);
    background: var(--surface-2);
  }
  .requirement.approved { border-left: 3px solid var(--ok); }
  .requirement.rejected { opacity: 0.6; }

  .requirement header { display: flex; flex-wrap: wrap; gap: 0.5rem; align-items: baseline; }
  .requirement .ref { font-family: var(--mono, monospace); font-weight: 600; }
  .requirement .ref.none { color: var(--text-2); font-weight: 400; font-style: italic; }
  .requirement .statement { margin: 0.5rem 0; line-height: 1.5; }

  .chips { display: flex; flex-wrap: wrap; gap: 0.35rem; }
  .chip {
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 0.1rem 0.55rem;
    font-size: 0.75rem;
    color: var(--text-2);
    white-space: nowrap;
  }
  .chip.kind { border-color: var(--accent); color: var(--accent); }
  .chip.edited { border-color: var(--warn); color: var(--warn); }

  .unresolved-reason {
    border-left: 2px solid var(--warn);
    padding-left: 0.7rem;
    margin: 0.5rem 0;
    color: var(--text-1);
    font-size: 0.9rem;
  }

  .evidence {
    border: 1px dashed var(--border);
    border-radius: var(--radius);
    padding: 0.6rem 0.8rem;
    margin-top: 0.6rem;
    font-size: 0.85rem;
  }
  .evidence .source { color: var(--text-2); margin-bottom: 0.3rem; }
  .evidence blockquote {
    margin: 0;
    padding-left: 0.7rem;
    border-left: 2px solid var(--accent);
    color: var(--text-1);
    white-space: pre-wrap;
  }
  .evidence.missing { border-style: solid; border-color: var(--warn); color: var(--text-2); }

  .criteria { margin: 0.5rem 0 0; padding-left: 1.1rem; font-size: 0.9rem; color: var(--text-2); }
  .criteria li { margin-bottom: 0.2rem; }

  .actions { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.7rem; }
  .actions .note { color: var(--text-2); font-size: 0.8rem; align-self: center; }

  .editor { margin-top: 0.7rem; display: flex; flex-direction: column; gap: 0.5rem; }
  .editor .row { display: flex; flex-wrap: wrap; gap: 0.5rem; }
  .editor .original {
    font-size: 0.8rem;
    color: var(--text-2);
    border-left: 2px solid var(--border);
    padding-left: 0.7rem;
    white-space: pre-wrap;
  }

  .profile { display: flex; flex-wrap: wrap; gap: 1.5rem; margin-bottom: 1rem; font-size: 0.9rem; }
  .profile h3 { margin: 0 0 0.3rem; font-size: 0.8rem; text-transform: uppercase; color: var(--text-2); }
  .profile ul { margin: 0; padding-left: 1.1rem; color: var(--text-2); }

  /* ---- analysis: findings and clarification questions ---- */

  .section-head { display: flex; align-items: baseline; gap: 0.75rem; margin: 2rem 0 0.75rem; }
  .section-head h2 { margin: 0; font-size: 1.1rem; }
  .section-head p { margin: 0; color: var(--text-2); font-size: 0.85rem; }

  .finding {
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 0.85rem 1rem;
    margin-bottom: 0.75rem;
    background: var(--surface-1);
  }
  /* A dismissed finding stays on the list -- a run whose findings were
     mostly wrong is worth knowing about -- but must not read as open. */
  .finding.dismissed { opacity: 0.55; border-style: dashed; }
  .finding.accepted { border-left: 3px solid var(--ok); }

  .finding header { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; margin-bottom: 0.4rem; }
  .finding h3 { margin: 0; font-size: 0.98rem; flex: 1 1 18rem; }
  .finding .detail { margin: 0 0 0.5rem; color: var(--text-1); white-space: pre-wrap; }
  .finding .recommendation { margin: 0 0 0.5rem; color: var(--text-2); font-size: 0.9rem; }

  .chip.severity-critical, .chip.severity-high { border-color: var(--danger); color: var(--danger); }
  .chip.severity-medium { border-color: var(--warn); }
  .chip.severity-unknown { color: var(--text-2); }

  /* The anchor is the point of the whole feature, so it is never quiet. */
  .anchor {
    display: inline-block;
    font-size: 0.8rem;
    color: var(--text-2);
    border-left: 2px solid var(--accent);
    padding-left: 0.6rem;
    margin-bottom: 0.4rem;
  }

  .question {
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 0.85rem 1rem;
    margin-bottom: 0.75rem;
    background: var(--surface-1);
  }
  .question.answered { border-left: 3px solid var(--accent); }
  .question.promoted { border-left: 3px solid var(--ok); }
  .question.dismissed { opacity: 0.55; border-style: dashed; }
  .question p.ask { margin: 0 0 0.35rem; font-weight: 600; }
  .question p.why { margin: 0 0 0.5rem; color: var(--text-2); font-size: 0.85rem; }
  .question .answer {
    margin: 0 0 0.5rem;
    padding-left: 0.7rem;
    border-left: 2px solid var(--accent);
    white-space: pre-wrap;
  }

  /* A requirement nobody reviewed today must not look reviewed today. */
  .carried { border-color: var(--warn); color: var(--warn); }
  .chip.human { border-color: var(--warn); }
`;
