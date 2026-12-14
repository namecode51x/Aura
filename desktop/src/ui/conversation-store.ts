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
  waitingForResponse: boolean;
  applyEvent: (event: ConversationEvent) => void;
  setMicrophoneLevel: (level: number) => void;
}

let nextMessageId = 1;

export const useConversationStore = create<ConversationStore>((set) => ({
  phase: 'idle',
  microphoneLevel: 0,
  messages: [],
  streamingText: '',
  waitingForResponse: false,
  applyEvent: (event) => {
    if (event.type === 'ready') {
      const messages = (event.messages ?? []).map((message) => ({
        ...message,
        id: nextMessageId++,
      }));
      set({ messages, phase: 'idle', streamingText: '', waitingForResponse: false });
    } else if (event.type === 'state' && event.state) {
      set((current) => ({
        phase: event.state,
        waitingForResponse: event.state === 'thinking' || event.state === 'speaking',
        streamingText: event.state === 'thinking' ? '' : current.streamingText,
      }));
    } else if (event.type === 'delta' && event.text) {
      set((current) => ({
        streamingText: current.streamingText + event.text,
        waitingForResponse: true,
      }));
    } else if (event.type === 'message' && event.role && event.text) {
      const role: MessageRole = event.role;
      const text = event.text;
      set((current) => {
        const last: ConversationMessage | undefined = current.messages.at(-1);
        if (last && last.role === role && last.text === text) {
          return {
            waitingForResponse: role === 'assistant' || role === 'system'
              ? false
              : current.waitingForResponse,
            streamingText: role === 'assistant' ? '' : current.streamingText,
          };
        }
        const message: ConversationMessage = {
          id: nextMessageId++,
          role,
          text,
        };
        return {
          messages: [...current.messages, message].slice(-100),
          streamingText: role === 'assistant' ? '' : current.streamingText,
          waitingForResponse: role === 'assistant' || role === 'system'
            ? false
            : current.waitingForResponse,
        };
      });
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
        waitingForResponse: false,
      }));
    }
  },
  setMicrophoneLevel: (microphoneLevel) => set({ microphoneLevel }),
}));
