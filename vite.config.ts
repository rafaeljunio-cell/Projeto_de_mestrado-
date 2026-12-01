import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: process.env.NODE_ENV === 'production' ? '/Projeto_de_mestrado-/' : '/',
  server: {
    port: 3000,
  },
});
