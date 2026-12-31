/**
 * Styles for the RAG pipeline page.
 *
 * Uses the same tokens as the rest of the app (`--surface-*`, `--text-*`,
 * `--border`, `--accent`) rather than hard-coded colours, so the page
 * themes in dark mode with everything else — a diagnostic screen that only
 * worked in one theme would be the first thing to look broken.
 *
 * The `.chip` rules mirror `rag.styles.ts` deliberately: an arm named here
 * should look exactly like the same arm named on a citation in the chat.
 */
export const DIAGNOSTICS_STYLES = `
  .page-head { display: flex; align-items: flex-start; gap: 1rem; margin-bottom: 1.25rem; }
  .page-head h1 { margin: 0 0 0.25rem; }
  .page-head p { margin: 0; color: var(--text-2); }
  .spacer { flex: 1; }

  .owner-note {
    border: 1px solid var(--border);
    border-left: 3px solid var(--accent);
    border-radius: var(--radius);
    padding: 0.6rem 0.9rem;
    margin-bottom: 1.25rem;
    color: var(--text-2);
    font-size: 0.85rem;
  }

  .picker { display: flex; flex-wrap: wrap; gap: 0.75rem; align-items: center; margin-bottom: 1.25rem; }
  select, .probe-form input {
    padding: 0.45rem 0.6rem; border: 1px solid var(--border);
    border-radius: var(--radius); background: var(--surface-0); color: var(--text-1);
  }

  section.panel {
    border: 1px solid var(--border); border-radius: var(--radius);
    padding: 1rem 1.15rem; margin-bottom: 1.25rem; background: var(--surface-1);
  }
  section.panel > h2 { margin: 0 0 0.3rem; font-size: 1.02rem; }
  section.panel > p.lead { margin: 0 0 1rem; color: var(--text-2); font-size: 0.86rem; }

  .stage { margin-bottom: 1.1rem; }
  .stage:last-child { margin-bottom: 0; }
  .stage h3 { margin: 0 0 0.4rem; font-size: 0.92rem; }
  .stage .how { margin: 0 0 0.55rem; color: var(--text-2); font-size: 0.84rem; line-height: 1.55; }

  dl.settings {
    display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
    gap: 0.4rem 1.25rem; margin: 0;
  }
  dl.settings > div {
    display: flex; justify-content: space-between; gap: 0.75rem;
    border-bottom: 1px dotted var(--border); padding-bottom: 0.25rem;
  }
  dl.settings dt { color: var(--text-3); font-size: 0.8rem; }
  dl.settings dd { margin: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.8rem; }

  .chip {
    border: 1px solid var(--border); border-radius: 999px;
    padding: 0.08rem 0.5rem; background: var(--surface-2); font-size: 0.73rem;
  }
  .chip[data-tone='muted'] {
    border-color: transparent; color: var(--text-3); font-size: 0.7rem; padding: 0.02rem 0.4rem;
  }
  .chip[data-tone='warn'] { border-color: var(--warn); color: var(--warn); }
  .chip[data-tone='ok'] { border-color: var(--ok); color: var(--ok); }

  .chunk {
    border: 1px solid var(--border); border-radius: var(--radius);
    padding: 0.7rem 0.85rem; margin-bottom: 0.7rem; background: var(--surface-0);
  }
  .chunk .meta { display: flex; flex-wrap: wrap; align-items: center; gap: 0.4rem; margin-bottom: 0.45rem; }
  .chunk .ordinal { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-weight: 600; }
  .chunk .text {
    margin: 0; font-size: 0.84rem; line-height: 1.55; white-space: pre-wrap;
    max-height: 11rem; overflow-y: auto; color: var(--text-2);
  }

  .pass {
    border: 1px solid var(--border); border-radius: var(--radius);
    padding: 0.85rem 1rem; margin-bottom: 0.9rem; background: var(--surface-0);
  }
  .pass > h3 { margin: 0 0 0.55rem; font-size: 0.92rem; display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .pass[data-kept='false'] { border-style: dashed; }

  .arm { border-top: 1px solid var(--border); padding-top: 0.65rem; margin-top: 0.65rem; }
  .arm:first-of-type { border-top: 0; margin-top: 0; padding-top: 0; }
  .arm h4 { margin: 0 0 0.4rem; font-size: 0.86rem; display: flex; align-items: center; gap: 0.5rem; }

  table.hits { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
  table.hits th {
    text-align: left; font-weight: 500; color: var(--text-3);
    padding: 0.2rem 0.5rem 0.2rem 0; white-space: nowrap;
  }
  table.hits td { padding: 0.28rem 0.5rem 0.28rem 0; border-top: 1px solid var(--border); vertical-align: top; }
  table.hits td.num { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; white-space: nowrap; }
  table.hits td.snippet { color: var(--text-2); }

  .probe-form { display: flex; gap: 0.6rem; margin-bottom: 0.65rem; }
  .probe-form input { flex: 1; }
  .cost-note { margin: 0 0 0.9rem; font-size: 0.8rem; color: var(--text-3); }

  .state { color: var(--text-2); font-size: 0.86rem; }
  .state[role='alert'] { color: var(--danger); }
`;
