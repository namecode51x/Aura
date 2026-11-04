export function normalizeVoiceCommand(command: string): string {
  return command
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim()
    .toLocaleLowerCase('es');
}

export function isPanelOpenCommand(command: string): boolean {
  const normalized = normalizeVoiceCommand(command);
  const requestsOpen = /\b(?:abre|abres|abras|abreme|abrirme|abrir|muestra|muestrame|ensen(a|ame)|activa|despliega|trae|traeme)\b/.test(normalized);
  const requestsPanel = /\b(?:panel(?: de control)?|control(?: de control)?|centro de control|pantalla principal)\b/.test(normalized);
  return requestsOpen && requestsPanel;
}

export function isHidePanelCommand(command: string): boolean {
  return /\b(?:minimizate|escondete|cierrate)\b/.test(normalizeVoiceCommand(command));
}
