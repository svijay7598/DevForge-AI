/** Styles shared across the project screens. */
export const PROJECT_STYLES = `
  .page-head {
    display: flex; align-items: flex-start; gap: 1rem;
    flex-wrap: wrap; margin-bottom: 1.3rem;
  }
  .page-head h1 { margin: 0; font-size: 1.3rem; }
  .page-head p { margin: 0.2rem 0 0; color: var(--text-3); font-size: 0.86rem; }
  .page-head .spacer { flex: 1; }
  .df-btn-primary {
    padding: 0.5rem 0.95rem; border: 0; border-radius: 8px;
    background: var(--accent); color: var(--accent-contrast);
    font: inherit; font-weight: 600; cursor: pointer;
  }
  .df-btn-primary:disabled { opacity: 0.6; cursor: progress; }
  .df-btn-quiet {
    padding: 0.45rem 0.8rem; border: 1px solid var(--border); border-radius: 8px;
    background: var(--surface-2); color: var(--text-1); font: inherit; cursor: pointer;
  }
  .df-btn-danger { border-color: var(--danger, #d1495b); color: var(--danger, #d1495b); }
  .toolbar {
    display: flex; gap: 0.6rem; flex-wrap: wrap;
    margin-bottom: 1rem; align-items: center;
  }
  .toolbar input, .toolbar select {
    padding: 0.45rem 0.65rem; border: 1px solid var(--border); border-radius: 8px;
    background: var(--surface-2); color: var(--text-1); font: inherit;
  }
  .toolbar input { min-width: 240px; }
  .grid { display: grid; gap: 0.85rem; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); }
  .card {
    background: var(--surface-1); border: 1px solid var(--border);
    border-radius: 12px; padding: 1rem 1.05rem;
    display: flex; flex-direction: column; gap: 0.45rem;
  }
  .card h2 { margin: 0; font-size: 1rem; }
  .card h2 a { color: var(--text-1); }
  .card .slug { font-size: 0.74rem; color: var(--text-3); font-family: ui-monospace, monospace; }
  .card .description { font-size: 0.85rem; color: var(--text-2); margin: 0; }
  .card .row { display: flex; align-items: center; gap: 0.5rem; margin-top: auto; padding-top: 0.5rem; }
  .card .row .spacer { flex: 1; }
  .state {
    border: 1px dashed var(--border); border-radius: 12px;
    padding: 2.2rem 1.5rem; text-align: center; color: var(--text-3);
  }
  .state h2 { margin: 0 0 0.35rem; font-size: 1rem; color: var(--text-1); }
  .state p { margin: 0 0 1rem; font-size: 0.87rem; }
  .pager { display: flex; gap: 0.5rem; align-items: center; margin-top: 1.1rem; font-size: 0.84rem; color: var(--text-3); }
  .pager .spacer { flex: 1; }
  .field { display: flex; flex-direction: column; gap: 0.3rem; margin-bottom: 0.95rem; }
  .field label { font-size: 0.8rem; color: var(--text-2); font-weight: 600; }
  .field input, .field textarea, .field select {
    padding: 0.55rem 0.7rem; border: 1px solid var(--border); border-radius: 8px;
    background: var(--surface-2); color: var(--text-1); font: inherit;
  }
  .field textarea { min-height: 96px; resize: vertical; }
  .field .hint { font-size: 0.74rem; color: var(--text-3); }
  .field-error { font-size: 0.76rem; color: var(--danger, #d1495b); }
  .form-error {
    border: 1px solid var(--danger, #d1495b); border-radius: 8px;
    padding: 0.6rem 0.75rem; margin-bottom: 1rem; font-size: 0.84rem;
  }
  .form { max-width: 560px; }
  .form-actions { display: flex; gap: 0.6rem; margin-top: 1.2rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.87rem; }
  th, td { text-align: left; padding: 0.5rem 0.6rem; border-bottom: 1px solid var(--border); }
  th { color: var(--text-3); font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.04em; }
  dl.meta { display: grid; grid-template-columns: max-content 1fr; gap: 0.35rem 1rem; font-size: 0.86rem; margin: 0; }
  dl.meta dt { color: var(--text-3); }
  dl.meta dd { margin: 0; }
  pre.json {
    background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px;
    padding: 0.7rem 0.8rem; font-size: 0.78rem; overflow-x: auto; margin: 0;
  }
  section { margin-bottom: 1.6rem; }
  section > h2 { font-size: 0.95rem; margin: 0 0 0.7rem; }
`;
