/*
 * File: frontend/src/main.jsx
 * What this file does in our project:
 *   Serves as the JavaScript/React bootstrap entry point loaded by index.html.
 * What it is responsible for:
 *   1. Importing global CSS styles and the root App component.
 *   2. Reading the user's saved theme preference before React renders so there is no flash of wrong theme.
 *   3. Mounting the React component tree into the #root DOM element.
 */

// Import the core React library required by JSX compilation and React runtime.
import React from 'react';
// Import createRoot from React 19's client DOM renderer to mount our SPA.
import { createRoot } from 'react-dom/client';
// Import the top-level App router/auth shell component.
import App from './App';
// Import the global stylesheet defining theme variables, layout grids, and component styles.
import './index.css';

// Apply the saved theme before authentication renders.
// Read the user's stored theme preference ('dark', 'light', or 'system'), defaulting to 'dark' on first visit.
const theme = localStorage.getItem('receipt_theme') || 'dark';
// Resolve 'system' against the OS color-scheme media query, and normalize any unexpected value safely to 'dark' or 'light'.
const resolved = theme === 'system' ? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light') : (theme === 'light' ? 'light' : 'dark');
// Write the resolved theme onto <html data-theme="..."> so CSS theme selectors apply immediately.
document.documentElement.dataset.theme = resolved;
// Set CSS colorScheme on the root element so native scrollbars and form controls match the active theme.
document.documentElement.style.colorScheme = resolved;

// Locate the #root container in index.html, create a React 19 root, and render the App component.
createRoot(document.getElementById('root')).render(<App />);
