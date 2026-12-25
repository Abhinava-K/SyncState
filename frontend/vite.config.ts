import fs from 'node:fs';
import path from 'node:path';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

const SPA_ROUTES = [
  'homepage',
  'home',
  'auth',
  'login',
  'signin',
  'signup',
  'register',
  'app',
  'console',
  'workspace',
  'privacy',
  'terms',
  'security',
  'docs',
  'contact',
];

function emitSpaRouteEntrypoints(): Plugin {
  let outDir = 'dist';
  return {
    name: 'emit-spa-route-entrypoints',
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      const indexPath = path.join(outDir, 'index.html');
      if (!fs.existsSync(indexPath)) return;
      const html = fs.readFileSync(indexPath, 'utf-8');
      fs.writeFileSync(path.join(outDir, '404.html'), html, 'utf-8');
      for (const route of SPA_ROUTES) {
        fs.writeFileSync(path.join(outDir, `${route}.html`), html, 'utf-8');
        const dirPath = path.join(outDir, route);
        fs.mkdirSync(dirPath, { recursive: true });
        fs.writeFileSync(path.join(dirPath, 'index.html'), html, 'utf-8');
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), emitSpaRouteEntrypoints()],
  server: {
    host: true,
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});

