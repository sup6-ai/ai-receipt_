import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import './index.css';

// Apply the saved theme before authentication renders.
const theme = localStorage.getItem('receipt_theme') || 'dark';
const resolved = theme === 'system' ? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light') : (theme === 'light' ? 'light' : 'dark');
document.documentElement.dataset.theme = resolved;
document.documentElement.style.colorScheme = resolved;

createRoot(document.getElementById('root')).render(<App />);
