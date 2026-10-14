export type Turn = { seconds: number; tools: number }

declare module 'solis-code' {
  interface PluginState {
    'turn-band': { last: Turn | null; isHidden: boolean }
  }
}
