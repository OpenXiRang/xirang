import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { initShell } from './theme';

initShell();
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
