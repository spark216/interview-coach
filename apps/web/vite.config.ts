import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const interviewToken = env.INTERVIEW_API_TOKEN || '';

  return {
    plugins: [react()],
    envPrefix: 'LINGXI_PUBLIC_',
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: `http://127.0.0.1:${env.RETEST_API_PORT || '8767'}`,
          changeOrigin: true,
          headers: {
            'X-Interview-Token': interviewToken,
          },
        },
      },
    },
  };
});
