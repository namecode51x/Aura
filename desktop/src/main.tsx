import React from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './ui/App';
import './ui/styles.css';
import './ui/premium-theme.css';
import './ui/premium-operations.css';
import './ui/aura-v2.css';
import './ui/aura-v2-views.css';
import './ui/aura-tokens.css';
import './ui/aura-glass.css';
import './ui/aura-redesign.css';
import './ui/aura-map.css';
import './ui/aura-tasks-hud.css';

if (new URLSearchParams(window.location.search).has('tasksHud')) {
  document.documentElement.classList.add('tasks-hud-html');
  document.body.classList.add('tasks-hud-body');
}

if (new URLSearchParams(window.location.search).has('mediaWidget')) {
  document.documentElement.classList.add('media-widget-html');
  document.body.classList.add('media-widget-body');
}

class RendererErrorBoundary extends React.Component<
  React.PropsWithChildren,
  { failed: boolean; message?: string }
> {
  state: { failed: boolean; message?: string } = { failed: false };

  static getDerivedStateFromError(error: Error): { failed: boolean; message: string } {
    return { failed: true, message: error.message };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    console.error('Aura no pudo renderizar esta ventana:', error, info.componentStack);
  }

  render(): React.ReactNode {
    if (this.state.failed) {
      return (
        <main className="renderer-failure" role="alert">
          <span className="eyebrow">AURA · RECUPERACIÓN</span>
          <h1>El panel tuvo un problema</h1>
          <p>La ventana sigue abierta. Intenta cargar el panel de nuevo; tus datos locales no se han borrado.</p>
          {this.state.message && <code>{this.state.message}</code>}
          <button type="button" onClick={() => window.location.reload()}>RECARGAR PANEL</button>
        </main>
      );
    }
    return this.props.children;
  }
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <RendererErrorBoundary>
      <App />
    </RendererErrorBoundary>
  </React.StrictMode>,
);
