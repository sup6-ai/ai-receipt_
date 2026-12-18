/*
 * File: frontend/vite.config.js
 * What this file does in our project:
 *   Configures Vite, the frontend build tool and local development server used
 *   to compile and serve our React application.
 * What it is responsible for:
 *   Binding the local dev server to loopback (127.0.0.1) and proxying frontend
 *   "/api" requests to our Python backend running on port 8000 so there are no
 *   cross-origin (CORS) issues during local development.
 */

// Import Vite's helper function for type-checked, standardized configuration objects.
import { defineConfig } from 'vite';

// Export the Vite configuration object used by `vite` (dev) and `vite build` (production bundle).
export default defineConfig({
  // Configure the local Vite development server settings.
  server: {
    // Bind exclusively to the local loopback IPv4 address for local safety and predictability.
    host: '127.0.0.1',
    // Define URL path forwarding rules so API calls go straight to the backend process.
    proxy: {
      // Forward any request starting with "/api" to the local FastAPI/backend server on port 8000.
      '/api': 'http://127.0.0.1:8000',
    },
  },
});
