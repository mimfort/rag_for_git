import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  use: { baseURL: 'http://127.0.0.1:4189', reducedMotion: 'reduce' },
  projects: [
    { name: 'notebook', use: { viewport: { width: 1366, height: 844 } } },
    { name: 'phone', use: { viewport: { width: 390, height: 844 } } },
  ],
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4189 --strictPort',
    url: 'http://127.0.0.1:4189',
  },
})
