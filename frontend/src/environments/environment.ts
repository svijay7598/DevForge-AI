export const environment = {
  production: false,
  /**
   * Empty in development: the dev-server proxy (proxy.conf.json) forwards
   * /api, /healthz and /readyz to the backend, which keeps the browser on a
   * single origin and avoids CORS during development.
   */
  apiBaseUrl: '',
} as const;
