import { defineConfig, loadEnv, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

function cspPlugin(apiBaseUrl: string): Plugin {
  let origin = '';
  if (apiBaseUrl) {
    try {
      origin = new URL(apiBaseUrl).origin;
    } catch {
      origin = apiBaseUrl.trim();
    }
  }

  return {
    name: 'classpulse-csp-connect-src',
    transformIndexHtml(html) {
      if (!origin) return html;
      return html.replace(
        "connect-src 'self';",
        `connect-src 'self' ${origin};`,
      );
    },
  };
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const apiBaseUrl = (env.VITE_API_BASE_URL ?? '').trim();

  return {
    plugins: [react(), cspPlugin(apiBaseUrl)],
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
        },
      },
    },
  };
});
