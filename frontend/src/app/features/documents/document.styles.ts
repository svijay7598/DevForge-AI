import { PROJECT_STYLES } from '@features/projects/project.styles';

/**
 * Document screens reuse the project chrome and add what is specific to
 * uploads and page text.
 */
export const DOCUMENT_STYLES = `
  ${PROJECT_STYLES}

  .dropzone {
    border: 2px dashed var(--border); border-radius: 12px;
    padding: 1.6rem 1.2rem; text-align: center; color: var(--text-3);
    background: var(--surface-1); transition: border-color .15s, background .15s;
  }
  .dropzone[data-active='true'] { border-color: var(--accent); background: var(--surface-2); }
  .dropzone p { margin: 0.3rem 0; font-size: 0.87rem; }
  .dropzone .formats { font-size: 0.75rem; }
  .dropzone input[type='file'] { display: none; }
  .upload-row { display: flex; gap: 0.6rem; justify-content: center; align-items: center; flex-wrap: wrap; margin-top: 0.7rem; }
  .upload-row select {
    padding: 0.45rem 0.65rem; border: 1px solid var(--border); border-radius: 8px;
    background: var(--surface-2); color: var(--text-1); font: inherit;
  }

  table { width: 100%; border-collapse: collapse; font-size: 0.86rem; }
  th, td { text-align: left; padding: 0.55rem 0.6rem; border-bottom: 1px solid var(--border); }
  th { font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.03em; color: var(--text-3); }
  td.numeric { text-align: right; font-variant-numeric: tabular-nums; }
  td a { color: var(--text-1); font-weight: 500; }

  .counters { display: flex; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 1rem; }
  .counter {
    border: 1px solid var(--border); border-radius: 10px; padding: 0.5rem 0.8rem;
    background: var(--surface-1); min-width: 92px;
  }
  .counter .value { font-size: 1.15rem; font-weight: 600; font-variant-numeric: tabular-nums; }
  .counter .label { font-size: 0.73rem; color: var(--text-3); }

  .fidelity {
    border: 1px solid var(--border); border-left-width: 3px; border-radius: 8px;
    padding: 0.55rem 0.75rem; font-size: 0.8rem; color: var(--text-2);
    background: var(--surface-1); margin-bottom: 0.9rem;
  }
  .fidelity[data-fidelity='approximate'] { border-left-color: var(--warn, #d9a441); }
  .fidelity[data-fidelity='exact'] { border-left-color: var(--ok, #3fa66a); }
  .fidelity[data-fidelity='none'] { border-left-color: var(--text-3); }

  .page {
    border: 1px solid var(--border); border-radius: 10px;
    background: var(--surface-1); margin-bottom: 0.7rem; overflow: hidden;
  }
  .page header {
    display: flex; align-items: center; gap: 0.6rem;
    padding: 0.45rem 0.75rem; background: var(--surface-2);
    font-size: 0.78rem; color: var(--text-3);
  }
  .page header .spacer { flex: 1; }
  .page pre {
    margin: 0; padding: 0.75rem; white-space: pre-wrap; word-break: break-word;
    font: 0.82rem/1.5 ui-monospace, SFMono-Regular, Menlo, monospace;
    max-height: 340px; overflow: auto;
  }
  .page .empty { padding: 0.75rem; font-size: 0.82rem; color: var(--text-3); font-style: italic; }

  .banner {
    border: 1px solid var(--border); border-left: 3px solid var(--warn, #d9a441);
    border-radius: 8px; padding: 0.6rem 0.8rem; font-size: 0.84rem;
    background: var(--surface-1); margin-bottom: 1rem;
  }
  .banner.danger { border-left-color: var(--danger, #d1495b); }
`;
