import { create } from 'zustand';
import type { ConversationEvent } from '../../electron/shared';

export type MessageRole = 'user' | 'assistant' | 'system';

export interface ConversationMessage {
  id: number;
  role: MessageRole;
  text: string;
}

interface ConversationStore {
  phase: 'idle' | 'listening' | 'thinking' | 'speaking';
  microphoneLevel: number;
  messages: ConversationMessage[];
  streamingText: string;
  applyEvent: (event: ConversationEvent) => void;
  setMicrophoneLevel: (level: number) => void;
}

let nextMessageId = 1;

export const useConversationStore = create<ConversationStore>((set) => ({
  phase: 'idle',
  microphoneLevel: 0,
  messages: [],
  streamingText: '',
  applyEvent: (event) => {
    if (event.type === 'ready') {
      const messages = (event.messages ?? []).map((message) => ({
        ...message,
        id: nextMessageId++,
      }));
      set({ messages, phase: 'idle', streamingText: '' });
    } else if (event.type === 'state' && event.state) {
      set({ phase: event.state });
    } else if (event.type === 'delta' && event.text) {
      set((current) => ({ streamingText: current.streamingText + event.text }));
    } else if (event.type === 'message' && event.role && event.text) {
      const message: ConversationMessage = {
        id: nextMessageId++,
        role: event.role,
        text: event.text,
      };
      set((current) => ({
        messages: [...current.messages, message].slice(-100),
        streamingText: event.role === 'assistant' ? '' : current.streamingText,
      }));
    } else if (event.type === 'error' && event.text) {
      const message: ConversationMessage = {
        id: nextMessageId++,
        role: 'system',
        text: event.text,
      };
      set((current) => ({
        phase: 'idle',
        streamingText: '',
        messages: [...current.messages, message].slice(-100),
      }));
    }
  },
  setMicrophoneLevel: (microphoneLevel) => set({ microphoneLevel }),
}));
