import { defineConfig } from 'astro/config';

export default defineConfig({
  devToolbar: { enabled: false },
  vite: { cacheDir: '/tmp/vite-cache' },
  // The container is reached as `app` on the internal network; Astro dev checks the Host.
  server: { allowedHosts: ['app', 'localhost', '127.0.0.1'] },
});
