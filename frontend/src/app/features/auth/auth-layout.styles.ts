/**
 * Styles shared by the login and register screens.
 *
 * Exported as a string rather than duplicated in two `styles` arrays so the
 * two screens cannot drift apart visually.
 */
export const AUTH_LAYOUT_STYLES = `
  :host { display: grid; place-items: center; min-height: 100vh; padding: 2rem 1rem; }
  .card {
    width: 100%;
    max-width: 420px;
    background: var(--surface-1);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 1.9rem 1.75rem;
  }
  .brand { display: flex; align-items: center; gap: 0.65rem; margin-bottom: 1.5rem; }
  .mark {
    display: grid; place-items: center;
    width: 36px; height: 36px; border-radius: 9px;
    background: var(--accent); color: var(--accent-contrast);
    font-weight: 700; font-size: 0.85rem;
  }
  h1 { font-size: 1.2rem; margin: 0; }
  .subtitle { color: var(--text-3); font-size: 0.85rem; margin: 0.15rem 0 0; }
  .field { display: flex; flex-direction: column; gap: 0.3rem; margin-bottom: 0.95rem; }
  label { font-size: 0.8rem; color: var(--text-2); font-weight: 600; }
  input {
    padding: 0.55rem 0.7rem;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--surface-2);
    color: var(--text-1);
    font: inherit;
  }
  input:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
  input[aria-invalid='true'] { border-color: var(--danger, #d1495b); }
  .hint { font-size: 0.74rem; color: var(--text-3); }
  .field-error { font-size: 0.76rem; color: var(--danger, #d1495b); }
  .form-error {
    border: 1px solid var(--danger, #d1495b);
    border-radius: 8px;
    padding: 0.6rem 0.75rem;
    margin-bottom: 1rem;
    font-size: 0.84rem;
  }
  .form-error code { font-size: 0.72rem; color: var(--text-3); display: block; margin-top: 0.3rem; }
  button[type='submit'] {
    width: 100%;
    padding: 0.6rem 1rem;
    border: 0; border-radius: 8px;
    background: var(--accent); color: var(--accent-contrast);
    font: inherit; font-weight: 600;
    cursor: pointer;
  }
  button[type='submit']:disabled { opacity: 0.6; cursor: progress; }
  .swap { margin: 1.1rem 0 0; font-size: 0.84rem; color: var(--text-3); text-align: center; }
  .swap a { color: var(--accent); }
`;
