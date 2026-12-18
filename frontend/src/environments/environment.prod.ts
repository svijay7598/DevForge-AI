export const environment = {
  production: true,
  /** nginx proxies /api to the api container — same-origin in production too. */
  apiBaseUrl: '',
} as const;
