import { describe, expect, it } from 'vitest';

import {
  fidelityNote,
  formatBytes,
  pageLabel,
} from './document.models';

describe('formatBytes', () => {
  it.each([
    [0, '0 B'],
    [512, '512 B'],
    [2048, '2.0 KB'],
    [1024 * 1024 * 3.5, '3.5 MB'],
    [1024 * 1024 * 1024 * 2, '2.0 GB'],
  ])('formats %i as %s', (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected);
  });

  it('drops the decimal once the number is large enough not to need it', () => {
    expect(formatBytes(1024 * 48)).toBe('48 KB');
  });
});

describe('pageLabel', () => {
  it('states an exact page plainly', () => {
    expect(pageLabel(3, 'exact')).toBe('Page 3');
  });

  it('marks an approximate page so the hedge reaches the reader', () => {
    // A DOCX page number is derived from author page breaks. Rendering it
    // as a bare "Page 3" would claim more than the system knows.
    expect(pageLabel(3, 'approximate')).toBe('Page ~3');
  });

  it('calls a paperless format a section, not a page', () => {
    expect(pageLabel(3, 'none')).toBe('Section 3');
    expect(pageLabel(3, null)).toBe('Section 3');
  });
});

describe('fidelityNote', () => {
  it('explains each fidelity in words a reader can act on', () => {
    expect(fidelityNote('exact')).toContain('match');
    expect(fidelityNote('approximate')).toContain('page breaks');
    expect(fidelityNote('none')).toContain('no pages');
  });

  it('never claims accuracy it does not have', () => {
    expect(fidelityNote('approximate')).not.toBe(fidelityNote('exact'));
  });
});
