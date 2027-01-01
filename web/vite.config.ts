import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    outDir: 'dist',
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('/node_modules/firebase/') || id.includes('/node_modules/@firebase/') || id.includes('/node_modules/idb/')) {
            return 'vendor-firebase';
          }
          if (
            id.includes('/node_modules/recharts') ||
            id.includes('/node_modules/d3-') ||
            id.includes('/node_modules/victory-vendor/') ||
            id.includes('/node_modules/lodash') ||
            id.includes('/node_modules/internmap/') ||
            id.includes('/node_modules/delaunator/') ||
            id.includes('/node_modules/robust-predicates/')
          ) {
            return 'vendor-charts';
          }
          if (id.includes('/node_modules/lucide-react/')) {
            return 'vendor-icons';
          }
          if (
            id.includes('/node_modules/react/') ||
            id.includes('/node_modules/react-dom/') ||
            id.includes('/node_modules/scheduler/')
          ) {
            return 'vendor-react';
          }
          return undefined;
        },
      },
    },
  },
});
