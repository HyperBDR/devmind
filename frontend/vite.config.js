import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { readFileSync } from 'fs'
import { resolve } from 'path'

const packageJson = JSON.parse(
  readFileSync(new URL('./package.json', import.meta.url), 'utf-8')
)

const appVersion = process.env.VITE_APP_VERSION || packageJson.version
const proxyTarget =
  process.env.VITE_PROXY_TARGET ||
  process.env.VITE_API_BASE_URL ||
  'http://localhost:8000'

export default defineConfig({
  plugins: [
    vue(),
    {
      name: 'quote-desk-release',
      apply: 'build',
      generateBundle(_, bundle) {
        const entry = Object.values(bundle).find(
          (file) => file.type === 'chunk' && file.isEntry
        )
        this.emitFile({
          type: 'asset',
          fileName: 'quote-desk-release.json',
          source: JSON.stringify({
            version: appVersion,
            entry: '/' + entry.fileName
          })
        })
      }
    }
  ],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src')
    }
  },
  define: {
    // vue-i18n feature flags for better tree-shaking
    __VUE_I18N_FULL_INSTALL__: true,
    __VUE_I18N_LEGACY_API__: false,
    __INTLIFY_PROD_DEVTOOLS__: false,
    __APP_VERSION__: JSON.stringify(appVersion)
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules\/(vue|vue-router|pinia|vue-i18n)\//.test(id)) {
            return 'vue-vendor'
          }
          if (id.includes('/src/components/ui/')) {
            return 'ui-components'
          }
          return undefined
        },
        // Optimize chunk file names
        chunkFileNames: 'assets/js/[name]-[hash].js',
        entryFileNames: 'assets/js/[name]-[hash].js',
        assetFileNames: 'assets/[ext]/[name]-[hash].[ext]'
      }
    },
    // Increase chunk size warning limit
    chunkSizeWarningLimit: 1000,
    // Enable source maps for production debugging (optional)
    sourcemap: false,
    // Use the Vite/Rolldown default minifier for the installed toolchain.
    minify: true
  },
  server: {
    // Listen on all interfaces for Docker / remote access
    host: '0.0.0.0',
    port: 3000,
    allowedHosts: ['localhost', '127.0.0.1', 'nginx'],
    hmr: {
      overlay: false
    },
    proxy: {
      '/api': {
        target: proxyTarget,
        changeOrigin: true,
        secure: false,
        configure:
          process.env.VITE_DEBUG_PROXY === 'true'
            ? (proxy) => {
                proxy.on('error', (err) => {
                  console.warn('Proxy error', err)
                })
                proxy.on('proxyReq', (proxyReq, req) => {
                  console.log('Proxy request:', req.method, req.url)
                })
                proxy.on('proxyRes', (proxyRes, req) => {
                  console.log('Proxy response:', proxyRes.statusCode, req.url)
                })
              }
            : undefined
      },
      '/accounts': {
        target: proxyTarget,
        changeOrigin: true,
        secure: false
      }
    }
  }
})
